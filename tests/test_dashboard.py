"""Standard library only, no network. Run: python -m unittest discover -s tests -v"""
import datetime as dt
import http.client
import json
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "examples"))

import build  # noqa: E402
import collect  # noqa: E402
import escalate  # noqa: E402
import make_sample_data  # noqa: E402
import server  # noqa: E402
import timelog  # noqa: E402
from common import decided, read_jsonl  # noqa: E402

TODAY = dt.date(2026, 11, 30)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.data = make_sample_data.write(self.tmp / "data", TODAY)
        self.state = self.tmp / "state"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_collect(self):
        return collect.write(self.data, self.state, TODAY)[1]


class SampleData(unittest.TestCase):
    def test_generator_matches_committed_snapshot(self):
        """examples/sample-data is the unedited output of the generator for 2026-11-30."""
        for name, text in make_sample_data.files(TODAY).items():
            committed = (ROOT / "examples" / "sample-data" / name).read_bytes()
            self.assertEqual(text.encode("utf-8"), committed, name)

    def test_no_real_domains(self):
        blob = "".join(make_sample_data.files(TODAY).values())
        for url in [w for w in blob.replace('"', " ").split() if w.startswith("http")]:
            self.assertRegex(url, r"^https://[a-z0-9-]+\.example(/|$)", url)


