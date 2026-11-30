"""Writes a made-up data folder: one solo operator, two own projects, two clients, one snoozed side project.

  python examples/make_sample_data.py data                      # dated around today
  python examples/make_sample_data.py out --today 2026-11-30    # fixed date, same bytes every time

Everything is invented: no real people, companies, sites (all *.example) or numbers.
The random generator has a fixed seed, so the same --today always gives the same files.
"""
import csv
import datetime as dt
import io
import json
import random
import sys
from pathlib import Path

SEED = 7


def files(today):
    rnd = random.Random(SEED)
    d = lambda n: (today + dt.timedelta(days=n)).isoformat()  # noqa: E731
    month_day = lambda n: max(today.replace(day=1), today - dt.timedelta(days=n)).isoformat()  # noqa: E731

    projects = {
        "title": "Ops dashboard",
        "subtitle": "Sample data · solo operator",
        "sample": True,
        "currency": "EUR",
        "mail_late_days": 3,
        "time": {"target_h": 2, "cap_h": 4},
        "groups": [
            {"id": "own", "name": "Own", "ids": ["shop", "newsletter", "podcast"]},
            {"id": "clients", "name": "Clients", "ids": ["client-a", "client-b"]},
        ],
        "agents": {
            "shop-lead": ["Shop lead", "lead"], "ads-agent": ["Ads agent", "paid ads"],
            "copy-agent": ["Copy agent", "copy"], "analytics-agent": ["Analytics agent", "numbers"],
            "editor-agent": ["Editor agent", "lead"], "research-agent": ["Research agent", "research"],
            "account-agent": ["Account agent", "lead"], "report-agent": ["Report agent", "reports"],
            "audio-agent": ["Audio agent", "lead"],
        },
        "projects": {
            "shop": {"name": "Shop", "lead": "shop-lead", "team": ["shop-lead", "ads-agent", "copy-agent", "analytics-agent"],
                     "links": [["Shop", "https://shop.example"], ["Admin", "https://shop.example/admin"]]},
            "newsletter": {"name": "Newsletter", "lead": "editor-agent", "team": ["editor-agent", "copy-agent", "research-agent"],
                           "links": [["Archive", "https://newsletter.example"]]},
            "podcast": {"name": "Podcast", "lead": "audio-agent", "team": ["audio-agent", "research-agent"],
                        "snooze_until": d(10), "links": []},
            "client-a": {"name": "Client A", "lead": "account-agent", "team": ["account-agent", "ads-agent", "report-agent"],
                         "links": [["Site", "https://client-a.example"]]},
            "client-b": {"name": "Client B", "lead": "account-agent", "team": ["account-agent", "copy-agent"],
                         "links": []},
        },
    }

    tasks = "\n".join([
        "# Tasks. One per line: - [ ] <project>: <text> (due YYYY-MM-DD). Done = [x].",
        "",
        f"- [ ] shop: Reorder shipping boxes (due {d(-2)})",
        f"- [ ] shop: Answer the wholesale price question (due {d(0)})",
        f"- [x] shop: Upload winter product photos (due {d(-1)})",
        f"- [ ] shop: Check the returns page wording (due {d(5)})",
        f"- [ ] newsletter: Pick the topic for next issue (due {d(0)})",
        "- [ ] newsletter: Clean up bounced addresses",
        f"- [ ] client-a: Approve the January ad budget (due {d(-8)})",
        f"- [ ] client-a: Review the monthly report draft (due {d(0)})",
        f"- [ ] client-b: Send the content calendar (due {d(-1)})",
        f"- [ ] podcast: Edit episode 12 (due {d(-3)})",
        "",
    ])

    decisions = [
        {"key": "shop-pause-retargeting", "project": "shop", "text": "Pause the weakest ad set (Retargeting 30 d)",
         "why": "Return on ad spend 0.8 for 14 days vs 2.4 for the account"},
        {"key": "shop-free-shipping-60", "project": "shop", "text": "Raise the free-shipping threshold to 60 EUR",
         "why": "Average order is 52 EUR; a 2-week test shows if orders grow"},
        {"key": "newsletter-tuesday", "project": "newsletter", "text": "Move the send day from Friday to Tuesday",
         "why": "Last 4 test sends: 41 % opens on Tuesday, 33 % on Friday"},
        {"key": "client-a-send-report", "project": "client-a", "text": "Send the monthly report draft to Client A",
         "why": "Draft is ready and the numbers match the ad accounts"},
    ]

    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(["date", "project", "site", "sessions", "orders", "revenue"])
    sites = [("shop", "shop.example", 160, True), ("newsletter", "newsletter.example", 70, False),
             ("client-a", "client-a.example", 420, False)]
    for back in range(15, 0, -1):
        day = today - dt.timedelta(days=back)
        for pid, site, base, sells in sites:
            weekly = 0.85 if day.weekday() >= 5 else 1.0
            s = base * weekly * rnd.uniform(0.85, 1.15)
            if pid == "shop" and back == 1:
                s *= 1.6  # yesterday's spike, so the change column has something to say
            if pid == "client-a" and back == 1:
                continue  # client site export did not arrive: shows the "no data yesterday" alert
            orders = round(s * rnd.uniform(0.03, 0.05)) if sells else ""
            revenue = round(orders * rnd.uniform(45, 60)) if sells else ""
            w.writerow([day.isoformat(), pid, site, round(s), orders, revenue])
    metrics = out.getvalue()

    mail = [
        {"project": "shop", "channel": "mail", "subject": "Question about a bulk order", "received": d(-1)},
        {"project": "shop", "channel": "form", "subject": "Parcel arrived damaged", "received": d(-4)},
        {"project": "client-a", "channel": "mail", "subject": "Feedback on the landing page", "received": d(0)},
        {"project": "newsletter", "channel": "mail", "subject": "Reader suggests a topic", "received": d(-2)},
    ]
    calendar = [
        {"date": d(0), "time": "10:00", "title": "Client A weekly call"},
        {"date": d(1), "time": "09:30", "title": "Shop stock count"},
        {"date": d(2), "time": "14:00", "title": "Client B kickoff"},
        {"date": d(4), "time": "08:00", "title": "Newsletter goes out"},
        {"date": d(9), "time": "11:00", "title": "Quarterly planning"},
    ]
    alerts = [
        {"project": "shop", "kind": "bad", "label": "Product feed", "value": "3 items rejected", "action": "Fix"},
    ]
    tout = io.StringIO()
    tw = csv.writer(tout, lineterminator="\n")
    tw.writerow(["date", "project", "minutes", "what", "source"])
    for back, pid, minutes, what in [(20, "shop", 45, "supplier call"), (12, "shop", 60, "photo shoot plan"),
                                     (3, "shop", 50, "ad review"), (18, "client-a", 90, "workshop"),
                                     (9, "client-a", 120, "report fixes"), (2, "client-a", 75, "budget call"),
                                     (6, "newsletter", 40, "issue edit"), (4, "client-b", 30, "intro call")]:
        tw.writerow([month_day(back), pid, minutes, what, "manual"])

    return {
        "projects.json": json.dumps(projects, ensure_ascii=False, indent=1) + "\n",
        "tasks.md": tasks,
        "decisions.json": json.dumps(decisions, ensure_ascii=False, indent=1) + "\n",
        "metrics.csv": metrics,
        "mail.json": json.dumps(mail, ensure_ascii=False, indent=1) + "\n",
        "calendar.json": json.dumps(calendar, ensure_ascii=False, indent=1) + "\n",
        "alerts.json": json.dumps(alerts, ensure_ascii=False, indent=1) + "\n",
        "time.csv": tout.getvalue(),
    }


def write(folder, today):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in files(today).items():
        (folder / name).write_bytes(text.encode("utf-8"))  # bytes: same line endings on every OS
    return folder


if __name__ == "__main__":
    a = sys.argv[1:]
    today = dt.date.fromisoformat(a[a.index("--today") + 1]) if "--today" in a else dt.date.today()
    target = next((x for i, x in enumerate(a) if not x.startswith("--") and (i == 0 or a[i - 1] != "--today")), None)
    if not target:
        sys.exit("usage: python examples/make_sample_data.py <folder> [--today YYYY-MM-DD]")
    print(write(target, today))
