"""Shared paths and small helpers. Standard library only.

Two folders:
  data/   your inputs (projects.json, tasks.md, decisions.json, metrics.csv, mail.json, calendar.json, alerts.json, time.csv)
  state/  what the dashboard writes (data.json, index.html, decisions.jsonl, actions.jsonl, time/, escalated.json)
Override with --data / --state or the OPS_DATA / OPS_STATE environment variables. Both are git-ignored.
"""
import datetime as dt
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def utf8_stdout():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass


def dirs(argv):
    """Return (data_dir, state_dir) from --data/--state, then env, then ./data and ./state next to this file."""
    def opt(name, env, default):
        if name in argv and argv.index(name) + 1 < len(argv):
            return Path(argv[argv.index(name) + 1]).resolve()
        return Path(os.environ[env]).resolve() if os.environ.get(env) else HERE / default
    return opt("--data", "OPS_DATA", "data"), opt("--state", "OPS_STATE", "state")


def rest(argv):
    """argv without the --data DIR / --state DIR pairs."""
    out, skip = [], False
    for x in argv:
        if skip:
            skip = False
        elif x in ("--data", "--state"):
            skip = True
        else:
            out.append(x)
    return out


def now_iso():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def append_jsonl(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")


def read_jsonl(path):
    path = Path(path)
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass  # a half-written line never stops the dashboard
    return out


def decided(state_dir):
    """Latest decision per key from state/decisions.jsonl: {key: "yes"|"no"}. An "undo" removes the key."""
    out = {}
    for r in read_jsonl(Path(state_dir) / "decisions.jsonl"):
        k, v = r.get("k"), r.get("v")
        if not k:
            continue
        if v == "undo":
            out.pop(k, None)
        elif v in ("yes", "no"):
            out[k] = v
    return out


def ticked(state_dir):
    """Latest tick per task id from state/actions.jsonl: {task_id: True|False}."""
    out = {}
    for r in read_jsonl(Path(state_dir) / "actions.jsonl"):
        if r.get("action") == "todo" and r.get("id"):
            out[r["id"]] = bool(r.get("done"))
    return out