class Collect(Base):
    def test_shape_and_snooze(self):
        d = self.run_collect()
        self.assertEqual(set(d), {"AG", "P", "GROUPS", "CAL", "CFG", "META"})
        self.assertNotIn("podcast", d["P"])  # snoozed for 10 more days
        self.assertNotIn("podcast", d["GROUPS"]["own"]["ids"])
        later = collect.collect(self.data, self.state, TODAY + dt.timedelta(days=10))
        self.assertIn("podcast", later["P"])
        for p in d["P"].values():
            for dec in p["dec"]:
                self.assertEqual(len(dec), 3)
            for t in p["todo"]:
                self.assertTrue(t[2].startswith("t-"))

    def test_tasks_overdue_and_done(self):
        d = self.run_collect()
        texts = [t[0] for t in d["P"]["shop"]["todo"]]
        self.assertIn("Reorder shipping boxes", texts)
        self.assertNotIn("Upload winter product photos", texts)  # [x] in tasks.md
        self.assertNotIn("Check the returns page wording", texts)  # due in 5 days
        kinds = {a[2]["label"]: a[0] for a in d["P"]["client-a"]["alerts"]}
        self.assertEqual(kinds["Overdue"], "bad")  # 8 days late
        self.assertEqual({a[2]["label"]: a[0] for a in d["P"]["shop"]["alerts"]}["Overdue"], "warn")

    def test_tick_counts_as_done(self):
        d = self.run_collect()
        tid = next(t[2] for t in d["P"]["client-b"]["todo"])
        (self.state / "actions.jsonl").write_text(json.dumps({"action": "todo", "id": tid, "done": True}) + "\n", encoding="utf-8")
        d = self.run_collect()
        self.assertEqual(dict((k[0], k[1]) for k in d["P"]["client-b"]["kpi"])["Open tasks"], "0")
        self.assertFalse(any(a[2]["label"] == "Overdue" for a in d["P"]["client-b"]["alerts"]))

    def test_metrics_and_missing_day(self):
        d = self.run_collect()
        kpi = {k[0]: k for k in d["P"]["shop"]["kpi"]}
        self.assertEqual(len(d["P"]["shop"]["chart"]["s"]), 14)
        self.assertRegex(kpi["Visits yesterday"][2], r"^[+-]?\d+ %$")
        self.assertIn("Revenue, EUR", kpi)
        a = {k[0]: k for k in d["P"]["client-a"]["kpi"]}["Visits yesterday"]
        self.assertEqual(a[1:3], ["-", ""])  # no row yesterday = unknown, not 0 and not -100 %
        self.assertEqual(d["META"]["sources"]["metrics"], "partial: client-a.example")

    def test_time_cap_alert(self):
        d = self.run_collect()
        self.assertGreater(d["P"]["client-a"]["time"], 4)
        self.assertTrue(any(a[0] == "bad" and a[2]["label"] == "Time" for a in d["P"]["client-a"]["alerts"]))

    def test_missing_and_broken_inputs(self):
        (self.data / "mail.json").unlink()
        (self.data / "decisions.json").write_text("{not json", encoding="utf-8")
        d = self.run_collect()
        self.assertEqual(d["META"]["sources"]["mail"], "missing")
        self.assertTrue(d["META"]["sources"]["decisions"].startswith("error"))
        self.assertEqual(sum(len(p["dec"]) for p in d["P"].values()), 0)

    def test_config_errors_are_readable(self):
        cfg = json.loads((self.data / "projects.json").read_text(encoding="utf-8"))
        for bad in ({"time": {"target_h": "<img src=x onerror=alert(1)>", "cap_h": 4}},
                    {"projects": {"x": {"lead": "a"}}}, {"projects": []}, {"mail_late_days": "3"},
                    {"groups": [{"id": "g", "name": "G"}]}, {"groups": 5},
                    {"projects": {"x": {"name": "X", "snooze_until": "2026-12-31<b>"}}}):
            (self.data / "projects.json").write_text(json.dumps({**cfg, **bad}), encoding="utf-8")
            with self.assertRaises(collect.ConfigError):
                collect.collect(self.data, self.state, TODAY)

    def test_hostile_files_do_not_crash(self):
        (self.data / "metrics.csv").write_text("date,project,site,sessions\n2026-11-29,shop\n2026-11-29,shop,x,inf\n2026-11-29,shop,x,nan\n",
                                               encoding="utf-8")
        (self.data / "calendar.json").write_text(json.dumps([{"date": "2026-11-30", "time": 9, "title": "a"},
                                                             {"date": "2026-11-30", "time": "10:00", "title": "b"},
                                                             {"date": "2026-11-30", "time": None}]), encoding="utf-8")
        (self.data / "mail.json").write_text(json.dumps([{"project": ["shop"]}, {"project": "shop", "received": "2027-01-01"}]), encoding="utf-8")
        (self.data / "alerts.json").write_text(json.dumps([{"project": {"a": 1}}, {"project": "shop", "label": ["x"]}]), encoding="utf-8")
        (self.data / "tasks.md").write_bytes("﻿- [ ] shop: First line after a BOM\n".encode("utf-8"))
        with open(self.data / "time.csv", "a", encoding="utf-8") as f:
            f.write("2026-11-02,shop,inf,x,manual\n2026-11-02,shop,nan,x,manual\n")
        d = self.run_collect()  # write() also refuses NaN/Infinity in data.json
        self.assertIn("First line after a BOM", [t[0] for t in d["P"]["shop"]["todo"]])
        self.assertEqual([w[2] for w in d["P"]["shop"]["wait"]], ["today"])  # future date is not "-32 d"
        self.assertEqual(len(d["CAL"]), 3)
        (self.data / "tasks.md").write_bytes("- [ ] shop: čerstvá káva".encode("cp1250"))  # not UTF-8
        d = self.run_collect()
        self.assertTrue(d["META"]["sources"]["tasks"].startswith("error"))
        self.assertIn("Visits yesterday", [k[0] for k in d["P"]["shop"]["kpi"]])

    def test_time_overflow_is_a_source_error(self):
        with open(self.data / "time.csv", "a", encoding="utf-8") as f:
            f.write("2026-11-29,shop,1e308,x,manual\n" * 400)  # each value finite, the sum is not
        d = self.run_collect()
        self.assertTrue(d["META"]["sources"]["time"].startswith("error"))

    def test_decision_keys_unique_and_short(self):
        (self.data / "decisions.json").write_text(json.dumps([
            {"key": "a" * 51, "project": "shop", "text": "too long"},
            {"key": "same", "project": "shop", "text": "first"},
            {"key": "same", "project": "shop", "text": "second"},
            {"key": "has space", "project": "shop", "text": "bad"}]), encoding="utf-8")
        d = self.run_collect()
        self.assertEqual([x[0] for x in d["P"]["shop"]["dec"]], ["first"])
        self.assertTrue(d["META"]["sources"]["decisions"].startswith("partial: 3 skipped"))


