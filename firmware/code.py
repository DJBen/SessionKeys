# SessionKeys - a small dashboard for the Claude session you are in.
#
# The NOW page changes scene by itself to match what is happening:
#   WORK     blue    Claude is running: live phase, activity, progress, STOP
#   ASK      amber   Claude is waiting on you: the question and answer buttons
#   DONE     green   the turn finished: result, files and lines changed
#   TROUBLE  red     no activity for a while
#   IDLE     violet  nothing recent: a clock and the last result
#   TALK     pink    while the talk key is held
#   DRAFT    teal    text is waiting in Claude's prompt box: CLEAR and SEND
# Tabs along the bottom also give READ, PLAN, STEPS and QUEUE pages. The pad
# jumps back to NOW when Claude asks something, finishes, or gets stuck.
#
# READ shows Claude's whole answer, nine lines at a time. Drag a finger up or
# down the text to move through it, or tap the lower or upper half to turn a
# page. The answer itself stays on the Mac: the pad only ever holds the nine
# lines on screen, and asks for a different nine when you scroll.
#
#   Talk key     held = the Mac helper holds Fn (push-to-talk dictation)
#   Jump key     opens Claude, or sends the prompt waiting in its box
#
# The Mac helper (host/sessionkeys.py) sends one line of JSON per update:
#   {"v": {"t","st","age","ph","act","plan":[done,total,step],"qr":[...],
#          "nf","add","del","dur","idle","attn",
#          "steps":[[text,code]],"hist":[...],"q":[{"t","st","age"}],
#          "rd":{"k": answer id,"n": lines in all,"at": first line shown,
#                "x": the lines ("xx" = the same, hidden for Bluetooth)}},
#    "p": {"id","tool","text","opts":[...]} or null}
#    "d": start of the text in the prompt box ("dx" = the same, hidden for
#         Bluetooth), "dn": its length in words}
#   {"fx": "done" | "needs"}      flash the key lights
# The pad answers with lines: "J", "T", "S", "Q <n>", "R <n>", "A <id>",
# "D <id>", "O <id> <n>", "C" (clear the box), "X" (send it), "PTT1", "PTT0",
# and "H<page>" as a heartbeat ("H4 <first line> <answer id>" on READ).
#
# The lines travel over USB, or over Bluetooth once a key is set up: see
# padlink.py (which must be copied to the pad next to this file) and
# docs/bluetooth.md.
#
# Libraries in /lib: adafruit_hx8357, neopixel, adafruit_tsc2007
# Memory is tight on this board: text is drawn by the small Text class below
# rather than a label library, only the visible page holds details, and all
# key presses on the Mac are made by the helper, not by the pad.

# Make room for this program's ~170 global names now, while memory is still
# empty. Otherwise the table of names has to grow half-way through start-up,
# needs one unbroken 1.8 KB block, and by then the screen objects have cut
# the free memory into smaller pieces ("memory allocation failed").
for _n in range(230):
    globals()["_spare%d" % _n] = None
for _n in range(230):
    del globals()["_spare%d" % _n]
del _n

import gc
import json
import math
import os
import time

import adafruit_tsc2007
import analogio
import board
import keypad
import displayio
import neopixel
import supervisor
import terminalio
import padlink
from adafruit_hx8357 import HX8357
from fourwire import FourWire

# ---- Wiring ---------------------------------------------------------------
TALK_PIN, TALK_PIXEL = board.D12, 1     # push-to-talk key and its light
JUMP_PIN, JUMP_PIXEL = board.D11, 0     # jump key and its light
# If this program ever stops with an error, start it again instead of sitting
# on an error screen (on battery nobody may be there to press reset). The
# error text is kept and reported to the Mac once the link is back.
supervisor.set_next_code_file(None, reload_on_error=True)
last_crash = supervisor.get_previous_traceback()
if last_crash:
    print("previous run stopped with:\n" + last_crash)
    last_crash = " | ".join(last_crash.strip().split("\n")[-3:])[-180:]

PIXEL_PIN = board.A0


# Touch calibration measured on this screen (raw reading -> screen pixel).
def touch_to_screen(raw_x, raw_y):
    return int((raw_y - 79) / 8.025), int((3891 - raw_x) / 11.39)


HOST_TIMEOUT = 6.0
# Key-light colour and effect for each session status.
STATUS = {
    "running":     ("RUNNING",   0x0030FF, "pulse"),
    "needs_input": ("NEEDS YOU", 0xFFA000, "blink"),
    "stuck":       ("STUCK",     0xFFA000, "solid"),
    "completed":   ("DONE",      0x00FF00, "solid"),
    "stopped":     ("STOPPED",   0x808080, "dim"),
}
# Screen colours for each scene: (band, accent text).
SCENES = {
    "work":    (0x0A40E0, 0x80B0FF),
    "ask":     (0xC87000, 0xFFD080),
    "done":    (0x008A30, 0x90F0A0),
    "trouble": (0xC01818, 0xFF9090),
    "stopped": (0x505050, 0xB0B0B0),
    "idle":    (0x5A30B0, 0xC8B0FF),
    "talk":    (0xC01840, 0xFF90B0),
    "draft":   (0x007888, 0x90F0F8),
    "off":     (0x303030, 0x909090),
}
AMBER = 0xFFA000
GREY = 0x909090
WHITE = 0xFFFFFF
FONT = terminalio.FONT


def wrap(text, width, max_lines):
    """Break text at spaces into at most max_lines, ending with ... if cut."""
    words = text.split()
    lines, current = [], ""
    for word in words:
        while len(word) > width:           # a single very long word
            if current:
                lines.append(current)
                current = ""
            lines.append(word[:width])
            word = word[width:]
        candidate = (current + " " + word).strip()
        if len(candidate) <= width:
            current = candidate
        else:
            lines.append(current)
            current = word
        if len(lines) >= max_lines:
            break
    if current and len(lines) < max_lines:
        lines.append(current)
    lines = lines[:max_lines]
    if lines and len(" ".join(lines)) < len(" ".join(words)):
        lines[-1] = lines[-1][:width - 3].rstrip() + "..."
    return "\n".join(lines)


