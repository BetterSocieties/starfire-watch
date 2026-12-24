#!/usr/bin/env python3
"""Offline: n8n-read.py against a local stand-in for n8n. It must only read, and keep keys, people and long codes out."""
import json, os, subprocess, sys, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

SCRIPT = Path(__file__).resolve().parents[1] / "n8n-read.py"
KEY = "SENTINEL_KEY"
PROMPT = ('Name the plan the owner fits. ' + 'Keep it short and plain for the owner to read. ' * 4 +
          'Mention the $3,000 setup fee, paid as a split over two months, to ops@example.com. ' + 'Use plain words only. ' * 9 +
          'The owner is SENTINEL_PERSON of SENTINEL_TOWN.')
LETTER = ('<p>Thanks, Dana dana@example.com.</p><p>The one-time build fee starts at $3,000 and is credited from your payment. '
          'See ZXCVBNMASDFGHJKLQWERTYUIOP12 now.</p>')


def node(name, typ, off=False, **p): return {"name": name, "type": "n8n-nodes-base." + typ, "disabled": off, "parameters": p}


WF = {
    "HKNLfLOXI7s73iX0": {"name": "Upsell", "active": False, "nodes": [node("Build Upsell Rows", "code", jsCode="automation_build https://buy.stripe.com/x")]},
    "J3gQgu1QffAAaLrA": {"name": "Followup", "active": False, "nodes": [node("Letter", "code", jsCode=LETTER)]},
    # The saved copy is clean, the version that runs still calls the outside service.
    "GqGjwgxsgket8IHy": {"name": "Health", "active": True, "settings": {"timezone": "UTC"},
                         "nodes": [node("Every week", "scheduleTrigger", rule={"x": 1})],
                         "activeVersion": {"nodes": [node("Every week", "scheduleTrigger", rule={"x": 1}),
                                                     node("Ask", "httpRequest", url="https://api.groq.com/v1")]}},
    "F2eI4GAbuLWhCvbx": {"name": "Eval", "active": True, "nodes": [node("Ask", "httpRequest", off=True, url="https://api.groq.com/v1")]},
    "hmPe3xreM9DrSWNA": {"name": "Nudge", "active": True, "nodes": [node("Letter", "code", jsCode="refund"),
                         node("Send it (send)", "httpRequest", method="POST", url="https://opsjuice.com/api/send"),
                         node("Ask the allowance", "httpRequest", method="GET", url="https://opsjuice.com/api/mail/emails?limit=100")]},
    "hook1": {"name": "Hook", "active": True, "nodes": [node("In", "webhook", path="oj-scorecard-nurture")]},
    # The saved copy is clean, the published one still names the fee. The customer's name sits in another sentence, out of the quote.
    "dC3YOgt4DmM4n6cP": {"name": "OJ-Assessment-Engine", "active": True, "nodes": [node("Build Report Prompt", "code", jsCode="Write the report.")],
                         "activeVersion": {"nodes": [node("Build Report Prompt", "code", jsCode=PROMPT)]}},
    "bHB4yRtnwFzKoOxr": {"name": "OJ-Retainer-Proposal-v4", "active": False,
                         "nodes": [node("Price", "code", jsCode="const parts = name.split(' '); return [{json: {plan: 'Growth'}}];")]},
}



def ran(t, *steps):
    """One run as n8n returns it. Each mail step handed over one letter to a made-up person."""
    item = {"json": {"statusCode": 200, "body": {"id": "mail1", "to": "dana@example.com", "name": "SENTINEL_PERSON"}}}
    return {"startedAt": t, "status": "success", "data": {"resultData": {"runData": {
        s: [{"executionStatus": "success", "data": {"main": [[item, item] if s == "Send it (send)" else [item]]}}] for s in steps}}}}


NUDGE_RUNS = [[ran("2026-12-24T10:00:00.000Z", "Letter", "Ask the allowance"), ran("2026-12-24T09:00:00.000Z", "Letter", "Send it (send)")],
              [ran("2026-12-23T11:53:00.000Z", "Letter"), ran("2026-12-23T11:52:59.000Z", "Letter", "Send it (send)")]]