class Build(Base):
    def test_inject_and_escape(self):
        d = self.run_collect()
        d["P"]["shop"]["todo"].append(["</script><script>alert(1)</script>", "no date", "t-x"])
        html = build.render(d)
        self.assertNotIn("/*DATA*/", html)
        self.assertEqual(html.count("</script>"), 1)  # only the template's own closing tag
        self.assertNotIn("window.OPS_API=", html)
        self.assertIn('window.OPS_API="/api"', build.render(d, "/api"))

    def test_no_raw_angle_bracket_in_data(self):
        d = self.run_collect()
        d["P"]["shop"]["todo"].append(["<!--<script> double escape", "no date", "t-y"])
        html = build.render(d)
        block = html[html.index("const AG="):html.index("const API")]
        self.assertNotIn("<", block)  # no "</script>" and no "<!--" can reach the HTML parser
        self.assertIn("u003c!--", block)  # the "<" went out as its JSON escape

    def test_template_rules(self):
        tpl = build.UI.read_text(encoding="utf-8")
        self.assertIn("[hidden]{display:none!important}", tpl)
        self.assertNotRegex(tpl, r'(src|href)="https?://')  # nothing loaded from the internet

    def test_missing_key_stops(self):
        with self.assertRaises(SystemExit):
            build.render({"P": {}})


class Server(Base):
    def setUp(self):
        super().setUp()
        self.srv = server.make_server(self.data, self.state, 0, TODAY, quiet=True)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def req(self, method, path, body=None, origin="local", host=None, ctype="application/json"):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": host or f"127.0.0.1:{self.port}"}
        if origin == "local":
            h["Origin"] = f"http://127.0.0.1:{self.port}"
        elif origin:
            h["Origin"] = origin
        if body is not None:
            h["Content-Type"] = ctype
            body = json.dumps(body) if not isinstance(body, str) else body
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        out = r.status, r.read()
        c.close()
        return out

    def test_page(self):
        s, b = self.req("GET", "/")
        self.assertEqual(s, 200)
        self.assertIn(b'window.OPS_API="/api"', b)

    def test_host_check(self):
        self.assertEqual(self.req("GET", "/api/data", host="evil.example:80")[0], 403)
        self.assertEqual(self.req("GET", "/", host=f"localhost:{self.port}")[0], 200)

    def test_origin_check(self):
        body = {"k": "shop-free-shipping-60", "v": "yes", "code": "shop"}
        self.assertEqual(self.req("POST", "/api/decide", body, origin=None)[0], 403)
        self.assertEqual(self.req("POST", "/api/decide", body, origin="https://evil.example")[0], 403)
        self.assertEqual(self.req("POST", "/api/decide", body, origin=f"http://127.0.0.1:{self.port + 1}")[0], 403)
        self.assertEqual(self.req("POST", "/api/decide", body, ctype="text/plain")[0], 415)
        self.assertFalse((self.state / "decisions.jsonl").exists())

    def test_decide_undo_events(self):
        s, _ = self.req("POST", "/api/decide", {"k": "shop-free-shipping-60", "v": "yes", "code": "shop"})
        self.assertEqual(s, 200)
        self.assertEqual(decided(self.state), {"shop-free-shipping-60": "yes"})
        self.req("POST", "/api/decide", {"k": "shop-free-shipping-60", "v": "undo", "code": "shop"})
        self.assertEqual(decided(self.state), {})
        ev = json.loads(self.req("GET", "/api/events")[1])["events"]
        self.assertEqual([e["v"] for e in ev], ["yes", "undo"])
        logged = [r for f in (self.state / "time").glob("*.csv") for r in f.read_text(encoding="utf-8").splitlines()[1:]]
        self.assertEqual(len(logged), 2)  # 1 minute per click
        self.assertTrue(all(r.endswith(",dashboard") for r in logged))

    def test_rejects_unknown(self):
        self.assertEqual(self.req("POST", "/api/decide", {"k": "nope", "v": "yes", "code": "shop"})[0], 400)
        self.assertEqual(self.req("POST", "/api/decide", {"k": "shop-free-shipping-60", "v": "maybe", "code": "shop"})[0], 400)
        self.assertEqual(self.req("POST", "/api/decide", {"k": "shop-free-shipping-60", "v": "yes", "code": "newsletter"})[0], 400)
        self.assertEqual(self.req("POST", "/api/todo", {"id": "t-0000000000", "code": "shop"})[0], 400)
        self.assertEqual(self.req("POST", "/api/decide", "[1]")[0], 400)

    def test_body_limit(self):
        # Only the header claims a big body: the server must refuse before reading anything.
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("POST", "/api/decide", headers={"Host": f"127.0.0.1:{self.port}", "Origin": f"http://127.0.0.1:{self.port}",
                                                  "Content-Type": "application/json", "Content-Length": str(server.MAX_BODY + 1)})
        self.assertEqual(c.getresponse().status, 413)
        c.close()

    def test_bad_json_and_done_type(self):
        self.assertEqual(self.req("POST", "/api/decide", "[" * 15000)[0], 400)  # deep nesting, no crash
        d = json.loads(self.req("GET", "/api/data")[1])
        tid = d["P"]["shop"]["todo"][0][2]
        self.assertEqual(self.req("POST", "/api/todo", {"id": tid, "done": "false", "code": "shop"})[0], 400)

    def test_broken_config_answers(self):
        (self.data / "projects.json").write_text("{", encoding="utf-8")
        s, b = self.req("GET", "/")
        self.assertEqual(s, 500)
        self.assertIn(b"projects.json is not valid", b)
        self.assertEqual(self.req("GET", "/api/data")[0], 500)

    def test_todo_tick(self):
        d = json.loads(self.req("GET", "/api/data")[1])
        tid = d["P"]["shop"]["todo"][0][2]
        self.assertEqual(self.req("POST", "/api/todo", {"id": tid, "done": True, "code": "shop"})[0], 200)
        rows = read_jsonl(self.state / "actions.jsonl")
        self.assertEqual(rows[-1]["id"], tid)
        self.assertTrue(rows[-1]["done"])
        self.assertEqual(len(read_jsonl(self.state / "decisions.jsonl")), 0)


