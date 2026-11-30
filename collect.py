"""Reads the input files in data/ and writes state/data.json, the one object the page is built from.

  python collect.py [--data DIR] [--state DIR] [--today YYYY-MM-DD]

Inputs (all optional except projects.json; a missing file shows as "missing" under Data sources):
  projects.json   groups, projects, agents, time target and cap
  tasks.md        "- [ ] shop: Reorder boxes (due 2026-11-28)"; "[x]" = done
  decisions.json  [{"key", "project", "text", "why"}]  proposals from your agents
  metrics.csv     date,project,site,sessions,orders,revenue  (a daily web analytics export)
  mail.json       [{"project", "channel", "subject", "received"}]  threads waiting for your reply
  calendar.json   [{"date", "time", "title"}]
  alerts.json     [{"project", "kind": "warn"|"bad", "label", "value", "action"}]  things that broke
  time.csv        date,project,minutes,what,source  your own hours (timelog.py adds to state/time/)
Clicks saved by server.py (state/decisions.jsonl, state/actions.jsonl) are read back here too.

A broken projects.json stops with a message saying what is wrong. Any other broken file shows as
"error: ..." under Data sources and only its own panel stays empty. Text from these files is shown as
text only, never run or followed.
"""
import csv
import datetime as dt
import hashlib
import json
import math
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # python -I leaves the script folder off sys.path
import timelog  # noqa: E402
from common import decided, dirs, now_iso, rest, ticked, utf8_stdout  # noqa: E402

TASK = re.compile(r"^\s*[-*] \[( |x|X)\] ([a-z0-9][a-z0-9-]*): (.+?)(?:\s+\(due (\d{4}-\d{2}-\d{2})\))?\s*$")
KEY = re.compile(r"^[A-Za-z0-9._-]{1,50}$")  # fits Telegram's 64-byte button data with "d:" and ":yes"
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


class ConfigError(ValueError):
    pass


def task_id(project, text):
    return "t-" + hashlib.sha1(f"{project}:{text}".encode("utf-8")).hexdigest()[:10]


def num(v):
    """1234567 -> '1 234 567' (space as thousands separator, no locale needed)."""
    return f"{round(v):,}".replace(",", " ")


