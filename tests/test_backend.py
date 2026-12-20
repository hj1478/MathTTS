"""backend/limits.py: upload checks, quota detection, rate-limit slots.
backend/progress.py: per-stage status for GET /jobs/{id}.

No Modal or network needed; the web API in backend/modal_app.py is the caller.
"""
import io
import time

import pytest

from backend import job, limits, progress

PIL = pytest.importorskip("PIL.Image")


def _png(size=(8, 8)):
    buf = io.BytesIO()
    PIL.new("RGB", size, "white").save(buf, "PNG")
    return buf.getvalue()


def test_sniff_by_bytes():
    assert limits.sniff_image(_png()) == ".png"
    assert limits.sniff_image(b"\xff\xd8\xff\xe0" + b"\0" * 20) == ".jpg"
    assert limits.sniff_image(b"RIFF\0\0\0\0WEBPVP8 ") == ".webp"
    assert limits.sniff_image(b"%PDF-1.7") is None
    assert limits.sniff_image(b"<svg xmlns=") is None


def test_heic_is_named_not_generic():
    heic = b"\0\0\0\x18ftypheic" + b"\0" * 16
    assert limits.sniff_image(heic) is None
    assert limits.is_heic(heic)
    assert not limits.is_heic(_png())


def test_check_decodes():
    assert limits.check_decodes(_png()) is None
    assert limits.check_decodes(_png()[:30]) is not None          # truncated
    assert "too many pixels" in limits.check_decodes(_png((8000, 6000)))


@pytest.mark.parametrize("detail,quota", [
    ("canceled: CancellationReason.Error; WebSocket upgrade failed: Too many requests (429)", True),
    ("canceled: ...; Quota exceeded", True),
    ("canceled: CancellationReason.Error; Connection failed (no connection to the remote host)", False),
    ("", False),
    (None, False),
])
def test_quota_detection(detail, quota):
    assert limits.is_quota_error(detail) is quota


def test_slots_are_per_client_and_per_window():
    now = 7200.5
    keys = limits.slot_keys("1.2.3.4", now, 3)
    assert len(set(keys)) == 3
    assert keys == limits.slot_keys("1.2.3.4", now + 100, 3)          # the same clock hour
    # another IP and the next window are independent
    assert not set(keys) & set(limits.slot_keys("5.6.7.8", now, 3))
    assert not set(keys) & set(limits.slot_keys("1.2.3.4", now + 3600, 3))
    assert 0 < limits.retry_after(now) <= 3600


def test_slot_bucket_roundtrip():
    key = limits.slot_keys("2001:db8::1", 7300, 2)[1]
    assert limits.slot_bucket(key) == 2
    assert limits.slot_bucket("rl:" + key) == 2
    assert limits.slot_bucket("job:abc") is None


def test_warmup_slots_are_separate_from_job_slots():
    # POST /warmup claims slots for "warm:<ip>", so it never uses up a job slot
    key = limits.slot_keys("warm:2001:db8::1", 7300, 2)[0]
    assert limits.slot_bucket("rl:" + key) == 2
    assert key not in limits.slot_keys("2001:db8::1", 7300, 2)


OCR = {"ocr": {"text": "x"}}
TEXT = {**OCR, "normalized": {"text": "x"}, "math_spans": []}
SPOKEN = {**TEXT, "speech": {"text": "엑스", "ssml": "<speak/>", "strict_ok": True}}


@pytest.mark.parametrize("status,stages,audio,expected", [
    ("queued", {}, None, "pending pending pending pending"),
    ("running", {}, None, "running pending pending pending"),
    ("running", OCR, None, "done running pending pending"),
    ("running", TEXT, None, "done done running pending"),
    ("running", SPOKEN, None, "done done done running"),
    # strict failure: Azure is not called, so tts is skipped as soon as speech is known
    ("running", {**TEXT, "speech": {"text": "?", "ssml": None, "strict_ok": False}}, None,
     "done done done skipped"),
    ("done", SPOKEN, "ready", "done done done done"),
    ("done", SPOKEN, "skipped", "done done done skipped"),
    ("done", SPOKEN, "quota_reached", "done done done failed"),
    ("failed", {}, None, "failed skipped skipped skipped"),
    ("failed", TEXT, None, "done done failed skipped"),
    ("failed", SPOKEN, None, "done done done failed"),     # worker lost during tts
])
def test_stage_status(status, stages, audio, expected):
    got = progress.stage_status(status, stages, audio)
    assert list(got) == list(progress.STAGES)
    assert " ".join(got.values()) == expected