class Escalate(Base):
    def test_dry_run_sends_nothing(self):
        self.run_collect()
        lines = []
        new = escalate.run(self.state, None, lines.append)
        self.assertTrue(new)
        self.assertTrue(all(x.startswith("dry run ") for x in lines))
        self.assertFalse((self.state / "escalated.json").exists())

    def test_send_once_and_skip_decided(self):
        self.run_collect()
        (self.state / "decisions.jsonl").write_text(json.dumps({"k": "shop-pause-retargeting", "v": "no"}) + "\n", encoding="utf-8")
        sent = []
        escalate.run(self.state, lambda t, m: sent.append((t, m)), lambda *_: None)
        self.assertTrue(sent)
        self.assertFalse(any("weakest ad set" in t for t, _ in sent))
        self.assertTrue(any(m and m["inline_keyboard"][0][0]["callback_data"] == "d:shop-free-shipping-60:yes" for _, m in sent))
        again = []
        escalate.run(self.state, lambda t, m: again.append(t), lambda *_: None)
        self.assertEqual(again, [])

    def test_callback(self):
        self.run_collect()
        cq = {"data": "d:client-a-send-report:yes", "message": {"chat": {"id": 42}}, "from": {"id": 42}}
        self.assertEqual(escalate.apply_callback(self.state, cq, "7"), "Not allowed")
        self.assertEqual(escalate.apply_callback(self.state, {**cq, "from": {"id": 43}}, "42"), "Not allowed")
        self.assertEqual(escalate.apply_callback(self.state, {**cq, "data": "d:nope:yes"}, "42"), "No longer open")
        self.assertEqual(escalate.apply_callback(self.state, cq, "42"), "Approved")
        self.assertEqual(decided(self.state), {"client-a-send-report": "yes"})


class Timelog(Base):
    def test_add_and_sum(self):
        timelog.add(self.state, "client-b", 30, "call", day=TODAY)
        h = timelog.month_hours(self.data, self.state, TODAY)
        self.assertAlmostEqual(h["client-b"], 1.0)
        self.assertNotIn("client-b", timelog.month_hours(self.data, self.state, dt.date(2026, 12, 1)))


if __name__ == "__main__":
    unittest.main()
