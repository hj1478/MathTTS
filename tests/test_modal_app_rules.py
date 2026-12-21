import ast
import builtins
import copy
import importlib.util
import json
import os
import re
import runpy
import shutil
import sys
import threading
import time
import tomllib
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import modal.experimental
import pytest
from modal._partial_function import _find_callables_for_obj, _PartialFunctionFlags
from modal.exception import InputCancellation

from backend import job, limits, modal_app, ocr_proc, ocr_server
from backend.ocr_proc import OcrFailed, OcrTimeout
from pipeline import azure_tts, meter, ocr_vl
from test_backend import (_Aio, _an_ocr_server_stand_in, _FakeDict, _FakeWorker, _call_outcome, _done_page, _fake_tts,
                          _job, _png, _post_image, api)

pytestmark = pytest.mark.filterwarnings("ignore:The .* function is executing locally")
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")

REPO = modal_app.REPO
PROJECT_PACKAGES = ("backend", "pipeline")
HEIC = b"\0\0\0\x18ftypheic" + b"\0" * 16
SPEECH_ENVIRONMENT = ("SPEECH_KEY", "SPEECH_REGION", "AZURE_SPEECH_KEY", "AZURE_SPEECH_REGION",
                      "AZURE_SPEECH_ENDPOINT")


@pytest.fixture(autouse=True)
def the_environment_is_put_back_and_nothing_is_metered():
    with patch.dict(os.environ), patch.object(modal_app, "METER", False):
        for name in [name for name in os.environ if name.startswith("MATHTTS_METER") or name in SPEECH_ENVIRONMENT]:
            del os.environ[name]
        yield


class _ClockStoppedAt:
    def __init__(self, now):
        self.now = now

    def time(self):
        return self.now

    def __getattr__(self, name):
        return getattr(time, name)


def _stop_the_app_clock(monkeypatch):
    monkeypatch.setattr(modal_app, "time", _ClockStoppedAt(7200.5))


def _note_every_put(monkeypatch, store, note):
    put = store.put

    def noting(key, value, **options):
        note(key, value)
        return put(key, value, **options)
    monkeypatch.setattr(store, "put", _Aio(noting))


def test_a_job_that_finished_while_modal_was_asked_about_its_call_is_reported_done(api, monkeypatch):
    client, store, _ = api
    _job(store, "r0", "running", 30)
    finished = {**store.d["job:r0"], "status": "done", "result": {
        "stages": {"speech": {"text": "엑스"}}, "audio": {"status": "skipped", "message": "m"}, "timings_s": {}}}

    def the_call_returned(timeout=None):
        store.d["job:r0"] = finished
    monkeypatch.setattr(modal_app.modal.FunctionCall, "from_id",
                        staticmethod(lambda call_id: SimpleNamespace(get=_Aio(the_call_returned))))
    assert client.get("/jobs/r0").json()["status"] == "done"
    assert store.d["job:r0"] == finished


def _upload(data):
    return lambda client: client.post("/jobs", files={"image": ("q.png", data, "image/png")})


def _upload_without_a_declared_length(client):
    parts = [b'--b\r\nContent-Disposition: form-data; name="image"; filename="q.png"\r\n\r\n', _png(), b"\r\n--b--\r\n"]
    return client.post("/jobs", content=iter(parts), headers={"Content-Type": "multipart/form-data; boundary=b"})


@pytest.mark.parametrize("send, status, code", [
    pytest.param(_upload_without_a_declared_length, 411, "length_required", id="no declared length"),
    pytest.param(_upload(b"x" * (limits.MAX_UPLOAD_BYTES + limits.MULTIPART_SLACK + 1)), 413, "file_too_large",
                 id="declared length over the limit"),
    pytest.param(_upload(b"x" * (limits.MAX_UPLOAD_BYTES + 1)), 413, "file_too_large", id="one byte over the limit"),
    pytest.param(_upload(b""), 400, "empty_file", id="empty file"),
    pytest.param(_upload(b"not an image"), 415, "unsupported_type", id="text"),
    pytest.param(_upload(HEIC), 415, "heic_not_supported", id="heic photo"),
    pytest.param(_upload(_png()[:30]), 422, "invalid_image", id="truncated png"),
])
def test_a_refused_upload_claims_no_slot_and_starts_no_gpu_job(api, send, status, code):
    client, store, _ = api
    refusal = send(client)
    assert (refusal.status_code, refusal.json()["error"]["code"]) == (status, code)
    assert store.d == {} and _FakeWorker.spawned == []


def test_an_upload_over_the_hourly_limit_starts_no_gpu_job_and_leaves_no_record(api, monkeypatch):
    from fastapi.testclient import TestClient
    _, store, _ = api
    _stop_the_app_clock(monkeypatch)
    monkeypatch.setattr(modal_app, "RATE_LIMIT_PER_HOUR", 1)
    client = TestClient(modal_app.web.local())
    assert [_post_image(client).status_code for _ in range(2)] == [202, 429]
    assert len(_FakeWorker.spawned) == 1
    assert len([key for key in store.d if key.startswith("job:")]) == 1