# --- job.run_job stage 3: the plain and SSML passes of one speak.js --both run ---
PLAIN_OK, SSML_OK = "SUMMARY: 1 span(s), ok: 1", "(ssml) SUMMARY: 1 span(s), ok: 1"
PLAIN_BAD = "SUMMARY: 1 span(s), ok: 0   UNSUPPORTED (placeholder in output): 1"
SSML_BAD = "(ssml) SUMMARY: 1 span(s), ok: 1   SSML MALFORMED"


def _fake_speak(code=0, summary=(PLAIN_OK, SSML_OK)):
    """Stands in for job._speak: writes the two files speak.js --both would,
    returns its exit code and SUMMARY lines."""
    def speak(norm_path, out_dir, casual=True):
        out_dir.mkdir(parents=True, exist_ok=True)
        base = norm_path.name.removesuffix(".norm.md")
        (out_dir / f"{base}.stitched.txt").write_text("엑스 더하기 일", encoding="utf-8")
        (out_dir / f"{base}.stitched.ssml").write_text("<speak/>", encoding="utf-8")
        return code, list(summary)
    return speak


def _run(tmp_path, monkeypatch, speak, **kw):
    from backend import job
    monkeypatch.setattr(job, "_speak", speak)
    image = tmp_path / "q.png"
    image.write_bytes(b"")

    def ocr(img, out_dir, device, photo=False):
        out_dir.mkdir(parents=True, exist_ok=True)
        return "문제 $x+1$" + (" 사진" if photo else ""), None
    return job.run_job(image, tmp_path / "work", "gpu", tts=False, ocr=ocr, **kw)


def test_photo_reaches_the_ocr_call(tmp_path, monkeypatch):
    assert _run(tmp_path, monkeypatch, _fake_speak(0))["stages"]["ocr"]["text"] == "문제 $x+1$"
    r = _run(tmp_path, monkeypatch, _fake_speak(0), photo=True)
    assert r["stages"]["ocr"]["text"] == "문제 $x+1$ 사진"


def test_speech_both_passes_ok(tmp_path, monkeypatch):
    sp = _run(tmp_path, monkeypatch, _fake_speak(0))["stages"]["speech"]
    assert sp["strict_ok"] and sp["ssml"] == "<speak/>"
    assert sp["summary"] == [PLAIN_OK, SSML_OK]


@pytest.mark.parametrize("summary", [
    (PLAIN_BAD, SSML_OK), (PLAIN_BAD, SSML_BAD),
    (PLAIN_OK, SSML_OK),   # exit 2 with no line saying why: taken as the plain pass
    (PLAIN_BAD,),
])
def test_speech_strict_failure_discards_ssml_pass(tmp_path, monkeypatch, summary):
    # as in run.py, where the SSML pass never runs after a --strict failure
    r = _run(tmp_path, monkeypatch, _fake_speak(2, summary))
    sp = r["stages"]["speech"]
    assert not sp["strict_ok"] and sp["ssml"] is None
    assert sp["summary"] == [summary[0]]
    assert not list((tmp_path / "work" / "stitched").glob("*.ssml"))


def test_strict_failure_of_the_ssml_pass_alone_keeps_its_output(tmp_path, monkeypatch):
    # the plain text is good; the SSML is returned for inspection but never sent to Azure
    sp = _run(tmp_path, monkeypatch, _fake_speak(2, (PLAIN_OK, SSML_BAD)))["stages"]["speech"]
    assert not sp["strict_ok"] and sp["ssml"] == "<speak/>"
    assert sp["summary"] == [PLAIN_OK, SSML_BAD]