GLYPH_W, GLYPH_H = FONT.get_bounding_box()[:2]      # 6 x 12 pixels


class Text(displayio.Group):
    """A fixed box of letters, cols wide and rows tall.

    The built-in font is one long picture holding every letter side by side.
    This shows a grid of small windows onto that picture, and writing text
    only changes which letter each window looks at. So after start-up no new
    memory is ever needed for text, however often it changes. (A label
    library draws a fresh picture for every change, and on this board the
    memory for it is often not there.)

    anchor works like a label's: (0, 0) puts the top-left of the text at
    x, y; (1, 0) the top-right; (0.5, 0.5) the middle.
    """

    def __init__(self, scale, colour, x, y, anchor, cols, rows):
        super().__init__(scale=scale)
        self._palette = displayio.Palette(2)
        self._palette.make_transparent(0)
        self._palette[1] = colour
        self._grid = displayio.TileGrid(FONT.bitmap, pixel_shader=self._palette,
                                        width=cols, height=rows,
                                        tile_width=GLYPH_W, tile_height=GLYPH_H)
        self.append(self._grid)
        self._size = (cols, rows)
        self._anchor = anchor
        self._at = (x, y)
        self._text = ""
        self._nudge = (0, 0)
        self._place()

    def _place(self):
        cols, rows = self._size
        self.x = int(self._at[0] - self._anchor[0] * cols * GLYPH_W * self.scale) + self._nudge[0]
        self.y = int(self._at[1] - self._anchor[1] * rows * GLYPH_H * self.scale) + self._nudge[1]

    @property
    def text(self):
        return self._text

    @text.setter
    def text(self, value):
        if value == self._text:
            return
        self._text = value
        cols, rows = self._size
        across, down = self._anchor
        lines = value.split("\n")[:rows] if value else ()
        top = int(down * (rows - len(lines)))
        grid = self._grid
        for r in range(rows):
            line = lines[r - top][:cols] if 0 <= r - top < len(lines) else ""
            left = int(across * (cols - len(line)))
            for c in range(cols):
                i = c - left
                tile = ord(line[i]) - 32 if 0 <= i < len(line) else 0
                if not 0 <= tile < 95:
                    tile = 31                   # "?" for a letter the font lacks
                if grid[c, r] != tile:
                    grid[c, r] = tile
        # Centred text that leaves an odd number of spare cells sits half a
        # cell off; nudge the whole box to make up for it.
        nudge = (0, 0)
        if lines and (across == 0.5 or down == 0.5):
            nudge = ((cols - len(lines[0][:cols])) % 2 * GLYPH_W * self.scale // 2
                     if across == 0.5 else 0,
                     (rows - len(lines)) % 2 * GLYPH_H * self.scale // 2
                     if down == 0.5 else 0)
        if nudge != self._nudge:
            self._nudge = nudge
            self._place()

    @property
    def color(self):
        return self._palette[1]

    @color.setter
    def color(self, value):
        if self._palette[1] != value:
            self._palette[1] = value

    @property
    def anchored_position(self):
        return self._at

    @anchored_position.setter
    def anchored_position(self, value):
        if value != self._at:
            self._at = value
            self._place()


def text(scale, colour, x, y, anchor=(0, 0), cols=38, rows=1):
    return Text(scale, colour, x, y, anchor, cols, rows)