@pytest.mark.parametrize("readable, made, status", [
    (True, ("ready", "", b"mp3"), "ready"),
    (True, ("quota_reached", "429", None), "quota_reached"),
    (True, ("failed", "no connection", None), "failed"),
    (False, ("ready", "", b"mp3"), "skipped"),
])
def test_formal_audio_is_answered_in_the_words_the_job_uses_for_that_status(api, monkeypatch, readable, made, status):
    client, store, _ = api
    _done_page(store, formal_ok=readable)
    _fake_tts(monkeypatch, modal_app, made)
    answer = client.post("/jobs/abc123/formal-audio?problem=1").json()
    assert (answer["status"], answer["message"]) == (status, job.AUDIO_MESSAGES[status])


def test_a_job_the_web_gives_up_on_is_worded_as_the_worker_words_a_lost_job(api):
    client, store, _ = api
    _job(store, "g1", "running", modal_app.RUNNING_LOST_AFTER_S + 5)
    assert client.get("/jobs/g1").json()["error"] == {
        "code": "worker_lost", "message": job.JOB_ERROR_MESSAGES["worker_lost"]}


def test_after_the_spawn_the_web_writes_the_call_id_and_not_the_job_record(api, monkeypatch):
    client, store, _ = api
    written_after_the_spawn = []

    def noting_what_follows_the_spawn(key, value):
        if _FakeWorker.spawned:
            written_after_the_spawn.append(key)
    _note_every_put(monkeypatch, store, noting_what_follows_the_spawn)
    job_id = _post_image(client).json()["id"]
    assert written_after_the_spawn == [f"call:{job_id}"]


def test_polling_a_live_job_does_not_write_its_record(api, monkeypatch):
    client, store, _ = api
    _call_outcome(monkeypatch, modal_app, TimeoutError())
    for job_id, status, quiet_s in (("w1", "queued", 0), ("w2", "queued", 30), ("w3", "running", 0), ("w4", "running", 30)):
        _job(store, job_id, status, quiet_s)
    written = []
    _note_every_put(monkeypatch, store, lambda key, value: written.append(key))
    assert [client.get(f"/jobs/{job_id}").json()["status"] for job_id in ("w1", "w2", "w3", "w4")] == [
        "queued", "queued", "running", "running"]
    assert written == []


def test_warming_up_never_uses_up_a_job_slot(api, monkeypatch):
    client, _, _ = api
    _stop_the_app_clock(monkeypatch)
    warm_ups = [client.post("/warmup").status_code for _ in range(modal_app.WARMUP_LIMIT_PER_HOUR + 1)]
    jobs = [_post_image(client).status_code for _ in range(modal_app.RATE_LIMIT_PER_HOUR)]
    assert warm_ups == [202] * modal_app.WARMUP_LIMIT_PER_HOUR + [429]
    assert jobs == [202] * modal_app.RATE_LIMIT_PER_HOUR


def test_the_stage_a_poll_names_is_the_one_its_stage_status_shows_running(api):
    client, store, _ = api
    now = time.time()
    store.d["job:s1"] = {"status": "running", "stage": "ocr", "stages": {"ocr": {"text": "x"}},
                         "created": now, "updated": now}
    body = client.get("/jobs/s1").json()
    assert body["stage"] == "normalize" and body["stage_status"]["normalize"] == "running"


def test_an_upload_is_decoded_off_the_thread_that_serves_requests(api, monkeypatch):
    client, store, _ = api
    threads = {}
    monkeypatch.setattr(limits, "check_decodes", lambda data: threads.update(decoding=threading.get_ident()))
    _note_every_put(monkeypatch, store, lambda key, value: threads.update(serving=threading.get_ident()))
    assert _post_image(client).status_code == 202
    assert threads["decoding"] != threads["serving"]


def test_cleanup_keeps_the_audio_and_the_folder_of_jobs_whose_records_the_key_listing_missed(monkeypatch, tmp_path):
    store = _FakeDict()
    monkeypatch.setattr(modal_app, "store", store)
    monkeypatch.setattr(modal_app, "volume", SimpleNamespace(commit=lambda: None))
    monkeypatch.setattr(modal_app, "JOBS_DIR", tmp_path)
    long_ago = time.time() - modal_app.RETENTION_S - 60
    upload = tmp_path / "folderonly" / "upload.png"
    upload.parent.mkdir()
    upload.write_bytes(b"x")
    for path in (upload, upload.parent):
        os.utime(path, (long_ago, long_ago))
    kept = {"job:audioonly": {"created": time.time()}, "job:folderonly": {"created": time.time()},
            "audio:audioonly": {"data": b"x"}, "audio:audioonly:1": {"data": b"x"},
            "audio:audioonly:1:formal": {"data": b"x"}}
    store.d.update(kept)
    monkeypatch.setattr(store, "keys", lambda: [key for key in store.d if not key.startswith("job:")])
    modal_app.cleanup.local()
    assert store.d == kept and upload.exists()


