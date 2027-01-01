"""Parallax V4.4.8a: a small network beside comma's big Springbok model (commaai/openpilot 7c87f66, openpilot/selfdrive/modeld/parallax,
MIT license). heads/, context/, vision/, audio.py, mapinput.py and navinput.py are comma's files, unchanged (vision/sidenet.py: a part of it).
network.py runs them, drive.py is the phone's side.

It reads the big model's camera features, which the model's ONNX file must give out: s20/jetson/parallax_model.py makes that file on
the server from comma's own."""

PARALLAX_VERSION = 'V4.4.8a'
PARALLAX_SHA = '74830595ed4276e9b897b3a38bb214f93fa58e684e1d1ccd3ee47241813e8be9'  # that ONNX file
PARALLAX_NAME = 'Springbok Parallax'
PARALLAX_BYTES = 766236295  # its size, without which the server does not make it ready
WIDTH = 22040  # its output row: 18452 as comma's, 4 of nothing, 128 x 24 early camera cells, 512 summary
EARLY_AT, SUMMARY_AT = 18456, 18456 + 128 * 24
VISUAL = slice(2066, 18450)  # the hidden state, which the server sends only when asked for it (Flag.WANT_HIDDEN)

# ParallaxMode; from SPEED on it drives, until the button on the driving screen turns it off for the drive (selfdrive/controls/lib/parallax_pilot.py)
OFF, RECORD, SPEED, STEER, AUTO = range(5)
