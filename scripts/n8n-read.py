#!/usr/bin/env python3
"""Look-only read of the n8n pod. Answers a fixed list of questions and writes them to starfire-core.

It only ever sends GET. It never prints or stores the key, a response body, a run's data or a customer's words: run history
is read for its time and result alone. Lines quoted from letter templates have addresses and long codes cut out.
The private report holds the answers. This repository is public, so the log says only how many reads worked, and an error in here
prints its kind and nothing else.

Every answer is taken from the version that runs. n8n returns the last saved nodes and, beside them, activeVersion, and the
two can differ.
"""
import html, json, os, re, sys, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timezone
from pathlib import Path

AI_HOSTS = ("api.groq.com", "api.openai.com", "openrouter.ai", "generativelanguage.googleapis.com", "api.anthropic.com",
            "api.deepgram.com", "api.assemblyai.com", "api.elevenlabs.io", "api.retellai.com", "api.vapi.ai")
FOUR = ("HKNLfLOXI7s73iX0", "J3gQgu1QffAAaLrA", "GqGjwgxsgket8IHy", "ltdVduSwMS5ECS1B")
NAMES = ("OJ-ASSESSMENT-CHECKIN-DAY7", "OJ-LinkedIn-Respondent-Nurture")
CALL_WORDS = ("7lK3CU2UCfbyZwia", "vlzM3gXAGzX7WOS8", "VmSyaWMoQZFGA6N6", "X37H8nbanSa3MsXh", "H6wVGgNIuGmi9j8k", "YXj4PBXzBSv2tsGS",
              "dC3YOgt4DmM4n6cP", "F2eI4GAbuLWhCvbx", "nH6TghWOwcw4uDIT", "Z8CUuJKrtc4EwFdr", "THa4EGZKBeug73rE",
              "foNro36IBs0vA2GP", "X690gSSzRGhZEFCO", "0QOKl0gjV19a0AGx", "11veknLqu7aRavvL", "JcTVOoG59Jm8pMfm", "KaLE0fxvgXh1Aid1")
LETTERS = "J3gQgu1QffAAaLrA"
QUOTES = ("HI6xasVjwMkURRIa", "jdDvFKVvg0TylIFL")
MAILERS = ("hmPe3xreM9DrSWNA", "3pcsKsjQIGSwlpJo", "J3IloUaJgbH6wodE")
MAILERS_SINCE = "2026-12-23T11:53:00Z"   # when the pod's copies came back on, Dec 23, 18:53 Bangkok
TABLES = ("monthly_reports", "client_health")
TABLE_ADDRESS = re.compile(r"https?://([\w.-]+)/[^\s\"'`\\]*?\b(" + "|".join(TABLES) + r")\b")
OUR_FROM = re.compile(r"\bfrom\w*[\"']?\s*[:=]\s*[\"'`][^\"'`\n@]{0,60}?([\w.+-]+@(?:get)?opsjuice\.com)\b(?![.-]\w)", re.I)
PATHS = ("retell-call-ended", "oj-scorecard-nurture")
OLD_TERMS = re.compile(r"build fee|setup fee|refund|money[- ]back|guarantee|credited|\$3,000", re.I)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the key to another address."""
    def redirect_request(self, *a, **k): return None


class Pod:
    def __init__(self, url, key):
        self.api, self.key, self.ok, self.failed = url.rstrip("/") + "/api/v1", key, 0, 0
        self.opener = urllib.request.build_opener(NoRedirect)

    def get(self, path, **query):
        """(json, None) or (None, why). The reason is a status code or an error's kind, never the body."""
        url = f"{self.api}{path}" + ("?" + urllib.parse.urlencode(query) if query else "")
        req = urllib.request.Request(url, method="GET", headers={"X-N8N-API-KEY": self.key, "Accept": "application/json",
                                                                   "User-Agent": "starfire-watch-read/1.0"})   # Python's own name is refused by some fronts
        try:
            with self.opener.open(req, timeout=40) as r: data = json.loads(r.read())
            self.ok += 1
            return data, None
        except urllib.error.HTTPError as e: why = f"http_{e.code}"
        except Exception as e: why = type(e).__name__
        self.failed += 1
        return None, why


def running_nodes(w):
    """The nodes that run: the published version's if there is one, else the saved ones."""
    v = w.get("activeVersion")
    return (v.get("nodes") if isinstance(v, dict) and v.get("nodes") else w.get("nodes")) or []


def text_of(nodes): return json.dumps([n.get("parameters") or {} for n in nodes if not n.get("disabled")], ensure_ascii=False)


def redact(s):
    s = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "[address]", s)
    return re.sub(r"[A-Za-z0-9_\-]{24,}", "[code]", s)