# --- rate-limit identity ------------------------------------------------------
@pytest.mark.parametrize("ip,key", [
    ("1.2.3.4", "1.2.3.4"),
    ("2001:db8:1:2:aaaa::1", "2001:db8:1:2::/64"),
    ("2001:db8:1:2:ffff:ffff:ffff:ffff", "2001:db8:1:2::/64"),  # same /64, same budget
    ("::ffff:1.2.3.4", "1.2.3.4"),                               # IPv4-mapped
    ("unknown", "unknown"),
])
def test_client_key_counts_ipv6_by_its_64(ip, key):
    assert limits.client_key(ip) == key


def test_ipv6_slot_keys_still_parse():
    key = limits.slot_keys(limits.client_key("2001:db8::1"), 7300, 2)[0]
    assert limits.slot_bucket("rl:" + key) == 2


# --- the web API (backend/modal_app.py web()), against an in-memory Dict --------
# Needs FastAPI, which only the web image installs; skipped without it.
class _Aio:
    """A modal method stand-in: callable, and awaitable as .aio(...)."""

    def __init__(self, f):
        self.f = f

    def __call__(self, *a, **k):
        return self.f(*a, **k)

    async def aio(self, *a, **k):
        return self.f(*a, **k)


class _FakeDict:
    def __init__(self):
        self.d = {}
        self.get = _Aio(lambda k, default=None: self.d.get(k, default))
        self.put = _Aio(self._put)
        self.contains = _Aio(lambda k: k in self.d)
        self.pop = _Aio(lambda k, default=None: self.d.pop(k, default))
        self.keys = lambda: list(self.d)

    def _put(self, k, v, skip_if_exists=False):
        if skip_if_exists and k in self.d:
            return False
        self.d[k] = v
        return True


class _FakeWorker:
    spawn_error = None
    spawned = []   # the arguments of each run.spawn

    def __init__(self):
        def spawn(*a):
            if _FakeWorker.spawn_error:
                raise _FakeWorker.spawn_error
            _FakeWorker.spawned.append(a)
            return type("Call", (), {"object_id": "fc-1"})()
        self.run = type("M", (), {"spawn": _Aio(spawn)})()
        self.warm = self.run


