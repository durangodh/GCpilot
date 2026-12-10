#pragma once

#include <QImage>
#include <QPainter>
#include <QPixmap>
#include <QPolygonF>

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

private:
  int width() const { return surface.width(); }
  int height() const { return surface.height(); }
  QRect surface;

  void readParams();
  void drawLaneLines(QPainter &p, const GlbModelData &model);
  void drawLead(QPainter &p, const GlbModelData &model);
  void updateNavi();
  void drawNaviPanel(QPainter &p);
  void drawMainHud(QPainter &p);
  void drawDeviceState(QPainter &p);
  void drawSpeedLimit(QPainter &p);
  void drawInfoLine(QPainter &p);
  void drawInfoLineContent(QPainter &p);
  void drawBottomLine(QPainter &p);
  void drawSteerModeDot(QPainter &p, const QPoint &c);
  void drawBottomLineContent(QPainter &p);
  void drawBottomIcons(QPainter &p);
  void drawBcanBlinker(QPainter &p);
  void textAnimStart(int x, int y, const QString &text, int size, const QColor &color, bool enabled);
  void drawTextAnim(QPainter &p);

  QPixmap ic_speed_bg;
  QPixmap ic_speed_bump;
  QPixmap ic_turn_l, ic_turn_r, ic_turn_u, ic_fork_l, ic_fork_r;

  int blink_timer = 0;
  uint64_t param_read_at = 0;
  bool noo_enabled = false;
  int steer_mode = 0;  // UseLanelines: 0 e2e, 1 lane lines, 2 auto
  int bump_speed = 35;
  int show_gear_animation = 1;
  int show_left_hud = 1;
  int show_navi_panel = 1;
  int show_path_status_color = 1;

  // the nav app's guidance (s20navid's /dev/shm/s20navi_guide.json), read twice a second
  uint64_t navi_last_read = 0;
  uint64_t navi_updated_at = 0;
  uint64_t navi_guidance_updated_at = 0;
  QString navi_road;
  QString navi_instruction;
  QString navi_next_instruction;
  int navi_distance = -1;
  int navi_turn_type = 0;
  int navi_remain_distance = -1;
  int navi_remain_time = -1;
  int navi_speed_limit = 0;
  QString navi_safety_description;
  QRect navi_panel_rect;  // where the navi panel was drawn this frame (empty when not)

  float lead_box_w = 0.0f, lead_box_x = 0.0f, lead_box_y = 0.0f;  // lead frame EMA

  // low-frequency text layers, redrawn 5 times a second like g_blinker's
  QImage info_cache, bottom_cache, device_state_cache;
  uint64_t info_last_render = 0, bottom_last_render = 0, device_state_last_render = 0;

  // the gear popup (g_blinker drawTextAnim)
  uint64_t anim_start = 0;
  int anim_x = 0, anim_y = 0, anim_size = 0;
  QString anim_text;
  QColor anim_color = QColor(255, 255, 255, 255);
  QString gear_str_last;

  QString bottom_font_text;
  int bottom_font_width = 0;
  int bottom_font_size = 34;
};