class _OcrProcessStandIn:
    def __init__(self, events):
        self.info = {"paddle": "stand-in"}
        self.page = None
        self.fails_with = None
        self.looks_alive = True
        self.asked = []
        self.environment_at_start = None
        self.events = events

    def made(self, device, env=None):
        self.device, self.given = device, env or {}
        return self

    def start(self, timeout):
        self.environment_at_start = {**os.environ, **self.given}
        self.events.append(("ocr process started", timeout))

    def run(self, image, out_dir, timeout, photo=False):
        self.asked.append(SimpleNamespace(image=Path(image), photo=photo))
        self.events.append(("page read", timeout))
        if self.fails_with:
            raise self.fails_with
        if self.page is None:
            return "", ""
        folder = Path(out_dir)
        folder.mkdir(parents=True, exist_ok=True)
        blocks = [{"block_label": "text", "block_order": n, "block_content": problem,
                   "block_bbox": [100, 100 * n, 900, 100 * n + 50]} for n, problem in enumerate(self.page, 1)]
        (folder / f"{Path(image).stem}_res.json").write_text(
            json.dumps({"width": 1000, "height": 1000, "parsing_res_list": blocks}), encoding="utf-8")
        return "\n\n".join(self.page), ""

    def alive(self):
        return self.looks_alive

    def kill(self):
        self.looks_alive = False
        return True

    def close(self):
        self.events.append(("ocr process closed",))


class _StoreThatCopiesWhatItTakesAndGives(_FakeDict):
    def __init__(self):
        super().__init__()
        self.get = _Aio(lambda key, default=None: copy.deepcopy(self.d.get(key, default)))

    def _put(self, key, value, skip_if_exists=False):
        return super()._put(key, copy.deepcopy(value), skip_if_exists)


@pytest.fixture
def container(monkeypatch, tmp_path):
    server = _an_ocr_server_stand_in(monkeypatch)
    ocr, store, retired = _OcrProcessStandIn(server.events), _StoreThatCopiesWhatItTakesAndGives(), []
    monkeypatch.setattr(ocr_proc, "OcrProcess", ocr.made)
    monkeypatch.setattr(modal_app, "store", store)
    monkeypatch.setattr(modal_app, "volume", SimpleNamespace(commit=lambda: None))
    monkeypatch.setattr(modal_app, "JOBS_DIR", tmp_path / "jobs")
    monkeypatch.setattr(modal.experimental, "stop_fetching_inputs", lambda: retired.append(True))
    worker = modal_app.Worker()

    def run_the_hooks(kind):
        for hook in _find_callables_for_obj(worker._cached_user_cls_instance(), kind).values():
            hook()

    def wake():
        run_the_hooks(_PartialFunctionFlags.ENTER_POST_SNAPSHOT)
        worker._entered = True
    return SimpleNamespace(start=worker.warm.local, run=worker.run.local, ocr=ocr, server=server, store=store,
                           retired=retired, wake_after_a_restore=wake,
                           load_for_the_snapshot=lambda: run_the_hooks(_PartialFunctionFlags.ENTER_PRE_SNAPSHOT),
                           stop=lambda: run_the_hooks(_PartialFunctionFlags.EXIT))


@pytest.fixture
def worker(container):
    container.start()
    container.ocr.asked.clear()
    return container


def _azure_sdk_stand_in(monkeypatch):
    sdk = MagicMock()
    for name, module in (("azure", sdk), ("azure.cognitiveservices", sdk.cognitiveservices),
                         ("azure.cognitiveservices.speech", sdk.cognitiveservices.speech)):
        monkeypatch.setitem(sys.modules, name, module)
    return sdk.cognitiveservices.speech


def _azure_sdk_that_makes(monkeypatch, sound):
    speech = _azure_sdk_stand_in(monkeypatch)

    class Synthesizer:
        def __init__(self, speech_config, audio_config):
            self.file = Path(audio_config.filename)

        def speak_ssml_async(self, ssml):
            self.file.write_bytes(sound)
            return SimpleNamespace(get=lambda: MagicMock(reason=speech.ResultReason.SynthesizingAudioCompleted))
    speech.SpeechSynthesizer = Synthesizer
    speech.audio.AudioOutputConfig = lambda filename: SimpleNamespace(filename=filename)


def _azure_returns_the_ssml_as_the_audio(monkeypatch):
    def synth(cfg, path, text=None, ssml=None):
        Path(path).write_bytes(ssml.encode())
        return True, "stand-in"
    _azure_sdk_stand_in(monkeypatch)
    monkeypatch.setattr(azure_tts, "make_config", lambda voice: MagicMock())
    monkeypatch.setattr(azure_tts, "synth", synth)