@pytest.fixture
def api(monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from backend import modal_app
    store = _FakeDict()
    monkeypatch.setattr(modal_app, "store", store)
    monkeypatch.setattr(_FakeWorker, "real", modal_app.Worker, raising=False)
    monkeypatch.setattr(modal_app, "Worker", _FakeWorker)
    monkeypatch.setattr(_FakeWorker, "spawn_error", None)
    monkeypatch.setattr(_FakeWorker, "spawned", [])
    client = TestClient(modal_app.web.local(), raise_server_exceptions=False)
    return client, store, modal_app


def _post_image(client):
    return client.post("/jobs", files={"image": ("q.png", _png(), "image/png")})


def test_spawn_failure_is_503_and_frees_the_slot(api):
    client, store, _ = api
    _FakeWorker.spawn_error = RuntimeError("modal down")
    r = _post_image(client)
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "service_unavailable"
    assert not [k for k in store.d if k.startswith("rl:")]          # slot given back
    (rec,) = [v for k, v in store.d.items() if k.startswith("job:")]
    assert rec["status"] == "failed" and rec["error"]["code"] == "internal_error"


def test_submit_claims_a_slot_and_records_the_call(api):
    client, store, _ = api
    r = _post_image(client)
    assert r.status_code == 202
    job_id = r.json()["id"]
    assert store.d[f"call:{job_id}"]["id"] == "fc-1"
    assert len([k for k in store.d if k.startswith("rl:")]) == 1


def test_only_a_camera_upload_asks_for_the_page_clean_up(api):
    client, _, _ = api
    image = {"image": ("q.png", _png(), "image/png")}
    assert _post_image(client).status_code == 202
    assert client.post("/jobs", files=image, data={"source": "camera"}).status_code == 202
    assert client.post("/jobs", files=image, data={"source": "library"}).status_code == 202
    assert [a[3] for a in _FakeWorker.spawned] == [False, True, False]


def test_unknown_path_and_wrong_method_use_the_error_body(api):
    client, _, _ = api
    r = client.get("/nope")
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"
    r = client.get("/jobs")
    assert r.status_code == 405 and r.json()["error"]["code"] == "method_not_allowed"


def test_unhandled_error_is_500_with_body_and_cors(api, monkeypatch):
    client, store, _ = api

    def broken(*a, **k):
        raise RuntimeError("dict unavailable")
    monkeypatch.setattr(store, "get", _Aio(broken))
    r = client.get("/jobs/abc123", headers={"Origin": "http://localhost:8081"})
    assert r.status_code == 500
    assert r.json()["error"]["code"] == "internal_error"
    assert r.headers["access-control-allow-origin"] == "http://localhost:8081"


def _job(store, job_id, status, quiet_s, call=True):
    import time
    now = time.time()
    store.d[f"job:{job_id}"] = {"status": status, "stage": None,
                                "created": now - quiet_s, "updated": now - quiet_s}
    if call:
        store.d[f"call:{job_id}"] = {"id": "fc-1", "created": now - quiet_s}


def _call_outcome(monkeypatch, modal_app, exc):
    """FunctionCall.from_id(...).get.aio(timeout=0) raises exc (None: returns)."""
    def get(timeout=None):
        if exc:
            raise exc
    fc = type("FC", (), {"get": _Aio(get)})()
    monkeypatch.setattr(modal_app.modal.FunctionCall, "from_id", staticmethod(lambda _id: fc))


def test_transient_modal_error_does_not_fail_a_live_job(api, monkeypatch):
    from grpclib import GRPCError, Status
    client, store, modal_app = api
    monkeypatch.setattr(modal_app, "LOST_CHECK_EVERY_S", 0)        # ask Modal on both polls
    _job(store, "a1", "running", 30)
    _call_outcome(monkeypatch, modal_app, GRPCError(Status.UNAVAILABLE, "blip"))
    assert client.get("/jobs/a1").json()["status"] == "running"
    _call_outcome(monkeypatch, modal_app, TimeoutError())          # no output yet
    assert client.get("/jobs/a1").json()["status"] == "running"


def test_crashed_call_is_worker_lost(api, monkeypatch):
    from modal.exception import InternalFailure
    client, store, modal_app = api
    _job(store, "a2", "running", 30)
    _call_outcome(monkeypatch, modal_app, InternalFailure("container crashed"))
    body = client.get("/jobs/a2").json()
    assert body["status"] == "failed" and body["error"]["code"] == "worker_lost"


def test_queued_job_without_a_call_is_lost_after_a_minute(api, monkeypatch):
    client, store, modal_app = api
    _job(store, "a3", "queued", 30, call=False)                    # spawn may be in flight
    assert client.get("/jobs/a3").json()["status"] == "queued"
    _job(store, "a4", "queued", modal_app.SPAWN_LOST_AFTER_S + 5, call=False)
    assert client.get("/jobs/a4").json()["error"]["code"] == "worker_lost"


def test_running_past_the_job_timeout_is_lost_without_asking_modal(api, monkeypatch):
    from grpclib import GRPCError, Status
    client, store, modal_app = api
    _job(store, "a5", "running", modal_app.RUNNING_LOST_AFTER_S + 5)
    _call_outcome(monkeypatch, modal_app, GRPCError(Status.UNAVAILABLE, "unreachable"))
    assert client.get("/jobs/a5").json()["error"]["code"] == "worker_lost"


def test_polls_ask_modal_now_and_then_and_read_the_call_id_once(api, monkeypatch):
    client, store, modal_app = api
    _job(store, "a6", "running", 30)
    asked, read = [], []

    def get(timeout=None):
        asked.append(timeout)
        raise TimeoutError()                                       # still running
    fc = type("FC", (), {"get": _Aio(get)})()
    monkeypatch.setattr(modal_app.modal.FunctionCall, "from_id", staticmethod(lambda _id: fc))
    store_get = store.get
    monkeypatch.setattr(store, "get", _Aio(lambda k, default=None: (read.append(k), store_get(k, default))[1]))
    for _ in range(4):
        assert client.get("/jobs/a6").json()["status"] == "running"
    assert len(asked) == 1                                         # not on every poll
    monkeypatch.setattr(modal_app, "LOST_CHECK_EVERY_S", 0)        # the wait between two checks is over
    assert client.get("/jobs/a6").json()["status"] == "running"
    assert len(asked) == 2 and read.count("call:a6") == 1          # the id was kept
    # and a call that has ended is still found
    _call_outcome(monkeypatch, modal_app, None)
    assert client.get("/jobs/a6").json()["error"]["code"] == "worker_lost"


def _done_page(store, formal_ok=True):
    """A finished two-problem page; only problem 1 has a formal reading."""
    ready = {"status": "ready", "message": "m"}
    formal = {"text": "정확하게", "ssml": "<speak>f</speak>" if formal_ok else None,
              "strict_ok": formal_ok, "summary": []}
    store.d["job:abc123"] = {"status": "done", "created": time.time(), "result": {
        "stages": {"speech": {"text": "쉽게"}, "problems": [
            {"speech": {"text": "쉽게 1", "formal": formal}}, {"speech": {"text": "쉽게 2"}}]},
        "audio": {**ready, "problems": [dict(ready), dict(ready)]},
        "timings_s": {}}}
    store.d["audio:abc123:1"] = {"data": b"one", "created": 0}


def _fake_tts(monkeypatch, modal_app, result):
    calls = []

    def remote(ssml):
        calls.append(ssml)
        return result
    monkeypatch.setattr(modal_app, "formal_tts", type("F", (), {"remote": _Aio(remote)})())
    return calls


def test_formal_audio_is_made_when_asked_and_only_once(api, monkeypatch):
    client, store, modal_app = api
    _done_page(store)
    calls = _fake_tts(monkeypatch, modal_app, ("ready", "", b"formal"))
    before = client.get("/jobs/abc123").json()["audio"]["problems"][0]
    assert "formal" not in before and not calls            # nothing until the button
    assert client.get("/audio/abc123/1?style=formal").status_code == 404

    r = client.post("/jobs/abc123/formal-audio?problem=1")
    assert r.status_code == 200 and r.json()["status"] == "ready"
    assert r.json()["url"].endswith("/audio/abc123/1?style=formal")
    assert calls == ["<speak>f</speak>"]
    assert client.get("/audio/abc123/1?style=formal").content == b"formal"
    assert client.get("/audio/abc123/1").content == b"one"
    after = client.get("/jobs/abc123").json()["audio"]["problems"][0]
    assert after["formal"]["url"] == r.json()["url"]

    assert client.post("/jobs/abc123/formal-audio?problem=1").json()["status"] == "ready"
    assert len(calls) == 1                                   # the stored MP3, no second Azure call


def test_formal_audio_already_stored_is_not_made_again(api, monkeypatch):
    # two requests at once for two problems: the later record write can drop the
    # other's "formal" entry while its MP3 stays stored
    client, store, modal_app = api
    _done_page(store)
    store.d["audio:abc123:1:formal"] = {"data": b"formal", "created": 0}
    calls = _fake_tts(monkeypatch, modal_app, ("ready", "", b"again"))
    assert "formal" not in client.get("/jobs/abc123").json()["audio"]["problems"][0]
    r = client.post("/jobs/abc123/formal-audio?problem=1")
    assert r.json()["status"] == "ready" and not calls            # no Azure call
    assert not [k for k in store.d if k.startswith("rl:tts:")]     # and none of its hourly budget
    assert client.get("/audio/abc123/1?style=formal").content == b"formal"
    assert client.get("/jobs/abc123").json()["audio"]["problems"][0]["formal"]["url"] == r.json()["url"]


def test_a_problem_number_too_long_for_int_is_404(api, monkeypatch):
    # int() raises on a digit string longer than 4300: that was a 500
    client, store, modal_app = api
    _done_page(store)
    calls = _fake_tts(monkeypatch, modal_app, ("ready", "", b"x"))
    long = "9" * 5000
    r = client.get(f"/audio/abc123/{long}")
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"
    assert client.post(f"/jobs/abc123/formal-audio?problem={long}").status_code == 404
    assert client.get("/audio/abc123/²").status_code == 404
    assert client.get("/audio/abc123/0001").content == b"one"     # leading zeros still count
    assert not calls


def test_formal_audio_that_fails_is_not_recorded(api, monkeypatch):
    client, store, modal_app = api
    _done_page(store)
    calls = _fake_tts(monkeypatch, modal_app, ("quota_reached", "429", None))
    r = client.post("/jobs/abc123/formal-audio?problem=1")
    assert r.status_code == 200 and r.json() == {
        "status": "quota_reached", "message": modal_app.FORMAL_AUDIO_MESSAGES["quota_reached"],
        "url": None}
    assert "formal" not in client.get("/jobs/abc123").json()["audio"]["problems"][0]
    client.post("/jobs/abc123/formal-audio?problem=1")
    assert len(calls) == 2                                   # may be asked again


def test_formal_audio_requests_that_never_reach_azure(api, monkeypatch):
    client, store, modal_app = api
    _done_page(store, formal_ok=False)
    calls = _fake_tts(monkeypatch, modal_app, ("ready", "", b"x"))
    assert client.post("/jobs/abc123/formal-audio?problem=1").json()["status"] == "skipped"
    for path in ("/jobs/abc123/formal-audio?problem=2",     # no formal reading
                 "/jobs/abc123/formal-audio?problem=3", "/jobs/abc123/formal-audio?problem=x",
                 "/jobs/abc123/formal-audio",               # the page itself, on a page of problems
                 "/jobs/nope/formal-audio"):
        assert client.post(path).status_code == 404, path
    store.d["job:run1"] = {"status": "running", "created": time.time()}
    assert client.post("/jobs/run1/formal-audio").status_code == 409
    assert not calls


def test_formal_audio_has_its_own_hourly_budget(api, monkeypatch):
    client, store, modal_app = api
    _done_page(store)
    _fake_tts(monkeypatch, modal_app, ("failed", "x", None))
    codes = [client.post("/jobs/abc123/formal-audio?problem=1").status_code
             for _ in range(modal_app.FORMAL_AUDIO_LIMIT_PER_HOUR + 1)]
    assert codes[-1] == 429 and set(codes[:-1]) == {200}
    assert _post_image(client).status_code == 202            # job slots are separate


def test_job_slots_cap_per_hour(api, monkeypatch):
    # the claim itself (web()'s take_slot): every slot once, then 429 until the hour ends
    client, store, modal_app = api
    monkeypatch.setattr(modal_app, "RATE_LIMIT_PER_HOUR", 3)
    from fastapi.testclient import TestClient
    client = TestClient(modal_app.web.local())  # the limit is read when the app is built
    codes = [_post_image(client) for _ in range(4)]
    assert [r.status_code for r in codes] == [202, 202, 202, 429]
    assert 0 < int(codes[-1].headers["Retry-After"]) <= 3600
    assert len([k for k in store.d if k.startswith("rl:")]) == 3


def test_ipv6_clients_share_a_budget_per_64(api, monkeypatch):
    client, store, modal_app = api
    monkeypatch.setattr(modal_app, "RATE_LIMIT_PER_HOUR", 1)
    from fastapi.testclient import TestClient
    app = modal_app.web.local()  # the limit is read when the app is built
    first = TestClient(app, client=("2001:db8:1:2::1", 1000))
    second = TestClient(app, client=("2001:db8:1:2::99", 1000))
    other = TestClient(app, client=("2001:db8:1:3::1", 1000))
    assert _post_image(first).status_code == 202
    assert _post_image(second).status_code == 429
    assert _post_image(other).status_code == 202                   # another /64


def test_cleanup_dates_audio_by_its_job_without_downloading_it(monkeypatch, tmp_path):
    import time

    from backend import modal_app
    store = _FakeDict()
    monkeypatch.setattr(modal_app, "store", store)
    monkeypatch.setattr(modal_app, "JOBS_DIR", tmp_path / "none")
    old = time.time() - modal_app.RETENTION_S - 60
    new = time.time()
    store.d.update({"job:old": {"created": old}, "audio:old": {"data": b"x", "created": old},
                    "job:new": {"created": new}, "audio:new": {"data": b"x", "created": new},
                    "audio:orphan": {"data": b"x", "created": new},
                    "call:old": {"created": old}})
    read = []
    get = store.get

    def tracking_get(k, default=None):
        read.append(k)
        return get(k, default)
    monkeypatch.setattr(store, "get", tracking_get)
    modal_app.cleanup.local()
    assert set(store.d) == {"job:new", "audio:new"}
    assert not [k for k in read if k.startswith("audio:")]


def test_cleanup_reads_each_job_record_once_and_dates_folders_by_it(monkeypatch, tmp_path):
    import os

    from backend import modal_app
    store = _FakeDict()
    monkeypatch.setattr(modal_app, "store", store)
    monkeypatch.setattr(modal_app, "JOBS_DIR", tmp_path)
    monkeypatch.setattr(modal_app, "volume", type("V", (), {"commit": lambda self: None})())
    old = time.time() - modal_app.RETENTION_S - 60
    new = time.time()
    store.d.update({"job:old": {"created": old}, "job:new": {"created": new}})
    for name in ("old", "new", "gone", "fresh"):       # the last two have no record
        (tmp_path / name).mkdir()
        (tmp_path / name / "upload.png").write_bytes(b"x")
    for p in (tmp_path / "gone" / "upload.png", tmp_path / "gone"):
        os.utime(p, (old, old))
    read = []
    get = store.get

    def tracking_get(k, default=None):
        read.append(k)
        return get(k, default)
    monkeypatch.setattr(store, "get", tracking_get)
    modal_app.cleanup.local()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["fresh", "new"]
    assert set(store.d) == {"job:new"}
    assert read.count("job:old") == 1 and read.count("job:new") == 1


def _work(modal_app, monkeypatch, tmp_path, run_job):
    import types

    monkeypatch.setattr(job, "run_job", run_job)
    monkeypatch.setattr(modal_app, "_job_dir", lambda job_id: tmp_path)
    modal_app.store.d["job:abc123"] = {"status": "queued", "stage": None, "created": time.time()}
    worker = types.SimpleNamespace(ocr=types.SimpleNamespace(alive=lambda: True, kill=lambda: None))
    return _FakeWorker.real._get_user_cls()._run(worker, "abc123", b"image", ".png", False)


def _poll_until(client, wanted, tries=500):
    for _ in range(tries):
        body = client.get("/jobs/abc123").json()
        if wanted(body):
            return body
        time.sleep(0.01)
    raise AssertionError(f"never seen: {body}")


def _texts(on_output, on_stage, problems=0):
    speech = {"text": "가", "ssml": "<speak/>", "strict_ok": True, "summary": []}
    stages = {"ocr": {"text": "가"}, "normalized": {"text": "가"}, "math_spans": []}
    if problems:
        stages["problems"] = [{"label": str(n), "speech": speech} for n in range(1, problems + 1)]
    stages["speech"] = {**speech, "ssml": None} if problems else speech
    for key, value in stages.items():
        on_output(key, value)
    on_stage("tts")
    return stages


def _two_problems(workdir, on_stage, on_output, on_audio, between=lambda: None, second="ready"):
    stages = _texts(on_output, on_stage, problems=2)
    (workdir / job.problem_audio_name(1)).write_bytes(b"one")
    on_audio(1, "ready")
    between()
    (workdir / job.problem_audio_name(2)).write_bytes(b"two")
    on_audio(2, second)
    made = {"status": "ready", "message": "m", "_detail": ""}
    if second == "ready":
        (workdir / job.AUDIO_NAME).write_bytes(b"onetwo")
    return {"stages": stages, "timings_s": {"tts": 0.1},
            "audio": {**made, "status": second, "problems": [dict(made), {**made, "status": second}]}}


def test_a_problems_audio_can_be_played_while_the_next_one_is_still_being_made(api, monkeypatch, tmp_path):
    client, store, modal_app = api
    puts, while_running = [], {}
    put = store.put.f
    store.put = _Aio(lambda k, v, **kw: (puts.append((k, [e and e["status"] for e in v.get("audio_so_far") or []])),
                                         put(k, v, **kw))[1])

    def between():
        body = _poll_until(client, lambda body: body.get("audio_so_far"))
        while_running.update(body=body, mp3=client.get(body["audio_so_far"][0]["url"]).content,
                             second=client.get("/audio/abc123/2").status_code)

    def run_job(image, workdir, device, ocr, on_stage, on_output, photo, on_audio):
        return _two_problems(workdir, on_stage, on_output, on_audio, between)
    assert _work(modal_app, monkeypatch, tmp_path, run_job) is True
    body = while_running["body"]
    assert body["status"] == "running" and body["stage"] == "tts" and "audio" not in body
    assert body["audio_so_far"] == [
        {"status": "ready", "message": job.AUDIO_MESSAGES["ready"], "url": "http://testserver/audio/abc123/1"}, None]
    assert while_running["mp3"] == b"one" and while_running["second"] == 404
    done = client.get("/jobs/abc123").json()
    assert done["status"] == "done" and "audio_so_far" not in done
    assert done["audio"]["problems"][0]["url"] == body["audio_so_far"][0]["url"]
    assert client.get(done["audio"]["problems"][1]["url"]).content == b"two"
    assert client.get(done["audio"]["url"]).content == b"onetwo"
    assert "audio_so_far" not in store.d["job:abc123"]
    stored = [k for k, _ in puts if k.startswith("audio:")]
    assert stored == ["audio:abc123:1", "audio:abc123:2", "audio:abc123"]
    assert puts.index(("audio:abc123:1", [])) < puts.index(("job:abc123", ["ready", None]))


def test_a_problem_without_audio_is_told_with_its_reason_and_no_url(api, monkeypatch, tmp_path):
    client, store, modal_app = api
    seen = {}

    def run_job(image, workdir, device, ocr, on_stage, on_output, photo, on_audio):
        def finished():
            seen["body"] = _poll_until(client, lambda body: None not in (body.get("audio_so_far") or [None]))
        on_audio_then_look = lambda n, status: (on_audio(n, status), finished() if n == 2 else None)
        return _two_problems(workdir, on_stage, on_output, on_audio_then_look, second="skipped")
    assert _work(modal_app, monkeypatch, tmp_path, run_job) is True
    assert seen["body"]["audio_so_far"][1] == {
        "status": "skipped", "url": None, "message": job.AUDIO_MESSAGES["skipped"]}
    assert "audio:abc123:2" not in store.d and "audio:abc123" not in store.d
    assert client.get("/jobs/abc123").json()["audio"]["problems"][1]["url"] is None


def test_audio_that_cannot_be_stored_fails_the_job_instead_of_leaving_it_running(api, monkeypatch, tmp_path):
    client, store, modal_app = api
    put = store.put.f

    def broken(k, v, **kw):
        if k == "audio:abc123:2":
            raise RuntimeError("Dict unavailable")
        return put(k, v, **kw)
    store.put = _Aio(broken)

    def run_job(image, workdir, device, ocr, on_stage, on_output, photo, on_audio):
        return _two_problems(workdir, on_stage, on_output, on_audio)
    assert _work(modal_app, monkeypatch, tmp_path, run_job) is False
    body = client.get("/jobs/abc123").json()
    assert body["status"] == "failed" and body["error"]["code"] == "internal_error"
    assert "audio_so_far" not in body and "audio" not in body


def test_a_page_read_as_one_piece_has_no_audio_so_far(api, monkeypatch, tmp_path):
    client, store, modal_app = api
    seen = {}

    def run_job(image, workdir, device, ocr, on_stage, on_output, photo, on_audio):
        stages = _texts(on_output, on_stage)
        seen["body"] = _poll_until(client, lambda body: body.get("stage") == "tts")
        (workdir / job.AUDIO_NAME).write_bytes(b"page")
        return {"stages": stages, "timings_s": {}, "audio": {"status": "ready", "message": "m", "_detail": ""}}
    assert _work(modal_app, monkeypatch, tmp_path, run_job) is True
    assert "audio_so_far" not in seen["body"]
    assert client.get(client.get("/jobs/abc123").json()["audio"]["url"]).content == b"page"
