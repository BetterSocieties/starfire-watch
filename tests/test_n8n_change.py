"""Offline tests for scripts/n8n-change.py against a stand-in n8n. No network is used."""
import copy
import importlib.util
import io
import json
import os
import pathlib
import urllib.error

import pytest

HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("n8n_change", HERE.parent / "scripts" / "n8n-change.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

FAKE_KEY = "n8n_api_fake_key_9f8e7d6c5b4a3210"
STEP = "Prepare Retainer Result"
OLD_CODE = "const v = 'oj-onboarding-v4';\nreturn [{ json: { v } }];"
NEW_CODE = "return [{ json: {} }];"
CHANGE = {"id": "oj-test", "workflow_id": "WF1", "step": STEP, "old_commit": "a" * 40, "new_commit": "b" * 40}


def wf(code=OLD_CODE, other="x", active=True, position=(0, 0)):
    w = saved(code, other, active, position)
    w["activeVersion"] = published(w) if active else None
    return w


def published(w):
    return copy.deepcopy({"nodes": w["nodes"], "connections": w["connections"]})


def saved(code, other, active, position):
    return {
        "id": "WF1", "name": "OpsJuice Stripe Payment", "active": active,
        "nodes": [
            {"name": "Webhook", "type": "n8n-nodes-base.webhook", "typeVersion": 2, "webhookId": "hook-1",
             "position": list(position), "parameters": {"path": "pay"}},
            {"name": STEP, "type": "n8n-nodes-base.code", "typeVersion": 2, "position": [200, 0],
             "parameters": {"mode": "runOnceForAllItems", "jsCode": code}},
            {"name": "Other", "type": "n8n-nodes-base.code", "typeVersion": 2, "position": [400, 0],
             "parameters": {"jsCode": other}},
        ],
        "connections": {"Webhook": {"main": [[{"node": STEP, "type": "main", "index": 0}]]}},
        "settings": {"executionOrder": "v1", "errorWorkflow": "E1"},
        "staticData": None,
    }


def copy_on_main(code):  # starfire-core's saved copies hold no on or off state and no activeVersion
    return {k: v for k, v in wf(code).items() if k in ("name", "nodes", "connections", "settings")}


OLD, NEW = copy_on_main(OLD_CODE), copy_on_main(NEW_CODE)


class Pod:
    """A stand-in n8n holding one workflow. Like n8n 2.x it saves first and publishes after. `first_put`
    makes the first save misbehave: "refused" (saved, not published, 400), "not published" (the same with a
    200), "no answer" and "cut off" (saved and published, but the answer never comes back)."""

    def __init__(self, live, put_code=200, get_after_put=None, get_code=200, put_codes=None, first_put=None):
        self.first_put = first_put
        self.live = copy.deepcopy(live)
        self.put_code, self.get_after_put, self.get_code = put_code, get_after_put, get_code
        self.put_codes = list(put_codes or [])
        self.calls, self.puts = [], []
        self.keys_seen = set()

    def __call__(self, req, timeout=0):
        self.calls.append((req.get_method(), req.full_url))
        self.keys_seen.add(req.get_header("X-n8n-api-key"))
        assert "/activate" not in req.full_url and "/deactivate" not in req.full_url
        assert req.full_url.endswith("/api/v1/workflows/WF1")
        if req.get_method() == "GET":
            if self.get_code != 200:
                raise urllib.error.HTTPError(req.full_url, self.get_code, "no", {}, io.BytesIO(b"{}"))
            if self.puts and self.get_after_put is not None and len(self.puts) == 1:
                return Resp(self.get_after_put(copy.deepcopy(self.live)))
            return Resp(self.live)
        if req.get_method() == "PUT":
            body = json.loads(req.data.decode())
            self.puts.append(body)
            code = self.put_codes.pop(0) if self.put_codes else self.put_code
            if code != 200:
                raise urllib.error.HTTPError(req.full_url, code, "no", {}, io.BytesIO(b'{"message":"pod-said-no"}'))
            assert set(body) <= set(m.SENT) and "active" not in body
            self.live.update(body)
            odd = self.first_put if len(self.puts) == 1 else None
            if odd == "refused":
                raise urllib.error.HTTPError(req.full_url, 400, "no", {}, io.BytesIO(b"{}"))
            if self.live.get("active") and odd != "not published":
                self.live["activeVersion"] = published(self.live)
            if odd == "no answer":
                raise TimeoutError()
            if odd == "cut off":
                raise ConnectionResetError()
            return Resp(self.live)
        raise AssertionError(req.get_method())


class Resp:
    def __init__(self, data, status=200):
        self.status, self.data = status, json.dumps(data).encode()

    def read(self):
        return self.data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("N8N_URL", "https://pod.example.test")
    monkeypatch.setenv("N8N_API_KEY", FAKE_KEY)


@pytest.fixture
def lists(tmp_path):
    a, b = tmp_path / "never-activate.txt", tmp_path / "paused.txt"
    a.write_text("# id  reason\nZZZ1  held\n")
    b.write_text("# one id per line\nZZZ2\n")
    return [str(a), str(b)]


class Store:
    def __init__(self, ok=True):
        self.ok, self.saved = ok, {}

    def __call__(self, rel, data):
        self.saved[rel] = data
        return self.ok


def clean(_text):
    return False


def go(pod, lists, store=None, scan=clean, old=OLD, new=NEW):
    store = store or Store()
    return m.run(CHANGE, old, new, lists, store, scan, opener=pod, run_id="r1"), store


# 1. Match: saved, read back, reported
def test_match_is_saved_read_back_and_reported(lists):
    pod = Pod(wf(position=(5, 9)))  # a box moved on the canvas is not a difference
    rep, store = go(pod, lists)
    assert rep["result"] == "done" and rep["failed_step"] is None
    assert [c[0] for c in pod.calls] == ["GET", "PUT", "GET"]
    assert m.code_of(m.node_map(pod.live)[STEP]) == NEW_CODE
    assert m.node_map(pod.live)["Other"]["parameters"]["jsCode"] == "x"
    assert pod.live["connections"] == OLD["connections"] and pod.live["settings"] == OLD["settings"]
    assert rep["active_before"] is True and rep["active_after"] is True
    assert rep["checks"].pop("live_step_had_new_code") is False
    assert all(rep["checks"].values()) and rep["not_compared"] == ["position"]
    assert rep["backup"] in store.saved and json.loads(store.saved[rep["backup"]])["nodes"][1]["parameters"]["jsCode"] == OLD_CODE


# 2. The live step differs: nothing saved
def test_live_step_code_differs_saves_nothing(lists):
    pod = Pod(wf("const v = 'edited by hand';"))
    rep, store = go(pod, lists)
    assert rep["result"] == "stopped" and rep["failed_step"] == "compare"
    assert pod.puts == [] and store.saved == {}
    assert rep["checks"]["step_has_old_code"] is False


# 3. Another step differs: nothing saved, and only its name is reported
def test_another_step_differs_saves_nothing_and_names_it(lists):
    pod = Pod(wf(other="y"))
    rep, store = go(pod, lists)
    assert rep["failed_step"] == "compare" and rep["differing_steps"] == ["Other"]
    assert pod.puts == [] and store.saved == {}
    assert "y" not in json.dumps(rep["differing_steps"])


def test_connections_or_settings_differ_saves_nothing(lists):
    live = wf()
    live["settings"]["errorWorkflow"] = "E2"
    rep, _ = go(Pod(live), lists)
    assert rep["failed_step"] == "compare" and rep["checks"]["settings_match_old_copy"] is False
    live = wf()
    live["connections"] = {}
    pod = Pod(live)
    rep, _ = go(pod, lists)
    assert rep["failed_step"] == "compare" and pod.puts == []


# 4. On a stay-off list, or a list unreadable: nothing saved
@pytest.mark.parametrize("which", [0, 1])
def test_listed_workflow_saves_nothing(lists, which):
    pathlib.Path(lists[which]).write_text("WF1  held for a reason\n")
    pod = Pod(wf())
    rep, store = go(pod, lists)
    assert rep["failed_step"] == "lists" and rep["checks"]["not_on_a_stay_off_list"] is False
    assert pod.calls == [] and store.saved == {}


def test_unreadable_list_saves_nothing(lists):
    pod = Pod(wf())
    rep, store = go(pod, [lists[0], lists[1] + ".missing"])
    assert rep["failed_step"] == "lists" and rep["checks"]["lists_read"] is False
    assert pod.calls == [] and store.saved == {}


# 5. The old copy can't be stored: nothing saved
def test_backup_not_stored_saves_nothing(lists):
    pod = Pod(wf())
    rep, _ = go(pod, lists, store=Store(ok=False))
    assert rep["failed_step"] == "backup" and pod.puts == []


# 6. n8n refuses the save: reported, nothing else tried
def test_refused_save_that_changed_nothing_is_read_back_and_nothing_else_tried(lists):
    pod = Pod(wf(), put_code=400)
    rep, _ = go(pod, lists)
    assert rep["result"] == "stopped" and rep["failed_step"] == "save" and rep["active_after"] is True
    assert [c[0] for c in pod.calls] == ["GET", "PUT", "GET"]
    assert "pod-said-no" not in json.dumps(rep)


# n8n saves first and publishes after: a refusal or a 200 can leave new code saved and old code running
@pytest.mark.parametrize("how", ["refused", "not published"])
def test_saved_but_not_running_is_put_back_and_never_done(lists, how):
    pod = Pod(wf(), first_put=how)
    rep, _ = go(pod, lists)
    assert rep["result"] == "failed" and rep["failed_step"] == "readback" and rep["restored"] is True
    assert rep["checks"]["readback_running_version_right"] is False
    assert [c[0] for c in pod.calls] == ["GET", "PUT", "GET", "PUT", "GET"]
    for v in (pod.live, pod.live["activeVersion"]):
        assert m.code_of(m.node_map(v)[STEP]) == OLD_CODE


@pytest.mark.parametrize("how", ["no answer", "cut off"])
def test_a_save_with_no_answer_is_settled_by_the_read_back(lists, how):
    pod = Pod(wf(), first_put=how)
    rep, _ = go(pod, lists)
    assert rep["result"] == "done" and rep["checks"]["save_accepted"] is False
    assert m.code_of(m.node_map(pod.live["activeVersion"])[STEP]) == NEW_CODE


def test_running_version_that_is_not_the_saved_one_saves_nothing(lists):
    other, half, unseen = wf(), wf(NEW_CODE), wf()
    other["activeVersion"]["nodes"][2]["parameters"]["jsCode"] = "edited"
    half["activeVersion"] = published(wf())          # new code saved, old code running: not "already live"
    unseen["activeVersion"] = None                   # on, but n8n doesn't show what runs
    for live in (other, half, unseen):
        pod = Pod(live)
        rep, store = go(pod, lists)
        assert rep["result"] == "stopped" and rep["failed_step"] == "compare"
        assert rep["checks"]["running_version_is_the_saved_one"] is False
        assert pod.puts == [] and store.saved == {}


# 7. Bad read-back: restore, then fail
def test_bad_readback_restores_the_old_copy_then_fails(lists):
    def lose_settings(w):
        w["settings"] = {"executionOrder": "v1"}
        return w
    pod = Pod(wf(), get_after_put=lose_settings)
    rep, store = go(pod, lists)
    assert rep["result"] == "failed" and rep["failed_step"] == "readback"
    assert rep["checks"]["readback_settings_unchanged"] is False
    assert [c[0] for c in pod.calls] == ["GET", "PUT", "GET", "PUT", "GET"]
    assert m.code_of(m.node_map(pod.live)[STEP]) == OLD_CODE and rep["restored"] is True
    assert len(pod.puts) == 2 and pod.puts[1]["nodes"] == wf()["nodes"]


def test_restore_that_fails_is_reported_and_not_retried(lists):
    pod = Pod(wf(), get_after_put=lambda w: dict(w, connections={}), put_codes=[200, 500])
    rep, _ = go(pod, lists)
    assert rep["failed_step"] == "readback" and rep["restored"] is False
    assert [c[0] for c in pod.calls] == ["GET", "PUT", "GET", "PUT"]


# 8. On or off state changed: fail and name it
def test_switched_off_by_the_save_fails_and_names_it(lists):
    pod = Pod(wf(active=True), get_after_put=lambda w: dict(w, active=False))
    rep, _ = go(pod, lists)
    assert rep["failed_step"] == "readback" and rep["checks"]["readback_on_or_off_unchanged"] is False
    assert rep["active_before"] is True


# 9. Already live: nothing saved, reported
def test_already_live_saves_nothing(lists):
    pod = Pod(wf(NEW_CODE))
    rep, store = go(pod, lists)
    assert rep["result"] == "already_live" and pod.puts == [] and store.saved == {}


# The scan (manager's ask): a key or an outside person's details in a step stops before any change
def test_scan_hit_stops_before_any_change_and_names_only_the_step(lists):
    secret = "sk_live_" + "A1b2C3d4E5f6G7h8J9k0"
    pod = Pod(wf())
    rep, store = go(pod, lists, scan=lambda text: secret in text,
                    old=OLD, new=NEW)
    assert rep["failed_step"] is None  # the copies carry no secret, so it reached the live read
    live = wf()
    live["nodes"][0]["parameters"]["auth"] = secret
    live["activeVersion"] = published(live)
    old = copy_on_main(OLD_CODE)
    old["nodes"][0]["parameters"]["auth"] = secret
    new = copy_on_main(NEW_CODE)
    new["nodes"][0]["parameters"]["auth"] = secret
    pod = Pod(live)
    rep, store = go(pod, lists, scan=lambda text: secret in text, old=old, new=new)
    assert rep["failed_step"] == "scan" and rep["steps_with_findings"] == ["Webhook", "workflow settings"]
    assert pod.puts == [] and store.saved == {} and secret not in json.dumps(rep)


def test_real_detectors_from_starfire_core():
    core = pathlib.Path(os.environ.get("STARFIRE_CORE", "/home/user/starfire-core"))
    if not (core / "scripts" / "n8n_secret_redact.py").exists():
        pytest.skip("no starfire-core checkout beside this one")
    hit = m.make_scan(core)
    assert hit(json.dumps({"jsCode": "const k = 'sk_live_" + "Q" * 24 + "';"}))
    assert hit(json.dumps({"to": "pat.customer@realshop.example.com".replace(".example", "")}))
    assert hit(json.dumps({"text": "call (602) 555-0187"}))
    assert hit(json.dumps({"card": "4242 4242 4242 4242"}))
    assert not hit(json.dumps({"to": "info@opsjuice.com", "id": "61d70144-7196-4901-9369-c20700000000",
                               "none": "00000000-0000-0000-0000-000000000000", "slug": "oj-payment-attribution-step"}))


# 10. A fake key appears in no log or file
def test_fake_key_is_in_no_log_and_no_file(tmp_path, lists, monkeypatch, capsys):
    pod = Pod(wf())
    monkeypatch.setattr(m, "OPENER", pod)
    monkeypatch.setattr(m, "make_scan", lambda core: clean)
    monkeypatch.setattr(m, "git_store", lambda root, rel, data: (pathlib.Path(root, rel).parent.mkdir(parents=True, exist_ok=True),
                                                                  pathlib.Path(root, rel).write_bytes(data), True)[2])
    files = {}
    for name, data in (("change.json", CHANGE), ("old.json", OLD), ("new.json", NEW)):
        files[name] = tmp_path / name
        files[name].write_text(json.dumps(data))
    store = tmp_path / "core"
    report = tmp_path / "out" / "report.json"
    rc = m.main(["run", str(files["change.json"]), str(files["old.json"]), str(files["new.json"]), str(report),
                 "--lists", *lists, "--backup-dir", str(store), "--core", str(store)])
    out = capsys.readouterr()
    assert rc == 0 and FAKE_KEY in pod.keys_seen
    assert FAKE_KEY not in out.out + out.err and "pod.example.test" not in out.out + out.err
    for p in tmp_path.rglob("*"):
        if p.is_file():
            assert FAKE_KEY not in p.read_text(errors="replace"), p.name
    assert json.loads(report.read_text())["result"] == "done"