def old_lines(nodes, cap=20):
    """Sentences in the letters that name an old fee or promise money back."""
    out = []
    for n in nodes:
        t = json.dumps(n.get("parameters") or {}, ensure_ascii=False).replace("\\n", " ").replace('\\"', '"')
        t = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]*>", " ", t)))
        for m in OLD_TERMS.finditer(t):
            a = max(t.rfind(". ", 0, m.start()) + 2, m.start() - 140, 0); b = t.find(". ", m.end())
            line = {"step": n.get("name"), "line": redact(t[a: min(b + 1 if b >= 0 else len(t), m.end() + 140)].strip())}
            if line not in out: out.append(line)
    return out[:cap]


def only_ours(v):
    """The same value with every address that isn't at our own domains cut out of its text."""
    if isinstance(v, dict): return {k: only_ours(x) for k, x in v.items()}
    if isinstance(v, list): return [only_ours(x) for x in v]
    if not isinstance(v, str): return v
    return re.sub(r"[\w.+%-]+@[\w-]+(?:\.[\w-]+)+", lambda m: m[0] if re.search(r"@(?:get)?opsjuice\.com$", m[0], re.I) else "[address]", v)


def plain(v):
    """A login's, folder's or label's name when it's plain words. Never a phone number, a long code, or a value n8n works out as it runs."""
    if v is None: return None
    if isinstance(v, list): return [plain(x) for x in v]
    if not isinstance(v, str): return "[not plain text]"
    if v.startswith("=") or "{{" in v: return "[worked out as it runs]"
    return re.sub(r"\+?\d[\d ().-]{7,}\d", "[number]", re.sub(r"[A-Za-z0-9_\-]{24,}", "[code]", only_ours(v)))


def table_steps(w):
    """The running steps that name one of the two tables, and the host each talks to. The address itself is never kept."""
    out = []
    for n in running_nodes(w):
        t = text_of([n]); hits = sorted(set(TABLE_ADDRESS.findall(t)))
        out += [{"step": n.get("name"), "table": table, "host": host} for host, table in hits]
        out += [{"step": n.get("name"), "table": table, "host": None} for table in TABLES
                if re.search(rf"\b{table}\b", t) and table not in {x[1] for x in hits}]   # named, with no plain address beside it
    return out


def mail_readers(w):
    """Names only: the login's name in n8n and the folder or labels a step reads. No key, no filter text, no mail."""
    return [{"step": n.get("name"), "login_name": sorted(str(plain(c.get("name"))) for c in (n.get("credentials") or {}).values()),
             "folder": plain(p.get("mailbox")), "labels": plain((p.get("filters") or {}).get("labelIds"))}
            for n in running_nodes(w) for p in [n.get("parameters") or {}]
            if not n.get("disabled") and ((n.get("type") or "").endswith((".emailReadImap", ".gmailTrigger"))
                                          or (n.get("type") or "").endswith(".gmail") and p.get("operation") in ("get", "getAll"))]   # with no operation, a Gmail step sends


def our_from(w):
    """Our own addresses, and only ours, that a running step puts in a letter's From line."""
    return sorted({m.lower() for m in OUR_FROM.findall(text_of(running_nodes(w)).replace('\\"', '"'))})


def schedule(w):
    return {"triggers": [{"step": n.get("name"), "off": bool(n.get("disabled")), "rule": (n.get("parameters") or {}).get("rule")}
                         for n in running_nodes(w) if (n.get("type") or "").endswith(("scheduleTrigger", ".cron"))],
            "time_zone": (w.get("settings") or {}).get("timezone") or "the pod's default"}


def when(t):
    try: return datetime.fromisoformat(str(t).replace("Z", "+00:00"))
    except ValueError: return None


def mail_steps(w):
    """Names of the request steps that hand a letter to the mail service."""
    v = w.get("activeVersion") if isinstance(w.get("activeVersion"), dict) else {}
    return sorted({n.get("name") for n in (w.get("nodes") or []) + (v.get("nodes") or [])
                   if (n.get("type") or "").endswith(".httpRequest") and re.search(r"/api/send\b|api\.resend\.com/emails\b", str((n.get("parameters") or {}).get("url")))
                   and (n.get("parameters") or {}).get("method") == "POST"})


def letters_of(step, passes):
    """Letters the mail service took: answers that carry its id. A step that stopped, or an answer with no id, may still have sent."""
    answers = [i.get("json") or {} for r in passes for o in ((r.get("data") or {}).get("main") or []) for i in o or []]
    taken = sum(1 for a in answers if a.get("id") or (isinstance(a.get("body"), dict) and a["body"].get("id")))
    result = passes[-1].get("executionStatus") or ("error" if passes[-1].get("error") else "success")
    sure = result == "success" and taken == len(answers)
    return {"step": step, "letters": taken if sure else None, "at_least": taken, "result": result}


