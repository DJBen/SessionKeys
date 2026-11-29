#!/usr/bin/env python3
"""SessionKeys Mac helper.

Sends a live preview of the Claude Code session you are currently in to the
SessionKeys pad over USB, relays permission requests to the pad's touchscreen,
and opens the Claude app when the jump key is pressed.

    python3 host/sessionkeys.py           run until stopped with Ctrl-C
    python3 host/sessionkeys.py --once    print what would be sent, then exit

The pad is reached over USB unless you ask for Bluetooth (docs/bluetooth.md):

    python3 host/sessionkeys.py --ble-key   make the shared key, show how to install it
    python3 host/sessionkeys.py --ble       Bluetooth only
    python3 host/sessionkeys.py --auto      USB when plugged in, otherwise Bluetooth

Uses only the Python standard library. Bluetooth additionally needs the
'bleak' library, which only the separate host/ble_bridge.py process loads.
"""

import ctypes
import ctypes.util
import glob
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import transport as transports  # noqa: E402  (host/transport.py)

STUCK_AFTER = 5 * 60          # running with no activity this long counts as stuck
FORGET_AFTER = 6 * 3600       # an unfinished turn this old is treated as stopped
OTHERS_WINDOW = 24 * 3600     # other sessions used within this long are counted
TAIL_BYTES = 1_000_000        # how much of a transcript's end to read
QUEUE_SIZE = 5                # other sessions listed on the pad's queue page
IDLE_AFTER = 10 * 60          # a finished session this old shows the idle clock
# The pad shows answer buttons only when a turn ended with its own choices.
# Anything listed here is offered as well when a turn ends without choices.
# A tap types the text into Claude's prompt box and sends it.
QUICK_REPLIES = ()   # e.g. ("Continue", "Run the tests") to always offer some
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}

HOME = os.path.expanduser("~")
SESSION_GLOB = os.path.join(
    HOME, "Library/Application Support/Claude/claude-code-sessions/*/*/local_*.json")
TRANSCRIPT_GLOB = os.path.join(HOME, ".claude/projects/*/{}.jsonl")
ASKING_TOOLS = {"AskUserQuestion", "ExitPlanMode"}
PLAN_TOOLS = {"mcp__ccd_turn__update_plan", "TodoWrite"}
WRAP_TOOL = "mcp__ccd_turn__wrap_up"
QUIET_TOOLS = PLAN_TOOLS | {WRAP_TOOL, "ToolSearch"}

# Permission requests arrive as files written by host/permission_hook.py.
SPOOL = os.path.join(HOME, ".sessionkeys")
REQUESTS = os.path.join(SPOOL, "requests")
ANSWERS = os.path.join(SPOOL, "answers")
ALIVE = os.path.join(SPOOL, "alive")


# ---------------------------------------------------------------- sessions

def recency(session):
    return max(session.get("lastActivityAt") or 0, session.get("lastFocusedAt") or 0)


def load_sessions():
    """Every unarchived desktop Code session, most recently used first.

    "Used" means either the session did something or you opened it, so the
    first one is the session you are in.
    """
    sessions = []
    for path in glob.glob(SESSION_GLOB):
        try:
            with open(path) as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            continue
        if data.get("isArchived") or not data.get("sessionId"):
            continue
        sessions.append(data)
    sessions.sort(key=recency, reverse=True)
    return sessions


def transcript_path(session):
    cli_id = session.get("cliSessionId")
    if not cli_id:
        return None
    matches = glob.glob(TRANSCRIPT_GLOB.format(cli_id))
    return max(matches, key=os.path.getmtime) if matches else None


def parse_time(stamp):
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


def ascii_only(text):
    cleaned = "".join(ch if 32 <= ord(ch) < 127 else " " for ch in str(text or ""))
    return " ".join(cleaned.split())


def tool_label(name, tool_input):
    """A short human description of one tool call."""
    short = name.split("__")[-1] if name.startswith("mcp__") else name
    tool_input = tool_input if isinstance(tool_input, dict) else {}
    detail = ""
    for key in ("description", "file_path", "command", "pattern", "query", "url",
                "prompt", "skill", "path"):
        value = tool_input.get(key)
        if isinstance(value, str) and value.strip():
            detail = os.path.basename(value) if key in ("file_path", "path") else value
            break
    return ascii_only("%s: %s" % (short, detail) if detail else short)


def apply_plan(plan, name, tool_input):
    """Follow the task-list tool calls so we know the current step."""
    if not isinstance(tool_input, dict):
        return plan
    if name == "TodoWrite":
        todos = tool_input.get("todos")
        if isinstance(todos, list):
            return [[ascii_only(t.get("content")), t.get("status", "pending")]
                    for t in todos if isinstance(t, dict)]
        return plan
    if name == WRAP_TOOL:
        return [[text, "completed"] for text, _ in plan]
    items = tool_input.get("items")
    if isinstance(items, list):
        return [[ascii_only(i.get("content")), i.get("status", "pending")]
                for i in items if isinstance(i, dict)]
    if tool_input.get("advance"):
        advanced = False
        for step in plan:
            if step[1] == "in_progress" and not advanced:
                step[1] = "completed"
                advanced = True
            elif step[1] == "pending" and advanced:
                step[1] = "in_progress"
                break
    for number in tool_input.get("done") or []:
        if isinstance(number, (int, float)) and 1 <= int(number) <= len(plan):
            plan[int(number) - 1][1] = "completed"
    start = tool_input.get("start")
    if isinstance(start, (int, float)) and 1 <= int(start) <= len(plan):
        for step in plan:
            if step[1] == "in_progress":
                step[1] = "completed"
        plan[int(start) - 1][1] = "in_progress"
    return plan


