#!/usr/bin/env python3
"""Put one checked change into one live n8n workflow, and nothing else.

  n8n-change.py run CHANGE.json OLD.json NEW.json REPORT.json --lists A.txt B.txt --backup-dir DIR

CHANGE.json names the workflow id, the step, the change id and the two starfire-core commits.
OLD.json and NEW.json are starfire-core's saved copies of the workflow before and after the
change. The run, in order:

  lists     the workflow is on neither stay-off list, and both lists can be read
  read      GET the live workflow
  compare   the live steps, connections and settings are the old copy's, and the step's code is
            the old code; if the step already has the new code, report "already_live" and stop
  scan      the live workflow holds nothing shaped like a key or token and no outside person's
            email, phone or card number; a hit stops the run and names only the step
  backup    store the whole live workflow in starfire-core (private) and read that copy back
  save      PUT the live workflow with only the step's code changed
  readback  GET it again, whatever the save answered: new code, everything else as before, on or
            off as before. n8n saves first and publishes after, so a refused save can still have
            changed the saved copy, and the version that runs (activeVersion) can be an older one.
            Both have to hold the new code. A refused save that changed nothing stops here
  restore   only when the read-back is wrong or can't be done: PUT the stored copy back once,
            read it back, and fail

It never calls n8n's activate or deactivate address. It prints only step names, HTTP codes and
true or false, never a key and never anything n8n sends back, because the repo it runs in is
public. Environment: N8N_URL, N8N_API_KEY. The scan uses starfire-core's own detectors,
scripts/n8n_secret_redact.py and scripts/own_addresses.py, from the --core checkout.
"""
import argparse
import hashlib
import http.client
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

OPENER = urllib.request.urlopen
SENT = ("name", "nodes", "connections", "settings", "staticData")
IGNORED_IN_COMPARE = {"position"}  # layout only; a moved box on the canvas is not a code change


class Stop(Exception):
    """A planned stop: nothing more is tried. `step` names where it happened."""

    def __init__(self, step, why):
        super().__init__(why)
        self.step = step


def _call(method, wf_id, body=None, opener=None):
    url = os.environ["N8N_URL"].rstrip("/") + f"/api/v1/workflows/{wf_id}"
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method, headers={
        "X-N8N-API-KEY": os.environ["N8N_API_KEY"], "Content-Type": "application/json",
        "Accept": "application/json", "User-Agent": "starfire-watch-n8n-change"})
    try:
        with (opener or OPENER)(req, timeout=60) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, None
    except (OSError, http.client.HTTPException, ValueError):  # no answer, a cut one, or one that isn't JSON
        return 0, None


def ids_in(path):
    """First word of every line that is not empty or a comment. Raises when the list can't be read."""
    out = set()
    for line in pathlib.Path(path).read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            out.add(line.split()[0])
    return out


def node_map(wf):
    return {n.get("name"): n for n in wf.get("nodes") or []}


def comparable(node, drop=()):
    return {k: v for k, v in node.items() if k not in IGNORED_IN_COMPARE and k not in drop}


def code_of(node):
    return (node.get("parameters") or {}).get("jsCode")


def differing_steps(live, ref, step):
    """Step names that differ from the reference, the target step compared without its code."""
    a, b = node_map(live), node_map(ref)
    out = sorted(n for n in set(a) ^ set(b) if n is not None)
    for name in set(a) & set(b):
        drop = ("parameters",) if name == step else ()
        if comparable(a[name], drop) != comparable(b[name], drop):
            out.append(name)
        elif name == step:
            pa = {k: v for k, v in (a[name].get("parameters") or {}).items() if k != "jsCode"}
            pb = {k: v for k, v in (b[name].get("parameters") or {}).items() if k != "jsCode"}
            if pa != pb:
                out.append(name)
    return sorted(set(out))


def running(wf):
    """The version n8n runs, which can be older than the saved one. None when n8n doesn't show it."""
    v = wf.get("activeVersion")
    return v if isinstance(v, dict) and v.get("nodes") else None


def step_and_others(after, before, step, new_code):
    na, nb = node_map(after), node_map(before)
    others = set(na) == set(nb) and all(na[n] == nb[n] for n in nb if n != step)
    if step in na and step in nb:
        pa = dict(na[step]); pb = dict(nb[step])
        pa["parameters"] = {k: v for k, v in (pa.get("parameters") or {}).items() if k != "jsCode"}
        pb["parameters"] = {k: v for k, v in (pb.get("parameters") or {}).items() if k != "jsCode"}
        others = others and pa == pb
    return {"step_has_new_code": step in na and code_of(na[step]) == new_code, "other_steps_unchanged": others,
            "connections_unchanged": after.get("connections") == before.get("connections")}


