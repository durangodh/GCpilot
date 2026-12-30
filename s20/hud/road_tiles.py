"""The roads around a place out of the road map on the phone (s20/hud/map_file.py), a PMTiles v3 archive with the "roads" layer of
OpenStreetMap (ODbL, (c) OpenStreetMap contributors). For drawing only."""
import gzip
import json
import os
import struct
import zlib
from bisect import bisect_right
from dataclasses import dataclass
from functools import lru_cache

import numpy as np


class File:
  def __init__(self, path):
    self.fd = os.open(path, os.O_RDONLY)
    self.size = os.fstat(self.fd).st_size

  def read(self, offset, length):
    return os.pread(self.fd, length, offset)

  def close(self):
    if self.fd is not None:
      os.close(self.fd)
      self.fd = None


def read_varint(data: bytes, offset: int) -> tuple[int, int]:
  value = 0
  for shift in range(0, 70, 7):
    if offset >= len(data):
      raise ValueError("Truncated varint")
    byte = data[offset]
    offset += 1
    value |= (byte & 127) << shift
    if byte < 128:
      return value, offset
  raise ValueError("Varint exceeds 64 bits")


def tile_id(z: int, x: int, y: int) -> int:
  """PMTiles orders each zoom level along a Hilbert curve."""
  if not 0 <= z <= 26 or not 0 <= x < 1 << z or not 0 <= y < 1 << z:
    raise ValueError("Invalid tile coordinates")
  distance = 0
  size = (1 << z) // 2
  while size:
    rx, ry = int(bool(x & size)), int(bool(y & size))
    distance += size * size * ((3 * rx) ^ ry)
    if not ry:
      if rx:
        x, y = size - 1 - x, size - 1 - y
      x, y = y, x
    size //= 2
  return ((1 << (2 * z)) - 1) // 3 + distance


def decode_directory(data: bytes) -> tuple[list[int], list[tuple[int, int, int]]]:
  count, offset = read_varint(data, 0)
  if count > len(data):
    raise ValueError("Invalid directory entry count")
  columns = []
  for _ in range(4):
    column = []
    for _ in range(count):
      value, offset = read_varint(data, offset)
      column.append(value)
    columns.append(column)
  ids, runs, lengths, offsets = columns
  for i in range(count):
    if i:
      ids[i] += ids[i - 1]
    if offsets[i] == 0:
      if i == 0:
        raise ValueError("First directory offset cannot be implicit")
      offsets[i] = offsets[i - 1] + lengths[i - 1]
    else:
      offsets[i] -= 1
    if lengths[i] == 0 or (i and ids[i] <= ids[i - 1]):
      raise ValueError("Invalid directory entry")
  if offset != len(data):
    raise ValueError("Trailing directory data")
  return ids, list(zip(runs, lengths, offsets, strict=True))


class PMTiles:
  def __init__(self, source):
    """source has size, read(offset, length) and close()"""
    self.source = source
    self.size = source.size
    try:
      header = self.read(0, 127)
      if header[:8] != b'PMTiles\x03':
        raise ValueError("Expected a PMTiles v3 archive")
      self.root_offset, self.root_length, self.info_offset, self.info_length = struct.unpack_from('<4Q', header, 8)
      self.leaf_offset, self.leaf_length, self.data_offset, self.data_length = struct.unpack_from('<4Q', header, 40)
      compression, tile_type, self.min_zoom, self.max_zoom = header[97:99], header[99], header[100], header[101]
      if compression != b'\x02\x02' or tile_type != 1:
        raise ValueError("Expected gzip-compressed MVT vector tiles")
      if not 0 <= self.min_zoom <= self.max_zoom <= 26:
        raise ValueError("Unsupported PMTiles zoom range")
      for offset, length in ((self.root_offset, self.root_length), (self.leaf_offset, self.leaf_length), (self.data_offset, self.data_length)):
        if offset + length > self.size:
          raise ValueError("PMTiles section outside archive")
      self.directory = lru_cache(maxsize=32)(self._read_directory)
      self.directory(self.root_offset, self.root_length)
    except Exception:
      self.source.close()
      raise

  def read(self, offset: int, length: int) -> bytes:
    if offset < 0 or length < 0 or offset + length > self.size:
      raise ValueError("PMTiles read outside archive")
    data = self.source.read(offset, length)
    if len(data) != length:
      raise ValueError("Truncated PMTiles archive")
    return data

  def layers(self) -> set[str] | None:
    """The layers the archive says its tiles have, None when it says nothing."""
    try:
      info = json.loads(gzip.decompress(self.read(self.info_offset, self.info_length)))
      return {str(layer['id']) for layer in info['vector_layers']} or None
    except (OSError, ValueError, EOFError, KeyError, TypeError, zlib.error):
      return None

  def _read_directory(self, offset: int, length: int):
    return decode_directory(gzip.decompress(self.read(offset, length)))

  def locate(self, z: int, x: int, y: int) -> tuple[int, int] | None:
    """The byte range of a tile in the archive, or None when there is no such tile."""
    if not self.min_zoom <= z <= self.max_zoom:
      return None
    target = tile_id(z, x, y)
    offset, length = self.root_offset, self.root_length
    for _ in range(4):
      ids, entries = self.directory(offset, length)
      index = bisect_right(ids, target) - 1
      if index < 0:
        return None
      run, length, offset = entries[index]
      if run:
        if target >= ids[index] + run:
          return None
        if offset + length > self.data_length:
          raise ValueError("Tile outside PMTiles data section")
        return self.data_offset + offset, length
      if offset + length > self.leaf_length:
        raise ValueError("Directory outside PMTiles leaf section")
      offset += self.leaf_offset
    raise ValueError("PMTiles directory nesting exceeds four levels")

  def get(self, z: int, x: int, y: int) -> bytes | None:
    located = self.locate(z, x, y)
    return gzip.decompress(self.read(*located)) if located else None

  def close(self):
    self.directory.cache_clear()
    self.source.close()


