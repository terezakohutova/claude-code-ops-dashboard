<img src=".github/brand/header.png" alt="Acc. No. 009 · Ops Dashboard: One local page for a solo operator: decisions to approve, today's tasks, results, time per project." width="100%">

# Claude Code ops dashboard

One local page for a solo operator who runs several projects with AI agents. It shows what is waiting for you today: decisions your agents proposed (Approve / Decline), today's tasks, mail to answer, the week ahead, one key number per project with its last 14 days, your own hours per project against a target and a cap, and alerts. Critical alerts and open decisions can also go to Telegram, with the same Approve / Decline buttons.

A click only records your answer in a file. Nothing runs, sends or changes anywhere else: the agent that made the proposal reads the file on its next run and acts on a "yes". Every click can be undone.

Python standard library only, one HTML file, no build step, nothing loaded from the internet. The page runs on 127.0.0.1 and nowhere else.

![The dashboard with the sample data](docs/screenshot.png)

## Run it

```
python examples/make_sample_data.py data      # made-up data dated around today (data/ is git-ignored)
python server.py                               # then open http://127.0.0.1:8787
```

Every page load collects the input files again and rebuilds the page. Click Approve on a decision, tick a task, reload: both stay as you left them. What the clicks wrote:

```
state/decisions.jsonl   {"at": "...", "k": "shop-pause-retargeting", "v": "yes", "code": "shop", "by": "dashboard"}
state/actions.jsonl     {"at": "...", "action": "todo", "id": "t-9caec52a55", "done": true, "code": "shop"}
state/time/2026-11.csv  one minute of your time per click
```

Without the server:

| Command | What it does |
|---|---|
| `python collect.py` | reads `data/`, writes `state/data.json` |
| `python build.py` | puts `state/data.json` into `ui/index.html`, writes `state/index.html` (a static page: everything shows, buttons save nothing) |
| `python escalate.py` | prints what would go to Telegram; `--send` sends, `--listen` records button taps |
| `python timelog.py add shop 15 "supplier call"` | logs your own minutes; `python timelog.py` shows this month |

These scripts take `--data DIR` and `--state DIR` (or `OPS_DATA` / `OPS_STATE`); the defaults are `data/` and `state/` next to the scripts, so run the quick start from the repo folder (`make_sample_data.py` writes to the folder you name, relative to where you are). `collect.py` also takes `--today YYYY-MM-DD`.

## The input files

`collect.py` stands in for whatever collects your real data (a morning script, a scheduled agent, connectors). It reads plain files, so anything that can write JSON, CSV or a Markdown checklist can feed the page. The sample in [examples/sample-data/](examples/sample-data/) is the unedited output of `make_sample_data.py --today 2026-11-30`; a test regenerates it and fails if one byte differs.

| File | Shape | Becomes |
|---|---|---|
| `projects.json` | groups, projects (name, lead agent, team, links, `snooze_until`, `hidden`), agents, time target and cap | the side menu and the project card |
| `tasks.md` | `- [ ] shop: Reorder shipping boxes (due 2026-11-28)`; `[x]` = done; the project code before the colon is lower case, digits and `-` | Today's tasks: due today, overdue first, undated; 7+ days late = critical |
| `decisions.json` | `[{"key", "project", "text", "why"}]`; `key` unique, 1-50 characters of `A-Z a-z 0-9 . _ -` | Decisions with Approve / Decline (other keys are skipped and counted under Data sources) |
| `metrics.csv` | `date,project,site,sessions,orders,revenue` (a daily web analytics export) | Visits, orders, revenue yesterday vs. the 7 days before; a 14-day sparkline; "no data yesterday" alert |
| `mail.json` | `[{"project", "channel", "subject", "received"}]` | Mail to answer; red after `mail_late_days` |
| `calendar.json` | `[{"date", "time", "title"}]` | This week |
| `alerts.json` | `[{"project", "kind": "warn"/"bad", "label", "value", "action"}]` | Alerts (for things that broke) |
| `time.csv` | `date,project,minutes,what,source` | Your time; over the cap = critical |

