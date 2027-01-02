"""Offline checks for scripts/oj-agreement-worker-settings.py: values never kept, types guarded."""
import importlib.util
import io
import json
import os
from pathlib import Path

SPEC = importlib.util.spec_from_file_location("s", Path(__file__).resolve().parents[1] / "scripts" / "oj-agreement-worker-settings.py")
s = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(s)

ANSWERS = {
    "/settings": {"bindings": [{"name": "OJ_SUPABASE_URL", "type": "secret_text"},
                               {"name": "MODE", "type": "plain_text", "text": "a-value-never-kept"}]},
    "/secrets": [{"name": "OJ_SUPABASE_URL", "type": "secret_text"}],
    "/subdomain": {"enabled": True},
    "/domains?service=opsjuice-ops-msa-generator": [],
    "/deployments": {"deployments": [{"versions": [{"version_id": "v-1", "percentage": 100}]}]},
}


def opener(answers):
    def _open(req, timeout=0):
        url = req.full_url
        path = url[len(s.BASE):] if url.startswith(s.BASE) else url[len(s.ROOT):]
        assert req.headers["Authorization"] == "Bearer t"
        return io.BytesIO(json.dumps({"success": True, "result": answers[path]}).encode())
    return _open


def test_snapshot_keeps_names_and_drops_values():
    os.environ["CLOUDFLARE_API_TOKEN"] = "t"
    snap = s.snapshot(opener(ANSWERS))
    assert snap == {"bindings": [["MODE", "plain_text"], ["OJ_SUPABASE_URL", "secret_text"]],
                    "secrets": ["OJ_SUPABASE_URL"], "workers_dev": True, "domains": [], "active_version_id": "v-1"}
    assert "a-value-never-kept" not in json.dumps(snap)


def test_same_compares_names_not_version(tmp_path):
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    snap = {"bindings": [["X", "secret_text"]], "secrets": ["X"], "workers_dev": True, "domains": [], "active_version_id": "v-1"}
    a.write_text(json.dumps(snap))
    b.write_text(json.dumps(dict(snap, active_version_id="v-2")))
    assert s.main(["same", str(a), str(b)]) == 0
    b.write_text(json.dumps(dict(snap, secrets=[])))
    assert s.main(["same", str(a), str(b)]) == 1


def test_snapshot_refuses_a_binding_deploy_would_drop(tmp_path, monkeypatch):
    os.environ["CLOUDFLARE_API_TOKEN"] = "t"
    monkeypatch.setattr(s, "OPENER", opener(dict(ANSWERS, **{"/settings": {"bindings": [{"name": "KV", "type": "kv_namespace"}]}})))
    assert s.main(["snapshot", str(tmp_path / "x.json")]) == 1
    monkeypatch.setattr(s, "OPENER", opener(ANSWERS))
    assert s.main(["snapshot", str(tmp_path / "x.json")]) == 0


def test_a_refused_read_stops_without_the_body(monkeypatch):
    import urllib.error
    os.environ["CLOUDFLARE_API_TOKEN"] = "t"
    def refuse(req, timeout=0):
        raise urllib.error.HTTPError(req.full_url, 403, "no", {}, io.BytesIO(b"secret body"))
    monkeypatch.setattr(s, "OPENER", refuse)
    try:
        s.main(["check"])
    except SystemExit as e:
        assert str(e) == "read /settings: HTTP 403"
    else:
        raise AssertionError("check passed on a refused read")


def test_reach_counts_other_workers_without_names(tmp_path, monkeypatch, capsys):
    os.environ["CLOUDFLARE_API_TOKEN"] = "t"
    wide = dict(ANSWERS, **{"/scripts": [{"id": "opsjuice-ops-msa-generator"}, {"id": "other-worker"}],
                           "/scripts/other-worker/settings": {"bindings": []}})
    def _open(req, timeout=0):
        url = req.full_url
        path = url[len(s.BASE):] if url.startswith(s.BASE) else url[len(s.ROOT):]
        return io.BytesIO(json.dumps({"success": True, "result": wide[path]}).encode())
    monkeypatch.setattr(s, "OPENER", _open)
    out = tmp_path / "reach.json"
    assert s.main(["check", str(out)]) == 0
    assert json.loads(out.read_text()) == {"listed": 2, "reads_other": True}
    assert "other-worker" not in capsys.readouterr().out + out.read_text()
