"""Your own time per project. Only your time counts, not the agents' work.

  python timelog.py add shop 15 "approved ad creatives"   log minutes by hand
  python timelog.py                                       this month per project, against target and cap

Hand-kept history lives in data/time.csv, new entries go to state/time/YYYY-MM.csv.
Every click in the dashboard logs 1 minute to its project (source "dashboard").
Columns: date, project, minutes, what, source.
"""
import csv
import datetime as dt
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # python -I leaves the script folder off sys.path
from common import dirs, rest, utf8_stdout  # noqa: E402

FIELDS = ["date", "project", "minutes", "what", "source"]


def add(state_dir, project, minutes, what, source="manual", day=None):
    day = day or dt.date.today()
    p = Path(state_dir) / "time" / f"{day:%Y-%m}.csv"
    if not (math.isfinite(float(minutes)) and 0 < float(minutes) <= 24 * 60):
        raise ValueError("minutes must be between 0 and 1440")
    p.parent.mkdir(parents=True, exist_ok=True)
    new = not p.exists()
    with p.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, FIELDS)
        if new:
            w.writeheader()
        w.writerow({"date": day.isoformat(), "project": project, "minutes": int(minutes) if float(minutes).is_integer() else minutes, "what": what, "source": source})


def _rows(path):
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def month_hours(data_dir, state_dir, day=None):
    """Hours per project in the month of `day`, from data/time.csv and state/time/YYYY-MM.csv."""
    day = day or dt.date.today()
    month = f"{day:%Y-%m}"
    hours = {}
    for r in _rows(Path(data_dir) / "time.csv") + _rows(Path(state_dir) / "time" / f"{month}.csv"):
        if not str(r.get("date", "")).startswith(month):
            continue
        try:
            m = float(r["minutes"])
        except (KeyError, TypeError, ValueError):
            continue
        if math.isfinite(m) and m >= 0 and isinstance(r.get("project"), str):
            hours[r["project"]] = hours.get(r["project"], 0) + m / 60
    return hours


def main(argv):
    data_dir, state_dir = dirs(argv)
    cfg = json.loads((data_dir / "projects.json").read_text(encoding="utf-8"))
    projects, t = cfg["projects"], cfg.get("time", {})
    target, cap = t.get("target_h", 2), t.get("cap_h", 4)
    a = rest(argv)
    if a[:1] == ["add"]:
        if len(a) < 3 or a[1] not in projects:
            sys.exit("usage: timelog.py add <project> <minutes> [what]   projects: " + ", ".join(projects))
        try:
            minutes = float(a[2])
        except ValueError:
            sys.exit("minutes must be a number")
        if not 0 < minutes <= 24 * 60:
            sys.exit("minutes must be between 0 and 1440")
        add(state_dir, a[1], minutes, " ".join(a[3:]))
        print("logged")
        return
    h = month_hours(data_dir, state_dir)
    for pid, p in projects.items():
        v = h.get(pid, 0)
        flag = "OVER CAP" if v > cap else ("over target" if v > target else "")
        print(f"{p['name']:12} {v:5.1f} h  {flag}")


if __name__ == "__main__":
    utf8_stdout()
    main(sys.argv[1:])
