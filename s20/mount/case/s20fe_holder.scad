// Galaxy S20 FE holder for openpilot on the EON magnetic mount, for resin printing (2.5 mm walls).
// Landscape, screen to the driver, rear camera to the road. The phone (battery out) lies inside a tray: its back 10 mm
// over a 2.5 mm back plate (thermal pad + a small heatsink in between), its bottom edge and both ends closed under 2 mm
// lips (the end pieces are the covers that hold it), its top edge open between them (side buttons). A 60 mm fan is screwed to the back plate's outside over its air hole; the back plate is open
// only there and in front of the lenses.
// Three pieces (each fits a 120 x 67 x 76 mm resin printer standing on its joint face): the two ends slide onto the
// phone's ends, the middle one (EON post) between them; each joint is held by two M3 x 12 bolts along the top and
// bottom walls, their heads and nuts in pockets open to the back (they come out again: the phone can be taken out). The EON mount's device piece sits on the top edge: a post under it,
// the tongue in its channel and the fin in its thin slot (from s20fe_mount.scad), its two M3 x 20 bolts through it, the
// tongue and the post into nuts in the post's driver-side face; its magnet face looks up and leans 21.5 deg towards
// the windshield. build.py fills the rest of the neck up to the piece (0.2 mm clear, the piece's way on kept open).
//
// Frame: x up (top edge), y along the phone (the camera end at +y, on the driver's left), z towards the driver
// (back plate's outside at z = 0, the screen at z 21.1).
// Parts: openscad -D 'part="body"' (whole, for checks) | "add" | "cuts" | "eon" (the EON piece where it sits).
// The EON piece's foot pocket and the split into two halves are done by build.py (needs the piece's STL).
part = "body";
eon_piece = "eon_piece.stl";
include <gc_logo.scad>   // the GC pilot logo's strokes (make_gc_logo.py)

/* phone: Galaxy S20 FE */
ph_l = 159.8; ph_w = 74.5; ph_t = 8.4;
c_side = 0.3; c_end = 0.4; c_t = 0.2;     // play per side (first print 0.6 / 0.8 / 0.4 was loose)
/* camera island on the back: from the camera end and from the top edge, size, height */
cam_from_end = 8; cam_from_top = 8; cam_len = 40; cam_h = 20; cam_bump = 1.7; cam_margin = 2;
lens_from_end = [14, 28, 42];             // the three lenses' centres along the island

/* body */
wall = 2.5;        // side and end walls
floor_t = 2.5;     // back plate
gap = 10.0;        // space between the back plate and the phone's back (thermal pad + heatsink)
lip = 1.2;         // lips over the screen's long edges (0.9 mm over the phone)
end_lip = 2.6;     // lips over the screen's ends (the covers, 2.2 mm over the phone): over the bezel only, clear of the front camera
lip_t = 2.0;
ledge = 5.5;       // ledges under the phone's back along both long edges and both ends (solid: the joints' bolts run in them)
r_out = 2.0;       // outer edges rounded
/* fan: 60 mm, its screws 50 mm apart; the hole and the fan clear the camera's view and the EON piece */
fan = 60; fan_t = 15; fan_hole = 57; fan_screw = 50; fan_y = -13;
fan_x = -1.7;   // towards the bottom edge: the fan's side 2.3 mm from the EON piece's foot (x 30.6), which passes it going on
/* the fan sits flat on a fan_w0 thick spacer on the back plate's outside, its face parallel to the plate (tilted 10 deg,
   its edge towards the camera end showed in the ultra-wide camera's view; flat, its far edge is 60 deg off the
   ultra-wide's axis, past the frame's edge). Each M3 nut in a hex pocket in the plate + spacer from the inside of the
   case (put in before the phone; it cannot turn), fan_seat of spacer left under the fan; the bolt from the fan's side:
   its head in the fan's corner, through the fan's near flange and the spacer into the nut (2.5 mm hex key through the
   fan's far hole). fan_tilt > 0 would lift its camera-side edge on a wedge (fan_w0 thick at the USB-side edge) */
