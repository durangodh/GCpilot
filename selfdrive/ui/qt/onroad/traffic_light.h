#pragma once

#include <QPainter>

// the traffic light s20/tld/tld.py sees (/dev/shm/s20tld.json), drawn as a small light at the top middle:
// nothing when the feature is off, nothing is seen or the file is over 1.5 s old
void drawCameraTrafficLight(QPainter &p, int center_x, int top);
