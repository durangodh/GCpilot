#pragma once

#include <QPainter>

// a small four-lamp light (red, yellow, left arrow, green) at the top middle with the traffic light stop / go's signal:
// the nav app's signal for ego's way (longitudinalPlan.navSignal) first, else the driving model's plan
// (longitudinalPlan.trafficState: red where it plans a stop, green where it plans to go). Nothing when neither has one.
// Below it what the road camera sees (longitudinalPlan.cameraSignal, SignalCamera): one lamp, and what the car does by it.
void drawTrafficLight(QPainter &p, int center_x, int top);