fan_tilt = 0; fan_w0 = 2; fan_seat = 2;
fan_d = [0, cos(fan_tilt), -sin(fan_tilt)];      // along the fan's face, USB end -> camera end
fan_n = [0, -sin(fan_tilt), -cos(fan_tilt)];     // the fan's face normal, outwards
fan_o = [fan_x, fan_y - fan / 2, -fan_w0];           // the fan face's USB-side edge middle
function fan_pt(x, s, w) = fan_o + [x, 0, 0] + s * fan_d + w * fan_n;   // fan frame -> case
/* side buttons on the top edge: from the camera end */
btn_from_end = [18, 94];
cover_cam = 20; cover_usb = 80;   // the top edge is covered this far from the case's camera end and USB end, open between (side buttons)
/* USB-C / speaker / mic opening in the USB end wall, vents for the fan's air */
usb_w = 44; usb_h = 6.4;
/* joints between the three pieces: 2 x M3 x 12 each, along y in the top and bottom walls' solid part */
joints_y = [-27.5, 27.5]; bolt_z = 6.0; bolt_l = 12; bolt_chan = 23;   // head channel: head (3) + 20 mm for the hex key
// the head channel is also open to the outside (the outer wall cut away along it, up to its top): a 2.5 mm L key's short
// arm (18 mm) goes into the head and its long arm swings through the back and the side (about 120 deg per grip)
key_open = 3.1;   // the side opening from the bolt's axis up to its top (z bolt_z + key_open)
m3 = 3.4; m3_nut = 5.7;   // nut pockets: M3 nut 5.5 across flats + 0.2 (a wider one lets the nut turn)
/* box on the back at the USB end, one piece with the back plate: inside 26 (along) x 60 (across), 24 deep from the
   phone's back, open to the space behind the phone, closed outside (2.5 mm walls and bottom) */
box_in = [60, 26, 24]; box_wall = 2.5; box_r = 3;

/* EON mount piece (measured, as in s20fe_mount.scad) */
eon_tilt = 21.47; eon_hole_dx = 13.5; eon_hole_a = 10.455; eon_chan_a = [7.2, 15.35]; eon_chan_b = 19.8;
eon_tips_b = 25.6; eon_groove = [13.85, 18.3]; eon_slot_a = [17.25, 19.75]; eon_slot_b = 18.2; eon_slot_w = 27.5;
play = 0.25; tongue_w = 18.6;
o_in_w = 75.3; o_neck = 6.4; o_yout = 11.0; o_mount_x = 80.2; o_zpad = o_in_w + o_neck;

$fn = 48; eps = 0.01;

// derived
hx = ph_w / 2 + c_side;                  // pocket half width (x)
hy = ph_l / 2 + c_end;                   // pocket half length (y)
zb = floor_t + gap;                      // phone's back
zf = zb + ph_t + c_t;                    // phone's front (screen)
ztop = zf + lip_t;                       // body's front face
ox_out = hx + wall;                      // outer half width
oy_out = hy + wall;                      // outer half length
lens_x = ph_w / 2 - cam_from_top - cam_h / 2;
box_y1 = -hy + box_in[1];               // the box's inside: y -hy .. box_y1 (from the phone's USB end), x +-30
box_z0 = zb - box_in[2];                // the inside's bottom (below the back plate); the box's outside is box_wall lower
lens_y = [for (d = lens_from_end) ph_l / 2 - d];
lens_z = zb - cam_bump;
// EON piece: its tongue top (x_base) keeps the piece's foot clear of the fan (x <= 30) and its head 3.9 mm over the
// top wall; the post under it reaches from the phone's back 6.4 mm towards the back plate, the foot goes on through
// the back plate (pocket, build.py) and 5.6 mm past it, towards the windshield, beside the fan
mount_y = 0;
x_base = 44.8;
post_face = zb - o_neck;
post_top = x_base - 1.2;
function eon_y(a) = o_yout + eon_chan_a[0] + play - a;
function eon_z(b) = o_zpad + eon_tips_b + 0.3 - b;
ox = x_base - o_yout; oy = mount_y - o_mount_x; oz = o_zpad + post_face;
module old2new() multmatrix([[0, 1, 0, ox], [1, 0, 0, oy], [0, 0, -1, oz], [0, 0, 0, 1]]) children();

