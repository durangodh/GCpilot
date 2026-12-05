package s20cam;

import android.media.Image;
import android.media.MediaCodec;
import android.media.MediaCodecInfo;
import android.media.MediaFormat;
import android.media.MediaMuxer;
import android.net.LocalServerSocket;
import android.net.LocalSocket;
import android.os.ParcelFileDescriptor;
import android.os.SharedMemory;
import android.os.StatFs;
import android.system.Os;

import java.io.File;
import java.io.FileDescriptor;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.text.SimpleDateFormat;
import java.util.Arrays;
import java.util.Date;
import java.util.Locale;

/**
 * The road camera recorded as video (the S20RoadVideo setting) on the phone's hardware video encoder (MediaCodec), for
 * the chroot's s20/camerad/roadvideo.py, which sends the road frames openpilot gets (VisionIPC) through shared memory:
 * no encoding on the CPU, one copy on each side.
 *
 * Socket @s20cam-rec (abstract unix, little endian), one client at a time:
 *   client hello  20 bytes: 'S20V', 0, width, height, frames per second
 *   reply         16 bytes: 'S20V', 2, slots, slot size, with the shared memory's fd (slots of NV12 frames,
 *                 width x height, rows without padding)
 *   client frame  24 bytes: 'S20V', 1, slot, 0, int64 timestamp (ns)
 *   reply          8 bytes: 'S20V', slot (done with it)
 * Files: DCIM/GCpilot/yyyyMMdd_HHmmss.mp4 on the phone's storage, one a minute (H.265, else H.264), the oldest deleted
 * to keep at most 30 GB and at least 15 % (8 GB) of the storage free. The open minute is lost if the power goes.
 */
public final class Recorder {
  private Recorder() {}
  static final String SOCK = "s20cam-rec";
  static final int MAGIC = 0x56303253;  // "S20V"
  static final int SLOTS = 3;
  static final long SEGMENT_US = 60_000_000L;
  static final int BITRATE = 8_000_000;
  static final long MAX_TOTAL = 30L << 30;
  static final long MIN_FREE = 8L << 30;
  static final double MIN_FREE_FRACTION = 0.15;
  static final String[] DIRS = {"/storage/emulated/0/DCIM/GCpilot", "/data/media/0/DCIM/GCpilot"};
  private static boolean started;

  /** the socket server, on a thread of its own (the camera bridge calls it once) */
  public static synchronized void start() {
    if (started) return;
    started = true;
    Thread t = new Thread(Recorder::serve, "s20cam-rec");
    t.setDaemon(true);
    t.start();
  }

  private static void serve() {
    try (LocalServerSocket ss = new LocalServerSocket(SOCK)) {
      Log.i("rec: road video on @" + SOCK);
      while (true) {
        LocalSocket c = ss.accept();
        try {
          session(c);
        } catch (Throwable t) {
          Log.w("rec: " + t);
        } finally {
          try { c.close(); } catch (Exception ignored) {}
        }
      }
    } catch (Exception e) {
      Log.w("rec: socket @" + SOCK + ": " + e);
    }
  }

  private static boolean readFully(InputStream in, byte[] b) throws java.io.IOException {
    int got = 0;
    while (got < b.length) {
      int k = in.read(b, got, b.length - got);
      if (k < 0) return false;
      got += k;
    }
    return true;
  }

  private static void session(LocalSocket c) throws Exception {
    InputStream in = c.getInputStream();
    OutputStream out = c.getOutputStream();
    byte[] hello = new byte[20];
    if (!readFully(in, hello)) return;
    ByteBuffer h = ByteBuffer.wrap(hello).order(ByteOrder.LITTLE_ENDIAN);
    int magic = h.getInt(), type = h.getInt(), w = h.getInt(), hgt = h.getInt(), fps = h.getInt();
    if (magic != MAGIC || type != 0 || w <= 0 || hgt <= 0 || (w & 1) != 0 || (hgt & 1) != 0 || w * hgt > 4096 * 2304) {
      Log.w("rec: bad hello");
      return;
    }
    int slotSize = w * hgt * 3 / 2;
    Encoder enc = new Encoder(w, hgt, Math.max(1, Math.min(fps, 60)));
    try (SharedMemory shm = SharedMemory.create("s20rec", slotSize * SLOTS)) {
      ByteBuffer map = shm.mapReadWrite();
      try {
        record(c, in, out, enc, map, slotSize, fdOf(shm));
      } finally {
        SharedMemory.unmap(map);
      }
    } finally {
      enc.close();
      Log.i("rec: stopped (" + enc.frames + " frames, " + enc.dropped + " dropped)");
    }
  }

