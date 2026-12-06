package s20cam;

import android.graphics.ImageFormat;
import android.graphics.Rect;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.params.StreamConfigurationMap;
import android.util.Size;

/**
 * Make an S20 camera look like a comma camera: frames of outW x outH whose focal length is `focal` px with the
 * optical center in the middle, so openpilot's existing camera config and compiled warps apply unchanged.
 * A sensor crop (digital zoom) narrows the field of view when the lens is wider than wanted; when it is narrower,
 * the whole sensor is scaled down and the frame gets a black border.
 * The capture may be larger than the frame (a 4:3 output for comma's 1928x1208): its part around the optical center
 * (cut) goes into the frame, so a 16:9 capture's black bands above and below are not needed.
 */
final class Plan {
  final String id;
  final int capW, capH, outW, outH, offX, offY;
  final int cutX, cutY, cutW, cutH;  // the part of the capture that goes into the frame (all of it when it fits)
  final Rect crop;
  final float focal;  // actual focal length of the output frame

  private Plan(String id, int capW, int capH, Rect crop, int outW, int outH, int offX, int offY, float focal,
               int cutX, int cutY, int cutW, int cutH) {
    this.id = id; this.capW = capW; this.capH = capH; this.crop = crop;
    this.outW = outW; this.outH = outH; this.offX = offX; this.offY = offY; this.focal = focal;
    this.cutX = cutX; this.cutY = cutY; this.cutW = cutW; this.cutH = cutH;
  }

  static Plan make(String id, CameraCharacteristics c, int outW, int outH, float wantFocal) {
    return make(id, c, outW, outH, wantFocal, 1f, outW / 2f, outH / 2f);
  }