def test_a_job_already_failed_before_its_worker_starts_is_not_run(worker):
    given_up = {"status": "failed", "stage": None, "created": 1.0, "updated": 2.0,
                "error": {"code": "worker_lost", "message": "m"}}
    worker.store.d["job:late"] = dict(given_up)
    worker.ocr.page = []
    worker.run("late", _png(), ".png")
    assert worker.store.d == {"job:late": given_up} and worker.ocr.asked == []


@needs_node
def test_audio_the_store_refuses_fails_the_job_instead_of_leaving_it_running(worker, monkeypatch):
    def refusing_audio(key, value):
        if key.startswith("audio:"):
            raise RuntimeError("the store is unavailable")
    _azure_returns_the_ssml_as_the_audio(monkeypatch)
    _note_every_put(monkeypatch, worker.store, refusing_audio)
    worker.ocr.page = ["$x+1=3$ 일 때 $x$ 의 값은?"]
    _job(worker.store, "a1", "queued", 0)
    worker.run("a1", _png(), ".png")
    record = worker.store.d["job:a1"]
    assert (record["status"], record["error"]["code"]) == ("failed", "internal_error")


@needs_node
def test_a_page_is_marked_done_only_once_its_audio_and_each_problem_s_own_are_stored(worker, monkeypatch):
    stored_when_done = []

    def noting_what_is_stored(key, value):
        if key == "job:p1" and value["status"] == "done":
            stored_when_done.append({name: entry["data"] for name, entry in worker.store.d.items()
                                     if name.startswith("audio:")})
    _azure_returns_the_ssml_as_the_audio(monkeypatch)
    _note_every_put(monkeypatch, worker.store, noting_what_is_stored)
    worker.ocr.page = ["1. $x+1=3$ 일 때 $x$ 의 값은?", "2. $2x=4$ 일 때 $x$ 의 값은?"]
    _job(worker.store, "p1", "queued", 0)
    worker.run("p1", _png(), ".png")
    first, second = (problem["speech"]["ssml"].encode()
                     for problem in worker.store.d["job:p1"]["result"]["stages"]["problems"])
    (stored,) = stored_when_done
    assert sorted(stored) == ["audio:p1", "audio:p1:1", "audio:p1:2"]
    assert (stored["audio:p1:1"], stored["audio:p1:2"], stored["audio:p1"]) == (first, second, first + second)


@pytest.mark.parametrize("failure, looks_alive, server_exit, code, retired", [
    pytest.param(OcrTimeout("still running"), True, None, "timeout", True,
                 id="timeout, though the process looks alive"),
    pytest.param(OcrFailed("the process died"), False, None, "ocr_failed", True, id="the process died"),
    pytest.param(OcrFailed("no answer from the server"), True, -9, "ocr_failed", True, id="the server stopped"),
    pytest.param(OcrFailed("unreadable image"), True, None, "ocr_failed", False,
                 id="an error, and the process and the server live"),
])
def test_a_failed_ocr_call_retires_the_container_when_its_model_cannot_be_trusted(worker, failure, looks_alive,
                                                                               server_exit, code, retired):
    worker.ocr.fails_with, worker.ocr.looks_alive, worker.server.code = failure, looks_alive, server_exit
    _job(worker.store, "t1", "queued", 0)
    worker.run("t1", _png(), ".png")
    record = worker.store.d["job:t1"]
    assert (record["status"], record["error"]["code"]) == ("failed", code)
    assert worker.retired == [True] * retired


def test_an_unexpected_error_in_a_job_fails_it_as_an_internal_error_instead_of_leaving_it_running(
        worker, monkeypatch):
    def breaking(*args, **options):
        raise RuntimeError("unexpected")
    monkeypatch.setattr(job, "run_job", breaking)
    _job(worker.store, "i1", "queued", 0)
    worker.run("i1", _png(), ".png")
    record = worker.store.d["job:i1"]
    assert (record["status"], record["stage"], record["error"]) == (
        "failed", None, {"code": "internal_error", "message": job.JOB_ERROR_MESSAGES["internal_error"]})


class _ContainerCrash(BaseException):
    pass


def _a_job_whose_container_crashed_during_ocr(worker, job_id):
    _job(worker.store, job_id, "queued", 0)
    worker.ocr.fails_with = _ContainerCrash()
    with pytest.raises(_ContainerCrash):
        worker.run(job_id, _png(), ".png")
    worker.ocr.fails_with = None


def test_a_job_modal_gives_a_worker_again_after_its_container_crashed_is_recorded_as_lost_and_not_run_again(worker):
    _a_job_whose_container_crashed_during_ocr(worker, "again")
    worker.run("again", _png(), ".png")
    record = worker.store.d["job:again"]
    assert (record["status"], record["error"]) == (
        "failed", {"code": "worker_lost", "message": job.JOB_ERROR_MESSAGES["worker_lost"]})
    assert len(worker.ocr.asked) == 1


