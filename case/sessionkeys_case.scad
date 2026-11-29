// SessionKeys case, draft 1 (not yet test-printed).
// For: Adafruit 3.5" TFT FeatherWing V2 (product 3651) with a Feather nRF52840
// Express on its back, plus two NeoKey CHOC socket breakouts (product 5756).
//
// Three printed parts and one small test piece:
//   shell  - the front: screen window, two key holes, side walls
//   cover  - the flat back plate
//   stand  - an easel the closed case rests in at 60 degrees; lift the case
//            off and lay it on its back to use it lying flat
//   keytest - a 30 mm coupon with one key hole, to check the switch fit first
//
// All sizes are millimetres. Everything is described as seen from the FRONT
// (x to the right, y up) with z running back into the case, and mirrored at
// the end so the front face prints flat on the bed.
//
// Pick what to render:
part = "assembly";   // "shell", "cover", "stand", "keytest", "assembly", "closed" or "clash"

/* ---- Confirmed from Adafruit's board drawing and product pages ---------- */
pcb_l       = 85.34;  // board length, 3.36 in (drawing)
pcb_w_body  = 55.88;  // board width between the mounting ears, 2.20 in
pcb_w_ears  = 66.04;  // board width across the mounting ears, 2.60 in
hole_dx     = 80.26;  // mounting hole spacing along the length, 3.16 in
hole_dy     = 60.96;  // mounting hole spacing across the width, 2.40 in
pcb_t       = 1.6;    // board thickness (standard; not on the drawing)

/* ---- MEASURE THESE on the real pad before printing ---------------------- */
screen_t    = 4.6;    // top of the board to the top of the screen glass
win_w       = 75.5;   // width of the lit picture area, plus 2 mm
win_h       = 51.0;   // height of the lit picture area, plus 2 mm
win_dx      = 0;      // picture centre, right (+) or left (-) of board centre
win_dy      = 0;      // picture centre, above (+) or below (-) board centre
back_clear  = 17;     // back of the board to the tallest part behind it
usb_dy      = 0;      // USB socket centre, above (+) or below (-) board centre
usb_z       = 20.2;   // USB socket centre, measured back from the case front
usb_side    = "right";// which side wall the USB socket faces: "right" or "left"
pcb_hole_d  = 2.5;    // diameter of the board's four mounting holes

/* ---- Key switches (Kailh CHOC v1) --------------------------------------- */
key_cut     = 13.8;   // square plate hole; common community figure, test first
key_plate_t = 1.3;    // plate thickness the switch clips onto
key_pitch   = 24;     // centre-to-centre distance of the two keys
key_relief  = 18;     // pocket behind each hole so the clips can grip

/* ---- Case construction --------------------------------------------------- */
wall     = 2.4;       // side walls
plate    = 2.4;       // front face
cover_t  = 3.0;       // back plate
bay_w    = 40;        // inside width of the key bay left of the screen (the battery lies behind the keys)
gap      = 2;         // space between the key bay and the board
clear_x  = 1.0;       // slack at each end of the board
clear_y  = 2.5;       // slack above and below the board
r_out    = 5;         // outer corner radius
usb_w    = 16;        // USB opening, along the wall
usb_h    = 9;         // USB opening, front to back
m3_pilot = 2.6;       // hole an M3 screw cuts its own thread into
m25_pilot= 2.1;       // hole an M2.5 screw cuts its own thread into
fit      = 0.25;      // general clearance between printed parts

/* ---- Stand ---------------------------------------------------------------- */
tilt        = 60;     // screen angle from the desk, in degrees
stand_w     = 80;     // width of the easel (the case is wider and overhangs)
stand_depth = 120;    // front-to-back footprint; long, so key presses cannot tip it
stand_wall  = 2.4;    // thickness of the easel's outline
support_len = 50;     // how far up the back of the case the easel reaches
lip_len     = 5;      // small front lip that keeps the case in its groove

/* ---- Derived sizes -------------------------------------------------------- */
cav_w   = bay_w + gap + pcb_l + 2*clear_x;
cav_h   = pcb_w_ears + 2*clear_y;
cav_d   = screen_t + pcb_t + back_clear;
out_w   = cav_w + 2*wall;
out_h   = cav_h + 2*wall;
shell_d = plate + cav_d;
total_d = shell_d + cover_t;
pcx     = wall + bay_w + gap + clear_x + pcb_l/2;   // board centre
pcy     = out_h/2;
kx      = wall + bay_w/2;                           // key column centre
key_ys  = [pcy + key_pitch/2, pcy - key_pitch/2];   // top key, bottom key

pcb_holes = [for (sx = [-1, 1], sy = [-1, 1]) [pcx + sx*hole_dx/2, pcy + sy*hole_dy/2]];

// Four posts the back plate screws into. Two stand at the right-hand edge of
// the key bay (leaving a 34 mm wide pocket for the battery), two in the strips
// above and below the board, between its mounting ears.
post_d  = 6.2;
strip_y = (pcb_w_body/2 + cav_h/2)/2;
cover_posts = [
    [wall + bay_w - 2,      wall + post_d/2],
    [wall + bay_w - 2,      out_h - wall - post_d/2],
    [pcx + 14,              pcy + strip_y],
    [pcx + 14,              pcy - strip_y],
];

$fn = 48;

module rounded_box(w, h, d, r) {
    hull() for (x = [r, w - r], y = [r, h - r]) translate([x, y, 0]) cylinder(r = r, h = d);
}

