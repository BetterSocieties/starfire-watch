#!/usr/bin/env python3
"""Offline: oj-d1-columns.py against a local stand-in for the database. It must only ask for a layout and keep the key out."""
import json, os, subprocess, sys, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "oj-d1-columns.py"
DB = "00000000-0000-4000-8000-000000000001"


def col(name, notnull=0, default=None, pk=0): return {"name": name, "type": "TEXT", "notnull": notnull, "dflt_value": default, "pk": pk}


LAYOUT = {"monthly_reports": [col("id", 1, pk=1), col("summary_text"), col("sent_at", 1, "SENTINEL_DEFAULT")], "client_health": [col("outreach_draft")]}


class Stub(BaseHTTPRequestHandler):
    asked, mode = [], ""
    def log_message(self, *a): pass
    def do_GET(self):   # only a followed redirect gets here
        self.asked.append((self.path, "GET", self.headers["Authorization"])); self.send_response(200); self.end_headers()
        self.wfile.write(json.dumps({"result": [{"results": LAYOUT["monthly_reports"]}]}).encode())
    def do_POST(self):
        sql = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["sql"]
        self.asked.append((self.path, sql, self.headers["Authorization"]))
        table = sql[len("PRAGMA table_info("):-1]
        if self.mode == "moved":
            self.send_response(302); self.send_header("Location", "/elsewhere"); self.end_headers(); return
        code = 403 if self.mode == "denied" and table == "client_health" else 200
        rows = [] if self.mode == "gone" else LAYOUT[table]
        self.send_response(code); self.end_headers()
        self.wfile.write(json.dumps({"result": [{"results": rows}]} if code == 200 else {"errors": ["SENTINEL_BODY"]}).encode())


def run(mode=""):
    Stub.asked, Stub.mode = [], mode
    s = HTTPServer(("127.0.0.1", 0), Stub); threading.Thread(target=s.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory() as d:
        report, config = Path(d) / "r.json", Path(d) / "w.toml"
        report.write_text('{"run_id": "%s", "kept": 1}' % ("6" if mode == "older report" else "7")); config.write_text(f'[[d1_databases]]\ndatabase_name = "{"other" if mode == "no database" else "oj-core"}"\ndatabase_id = "{DB}"\n')
        env = {**os.environ, "D1_CONFIG": str(config), "N8N_READ_REPORT": str(report), "D1_API": f"http://127.0.0.1:{s.server_port}",
               "CLOUDFLARE_ACCOUNT_ID": "acct", "CLOUDFLARE_API_TOKEN": "SENTINEL_KEY", "GITHUB_RUN_ID": "7", "no_proxy": "*"}
        p = subprocess.run([sys.executable, str(SCRIPT)], env=env, capture_output=True, text=True, timeout=60); raw = report.read_text()
    s.shutdown(); s.server_close()
    return p.returncode, p.stdout + p.stderr, raw, list(Stub.asked)


class Columns(unittest.TestCase):
    def answers(self, raw): return {c["column"]: (c["there"], c["accepts_empty"], c["has_default"], c["error"]) for c in json.loads(raw)["OJ-EMPTY-COLUMNS-READ"]["columns"]}

    def test_it_asks_for_the_layout_of_the_two_tables_and_nothing_else(self):
        self.assertEqual(run()[3], [(f"/accounts/acct/d1/database/{DB}/query", f"PRAGMA table_info({t})", "Bearer SENTINEL_KEY") for t in ("monthly_reports", "client_health")])

    def test_the_four_answers_join_the_report(self):
        rc, log, raw, _ = run()
        self.assertEqual((rc, log.strip(), json.loads(raw)["kept"]), (0, "D1 COLUMNS: answered=4 failed_tables=0", 1))
        self.assertEqual(self.answers(raw), {"summary_text": (True, True, False, None), "sent_at": (True, False, True, None),
                                             "resend_id": (False, None, None, None), "outreach_draft": (True, True, False, None)})
        self.assertNotIn("SENTINEL_", raw + log)

    def test_a_table_that_cant_be_read_is_never_an_answer(self):
        rc, log, raw, _ = run("denied")
        self.assertEqual((rc, self.answers(raw)["outreach_draft"], self.answers(raw)["summary_text"][0]), (1, (None, None, None, "http_403"), True))
        self.assertNotIn("SENTINEL_", raw + log)
        rc, _, raw, _ = run("gone")
        self.assertEqual((rc, self.answers(raw)["resend_id"]), (1, (None, None, None, "no such table")))

    def test_a_redirect_is_never_followed(self):
        rc, _, raw, asked = run("moved")
        self.assertEqual((rc, [a[1] for a in asked], self.answers(raw)["summary_text"]), (1, ["PRAGMA table_info(monthly_reports)", "PRAGMA table_info(client_health)"], (None, None, None, "http_302")))

    def test_an_older_runs_answers_never_pass_as_todays(self):
        r = json.loads(run("older report")[2])
        self.assertEqual((r["run_id"], r["n8n"], "kept" in r, len(r["OJ-EMPTY-COLUMNS-READ"]["columns"])), ("7", "not read in this run", False, 4))

    def test_a_crash_prints_its_kind_only(self):
        self.assertEqual(run("no database")[:2], (1, "D1 COLUMNS: stopped on AttributeError\n"))


if __name__ == "__main__": unittest.main()
