#pragma once

#include <QPainter>

// a small four-lamp light (red, yellow, left arrow, green) at the top middle, as the reference fork shows its signal:
// the nav app's signal for ego's way (longitudinalPlan.navSignal) first, else the camera detector's (s20/tld, with
// TldDisplay on), else the driving model's plan (longitudinalPlan.trafficState: red where it plans a stop, green
// where it plans to go). Nothing when none has one. With TldDisplay on, "getting ready" / "not working" under it
// while the detector has no answer yet (a look can take over a second on the CPU, the first one minutes) or failed.
void drawTrafficLight(QPainter &p, int center_x, int top);
