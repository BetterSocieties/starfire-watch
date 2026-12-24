#!/usr/bin/env python3
"""Offline: n8n-read.py against a local stand-in for n8n. It must only read, and keep keys, people and long codes out."""
import json, os, subprocess, sys, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

SCRIPT = Path(__file__).resolve().parents[1] / "n8n-read.py"
KEY = "SENTINEL_KEY"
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
    # The saved copy already points at the new address, the version that runs still writes to the old one.
    "tab1": {"name": "Monthly", "active": True, "nodes": [node("Save", "httpRequest", url="https://new.example/rest/v1/monthly_reports")],
             "activeVersion": {"nodes": [node("Save", "httpRequest", url="https://old.example/rest/v1/monthly_reports?on_conflict=id&key=SENTINEL_FILTER"),
                                         node("Ask", "postgres", query="select 1 from client_health")]}},
    "tab2": {"name": "Off one", "active": False, "nodes": [node("Save", "httpRequest", url="https://old.example/rest/v1/client_health")]},
    "box1": {"name": "Sync", "active": True, "nodes": [
        dict(node("Check", "emailReadImap", mailbox="INBOX", options={"customEmailConfig": "SENTINEL_FILTER"}), credentials={"imap": {"id": "SENTINEL_ID", "name": "Our inbox"}}),
        dict(node("Look", "gmail", operation="getAll", filters={"labelIds": ["SENT"], "q": "SENTINEL_FILTER"}), credentials={"gmailOAuth2": {"name": "Our Gmail"}}),
        node("Send", "gmail", sendTo="dana@example.com"), node("Old", "emailReadImap", off=True, mailbox="Spam"),
        node("Letter", "code", jsCode="const m = {from: 'Our Name <Info@OpsJuice.com>', to: 'x'}; const y = {from: 'dana@example.com'};")]},
    "box2": {"name": "Sync for dana@example.com", "active": True, "nodes": [
        dict(node("Check dana@example.com", "emailReadImap", mailbox="from-dana@example.com"), credentials={"imap": {"name": "Gmail dana@example.com"}}),
        dict(node("Ours", "emailReadImap", mailbox="={{ 'SENTINEL_FILTER' }}"), credentials={"imap": {"name": "info@opsjuice.com"}}),
        dict(node("Look", "gmail", operation="getAll", filters={"labelIds": ["dana@example.com", "+1 602 555 0147"]}), credentials={"gmailOAuth2": {"name": "Our Gmail"}}),
        node("Letter", "code", jsCode="const m = {from: 'x@opsjuice.com.example.com'};")]},
    "hook1": {"name": "Hook", "active": True, "nodes": [node("In", "webhook", path="oj-scorecard-nurture")]},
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

    def test_the_webhook_paths(self):
        a, b = self.r["OJ-PR7666-POD-READBACK"]["webhooks"]
        self.assertEqual((a["held_by"], b["held_by"][0]["id"], b["held_by"][0]["on"]), ("no workflow", "hook1", True))

    def test_where_the_rows_of_the_two_tables_go(self):
        got = {x["id"]: (x["on"], [(s["step"], s["table"], s["host"]) for s in x["found"]]) for x in
               self.r["OJ-EMPTY-COLUMNS-READ-WHERE-THE-ROWS-GO"]["workflows_that_name_the_tables"]}
        self.assertEqual(got, {"tab1": (True, [("Save", "monthly_reports", "old.example"), ("Ask", "client_health", None)]),
                               "tab2": (False, [("Save", "client_health", "old.example")])})

    def test_the_mailbox_is_named_and_nothing_else_of_it(self):
        m = self.r["OJ-SENDING-MAILBOX"]
        self.assertEqual([(x["id"], x["found"]) for x in m["workflows_on_that_read_mail"] if x["id"] == "box1"], [("box1", [
            {"step": "Check", "login_name": ["Our inbox"], "folder": "INBOX", "labels": None},
            {"step": "Look", "login_name": ["Our Gmail"], "folder": None, "labels": ["SENT"]}])])
        self.assertEqual([(x["id"], x["found"]) for x in m["workflows_on_with_our_address_in_from"]], [("box1", ["info@opsjuice.com"])])

    def test_no_one_elses_address_or_number_is_in_the_mailbox_answer(self):
        got = [x for x in self.r["OJ-SENDING-MAILBOX"]["workflows_on_that_read_mail"] if x["id"] == "box2"]
        self.assertEqual([(x["name"], x["found"]) for x in got], [("Sync for [address]", [
            {"step": "Check [address]", "login_name": ["Gmail [address]"], "folder": "[address]", "labels": None},
            {"step": "Ours", "login_name": ["info@opsjuice.com"], "folder": "[worked out as it runs]", "labels": None},
            {"step": "Look", "login_name": ["Our Gmail"], "folder": None, "labels": ["[address]", "[number]"]}])])
        self.assertNotIn("example.com\"", json.dumps([v for k, v in self.r.items() if k == "OJ-SENDING-MAILBOX"]))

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
