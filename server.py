"""Local dashboard with working buttons. Listens on 127.0.0.1 only; nothing is reachable from other machines.

  python server.py [--port 8787] [--data DIR] [--state DIR]
  then open http://127.0.0.1:8787  (every page load = fresh collect + build)

API
  GET  /             the page
  GET  /api/data     state/data.json
  GET  /api/events   saved clicks, so a reload keeps them
  POST /api/decide   {k, v: "yes"|"no"|"undo", code}  -> a line in state/decisions.jsonl
  POST /api/todo     {id, done, code}                 -> a line in state/actions.jsonl

A click only records your answer. Nothing runs, sends or changes anywhere else: the agent that made the
proposal reads decisions.jsonl on its next run and acts on "yes". Every click logs 1 minute of your time.

Guards
  - binds to 127.0.0.1, never 0.0.0.0
  - Host must be 127.0.0.1:<port> or localhost:<port> (blocks DNS rebinding: a foreign site that points its
    own name at 127.0.0.1 still sends its own Host)
  - POST needs Origin http://127.0.0.1:<port> or http://localhost:<port> and Content-Type application/json,
    so another page open in your browser cannot click for you
  - keys, task ids and project codes must exist in the current data; bodies over 16 KB are refused
"""
import datetime as dt
import html
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # python -I leaves the script folder off sys.path
import build  # noqa: E402
import collect  # noqa: E402
import timelog  # noqa: E402
from common import append_jsonl, dirs, now_iso, read_jsonl, rest, utf8_stdout  # noqa: E402

MAX_BODY = 16 * 1024
LOCK = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    server_version = "ops-dashboard"
    sys_version = ""

    # helpers
    def send(self, code, body, ctype="application/json; charset=utf-8"):
        b = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def host_ok(self):
        port = self.server.server_address[1]
        return self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")

    def origin_ok(self):
        port = self.server.server_address[1]
        return self.headers.get("Origin") in (f"http://127.0.0.1:{port}", f"http://localhost:{port}")

    def fresh(self):
        with LOCK:
            _, data = collect.write(self.server.data_dir, self.server.state_dir, self.server.today)
        return data

    # routes
    def do_GET(self):
        self.guard(self.get)

    def do_POST(self):
        self.guard(self.post)

    def guard(self, fn):
        """Any failure still answers: a readable error instead of a dropped connection."""
        try:
            fn()
        except collect.ConfigError as e:
            self.fail(500, str(e))
        except Exception as e:  # noqa: BLE001
            self.fail(500, f"{type(e).__name__}: {str(e)[:200]}")

    def fail(self, code, msg):
        if self.path.split("?")[0] in ("/", "/index.html"):
            page = f"<!doctype html><meta charset=utf-8><title>Ops dashboard</title><h1>Ops dashboard could not load</h1><pre>{html.escape(msg)}</pre>"
            return self.send(code, page.encode("utf-8"), "text/html; charset=utf-8")
        self.send(code, {"ok": False, "error": msg})

    def get(self):
        if not self.host_ok():
            return self.send(403, {"ok": False, "error": "host"})
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            data = self.fresh()
            return self.send(200, build.render(data, "/api").encode("utf-8"), "text/html; charset=utf-8")
        if path == "/api/data":
            return self.send(200, self.fresh())
        if path == "/api/events":
            st = self.server.state_dir
            ev = [{"type": "decide", "k": r.get("k"), "v": r.get("v")} for r in read_jsonl(st / "decisions.jsonl")]
            ev += [{"type": "todo", "id": r.get("id"), "done": r.get("done")} for r in read_jsonl(st / "actions.jsonl") if r.get("action") == "todo"]
            return self.send(200, {"ok": True, "events": ev})
        self.send(404, {"ok": False})

    def post(self):
        if not self.host_ok():
            return self.send(403, {"ok": False, "error": "host"})
        if not self.origin_ok():
            return self.send(403, {"ok": False, "error": "origin"})
        if (self.headers.get("Content-Type") or "").split(";")[0].strip() != "application/json":
            return self.send(415, {"ok": False, "error": "content-type"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if not 0 <= n <= MAX_BODY:
            return self.send(413, {"ok": False, "error": "size"})
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except (ValueError, RecursionError):
            return self.send(400, {"ok": False, "error": "body must be JSON"})
        try:
            if not isinstance(body, dict):
                raise ValueError("body must be an object")
            data = self.fresh()
            code = str(body.get("code", ""))
            if code not in data["P"]:
                raise ValueError("unknown project")
            p, st = data["P"][code], self.server.state_dir
            if self.path == "/api/decide":
                k, v = str(body.get("k", "")), body.get("v")
                if v not in ("yes", "no", "undo"):
                    raise ValueError("v must be yes, no or undo")
                if k not in {d[2] for d in p["dec"]}:
                    raise ValueError("unknown decision")
                rec = {"at": now_iso(), "k": k, "v": v, "code": code, "by": "dashboard"}
                with LOCK:
                    append_jsonl(st / "decisions.jsonl", rec)
                    timelog.add(st, code, 1, f"decision {k} {v}", "dashboard")
                return self.send(200, {"ok": True, "at": rec["at"]})
            if self.path == "/api/todo":
                tid = str(body.get("id", ""))
                if tid not in {t[2] for t in p["todo"]}:
                    raise ValueError("unknown task")
                done = body.get("done", True)
                if not isinstance(done, bool):
                    raise ValueError("done must be true or false")
                rec = {"at": now_iso(), "action": "todo", "id": tid, "done": done, "code": code}
                with LOCK:
                    append_jsonl(st / "actions.jsonl", rec)
                    timelog.add(st, code, 1, f"task {tid} {'done' if rec['done'] else 'reopened'}", "dashboard")
                return self.send(200, {"ok": True})
            self.send(404, {"ok": False})
        except (ValueError, TypeError) as e:
            self.send(400, {"ok": False, "error": str(e)[:200]})

    def log_message(self, fmt, *args):
        if not getattr(self.server, "quiet", False):
            print(dt.datetime.now().strftime("%H:%M:%S"), fmt % args)


def make_server(data_dir, state_dir, port=8787, today=None, quiet=False):
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.quiet = quiet
    srv.data_dir, srv.state_dir, srv.today = Path(data_dir), Path(state_dir), today
    srv.state_dir.mkdir(parents=True, exist_ok=True)
    return srv


def main(argv):
    data_dir, state_dir = dirs(argv)
    a = rest(argv)
    port = int(a[a.index("--port") + 1]) if "--port" in a else 8787
    if not (data_dir / "projects.json").exists():
        sys.exit(f"no projects.json in {data_dir} - run: python examples/make_sample_data.py data")
    srv = make_server(data_dir, state_dir, port)
    print(f"Ops dashboard: http://127.0.0.1:{srv.server_address[1]}  (Ctrl+C to stop)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    utf8_stdout()
    main(sys.argv[1:])