def mail_runs(pod, w, since):
    """Counts and times only. A run's data is looked at for which mail steps ran and how many letters each handed over, then dropped.
    letters_sent is a number only when nothing could be missing from it. Otherwise it's null and the reasons stand beside it."""
    steps, start = mail_steps(w), when(since)
    out = {"since": since, "mail_steps": steps, "keeps_finished_runs": (w.get("settings") or {}).get("saveDataSuccessExecution") or "the pod's default",
           "runs": 0, "run_times": [], "runs_that_reached_a_mail_step": [], "runs_without_readable_data": 0, "error": None}
    cursor, oldest, covered, finished = None, None, False, False
    for _ in range(200):
        page, why = pod.get("/executions", workflowId=w["id"], limit=20, includeData="true", **({"cursor": cursor} if cursor else {}))
        if why: out["error"] = why; break
        for e in page.get("data") or []:
            t = when(e.get("startedAt"))
            if t is None: continue
            oldest = e["startedAt"]; finished = finished or e.get("status") == "success"
            if t < start: covered = True; break
            out["runs"] += 1; out["run_times"].append(e["startedAt"])
            data = e.get("data")
            ran = ((data.get("resultData") or {}).get("runData") if isinstance(data, dict) else None)
            if not isinstance(ran, dict) or not ran or e.get("dataTooLargeToDisplay"): out["runs_without_readable_data"] += 1; continue
            hit = [letters_of(s, ran[s]) for s in steps if ran.get(s)]
            if hit: out["runs_that_reached_a_mail_step"].append({"started": e["startedAt"], "steps": hit})
        cursor = page.get("nextCursor")
        if covered or not cursor: break
    out["oldest_run_looked_at"] = oldest
    # Without an older run on record, runs before the oldest one may have been cleared away.
    out["history_reaches_back_to_the_start"] = covered
    hits = [h for x in out["runs_that_reached_a_mail_step"] for h in x["steps"]]
    out["letters_sent_at_least"] = sum(h["at_least"] for h in hits)
    out["not_sure_because"] = [why for why, bad in (
        ("a page of runs couldn't be read", out["error"]), ("the history doesn't reach back to the start", not covered),
        ("no finished run is on record, so they may not be kept", not finished or out["keeps_finished_runs"] == "none"),
        ("a run's data couldn't be read", out["runs_without_readable_data"]), ("no step that mails was found", not steps),
        ("a mail step stopped or gave no id, so letters may have gone", any(h["letters"] is None for h in hits))) if bad]
    out["letters_sent"] = None if out["not_sure_because"] else out["letters_sent_at_least"]
    return out


def listed_ids(paths):
    """{id: [list names]} from the two lists of workflows that have to stay off."""
    ids = {}
    for p in paths:
        for line in Path(p).read_text().splitlines():
            if line.strip() and not line.lstrip().startswith("#"): ids.setdefault(line.split()[0], []).append(Path(p).stem)
    return ids


