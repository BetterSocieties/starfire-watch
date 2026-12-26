"""Offline checks for scripts/oj-renderer-worker.py: values never kept, live module hashed, types guarded."""
import importlib.util
import io
import json
import os
import subprocess
from pathlib import Path

SPEC = importlib.util.spec_from_file_location("r", Path(__file__).resolve().parents[1] / "scripts" / "oj-renderer-worker.py")
r = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(r)

ANSWERS = {
    "/settings": {"bindings": [{"name": "OJ_DB", "type": "d1", "id": "db-id"},
                               {"name": "MODE", "type": "plain_text", "text": "a-value-never-kept"}]},
    "/secrets": [{"name": "OJ_SUPABASE_SERVICE_KEY", "type": "secret_text"}],
    "/subdomain": {"enabled": True},
    "/domains?service=oj-report-renderer": [],
    "/deployments": {"deployments": [{"versions": [{"version_id": "v-1", "percentage": 100}]}]},
}
MODULE_SRC = b"var worker_default = { async fetch() { return new Response('x'); } };\nexport { worker_default as default };\n"


class Resp(io.BytesIO):
    def __init__(self, data, ctype="application/json"):
        super().__init__(data)
        self.headers = {"Content-Type": ctype}


def opener(answers, script=None):
    def _open(req, timeout=0):
        assert req.headers["Authorization"] == "Bearer t"
        url = req.full_url
        if url == r.BASE and script is not None:
            return Resp(*script)
        path = url[len(r.BASE):] if url.startswith(r.BASE) else url[len(r.ROOT):]
        return Resp(json.dumps({"success": True, "result": answers[path]}).encode())
    return _open


def multipart(modules):
    b = "----cfboundary"
    out = b""
    for name, data in modules:
        out += (f"--{b}\r\nContent-Disposition: form-data; name=\"{name}\"; filename=\"{name}\"\r\n"
                "Content-Type: application/javascript+module\r\n\r\n").encode() + data + b"\r\n"
    return out + f"--{b}--\r\n".encode(), f"multipart/form-data; boundary={b}"


def git_blob(data, tmp_path):
    p = tmp_path / "m.js"
    p.write_bytes(data)
    return subprocess.run(["git", "hash-object", str(p)], capture_output=True, text=True, check=True).stdout.strip()


def test_live_hashes_the_module_like_git(tmp_path):
    os.environ["CLOUDFLARE_API_TOKEN"] = "t"
    got = r.live(opener(ANSWERS, multipart([("worker.js", MODULE_SRC)])))
    assert got == {"blob": git_blob(MODULE_SRC, tmp_path), "bytes": len(MODULE_SRC)}
    raw = r.live(opener(ANSWERS, (MODULE_SRC, "application/javascript")))
    assert raw["blob"] == got["blob"]


def test_live_refuses_when_the_module_is_missing():
    os.environ["CLOUDFLARE_API_TOKEN"] = "t"
    try:
        r.live(opener(ANSWERS, multipart([("other.js", MODULE_SRC)])))
    except SystemExit as e:
        assert str(e) == "read script: worker.js not found once"
    else:
        raise AssertionError("live passed without worker.js")


def test_snapshot_keeps_names_and_drops_values():
    os.environ["CLOUDFLARE_API_TOKEN"] = "t"
    snap = r.snapshot(opener(ANSWERS))
    assert snap == {"bindings": [["MODE", "plain_text"], ["OJ_DB", "d1", "db-id"]], "secrets": ["OJ_SUPABASE_SERVICE_KEY"],
                    "workers_dev": True, "domains": [], "active_version_id": "v-1"}
    assert "a-value-never-kept" not in json.dumps(snap)


def test_database_id_must_match_wrangler_toml_and_stay_the_same(tmp_path, capsys):
    toml = tmp_path / "wrangler.toml"
    toml.write_text('name = "w"\n[[d1_databases]]\nbinding = "OJ_DB"\ndatabase_name = "oj-core"\ndatabase_id = "db-id"\n')
    snap = {"bindings": [["MODE", "plain_text"], ["OJ_DB", "d1", "db-id"]], "secrets": [], "workers_dev": True,
            "domains": [], "active_version_id": "v-1"}
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text(json.dumps(snap))
    assert r.main(["db", str(a), str(toml)]) == 0
    # same name and type, another database: the deploy must not start, and "same" must catch it after one
    b.write_text(json.dumps(dict(snap, bindings=[["MODE", "plain_text"], ["OJ_DB", "d1", "other-db"]])))
    assert r.main(["db", str(b), str(toml)]) == 1
    assert r.main(["same", str(a), str(b)]) == 1
    # a live Worker without the binding, or a binding wrangler.toml doesn't name, also stops it
    b.write_text(json.dumps(dict(snap, bindings=[["MODE", "plain_text"]])))
    assert r.main(["db", str(b), str(toml)]) == 1
    b.write_text(json.dumps(dict(snap, bindings=[["OJ_DB", "d1", "db-id"], ["X_DB", "d1", "x"]])))
    assert r.main(["db", str(b), str(toml)]) == 1
    out = capsys.readouterr().out
    assert "other-db" not in out and "OJ_DB" in out


def test_same_compares_names_not_version(tmp_path):
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    snap = {"bindings": [["OJ_DB", "d1", "db-id"]], "secrets": ["X"], "workers_dev": True, "domains": [], "active_version_id": "v-1"}
    a.write_text(json.dumps(snap))
    b.write_text(json.dumps(dict(snap, active_version_id="v-2")))
    assert r.main(["same", str(a), str(b)]) == 0
    b.write_text(json.dumps(dict(snap, bindings=[])))
    assert r.main(["same", str(a), str(b)]) == 1


def test_snapshot_refuses_a_binding_deploy_would_drop(tmp_path, monkeypatch):
    os.environ["CLOUDFLARE_API_TOKEN"] = "t"
    monkeypatch.setattr(r, "OPENER", opener(dict(ANSWERS, **{"/settings": {"bindings": [{"name": "KV", "type": "kv_namespace"}]}})))
    assert r.main(["snapshot", str(tmp_path / "x.json")]) == 1
    monkeypatch.setattr(r, "OPENER", opener(ANSWERS))
    assert r.main(["snapshot", str(tmp_path / "x.json")]) == 0


def test_a_refused_read_stops_without_the_body(monkeypatch):
    import urllib.error
    os.environ["CLOUDFLARE_API_TOKEN"] = "t"
    def refuse(req, timeout=0):
        raise urllib.error.HTTPError(req.full_url, 403, "no", {}, io.BytesIO(b"secret body"))
    monkeypatch.setattr(r, "OPENER", refuse)
    for cmd in (["check"], ["live", "/dev/null"]):
        try:
            r.main(cmd)
        except SystemExit as e:
            assert "HTTP 403" in str(e) and "secret body" not in str(e)
        else:
            raise AssertionError("passed on a refused read")


def test_reach_counts_other_workers_without_names(tmp_path, monkeypatch, capsys):
    os.environ["CLOUDFLARE_API_TOKEN"] = "t"
    wide = dict(ANSWERS, **{"/scripts": [{"id": "oj-report-renderer"}, {"id": "other-worker"}],
                           "/scripts/other-worker/settings": {"bindings": []}})
    monkeypatch.setattr(r, "OPENER", opener(wide))
    out = tmp_path / "reach.json"
    assert r.main(["check", str(out)]) == 0
    assert json.loads(out.read_text()) == {"listed": 2, "reads_other": True}
    assert "other-worker" not in capsys.readouterr().out + out.read_text()