def same_shape(after, before, step, new_code):
    """The read-back: the step has the new code, and every other part is as it was before, in the
    saved copy and, for a workflow that is on, in the version that runs."""
    checks = step_and_others(after, before, step, new_code)
    ra, rb = running(after), running(before)
    checks["running_version_right"] = not before.get("active") or bool(
        ra and rb and all(step_and_others(ra, rb, step, new_code).values()))
    checks["settings_unchanged"] = after.get("settings") == before.get("settings")
    checks["on_or_off_unchanged"] = bool(after.get("active")) == bool(before.get("active"))
    return checks


# the same phone shape scripts/llm-router.py redacts before a prompt leaves the process
PHONE_RE = re.compile(r"(?<!\w)(?:\+\d{1,3}[\s.-]?)?(?:\(\d{3}\)|\d{3})[\s.-]\d{3}[\s.-]\d{4}(?!\w)")
EMAIL_RE = re.compile(r"[\w.%+-]+@[\w.-]+\.[A-Za-z]{2,}")
UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
CARD_RE = re.compile(r"(?<!\d)\d(?:[ -]?\d){12,18}(?!\d)")


def luhn(digits):
    total, odd = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if odd:
            d = d * 2 - 9 if d > 4 else d * 2
        total, odd = total + d, not odd
    return total % 10 == 0


def make_scan(core):
    """A scan built from starfire-core's own detectors. Returns a function: text -> True on a hit."""
    sys.path.insert(0, str(pathlib.Path(core) / "scripts"))
    import n8n_secret_redact
    import own_addresses
    addresses, domains = own_addresses.load(str(pathlib.Path(core) / "config" / "own-addresses.json"))

    def hit(text):
        if n8n_secret_redact.collect_secrets(text):
            return True
        if any(not (own_addresses.is_ours(e, addresses, domains) or own_addresses.is_never_a_real_person(e))
               for e in EMAIL_RE.findall(text)):
            return True
        if PHONE_RE.search(text):
            return True
        bare = UUID_RE.sub(" ", text)
        return any(luhn(re.sub(r"\D", "", m)) for m in CARD_RE.findall(bare))
    return hit


def steps_with_findings(wf, hit):
    """Names only: each step whose text the scan hits, and "workflow settings" for the rest of it."""
    names = sorted(str(n.get("name")) for n in wf.get("nodes") or [] if hit(json.dumps(n)))
    rest = {k: v for k, v in wf.items() if k != "nodes"}
    if hit(json.dumps(rest)):
        names.append("workflow settings")
    return names


def git_store(backup_dir, rel, data):
    """Commit the copy to starfire-core main and read it back from origin. True when it matches."""
    root = pathlib.Path(backup_dir)
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_bytes(data)
    q = dict(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=root)
    run = lambda *a: subprocess.run(list(a), **q).returncode == 0
    if not (run("git", "add", rel) and run("git", "commit", "-q", "-m", f"n8n change: stored copy before the change, {rel}")
            and run("bash", "scripts/push-to-main.sh") and run("git", "fetch", "-q", "origin", "main")):
        return False
    got = subprocess.run(["git", "show", f"origin/main:{rel}"], cwd=root, capture_output=True)
    return got.returncode == 0 and hashlib.sha256(got.stdout).hexdigest() == hashlib.sha256(data).hexdigest()