  private static void record(LocalSocket c, InputStream in, OutputStream out, Encoder enc, ByteBuffer map, int slotSize,
                             ParcelFileDescriptor fd) throws Exception {
    // the shared memory goes with the reply
    ByteBuffer r = ByteBuffer.allocate(16).order(ByteOrder.LITTLE_ENDIAN);
    r.putInt(MAGIC).putInt(2).putInt(SLOTS).putInt(slotSize);
    try (ParcelFileDescriptor pfd = fd) {
      c.setFileDescriptorsForSend(new FileDescriptor[]{pfd.getFileDescriptor()});
      out.write(r.array());
      out.flush();
      c.setFileDescriptorsForSend(null);
    }
    Log.i("rec: recording " + enc.w + "x" + enc.h + " (" + enc.mime + ")");
    byte[] fr = new byte[24];
    ByteBuffer rel = ByteBuffer.allocate(8).order(ByteOrder.LITTLE_ENDIAN);
    while (readFully(in, fr)) {
      ByteBuffer f = ByteBuffer.wrap(fr).order(ByteOrder.LITTLE_ENDIAN);
      if (f.getInt() != MAGIC || f.getInt() != 1) break;
      int slot = f.getInt();
      f.getInt();
      long ts = f.getLong();
      if (slot < 0 || slot >= SLOTS) break;
      enc.frame(map, slot * slotSize, ts);
      rel.clear();
      rel.putInt(MAGIC).putInt(slot);
      out.write(rel.array());
      out.flush();
      enc.drain(false);
    }
  }

  /** a dup of the shared memory's fd (SharedMemory writes it to a parcel; getFd is not public) */
  private static ParcelFileDescriptor fdOf(SharedMemory shm) {
    android.os.Parcel p = android.os.Parcel.obtain();
    try {
      shm.writeToParcel(p, 0);
      p.setDataPosition(0);
      return p.readFileDescriptor();
    } finally {
      p.recycle();
    }
  }

  /** the storage folder for the files: the phone's shared storage (seen by its file apps and over USB) */
  static File dir() {
    for (String d : DIRS) {
      File f = new File(d);
      if ((f.isDirectory() || f.mkdirs()) && f.canWrite()) {
        if (d.startsWith("/data/media/")) owned(f.getPath(), 0775);
        return f;
      }
    }
    return null;
  }

  /** a file written straight to /data/media (as root): the storage's owner, so file apps and USB can read it */
  static void owned(String path, int mode) {
    if (!path.startsWith("/data/media/")) return;
    try { Os.chown(path, 1023, 1023); Os.chmod(path, mode); } catch (Exception ignored) {}
  }

  /** the oldest files go until the folder is within MAX_TOTAL and the storage has its free space; false: no room */
  static boolean makeRoom(File dir) {
    File[] fs = dir.listFiles((d, n) -> n.endsWith(".mp4"));
    if (fs == null) fs = new File[0];
    Arrays.sort(fs, (a, b) -> a.getName().compareTo(b.getName()));
    long total = 0;
    for (File f : fs) total += f.length();
    StatFs st = new StatFs(dir.getPath());
    long free = st.getAvailableBytes(), minFree = Math.max(MIN_FREE, (long) (st.getTotalBytes() * MIN_FREE_FRACTION));
    for (int i = 0; i < fs.length && (total > MAX_TOTAL || free < minFree); i++) {
      long l = fs[i].length();
      if (fs[i].delete()) {
        total -= l;
        free += l;
        Log.i("rec: deleted " + fs[i].getName());
      }
    }
    return free >= minFree;
  }

