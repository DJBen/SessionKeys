# SessionKeys case (draft 1)

A 3D-printed case for the current pad: the Adafruit 3.5" TFT FeatherWing V2 with
a Feather nRF52840 Express on its back, and two NeoKey CHOC socket breakouts
stacked to the left of the screen.

**Status: draft.** OpenSCAD (2026.10.11 snapshot) renders all parts without
errors and the shell and back plate do not collide when closed, but nothing has
been test-printed and eight sizes are still guesses. Do not print the shell
until they are measured (see "Measure first").

## Files

- `sessionkeys_case.scad` - the design. Open it in OpenSCAD and set `part` at
  the top to `"shell"`, `"cover"`, `"stand"` or `"keytest"`, then export an STL.
- `case-design.html` - the source of the published design page.
- `stl/` - printable files exported from the current guesses: `shell.stl`,
  `cover.stl`, `stand.stl`, `keytest.stl`. Re-export after changing any size:
  `/Applications/OpenSCAD.app/Contents/MacOS/OpenSCAD -o stl/shell.stl -D 'part="shell"' sessionkeys_case.scad`
- `preview/` - pictures rendered from the design.

## Parts

| Part | What it is | Print orientation |
|---|---|---|
| shell | Front face with the screen window and two key holes, plus the side walls | Front face down |
| cover | Flat back plate | Outside face down |
| stand | Easel that holds the closed case at 60 degrees | On its side |
| keytest | 30 mm coupon with one key hole | Flat |

Closed case: about 134 x 76 x 29 mm. Lift it off the easel and lay it on its
back to use it flat.

## Measure first

These are set near the top of the `.scad` file under "MEASURE THESE":

1. `screen_t` - board top face to top of the screen glass (guess 4.6)
2. `win_w`, `win_h` - lit picture area plus 2 mm (guess 75.5 x 51)
3. `win_dx`, `win_dy` - picture centre relative to the board centre (guess 0, 0)
4. `back_clear` - back of the board to the tallest part behind it (guess 17)
5. `usb_side` - which side wall the USB socket faces (guess "right")
6. `usb_dy`, `usb_z` - USB socket position (guess centred, 20.2 back from the front)
7. Battery size - the pocket behind the keys takes about 34 x 68 x 9 mm
8. `pcb_hole_d` - board mounting hole diameter (guess 2.5)

The key hole (`key_cut` 13.8, `key_plate_t` 1.3) is the common community figure
for CHOC switches and was not confirmed against a datasheet. Print `keytest`
first.

## Hardware

- 4 x M2.5 x 6 mm pan-head screws (screen board to the shell's posts)
- 4 x M3 x 10 mm flat-head screws (back plate)
- 4 stick-on rubber feet for the easel
- Double-sided foam tape for the battery

The screws thread directly into the printed posts.

## Print settings

PLA, 0.2 mm layers, 3 wall lines, 15% infill, no supports.

## Where the confirmed sizes come from

- Board outline 3.36 x 2.60 in, body width 2.20 in, hole spacing 3.16 x 2.40 in:
  Adafruit's fabrication drawing in the 3.5" TFT FeatherWing guide.
- FeatherWing 84 x 65 x 9 mm: adafruit.com/product/3651
- Feather 51 x 23 x 7.2 mm: adafruit.com/product/4062
- NeoKey CHOC socket breakout 24 x 19 x 3.6 mm: adafruit.com/product/5756
