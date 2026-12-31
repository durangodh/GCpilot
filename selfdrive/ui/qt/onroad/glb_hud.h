#pragma once

#include <QImage>
#include <QPainter>
#include <QPixmap>
#include <QPolygonF>

#include <memory>

#include "msgq/visionipc/visionipc_client.h"
#include "selfdrive/ui/ui.h"

// GC pilot: the model's lines and leads in screen pixels for the g_blinker driving screen (ModelRenderer fills it
// when S20GlbOnroad is on, with g_blinker's path width and length, see ModelRenderer::updateGlb)
struct GlbModelData {
  bool valid = false;
  QPolygonF lane_lines[4];
  float lane_line_probs[4] = {};
  QPolygonF road_edges[2];
  float road_edge_stds[2] = {};
  // ModelRenderer's order: the right edge far -> near, then the left edge near -> far
  QPolygonF track;
  // the tyre track (TiphTech c3 drawLaneCenterIndicator): the path 0.9 m each side up to the model's lead
  // (leadsV3[0] prob > 0.5, 3-40 m) else 40 m, same order as track; the car's offset from the lane centre
  QPolygonF tire;
  bool lane_valid = false;
  float lane_offset_m = 0.f;  // + : the car is left of the lane centre
  float lane_danger = 0.f;    // |offset| / (lane width / 2 - 0.9 m): 0 centre, 1 on the line
  bool lead_status[2] = {};
  bool lead_radar[2] = {};
  QPointF lead_left[2], lead_right[2];  // the lead's back, 1.2 m left / right of it
  float lead_radar_dist = 0.f;          // leadOne's distance when the radar has it
  float lead_vision_dist = 0.f;         // the model's lead (leadsV3[0], prob > 0.5)
};

// GC pilot: g_blinker's EON driving screen (its selfdrive/ui/qt/onroad.cc NvgWindow::drawHud and onroad_navi.inc),
// layout, sizes, colours and fonts in its pixels (2160x1080 with the 20 px border, as this screen), fed from this
// ROM's messages and the nav / blinker files in /dev/shm. S20GlbOnroad 0 brings back CustomHudRenderer.
class GlbHudRenderer {
public:
  GlbHudRenderer();
  void draw(QPainter &p, const QRect &rect, const GlbModelData &model);
  // the car between the tyre pressures in the left panel: a tap there starts / stops the screen recording
  static QRect recordButtonRect();
  // the driving personality button in the left panel's bottom right: a tap steps SPORT -> NORMAL -> ECO
  static QRect personalityButtonRect();
  static void cyclePersonality();
  // the Parallax button under the Jetson box: a tap turns it on / off
  static QRect parallaxButtonRect();
  static void toggleParallax();
  // the border's colour (opaque): grey disengaged, the speed's neon cyan engaged / overriding, orange for a prompt, red for a
  // critical alert; the steering wheel's circle wears it too
  static QColor statusColor(const UIState &s);

private:
  int width() const { return surface.width(); }
  int height() const { return surface.height(); }
  QRect surface;

  void readParams();
  void drawParallax(QPainter &p);
  void drawLaneLines(QPainter &p, const GlbModelData &model);
  void drawLead(QPainter &p, const GlbModelData &model);
  void drawTireTrack(QPainter &p, const GlbModelData &model);
  void updateNavi();
  void drawNaviPanel(QPainter &p);
  void drawMainHud(QPainter &p);
  void drawSpeedLimit(QPainter &p, const QPoint &origin);
  void drawInfoLine(QPainter &p);
  void drawInfoLineContent(QPainter &p);
  void drawExternalModel(QPainter &p, const QRect &box);
  void drawBottomIcons(QPainter &p);
  void textAnimStart(int x, int y, const QString &text, int size, const QColor &color, bool enabled, int from_size = 350);
  void drawTextAnim(QPainter &p);

  QPixmap ic_speed_bg;
  QPixmap ic_brand;
  QPixmap ic_speed_bump;
  QPixmap ic_wheel;  // the HUD app's steering wheel picture
  QPixmap ic_turn_l, ic_turn_r, ic_turn_u, ic_fork_l, ic_fork_r;

  int blink_timer = 0;
  uint64_t param_read_at = 0;
  bool atc_enabled = false;
  int bump_speed = 35;
  int show_gear_animation = 1;
  int show_left_hud = 1;
  int show_navi_panel = 1;
  int show_path_status_color = 1;
  bool external_model = false;        // JetlinkAddress is set
  std::string external_model_status;  // JetlinkStatus
  int parallax_mode = 0;              // ParallaxMode
  bool parallax_on = false;           // ParallaxOn
  bool external_fresh = false;        // the server's sensors below came in the last 3 s
  double external_temp = -1, external_power = -1;  // C, W; -1: not sent
  float vehicle_gps_acc = -1.f;       // m, of the vehicle GPS the HUD phone's nav app uses; -1: it does not come
  QString external_name;               // the model, by the server; empty: not said


  // the nav app's guidance (s20navid's /dev/shm/s20navi_guide.json), read twice a second
  uint64_t navi_last_read = 0;
  uint64_t navi_updated_at = 0;
  uint64_t navi_guidance_updated_at = 0;
  uint64_t navi_vehicle_updated_at = 0;  // the vehicle stream (road name): free driving with no route
  QString navi_road;
  QString navi_instruction;
  QString navi_next_instruction;
  int navi_distance = -1;
  int navi_turn_type = 0;
  int navi_remain_distance = -1;
  int navi_remain_time = -1;
  int navi_speed_limit = 0;
  QString navi_safety_description;

  // the lead frames' width and centre, eased 1/6 a frame and kept when a lead is gone, as ichiropilot's leadcar_lockon
  // (0 width: not seen yet)
  float lead_box_w = 0.0f, lead_box_x = 0.0f, lead_box_y = 0.0f;
  float lead2_box_w = 0.0f, lead2_box_x = 0.0f, lead2_box_y = 0.0f;
  // ichiropilot's lock-on extras: the lead's acceleration meter and the lines to the screen's top corners
  float lead_a_disp = 0.0f;                                   // the lead's acceleration, eased 1/10 a frame
  float lead_line_from[2] = {-1.f, -1.f}, lead_line_to[2] = {-1.f, -1.f};  // eased 1/20 a frame (-1: not seen yet)

  // low-frequency text layers, redrawn 5 times a second like g_blinker's
  QImage info_cache;
  uint64_t info_last_render = 0;
  QImage external_cache;
  uint64_t external_last_render = 0;

  // the gear popup (g_blinker drawTextAnim)
  uint64_t anim_start = 0;
  int anim_x = 0, anim_y = 0, anim_size = 0, anim_from_size = 350;
  QString anim_text;
  QColor anim_color = QColor(255, 255, 255, 255);
  QString gear_str_last;
  int pers_last = -1;  // the personality last drawn: a change pops its name up into the button
  int pers_param = -1;  // the LongitudinalPersonality setting, read once a second (the screen test runs no selfdrived)

};