A broken `projects.json` stops `collect.py` with a message that says what is wrong, and the server shows the same message on the page. Any other missing or broken file shows as "missing" or "error" under Data sources; only its own panel stays empty. Text from these files is shown as text and never run: everything is escaped, links must be http(s), and every `<` in the data reaches the page as `\u003c`.

The sample is invented: a solo operator with a Shop, a Newsletter, two clients (Client A, Client B) and a Podcast that is snoozed for ten days, so it is not on the page. All sites are `*.example`.

## What keeps the buttons yours

The page can change files on your disk, so the server is strict about who may click:

- It binds to `127.0.0.1` only.
- The `Host` header must be `127.0.0.1:<port>` or `localhost:<port>`. A foreign site that points its own name at your machine (DNS rebinding) still sends its own name and gets 403, so it cannot read your data either.
- A POST needs `Origin: http://127.0.0.1:<port>` or `http://localhost:<port>` and `Content-Type: application/json`. Another tab in your browser cannot click for you.
- Decision keys, task ids and project codes must exist in the current data; bodies over 16 KB are refused.
- Answers are only appended. `{"v": "undo"}` takes one back; nothing is ever deleted.

The tests start the server on a free port and send requests that break each rule (foreign Host, missing or foreign Origin, wrong Content-Type, an oversized or deeply nested body, unknown keys); none of them writes anything.

## Telegram

```
export TELEGRAM_TOKEN=...      # from @BotFather
export TELEGRAM_CHAT_ID=...    # your private chat with the bot, not a group
python escalate.py --send      # each critical item once (remembered in state/escalated.json)
python escalate.py --listen    # Approve / Decline taps -> state/decisions.jsonl
```

Only alerts of kind "bad" and open decisions go out. `--listen` accepts a tap only when both the chat and the person who tapped are `TELEGRAM_CHAT_ID` (in a private chat they are the same number), and only for decisions that are still in the data. Without a token, `escalate.py` is a dry run and opens no connection.

## Hooking up your agents

The dashboard does not run agents. The loop around it is:

1. An agent (a Claude Code subagent, a scheduled job) writes its proposals to `data/decisions.json` with a stable `key`.
2. You answer on the page or in Telegram.
3. On its next run the agent reads `state/decisions.jsonl`, takes the latest line per key, acts on `yes` and drops `no`.

So the agent needs read access to `state/decisions.jsonl` and write access to its own proposals, nothing more.

## Tests

```
python -m unittest discover -s tests -v
```

29 tests, standard library only, no network: the generator against the committed sample; collect (snooze, overdue, ticks, a missing day of metrics, time cap, missing and broken files, hostile values such as `inf`, wrong types, a BOM or a non-UTF-8 file, decision key rules, readable `projects.json` errors); build (data injection, no raw `<` from the data so neither `</script>` nor `<!--` can break the page, the `[hidden]` rule, no external resources); the server (page, Host, Origin, Content-Type, unknown keys, body size, deep nesting, wrong types, a broken config still answers, decide, undo, events, task ticks, time per click); Telegram (dry run, send once, skip answered decisions, taps only from you) and the time log. CI runs them on Ubuntu and Windows with Python 3.10 and 3.13, then runs the command-line steps of the quick start (everything except the server) in isolated mode.

## Where it comes from

This is the public, generalised version of the dashboard I run every morning across my own projects and clients. The original reads a task database, a ledger of open items, GA4, mail and calendar; this one reads plain files so you can plug in your own sources. One lesson from the original is in the stylesheet: `[hidden]{display:none!important}`. Without it, a closed panel styled `display:flex` kept covering the page and swallowed every click, while the screenshots looked fine.

## License

MIT, see [LICENSE](LICENSE).

---

<sub>Acc. No. 009 in <a href="https://github.com/terezakohutova">Tereza Kohutová's collection</a> of tested tools for marketing work with Claude Code.</sub>