_cache = {}


def analyse(path):
    """Read the end of a transcript once per change and summarise it."""
    try:
        stat = os.stat(path)
    except OSError:
        return None
    key = (stat.st_mtime_ns, stat.st_size)
    cached = _cache.get(path)
    if cached and cached[0] == key:
        return cached[1]
    try:
        with open(path, "rb") as fh:
            fh.seek(max(0, stat.st_size - TAIL_BYTES))
            lines = fh.read().decode("utf-8", "replace").split("\n")
    except OSError:
        return None

    info = {"kind": None, "stamp": None, "tools": [], "stop": None, "interrupted": False,
            "text": "", "tool": "", "tool_name": "", "question": "", "plan": [],
            "last_is_tool": False, "hist": [], "files": [], "ask": "", "choices": [],
            "add": 0, "del": 0, "turn_start": None}
    for line in lines:
        if not line.startswith("{"):
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if entry.get("isSidechain"):
            continue
        kind = entry.get("type")
        is_stop = kind == "system" and entry.get("subtype") == "stop_hook_summary"
        if kind not in ("user", "assistant") and not is_stop:
            continue
        message = entry.get("message") if isinstance(entry.get("message"), dict) else {}
        content = message.get("content")
        blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
        info["kind"] = "stop" if is_stop else kind
        info["stamp"] = parse_time(entry.get("timestamp")) or info["stamp"]
        info["tools"] = []
        info["stop"] = message.get("stop_reason")
        info["interrupted"] = False
        if kind == "assistant":
            for block in blocks:
                if block.get("type") == "text" and block.get("text", "").strip():
                    info["text"] = ascii_only(block["text"])[:200]
                    info["last_is_tool"] = False
                elif block.get("type") == "tool_use":
                    name = block.get("name", "")
                    info["tools"].append(name)
                    if name in PLAN_TOOLS or name == WRAP_TOOL:
                        info["plan"] = apply_plan(info["plan"], name, block.get("input"))
                    if name == WRAP_TOOL:
                        # The question and answer buttons the app shows at the
                        # end of a turn; the pad mirrors them as quick replies.
                        wrap = block.get("input") if isinstance(block.get("input"), dict) else {}
                        info["ask"] = ascii_only(wrap.get("ask"))[:185]
                        info["choices"] = []
                        for action in wrap.get("actions") or []:
                            if not isinstance(action, dict):
                                continue
                            words = action.get("label") or str(
                                action.get("action") or "").replace("_", " ").capitalize()
                            words = ascii_only(words)[:24]
                            if words:
                                info["choices"].append(words)
                    if name == "AskUserQuestion":
                        questions = (block.get("input") or {}).get("questions") or [{}]
                        info["question"] = ascii_only(questions[0].get("question"))[:200]
                    if name not in QUIET_TOOLS:
                        info["tool"] = tool_label(name, block.get("input"))[:200]
                        info["tool_name"] = name
                        info["last_is_tool"] = True
                        info["hist"].append(info["tool"][:80])
                        del info["hist"][:-30]
                        if name in EDIT_TOOLS:
                            edit = block.get("input") if isinstance(block.get("input"), dict) else {}
                            base = ascii_only(os.path.basename(edit.get("file_path") or ""))
                            if base and base not in info["files"]:
                                info["files"].append(base)
                            # A rough count of lines written and replaced.
                            for change in [edit] + [c for c in edit.get("edits") or []
                                                    if isinstance(c, dict)]:
                                new = change.get("new_string") or change.get("content") or ""
                                old = change.get("old_string") or ""
                                info["add"] += len(str(new).splitlines())
                                info["del"] += len(str(old).splitlines())
        elif kind == "user":
            text = content if isinstance(content, str) else " ".join(
                b.get("text", "") for b in blocks if b.get("type") == "text")
            if "[Request interrupted" in text:
                info["interrupted"] = True
            elif isinstance(content, str) or any(b.get("type") == "text" for b in blocks):
                # A new prompt from the person starts a fresh turn. A finished
                # task list is cleared so it does not linger as "all steps
                # done"; an unfinished one is kept, since a follow-up often
                # continues it.
                if all(state == "completed" for _, state in info["plan"]):
                    info["plan"] = []
                info["hist"] = []
                info["files"] = []
                info["add"] = info["del"] = 0
                info["turn_start"] = parse_time(entry.get("timestamp"))
                info["ask"] = ""
                info["choices"] = []
                info["text"] = ""
                info["tool"] = ""
                info["last_is_tool"] = False
    _cache[path] = (key, info)
    return info


def session_state(session, now):
    """Return (status, seconds, transcript summary) for one session."""
    path = transcript_path(session)
    activity = (session.get("lastActivityAt") or 0) / 1000
    info = analyse(path) if path else None
    if not info or info["kind"] is None:
        return "stopped", now - activity, info
    activity = max(activity, os.path.getmtime(path))
    stamp = info["stamp"] or activity
    idle = now - activity

    if info["kind"] == "stop":
        return "completed", now - stamp, info
    if info["kind"] == "assistant":
        if any(name in ASKING_TOOLS for name in info["tools"]):
            return "needs_input", now - stamp, info
        if not info["tools"] and info["stop"] in ("end_turn", "stop_sequence"):
            return "completed", now - stamp, info
    elif info["interrupted"]:
        return "stopped", now - stamp, info

    if idle > FORGET_AFTER:
        return "stopped", idle, info
    if idle > STUCK_AFTER:
        return "stuck", idle, info
    turn_start = (session.get("latestUserFrameAt") or 0) / 1000
    return "running", (now - turn_start) if turn_start else idle, info