  static final class Encoder {
    final int w, h;
    String mime = "none";
    private MediaCodec codec;
    private MediaFormat outFormat;
    private MediaMuxer muxer;
    private String file;
    private int track = -1;
    private long segStartUs, t0 = -1, lastPts = -1;
    private int chroma = -1;  // the encoder's input chroma: 0 NV12, 1 NV21 (interleaved), 2 planar
    private final MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();
    private byte[] uvRow, uRow, vRow;
    long frames, dropped;
    private boolean noRoomLogged;

    Encoder(int w, int h, int fps) {
      this.w = w;
      this.h = h;
      for (String m : new String[]{MediaFormat.MIMETYPE_VIDEO_HEVC, MediaFormat.MIMETYPE_VIDEO_AVC}) {
        MediaCodec cd = null;
        try {
          cd = MediaCodec.createEncoderByType(m);
          MediaFormat f = MediaFormat.createVideoFormat(m, w, h);
          f.setInteger(MediaFormat.KEY_COLOR_FORMAT, MediaCodecInfo.CodecCapabilities.COLOR_FormatYUV420Flexible);
          f.setInteger(MediaFormat.KEY_BIT_RATE, BITRATE);
          f.setInteger(MediaFormat.KEY_FRAME_RATE, fps);
          f.setInteger(MediaFormat.KEY_I_FRAME_INTERVAL, 1);
          f.setInteger(MediaFormat.KEY_BITRATE_MODE, MediaCodecInfo.EncoderCapabilities.BITRATE_MODE_VBR);
          cd.configure(f, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE);
          cd.start();
          codec = cd;
          mime = m + " " + cd.getName();
          return;
        } catch (Exception e) {
          Log.w("rec: encoder " + m + ": " + e);
          if (cd != null) try { cd.release(); } catch (Exception ignored) {}
        }
      }
      throw new IllegalStateException("no video encoder");
    }

    /** one NV12 frame from the shared memory to the encoder */
    void frame(ByteBuffer map, int base, long tsNs) {
      if (t0 < 0) t0 = tsNs;
      long pts = (tsNs - t0) / 1000;
      if (pts <= lastPts) { dropped++; return; }
      int i = codec.dequeueInputBuffer(20_000);
      if (i < 0) { dropped++; return; }
      Image img = codec.getInputImage(i);
      if (img == null) {  // no image access: the buffer as tight NV12
        ByteBuffer ib = codec.getInputBuffer(i);
        ByteBuffer src = map.duplicate();
        int n = Math.min(ib.remaining(), w * h * 3 / 2);
        src.position(base).limit(base + n);
        ib.put(src);
      } else {
        copy(map, base, img);
      }
      codec.queueInputBuffer(i, 0, w * h * 3 / 2, pts, 0);
      lastPts = pts;
      frames++;
    }

    private void copy(ByteBuffer map, int base, Image img) {
      Image.Plane[] p = img.getPlanes();
      ByteBuffer src = map.duplicate();
      ByteBuffer yb = p[0].getBuffer();
      int ys = p[0].getRowStride();
      for (int r = 0; r < h; r++) {
        src.clear();
        src.position(base + r * w).limit(base + r * w + w);
        yb.position(r * ys);
        yb.put(src);
      }
      ByteBuffer ub = p[1].getBuffer(), vb = p[2].getBuffer();
      int us = p[1].getRowStride(), vs = p[2].getRowStride(), uvBase = base + w * h, ch = h / 2;
      if (chroma < 0) {
        if (p[1].getPixelStride() == 2 && p[2].getPixelStride() == 2) {
          // U and V interleaved in one buffer: which comes first (the U and V views overlap)
          ub.put(1, (byte) 7);
          vb.put(0, (byte) 9);
          chroma = ub.get(1) == 9 ? 0 : 1;
        } else {
          chroma = 2;
        }
        Log.i("rec: encoder input chroma " + new String[]{"NV12", "NV21", "planar"}[chroma] + ", row strides " + ys + "/" + us + "/" + vs);
      }
      if (chroma == 0) {
        // the U view ends at the last U: its last row takes one byte less, the last V goes through the V view
        for (int r = 0; r < ch; r++) {
          int n = r == ch - 1 ? w - 1 : w;
          src.clear();
          src.position(uvBase + r * w).limit(uvBase + r * w + n);
          ub.position(r * us);
          ub.put(src);
        }
        vb.put(vb.limit() - 1, map.get(uvBase + ch * w - 1));
      } else if (chroma == 1) {
        // V first: the rows go in one byte on (each U lands one chroma pixel to the left: not visible)
        for (int r = 0; r < ch; r++) {
          src.clear();
          src.position(uvBase + r * w + 1).limit(uvBase + r * w + w);
          vb.position(r * vs);
          vb.put(src);
        }
      } else {
        if (uvRow == null) { uvRow = new byte[w]; uRow = new byte[w / 2]; vRow = new byte[w / 2]; }
        int up = p[1].getPixelStride(), vp = p[2].getPixelStride();
        for (int r = 0; r < ch; r++) {
          src.clear();
          src.position(uvBase + r * w);
          src.get(uvRow);
          for (int k = 0; k < w / 2; k++) { uRow[k] = uvRow[2 * k]; vRow[k] = uvRow[2 * k + 1]; }
          if (up == 1 && vp == 1) {
            ub.position(r * us); ub.put(uRow);
            vb.position(r * vs); vb.put(vRow);
          } else {
            for (int k = 0; k < w / 2; k++) { ub.put(r * us + k * up, uRow[k]); vb.put(r * vs + k * vp, vRow[k]); }
          }
        }
      }
    }

