#!/usr/bin/env python3
"""Read-only Cloudflare reads for the OJ agreement Worker deploy job.

Names only, never values: the settings endpoint returns plain-text binding values, and this
script drops them before anything is written or printed. It never prints the token.

  check [REACH.json]       the token can read this Worker's settings (exit 0) or not (exit 1); also
                           records, as counts only, whether it lists or reads any other Worker
  snapshot OUT.json        binding names and types, secret names, workers.dev on or off, custom
                           domain names and the active version id; prints only counts and a hash of the names
  same BEFORE.json AFTER.json   exit 0 when names, types, secrets, workers.dev and domains match

Environment: CLOUDFLARE_API_TOKEN. The account and Worker are fixed below on purpose.
"""
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request

ACCOUNT = "87f2dc2c8ff70d0d68099a12e06a5894"
SCRIPT = "opsjuice-ops-msa-generator"
ROOT = f"https://api.cloudflare.com/client/v4/accounts/{ACCOUNT}/workers"
BASE = f"{ROOT}/scripts/{SCRIPT}"
# Types `wrangler deploy --keep-vars` keeps when wrangler.toml does not list them.
KEPT_TYPES = {"secret_text", "plain_text", "json"}
OPENER = urllib.request.urlopen


def get(path, opener=None, base=None):
    opener = opener or OPENER
    req = urllib.request.Request((base or BASE) + path, headers={"Authorization": "Bearer " + os.environ["CLOUDFLARE_API_TOKEN"]})
    try:
        with opener(req, timeout=30) as r:
            body = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise SystemExit(f"read {path or '/'}: HTTP {e.code}")
    except (urllib.error.URLError, ValueError, TimeoutError):
        raise SystemExit(f"read {path or '/'}: no answer")
    if not body.get("success"):
        raise SystemExit(f"read {path or '/'}: not successful")
    return body.get("result")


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
    if len(argv) == 2 and argv[0] == "snapshot":
        s = snapshot()
        with open(argv[1], "w") as f:
            json.dump(s, f, sort_keys=True)
        dropped = [t for _, t in s["bindings"] if t not in KEPT_TYPES]
        print(f"bindings={len(s['bindings'])} secrets={len(s['secrets'])} workers_dev={s['workers_dev']} domains={len(s['domains'])} names_hash={names_hash(s)}")
        if dropped:
            print("a binding type the deploy would drop is present")
            return 1
        return 0
    if len(argv) == 3 and argv[0] == "same":
        a, b = (json.load(open(p)) for p in argv[1:])
        same = all(a[k] == b[k] for k in ("bindings", "secrets", "workers_dev", "domains"))
        print("settings unchanged: " + ("yes" if same else "no"))
        return 0 if same else 1
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