module key_hole(x, y) {
    translate([x - key_cut/2, y - key_cut/2, -1]) cube([key_cut, key_cut, plate + 2]);
    translate([x - key_relief/2, y - key_relief/2, key_plate_t]) cube([key_relief, key_relief, plate]);
}

module screen_window() {
    cx = pcx + win_dx;
    cy = pcy + win_dy;
    // straight opening, widened by a 1 mm bevel towards the front face
    translate([cx - win_w/2, cy - win_h/2, -1]) cube([win_w, win_h, plate + 2]);
    hull() {
        translate([cx - win_w/2 - 1, cy - win_h/2 - 1, -0.01]) cube([win_w + 2, win_h + 2, 0.01]);
        translate([cx - win_w/2, cy - win_h/2, 1]) cube([win_w, win_h, 0.01]);
    }
}

module usb_opening() {
    x0 = (usb_side == "right") ? out_w - wall - 1 : -1;
    // open all the way to the back edge of the wall, so nothing has to bridge
    translate([x0, pcy + usb_dy - usb_w/2, usb_z - usb_h/2])
        cube([wall + 2, usb_w, shell_d - (usb_z - usb_h/2) + 1]);
}

module shell() {
    difference() {
        union() {
            difference() {
                rounded_box(out_w, out_h, shell_d, r_out);
                translate([wall, wall, plate]) rounded_box(cav_w, cav_h, cav_d + 1, r_out - wall);
            }
            // posts the board is screwed to; their height sets the screen flush with the window
            for (p = pcb_holes) translate([p[0], p[1], plate - 0.01]) cylinder(d = 5.5, h = screen_t);
            // posts the back plate is screwed to
            for (p = cover_posts) translate([p[0], p[1], plate - 0.01]) cylinder(d = post_d, h = cav_d);
        }
        screen_window();
        for (y = key_ys) key_hole(kx, y);
        usb_opening();
        for (p = pcb_holes) translate([p[0], p[1], 0.8]) cylinder(d = m25_pilot, h = shell_d);
        for (p = cover_posts) translate([p[0], p[1], shell_d - 12]) cylinder(d = m3_pilot, h = 13);
    }
}

module cover() {
    difference() {
        union() {
            rounded_box(out_w, out_h, cover_t, r_out);
            // a low rim that drops inside the walls and keeps the plate centred
            translate([0, 0, -1.5]) difference() {
                translate([wall + fit, wall + fit, 0])
                    rounded_box(cav_w - 2*fit, cav_h - 2*fit, 1.5, r_out - wall);
                translate([wall + fit + 1.6, wall + fit + 1.6, -1])
                    rounded_box(cav_w - 2*fit - 3.2, cav_h - 2*fit - 3.2, 4, r_out - wall);
                // keep the rim clear of the posts and the USB opening
                for (p = cover_posts) translate([p[0], p[1], -1]) cylinder(d = 8.5, h = 4);
                translate([(usb_side == "right") ? out_w - wall - 6 : wall - 1, pcy + usb_dy - usb_w/2 - 1, -1])
                    cube([7, usb_w + 2, 4]);
            }
        }
        for (p = cover_posts) {
            translate([p[0], p[1], -3]) cylinder(d = 3.4, h = cover_t + 6);
            // countersink for a flat-head M3 screw, so the back stays flat
            translate([p[0], p[1], cover_t - 1.7]) cylinder(d1 = 3.4, d2 = 6.4, h = 1.71);
        }
    }
}

module keytest() {
    difference() {
        cube([30, 30, plate]);
        key_hole(15, 15);
    }
}

// The easel's side outline: x runs from the front of the desk to the back, y up.
function u() = [cos(tilt),  sin(tilt)];    // up the face of the case
function v() = [sin(tilt), -cos(tilt)];    // back through the case

module stand_profile() {
    C = [total_d*sin(tilt) + 8, 4];                 // bottom-back edge of the case
    A = C - total_d*v();                            // bottom-front edge of the case
    S = C + support_len*u();                        // top of the back support
    polygon([
        [A[0] - 6, 0],
        A + lip_len*u() - stand_wall*v(),
        A + lip_len*u(),
        A, C, S,
        S + stand_wall*v(),
        [stand_depth, 0],
    ]);
}

module stand() {
    linear_extrude(height = stand_w) {
        difference() {
            stand_profile();
            offset(delta = -stand_wall) stand_profile();
        }
        // one cross-brace, so the long back strut cannot flex
        intersection() {
            stand_profile();
            translate([total_d*sin(tilt) + 8 + 22, 0]) square([stand_wall, 200]);
        }
    }
}

if (part == "shell")   mirror([1, 0, 0]) shell();
// Flipping the plate over is itself the one mirror that turns the front-view
// description into the real part, so no extra mirror here.
if (part == "cover")   translate([0, 0, cover_t]) mirror([0, 0, 1]) cover();
// Checks, not for printing: "closed" is the case screwed together, "clash" is
// any plastic the shell and back plate would both occupy (it should be empty).
if (part == "closed")  mirror([1, 0, 0]) { shell(); translate([0, 0, shell_d]) cover(); }
if (part == "clash")   intersection() { shell(); translate([0, 0, shell_d]) cover(); }
if (part == "stand")   stand();
if (part == "keytest") mirror([1, 0, 0]) keytest();
if (part == "assembly") {
    // the three parts laid out side by side, each the way it goes on the printer
    mirror([1, 0, 0]) shell();
    translate([-out_w, out_h + 10, 0]) translate([0, 0, cover_t]) mirror([0, 0, 1]) cover();
    translate([20, -10, 0]) rotate([0, 0, -90]) stand();
}