def test_a_job_given_again_after_a_crash_that_is_already_recorded_as_failed_keeps_the_failure_it_has(worker):
    _a_job_whose_container_crashed_during_ocr(worker, "again")
    failed = {**worker.store.d["job:again"], "status": "failed", "stage": None,
              "error": {"code": "timeout", "message": "m"}}
    worker.store.d["job:again"] = dict(failed)
    worker.run("again", _png(), ".png")
    assert worker.store.d["job:again"] == failed and len(worker.ocr.asked) == 1


def test_a_job_modal_cancels_is_recorded_as_timed_out_its_ocr_process_killed_and_its_container_retired(worker):
    worker.ocr.fails_with = InputCancellation("the function ran past its timeout")
    _job(worker.store, "x1", "queued", 0)
    worker.run("x1", _png(), ".png")
    record = worker.store.d["job:x1"]
    assert (record["status"], record["error"]) == (
        "failed", {"code": "timeout", "message": job.JOB_ERROR_MESSAGES["timeout"]})
    assert (worker.ocr.alive(), worker.retired) == (False, [True])


def test_the_uploaded_page_reaches_the_ocr_process_with_its_extension_and_camera_flag(worker):
    worker.ocr.page = []
    for job_id, extension, photo in (("c1", ".png", True), ("c2", ".jpg", False)):
        _job(worker.store, job_id, "queued", 0)
        worker.run(job_id, _png(), extension, photo)
    assert [(asked.image.read_bytes(), asked.image.suffix, asked.photo) for asked in worker.ocr.asked] == [
        (_png(), ".png", True), (_png(), ".jpg", False)]


@pytest.fixture
def metered(monkeypatch, tmp_path):
    monkeypatch.setattr(modal_app, "METER", True)
    monkeypatch.setattr(modal_app, "DATA", tmp_path / "volume")
    monkeypatch.setattr(meter, "ROOT", tmp_path / "container")
    monkeypatch.setenv("MATHTTS_METER", "1")
    monkeypatch.setenv("MODAL_TASK_ID", "ta-1")
    return tmp_path


def test_a_metered_worker_records_nothing_before_its_snapshot_and_its_ocr_process_is_given_no_file_to_record_in(
        container, metered):
    container.load_for_the_snapshot()
    assert list(metered.iterdir()) == []
    assert not {"MATHTTS_METER_FILE", "MATHTTS_METER_ROUTE"} & set(container.ocr.environment_at_start)
    container.wake_after_a_restore()
    assert [path.relative_to(metered).as_posix() for path in metered.rglob("*.jsonl")] == [
        "volume/metering/ta-1.jsonl"]


def test_the_worker_loads_before_modal_takes_its_snapshot_and_wakes_after_it(definitions):
    options = definitions.functions["Worker"]
    assert options["enable_memory_snapshot"] is True and options["experimental_options"] == {
        "enable_gpu_snapshot": True}
    instance = modal_app.Worker()._cached_user_cls_instance()
    assert [list(_find_callables_for_obj(instance, kind)) for kind in (
        _PartialFunctionFlags.ENTER_PRE_SNAPSHOT, _PartialFunctionFlags.ENTER_POST_SNAPSHOT)] == [["load"], ["wake"]]


def test_a_new_worker_starts_the_server_its_ocr_process_asks_and_reads_no_page_before_it_answers(container):
    container.load_for_the_snapshot()
    started, *later = container.server.events
    launcher, model, port = started[1]
    assert (started[0], launcher, started[2]) == ("started", modal_app.OCR_SERVER, {"sleeps": True})
    given = container.ocr.given
    assert (given["MATHTTS_OCR_URL"], given["MATHTTS_OCR_MODEL"]) == (f"http://127.0.0.1:{port}/v1", model)
    assert modal_app.OCR_ENV.items() <= given.items() and container.ocr.device == "gpu"
    assert [event[0] for event in later[:3]] == ["ocr process started", "answered", "page read"]
    assert later[1][1] == f"http://127.0.0.1:{port}/health"


def test_the_server_sleeps_through_the_snapshot_once_a_page_has_been_read_and_is_woken_after_it(container):
    container.load_for_the_snapshot()
    port = container.server.events[0][1][2]
    assert [event[0] for event in container.server.events[-2:]] == ["page read", "put to sleep"]
    assert container.server.events[-1] == ("put to sleep", port)
    before_the_snapshot = len(container.server.events)
    container.wake_after_a_restore()
    assert container.server.events[before_the_snapshot:] == [("woken", port)]


def test_a_worker_whose_server_does_not_wake_starts_it_again_and_waits_for_it(container):
    container.load_for_the_snapshot()
    (_, as_loaded, _), before_the_snapshot = container.server.events[0], len(container.server.events)
    container.server.wakes_with = ConnectionRefusedError("nothing listens")
    container.wake_after_a_restore()
    woken, stopped, started, answered = container.server.events[before_the_snapshot:]
    assert (woken[0], stopped, started) == ("woken", ("stopped", container.server), ("started", as_loaded, {}))
    assert answered[:2] == ("answered", f"http://127.0.0.1:{as_loaded[2]}/health")