def changed(mode):
    """The same runs with one thing wrong. None of these may read as a sure count."""
    pages = json.loads(json.dumps(NUDGE_RUNS)); run = pages[0][1]; steps = run["data"]["resultData"]["runData"]; mail = steps["Send it (send)"][0]
    if mode == "stopped": mail.update(executionStatus="error", error={"message": "SENTINEL_BODY"}, data={"main": [[]]})
    if mode == "no id": mail["data"]["main"][0][1]["json"] = {"error": "SENTINEL_BODY"}
    if mode == "too large": run.update(dataTooLargeToDisplay=True); steps.clear()
    if mode == "short": pages[1].pop()
    if mode == "only errors":
        for e in pages[0] + pages[1]: e["status"] = "error"
    return pages


class Stub(BaseHTTPRequestHandler):
    calls, mode = [], ""
    def log_message(self, *a): pass
    def answer(self, code, body, **h):
        self.send_response(code)
        for k, v in h.items(): self.send_header(k, v)
        self.end_headers(); self.wfile.write(json.dumps(body).encode())
    def do_GET(self):
        u = urlparse(self.path); q = parse_qs(u.query)
        self.calls.append(("GET", u.path, self.headers.get("X-N8N-API-KEY"), self.headers.get("User-Agent")))
        p = u.path.removeprefix("/api/v1")
        if self.mode == "denied": return self.answer(403, {"message": "SENTINEL_BODY"})
        if self.mode == "moved" and p != "/elsewhere": return self.answer(302, {}, Location="/api/v1/elsewhere")
        if self.mode == "odd" and p == "/executions": return self.answer(200, {"data": ["SENTINEL_PERSON"]})
        if p == "/executions" and q["workflowId"] == ["hmPe3xreM9DrSWNA"]:
            n = int(q.get("cursor", ["0"])[0]) if q["includeData"] == ["true"] else 0
            if self.mode == "page fails" and n: return self.answer(502, {"message": "SENTINEL_BODY"})
            return self.answer(200, {"data": changed(self.mode)[n], "nextCursor": "1" if n == 0 else None if self.mode == "short" else "2"})
        if p == "/executions": return self.answer(200, {"data": [{"startedAt": "2026-12-01T00:00:00Z", "status": "success", "data": "SENTINEL_RUN"}]
                                                         if q["workflowId"] == ["GqGjwgxsgket8IHy"] else []})
        if self.mode == "price refused" and p == "/workflows/bHB4yRtnwFzKoOxr": return self.answer(403, {"message": "SENTINEL_BODY"})
        if self.mode == "no active" and p == "/workflows/bHB4yRtnwFzKoOxr":
            return self.answer(200, {k: v for k, v in dict(WF["bHB4yRtnwFzKoOxr"], id="bHB4yRtnwFzKoOxr").items() if k != "active"})
        if p == "/workflows":
            rows = [dict(w, id=i) for i, w in WF.items()]
            return self.answer(200, {"data": rows[3:], "nextCursor": None} if q.get("cursor") else {"data": rows[:3], "nextCursor": "2"})
        i = p.rsplit("/", 1)[-1]
        self.answer(*((200, dict(WF[i], id=i)) if i in WF else (404, {"message": "SENTINEL_BODY"})))
    def refuse(self): self.calls.append((self.command, self.path, None, None)); self.answer(500, {})
    do_POST = do_PUT = do_PATCH = do_DELETE = refuse