def run(change, old, new, lists, store, scan, opener=None, run_id="local"):
    wf_id, step = change["workflow_id"], change["step"]
    rep = {"change": change["id"], "workflow_id": wf_id, "step": step,
           "old_commit": change["old_commit"], "new_commit": change["new_commit"],
           "result": None, "failed_step": None, "checks": {}, "differing_steps": [],
           "active_before": None, "active_after": None, "backup": None, "restored": None,
           "steps_with_findings": [], "not_compared": sorted(IGNORED_IN_COMPARE)}
    c = rep["checks"]
    old_code, new_code = code_of(node_map(old).get(step, {})), code_of(node_map(new).get(step, {}))
    try:
        # the saved copies differ in this one step's code and nowhere else
        c["copies_differ_only_in_step_code"] = (
            old_code is not None and new_code is not None and old_code != new_code
            and differing_steps(new, old, step) == []
            and old.get("connections") == new.get("connections") and old.get("settings") == new.get("settings"))
        if not c["copies_differ_only_in_step_code"]:
            raise Stop("compare", "the saved copies differ in more than the step's code")

        try:
            listed = set().union(*(ids_in(p) for p in lists))
        except OSError:
            c["lists_read"] = False
            raise Stop("lists", "a stay-off list can't be read")
        c["lists_read"] = True
        c["not_on_a_stay_off_list"] = wf_id not in listed
        if not c["not_on_a_stay_off_list"]:
            raise Stop("lists", "the workflow is on a stay-off list")

        code, live = _call("GET", wf_id, opener=opener)
        c["live_read"] = code == 200 and isinstance(live, dict)
        if not c["live_read"]:
            raise Stop("read", f"read the workflow: HTTP {code}")
        rep["active_before"] = bool(live.get("active"))

        rep["differing_steps"] = differing_steps(live, old, step)
        c["steps_match_old_copy"] = rep["differing_steps"] == []
        c["connections_match_old_copy"] = live.get("connections") == old.get("connections")
        c["settings_match_old_copy"] = live.get("settings") == old.get("settings")
        c["name_matches_old_copy"] = live.get("name") == old.get("name")
        live_code = code_of(node_map(live).get(step, {}))
        c["step_has_old_code"] = live_code == old_code
        c["live_step_had_new_code"] = live_code == new_code
        # n8n runs activeVersion, not the saved steps: it has to be the same version, or nothing is saved
        runs = running(live)
        c["running_version_is_the_saved_one"] = not live.get("active") or bool(
            runs and differing_steps(runs, old, step) == [] and runs.get("connections") == old.get("connections")
            and code_of(node_map(runs).get(step, {})) == live_code)
        shape_ok = all(c[k] for k in ("steps_match_old_copy", "connections_match_old_copy",
                                      "settings_match_old_copy", "name_matches_old_copy",
                                      "running_version_is_the_saved_one"))
        if shape_ok and c["live_step_had_new_code"]:
            rep["result"] = "already_live"
            return rep
        if not (shape_ok and c["step_has_old_code"]):
            raise Stop("compare", "the live workflow differs from what the change was written against")

        rep["steps_with_findings"] = steps_with_findings(live, scan)
        c["scan_found_nothing"] = rep["steps_with_findings"] == []
        if not c["scan_found_nothing"]:
            raise Stop("scan", "a step holds something shaped like a key or an outside person's details")

        rel = f"STATE/n8n-backups/{change['id']}-{wf_id}-{run_id}.json"
        backup = json.dumps(live, sort_keys=True, indent=1).encode()
        c["backup_stored_and_read_back"] = bool(store(rel, backup))
        if not c["backup_stored_and_read_back"]:
            raise Stop("backup", "the stored copy can't be stored or read back")
        rep["backup"] = rel

        body = {k: live[k] for k in SENT if k in live}
        body = json.loads(json.dumps(body))
        node_map(body)[step]["parameters"]["jsCode"] = new_code
        code, _ = _call("PUT", wf_id, body, opener=opener)
        c["save_accepted"] = code == 200

        got, after = _call("GET", wf_id, opener=opener)
        read = got == 200 and isinstance(after, dict)
        if not c["save_accepted"] and read and all(same_shape(after, live, step, old_code).values()):
            rep["active_after"] = bool(after.get("active"))
            raise Stop("save", f"n8n refused the save: HTTP {code}, and the read-back shows nothing changed")
        rb = same_shape(after, live, step, new_code) if read else {"read": False}
        rep["active_after"] = None if "read" in rb else bool(after.get("active"))
        c.update({f"readback_{k}": v for k, v in rb.items()})
        if "read" not in rb and all(rb.values()):
            rep["result"] = "done"
            return rep

        # the read-back is wrong or missing: put the stored copy back once, then fail
        old_body = {k: live[k] for k in SENT if k in live}
        code, _ = _call("PUT", wf_id, old_body, opener=opener)
        code2, back = _call("GET", wf_id, opener=opener) if code == 200 else (0, None)
        rep["restored"] = bool(code2 == 200 and isinstance(back, dict)
                               and all(same_shape(back, live, step, old_code).values()))
        if isinstance(back, dict):
            rep["active_after"] = bool(back.get("active"))
        raise Stop("readback", "the read-back was wrong; the stored copy was put back" if rep["restored"]
                   else "the read-back was wrong and putting the stored copy back did not read back")
    except Stop as s:
        rep["result"] = "stopped" if s.step in ("lists", "compare", "read", "scan", "backup", "save") else "failed"
        rep["failed_step"] = s.step
        rep["why"] = str(s)
        return rep


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run"])
    ap.add_argument("change"); ap.add_argument("old"); ap.add_argument("new"); ap.add_argument("report")
    ap.add_argument("--lists", nargs=2, required=True)
    ap.add_argument("--backup-dir", required=True)
    ap.add_argument("--core", required=True)
    a = ap.parse_args(argv)
    load = lambda p: json.loads(pathlib.Path(p).read_text())
    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    rid = os.environ.get("GITHUB_RUN_ID", "local")
    rep = run(load(a.change), load(a.old), load(a.new), a.lists,
              lambda rel, data: git_store(a.backup_dir, rel, data), make_scan(a.core), run_id=rid)
    rep.update(run_id=rid, started_utc=started, ended_utc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    pathlib.Path(a.report).parent.mkdir(parents=True, exist_ok=True)
    pathlib.Path(a.report).write_text(json.dumps(rep, indent=2, sort_keys=True) + "\n")
    print(f"result={rep['result']} failed_step={rep['failed_step']} "
          f"active_before={rep['active_before']} active_after={rep['active_after']} restored={rep['restored']}")
    for k, v in sorted(rep["checks"].items()):
        print(f"  {k}: {v}")
    return 0 if rep["result"] in ("done", "already_live") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