module rbox(p0, p1, r) {   // box with rounded vertical and horizontal edges
  r = min(r, (p1[0] - p0[0]) / 2, (p1[1] - p0[1]) / 2, (p1[2] - p0[2]) / 2);
  hull() for (x = [p0[0] + r, p1[0] - r], y = [p0[1] + r, p1[1] - r], z = [p0[2] + r, p1[2] - r]) translate([x, y, z]) sphere(r = r, $fn = 20);
}
module rcube(pos, size, r) {
  r = min(r, size[0] / 2, size[1] / 2, size[2] / 2);
  translate(pos) hull() for (x = [r, size[0] - r], y = [r, size[1] - r], z = [r, size[2] - r]) translate([x, y, z]) sphere(r = r, $fn = 16);
}

module tongue_old() {
  ty0 = eon_y(eon_chan_a[1] - play);
  rcube([o_mount_x - tongue_w / 2, ty0, o_zpad - 2], [tongue_w, eon_y(eon_chan_a[0] + play) - ty0, eon_z(eon_chan_b + 0.3) - o_zpad + 2], 1);
  rcube([o_mount_x - tongue_w / 2, ty0, o_zpad - 2], [tongue_w, eon_y(eon_groove[0] + play) - ty0, eon_z(eon_groove[1] + 0.3) - o_zpad + 2], 0.6);
  fy0 = eon_y(eon_slot_a[1] - play);
  rcube([o_mount_x - eon_slot_w / 2, fy0, o_zpad - 2], [eon_slot_w, eon_y(eon_slot_a[0] + play) - fy0, eon_z(eon_slot_b + 0.3) - o_zpad + 2], 0.5);
}
module eon_placed_old() {
  b = [0, cos(eon_tilt), sin(eon_tilt)]; a = [0, -sin(eon_tilt), cos(eon_tilt)];
  multmatrix([[-1, 0, 0, o_mount_x + 19.225], [0, -a[1], -a[2], eon_y(0)], [0, -b[1], -b[2], eon_z(0)], [0, 0, 0, 1]]) import(eon_piece);
}