    /** encoded frames to the file; a new file at the first key frame after a minute */
    void drain(boolean eos) {
      int idle = 0;
      while (true) {
        int o = codec.dequeueOutputBuffer(info, eos ? 10_000 : 0);
        if (o == MediaCodec.INFO_TRY_AGAIN_LATER) {
          if (!eos || ++idle > 100) return;
          continue;
        }
        if (o == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) { outFormat = codec.getOutputFormat(); continue; }
        if (o < 0) continue;
        ByteBuffer b = codec.getOutputBuffer(o);
        boolean config = (info.flags & MediaCodec.BUFFER_FLAG_CODEC_CONFIG) != 0;
        if (!config && info.size > 0 && outFormat != null && b != null) {
          boolean key = (info.flags & MediaCodec.BUFFER_FLAG_KEY_FRAME) != 0;
          if (key && (muxer == null || info.presentationTimeUs - segStartUs >= SEGMENT_US)) segment(info.presentationTimeUs);
          if (muxer != null) {
            b.position(info.offset);
            b.limit(info.offset + info.size);
            try { muxer.writeSampleData(track, b, info); } catch (Exception e) { Log.w("rec: write: " + e); closeMuxer(); }
          }
        }
        codec.releaseOutputBuffer(o, false);
        if ((info.flags & MediaCodec.BUFFER_FLAG_END_OF_STREAM) != 0) return;
      }
    }

    private void segment(long pts) {
      closeMuxer();
      File d = dir();
      if (d == null || !makeRoom(d)) {
        if (!noRoomLogged) Log.w("rec: no folder or no free space for the road video");
        noRoomLogged = true;
        return;
      }
      noRoomLogged = false;
      String name = new SimpleDateFormat("yyyyMMdd_HHmmss", Locale.US).format(new Date()) + ".mp4";
      try {
        file = new File(d, name).getPath();
        muxer = new MediaMuxer(file, MediaMuxer.OutputFormat.MUXER_OUTPUT_MPEG_4);
        track = muxer.addTrack(outFormat);
        muxer.start();
        segStartUs = pts;
      } catch (Exception e) {
        Log.w("rec: " + name + ": " + e);
        muxer = null;
      }
    }

    private void closeMuxer() {
      if (muxer == null) return;
      try { muxer.stop(); } catch (Exception e) { Log.w("rec: close: " + e); }
      try { muxer.release(); } catch (Exception ignored) {}
      muxer = null;
      owned(file, 0664);
    }

    void close() {
      try {
        int i = codec.dequeueInputBuffer(50_000);
        if (i >= 0) {
          codec.queueInputBuffer(i, 0, 0, lastPts + 1, MediaCodec.BUFFER_FLAG_END_OF_STREAM);
          drain(true);
        }
      } catch (Exception e) {
        Log.w("rec: end: " + e);
      }
      closeMuxer();
      try { codec.stop(); } catch (Exception ignored) {}
      try { codec.release(); } catch (Exception ignored) {}
    }
  }
}