def run(mode=""):
    Stub.calls, Stub.mode = [], mode
    s = HTTPServer(("127.0.0.1", 0), Stub); threading.Thread(target=s.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "STATE" / "r.json"
        for n, ids in (("never.txt", "hook1  a reason\n# note\nhmPe3xreM9DrSWNA  same\n"), ("paused.txt", "hook1  a reason\n\ngone1  gone\n")): (Path(d) / n).write_text(ids)
        env = {**os.environ, "N8N_LISTS": f"{d}/never.txt:{d}/paused.txt" + (":/dana@example.com" if mode == "no lists" else ""), "N8N_URL": f"http://127.0.0.1:{s.server_port}", "N8N_API_KEY": KEY, "N8N_READ_REPORT": str(out), "no_proxy": "*"}
        p = subprocess.run([sys.executable, str(SCRIPT)], env=env, capture_output=True, text=True, timeout=60)
        raw = out.read_text() if out.exists() else ""
    s.shutdown(); s.server_close()
    return p.returncode, p.stdout + p.stderr, raw, list(Stub.calls)


class Read(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.rc, cls.log, cls.raw, cls.calls = run(); cls.r = json.loads(cls.raw)

    def test_it_only_reads(self):
        self.assertEqual({c[0] for c in self.calls}, {"GET"}); self.assertEqual({c[2] for c in self.calls}, {KEY})
        self.assertEqual({c[3] for c in self.calls}, {"starfire-watch-read/1.0"})

    def test_nothing_private_gets_out(self):
        for s in (KEY, "SENTINEL_", "dana@example.com", "ZXCVBNMASDFGHJKLQWERTYUIOP12"): self.assertNotIn(s, self.raw + self.log)
        self.assertRegex(self.log.strip(), r"^N8N READ: worked=\d+ failed=\d+$")

    def test_the_four_workflows(self):
        a, b, c, d = self.r["OJ-N8N-FOUR-WORKFLOWS-READ"]["by_id"]
        self.assertEqual((a["on"], a["holds_automation_build"], a["holds_pay_link"]), (False, True, True))
        self.assertEqual((b["on"], b["holds_automation_build"], b["holds_pay_link"]), (False, False, False))
        self.assertEqual((c["on"], c["schedule"]["time_zone"], c["last_run"]["result"]), (True, "UTC", "success"))
        self.assertIs(d["found"], False)
        self.assertEqual({x["found"] for x in self.r["OJ-N8N-FOUR-WORKFLOWS-READ"]["by_name"]}, {"not found"})

    def test_the_version_that_runs_counts_not_the_saved_one(self):
        w = self.r["OJ-CALL-WORDS-LIVE-READ"]
        self.assertEqual(w["every_workflow_on_that_calls_an_ai_service"], [{"id": "GqGjwgxsgket8IHy", "name": "Health", "services": ["api.groq.com"]}])
        self.assertEqual(next(x for x in w["by_id"] if x["id"] == "F2eI4GAbuLWhCvbx")["ai_services_called"], [])   # its step is switched off

    def test_old_fee_lines_are_quoted(self):
        lines = self.r["OJ-FOLLOWUP-EMAIL-READ"]["letters"]["old_fee_or_money_back_lines"]
        self.assertTrue(any("The one-time build fee starts at $3,000" in x["line"] for x in lines), lines)

    def test_old_price_wording_in_the_published_version_names_its_step(self):
        eng, prop = self.r["OJ-N8N-OLD-PRICE-READ"]["workflows"]
        self.assertEqual((eng["on"], eng["version_read"], prop["on"], prop["version_read"]), (True, "published", False, "saved"))
        self.assertEqual({x["step"] for x in eng["old_price_wording"]}, {"Build Report Prompt"})
        self.assertTrue(any("$3,000 setup fee, paid as a split" in x["line"] for x in eng["old_price_wording"]), eng)
        self.assertIn("[address]", " ".join(x["line"] for x in eng["old_price_wording"]))
        self.assertEqual(prop["old_price_wording"], "read, nothing found")   # a code step's .split( is not a price

    def test_no_answer_on_on_or_off_is_not_known(self):
        rc, log, raw, _ = run("no active"); prop = json.loads(raw)["OJ-N8N-OLD-PRICE-READ"]["workflows"][1]
        self.assertEqual((rc, prop["on"], prop["old_price_wording"]), (0, "not known", "read, nothing found"))

    def test_a_refused_read_is_not_a_zero_and_the_other_is_still_read(self):
        rc, log, raw, _ = run("price refused"); eng, prop = json.loads(raw)["OJ-N8N-OLD-PRICE-READ"]["workflows"]
        self.assertEqual((rc, prop["on"], prop["old_price_wording"], prop["why"]), (1, "not known", "couldn't read", "http_403"))
        self.assertTrue(eng["old_price_wording"] and eng["old_price_wording"] != "read, nothing found")
        self.assertNotIn("SENTINEL_", raw + log); self.assertRegex(log.strip(), r"^N8N READ: worked=\d+ failed=\d+$")

    def test_the_webhook_paths(self):
        a, b = self.r["OJ-PR7666-POD-READBACK"]["webhooks"]
        self.assertEqual((a["held_by"], b["held_by"][0]["id"], b["held_by"][0]["on"]), ("no workflow", "hook1", True))

    def test_every_listed_workflow_is_named_on_or_off(self):
        got = {x["id"]: (x["found"], x.get("on"), x["lists"]) for x in self.r["WORKFLOWS-THAT-HAVE-TO-STAY-OFF"]}
        self.assertEqual(got, {"hook1": (True, True, ["never", "paused"]), "hmPe3xreM9DrSWNA": (True, True, ["never"]), "gone1": (False, None, ["paused"])})

    def test_mail_since_the_order_is_counted_by_the_step_that_sends(self):
        m = self.r["MAIL-SINCE-THE-DEC-23-ORDER"][0]
        self.assertEqual((m["runs"], m["mail_steps"], m["history_reaches_back_to_the_start"]), (3, ["Send it (send)"], True))
        self.assertEqual(m["runs_that_reached_a_mail_step"], [{"started": "2026-12-24T09:00:00.000Z", "steps": [{"step": "Send it (send)", "letters": 2, "at_least": 2, "result": "success"}]}])
        self.assertEqual((m["letters_sent"], m["not_sure_because"]), (2, []))
        self.assertNotIn("SENTINEL_PERSON", self.raw + self.log)

    def test_a_count_that_could_miss_a_letter_is_never_a_number(self):
        for mode, least, why in (("stopped", 0, "stopped or gave no id"), ("no id", 1, "stopped or gave no id"), ("too large", 0, "data couldn't be read"),
                                 ("short", 2, "reach back"), ("only errors", 2, "no finished run"), ("page fails", 2, "a page of runs")):
            with self.subTest(mode):
                _, log, raw, _ = run(mode); m = json.loads(raw)["MAIL-SINCE-THE-DEC-23-ORDER"][0]
                self.assertEqual((m["letters_sent"], m["letters_sent_at_least"]), (None, least)); self.assertIn(why, " ".join(m["not_sure_because"]))
                self.assertNotIn("SENTINEL_", raw + log)

    def test_one_odd_answer_never_costs_the_others(self):
        rc, log, raw, _ = run("odd"); r = json.loads(raw)
        self.assertEqual((rc, r["MAIL-SINCE-THE-DEC-23-ORDER"][0]["error"]), (1, "AttributeError"))
        self.assertTrue(r["OJ-CALL-WORDS-LIVE-READ"]["every_workflow_on_that_calls_an_ai_service"]); self.assertNotIn("SENTINEL_", raw + log)

    def test_a_crash_prints_its_kind_only(self):
        rc, log, raw, _ = run("no lists")
        self.assertEqual((rc, log.strip(), raw), (1, "N8N READ: stopped on FileNotFoundError", ""))

    def test_a_missing_workflow_is_an_answer_not_a_failure(self): self.assertEqual(self.rc, 0)

    def test_a_refused_key_fails_the_run_and_says_so(self):
        rc, log, raw, _ = run("denied")
        self.assertEqual((rc, json.loads(raw)["list_error"]), (1, "http_403")); self.assertNotIn("SENTINEL_", raw + log)

    def test_the_key_never_follows_a_redirect(self):
        rc, _, _, calls = run("moved")
        self.assertEqual(rc, 1); self.assertFalse([c for c in calls if c[1].endswith("/elsewhere")])


if __name__ == "__main__": unittest.main()