// the tray: back plate, walls, ledges, lips
module body_solid() {
  rbox([-ox_out, -oy_out, 0], [ox_out, oy_out, ztop], r_out);
  // the box on the back (walls and bottom; it overlaps the back plate so they are one piece)
  // its outside edges and corners rounded (box_r); its top runs into the back plate square
  let(x0 = -box_in[0] / 2 - box_wall, x1 = box_in[0] / 2 + box_wall, y0 = -oy_out, y1 = box_y1 + box_wall, z0 = box_z0 - box_wall, z1 = floor_t)
    hull() for (x = [x0 + box_r, x1 - box_r], y = [y0 + box_r, y1 - box_r]) {
      translate([x, y, z0 + box_r]) sphere(r = box_r, $fn = 32);
      translate([x, y, z1 - eps]) cylinder(r = box_r, h = eps, $fn = 32);
    }
}
module body_cuts() {
  // phone pocket (through the front, under the lips) and the air gap under it, inside the ledges
  translate([-hx, -hy, zb]) cube([2 * hx, 2 * hy, zf - zb]);
  translate([-hx + lip, -hy + end_lip, zf - eps]) cube([2 * (hx - lip), 2 * (hy - end_lip), lip_t + 1]);
  translate([-hx + ledge, -hy + ledge, floor_t]) cube([2 * (hx - ledge), 2 * (hy - ledge), gap + eps]);
  // the top edge is open between the two end covers (the side buttons can be pressed): the top wall and its lip end
  // 0.5 mm over the phone's back plane there
  translate([hx - lip - eps, -oy_out + cover_usb, zb + 0.5]) cube([lip + wall + 2, 2 * oy_out - cover_usb - cover_cam, ztop]);
  // USB end: USB-C, speaker and mic, across the phone's thickness
  translate([-usb_w / 2, -oy_out - 1, (zb + zf) / 2 - usb_h / 2]) cube([usb_w, wall + 2, usb_h]);
  // the box's inside: 60 x 26 x 24 from the phone's back down (through the back plate and the end ledge)
  translate([-box_in[0] / 2, -hy, box_z0]) cube([box_in[0], box_in[1], zb - box_z0 + eps]);
  // fan: the air hole through the back plate (the spacer's own holes are in cuts())
  translate([fan_x, fan_y, -1]) cylinder(d = fan_hole, h = floor_t + 2, $fn = 96);
  // camera: what the lenses see, from the island down through the space and the back plate (and the walls'
  // lower part where the cone reaches them). Ultra-wide (first lens from the end): the openpilot wide frame, 47 deg
  // up/down and 60 deg along, + 1 mm. Main (second lens): the road frame, 13 deg up/down and 20 deg along, + 30 %.
  cone(lens_y[0], 1.07, 1.70);
  cone(lens_y[1], 0.30, 0.47);
  // and the whole island (40 x 20 mm) + 2 mm around it, straight through the back plate
  translate([ph_w / 2 - cam_from_top - cam_h - cam_margin, ph_l / 2 - cam_from_end - cam_len - cam_margin, -1])
    cube([cam_h + 2 * cam_margin, cam_len + 2 * cam_margin, lens_z + 1]);
  // joints: the nuts in hex slots in the middle piece, open to the back, flats against the slot's sides (they cannot
  // turn). The end pieces have a bolt channel (head + 20 mm), open to the back and to the outside: the bolt is laid in
  // it and slid towards the joint into its hole, the head ending in the channel; tightened with a 2.5 mm hex key (short
  // arm in the head, the long arm swinging out through the back and the side).
  bx = hx - ledge / 2 + wall / 2;   // middle of the wall + ledge
  for (sx = [-1, 1]) translate([sx * bx, 0, 0]) {
    for (j = joints_y) translate([0, j - bolt_l / 2 - 1, bolt_z]) rotate([-90, 0, 0]) cylinder(d = m3, h = bolt_l + 2);
    // y = +27.5: the mirror of the other joint: nut in the middle piece's hex slot (j-5.8 .. j-3), bolt head 6 mm into
    // the camera-end piece
    j1 = joints_y[1];
    hull() for (z = [bolt_z, -1]) translate([0, j1 - bolt_l / 2 + 0.2, z]) rotate([-90, 0, 0]) rotate([0, 0, 30]) cylinder(d = m3_nut / cos(30), h = 2.8, $fn = 6);
    hull() for (z = [bolt_z, -1]) translate([0, j1 + bolt_l / 2, z]) rotate([-90, 0, 0]) cylinder(d = 6.2, h = bolt_chan);
    translate([sx > 0 ? 0 : -(ox_out - bx + 1), j1 + bolt_l / 2, -1]) cube([ox_out - bx + 1, bolt_chan, bolt_z + key_open + 1]);
    // y = -27.5: nut in the middle piece's hex slot (j+3.2 .. j+6), bolt head 6 mm into the USB-end piece
    j0 = joints_y[0];
    hull() for (z = [bolt_z, -1]) translate([0, j0 + bolt_l / 2 - 3, z]) rotate([-90, 0, 0]) rotate([0, 0, 30]) cylinder(d = m3_nut / cos(30), h = 2.8, $fn = 6);
    hull() for (z = [bolt_z, -1]) translate([0, j0 - bolt_l / 2 - bolt_chan, z]) rotate([-90, 0, 0]) cylinder(d = 6.2, h = bolt_chan);
    translate([sx > 0 ? 0 : -(ox_out - bx + 1), j0 - bolt_l / 2 - bolt_chan, -1]) cube([ox_out - bx + 1, bolt_chan, bolt_z + key_open + 1]);
  }
}
module cone(ly, kx, ky) {
  d = lens_z + 1;
  hull() {
    translate([lens_x - 4, ly - 4, lens_z - eps]) cube([8, 8, eps]);
    translate([lens_x - kx * d - 1, ly - ky * d - 1, -1]) cube([2 * (kx * d + 1), 2 * (ky * d + 1), eps]);
  }
}
// along the fan's axis from the fan frame point (x, s) on its face: h long into the case (w = 0 is the face)
module fan_axis(x, s, w0, h, d, fn = 32) {
  p = fan_pt(x, s, -w0);
  multmatrix([[1, 0, 0, p[0]], [0, fan_d[1], -fan_n[1], p[1]], [0, fan_d[2], -fan_n[2], p[2]], [0, 0, 0, 1]])
    cylinder(d = d, h = h, $fn = fn);
}
module fan_wedge() {
  hull() for (x = [-fan / 2, fan / 2], s = [0, fan]) {
    p = fan_pt(x, s, 0);
    translate(p) cube([eps, eps, eps], center = true);
    translate([p[0], fan_y - fan / 2 + s, 0.5]) cube([eps, eps, eps], center = true);   // into the back plate
  }
}
module fan_wedge_cuts() {
  // the air hole along the fan's axis, through the spacer to the plate
  fan_axis(0, fan / 2, -1, 40, fan_hole);   // from 1 mm outside the face (no skin left on it)
  for (x = [-fan_screw / 2, fan_screw / 2], s = [fan / 2 - fan_screw / 2, fan / 2 + fan_screw / 2]) {
    fan_axis(x, s, 0.01 - 1, 40, m3);                     // M3 through
    fan_axis(x, s, fan_seat, 40, m3_nut / cos(30), 6);    // the nut's hex pocket from the inside, fan_seat under the fan
  }
}
/* M3 x 12 socket head bolts and M3 nuts (5.5 across flats, 2.4 thick) where they sit when tightened */
module m3_bolt_l(l) {   // head underside at the origin, shaft along -z
  difference() { cylinder(d = 5.5, h = 3, $fn = 32); translate([0, 0, 1]) cylinder(d = 2.5 / cos(30), h = 3, $fn = 6); }
  translate([0, 0, -l]) cylinder(d = 3, h = l, $fn = 24);
}
module m3_bolt() m3_bolt_l(bolt_l);
module m3_nut(a = 30) {    // its face at the origin, along +z; a = 30: flats facing +-x
  difference() { rotate([0, 0, a]) cylinder(d = 5.5 / cos(30), h = 2.4, $fn = 6); translate([0, 0, -1]) cylinder(d = 3, h = 5, $fn = 24); }
}
hw = "all";   // hardware(): "all" | "bolts" | "nuts"
module hardware() {
  bx = hx - ledge / 2 + wall / 2;
  j0 = joints_y[0]; j1 = joints_y[1];
  for (sx = [-1, 1]) translate([sx * bx, 0, bolt_z]) {
    // camera-end joint: head 6 mm into the camera-end piece, nut against the slot's far wall (j1 - 3)
    if (hw != "nuts") color("Silver") translate([0, j1 + bolt_l / 2, 0]) rotate([-90, 0, 0]) m3_bolt();
    if (hw != "bolts") color("Gold") translate([0, j1 - 3, 0]) rotate([90, 0, 0]) m3_nut();
    // USB-end joint: the mirror
    if (hw != "nuts") color("Silver") translate([0, j0 - bolt_l / 2, 0]) rotate([90, 0, 0]) m3_bolt();
    if (hw != "bolts") color("Gold") translate([0, j0 + 3, 0]) rotate([-90, 0, 0]) m3_nut();
  }
  // EON piece: the bolt from the windshield side (head on the piece's seat at z -5.7, 20 long), the nut on the pocket's bottom
  for (dy = [-1, 1]) translate([eon_screw_x, mount_y + dy * eon_hole_dx / 2, 0]) {
    if (hw != "nuts") color("Silver") translate([0, 0, -5.7]) mirror([0, 0, 1]) m3_bolt_l(20);   // head on the piece's screw seat
    if (hw != "bolts") color("Gold") translate([0, 0, zb - 2.8]) m3_nut();
  }
  // fan: the bolt from the fan's side (head on the fan's near flange, 3 mm thick), the nut in its pocket under the spacer
  for (x = [-fan_screw / 2, fan_screw / 2], s = [fan / 2 - fan_screw / 2, fan / 2 + fan_screw / 2]) {
    p_head = fan_pt(x, s, 3); p_nut = fan_pt(x, s, -fan_seat);
    m = [[1, 0, 0, 0], [0, fan_d[1], fan_n[1], 0], [0, fan_d[2], fan_n[2], 0], [0, 0, 0, 1]];   // z -> outwards
    if (hw != "nuts") color("Silver") translate(p_head) multmatrix(m) m3_bolt();
    if (hw != "bolts") color("Gold") translate(p_nut) multmatrix(m) mirror([0, 0, 1]) m3_nut(0);   // as its pocket's hex
  }
}
/* the GC pilot logo, raised on the back plate's outside under the camera opening (camera-end piece), read from the
   windshield side: its top towards the top edge (+x), its right towards the camera end (+y); clear of the lenses' view */
