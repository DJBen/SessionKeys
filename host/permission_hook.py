#!/usr/bin/env python3
"""Claude Code PermissionRequest hook for the SessionKeys pad.

When Claude Code is about to ask you something, this script shows it on the
pad's touchscreen and waits for your press there. It never decides by itself:

  * permission request, pad says APPROVE -> the tool call is allowed
  * permission request, pad says DENY    -> the tool call is denied
  * multiple-choice question, pad button -> that option is given as the answer
  * no press in time, or the pad helper is not running -> prints nothing,
    so Claude Code falls back to its normal prompt

Try it without touching any Claude settings:

    python3 host/permission_hook.py --test             fake permission request
    python3 host/permission_hook.py --test-question    fake question
    (add  --wait 300  to keep it on the pad for up to five minutes)

To use it for real, YOU add it to the "hooks" section of
~/.claude/settings.json. It is deliberately not installed automatically.
"""

import json
import os
import sys
import time
import uuid

WAIT_SECONDS = 100            # keep below the hook timeout set in settings (120)
HOME = os.path.expanduser("~")
SPOOL = os.path.join(HOME, ".sessionkeys")
REQUESTS = os.path.join(SPOOL, "requests")
ANSWERS = os.path.join(SPOOL, "answers")
ALIVE = os.path.join(SPOOL, "alive")

TEST_PERMISSION = {"tool_name": "Bash",
                   "tool_input": {"command": "echo 'SessionKeys approval test'"}}
TEST_QUESTION = {"tool_name": "AskUserQuestion", "tool_input": {"questions": [{
    "question": "Which fruit should the test pick?", "header": "Test",
    "multiSelect": False,
    "options": [{"label": "Apple", "description": ""},
                {"label": "Banana", "description": ""},
                {"label": "Cherry", "description": ""}]}]}}


def helper_running():
    try:
        return time.time() - os.path.getmtime(ALIVE) < 10
    except OSError:
        return False


def describe(tool_input):
    """The part of a tool call a person needs to read before deciding."""
    if not isinstance(tool_input, dict):
        return str(tool_input)
    for key in ("command", "file_path", "url", "path", "query", "prompt"):
        value = tool_input.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return json.dumps(tool_input)[:300]


def single_question(tool_input):
    """Return (question text, option labels) if this is one simple question."""
    questions = tool_input.get("questions") if isinstance(tool_input, dict) else None
    if not isinstance(questions, list) or len(questions) != 1:
        return None
    question = questions[0]
    options = question.get("options") or []
    labels = [o.get("label") for o in options if isinstance(o, dict) and o.get("label")]
    if question.get("multiSelect") or not 2 <= len(labels) <= 4:
        return None
    return question.get("question", ""), labels


def wait_for_answer(request, seconds):
    request_path = os.path.join(REQUESTS, request["id"] + ".json")
    answer_path = os.path.join(ANSWERS, request["id"] + ".json")
    os.makedirs(REQUESTS, exist_ok=True)
    with open(request_path, "w") as fh:
        json.dump(request, fh)
    deadline = time.time() + seconds
    try:
        while time.time() < deadline and helper_running():
            try:
                with open(answer_path) as fh:
                    return json.load(fh)
            except (OSError, ValueError):
                time.sleep(0.15)
    finally:
        for path in (request_path, answer_path):
            try:
                os.remove(path)
            except OSError:
                pass
    return None


def main():
    args = sys.argv[1:]
    testing = "--test" in args or "--test-question" in args
    if "--test-question" in args:
        event = TEST_QUESTION
    elif testing:
        event = TEST_PERMISSION
    else:
        try:
            event = json.load(sys.stdin)
        except ValueError:
            return
    seconds = 30 if testing else WAIT_SECONDS
    if "--wait" in args:
        seconds = int(args[args.index("--wait") + 1])

    if not helper_running():
        if testing:
            print("The pad helper is not running, so the hook would stay silent.")
        return

    tool_name = event.get("tool_name", "?")
    tool_input = event.get("tool_input")
    request = {"id": uuid.uuid4().hex[:8], "pid": os.getpid(), "time": time.time()}
    question = single_question(tool_input) if tool_name == "AskUserQuestion" else None
    if tool_name == "AskUserQuestion" and question is None:
        return                      # several questions or multi-select: use the app
    if question:
        request.update(tool="Question", text=question[0], options=question[1])
    else:
        request.update(tool=tool_name, text=describe(tool_input))
    if testing:
        print("Request %s is on the pad. Waiting up to %d s for a press..."
              % (request["id"], seconds), flush=True)

    answer = wait_for_answer(request, seconds)
    if answer is None:
        if testing:
            print("No press on the pad. The normal prompt would be used.")
        return

    if question and isinstance(answer.get("option"), int) \
            and 0 <= answer["option"] < len(question[1]):
        chosen = question[1][answer["option"]]
        updated = dict(tool_input)
        updated["answers"] = {question[0]: chosen}
        decision = {"behavior": "allow", "updatedInput": updated}
        summary = "answered: " + chosen
    elif not question and answer.get("allow") is True:
        decision = {"behavior": "allow"}
        summary = "APPROVE"
    elif not question and answer.get("allow") is False:
        decision = {"behavior": "deny", "message": "Denied from the SessionKeys pad."}
        summary = "DENY"
    else:
        return
    if testing:
        print("Pad", summary)
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PermissionRequest",
                                             "decision": decision}}))


if __name__ == "__main__":
    main()
