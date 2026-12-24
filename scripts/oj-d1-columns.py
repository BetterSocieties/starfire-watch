#!/usr/bin/env python3
"""Look-only: do four columns in OpsJuice's database exist, and do they accept an empty value?

It asks the database for the layout of two tables and nothing else, so no row can come back. The answer goes into the private
report beside the n8n answers. This repository is public: the log gets a count, and an error prints its kind and nothing else.
"""
import json, os, re, sys, urllib.error, urllib.request
from pathlib import Path

COLUMNS = {"monthly_reports": ("summary_text", "sent_at", "resend_id"), "client_health": ("outreach_draft",)}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the key to another address, and that address's answer would pass as the database's."""
    def redirect_request(self, *a, **k): return None


def layout(url, token, table):
    """{column: row of the layout}. The only text ever sent is this one question."""
    req = urllib.request.Request(url, method="POST", data=json.dumps({"sql": f"PRAGMA table_info({table})"}).encode(),
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json", "User-Agent": "starfire-watch-read/1.0"})
    with urllib.request.build_opener(NoRedirect).open(req, timeout=40) as r: body = json.loads(r.read())
    return {c["name"]: c for c in body["result"][0]["results"]}


def read(url, token):
    out, failed = [], 0
    for table, columns in COLUMNS.items():
        try: have, why = layout(url, token, table), None
        except urllib.error.HTTPError as e: have, why = None, f"http_{e.code}"
        except Exception as e: have, why = None, type(e).__name__
        if have == {}: why = "no such table"
        failed += bool(why)
        for name in columns:
            c = (have or {}).get(name)
            out.append({"table": table, "column": name, "there": None if why else bool(c),
                        "accepts_empty": not c["notnull"] and not c["pk"] if c else None,
                        "has_default": c["dflt_value"] is not None if c else None, "error": why})
    return out, failed


def main():
    config = Path(os.environ["D1_CONFIG"]).read_text()
    database = re.search(r'database_name\s*=\s*"oj-core"\s*\n\s*database_id\s*=\s*"([0-9a-f-]{36})"', config).group(1)
    api = os.environ.get("D1_API", "https://api.cloudflare.com/client/v4")
    answers, failed = read(f"{api}/accounts/{os.environ['CLOUDFLARE_ACCOUNT_ID']}/d1/database/{database}/query", os.environ["CLOUDFLARE_API_TOKEN"])
    path, run = Path(os.environ["N8N_READ_REPORT"]), os.environ.get("GITHUB_RUN_ID", "local")
    report = json.loads(path.read_text()) if path.exists() else {}
    if report.get("run_id") != run: report = {"run_id": run, "n8n": "not read in this run"}   # an older run's answers never pass as today's
    report["OJ-EMPTY-COLUMNS-READ"] = {"database": "oj-core", "columns": answers}
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(f"D1 COLUMNS: answered={sum(a['error'] is None for a in answers)} failed_tables={failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    try: sys.exit(main())
    except Exception as e: print(f"D1 COLUMNS: stopped on {type(e).__name__}"); sys.exit(1)