def test_a_restored_container_speaks_with_the_azure_key_it_has_after_the_restore(container, monkeypatch):
    monkeypatch.setenv("SPEECH_KEY", "the key at the snapshot")
    monkeypatch.setenv("SPEECH_REGION", "eastus")
    monkeypatch.setenv("AZURE_SPEECH_ENDPOINT", "https://left.over")
    container.load_for_the_snapshot()
    monkeypatch.setenv("SPEECH_KEY", "the key now")
    monkeypatch.setenv("SPEECH_REGION", "koreacentral")
    container.wake_after_a_restore()
    assert (os.environ["AZURE_SPEECH_KEY"], os.environ["AZURE_SPEECH_REGION"]) == ("the key now", "koreacentral")
    assert "AZURE_SPEECH_ENDPOINT" not in os.environ


def test_a_container_may_take_as_long_to_start_as_every_step_of_its_start_together(container, definitions):
    container.load_for_the_snapshot()
    allowed = [event[-1] for event in container.server.events[1:4]]
    at_most = definitions.functions["Worker"]["startup_timeout"]
    assert len(allowed) == 3 and all(seconds > 0 for seconds in allowed)
    assert sum(allowed) + ocr_server.SLEEP_S + ocr_server.WAKE_S < at_most
    container.server.wakes_with = ConnectionRefusedError("nothing listens")
    container.wake_after_a_restore()
    assert ocr_server.WAKE_S + container.server.events[-1][-1] < at_most


def test_a_worker_that_stops_closes_its_ocr_process_and_stops_its_server(worker):
    worker.server.events.clear()
    worker.stop()
    assert worker.server.events == [("ocr process closed",), ("stopped", worker.server)]


class _AnyModalThing:
    def __getattr__(self, name):
        return _AnyModalThing()

    def __call__(self, *args, **options):
        return args[0] if len(args) == 1 and not options and callable(args[0]) else _AnyModalThing()


class _ImageThatListsItsContents:
    def __init__(self, files=(), folders=(), packages=(), settings=(), commands=()):
        self.files, self.folders, self.packages, self.settings = files, folders, packages, settings
        self.commands = commands

    def _and(self, **more):
        return _ImageThatListsItsContents(**{name: getattr(self, name) + more.get(name, ())
                                             for name in ("files", "folders", "packages", "settings", "commands")})

    def add_local_file(self, local, remote, **options):
        return self._and(files=((Path(local), str(remote)),))

    def add_local_dir(self, local, remote, **options):
        return self._and(folders=(Path(local),))

    def pip_install(self, *packages, **options):
        return self._and(packages=tuple(package for each in packages
                                        for package in ([each] if isinstance(each, str) else each)))

    def env(self, values):
        return self._and(settings=tuple(values))

    def run_commands(self, *commands, **options):
        return self._and(commands=commands)

    uv_pip_install = pip_install

    def __getattr__(self, step):
        return lambda *args, **options: self


class _AppThatListsItsFunctions:
    def __init__(self, name=None, **options):
        self.name, self.options, self.functions = name, options, {}

    def function(self, **options):
        def listed(target):
            self.functions[target.__name__] = options
            return target
        return listed

    cls = function


class _StoreThatNotesItsName:
    def __init__(self, kind, noted):
        self.kind, self.noted = kind, noted

    def from_name(self, name, **options):
        self.noted.append((self.kind, name))
        return _AnyModalThing()


def _note_imports_in(noted):
    real_import = builtins.__import__

    def noting(name, globals=None, locals=None, fromlist=(), level=0):
        noted.append(((globals or {}).get("__name__"), name, tuple(fromlist or ())))
        return real_import(name, globals, locals, fromlist, level)
    return noting


def _the_app_loaded_under_a_stand_in_modal():
    stand_in, imports, stores, loaded_as = _AnyModalThing(), [], [], "the_app_under_a_stand_in_modal"
    stand_in.Image = _ImageThatListsItsContents()
    stand_in.App = _AppThatListsItsFunctions
    stand_in.Volume = _StoreThatNotesItsName("volume", stores)
    stand_in.Dict = _StoreThatNotesItsName("job store", stores)
    with pytest.MonkeyPatch.context() as loading:
        loading.setitem(sys.modules, "modal", stand_in)
        loading.setattr(builtins, "__import__", _note_imports_in(imports))
        names = runpy.run_path(modal_app.__file__, run_name=loaded_as)
    functions = names["app"].functions
    images = {name: options["image"] for name, options in functions.items()}
    images["the cpu pipeline image"] = names["pipeline_image"]("cpu")
    return SimpleNamespace(
        functions=functions, app_options=names["app"].options, images=images,
        named=sorted([("app", names["app"].name), *stores]),
        imported_on_load={name.partition(".")[0] for importer, name, _ in imports if importer == loaded_as},
        tree=ast.parse(Path(modal_app.__file__).read_text(encoding="utf-8")))


