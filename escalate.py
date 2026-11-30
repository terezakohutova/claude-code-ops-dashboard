"""Sends only the critical things to Telegram; everything else waits on the dashboard.

  python escalate.py            dry run: prints what it would send, needs no token, opens no connection
  python escalate.py --send     sends each new item once (needs TELEGRAM_TOKEN and TELEGRAM_CHAT_ID)
  python escalate.py --listen   waits for Approve / Decline taps and writes them to state/decisions.jsonl

Critical = an alert of kind "bad" (very late, over the time cap, something broke) or an open decision.
Decisions get Approve / Decline buttons; a tap is recorded exactly like a click on the dashboard.
Already sent items are remembered in state/escalated.json. Only status goes out, never metric values.
--listen accepts taps only from TELEGRAM_CHAT_ID and only for decisions that exist in the current data.
Run collect.py first (or keep server.py running) so state/data.json is fresh.
"""
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # python -I leaves the script folder off sys.path
from common import append_jsonl, decided, dirs, now_iso, rest, utf8_stdout  # noqa: E402

API = "https://api.telegram.org/bot{token}/{method}"


def items(data, done):
    """[(sent_key, text, decision_key_or_None)] for bad alerts and open decisions."""
    out = []
    for pid, p in data["P"].items():
        for a in p["alerts"]:
            if a[0] == "bad":
                out.append((f"alert:{pid}:{a[1]}", f"{p['name']}: {a[1]}", None))
        for d in p["dec"]:
            if d[2] not in done:
                out.append((f"dec:{d[2]}", f"{p['name']} · decision: {d[0]}\n{d[1]}", d[2]))
    return out


def buttons(key):
    yes, no = f"d:{key}:yes", f"d:{key}:no"
    if len(no.encode("utf-8")) > 64:  # Telegram callback_data limit
        return None
    return {"inline_keyboard": [[{"text": "Approve", "callback_data": yes}, {"text": "Decline", "callback_data": no}]]}


def telegram(method, params, token=None):
    token = token or os.environ.get("TELEGRAM_TOKEN", "").strip()
    if not token:
        raise SystemExit("TELEGRAM_TOKEN is not set")
    body = urllib.parse.urlencode(params).encode("utf-8")
    with urllib.request.urlopen(API.format(token=token, method=method), body, timeout=60) as r:
        return json.load(r)


def run(state_dir, send=None, out=print):
    """Dry run when send is None. send(text, reply_markup_or_None) delivers one message."""
    data = json.loads((Path(state_dir) / "data.json").read_text(encoding="utf-8"))
    sp = Path(state_dir) / "escalated.json"
    sent = set(json.loads(sp.read_text(encoding="utf-8"))) if sp.exists() else set()
    new = [i for i in items(data, decided(state_dir)) if i[0] not in sent]
    for key, text, dk in new:
        markup = buttons(dk) if dk else None
        out(("sending " if send else "dry run ") + text.splitlines()[0] + (" + Approve / Decline" if markup else ""))
        if send:
            send(text, markup)
            sent.add(key)
            sp.write_text(json.dumps(sorted(sent), ensure_ascii=False), encoding="utf-8")  # after each, so a crash never resends
    if not new:
        out("nothing critical")
    return new


def apply_callback(state_dir, cq, chat_id):
    """Turn one Telegram callback_query into a decisions.jsonl line. Returns the answer text."""
    # Your private chat with the bot: the chat id and your user id are the same number, so a tap counts only
    # if both the chat and the person who tapped match it. A group as TELEGRAM_CHAT_ID never passes.
    msg_chat = str(((cq.get("message") or {}).get("chat") or {}).get("id", ""))
    who = str((cq.get("from") or {}).get("id", ""))
    if not chat_id or msg_chat != str(chat_id) or who != str(chat_id):
        return "Not allowed"
    parts = str(cq.get("data", "")).split(":")
    if len(parts) < 3 or parts[0] != "d" or parts[-1] not in ("yes", "no"):
        return "Unknown button"
    key, v = ":".join(parts[1:-1]), parts[-1]
    data = json.loads((Path(state_dir) / "data.json").read_text(encoding="utf-8"))
    code = next((pid for pid, p in data["P"].items() if key in {d[2] for d in p["dec"]}), None)
    if code is None:
        return "No longer open"
    append_jsonl(Path(state_dir) / "decisions.jsonl", {"at": now_iso(), "k": key, "v": v, "code": code, "by": "telegram"})
    return "Approved" if v == "yes" else "Declined"


def listen(state_dir, chat_id):
    offset = 0
    print("listening for Approve / Decline (Ctrl+C to stop)")
    while True:
        try:
            r = telegram("getUpdates", {"offset": offset, "timeout": 50, "allowed_updates": json.dumps(["callback_query"])})
        except OSError as e:
            print("network:", e)
            time.sleep(10)
            continue
        for u in r.get("result", []):
            offset = u["update_id"] + 1
            cq = u.get("callback_query")
            if cq:
                answer = apply_callback(state_dir, cq, chat_id)
                print(answer, cq.get("data"))
                try:
                    telegram("answerCallbackQuery", {"callback_query_id": cq["id"], "text": answer})
                except OSError as e:
                    print("network:", e)  # the answer is already saved; the button spinner just times out


def main(argv):
    _, state_dir = dirs(argv)
    a = rest(argv)
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not (state_dir / "data.json").exists():
        sys.exit(f"no data.json in {state_dir} - run collect.py first")
    if "--listen" in a or "--send" in a:
        if not chat or not os.environ.get("TELEGRAM_TOKEN"):
            sys.exit("set TELEGRAM_TOKEN and TELEGRAM_CHAT_ID first (README: Telegram)")
    if "--listen" in a:
        return listen(state_dir, chat)
    if "--send" in a:
        def send(text, markup):
            p = {"chat_id": chat, "text": text[:4000]}
            if markup:
                p["reply_markup"] = json.dumps(markup)
            telegram("sendMessage", p)
        return run(state_dir, send)
    run(state_dir)


if __name__ == "__main__":
    utf8_stdout()
    main(sys.argv[1:])
