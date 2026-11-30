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
Text from these files is shown as text only, never run or followed.
"""
import csv
import datetime as dt
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # python -I leaves the script folder off sys.path
import timelog  # noqa: E402
from common import decided, dirs, now_iso, rest, ticked, utf8_stdout  # noqa: E402

TASK = re.compile(r"^\s*[-*] \[( |x|X)\] ([a-z0-9][a-z0-9-]*): (.+?)(?:\s+\(due (\d{4}-\d{2}-\d{2})\))?\s*$")
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def task_id(project, text):
    return "t-" + hashlib.sha1(f"{project}:{text}".encode("utf-8")).hexdigest()[:10]


def num(v):
    """1234567 -> '1 234 567' (space as thousands separator, no locale needed)."""
    return f"{round(v):,}".replace(",", " ")


def change(cur, prev):
    """Yesterday vs. the average of the 7 days before it -> ('+12 %', up, down)."""
    if not prev or not any(prev):
        return "", 0, 0
    base = sum(prev) / len(prev)
    if base == 0:
        return "", 0, 0
    pct = round((cur - base) / base * 100)
    return (f"+{pct} %" if pct > 0 else f"{pct} %"), int(pct >= 5), int(pct <= -5)


class Sources:
    """Reads each input once and records its health for META.sources."""

    def __init__(self, data_dir):
        self.dir, self.status = Path(data_dir), {}

    def json(self, name, label, default):
        p = self.dir / name
        if not p.exists():
            self.status[label] = "missing"
            return default
        try:
            v = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(v, type(default)):
                raise ValueError("wrong shape")
            self.status[label] = "ok"
            return v
        except (ValueError, UnicodeDecodeError) as e:
            self.status[label] = f"error: {str(e)[:60]}"
            return default

    def text(self, name, label):
        p = self.dir / name
        if not p.exists():
            self.status[label] = "missing"
            return ""
        self.status[label] = "ok"
        return p.read_text(encoding="utf-8")

    def csv(self, name, label):
        txt = self.text(name, label)
        return list(csv.DictReader(txt.splitlines())) if txt else []


def collect(data_dir, state_dir, today=None):
    today = today or dt.date.today()
    yesterday = today - dt.timedelta(days=1)
    src = Sources(data_dir)
    cfg = json.loads((Path(data_dir) / "projects.json").read_text(encoding="utf-8"))
    tcfg = cfg.get("time", {})
    target, cap = tcfg.get("target_h", 2), tcfg.get("cap_h", 4)
    late_days = cfg.get("mail_late_days", 3)
    currency = cfg.get("currency", "EUR")

    # Hidden and snoozed projects drop out everywhere, including groups.
    visible = {pid: p for pid, p in cfg["projects"].items()
               if not p.get("hidden") and not (p.get("snooze_until") and today.isoformat() < p["snooze_until"])}
    P = {pid: {"group": None, "name": p["name"], "lead": p.get("lead", ""), "team": p.get("team", []),
               "links": p.get("links", []), "time": 0, "dec": [], "todo": [], "wait": [], "alerts": [], "kpi": [],
               "chart": {"metric": "", "s": []}, "verdict": ["good", "", None]} for pid, p in visible.items()}
    groups = {}
    for g in cfg.get("groups", []):
        gids = [i for i in g["ids"] if i in P]
        if gids:
            groups[g["id"]] = {"name": g["name"], "ids": gids}
            for i in gids:
                P[i]["group"] = g["id"]
    loose = [i for i in P if P[i]["group"] is None]
    if loose:
        groups["other"] = {"name": "Other", "ids": loose}

    def alert(pid, kind, label, value, action):
        P[pid]["alerts"].append([kind, f"{label} · {value} · {action}", {"label": label, "value": value, "action": action, "href": f"#{pid}"}])

    # Tasks: open ones due today or earlier, plus undated ones. Ticks saved in the dashboard count as done.
    ticks = ticked(state_dir)
    open_count = {pid: 0 for pid in P}
    overdue = {pid: [] for pid in P}
    for line in src.text("tasks.md", "tasks").splitlines():
        m = TASK.match(line)
        if not m or m.group(1) != " " or m.group(2) not in P:
            continue
        pid, text, due = m.group(2), m.group(3), m.group(4)
        tid = task_id(pid, text)
        if due:
            try:
                d = dt.date.fromisoformat(due)
            except ValueError:
                d = None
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
    for d in src.json("decisions.json", "decisions", []):
        if isinstance(d, dict) and d.get("project") in P and d.get("key") and d.get("text"):
            P[d["project"]]["dec"].append([d["text"], d.get("why", ""), str(d["key"])[:60]])

    # Metrics: 14 days ending yesterday, summed over a project's sites.
    rows = src.csv("metrics.csv", "metrics")
    days = [yesterday - dt.timedelta(days=i) for i in range(13, -1, -1)]
    series, sites, seen = {}, {}, set()
    for r in rows:
        pid = r.get("project")
        if pid not in P:
            continue
        sites.setdefault(pid, set()).add(r.get("site", ""))
        try:
            day = dt.date.fromisoformat(r["date"])
        except (KeyError, TypeError, ValueError):
            continue
        if day == yesterday:
            seen.add((pid, r.get("site", "")))
        s = series.setdefault(pid, {k: {} for k in ("sessions", "orders", "revenue")})
        for k in s:
            try:
                s[k][day] = s[k].get(day, 0) + float(r.get(k) or 0)
            except ValueError:
                pass
    missing_sites = []
    for pid, s in series.items():
        sess = [s["sessions"].get(d, 0) for d in days]
        prev7 = sess[-8:-1]
        P[pid]["chart"] = {"metric": f"Visits · 14 days · {', '.join(sorted(sites[pid]))}", "s": [round(v) for v in sess]}
        has_y = any(p == pid for p, _ in seen)  # no row for yesterday = unknown, not zero
        P[pid]["kpi"].append(["Visits yesterday", *((num(sess[-1]), *change(sess[-1], prev7)) if has_y else ("-", "", 0, 0))])
        for k, label in (("orders", "Orders"), ("revenue", f"Revenue, {currency}")):
            vals = [s[k].get(d, 0) for d in days]
            if any(vals):
                P[pid]["kpi"].append([label, *((num(vals[-1]), *change(vals[-1], vals[-8:-1])) if has_y else ("-", "", 0, 0))])
        for site in sorted(sites[pid]):
            if (pid, site) not in seen:
                missing_sites.append(site)
                alert(pid, "warn", f"Metrics {site}", "no data yesterday", "Check")
    if src.status.get("metrics") == "ok" and missing_sites:
        src.status["metrics"] = "stale" if not seen else "partial: " + ", ".join(missing_sites)
    for pid in P:
        P[pid]["kpi"].append(["Open tasks", str(open_count[pid]), ""])

    # Mail waiting for a reply.
    for m in src.json("mail.json", "mail", []):
        if not isinstance(m, dict) or m.get("project") not in P:
            continue
        try:
            age = (today - dt.date.fromisoformat(str(m.get("received", ""))[:10])).days
        except ValueError:
            age = None
        late = age is not None and age >= late_days
        P[m["project"]]["wait"].append([m.get("channel", "mail"), m.get("subject", ""),
                                        "today" if age == 0 else (f"{age} d" if age is not None else ""), late])
    for pid in P:
        n = sum(1 for w in P[pid]["wait"] if w[3])
        if n:
            alert(pid, "warn", "Mail", f"{n} waiting {late_days}+ d", "Reply")

    # Calendar: the next 7 days.
    cal = []
    for e in src.json("calendar.json", "calendar", []):
        try:
            d = dt.date.fromisoformat(str(e.get("date")))
        except (ValueError, AttributeError):
            continue
        if 0 <= (d - today).days < 7:
            cal.append((d, e.get("time", ""), "today" if d == today else DAYS[d.weekday()], f"{e.get('time', '')} {e.get('title', '')}".strip()))
    CAL = [[c[2], c[3]] for c in sorted(cal, key=lambda c: (c[0], c[1]))]

    # Alerts you or a monitor wrote by hand.
    for a in src.json("alerts.json", "alerts", []):
        if isinstance(a, dict) and a.get("project") in P:
            alert(a["project"], "bad" if a.get("kind") == "bad" else "warn", a.get("label", "Alert"), a.get("value", ""), a.get("action", "Open"))

    # Your time this month.
    hours = timelog.month_hours(data_dir, state_dir, today)
    src.status["time"] = "ok" if (Path(data_dir) / "time.csv").exists() or (Path(state_dir) / "time").exists() else "missing"
    for pid in P:
        P[pid]["time"] = round(hours.get(pid, 0), 2)
        if P[pid]["time"] > cap:
            alert(pid, "bad", "Time", f"{P[pid]['time']:.1f} h of {cap} h cap", "Hand off")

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
    AG = {k: v for k, v in cfg.get("agents", {}).items() if k in used}
    return {
        "AG": AG, "P": P, "GROUPS": groups, "CAL": CAL,
        "CFG": {"title": cfg.get("title", "Ops dashboard"), "subtitle": cfg.get("subtitle", ""), "target_h": target, "cap_h": cap},
        "META": {"generated": now_iso(), "today": today.isoformat(), "sample": bool(cfg.get("sample")), "sources": src.status},
    }


def write(data_dir, state_dir, today=None):
    data = collect(data_dir, state_dir, today)
    out = Path(state_dir) / "data.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return out, data


def main(argv):
    data_dir, state_dir = dirs(argv)
    a = rest(argv)
    today = dt.date.fromisoformat(a[a.index("--today") + 1]) if "--today" in a else None
    if not (data_dir / "projects.json").exists():
        sys.exit(f"no projects.json in {data_dir} - run: python examples/make_sample_data.py data")
    out, data = write(data_dir, state_dir, today)
    print(f"{out}  ({len(data['P'])} projects; sources: " + ", ".join(f"{k} {v}" for k, v in data["META"]["sources"].items()) + ")")


if __name__ == "__main__":
    utf8_stdout()
    main(sys.argv[1:])