@dataclass
class Road:
  points: np.ndarray  # tile coordinates, x right / y down
  kind: str
  extent: int
  detail: str = ''
  tunnel: bool = False
  bridge: bool = False


def fields(data: bytes):
  offset = 0
  while offset < len(data):
    tag, offset = read_varint(data, offset)
    number, wire = tag >> 3, tag & 7
    if number == 0:
      raise ValueError("Invalid protobuf field")
    if wire == 0:
      value, offset = read_varint(data, offset)
    elif wire in (1, 2, 5):
      if wire == 2:
        length, offset = read_varint(data, offset)
      else:
        length = 8 if wire == 1 else 4
      if offset + length > len(data):
        raise ValueError("Truncated protobuf field")
      value = data[offset:offset + length]
      offset += length
    else:
      raise ValueError(f"Unsupported protobuf wire type: {wire}")
    yield number, wire, value


def integers(data: bytes) -> list[int]:
  result = []
  offset = 0
  while offset < len(data):
    value, offset = read_varint(data, offset)
    result.append(value)
  return result


def unzigzag(value: int) -> int:
  return (value >> 1) ^ -(value & 1)


def decode_value(data: bytes):
  """A string or boolean layer value. Other types are unused by the roads layer and decode to None."""
  for number, wire, value in fields(data):
    if number == 1 and wire == 2:
      return value.decode('utf-8')
    if number == 7 and wire == 0:
      return bool(value)
  return None


def decode_lines(commands: list[int]) -> list[np.ndarray]:
  lines = []
  line = []
  x = y = offset = 0
  while offset < len(commands):
    command = commands[offset]
    offset += 1
    kind, count = command & 7, command >> 3
    if kind not in (1, 2) or count == 0 or offset + 2 * count > len(commands):
      raise ValueError("Invalid MVT line geometry")
    if kind == 1 and count != 1:
      raise ValueError("LineString MoveTo must contain one point")
    if kind == 2 and not line:
      raise ValueError("LineTo before MoveTo")
    for _ in range(count):
      x += unzigzag(commands[offset])
      y += unzigzag(commands[offset + 1])
      offset += 2
      if kind == 1:
        if len(line) >= 2:
          lines.append(np.array(line, dtype=np.float64))
        line = []
      line.append((x, y))
  if len(line) >= 2:
    lines.append(np.array(line, dtype=np.float64))
  return lines


def decode_roads(data: bytes) -> list[Road]:
  roads = []
  names = set()
  for number, wire, layer in fields(data):
    if number != 3 or wire != 2:
      continue
    layer_fields = list(fields(layer))
    name = next((v.decode('utf-8') for n, w, v in layer_fields if n == 1 and w == 2), '')
    names.add(name)
    if name != 'roads':
      continue
    version = next((v for n, w, v in layer_fields if n == 15 and w == 0), 1)
    extent = next((v for n, w, v in layer_fields if n == 5 and w == 0), 4096)
    if version not in (1, 2) or extent <= 0:
      raise ValueError("Unsupported MVT roads layer")
    keys = [v.decode('utf-8') for n, w, v in layer_fields if n == 3 and w == 2]
    values = [decode_value(v) for n, w, v in layer_fields if n == 4 and w == 2]
    for n, w, feature in layer_fields:
      if n != 2 or w != 2:
        continue
      tags, geometry, geometry_type = [], [], 0
      for fn, fw, fv in fields(feature):
        if fn in (2, 4):
          target = tags if fn == 2 else geometry
          if fw == 2:
            target.extend(integers(fv))
          elif fw == 0:
            target.append(fv)
        elif fn == 3 and fw == 0:
          geometry_type = fv
      if geometry_type != 2:
        continue
      if len(tags) % 2:
        raise ValueError("Unpaired MVT tags")
      properties = {}
      for i in range(0, len(tags), 2):
        if tags[i] >= len(keys) or tags[i + 1] >= len(values):
          raise ValueError("MVT tag index out of bounds")
        properties[keys[tags[i]]] = values[tags[i + 1]]
      kind = properties.get('kind', '')
      if kind in ('highway', 'major_road', 'minor_road', 'other'):
        roads.extend(Road(points, kind, extent, properties.get('kind_detail', ''), properties.get('is_tunnel') is True,
                          properties.get('is_bridge') is True) for points in decode_lines(geometry))
  if 'road' in names and 'roads' not in names:  # Mapbox's layers: the tile is there, its roads cannot be read
    raise ValueError("Tiles of an unsupported kind")
  return roads