@pytest.fixture
def definitions():
    return _the_app_loaded_under_a_stand_in_modal()


def _project_modules(module, names):
    if module.partition(".")[0] not in PROJECT_PACKAGES:
        return set()
    return {module} if "." in module else {f"{module}.{name}" for name in names}


def _project_imports(nodes):
    found = set()
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                found |= _project_modules(alias.name, ())
        elif isinstance(node, ast.ImportFrom) and not node.level:
            found |= _project_modules(node.module, [alias.name for alias in node.names])
    return found


def _run_on_import(node):
    for child in ast.iter_child_nodes(node):
        if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            yield child
            yield from _run_on_import(child)


def _module_file(module):
    return REPO / (module.replace(".", "/") + ".py")


def _with_what_they_import(modules, inside_functions=False):
    found, todo = set(), list(modules)
    while todo:
        module = todo.pop()
        if module not in found:
            found.add(module)
            tree = ast.parse(_module_file(module).read_text(encoding="utf-8"))
            todo += _project_imports(ast.walk(tree) if inside_functions else _run_on_import(tree))
    return found


def _with_what_they_require(script):
    found, todo = set(), [script]
    while todo:
        each = todo.pop()
        if each not in found:
            found.add(each)
            for name in re.findall(r"require\(\s*['\"](\.[^'\"]+)['\"]", each.read_text(encoding="utf-8")):
                beside = (each.parent / name).resolve()
                todo.append(beside if beside.is_file() else beside.with_name(beside.name + ".js"))
    return found