def number(v):
    """A finite float from a cell, or None (blank, text, inf, nan)."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def date(v):
    try:
        return dt.date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def s(v):
    """Any JSON value as display text (None -> '')."""
    return "" if v is None else v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)


def change(cur, prev):
    """Yesterday vs. the average of the 7 days before it -> ('+12 %', up, down)."""
    if not prev or not any(prev):
        return "", 0, 0
    base = sum(prev) / len(prev)
    if base == 0:
        return "", 0, 0
    pct = round((cur - base) / base * 100)
    return (f"+{pct} %" if pct > 0 else f"{pct} %"), int(pct >= 5), int(pct <= -5)


def read(path):
    return Path(path).read_text(encoding="utf-8-sig")  # -sig: a BOM from Notepad does not eat the first line


def load_config(data_dir):
    """projects.json, checked. Raises ConfigError with a readable message."""
    p = Path(data_dir) / "projects.json"
    try:
        cfg = json.loads(read(p))
    except FileNotFoundError:
        raise ConfigError(f"no projects.json in {data_dir} - run: python examples/make_sample_data.py data")
    except (ValueError, UnicodeDecodeError) as e:
        raise ConfigError(f"projects.json is not valid UTF-8 JSON: {e}")

    def need(cond, msg):
        if not cond:
            raise ConfigError("projects.json: " + msg)

    need(isinstance(cfg, dict), "must be an object")
    need(isinstance(cfg.get("projects"), dict) and cfg["projects"], '"projects" must be an object with at least one project')
    for pid, pr in cfg["projects"].items():
        need(isinstance(pr, dict), f'project "{pid}" must be an object')
        need(isinstance(pr.get("name"), str) and pr["name"], f'project "{pid}" needs a "name"')
        need(isinstance(pr.get("lead", ""), str), f'project "{pid}": "lead" must be a string')
        need(isinstance(pr.get("team", []), list) and all(isinstance(a, str) for a in pr.get("team", [])), f'project "{pid}": "team" must be a list of strings')
        need(pr.get("snooze_until") in (None, "") or (isinstance(pr["snooze_until"], str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", pr["snooze_until"])
                                                       and date(pr["snooze_until"]) is not None), f'project "{pid}": "snooze_until" must be YYYY-MM-DD')
        links = pr.get("links", [])
        need(isinstance(links, list) and all(isinstance(x, list) and len(x) == 2 and all(isinstance(y, str) for y in x) for x in links),
             f'project "{pid}": "links" must be a list of ["label", "https://..."] pairs')
    need(isinstance(cfg.get("groups", []), list), '"groups" must be a list')
    for g in cfg.get("groups", []):
        need(isinstance(g, dict) and isinstance(g.get("id"), str) and isinstance(g.get("name"), str) and isinstance(g.get("ids"), list),
             'each group needs "id", "name" and a list "ids"')
    need(isinstance(cfg.get("agents", {}), dict), '"agents" must be an object')
    t = cfg.get("time", {})
    need(isinstance(t, dict), '"time" must be an object')
    for k in ("target_h", "cap_h"):
        v = t.get(k, 1)
        need(isinstance(v, (int, float)) and not isinstance(v, bool) and 0 < v < 1000, f'"time.{k}" must be a number of hours')
    v = cfg.get("mail_late_days", 3)
    need(isinstance(v, int) and not isinstance(v, bool) and v >= 0, '"mail_late_days" must be a whole number')
    return cfg


class Sources:
    """Reads each input once and records its health for META.sources."""

    def __init__(self, data_dir):
        self.dir, self.status = Path(data_dir), {}

    def fail(self, label, e):
        self.status[label] = f"error: {type(e).__name__}: {str(e)[:60]}"

    def json(self, name, label, default):
        p = self.dir / name
        if not p.exists():
            self.status[label] = "missing"
            return default
        try:
            v = json.loads(read(p))
            if not isinstance(v, type(default)):
                raise ValueError("wrong shape")
            self.status[label] = "ok"
            return v
        except (OSError, ValueError) as e:
            self.fail(label, e)
            return default

    def text(self, name, label):
        p = self.dir / name
        if not p.exists():
            self.status[label] = "missing"
            return ""
        try:
            t = read(p)
        except (OSError, ValueError) as e:
            self.fail(label, e)
            return ""
        self.status[label] = "ok"
        return t

    def csv(self, name, label):
        txt = self.text(name, label)
        return list(csv.DictReader(txt.splitlines())) if txt else []


def collect(data_dir, state_dir, today=None):
    today = today or dt.date.today()
    yesterday = today - dt.timedelta(days=1)
    src = Sources(data_dir)
    cfg = load_config(data_dir)
    tcfg = cfg.get("time", {})
    target, cap = tcfg.get("target_h", 2), tcfg.get("cap_h", 4)
    late_days = cfg.get("mail_late_days", 3)
    currency = s(cfg.get("currency", "EUR"))

    # Hidden and snoozed projects drop out everywhere, including groups.
    visible = {pid: p for pid, p in cfg["projects"].items()
               if not p.get("hidden") and not (p.get("snooze_until") and today < date(p["snooze_until"]))}
    P = {pid: {"group": None, "name": p["name"], "lead": p.get("lead", ""), "team": p.get("team", []),
               "links": p.get("links", []), "time": 0, "dec": [], "todo": [], "wait": [], "alerts": [], "kpi": [],
               "chart": {"metric": "", "s": []}, "verdict": ["good", "", None]} for pid, p in visible.items()}
    groups = {}
    for g in cfg.get("groups", []):
        gids = [i for i in g["ids"] if isinstance(i, str) and i in P and P[i]["group"] is None]
        if gids:
            groups[g["id"]] = {"name": g["name"], "ids": gids}
            for i in gids:
                P[i]["group"] = g["id"]
    loose = [i for i in P if P[i]["group"] is None]
    if loose:
        groups["other"] = {"name": "Other", "ids": loose}
    proj = lambda v: v if isinstance(v, str) and v in P else None  # noqa: E731

    def alert(pid, kind, label, value, action):
        label, value, action = s(label), s(value), s(action)
        P[pid]["alerts"].append([kind, f"{label} · {value} · {action}", {"label": label, "value": value, "action": action, "href": f"#{pid}"}])

    def guarded(label, fn):
        """One broken input file empties its own panel, never the whole page."""
        try:
            fn()
        except Exception as e:  # noqa: BLE001 - any surprise in one file becomes a visible status, not a dead page
            src.fail(label, e)

    open_count = {pid: 0 for pid in P}

    # Tasks: open ones due today or earlier, plus undated ones. Ticks saved in the dashboard count as done.
    def tasks():
        ticks = ticked(state_dir)
        overdue = {pid: [] for pid in P}
        for line in src.text("tasks.md", "tasks").split("\n"):
            m = TASK.match(line)
            if not m or m.group(1) != " " or m.group(2) not in P:
                continue
            pid, text, due = m.group(2), m.group(3), m.group(4)
            tid = task_id(pid, text)
            if due:
                d = date(due)
                if d is None:
                    label = "bad date"
                elif d > today:
                    continue
                elif d == today:
                    label = "due today"
                else:
                    late = (today - d).days
                    label = f"overdue {late} d"
                    if not ticks.get(tid):
                        overdue[pid].append(late)
            else:
                label = "no date"
            P[pid]["todo"].append([text, label, tid])
            if not ticks.get(tid):
                open_count[pid] += 1
        for pid, lates in overdue.items():
            if lates:
                alert(pid, "bad" if max(lates) >= 7 else "warn", "Overdue", f"{len(lates)} task{'s' if len(lates) > 1 else ''}", "Open")

    # Decisions: every proposal stays listed; the page marks the ones you already answered (from /api/events).
    def decisions():
        skipped, keys = 0, set()
        for d in src.json("decisions.json", "decisions", []):
            if not isinstance(d, dict) or not proj(d.get("project")) or not d.get("text"):
                continue
            k = d.get("key")
            if not isinstance(k, str) or not KEY.match(k) or k in keys:
                skipped += 1  # a key must be unique and short: your agent looks its answer up by it
                continue
            keys.add(k)
            P[d["project"]]["dec"].append([s(d["text"]), s(d.get("why")), k])
        if skipped and src.status.get("decisions") == "ok":
            src.status["decisions"] = f"partial: {skipped} skipped (key missing, repeated, or not 1-50 of A-Z a-z 0-9 . _ -)"

    # Metrics: 14 days ending yesterday, summed over a project's sites.
    def metrics():
        rows = src.csv("metrics.csv", "metrics")
        days = [yesterday - dt.timedelta(days=i) for i in range(13, -1, -1)]
        series, sites, seen = {}, {}, set()
        for r in rows:
            pid, day, site = proj(r.get("project")), date(r.get("date") or ""), s(r.get("site")).strip()
            if not pid or day is None:
                continue
            sites.setdefault(pid, set()).add(site)
            if day == yesterday:
                seen.add((pid, site))
            ser = series.setdefault(pid, {k: {} for k in ("sessions", "orders", "revenue")})
            for k in ser:
                v = number(r.get(k))
                if v is not None:
                    ser[k][day] = ser[k].get(day, 0) + v
        missing_sites = []
        for pid, ser in series.items():
            sess = [ser["sessions"].get(d, 0) for d in days]
            has_y = any(p == pid for p, _ in seen)  # no row for yesterday = unknown, not zero
            P[pid]["chart"] = {"metric": f"Visits · 14 days · {', '.join(sorted(sites[pid]))}", "s": [round(v) for v in sess]}
            P[pid]["kpi"].append(["Visits yesterday", *((num(sess[-1]), *change(sess[-1], sess[-8:-1])) if has_y else ("-", "", 0, 0))])
            for k, label in (("orders", "Orders"), ("revenue", f"Revenue, {currency}")):
                vals = [ser[k].get(d, 0) for d in days]
                if any(vals):
                    P[pid]["kpi"].append([label, *((num(vals[-1]), *change(vals[-1], vals[-8:-1])) if has_y else ("-", "", 0, 0))])
            for site in sorted(sites[pid]):
                if (pid, site) not in seen:
                    missing_sites.append(site or "(no site)")
                    alert(pid, "warn", f"Metrics {site}".strip(), "no data yesterday", "Check")
        if src.status.get("metrics") == "ok" and missing_sites:
            src.status["metrics"] = "stale" if not seen else "partial: " + ", ".join(missing_sites)

    # Mail waiting for a reply.
    def mail():
        for m in src.json("mail.json", "mail", []):
            if not isinstance(m, dict) or not proj(m.get("project")):
                continue
            d = date(s(m.get("received")))
            age = None if d is None else max(0, (today - d).days)
            late = age is not None and age >= late_days
            P[m["project"]]["wait"].append([s(m.get("channel")) or "mail", s(m.get("subject")),
                                            "" if age is None else ("today" if age == 0 else f"{age} d"), late])
        for pid in P:
            n = sum(1 for w in P[pid]["wait"] if w[3])
            if n:
                alert(pid, "warn", "Mail", f"{n} waiting {late_days}+ d", "Reply")

    # Calendar: the next 7 days.
    cal = []

    def calendar():
        for e in src.json("calendar.json", "calendar", []):
            if not isinstance(e, dict):
                continue
            d = date(s(e.get("date")))
            if d is not None and 0 <= (d - today).days < 7:
                t = s(e.get("time"))
                cal.append((d, t, "today" if d == today else DAYS[d.weekday()], f"{t} {s(e.get('title'))}".strip()))

    # Alerts you or a monitor wrote by hand.
    def alerts():
        for a in src.json("alerts.json", "alerts", []):
            if isinstance(a, dict) and proj(a.get("project")):
                alert(a["project"], "bad" if a.get("kind") == "bad" else "warn", a.get("label") or "Alert", a.get("value"), a.get("action") or "Open")

    # Your time this month.
    def time():
        hours = timelog.month_hours(data_dir, state_dir, today)
        src.status["time"] = "ok" if (Path(data_dir) / "time.csv").exists() or (Path(state_dir) / "time").exists() else "missing"
        if not all(math.isfinite(v) for v in hours.values()):
            raise ValueError("a project's total minutes are out of range")
        for pid in P:
            P[pid]["time"] = round(hours.get(pid, 0), 2)
            if P[pid]["time"] > cap:
                alert(pid, "bad", "Time", f"{P[pid]['time']:.1f} h of {cap} h cap", "Hand off")

    for label, fn in (("tasks", tasks), ("decisions", decisions), ("metrics", metrics), ("mail", mail),
                      ("calendar", calendar), ("alerts", alerts), ("time", time)):
        guarded(label, fn)
    for pid in P:
        P[pid]["kpi"].append(["Open tasks", str(open_count[pid]), ""])
    CAL = [[c[2], c[3]] for c in sorted(cal, key=lambda c: (c[0], c[1]))]

    # One-line verdict per project for the Results table: worst alert, else decisions, else tasks.
    done = decided(state_dir)
    for pid, p in P.items():
        bad = [a for a in p["alerts"] if a[0] == "bad"]
        warn = [a for a in p["alerts"] if a[0] == "warn"]
        n_dec = sum(1 for d in p["dec"] if d[2] not in done)
        if bad or warn:
            p["verdict"] = (bad or warn)[0]
        elif n_dec:
            o = {"label": "Decisions", "value": str(n_dec), "action": "Decide", "href": f"#{pid}"}
            p["verdict"] = ["warn", f"Decisions · {n_dec} · Decide", o]
        elif open_count[pid]:
            o = {"label": "Tasks", "value": str(open_count[pid]), "action": "Open", "href": f"#{pid}"}
            p["verdict"] = ["good", f"Tasks · {open_count[pid]} · Open", o]

    used = {a for p in P.values() for a in [p["lead"], *p["team"]]}
    AG = {k: [s(x) for x in v][:2] for k, v in cfg.get("agents", {}).items() if k in used and isinstance(v, list)}
    return {
        "AG": AG, "P": P, "GROUPS": groups, "CAL": CAL,
        "CFG": {"title": s(cfg.get("title", "Ops dashboard")), "subtitle": s(cfg.get("subtitle", "")), "target_h": target, "cap_h": cap},
        "META": {"generated": now_iso(), "today": today.isoformat(), "sample": bool(cfg.get("sample")), "sources": src.status},
    }


def write(data_dir, state_dir, today=None):
    data = collect(data_dir, state_dir, today)
    out = Path(state_dir) / "data.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1, allow_nan=False), encoding="utf-8")
    return out, data


def main(argv):
    data_dir, state_dir = dirs(argv)
    a = rest(argv)
    today = dt.date.fromisoformat(a[a.index("--today") + 1]) if "--today" in a else None
    try:
        out, data = write(data_dir, state_dir, today)
    except ConfigError as e:
        sys.exit(str(e))
    print(f"{out}  ({len(data['P'])} projects; sources: " + ", ".join(f"{k} {v}" for k, v in data["META"]["sources"].items()) + ")")


if __name__ == "__main__":
    utf8_stdout()
    main(sys.argv[1:])