def block(width, height, colour, x, y):
    """A solid rectangle. Drawn as a tiny bitmap scaled up 4x to save memory,
    so its size is rounded up to a multiple of 4 pixels."""
    palette = displayio.Palette(1)
    palette[0] = colour
    group = displayio.Group(scale=4, x=x, y=y)
    group.append(displayio.TileGrid(
        displayio.Bitmap((width + 3) // 4, (height + 3) // 4, 1), pixel_shader=palette))
    return group, palette


def inside(box, x, y):
    return box[0] <= x < box[0] + box[2] and box[1] <= y < box[1] + box[3]


# ---- Link to the Mac (set up early: the screen code sends page changes) ----
# USB always; Bluetooth too if settings.toml holds SESSIONKEYS_BLE_KEY.
link = padlink.Link(os.getenv("SESSIONKEYS_BLE_KEY") or "")
send = link.send


def read_messages():
    """Every complete message from the Mac that has arrived, oldest first."""
    messages = []
    for line in link.read_lines():      # only the newest two; older ones are stale
        try:
            messages.append(json.loads(line))
        except ValueError:
            pass
    return messages


# ---- Screen ---------------------------------------------------------------
displayio.release_displays()
# 32 MHz is the fastest this board can clock the screen. 24 MHz is the
# library's normal speed and is confirmed to work here. If the screen goes
# white or shows garbage, drop back to 24_000_000.
bus = FourWire(board.SPI(), command=board.D10, chip_select=board.D9, baudrate=32_000_000)
display = HX8357(bus, width=480, height=320)
display.auto_refresh = False
root = displayio.Group()
display.root_group = root

BAND_H = 40
TOP = 46                      # where page content starts, below the band
TAB_Y, TAB_H = 278, 42
NOW, PLAN, STEPS, QUEUE, READ = range(5)     # page numbers, as the Mac knows them
TAB_NAMES = ("NOW", "READ", "PLAN", "STEPS", "QUEUE")
TAB_PAGES = (NOW, READ, PLAN, STEPS, QUEUE)  # left to right along the bottom
TAB_W = 96
READ_ROWS = 9                 # lines of the answer on screen at once
ROW_PX = 24                   # height of one of those lines

# -- Coloured band across the top, shared by every page.
band, band_palette = block(480, BAND_H, SCENES["off"][0], 0, 0)
band_text = text(2, WHITE, 12, 6, cols=30)
band_right = text(2, WHITE, 434, 6, anchor=(1, 0), cols=14)
runner, runner_palette = block(72, 4, WHITE, 0, BAND_H)
STOP_BOX = (354, 4, 80, 32)
stop_button, _ = block(STOP_BOX[2], STOP_BOX[3], 0xD00000, STOP_BOX[0], STOP_BOX[1])
stop_label = text(2, WHITE, STOP_BOX[0] + 40, STOP_BOX[1] + 16, anchor=(0.5, 0.5), cols=4)
stop_label.text = "STOP"
for item in (band, band_text, band_right, runner, stop_button, stop_label):
    root.append(item)
runner.hidden = stop_button.hidden = stop_label.hidden = True

# -- Battery gauge: a small dark chip in the band's top-right corner, so it
#    reads the same on every band colour. White = on battery, amber = 20% or
#    less, red = 10% or less, green = a computer is on the USB cable.
BATT_CELLS = 18                         # width of the fill, in pixels
BATT_CURVE = ((3.30, 0), (3.50, 5), (3.65, 20), (3.75, 40), (3.85, 60), (4.00, 80), (4.15, 100))
batt_chip, _ = block(32, 20, 0x101010, 442, 10)
batt_bitmap = displayio.Bitmap(26, 14, 3)
batt_palette = displayio.Palette(3)
batt_palette.make_transparent(0)
batt_palette[1] = 0xB0B0B0              # outline
batt_palette[2] = WHITE                 # fill
for bx in range(24):
    for by in range(14):
        if bx < 2 or bx > 21 or by < 2 or by > 11:
            batt_bitmap[bx, by] = 1
for by in range(4, 10):
    batt_bitmap[24, by] = batt_bitmap[25, by] = 1
root.append(batt_chip)
root.append(displayio.TileGrid(batt_bitmap, pixel_shader=batt_palette, x=445, y=13))
batt_pin = analogio.AnalogIn(board.VOLTAGE_MONITOR)
batt_shown = None
batt_percent = 0


def read_battery():
    """Battery charge, 0 to 100, from its voltage (the pin sees half of it)."""
    total = 0
    for _ in range(8):
        total += batt_pin.value
    volts = total / 8 * 3.3 / 65535 * 2
    low_v, low_p = BATT_CURVE[0]
    if volts <= low_v:
        return 0
    for high_v, high_p in BATT_CURVE[1:]:
        if volts <= high_v:
            return int(low_p + (high_p - low_p) * (volts - low_v) / (high_v - low_v))
        low_v, low_p = high_v, high_p
    return 100


def paint_battery():
    """Redraw the gauge if it would look different; True if it changed."""
    global batt_shown, batt_percent
    batt_percent = read_battery()
    cells = max(1, (batt_percent * BATT_CELLS + 50) // 100)
    if supervisor.runtime.usb_connected:
        colour = 0x40FF60
    elif batt_percent <= 10:
        colour = 0xFF3030
    elif batt_percent <= 20:
        colour = AMBER
    else:
        colour = WHITE
    if (cells, colour) == batt_shown:
        return False
    batt_shown = (cells, colour)
    batt_palette[2] = colour
    for bx in range(BATT_CELLS):
        value = 2 if bx < cells else 0
        for by in range(4, 10):
            batt_bitmap[3 + bx, by] = value
    return True


paint_battery()

# -- NOW page
page_now = displayio.Group()
title = text(3, WHITE, 12, TOP, cols=26, rows=2)
clock = text(7, WHITE, 240, TOP + 4, anchor=(0.5, 0), cols=5)
activity = text(2, 0xD0D0D0, 12, 134, rows=2)
info_line = text(2, WHITE, 12, 194)
stat_add = text(2, 0x40FF60, 150, 194, cols=7)
stat_del = text(2, 0xFF6060, 250, 194, cols=7)
stat_dur = text(2, GREY, 468, 194, anchor=(1, 0), cols=12)
BAR_W = 456
progress_bitmap = displayio.Bitmap(BAR_W, 10, 2)
progress_palette = displayio.Palette(2)
progress_palette[0] = 0x282828
progress_palette[1] = 0x00FF00
progress = displayio.TileGrid(progress_bitmap, pixel_shader=progress_palette, x=12, y=226)
zone_line = text(2, GREY, 12, 244)
for item in (title, clock, activity, info_line, stat_add, stat_del, stat_dur,
             progress, zone_line):
    page_now.append(item)
progress.hidden = True
draft_text = text(2, WHITE, 12, TOP, rows=5)     # the draft scene's text
page_now.append(draft_text)

REPLY_BOXES = ((12, 222, 148, 52), (166, 222, 148, 52), (320, 222, 148, 52))
reply_buttons = []
for box in REPLY_BOXES:
    button, palette = block(box[2], box[3], 0x0050C8, box[0], box[1])
    caption = text(2, WHITE, box[0] + box[2] // 2, box[1] + box[3] // 2, anchor=(0.5, 0.5),
                   cols=12, rows=2)
    button.hidden = caption.hidden = True
    page_now.append(button)
    page_now.append(caption)
    reply_buttons.append((button, caption, palette))
reply_count = 0

# -- PLAN page
page_plan = displayio.Group()
plan_rows = []
for i in range(8):
    row = text(2, WHITE, 12, TOP + i * 28)
    page_plan.append(row)
    plan_rows.append(row)

# -- STEPS page
page_steps = displayio.Group()
steps_body = text(2, 0xD0D0D0, 12, TOP, rows=8)
page_steps.append(steps_body)

# -- QUEUE page
page_queue = displayio.Group()
QUEUE_TOP, QUEUE_ROW = TOP, 44
queue_rows = []
for i in range(5):
    row = text(2, WHITE, 12, QUEUE_TOP + i * QUEUE_ROW + 8)
    page_queue.append(row)
    queue_rows.append(row)

# -- READ page: Claude's answer, with a marker down the right edge showing
#    how far through it you are.
page_read = displayio.Group()
read_body = text(2, 0xE0E0E0, 12, TOP, rows=READ_ROWS)
read_thumb, _ = block(4, 28, GREY, 472, TOP)
page_read.append(read_body)
page_read.append(read_thumb)
read_top = 0             # the first line wanted on screen
read_at = 0              # the first line that is on screen
read_total = 0           # lines in the whole answer
read_key = 0             # which answer those numbers belong to

pages = (page_now, page_plan, page_steps, page_queue, page_read)
for group in pages:
    root.append(group)
    group.hidden = group is not page_now
page = NOW

# -- Tabs
tab_parts = []
for i, name in enumerate(TAB_NAMES):
    back, palette = block(92, TAB_H, 0x181818, i * TAB_W + 2, TAB_Y)
    caption = text(2, GREY, i * TAB_W + TAB_W // 2, TAB_Y + TAB_H // 2, anchor=(0.5, 0.5),
                   cols=5)
    caption.text = name
    root.append(back)
    root.append(caption)
    tab_parts.append((palette, caption))

# -- Permission request or question, drawn over everything when pending.
ask = displayio.Group()
ask.hidden = True
root.append(ask)
ask_back, _ = block(480, 320, 0x000000, 0, 0)
ask_band, _ = block(480, BAND_H, SCENES["ask"][0], 0, 0)
ask_head = text(2, WHITE, 12, 6, cols=30)
ask_tool = text(3, WHITE, 12, TOP, cols=24)
ask_text = text(2, 0xE0E0E0, 12, 92, rows=5)
DENY_BOX = (12, 234, 220, 78)
ALLOW_BOX = (248, 234, 220, 78)
deny_button, deny_palette = block(DENY_BOX[2], DENY_BOX[3], 0xB00000, DENY_BOX[0], DENY_BOX[1])
allow_button, allow_palette = block(ALLOW_BOX[2], ALLOW_BOX[3], 0x008000, ALLOW_BOX[0], ALLOW_BOX[1])
deny_label = text(3, WHITE, DENY_BOX[0] + 110, DENY_BOX[1] + 39, anchor=(0.5, 0.5), cols=7)
deny_label.text = "DENY"
allow_label = text(3, WHITE, ALLOW_BOX[0] + 110, ALLOW_BOX[1] + 39, anchor=(0.5, 0.5), cols=7)
allow_label.text = "APPROVE"
for item in (ask_back, ask_band, ask_head, ask_tool, ask_text, deny_button, allow_button,
             deny_label, allow_label):
    ask.append(item)
OPTION_BOXES = ((8, 172, 228, 66), (244, 172, 228, 66),
                (8, 246, 228, 66), (244, 246, 228, 66))
option_buttons = []
for box in OPTION_BOXES:
    button, _ = block(box[2], box[3], 0x0050C8, box[0], box[1])
    caption = text(2, WHITE, box[0] + box[2] // 2, box[1] + box[3] // 2, anchor=(0.5, 0.5),
                   cols=18, rows=2)
    button.hidden = caption.hidden = True
    ask.append(button)
    ask.append(caption)
    option_buttons.append((button, caption))

# -- State
shown_view = "unset"
shown_request = "unset"
scene = "off"
queue_count = 0
request_id = None        # the pending request, while it can still be answered
option_count = 0
status_colour = 0x202020
status_effect = "off"
attention = False
connected = False
talk_down = False        # the talk key is physically held
talking = False          # the pink TALK scene is showing
handsfree = False        # a double tap started hands-free dictation
draft = ""               # the start of the text waiting in Claude's prompt box
draft_words = 0
live_frame = -1
reply_lock_until = 0.0   # ignore repeat taps on an answer button until then
note_until = 0.0         # a temporary message is showing in the band until then


def current_view():
    return shown_view if isinstance(shown_view, dict) else None


def pick_scene(view):
    if talking:
        return "talk"
    if draft and connected:
        return "draft"
    if not connected or not view:
        return "off"
    status = view.get("st")
    if status == "running":
        return "work"
    if status == "stuck":
        return "trouble"
    if status == "needs_input" or view.get("qr"):
        return "ask"
    if view.get("idle"):
        return "idle"
    if status == "completed":
        return "done"
    return "stopped"


def set_progress(done, total):
    filled = min(BAR_W, BAR_W * done // total) if total else 0
    for x in range(BAR_W):
        value = 1 if x < filled else 0
        if progress_bitmap[x, 0] != value:
            for y in range(10):
                progress_bitmap[x, y] = value


def paint_band():
    """Colour the band and tabs for the scene, and write the band's text."""
    view = current_view() or {}
    colour, accent = SCENES[scene]
    band_palette[0] = colour
    age = view.get("age", "")
    if page == NOW:
        if scene == "work":
            left, right = view.get("ph", "") or "Working", age
        elif scene == "ask":
            left = "CLAUDE ASKS" if view.get("qr") else "NEEDS YOU"
            right = age
        elif scene == "done":
            left, right = "DONE", (age + " ago") if age else ""
        elif scene == "trouble":
            left, right = "STUCK", age
        elif scene == "idle":
            left, right = "IDLE", ("done " + age + " ago") if age else ""
        elif scene == "talk":
            left, right = "LISTENING", ""
        elif scene == "draft":
            left = "READY TO SEND"
            right = "%d word%s" % (draft_words, "" if draft_words == 1 else "s")
        elif scene == "stopped":
            left, right = "STOPPED", age
        else:
            left, right = "WAITING FOR MAC", ""
    else:
        plan = view.get("plan")
        if page == PLAN:
            left = ("PLAN  %d of %d done" % (plan[0], plan[1])) if plan and plan[1] else "NO TASK LIST"
        elif page == STEPS:
            left = "THIS TURN, NEWEST FIRST"
        elif page == READ:
            left = "ANSWER"
        else:
            left = "OTHER SESSIONS"
        right = ""
        if page == READ and read_total:
            right = "%d-%d of %d" % (read_at + 1, min(read_at + READ_ROWS, read_total),
                                     read_total)
    stop = scene in ("work", "trouble") and page == NOW
    stop_button.hidden = stop_label.hidden = not stop
    band_right.anchored_position = (346 if stop else 434, 6)
    band_text.text = left[:30]
    band_right.text = right[:14]
    runner.hidden = scene not in ("work", "talk")
    for i, (palette, caption) in enumerate(tab_parts):
        tab = TAB_PAGES[i]
        palette[0] = colour if tab == page else 0x181818
        caption.color = WHITE if tab == page else (
            AMBER if tab == QUEUE and attention else GREY)


def render_now():
    """Fill the NOW page for the current scene."""
    global reply_count
    view = current_view() or {}
    accent = SCENES[scene][1]
    idle = scene == "idle"
    drafting = scene == "draft"
    title.hidden = idle or drafting
    clock.hidden = not idle
    clock.text = view.get("idle", "") if idle else ""
    clock.color = accent
    title.text = "" if title.hidden else wrap(view.get("t", "") or "No session", 26, 2)
    activity.color = accent
    draft_text.text = wrap(draft, 38, 5) if drafting else ""

    replies = []
    plan = view.get("plan")
    stat_add.text = stat_del.text = stat_dur.text = ""
    progress.hidden = True
    zone_line.text = ""
    info_line.color = WHITE

    if scene == "talk":
        if handsfree:
            activity.text = "Hands-free. Tap the top key to\nstop, then the bottom key sends."
        else:
            activity.text = "Speak now. Release to finish,\nthen the bottom key sends it."
        info_line.text = ""
    elif drafting:
        # What is typed or dictated in Claude's prompt box, to check at a
        # glance before sending it.
        activity.text = ""
        info_line.text = "The bottom key sends it too"
        info_line.color = accent
        replies = ("CLEAR", "", "SEND")
    elif scene == "off":
        activity.text = ""
        info_line.text = ""
    elif idle:
        activity.text = ""
        info_line.text = ("Last: " + view.get("t", ""))[:38]
        zone_line.text = wrap(view.get("act", ""), 38, 1)
    else:
        activity.text = wrap(view.get("act", ""), 38, 2)
        replies = (view.get("qr") or [])[:len(REPLY_BOXES)]
        if scene in ("done", "ask", "stopped") and (view.get("nf") or view.get("dur")):
            files = view.get("nf", 0)
            info_line.text = "%d file%s" % (files, "" if files == 1 else "s")
            if files:
                stat_add.text = "+%d" % view.get("add", 0)
                stat_del.text = "-%d" % view.get("del", 0)
            if view.get("dur"):
                stat_dur.text = "took " + view["dur"]
        elif plan and plan[1]:
            info_line.text = ("%d/%d %s" % (plan[0], plan[1], plan[2]))[:38]
        else:
            info_line.text = ""
        if not replies:
            if plan and plan[1]:
                progress_palette[1] = 0x00FF00 if scene != "trouble" else 0xFF4040
                set_progress(plan[0], plan[1])
                progress.hidden = False
            files = view.get("nf", 0)
            if scene == "work" and files:
                zone_line.text = "%d file%s touched" % (files, "" if files == 1 else "s")
            elif scene == "ask":
                zone_line.text = "Answer in the Claude app"

    reply_count = 0 if drafting else len(replies)
    for i, (button, caption, palette) in enumerate(reply_buttons):
        visible = i < len(replies) and bool(replies[i])
        button.hidden = caption.hidden = not visible
        caption.text = wrap(replies[i], 12, 2) if visible else ""
        palette[0] = 0x0050C8 if not drafting else 0x008000 if i else 0x8A2020


def fill_page():
    """Write the text of the visible PLAN, STEPS or QUEUE page."""
    global queue_count, read_top, read_at, read_total, read_key
    view = current_view() or {}
    if page == READ:
        part = view.get("rd")
        if part and part.get("n"):
            if part["k"] != read_key:           # a different answer: start at its top
                read_key, read_top = part["k"], part["at"]
            read_total, read_at = part["n"], part["at"]
            read_body.text = part.get("x", "")
        else:
            read_total = read_at = 0
            read_body.text = "Nothing to read yet" if view else ""
        place_thumb()
        paint_band()
    elif page == PLAN:
        steps = view.get("steps") or []
        for i, row in enumerate(plan_rows):
            if i < len(steps):
                step_text, code = steps[i]
                row.text = ("[x] " if code == 2 else "[>] " if code == 1 else "[ ] ") + step_text
                row.color = 0x40E060 if code == 2 else WHITE if code == 1 else 0x808080
            else:
                row.text = ""
    elif page == STEPS:
        history = view.get("hist") or []
        steps_body.text = "\n".join(history[:8]) if history else "Nothing yet"
    elif page == QUEUE:
        queue = (view.get("q") or [])[:len(queue_rows)]
        queue_count = len(queue)
        for i, row in enumerate(queue_rows):
            if i < queue_count:
                entry = queue[i]
                words, colour, _ = STATUS.get(entry.get("st"), ("?", 0x808080, "dim"))
                row.text = ("%s %s  %s" % (words, entry.get("age", ""),
                                           entry.get("t", "")))[:38]
                row.color = colour
            else:
                row.text = "No other recent sessions" if i == 0 and not queue else ""
                row.color = GREY


def place_thumb():
    """Put the marker on the READ page's right edge where read_top says."""
    spare = read_total - READ_ROWS
    read_thumb.hidden = spare <= 0
    if spare > 0:
        read_thumb.y = TOP + (READ_ROWS * ROW_PX - 28) * min(read_top, spare) // spare


def beat():
    """Tell the Mac which page is showing, and on READ which lines are wanted."""
    if page == READ:
        send("H4 %d %d" % (read_top, read_key))
    else:
        send("H%d" % page)


def scroll_read(lines):
    """Move the READ page by this many lines. True if there was room to move."""
    global read_top, scrolled
    target = max(0, min(read_top + lines, read_total - READ_ROWS))
    if target == read_top:
        return False
    read_top = target
    scrolled = True
    place_thumb()            # the marker moves at once; the text follows from the Mac
    beat()
    return True


def show_page(index):
    global page
    # Empty the page being left so its text stops using memory.
    if page == PLAN:
        for row in plan_rows:
            row.text = ""
    elif page == STEPS:
        steps_body.text = ""
    elif page == QUEUE:
        for row in queue_rows:
            row.text = ""
    elif page == READ:
        read_body.text = ""
    gc.collect()
    changed = index != page
    page = index
    if changed:
        beat()                       # ask the Mac for this page's details now
    for i, group in enumerate(pages):
        group.hidden = i != index
    fill_page()
    paint_band()


def refresh_scene(jump=False):
    """Recompute the scene and redraw what depends on it."""
    global scene
    previous = scene
    scene = pick_scene(current_view())
    # Bring the NOW page forward when something new needs a look.
    if jump and scene != previous and scene in ("ask", "done", "trouble") and page != NOW:
        show_page(NOW)
    render_now()
    paint_band()


def show_view(view):
    global shown_view, status_colour, status_effect, attention
    if view == shown_view:
        return False
    shown_view = view
    if view:
        _, status_colour, status_effect = STATUS.get(view.get("st"), ("?", 0x808080, "dim"))
        attention = bool(view.get("attn"))
    else:
        status_colour, status_effect, attention = 0x202020, "off", False
    refresh_scene(jump=True)
    fill_page()
    return True


def show_draft(words, count):
    """Show (or stop showing) the text waiting in Claude's prompt box."""
    global draft, draft_words
    if words == draft and count == draft_words:
        return False
    appeared = bool(words) and not draft
    draft, draft_words = words, count
    if appeared and page != NOW:
        show_page(NOW)
    refresh_scene()
    return True


def show_request(request):
    global shown_request, request_id, option_count
    if request == shown_request:
        return False
    shown_request = request
    if not request:
        ask.hidden = True
        request_id = None
        return True
    request_id = request.get("id")
    options = (request.get("opts") or [])[:len(OPTION_BOXES)]
    option_count = len(options)
    asking = option_count > 0
    ask_head.text = "CLAUDE ASKS" if asking else "PERMISSION REQUEST"
    ask_tool.text = "" if asking else request.get("tool", "")[:24]
    ask_text.anchored_position = (12, TOP if asking else 92)
    ask_text.text = wrap(request.get("text", ""), 38, 4 if asking else 5)
    deny_palette[0] = 0xB00000
    allow_palette[0] = 0x008000
    for item in (deny_button, allow_button, deny_label, allow_label):
        item.hidden = asking
    for index, (button, caption) in enumerate(option_buttons):
        visible = index < option_count
        button.hidden = caption.hidden = not visible
        if visible:
            caption.text = wrap(options[index], 18, 2)
    ask.hidden = False
    return True


show_page(NOW)
refresh_scene()
display.refresh()
gc.collect()
print("free memory after setup:", gc.mem_free())

# ---- Lights, keys, touch ---------------------------------------------------
pixels = neopixel.NeoPixel(PIXEL_PIN, 2, brightness=0.35, auto_write=False)


class Key:
    """One of the two key switches.

    The board itself watches the keys in the background (the keypad module)
    and queues every press and release, so a quick tap is never missed while
    the program is busy redrawing the screen. A held key can flicker open for
    an instant, so a release only counts once it has lasted RELEASE_TIME.
    """

    RELEASE_TIME = 0.06
    scanner = None
    keys = []

    def __init__(self, number):
        self.number = number
        self.down = False
        self.waiting = []           # True for a press, False for a release
        self.release_at = None
        Key.keys.append(self)

    @classmethod
    def collect(cls):
        event = cls.scanner.events.get()
        while event:
            cls.keys[event.key_number].waiting.append(event.pressed)
            event = cls.scanner.events.get()

    def update(self, now):
        """Return True on press, False on release, None if nothing changed."""
        Key.collect()
        if self.waiting:
            if self.waiting.pop(0):
                if self.release_at is not None:     # only a flicker: still held
                    self.release_at = None
                elif not self.down:
                    self.down = True
                    return True
            elif self.down:
                self.release_at = now
            return None
        if self.release_at is not None and now - self.release_at >= self.RELEASE_TIME:
            self.release_at = None
            self.down = False
            return False
        return None


Key.scanner = keypad.Keys((TALK_PIN, JUMP_PIN), value_when_pressed=False, pull=True,
                          interval=0.02)
talk_key = Key(0)
jump_key = Key(1)
jump_flash_until = 0.0

try:
    touch = adafruit_tsc2007.TSC2007(board.I2C())
except Exception as error:
    print("no touch:", error)
    touch = None
touch_samples = []
touch_idle = 0
drag_anchor = None       # where the finger was when the READ page last moved
drag_moved = False       # this press has scrolled, so it is not also a tap
scrolled = False         # the READ page moved since the main loop last looked


def scaled(colour, level):
    return (int(((colour >> 16) & 0xFF) * level),
            int(((colour >> 8) & 0xFF) * level),
            int((colour & 0xFF) * level))


def light_level(effect, now):
    if effect == "pulse":
        return 0.35 + 0.65 * (0.5 + 0.5 * math.sin(now * 2.2))
    if effect == "blink":
        return 1.0 if int(now * 2.5) % 2 == 0 else 0.08
    if effect == "solid":
        return 0.8
    if effect == "dim":
        return 0.15
    return 0.0


def read_tap(drag=False):
    """Return (x, y) once when a press ends, else None.

    With drag, a finger sliding up or down moves the READ page as it goes,
    one line for each line's height travelled, and that press is not a tap.
    """
    global touch_samples, touch_idle, drag_anchor, drag_moved
    if not touch:
        return None
    pressed = False
    try:
        if touch.touched:
            point = touch.touch
            if point["pressure"] > 100:
                touch_samples.append((point["x"], point["y"]))
                pressed = True
    except OSError:
        return None
    if pressed:
        touch_idle = 0
        count = len(touch_samples)
        if drag and count >= 4:
            # The last three readings together, to steady a jittery screen.
            y = touch_to_screen(sum(s[0] for s in touch_samples[-3:]) // 3,
                                sum(s[1] for s in touch_samples[-3:]) // 3)[1]
            if drag_anchor is None:
                drag_anchor = y
            else:
                travel = drag_anchor - y        # finger up = later lines
                # The first move needs a line and a half, so a tap that
                # wobbles is still a tap.
                if drag_moved or abs(travel) >= ROW_PX * 3 // 2:
                    lines = int(travel / ROW_PX)
                    if lines:
                        drag_anchor -= lines * ROW_PX
                        drag_moved = True
                        scroll_read(lines)
        if count > 90:                          # a long drag: keep the list short
            del touch_samples[:45]
        return None
    touch_idle += 1
    if touch_idle < 3 or not touch_samples:
        return None
    drag_anchor = None
    if drag_moved:
        drag_moved = False
        touch_samples = []
        return None
    samples = touch_samples[len(touch_samples) // 3:] or touch_samples
    touch_samples = []
    if len(samples) < 2:
        return None
    raw_x = sum(s[0] for s in samples) // len(samples)
    raw_y = sum(s[1] for s in samples) // len(samples)
    return touch_to_screen(raw_x, raw_y)


def handle_tap(x, y):
    """Act on a tap. Returns True if the screen needs redrawing."""
    global request_id, reply_lock_until, note_until
    if not ask.hidden:
        if option_count:
            for index in range(option_count):
                if request_id and inside(OPTION_BOXES[index], x, y):
                    send("O %s %d" % (request_id, index))
                    ask_head.text = "ANSWER SENT"
                    for other, (button, caption) in enumerate(option_buttons):
                        if other != index:
                            button.hidden = caption.hidden = True
                    request_id = None
                    return True
        elif request_id and inside(ALLOW_BOX, x, y):
            send("A " + request_id)
            ask_head.text = "APPROVED"
            deny_palette[0] = 0x202020
            request_id = None
            return True
        elif request_id and inside(DENY_BOX, x, y):
            send("D " + request_id)
            ask_head.text = "DENIED"
            allow_palette[0] = 0x202020
            request_id = None
            return True
        return False

    if y >= TAB_Y - 4:
        show_page(TAB_PAGES[min(4, max(0, x // TAB_W))])
        return True
    if page == READ:
        # Lower half: the next screenful. Upper half: the one before. One
        # line is kept from the last screenful so the place is not lost.
        return scroll_read(READ_ROWS - 1 if y >= TOP + READ_ROWS * ROW_PX // 2
                           else 1 - READ_ROWS)
    if page == NOW:
        if scene == "draft":
            # CLEAR and SEND act on the Mac's prompt box; other taps do nothing.
            for index in (0, 2):
                if inside(REPLY_BOXES[index], x, y) and time.monotonic() >= reply_lock_until:
                    reply_lock_until = time.monotonic() + 1.5
                    send("X" if index else "C")
                    band_text.text = "SENDING..." if index else "CLEARING..."
                    note_until = time.monotonic() + 2
                    return True
            return False
        if not stop_button.hidden and inside(STOP_BOX, x, y):
            send("S")
            return False
        for index in range(reply_count):
            if inside(REPLY_BOXES[index], x, y):
                if time.monotonic() < reply_lock_until:
                    return False     # one tap, one answer: ignore repeats
                reply_lock_until = time.monotonic() + 4
                send("R %d" % index)
                # The buttons stay until the Mac confirms by starting a new
                # turn; if it could not send, it says so and they still work.
                band_text.text = "SENDING ANSWER..."
                note_until = time.monotonic() + 4
                return True
        send("T")       # a tap only opens the session; it never submits
    elif page == QUEUE:
        index = (y - QUEUE_TOP) // QUEUE_ROW
        if 0 <= index < queue_count:
            send("Q %d" % index)
    return False


# ---- Screen light -----------------------------------------------------------
# The screen's backlight uses far more battery than everything else together.
# On battery it dims after DIM_AFTER seconds without a key press or a tap, and
# goes dark after OFF_AFTER. Any key or a tap brings it back, and so does a new
# question from Claude. The key lights keep showing the status throughout.
#
# This needs one wire soldered from the screen board's LITE pad to a free pin,
# and that pin's name in settings.toml, for example:
#     SESSIONKEYS_BACKLIGHT = "A1"
# Without that line the screen simply stays on, as before.
DIM_AFTER = 30
OFF_AFTER = 300
DIM_LEVEL = 0.12
BRIGHT, DIM, DARK = 2, 1, 0
backlight = None
_pin = os.getenv("SESSIONKEYS_BACKLIGHT")
if _pin:
    try:
        import pwmio
        backlight = pwmio.PWMOut(getattr(board, _pin), frequency=1000, duty_cycle=65535)
    except Exception as error:
        print("no backlight control:", error)
del _pin
screen = BRIGHT
last_use = time.monotonic()
stale = False            # the picture changed while the screen was dark


def set_screen(level):
    global screen
    if level != screen:
        screen = level
        backlight.duty_cycle = (0, int(65535 * DIM_LEVEL), 65535)[level]


# ---- Main loop --------------------------------------------------------------
last_message = -HOST_TIMEOUT
flash_colour = 0
flash_until = 0.0
last_heartbeat = 0.0
beats = 0
last_slow_pass = 0.0
last_talk_press = last_talk_release = -10.0
tap_guard_until = 0.0
handsfree_pending = False
ending_tap = False       # the current press is the one that ended hands-free

while True:
    now = time.monotonic()
    dirty = False
    used = False             # something happened that should light the screen
    was_dark = screen == DARK
    had_request, had_attention = request_id, attention

    for message in read_messages():
        last_message = now
        if message.get("fx") == "fail":
            # The Mac could not send a tapped answer.
            flash_colour = 0xFF2020
            flash_until = now + 1.2
            band_text.text = "NOT SENT - CLEAR THE BOX"
            note_until = now + 4
            reply_lock_until = 0.0
            dirty = True
        elif "fx" in message:
            flash_colour = AMBER if message["fx"] == "needs" else 0x00FF00
            flash_until = now + 1.8
        if "v" in message:
            part = (message["v"] or {}).get("rd")
            if part and "xx" in part:           # hidden from other radios
                part["x"] = link.reveal(part.pop("xx"))
            dirty |= show_view(message.get("v"))
            dirty |= show_request(message.get("p"))
            if "dx" in message:                 # hidden from other radios
                dirty |= show_draft(link.reveal(message["dx"]), message.get("dn", 0))
            else:
                dirty |= show_draft(message.get("d", ""), message.get("dn", 0))

    if (request_id and request_id != had_request) or (attention and not had_attention):
        used = True          # Claude needs you: light up so it can be read

    if note_until and now > note_until:      # a temporary band message expires
        note_until = 0.0
        paint_band()
        dirty = True

    online = now - last_message < HOST_TIMEOUT
    if online != connected:
        connected = online
        if not online:
            shown_view = "unset"
            draft = ""
            dirty |= show_request(None)
        refresh_scene()
        dirty = True

    # Push-to-talk: tell the Mac at once when the key goes down or up.
    # Nothing is drawn here. Redrawing takes long enough to blur the timing
    # of a quick double tap, so the screen follows a moment later, below.
    change = talk_key.update(now)
    if change is not None:
        used = True
        talk_down = change
        send("PTT1" if change else "PTT0")
        if change:
            ending_tap = handsfree              # this press only ends hands-free
            if handsfree:
                handsfree = False
                tap_guard_until = now + 1.0     # and is not half of a double tap
            elif now - last_talk_press < 0.5 and now > tap_guard_until:
                handsfree_pending = True
            last_talk_press = now
        else:
            last_talk_release = now
            if handsfree_pending:
                handsfree = True
                handsfree_pending = False

    # Show the TALK scene only once the gesture has settled: after a real
    # hold, or a moment after a double tap has started hands-free mode.
    # The press that ends hands-free never brings the TALK scene back.
    want_talk = (talk_down and not ending_tap and now - last_talk_press > 0.35) or (
        handsfree and not talk_down and now - last_talk_release > 0.3)
    if want_talk != talking:
        talking = want_talk
        if talking and page != NOW:
            show_page(NOW)
        refresh_scene()
        dirty = True

    if jump_key.update(now):
        used = True
        jump_flash_until = now + 0.25
        if not was_dark:     # on a dark screen the press only wakes it
            send("J")

    # The touchscreen and the lights are looked after about 30 times a second.
    # Doing both on every pass made each pass slow, and the sliding bar jerky.
    slow_pass = now - last_slow_pass >= 0.03
    if slow_pass:
        last_slow_pass = now
        tap = read_tap(page == READ and ask.hidden and not was_dark)
        if scrolled:
            scrolled = False
            used = dirty = True
        if tap:
            print("tap", tap[0], tap[1])
            used = True
            if not was_dark:     # nobody can aim at a dark screen: just wake
                dirty |= handle_tap(tap[0], tap[1])

    # Lights.
    if not slow_pass:
        pass
    elif now < flash_until and not talk_down:
        level = 1.0 if int((flash_until - now) * 5) % 2 == 0 else 0.05
        pixels[TALK_PIXEL] = pixels[JUMP_PIXEL] = scaled(flash_colour, level)
    else:
        if talk_down or handsfree:
            pixels[TALK_PIXEL] = (255, 0, 0)
        else:
            pixels[TALK_PIXEL] = (12, 12, 12) if connected else (0, 0, 0)
        if now < jump_flash_until:
            pixels[JUMP_PIXEL] = (255, 255, 255)
        elif not connected:
            pixels[JUMP_PIXEL] = (0, 0, 0)
        elif not ask.hidden:
            pixels[JUMP_PIXEL] = scaled(AMBER, light_level("blink", now))
        elif scene == "draft":
            pixels[JUMP_PIXEL] = (0, 150, 190)      # this key will send the draft
        elif attention:
            pixels[JUMP_PIXEL] = scaled(AMBER, light_level("blink", now))
        elif scene == "ask":
            # Finished, but with answers to choose from: it is waiting for you.
            pixels[JUMP_PIXEL] = scaled(AMBER, light_level("solid", now))
        else:
            pixels[JUMP_PIXEL] = scaled(status_colour, light_level(status_effect, now))
    if slow_pass:
        pixels.show()

    # Motion while Claude works or you talk: a light glides under the band,
    # and the band's words get growing dots.
    if used or talk_down or handsfree:
        last_use = now
    if backlight:
        quiet = now - last_use
        if supervisor.runtime.usb_connected or quiet < DIM_AFTER:
            set_screen(BRIGHT)
        else:
            set_screen(DIM if quiet < OFF_AFTER else DARK)

    if screen == DARK:
        pass                 # nothing moves on a dark screen
    elif not runner.hidden and ask.hidden:
        # The bar's place follows the clock, not a step counter, so it moves
        # a little on every pass and slows gently at each end.
        # (Whole milliseconds are used because the seconds clock gets coarse
        # after the pad has been on for some hours.)
        lap = 2300 if scene == "talk" else 3700          # milliseconds there and back
        position = int(204 * (1 - math.cos(supervisor.ticks_ms() % lap * 6.2832 / lap)))
        if position != runner.x:
            runner.x = position
            dirty = True
        if page == NOW:
            # Only the dots change. (A spinner in front of the words meant
            # redrawing the whole line four times a second, and each redraw
            # held the sliding bar still for a moment.)
            frame = int(now * 2)
            if frame != live_frame:
                live_frame = frame
                dots = "." * (frame % 4)
                if scene == "talk":
                    band_text.text = "LISTENING" + dots
                else:
                    words = (current_view() or {}).get("ph", "") or "Working"
                    band_text.text = (words[:27] + dots)
                dirty = True

    if screen == DARK:
        stale |= dirty       # draw it when the screen comes back
    elif dirty or stale:
        stale = False
        display.refresh()

    # A heartbeat lets the Mac helper notice a dead link and reconnect. Over
    # Bluetooth it beats faster while the talk key is held, so the helper can
    # let go of Fn quickly if the pad goes out of range in mid-sentence.
    if now - last_heartbeat > (0.5 if talk_down and link.ble else 2):
        last_heartbeat = now
        beat()                       # also tells the Mac which page is showing
        if last_crash and connected:
            send("E " + last_crash)
            last_crash = None
        beats += 1
        gc.collect()
        if beats % 15 == 0:          # every 30 s, for the USB console
            print("free memory:", gc.mem_free(), " battery:", batt_percent, "%")
            if paint_battery():
                if screen == DARK:
                    stale = True
                else:
                    display.refresh()
    time.sleep(0.01 if screen == DARK else 0.001)