PHASES = (
    (("Bash", "BashOutput", "KillShell"), "Running a command"),
    (("Edit", "Write", "NotebookEdit", "MultiEdit"), "Editing files"),
    (("Read", "Grep", "Glob", "LS"), "Reading files"),
    (("WebSearch", "WebFetch"), "Searching the web"),
    (("Agent", "Task", "Workflow"), "Running a subagent"),
    (("Skill",), "Loading a skill"),
    (("Artifact",), "Publishing a page"),
)


def phase(info):
    """A few words for what Claude is doing right now in a running turn."""
    if not info or not info["last_is_tool"]:
        return "Thinking"
    name = info["tool_name"]
    for names, words in PHASES:
        if name in names:
            return words
    if "Browser" in name or "chrome" in name:
        return "Using the browser"
    if "computer-use" in name or "Simulator" in name:
        return "Using the computer"
    if name.startswith("mcp__"):
        return "Using a connector"
    return "Using a tool"


def short_age(seconds):
    seconds = max(0, int(seconds))
    if seconds < 60:
        return "<1m"   # no seconds, so the screen is not redrawn every second
    if seconds < 3600:
        return "%dm" % (seconds // 60)
    if seconds < 86400:
        return "%dh" % (seconds // 3600)
    return "%dd" % (seconds // 86400)


def build_view(sessions, now, page=0):
    """The preview of the current session, plus the queue of other sessions.

    Returns (view for the pad, current session, sessions shown in the queue).
    """
    if not sessions:
        return None, None, []
    current = sessions[0]
    status, age, info = session_state(current, now)
    view = {
        "t": ascii_only(current.get("title")) or "Untitled session",
        "st": status,
        "age": short_age(age),
        "ph": phase(info) if status in ("running", "stuck") else "",
        "act": "",
        "plan": None,
        "oth": "",
    }
    if info:
        if status == "needs_input" and info["question"]:
            view["act"] = info["question"]
        elif status in ("running", "stuck") and info["last_is_tool"]:
            view["act"] = info["tool"]
        else:
            view["act"] = info["text"] or info["tool"]
        view["act"] = view["act"][:185]
        plan = info["plan"]
        if plan:
            done = sum(1 for _, state in plan if state == "completed")
            current_step = next((text for text, state in plan if state == "in_progress"), "")
            if not current_step and done == len(plan):
                current_step = "All steps done"
            view["plan"] = [done, len(plan), current_step[:60]]
            # The whole list for the plan page: [text, 0 pending / 1 now / 2 done].
            codes = {"completed": 2, "in_progress": 1}
            steps = [[text[:34], codes.get(state, 0)] for text, state in plan]
            if len(steps) > 8:      # keep the current step in view
                now_at = next((i for i, s in enumerate(steps) if s[1] == 1), done)
                start = max(0, min(now_at - 2, len(steps) - 8))
                steps = steps[start:start + 8]
            if page == 1:           # details are sent only for the visible page,
                view["steps"] = steps   # because the pad has very little memory
        if page == 2:
            view["hist"] = [label[:37] for label in reversed(info["hist"][-8:])]
    if status in ("completed", "stopped"):
        # Mirror the app's own answer buttons when the turn ended with a
        # question; otherwise offer the standard quick replies.
        if info and info["choices"]:
            view["qr"] = info["choices"][:3]
            if info["ask"]:
                view["act"] = info["ask"]
        elif QUICK_REPLIES:
            view["qr"] = list(QUICK_REPLIES)
        if info and status == "completed" and info["turn_start"] and info["stamp"]:
            view["dur"] = short_age(info["stamp"] - info["turn_start"])
        if age >= IDLE_AFTER and not view.get("qr"):
            view["idle"] = time.strftime("%H:%M")     # the pad shows a clock
    if info:
        view["nf"] = len(info["files"])
        view["add"] = info["add"]
        view["del"] = info["del"]

    queue, counts = [], {}
    order = {"needs_input": 0, "stuck": 1, "running": 2, "completed": 3, "stopped": 4}
    for other in sessions[1:]:
        if now - recency(other) / 1000 > OTHERS_WINDOW:
            continue
        other_status, other_age, _ = session_state(other, now)
        counts[other_status] = counts.get(other_status, 0) + 1
        queue.append((order.get(other_status, 9), -recency(other), other, other_status, other_age))
    queue.sort(key=lambda item: item[:2])
    queue = queue[:QUEUE_SIZE]
    if page == 3:
        view["q"] = [{"t": (ascii_only(s.get("title")) or "Untitled")[:28], "st": st,
                      "age": short_age(age)} for _, _, s, st, age in queue]
    words = (("needs_input", "need you"), ("stuck", "stuck"), ("running", "running"))
    parts = ["%d %s" % (counts[key], word) for key, word in words if counts.get(key)]
    view["oth"] = ("Others: " + ", ".join(parts)) if parts else ""
    view["attn"] = bool(counts.get("needs_input") or counts.get("stuck"))
    return view, current, [item[2] for item in queue]


# ------------------------------------------------------------ permissions

def pending_request(now):
    """The oldest live permission request waiting for an answer, if any."""
    oldest = None
    for path in glob.glob(os.path.join(REQUESTS, "*.json")):
        try:
            with open(path) as fh:
                request = json.load(fh)
            os.kill(int(request["pid"]), 0)        # is the waiting hook still alive?
        except (OSError, ValueError, KeyError):
            try:
                os.remove(path)
            except OSError:
                pass
            continue
        if now - request.get("time", 0) > 900:
            continue
        if oldest is None or request["time"] < oldest["time"]:
            oldest = request
    if oldest is None:
        return None
    request = {"id": oldest["id"], "tool": ascii_only(oldest.get("tool"))[:24],
               "text": ascii_only(oldest.get("text"))[:220]}
    options = oldest.get("options")
    if isinstance(options, list) and options:
        request["opts"] = [ascii_only(o)[:36] for o in options[:4]]
    return request


def answer_request(request_id, answer):
    """Hand the pad's answer to the waiting hook: {"allow": bool} or {"option": n}."""
    if not request_id.isalnum():
        return
    os.makedirs(ANSWERS, exist_ok=True)
    temp = os.path.join(ANSWERS, request_id + ".tmp")
    with open(temp, "w") as fh:
        json.dump(answer, fh)
    os.replace(temp, os.path.join(ANSWERS, request_id + ".json"))


def touch_alive():
    os.makedirs(REQUESTS, exist_ok=True)
    with open(ALIVE, "w") as fh:
        fh.write(str(time.time()))


# ------------------------------------------------------------------ actions

def open_url(url):
    subprocess.run(["open", url], check=False)


def log(*parts):
    print(time.strftime("%H:%M:%S"), *parts, flush=True)


class FnKey:
    """Presses and releases the Mac's Fn (Globe) key in software.

    A USB keyboard cannot send Fn: it is not part of the standard keyboard
    protocol. So the pad tells this helper when the talk key goes down and up,
    and the helper posts the same event the built-in keyboard would. macOS
    only allows that for programs you have enabled under
    System Settings > Privacy & Security > Accessibility.
    """

    KEYCODE = 63                # kVK_Function
    FLAGS_CHANGED = 12          # kCGEventFlagsChanged
    FN_FLAG = 0x800000          # kCGEventFlagMaskSecondaryFn
    BASE_FLAGS = 0x100

    def __init__(self):
        self.cg = self.ax = None
        self.asked = False
        try:
            self.cg = ctypes.CDLL(ctypes.util.find_library("CoreGraphics"))
            self.cf = ctypes.CDLL(ctypes.util.find_library("CoreFoundation"))
            self.ax = ctypes.CDLL(ctypes.util.find_library("ApplicationServices"))
            self.cg.CGEventCreateKeyboardEvent.restype = ctypes.c_void_p
            self.cg.CGEventCreateKeyboardEvent.argtypes = [
                ctypes.c_void_p, ctypes.c_uint16, ctypes.c_bool]
            self.cg.CGEventSetType.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            self.cg.CGEventSetFlags.argtypes = [ctypes.c_void_p, ctypes.c_uint64]
            self.cg.CGEventPost.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
            self.cf.CFRelease.argtypes = [ctypes.c_void_p]
            self.ax.AXIsProcessTrusted.restype = ctypes.c_bool
        except (OSError, AttributeError, TypeError) as error:
            log("Fn key unavailable:", error)
            self.cg = None

    def allowed(self):
        return bool(self.ax and self.ax.AXIsProcessTrusted())

    def ask_permission(self):
        """Have macOS show its own "allow accessibility access" dialog, once."""
        if self.asked or not self.ax:
            return
        self.asked = True
        try:
            key = ctypes.c_void_p.in_dll(self.ax, "kAXTrustedCheckOptionPrompt")
            true = ctypes.c_void_p.in_dll(self.cf, "kCFBooleanTrue")
            self.cf.CFDictionaryCreate.restype = ctypes.c_void_p
            self.cf.CFDictionaryCreate.argtypes = [
                ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
                ctypes.POINTER(ctypes.c_void_p), ctypes.c_long,
                ctypes.c_void_p, ctypes.c_void_p]
            options = self.cf.CFDictionaryCreate(
                None, (ctypes.c_void_p * 1)(key.value), (ctypes.c_void_p * 1)(true.value), 1,
                ctypes.addressof(ctypes.c_char.in_dll(self.cf, "kCFTypeDictionaryKeyCallBacks")),
                ctypes.addressof(ctypes.c_char.in_dll(self.cf, "kCFTypeDictionaryValueCallBacks")))
            self.ax.AXIsProcessTrustedWithOptions.restype = ctypes.c_bool
            self.ax.AXIsProcessTrustedWithOptions.argtypes = [ctypes.c_void_p]
            self.ax.AXIsProcessTrustedWithOptions(options)
            self.cf.CFRelease(options)
        except (OSError, AttributeError, ValueError) as error:
            log("could not show the accessibility dialog:", error)

    def set(self, down):
        if not self.cg:
            return
        event = self.cg.CGEventCreateKeyboardEvent(None, self.KEYCODE, down)
        if not event:
            return
        self.cg.CGEventSetType(event, self.FLAGS_CHANGED)
        self.cg.CGEventSetFlags(event, self.BASE_FLAGS | (self.FN_FLAG if down else 0))
        self.cg.CGEventPost(0, event)       # 0 = kCGHIDEventTap
        self.cf.CFRelease(event)


fn_key = FnKey()


class ClaudeWindow:
    """Reads and acts on the prompt box of the Claude app while it is in front.

    Uses macOS accessibility, which this helper is already allowed to use for
    the Fn key. It looks only at the control that has focus, and only when
    that is Claude's prompt box. The start of the text in the box is shown on
    the pad (hidden from other radios over Bluetooth); it is never written to
    the log or to disk.
    """

    BUNDLE = "com.anthropic.claudefordesktop"
    UTF8 = 0x08000100
    RETURN_KEY = 36
    ESCAPE_KEY = 53
    TAB_KEY = 48
    DELETE_KEY = 51
    A_KEY = 0
    COMMAND = 0x100000          # kCGEventFlagMaskCommand

    def __init__(self, keys):
        self.keys = keys            # the FnKey object, for its loaded libraries
        self.enabled_pid = None
        self.claude_pid = self.claude_asn = None    # the Claude app, once seen in front
        self.other_apps = set()     # front apps already known not to be Claude
        self.ready = bool(keys.cg)
        if not self.ready:
            return
        cf, ax = keys.cf, keys.ax
        try:
            cf.CFStringCreateWithCString.restype = ctypes.c_void_p
            cf.CFStringCreateWithCString.argtypes = [
                ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
            cf.CFStringGetLength.restype = ctypes.c_long
            cf.CFStringGetLength.argtypes = [ctypes.c_void_p]
            cf.CFStringGetCString.argtypes = [
                ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
            cf.CFGetTypeID.restype = ctypes.c_ulong
            cf.CFGetTypeID.argtypes = [ctypes.c_void_p]
            cf.CFStringGetTypeID.restype = ctypes.c_ulong
            ax.AXUIElementCreateApplication.restype = ctypes.c_void_p
            ax.AXUIElementCreateApplication.argtypes = [ctypes.c_int]
            ax.AXUIElementCopyAttributeValue.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
            ax.AXUIElementSetAttributeValue.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        except (AttributeError, TypeError):
            self.ready = False

    def _cfstr(self, text):
        return self.keys.cf.CFStringCreateWithCString(None, text.encode(), self.UTF8)

    def _attribute(self, element, name):
        key = self._cfstr(name)
        out = ctypes.c_void_p()
        error = self.keys.ax.AXUIElementCopyAttributeValue(element, key, ctypes.byref(out))
        self.keys.cf.CFRelease(key)
        return out.value if error == 0 else None

    def _text(self, ref):
        cf = self.keys.cf
        if not ref or cf.CFGetTypeID(ref) != cf.CFStringGetTypeID():
            return None
        size = cf.CFStringGetLength(ref) * 4 + 1
        buffer = ctypes.create_string_buffer(size)
        cf.CFStringGetCString(ref, buffer, size, self.UTF8)
        return buffer.value.decode("utf-8", "replace")

    def front_pid(self):
        """The Claude app's process id if it is the frontmost app, else None."""
        try:
            asn = subprocess.run(["lsappinfo", "front"], capture_output=True,
                                 text=True, timeout=2).stdout.strip()
            info = subprocess.run(["lsappinfo", "info", "-only", "bundleid", asn],
                                  capture_output=True, text=True, timeout=2).stdout
            if self.BUNDLE not in info:
                return None
            info = subprocess.run(["lsappinfo", "info", "-only", "pid", asn],
                                  capture_output=True, text=True, timeout=2).stdout
            match = re.search(r"pid = (\d+)", info)
            return int(match.group(1)) if match else None
        except (OSError, subprocess.SubprocessError):
            return None

    def claude_in_front(self):
        """Like front_pid(), but cheaper, for asking twice a second: once
        Claude has been seen in front, one quick question to macOS is enough."""
        try:
            front = subprocess.run(["lsappinfo", "front"], capture_output=True,
                                   text=True, timeout=2).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return None
        if self.claude_pid and front == self.claude_asn:
            return self.claude_pid
        if front in self.other_apps:
            return None
        pid = self.front_pid()
        if pid:
            self.claude_pid, self.claude_asn = pid, front
        else:
            if len(self.other_apps) > 200:
                self.other_apps.clear()
            self.other_apps.add(front)
        return pid

    def prompt(self):
        """(text, hint) of Claude's prompt box if Claude is in front and the
        box has the keyboard; otherwise None. The hint is the grey text the
        app shows in an empty box."""
        if not self.ready or not self.keys.allowed():
            return None
        pid = self.claude_in_front()
        if pid is None:
            return None
        app = self.keys.ax.AXUIElementCreateApplication(pid)
        if not app:
            return None
        try:
            if pid != self.enabled_pid:
                # Ask the app to expose its controls to accessibility tools.
                key = self._cfstr("AXManualAccessibility")
                true = ctypes.c_void_p.in_dll(self.keys.cf, "kCFBooleanTrue")
                self.keys.ax.AXUIElementSetAttributeValue(app, key, true)
                self.keys.cf.CFRelease(key)
                self.enabled_pid = pid
                time.sleep(0.3)
            focused = self._attribute(app, "AXFocusedUIElement")
            if not focused:
                return None
            try:
                if (self._text(self._attribute(focused, "AXRole")) != "AXTextArea"
                        or self._text(self._attribute(focused, "AXDescription")) != "Prompt"):
                    return None
                return ((self._text(self._attribute(focused, "AXValue")) or "").strip(),
                        self._text(self._attribute(focused, "AXPlaceholderValue")) or "")
            finally:
                self.keys.cf.CFRelease(focused)
        finally:
            self.keys.cf.CFRelease(app)

    def prompt_waiting(self):
        """True when Claude is in front and its focused prompt box has text."""
        found = self.prompt()
        return bool(found and found[0])

    # Labels this helper will never press as a button, whatever a session
    # offers: permission decisions stay on the pad's own APPROVE / DENY flow.
    NEVER_PRESS = {"allow", "allow once", "always allow", "allow for this session",
                   "approve", "deny", "yes", "ok"}

    def press_button(self, label):
        """Press the button with this label in Claude's front window.

        Returns True if such a button was found and pressed. Used for the
        answer buttons the app shows at the end of a turn.
        """
        if not self.ready or not self.keys.allowed() or label.lower() in self.NEVER_PRESS:
            return False
        pid = self.front_pid()
        if pid is None:
            return False
        cf, ax = self.keys.cf, self.keys.ax
        cf.CFArrayGetCount.restype = ctypes.c_long
        cf.CFArrayGetCount.argtypes = [ctypes.c_void_p]
        cf.CFArrayGetValueAtIndex.restype = ctypes.c_void_p
        cf.CFArrayGetValueAtIndex.argtypes = [ctypes.c_void_p, ctypes.c_long]
        ax.AXUIElementPerformAction.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        app = ax.AXUIElementCreateApplication(pid)
        if not app:
            return False
        start = self._attribute(app, "AXFocusedWindow") or app
        wanted = label.lower()
        match, stack, visited, deadline = None, [start], 0, time.time() + 2
        while stack and visited < 8000 and time.time() < deadline:
            element = stack.pop()
            visited += 1
            if self._text(self._attribute(element, "AXRole")) == "AXButton":
                name = (self._text(self._attribute(element, "AXTitle"))
                        or self._text(self._attribute(element, "AXDescription")) or "")
                if ascii_only(name)[:24].lower() == wanted:
                    match = element          # keep the last one: the newest turn
            children = self._attribute(element, "AXChildren")
            if children:
                for i in range(cf.CFArrayGetCount(children) - 1, -1, -1):
                    stack.append(cf.CFArrayGetValueAtIndex(children, i))
        if not match:
            return False
        action = self._cfstr("AXPress")
        error = ax.AXUIElementPerformAction(match, action)
        cf.CFRelease(action)
        return error == 0

    def prompt_focused(self):
        """True when Claude is in front with its prompt box focused (empty or not)."""
        return self.prompt() is not None

    def focus_prompt(self, wait=3.0):
        """Put the keyboard in Claude's prompt box, once Claude is in front.

        Called after Claude was asked to come forward, so that talking or
        typing straight away lands in the box. Returns True if the box has
        the keyboard afterwards. Only focus moves: nothing is typed or sent.
        """
        if not self.ready or not self.keys.allowed():
            return False
        deadline = time.time() + wait
        pid = self.front_pid()
        while pid is None and time.time() < deadline:
            time.sleep(0.1)
            pid = self.front_pid()
        if pid is None:
            return False
        time.sleep(0.4)                  # let the session's page settle
        if self.prompt() is not None:
            return True
        cf, ax = self.keys.cf, self.keys.ax
        cf.CFArrayGetCount.restype = ctypes.c_long
        cf.CFArrayGetCount.argtypes = [ctypes.c_void_p]
        cf.CFArrayGetValueAtIndex.restype = ctypes.c_void_p
        cf.CFArrayGetValueAtIndex.argtypes = [ctypes.c_void_p, ctypes.c_long]
        app = ax.AXUIElementCreateApplication(pid)
        if not app:
            return False
        stack, visited, deadline = [self._attribute(app, "AXFocusedWindow") or app], 0, time.time() + 2
        while stack and visited < 8000 and time.time() < deadline:
            element = stack.pop()
            visited += 1
            if (self._text(self._attribute(element, "AXRole")) == "AXTextArea"
                    and self._text(self._attribute(element, "AXDescription")) == "Prompt"):
                key = self._cfstr("AXFocused")
                true = ctypes.c_void_p.in_dll(cf, "kCFBooleanTrue")
                ax.AXUIElementSetAttributeValue(element, key, true)
                cf.CFRelease(key)
                time.sleep(0.15)
                return self.prompt() is not None
            children = self._attribute(element, "AXChildren")
            if children:
                for i in range(cf.CFArrayGetCount(children) - 1, -1, -1):
                    stack.append(cf.CFArrayGetValueAtIndex(children, i))
        return False

    def type_text(self, text):
        """Type text as if from the keyboard, a few characters per event."""
        cg = self.keys.cg
        cg.CGEventKeyboardSetUnicodeString.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_uint16)]
        for start in range(0, len(text), 16):
            chunk = text[start:start + 16]
            units = (ctypes.c_uint16 * len(chunk))(*[ord(ch) for ch in chunk])
            for down in (True, False):
                event = cg.CGEventCreateKeyboardEvent(None, 0, down)
                if event:
                    cg.CGEventKeyboardSetUnicodeString(event, len(chunk), units)
                    cg.CGEventPost(0, event)
                    self.keys.cf.CFRelease(event)
            time.sleep(0.02)

    def press_return(self):
        self.press_key(self.RETURN_KEY)

    def press_key(self, keycode, flags=0):
        for down in (True, False):
            event = self.keys.cg.CGEventCreateKeyboardEvent(None, keycode, down)
            if event:
                if flags:
                    self.keys.cg.CGEventSetFlags(event, flags)
                self.keys.cg.CGEventPost(0, event)
                self.keys.cf.CFRelease(event)
            time.sleep(0.02)


claude_window = ClaudeWindow(fn_key)

DRAFT_CHARS = 186    # how much of the prompt box the pad shows: five lines


def read_draft():
    """What is typed or dictated in Claude's prompt box, for the pad to show.

    Returns None when Claude is not in front with its prompt box in use, or
    the box is empty; otherwise {"d": the start of the text, "dn": words}.
    """
    found = claude_window.prompt()
    if not found or not found[0]:
        return None
    words = found[0].split()
    shown = ascii_only(found[0]) or "(nothing this screen can show)"
    if len(shown) > DRAFT_CHARS:
        shown = shown[:DRAFT_CHARS].rstrip() + " ..."
    return {"d": shown, "dn": len(words)}


def play(sound):
    """Play one of macOS's built-in alert sounds without waiting for it."""
    path = "/System/Library/Sounds/%s.aiff" % sound
    if os.path.exists(path):
        subprocess.Popen(["afplay", path])


class Watcher:
    """Notices when the current session finishes a long turn or starts waiting."""

    LONG_TURN = 30   # seconds a turn must run before its finish is announced

    def __init__(self):
        self.session = None
        self.status = None
        self.running_since = None

    def effect(self, current, view, now):
        if not current or not view:
            return None
        sid, status = current["sessionId"], view["st"]
        result = None
        if sid == self.session and status != self.status:
            ran = now - self.running_since if self.running_since else 0
            if status == "completed" and self.status in ("running", "stuck") \
                    and ran >= self.LONG_TURN:
                result = "done"
            elif status == "needs_input":
                result = "needs"
        if sid != self.session or status != self.status:
            if status in ("running", "stuck"):
                if sid != self.session or self.status not in ("running", "stuck"):
                    self.running_since = now
            else:
                self.running_since = None
        self.session, self.status = sid, status
        return result


def focus_prompt_soon():
    """After a jump: put the keyboard in Claude's prompt box, without holding
    up the pad (the talk key may be pressed straight after the jump key)."""
    def work():
        try:
            if not claude_window.focus_prompt():
                log("jump: could not put the keyboard in Claude's prompt box")
        except Exception as error:       # never let this stop the helper
            log("jump: focusing the prompt box failed:", error)
    threading.Thread(target=work, daemon=True).start()


SEND_AFTER_TALK = 6          # seconds a send pressed after dictating stays wanted
last_talk_up = 0.0
send_when_text_until = 0.0


def send_dictation_when_ready(draft, now):
    """Carry out a send that was pressed before the dictated words arrived."""
    global send_when_text_until
    if not send_when_text_until:
        return
    if draft:
        send_when_text_until = 0.0
        time.sleep(0.25)                 # let the dictation app finish typing
        if claude_window.prompt_waiting():
            log("the dictated words arrived -> submit")
            claude_window.press_return()
    elif now > send_when_text_until:
        send_when_text_until = 0.0
        log("no dictated words arrived; nothing sent")


def handle_line(line, current, view, send, queue):
    global last_talk_up, send_when_text_until
    if line[:2] == "E ":                             # the pad restarted after an error
        log("the pad restarted itself after an error:", line[2:])
    elif line[:2] == "Q " and line[2:].isdigit():      # a row on the queue page
        index = int(line[2:])
        if index < len(queue):
            log("queue ->", queue[index].get("title"))
            open_url("claude://code/continue?session=%s" % queue[index]["sessionId"])
    elif line[:2] == "R " and line[2:].isdigit() and current:   # a quick reply
        index = int(line[2:])
        replies = (view or {}).get("qr") or []
        if index < len(replies):
            open_url("claude://code/continue?session=%s" % current["sessionId"])
            time.sleep(0.8)              # let the app come forward first
            if claude_window.press_button(replies[index]):
                # The app's own answer button: works even with a draft in
                # the prompt box, and leaves that draft alone.
                log("answer button pressed:", replies[index])
            elif not claude_window.prompt_focused():
                log("quick reply not sent: Claude's prompt box is not focused")
                send({"fx": "fail"})
            elif claude_window.prompt_waiting():
                # Never add to, or send, something already typed in the box.
                log("quick reply not sent: the prompt box already has text")
                send({"fx": "fail"})
            else:
                log("quick reply sent:", replies[index])
                claude_window.type_text(replies[index])
                time.sleep(0.15)
                claude_window.press_return()
    elif line == "S" and current:        # STOP button on the touchscreen
        log("stop ->", current.get("title"))
        open_url("claude://code/continue?session=%s" % current["sessionId"])
        time.sleep(0.8)                  # let the app come forward first
        claude_window.press_key(claude_window.ESCAPE_KEY)
    elif line in ("J", "X") and claude_window.prompt_waiting():
        # Claude is already in front with a prompt typed or dictated: send it.
        log("jump key -> submit the waiting prompt" if line == "J"
            else "SEND on the pad -> submit the waiting prompt")
        claude_window.press_return()
    elif line == "C" and claude_window.prompt_waiting():
        # CLEAR on the pad: select everything in the prompt box and delete it.
        # Checked just above: the keyboard is in Claude's prompt box.
        log("CLEAR on the pad -> empty the prompt box")
        claude_window.press_key(claude_window.A_KEY, claude_window.COMMAND)
        claude_window.press_key(claude_window.DELETE_KEY)
    elif line == "J" and time.time() - last_talk_up < SEND_AFTER_TALK and claude_window.prompt_focused():
        # Pressed right after dictating, before the words have landed in the
        # box: remember it, and send as soon as they do (see run()).
        send_when_text_until = time.time() + SEND_AFTER_TALK
        log("jump key -> will submit when the dictated words arrive")
    elif line in ("X", "C"):             # the box emptied or lost focus meanwhile
        log("pad asked to", "send" if line == "X" else "clear", "but the prompt box is not in use")
    elif line in ("J", "T"):             # jump key, or a tap on the preview
        if view and view.get("attn"):
            log("jump -> a session that needs you")
            open_url("claude://code/needs-input")
            focus_prompt_soon()
        elif current:
            log("jump ->", current.get("title"))
            open_url("claude://code/continue?session=%s" % current["sessionId"])
            focus_prompt_soon()
    elif line[:2] in ("A ", "D "):       # approve / deny from the touchscreen
        allow = line[0] == "A"
        log("pad", "APPROVED" if allow else "DENIED", "request", line[2:])
        answer_request(line[2:].strip(), {"allow": allow})
    elif line[:2] == "O ":               # an answer button on the touchscreen
        parts = line.split()
        if len(parts) == 3 and parts[2].isdigit():
            log("pad answered request", parts[1], "with option", int(parts[2]) + 1)
            answer_request(parts[1], {"option": int(parts[2])})
    elif line in ("PTT1", "PTT0"):       # talk key down / up -> Fn down / up
        down = line == "PTT1"
        fn_key.set(down)
        if down and not fn_key.allowed():
            log("talk key pressed, but this program is not allowed to press Fn yet:"
                " enable it under Privacy & Security > Accessibility")
            fn_key.ask_permission()
        elif down:
            log("talk key down -> Fn")
        else:
            last_talk_up = time.time()
            log("talk key up")


def run(mode="usb"):
    link = transports.make_transport(mode, log)
    link_up = False
    search_logged = False
    last_sent = None
    last_send_time = 0.0
    watcher = Watcher()
    verbose = "--verbose" in sys.argv
    last_heard = time.time()
    talk_held = False
    log("allowed to press Fn:", fn_key.allowed(), "- running as", sys.executable,
        "- link:", mode)
    fn_key.set(False)                        # start from a known released state
    pad_page = 0

    def send(message):
        link.send(json.dumps(message, separators=(",", ":")).encode())

    while True:
        if not link_up:
            try:
                where = link.open()
            except OSError as error:
                log("cannot open the link to the pad:", error)
                time.sleep(2)
                continue
            if where is None:
                if link.announce_search or not search_logged:
                    log("pad not found, retrying")
                search_logged = True
                time.sleep(2)
                continue
            log("connected on", where)
            link_up = True
            search_logged = False
            last_sent = None
            fn_key.set(False)                # a reload may have swallowed a key-up
            talk_held = False
            last_heard = time.time()

        now = time.time()
        touch_alive()
        view, current, queue = build_view(load_sessions(), now, pad_page)
        message = {"v": view, "p": pending_request(now)}
        draft = read_draft()
        send_dictation_when_ready(draft, now)
        if draft:
            message.update(draft)
        payload = json.dumps(message, separators=(",", ":"))
        try:
            if payload != last_sent or now - last_send_time > 2:
                if draft:
                    # Over Bluetooth the typed text travels hidden ("dx").
                    hide = getattr(link, "conceal", None)
                    hidden = hide(draft["d"].encode()) if hide else None
                    if hidden:
                        del message["d"]
                        message["dx"] = hidden
                    link.send(json.dumps(message, separators=(",", ":")).encode())
                    message["d"] = "(%d characters)" % len(draft["d"])
                    message.pop("dx", None)
                else:
                    link.send(payload.encode())
                if payload != last_sent and verbose:      # never the typed text
                    log("sent", json.dumps(message, separators=(",", ":")))
                last_sent, last_send_time = payload, now

            effect = watcher.effect(current, view, now)
            if effect:
                log("effect:", effect, "-", current.get("title"))
                send({"fx": effect})
                play("Glass" if effect == "done" else "Submarine")

            lines = link.receive(0.5)
            if lines:
                last_heard = time.time()
                for raw in lines:
                    if raw[:1] == b"H":          # heartbeat, with the visible page
                        digits = raw[1:].strip()
                        pad_page = int(digits) if digits.isdigit() else 0
                        continue
                    line = raw.strip().decode("ascii", "replace")
                    if line in ("PTT1", "PTT0"):
                        talk_held = line == "PTT1"
                    handle_line(line, current, view, send, queue)
            elif time.time() - last_heard > 8:
                # The pad sends a heartbeat every 2 s. Silence means the link
                # went stale (for example after the pad reloaded), so reopen it.
                raise OSError("no heartbeat from the pad")
            if talk_held and link.kind == "ble" and time.time() - last_heard > 2:
                # Over Bluetooth the pad beats twice a second while the talk
                # key is held. Two silent seconds mean it has gone out of
                # range, and the key-up will never arrive.
                log("talk key: lost touch with the pad, releasing Fn")
                fn_key.set(False)
                talk_held = False
        except OSError as error:
            log("pad disconnected:", error)
            fn_key.set(False)                # never leave Fn stuck down
            talk_held = False
            link.close()
            link_up = False
            time.sleep(1)


def link_mode():
    if "--ble" in sys.argv:
        return "ble"
    return "auto" if "--auto" in sys.argv else "usb"


def show_key():
    key = transports.load_key(create=True).decode()
    print("The Bluetooth key is stored in", transports.KEY_FILE)
    print("Add this line to settings.toml on the pad's CIRCUITPY drive, then press")
    print("the pad's reset button once:\n")
    print('SESSIONKEYS_BLE_KEY = "%s"\n' % key)
    print("Anyone who has this key can act as your pad or your Mac. Do not share it.")


if __name__ == "__main__":
    if "--once" in sys.argv:
        the_view = build_view(load_sessions(), time.time())[0]
        print(json.dumps({"v": the_view, "p": pending_request(time.time())}, indent=2))
    elif "--ble-key" in sys.argv:
        show_key()
    else:
        try:
            run(link_mode())
        except KeyboardInterrupt:
            pass
        finally:
            try:
                os.remove(ALIVE)
            except OSError:
                pass