def _imports_of(definitions, name):
    helpers = {node.name: node for node in definitions.tree.body
               if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
    reached, todo = {}, [name]
    while todo:
        each = todo.pop()
        if each in helpers and each not in reached and (each == name or each not in definitions.functions):
            reached[each] = helpers[each]
            todo += [used.id for used in ast.walk(helpers[each]) if isinstance(used, ast.Name)]
    return _project_imports(node for helper in reached.values() for node in ast.walk(helper))


def _missing_from(image, paths):
    held = {remote for _, remote in image.files}
    return sorted(str(path.relative_to(REPO)) for path in paths
                  if "/root/" + path.relative_to(REPO).as_posix() not in held)


def test_loading_the_app_imports_only_the_standard_library_and_modal(definitions):
    assert definitions.imported_on_load <= set(sys.stdlib_module_names) | {"modal"}


def test_what_each_modal_function_imports_is_a_file_in_its_image(definitions):
    missing = {name: _missing_from(options["image"],
                                   map(_module_file, _with_what_they_import(_imports_of(definitions, name))))
               for name, options in definitions.functions.items()}
    assert {name: lacks for name, lacks in missing.items() if lacks} == {}
    assert {"Worker", "formal_tts", "web", "cleanup"} <= set(missing)


def test_the_worker_image_holds_every_module_and_script_a_job_can_load(definitions):
    modules = _with_what_they_import(_imports_of(definitions, "Worker"), inside_functions=True)
    loaded = [*map(_module_file, modules), *_with_what_they_require(job.SPEAK_JS)]
    assert _missing_from(definitions.functions["Worker"]["image"], loaded) == []


def test_making_the_formal_audio_from_credentials_to_sound_imports_only_what_its_image_holds(
        definitions, monkeypatch, tmp_path):
    sound = b"sound " * 200
    _azure_sdk_that_makes(monkeypatch, sound)
    monkeypatch.setattr(azure_tts, "__file__", str(tmp_path / "pipeline" / "azure_tts.py"))
    monkeypatch.setenv("SPEECH_KEY", "k")
    monkeypatch.setenv("SPEECH_REGION", "koreacentral")
    imports = []
    with monkeypatch.context() as making:
        making.setattr(builtins, "__import__", _note_imports_in(imports))
        status, _, made = modal_app.formal_tts.local("<speak>x</speak>")
    imported = set().union(*(_project_modules(name, names) for _, name, names in imports))
    assert (status, made) == ("ready", sound)
    assert _missing_from(definitions.functions["formal_tts"]["image"],
                         map(_module_file, _with_what_they_import(imported))) == []


def test_a_new_worker_reads_a_page_before_its_first_job_and_that_page_is_a_file_in_its_image(definitions, container):
    container.start()
    pages = [asked.image for asked in container.ocr.asked]
    assert pages != [] and all(page.is_file() for page in pages)
    assert _missing_from(definitions.functions["Worker"]["image"], pages) == []


def test_only_the_worker_and_the_formal_audio_function_are_given_a_secret(definitions):
    assert {name for name, options in definitions.functions.items() if options.get("secrets")} == {
        "Worker", "formal_tts"}
    assert not definitions.app_options.get("secrets")
    speech_settings_given = {
        name: [setting for setting in [*(options.get("env") or {}), *definitions.images[name].settings]
               if re.search("SPEECH|AZURE", setting, re.IGNORECASE)]
        for name, options in definitions.functions.items() if name not in ("Worker", "formal_tts")}
    assert {name: given for name, given in speech_settings_given.items() if given} == {}
    assert {"web", "cleanup"} <= set(speech_settings_given)


def test_a_metering_deployment_is_another_app_with_a_volume_and_a_job_store_of_its_own(monkeypatch):
    production = _the_app_loaded_under_a_stand_in_modal().named
    monkeypatch.setenv("MATHTTS_METER", "1")
    metering = _the_app_loaded_under_a_stand_in_modal().named
    assert {kind for kind, _ in production} == {kind for kind, _ in metering} == {"app", "job store", "volume"}
    assert set(production) & set(metering) == set()


def test_every_container_of_a_metering_deployment_meters_and_finds_the_app_volume_and_job_store_deployed(monkeypatch):
    monkeypatch.setenv("MATHTTS_METER", "1")
    deployed = _the_app_loaded_under_a_stand_in_modal()
    monkeypatch.delenv("MATHTTS_METER")
    in_its_container = {}
    for function, options in deployed.functions.items():
        with patch.dict(os.environ, options.get("env") or {}):
            in_its_container[function] = (meter.on(), _the_app_loaded_under_a_stand_in_modal().named)
    assert {function: seen for function, seen in in_its_container.items() if seen != (True, deployed.named)} == {}
    assert {"Worker", "formal_tts", "web", "cleanup"} <= set(in_its_container)


def test_no_image_copies_the_env_file_or_a_folder_that_holds_it(definitions):
    images = definitions.images.values()
    copied = [(local, remote) for image in images for local, remote in image.files]
    assert [str(local) for local, remote in copied if ".env" in (local.name, PurePosixPath(remote).name)] == []
    assert [str(folder) for image in images for folder in image.folders
            if (REPO / ".env").is_relative_to((REPO / folder).resolve())] == []


def test_the_image_build_fetches_the_models_the_ocr_code_loads_for_photos(container, monkeypatch):
    container.start()
    built = []

    class PaddleOCRVL:
        def __init__(self, *args, **options):
            built.append((args, options))
    monkeypatch.setitem(sys.modules, "paddleocr", SimpleNamespace(PaddleOCRVL=PaddleOCRVL))
    spec = importlib.util.spec_from_file_location("ocr_vl_with_no_model_loaded", ocr_vl.__file__)
    not_yet_loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(not_yet_loaded)
    modal_app._download_weights()
    with patch.dict(os.environ, container.ocr.given):
        not_yet_loaded.pipeline("gpu", photo_models=True)
    in_the_image, in_the_worker = built
    assert in_the_image == in_the_worker
    assert in_the_worker[1]["vl_rec_server_url"] == container.ocr.given["MATHTTS_OCR_URL"]


def test_the_worker_image_holds_the_server_the_worker_starts_and_the_model_it_serves(container, definitions):
    container.start()
    launcher, model, port = container.server.events[0][1]
    commands = definitions.functions["Worker"]["image"].commands
    venv = str(Path(launcher).parents[1])
    installs = [command for command in commands if "paddlex[genai-vllm-server]" in command]
    fetches = [command for command in commands if "get_model_dir" in command]
    assert f"python -m venv {venv}" in commands and Path(launcher).name == "paddlex_genai_server"
    assert len(installs) == 1 and installs[0].split()[1].startswith(f"{venv}/bin/pip")
    assert len(fetches) == 1 and fetches[0].startswith(f"{venv}/bin/python ")
    assert f"get_model_dir('{model}', 'vllm')" in fetches[0]
    served = dict(map(_package_and_pinned_version, definitions.functions["Worker"]["image"].packages))["paddlex"]
    assert f"'paddlex[genai-vllm-server]=={served}'" in installs[0]
    assert [command for command in definitions.images["the cpu pipeline image"].commands if venv in command] == []


def _package_and_pinned_version(requirement):
    package, _, version = requirement.partition("==")
    return re.match(r"[\w.-]+", package).group().removesuffix("-gpu"), version


def test_every_image_installs_a_package_pyproject_pins_at_exactly_that_version(definitions):
    extras = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]["optional-dependencies"]
    project = dict(_package_and_pinned_version(requirement) for extra in extras.values() for requirement in extra
                   if "==" in requirement)
    installed = {name: dict(map(_package_and_pinned_version, image.packages))
                 for name, image in definitions.images.items()}
    assert {(name, package, version) for name, packages in installed.items() for package, version in packages.items()
            if project.get(package, version) != version} == set()
    assert {"paddlepaddle", "paddleocr", "paddlex", "azure-cognitiveservices-speech"} <= (
        set(project) & set(installed["Worker"]) & set(installed["the cpu pipeline image"]))
    assert "azure-cognitiveservices-speech" in set(project) & set(installed["formal_tts"])
    assert "openai" in set(project) & set(installed["Worker"])