  /**
   * fxScale: the HAL's real focal length over the calibration's (a HAL whose output is narrower or wider than
   * android.lens.intrinsicCalibration says; 1 when it matches). (tcx, tcy): where the optical center goes in the frame
   * (the middle for comma's road camera; the comma 3 wide camera's own optical center is off the middle).
   */
  static Plan make(String id, CameraCharacteristics c, int outW, int outH, float wantFocal, float fxScale, float tcx, float tcy) {
    Rect act = c.get(CameraCharacteristics.SENSOR_INFO_ACTIVE_ARRAY_SIZE);
    float[] in = intrinsics(c);
    StreamConfigurationMap map = c.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP);
    Size[] sizes = map.getOutputSizes(ImageFormat.YUV_420_888);
    int[] wh = new int[2 * sizes.length];
    for (int i = 0; i < sizes.length; i++) { wh[2 * i] = sizes[i].getWidth(); wh[2 * i + 1] = sizes[i].getHeight(); }
    int[] p = solve(act.left, act.top, act.width(), act.height(), in[0], in[1], in[2], wh, outW, outH, wantFocal, fxScale, tcx, tcy);
    if (p == null) throw new IllegalStateException("camera " + id + ": no YUV size fits " + outW + "x" + outH);
    return new Plan(id, p[0], p[1], new Rect(p[2], p[3], p[4], p[5]), outW, outH, p[6], p[7], Float.intBitsToFloat(p[12]), p[8], p[9], p[10], p[11]);
  }

  /**
   * make()'s arithmetic on the camera's numbers alone (no Android classes, so a PC test runs it next to the native
   * bridge's plan.h, which must give the same numbers): {capW, capH, crop left, top, right, bottom, offX, offY, cutX,
   * cutY, cutW, cutH, focal's float bits}, or null when no size fits. sizes: YUV_420_888 output sizes, w,h pairs.
   */
  static int[] solve(int actLeft, int actTop, int actW, int actH, float fx0, float cx, float cy, int[] sizes, int outW, int outH,
                     float wantFocal, float fxScale, float tcx, float tcy) {
    float fx = fx0 * fxScale;
    // sensor pixels per output pixel that gives the wanted focal length; capture as much of the frame as fits
    float scale = fx / wantFocal;
    int bestW = -1, bestH = -1; float bestCover = -1;
    for (int i = 0; i + 1 < sizes.length; i += 2) {
      int sw = sizes[i], sh = sizes[i + 1];
      // up to twice the frame: a larger (4:3) capture is cut to the frame instead of leaving bands
      if (sw > 2 * outW || sh > 2 * outH || sw % 2 != 0 || sh % 2 != 0) continue;
      float cropW = sw * scale, cropH = sh * scale;
      float fit = Math.min(1f, Math.min(actW / cropW, actH / cropH));  // <1: sensor too small, must shrink
      // the part of the frame it fills (exact focal first), then the smaller capture
      float filled = Math.min(sw * fit, outW) * Math.min(sh * fit, outH);
      float cover = filled - Math.abs(fit - 1f) * 1e5f - sw * (float) sh * 1e-4f;
      if (cover > bestCover) { bestCover = cover; bestW = sw; bestH = sh; }
    }
    if (bestW < 0) return null;
    float cropW = bestW * scale, cropH = bestH * scale;
    float fit = Math.min(1f, Math.min(actW / cropW, actH / cropH));
    cropW *= fit; cropH *= fit;
    // center the crop on the optical center, kept inside the sensor
    int x0 = Math.round(Math.max(0, Math.min(actW - cropW, cx - cropW / 2)));
    int y0 = Math.round(Math.max(0, Math.min(actH - cropH, cy - cropH / 2)));
    float outPerSensor = bestW / cropW;
    float focal = fx * outPerSensor;
    // place the image so the optical center lands at (tcx, tcy)
    float ocx = (cx - x0) * outPerSensor, ocy = (cy - y0) * outPerSensor;
    int capW = bestW, capH = bestH;
    // the part of the capture in the frame: all of it, or the frame's size around the optical center (even offsets)
    int cutW = Math.min(capW, outW) & ~1, cutH = Math.min(capH, outH) & ~1;
    int cutX = Math.max(0, Math.min(capW - cutW, Math.round(ocx - tcx))) & ~1;
    int cutY = Math.max(0, Math.min(capH - cutH, Math.round(ocy - tcy))) & ~1;
    float ocxCut = ocx - cutX, ocyCut = ocy - cutY;
    // even, like the cut: the chroma's U,V pairs and rows stay whole
    int offX = Math.max(0, Math.min(outW - cutW, Math.round(tcx - ocxCut))) & ~1;
    int offY = Math.max(0, Math.min(outH - cutH, Math.round(tcy - ocyCut))) & ~1;
    return new int[] {capW, capH, actLeft + x0, actTop + y0, actLeft + x0 + Math.round(cropW), actTop + y0 + Math.round(cropH),
                      offX, offY, cutX, cutY, cutW, cutH, Float.floatToIntBits(focal)};
  }

  /** fx, cx, cy in active-array pixels (the calibration when the camera has one, else from the lens and sensor size) */
  static float[] intrinsics(CameraCharacteristics c) {
    Rect act = c.get(CameraCharacteristics.SENSOR_INFO_ACTIVE_ARRAY_SIZE);
    float[] k = c.get(CameraCharacteristics.LENS_INTRINSIC_CALIBRATION);  // fx, fy, cx, cy, s in active-array pixels
    float fx = k != null && k[0] > 0 ? k[0] : focalFromLens(c, act);
    float cx = k != null && k[2] > 0 ? k[2] : act.width() / 2f, cy = k != null && k[3] > 0 ? k[3] : act.height() / 2f;
    return new float[] {fx, cx, cy};
  }

  private static float focalFromLens(CameraCharacteristics c, Rect act) {
    float f = c.get(CameraCharacteristics.LENS_INFO_AVAILABLE_FOCAL_LENGTHS)[0];
    return f / c.get(CameraCharacteristics.SENSOR_INFO_PHYSICAL_SIZE).getWidth() * act.width();
  }

  @Override public String toString() {
    String cut = cutW < capW || cutH < capH ? String.format(" (its %dx%d at %d,%d)", cutW, cutH, cutX, cutY) : "";
    return String.format("camera %s: capture %dx%d of sensor %s%s -> %dx%d frame at (%d,%d), focal %.1f px",
        id, capW, capH, crop.toShortString(), cut, outW, outH, offX, offY, focal);
  }
}
