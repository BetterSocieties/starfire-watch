#!/usr/bin/env python3
"""Cloudflare reads for the OJ report renderer deploy job (Worker oj-report-renderer).

Names and hashes only, never values: the settings endpoint returns plain-text binding values and
this script drops them before anything is written or printed. It never prints the token, and it
never prints the live script, only its git blob hash and length.

  check [REACH.json]       the token can read this Worker's settings (exit 0) or not (exit 1); also
                           records, as counts only, whether it lists or reads any other Worker
  live OUT.json            git blob hash and byte length of the live worker.js module
  snapshot OUT.json        binding names and types, secret names, workers.dev on or off, custom
                           domain names and the active version id; prints counts and a hash of the names
  same BEFORE.json AFTER.json   exit 0 when names, types, secrets, workers.dev and domains match

Environment: CLOUDFLARE_API_TOKEN. The account and Worker are fixed below on purpose.
"""
import email.parser
import email.policy
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request

ACCOUNT = "87f2dc2c8ff70d0d68099a12e06a5894"
SCRIPT = "oj-report-renderer"
MODULE = "worker.js"
ROOT = f"https://api.cloudflare.com/client/v4/accounts/{ACCOUNT}/workers"
BASE = f"{ROOT}/scripts/{SCRIPT}"
# wrangler.toml sets these itself; `wrangler deploy --keep-vars` keeps the rest of these types.
KEPT_TYPES = {"d1", "secret_text", "plain_text", "json"}
OPENER = urllib.request.urlopen


def _read(url, what, opener=None):
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + os.environ["CLOUDFLARE_API_TOKEN"]})
    try:
        with (opener or OPENER)(req, timeout=30) as r:
            return r.read(), r.headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:
        raise SystemExit(f"read {what}: HTTP {e.code}")
    except (urllib.error.URLError, TimeoutError):
        raise SystemExit(f"read {what}: no answer")


def get(path, opener=None, base=None):
    raw, _ = _read((base or BASE) + path, path or "/", opener)
    try:
        body = json.loads(raw.decode())
    except ValueError:
        raise SystemExit(f"read {path or '/'}: no answer")
    if not body.get("success"):
        raise SystemExit(f"read {path or '/'}: not successful")
    return body.get("result")


def blob(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def live(opener=None):
    raw, ctype = _read(BASE, "script", opener)
    if ctype.startswith("multipart/"):
        msg = email.parser.BytesParser(policy=email.policy.HTTP).parsebytes(
            b"Content-Type: " + ctype.encode() + b"\r\n\r\n" + raw)
        parts = [p for p in msg.iter_parts() if p.get_param("name", header="content-disposition") == MODULE]
        if len(parts) != 1:
            raise SystemExit(f"read script: {MODULE} not found once")
        raw = parts[0].get_payload(decode=True)
    return {"blob": blob(raw), "bytes": len(raw)}


def snapshot(opener=None):
    settings = get("/settings", opener) or {}
    bindings = sorted((str(b.get("name")), str(b.get("type"))) for b in settings.get("bindings") or [])
    secrets = sorted(str(s.get("name")) for s in get("/secrets", opener) or [])
    subdomain = get("/subdomain", opener) or {}
    domains = sorted(str(d.get("hostname")) for d in get(f"/domains?service={SCRIPT}", opener, ROOT) or [])
    deployments = (get("/deployments", opener) or {}).get("deployments") or []
    versions = deployments[0].get("versions") if deployments else []
    return {
        "bindings": [list(b) for b in bindings],
        "secrets": secrets,
        "workers_dev": bool(subdomain.get("enabled")),
        "domains": domains,
        "active_version_id": versions[0].get("version_id") if len(versions) == 1 else None,
    }


def reach_of_key(opener=None):
    """Counts only: how many Workers the key lists, and whether it reads one that isn't ours.
    Reads can't prove what the key may change; a key that reads only this Worker is the best sign
    a read can give. No name and no value is kept."""
    opener = opener or OPENER
    try:
        listed = get("/scripts", opener, ROOT) or []
    except SystemExit:
        listed = None
    names = [str(x.get("id")) for x in listed or [] if x.get("id") != SCRIPT]
    reads_other = None
    if names:
        try:
            get(f"/scripts/{names[0]}/settings", opener, ROOT)
            reads_other = True
        except SystemExit:
            reads_other = False
    return {"listed": None if listed is None else len(listed), "reads_other": reads_other}


def names_hash(s):
    key = json.dumps([s["bindings"], s["secrets"], s["workers_dev"], s["domains"]], sort_keys=True)
    return hashlib.sha256(key.encode()).hexdigest()[:12]


def main(argv):
    if len(argv) in (1, 2) and argv[0] == "check":
        get("/settings")
        print("token reads the Worker: yes")
        reach = reach_of_key()
        print(f"listed Workers={reach['listed']} reads another Worker={reach['reads_other']}")
        if len(argv) == 2:
            with open(argv[1], "w") as f:
                json.dump(reach, f, sort_keys=True)
        return 0
    if len(argv) == 2 and argv[0] == "live":
        s = live()
        with open(argv[1], "w") as f:
            json.dump(s, f)
        print(f"live {MODULE}: blob {s['blob']} bytes {s['bytes']}")
        return 0
    if len(argv) == 2 and argv[0] == "snapshot":
        s = snapshot()
        with open(argv[1], "w") as f:
            json.dump(s, f, sort_keys=True)
        print(f"bindings={len(s['bindings'])} secrets={len(s['secrets'])} workers_dev={s['workers_dev']} domains={len(s['domains'])} names_hash={names_hash(s)}")
        if any(t not in KEPT_TYPES for _, t in s["bindings"]):
            print("a binding type the deploy would drop is present")
            return 1
        return 0
    if len(argv) == 3 and argv[0] == "same":
        a, b = (json.load(open(p)) for p in argv[1:])
        diff = [k for k in ("bindings", "secrets", "workers_dev", "domains") if a.get(k) != b.get(k)]
        print("settings match" if not diff else "settings differ: " + ", ".join(diff))
        return 0 if not diff else 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