logo_c = [-14, 53.5]; logo_k = 0.13; logo_h = 0.8;
module gc_logo_2d() {
  gc_logo_strokes();
  translate([190.8, -372]) text("PILOT", size = 28, font = "DejaVu Sans:style=Bold", halign = "center", spacing = 1.25);
}
module case_logo() {
  multmatrix([[0, 1, 0, logo_c[0]], [1, 0, 0, logo_c[1]], [0, 0, -1, 0.3], [0, 0, 0, 1]])
    linear_extrude(height = logo_h + 0.3) scale(logo_k) translate([-190.8, 244.5]) gc_logo_2d();
}
/* camera window, inside the case: along its bottom edge a skirt hanging from the back plate towards the phone (cam_skirt_d
   of the 10 mm space, the rest left for the air), along its top edge the 0.8 mm up to the top ledge filled up to the
   phone's back; the side towards the middle stays open (the fan's air comes that way and goes out through the window).
   Straight down from the window's edges: outside the lenses' view, which narrows inwards */
cam_skirt_t = 1.5; cam_skirt_d = 6;
module cam_skirts() {
  wx0 = ph_w / 2 - cam_from_top - cam_h - cam_margin;    // the window's bottom edge
  wx1 = ph_w / 2 - cam_from_top + cam_margin;            // its top edge
  wy0 = ph_l / 2 - cam_from_end - cam_len - cam_margin;  // its edge towards the middle
  wy1 = hy - ledge;                                      // the camera end's ledge
  translate([wx0 - cam_skirt_t, wy0, floor_t - eps]) cube([cam_skirt_t, wy1 - wy0 + eps, cam_skirt_d + eps]);
  translate([wx1, wy0, floor_t - eps]) cube([hx - ledge - wx1 + eps, wy1 - wy0 + eps, gap + eps]);
}
module add() {
  fan_wedge();
  cam_skirts();
  case_logo();
  // post under the EON piece, on the top wall and its ledge, then its tongue and fin
  translate([hx - ledge, mount_y - 14.25, post_face]) cube([post_top - (hx - ledge), 28.5, o_neck]);
  old2new() tongue_old();
}
// the EON piece's two M3 screws (from the windshield side, through the piece into the tongue and the post): M3 x 20,
// a through hole and the nut in a hex pocket in the post's driver-side face (flats facing +-x; it cannot turn)
eon_screw_x = eon_y(eon_hole_a) + ox;
module eon_screw_cuts() for (dy = [-1, 1]) translate([eon_screw_x, mount_y + dy * eon_hole_dx / 2, 0]) {
  translate([0, 0, -30]) cylinder(d = m3, h = zb + 31, $fn = 24);
  translate([0, 0, zb - 2.8]) rotate([0, 0, 30]) cylinder(d = m3_nut / cos(30), h = 3.8, $fn = 6);
}
module cuts() {
  eon_screw_cuts();
  fan_wedge_cuts();
}
module body() difference() { union() { difference() { body_solid(); body_cuts(); } add(); } cuts(); }

if (part == "body") body();
if (part == "shell") difference() { body_solid(); body_cuts(); }
if (part == "add") add();
if (part == "cuts") cuts();
if (part == "eon") old2new() eon_placed_old();
if (part == "logo") case_logo();   // only for pictures (it is in "add")
if (part == "hardware") hardware();   // the M3 bolts and nuts where they sit, tightened (only for pictures and checks)
if (part == "phone") translate([-ph_w / 2, -ph_l / 2, zb]) cube([ph_w, ph_l, ph_t]);
if (part == "island") translate([ph_w / 2 - cam_from_top - cam_h, ph_l / 2 - cam_from_end - cam_len, zb - cam_bump]) cube([cam_h, cam_len, cam_bump]);
if (part == "fanbody")   // outside, on its spacer
  multmatrix([[1, 0, 0, fan_o[0]], [0, fan_d[1], fan_n[1], fan_o[1]], [0, fan_d[2], fan_n[2], fan_o[2]], [0, 0, 0, 1]])
    translate([-fan / 2, 0, 0]) cube([fan, fan, fan_t]);