def main():
    pod = Pod(os.environ["N8N_URL"], os.environ["N8N_API_KEY"])
    cache = {}

    def wf(i):
        if i not in cache: cache[i] = pod.get(f"/workflows/{i}", excludePinnedData="true")
        return cache[i]

    def safe(answer, *a):
        """One answer that can't be read never costs the others. The report gets the error's kind and the run fails."""
        try: return answer(*a)
        except Exception as e:
            pod.failed += 1
            return {"id": a[0] if isinstance(a[0], str) else None, "found": None, "error": type(e).__name__}

    def basic(i): return safe(read_one, i)

    def read_one(i):
        w, why = wf(i)
        if why: return {"id": i, "found": False if why == "http_404" else None, "error": None if why == "http_404" else why}
        runs, rwhy = pod.get("/executions", workflowId=i, limit=1, includeData="false")
        last = ((runs or {}).get("data") or [None])[0]
        return {"id": i, "found": True, "name": w.get("name"), "on": w.get("active"), "archived": bool(w.get("isArchived")),
                "last_changed": w.get("updatedAt"),
                "last_run": {"started": last.get("startedAt"), "result": last.get("status")} if last else (rwhy or "none on record")}

    def hosts(i):
        w, _ = wf(i)
        return [h for h in AI_HOSTS if w and h in text_of(running_nodes(w))]

    def has(i, needle, step=None):
        w, why = wf(i)
        return why or needle in text_of([n for n in running_nodes(w) if step is None or n.get("name") == step])

    listed, cursor, list_error = [], None, None
    while True:
        page, list_error = pod.get("/workflows", limit=250, excludePinnedData="true", **({"cursor": cursor} if cursor else {}))
        if list_error: break
        listed += page.get("data") or []
        cursor = page.get("nextCursor")
        if not cursor: break
    on = [w["id"] for w in listed if w.get("active")]

    four = [dict(basic(i), schedule=schedule(wf(i)[0]) if wf(i)[0] else None) for i in FOUR]
    four[0].update(holds_automation_build=has(FOUR[0], "automation_build", "Build Upsell Rows"), holds_pay_link=has(FOUR[0], "https://buy."))
    four[1].update(holds_automation_build=has(FOUR[1], "automation_build"), holds_pay_link=has(FOUR[1], "https://buy."))
    letters = wf(LETTERS)[0]
    stay_off = [dict(basic(i), lists=names) for i, names in sorted(listed_ids(os.environ["N8N_LISTS"].split(":")).items())]
    mailers = [dict(basic(i), **(safe(lambda k: mail_runs(pod, wf(k)[0], MAILERS_SINCE), i) if wf(i)[0] else {})) for i in MAILERS]
    # The running copy of one that's on, the saved copy of one that's off.
    copies = [(w, (wf(w["id"])[0] or w) if w.get("active") else dict(w, activeVersion=None)) for w in listed if not w.get("isArchived")]

    def each(answer, only_on=False):
        rows = [({"id": w["id"], "name": w.get("name"), "on": w.get("active")}, safe(answer, c)) for w, c in copies if w.get("active") or not only_on]
        return [dict(row, found=got) for row, got in rows if got]

    by_path = []
    for p in PATHS:
        # Saved nodes for one that's off, the running ones for one that's on.
        hits = [w["id"] for w in listed if not w.get("isArchived") and any(
            (n.get("type") or "").endswith(".webhook") and (n.get("parameters") or {}).get("path") == p
            for n in running_nodes((wf(w["id"])[0] or w) if w.get("active") else w))]
        by_path.append({"path": p, "held_by": [basic(i) for i in hits] or (list_error or "no workflow")})
    report = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "run_id": os.environ.get("GITHUB_RUN_ID", "local"),
        "read_only": True, "list_error": list_error, "workflows_listed": len(listed), "workflows_on": len(on),
        "WORKFLOWS-THAT-HAVE-TO-STAY-OFF": stay_off,
        "MAIL-SINCE-THE-DEC-23-ORDER": mailers,
        "OJ-N8N-FOUR-WORKFLOWS-READ": {"by_id": four, "by_name": [
            {"name": n, "found": [basic(w["id"]) for w in listed if w.get("name") == n] or (list_error or "not found")} for n in NAMES]},
        "OJ-CALL-WORDS-LIVE-READ": {"by_id": [dict(basic(i), ai_services_called=hosts(i)) for i in CALL_WORDS],
            "every_workflow_on_that_calls_an_ai_service": [{"id": i, "name": wf(i)[0].get("name"), "services": hosts(i)} for i in on if hosts(i)],
            "not_answered": "whether a name's Worker is deployed: n8n can't show that"},
        "OJ-FOLLOWUP-EMAIL-READ": {"letters": dict(basic(LETTERS), old_fee_or_money_back_lines=(old_lines(running_nodes(letters)) or "none") if letters else "not read"),
            "quote_and_prepay": [basic(i) for i in QUOTES], "not_answered": "read 2, the playbook copy on fleet-server"},
        "OJ-PR7666-POD-READBACK": {"webhooks": by_path, "not_answered": "which receiver version is live: that's Cloudflare's to show"},
        "OJ-EMPTY-COLUMNS-READ-WHERE-THE-ROWS-GO": {"workflows_that_name_the_tables": each(table_steps) or list_error or "none"},
        "OJ-SENDING-MAILBOX": {"workflows_on_that_read_mail": each(mail_readers, True) or list_error or "none",
            "workflows_on_with_our_address_in_from": each(our_from, True) or list_error or "none",
            "not_answered": "which account the campaign script's own Gmail login belongs to: that key isn't in n8n"},
    }
    report["reads"] = {"worked": pod.ok, "failed": pod.failed}
    out = Path(os.environ["N8N_READ_REPORT"]); out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(only_ours(report), indent=2, ensure_ascii=False) + "\n")
    print(f"N8N READ: worked={pod.ok} failed={pod.failed}")
    return 1 if list_error or pod.failed > sum(1 for v in cache.values() if v[1] == "http_404") else 0


if __name__ == "__main__":
    try: sys.exit(main())
    except Exception as e:   # no traceback: this log is public, and a value in one could be a person's
        print(f"N8N READ: stopped on {type(e).__name__}"); sys.exit(1)
