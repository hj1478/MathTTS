import json
import os
import socket
import sys
import threading
import time
import types
import urllib.error
from concurrent.futures import wait
from pathlib import Path

import pytest

from backend import job
from experiments.ocr_routes import routes, run, table, worker

OCR_ENV = {"FLAGS_allocator_strategy": "naive_best_fit"}
PRICES = {
    "modal": {"gpu_per_second": {"T4": 0.000150, "L4": 0.000206, "A10": 0.000275},
              "cpu_per_core_second": 0.0000131, "memory_per_gib_second": 0.00000222},
    "azure_tts": {"neural_per_1m_billable_chars": 15.0},
    "anthropic": {"claude-haiku-5-5": {"input_per_1m_tokens": 0.10, "output_per_1m_tokens": 0.50}},
    "openai": {"gpt-6-luna": {"input_per_1m_tokens": 0.10, "output_per_1m_tokens": 0.50}},
}


class _Server:
    def __init__(self, code=None):
        self.code, self.pid = code, 4242

    def poll(self):
        return self.code


class _Child:
    made = []

    def __init__(self, device, env=None):
        self.device, self.env, self.calls, self.up = device, env, [], True
        _Child.made.append(self)

    def start(self, timeout):
        self.calls.append(("start", timeout))

    def run(self, image, out_dir, timeout, photo=False):
        self.calls.append(("run", str(image), timeout))
        return "text", None

    def alive(self):
        return self.up

    def close(self):
        self.calls.append(("close",))


@pytest.fixture
def child(monkeypatch):
    _Child.made = []
    monkeypatch.setattr(worker, "OcrProcess", _Child)
    return _Child


def _loaded(name, monkeypatch, events=None):
    route = worker.Route(name, **routes.ROUTES[name])
    route.load(Path("fixtures/question_1.png"), OCR_ENV, 240, 120)
    return route


def test_the_ocr_server_is_paddles_own_launcher_for_the_model_the_pipeline_asks_for():
    started = []
    worker.start_server(popen=lambda argv, **options: started.append((argv, options)))
    argv, options = started[0]
    assert argv[0] == "/opt/vllm/bin/paddlex_genai_server"
    assert argv[1:] == ["--model_name", "PaddleOCR-VL-1.8-0.9B", "--backend", "vllm",
                        "--host", "127.0.0.1", "--port", "8118"]
    assert options == {"start_new_session": True}


def test_waiting_for_the_server_ends_when_it_answers():
    asked, slept = [], []
    worker.wait_until_ready(_Server(), "http://x/health", 60, ready=lambda url: asked.append(url) or len(asked) == 3,
                            sleep=slept.append)
    assert asked == ["http://x/health"] * 3 and slept == [0.5, 0.5]


def test_a_server_has_answered_when_it_says_200_and_not_while_nothing_listens():
    from experiments.ocr_routes import hosted
    base, _ = hosted.serve(lambda *block: ("", {}), "reader")
    assert worker.answers(f"{base}/models") is True
    assert worker.answers(f"{base}/health") is False
    assert worker.answers("http://127.0.0.1:9/health") is False


def test_a_server_that_stopped_is_not_waited_for():
    with pytest.raises(worker.ServerNotReady, match="exit code 1"):
        worker.wait_until_ready(_Server(code=1), "http://x/health", 60, ready=lambda url: False,
                                sleep=lambda s: pytest.fail("slept"))


def test_a_server_that_never_answers_is_given_up_on():
    ticks, asked = iter(range(0, 1000, 10)), []
    with pytest.raises(worker.ServerNotReady, match="within 60 s"):
        worker.wait_until_ready(_Server(), "http://x/health", 60, ready=lambda url: asked.append(url),
                                sleep=lambda s: None, clock=lambda: next(ticks))
    assert len(asked) == 7


def test_a_vllm_route_sends_the_ocr_child_to_its_own_server_and_waits_for_it_before_the_first_call(
        child, monkeypatch):
    events = []
    monkeypatch.setattr(worker, "start_server",
                        lambda: events.append(("server started", len(child.made))) or _Server())
    monkeypatch.setattr(worker, "wait_until_ready",
                        lambda server, url, timeout: events.append(("waited", url, timeout, child.made[0].calls[:])))
    route = _loaded("vllm-l4", monkeypatch)
    ocr = child.made[0]
    assert ocr.device == "gpu"
    assert ocr.env == {**OCR_ENV, "MATHTTS_OCR_URL": "http://127.0.0.1:8118/v1",
                       "MATHTTS_OCR_MODEL": "PaddleOCR-VL-1.8-0.9B"}
    assert events == [("server started", 0), ("waited", "http://127.0.0.1:8118/health", 420, [("start", 240)])]
    assert ocr.calls == [("start", 240), ("run", "fixtures/question_1.png", 120)]
    assert set(route.load_s) == {"models", "server", "first_call", "total"}


def test_the_seconds_a_container_took_to_load_are_measured_part_by_part(child, monkeypatch):
    monkeypatch.setattr(worker, "start_server", lambda: _Server())
    monkeypatch.setattr(worker, "wait_until_ready", lambda server, url, timeout: None)
    ticks = iter([0.0, 30.0, 100.0, 101.0, 113.0, 114.0])
    with_a_server = worker.Route("vllm-l4", **routes.ROUTES["vllm-l4"])
    with_a_server.load(Path("fixtures/question_1.png"), OCR_ENV, 240, 120, clock=lambda: next(ticks))
    assert with_a_server.load_s == {"models": 30.0, "server": 100.0, "first_call": 12.0, "total": 114.0}
    ticks = iter([0.0, 30.0, 31.0, 43.0, 44.0])
    without = worker.Route("native-t4", **routes.ROUTES["native-t4"])
    without.load(Path("fixtures/question_1.png"), OCR_ENV, 240, 120, clock=lambda: next(ticks))
    assert without.load_s == {"models": 30.0, "first_call": 12.0, "total": 44.0}


def test_the_native_route_loads_the_ocr_child_as_production_does(child, monkeypatch):
    monkeypatch.setattr(worker, "start_server", lambda: pytest.fail("no server on this route"))
    route = _loaded("native-t4", monkeypatch)
    assert child.made[0].env == OCR_ENV and child.made[0].device == "gpu"
    assert set(route.load_s) == {"models", "first_call", "total"}


def test_a_hosted_route_sends_the_ocr_child_to_its_own_adapter_under_the_vendors_model_name(child, monkeypatch):
    asked = []
    monkeypatch.setattr(worker, "reader_for", lambda vendor, model: asked.append((vendor, model)) or (
        lambda picture, media_type, system, task, limit: ("x", {"input_tokens": 9, "output_tokens": 1})))
    monkeypatch.delenv("MATHTTS_OCR_AT_ONCE", raising=False)
    route = _loaded("haiku-cpu", monkeypatch)
    ocr = child.made[0]
    assert asked == [("anthropic", "claude-haiku-5-5")] and ocr.device == "cpu"
    assert ocr.env["MATHTTS_OCR_MODEL"] == "claude-haiku-5-5"
    assert ocr.env["MATHTTS_OCR_URL"].startswith("http://127.0.0.1:") and ocr.env["MATHTTS_OCR_URL"].endswith("/v1")
    assert set(ocr.env) == set(OCR_ENV) | {"MATHTTS_OCR_URL", "MATHTTS_OCR_MODEL"}
    assert ocr.env["FLAGS_allocator_strategy"] == "naive_best_fit"
    assert route.load_usage["calls"] == 0 and route.usage is not None


def test_a_hosted_route_is_given_the_number_of_blocks_to_have_with_the_vendor_at_once(child, monkeypatch):
    from experiments.ocr_routes import hosted
    served = []
    monkeypatch.setattr(worker, "reader_for", lambda vendor, model: "the reader")
    monkeypatch.setattr(hosted, "serve", lambda read, model, at_once=None: served.append((read, model, at_once))
                        or ("http://127.0.0.1:1/v1", hosted.Usage()))
    monkeypatch.setenv("MATHTTS_OCR_AT_ONCE", "4")
    _loaded("luna-cpu", monkeypatch)
    monkeypatch.delenv("MATHTTS_OCR_AT_ONCE")
    _loaded("luna-cpu", monkeypatch)
    assert served == [("the reader", "gpt-6-luna", 4), ("the reader", "gpt-6-luna", None)]


def test_each_vendors_route_reads_with_that_vendors_client(monkeypatch):
    for name in ("claude_reader", "openai_reader"):
        fake = types.ModuleType(name)
        fake.reader = lambda model, name=name: (name, model)
        monkeypatch.setitem(sys.modules, f"experiments.ocr_routes.{name}", fake)
        monkeypatch.setattr(sys.modules["experiments.ocr_routes"], name, fake, raising=False)
    assert worker.reader_for("anthropic", "claude-haiku-5-5") == ("claude_reader", "claude-haiku-5-5")
    assert worker.reader_for("openai", "gpt-6-luna") == ("openai_reader", "gpt-6-luna")


def _fake_job(monkeypatch, outcome):
    seen = []

    def run_job(image, workdir, device, tts=True, ocr=None, **rest):
        seen.append({"image": Path(image).name, "bytes": Path(image).read_bytes(), "device": device, "tts": tts,
                     "ocr": ocr(image, workdir / "ocr", device)})
        if isinstance(outcome, Exception):
            raise outcome
        return outcome
    monkeypatch.setattr(worker.job, "run_job", run_job)
    return seen


def test_a_page_comes_back_with_its_stages_its_seconds_and_no_audio_made(child, monkeypatch):
    route = _loaded("native-t4", monkeypatch)
    stages = {"ocr": {"text": "1. 문제"}, "speech": {"text": "일 번", "ssml": "<speak>일 번</speak>", "strict_ok": True}}
    seen = _fake_job(monkeypatch, {"stages": stages, "timings_s": {"ocr": 3.2, "speech": 0.4}, "audio": {}})
    monkeypatch.setenv("MODAL_TASK_ID", "ta-1")
    folders, make_folder = [], worker.tempfile.mkdtemp
    monkeypatch.setattr(worker.tempfile, "mkdtemp", lambda prefix: folders.append(make_folder(prefix=prefix))
                        or folders[-1])
    first = route.page(b"png", "exams/kice_p01.png")
    second = route.page(b"png", "kice_p02.png")
    assert seen[0] == {"image": "kice_p01.png", "bytes": b"png", "device": "gpu", "tts": False,
                       "ocr": ("text", None)}
    assert first["ok"] and first["stages"] == stages and first["timings_s"] == {"ocr": 3.2, "speech": 0.4}
    assert first["page"] == "kice_p01" and first["route"] == "native-t4" and first["container"] == "ta-1"
    assert (first["first_on_container"], second["first_on_container"]) == (True, False)
    assert first["seconds"] >= 0 and first["load_s"] == route.load_s and "usage" not in first
    kind, image, cutoff = child.made[0].calls[-1]
    assert (kind, Path(image).name, cutoff) == ("run", "kice_p02.png", worker.OCR_CUTOFF_S)
    assert len(folders) == 2 and not any(Path(folder).exists() for folder in folders)


def test_a_page_is_given_as_long_for_its_ocr_as_production_gives_it():
    pytest.importorskip("modal")
    from backend import modal_app
    assert worker.OCR_CUTOFF_S == modal_app.OCR_CUTOFF_S


def test_a_pages_seconds_and_cpu_seconds_are_what_that_page_took(child, monkeypatch):
    route = _loaded("native-t4", monkeypatch)
    _fake_job(monkeypatch, {"stages": {}, "timings_s": {}})
    used, ticks = iter([50.0, 62.25]), iter([100.0, 107.5])
    monkeypatch.setattr(worker, "cpu_seconds", lambda: next(used))
    out = route.page(b"png", "a.png", clock=lambda: next(ticks))
    assert (out["seconds"], out["cpu_s"]) == (7.5, 12.25)
    monkeypatch.setattr(worker, "cpu_seconds", lambda: None)
    assert route.page(b"png", "b.png")["cpu_s"] is None


def test_a_page_that_could_not_be_read_is_reported_with_its_reason(child, monkeypatch):
    route = _loaded("native-t4", monkeypatch)
    _fake_job(monkeypatch, job.JobError("no_text_found", "OCR returned no text"))
    out = route.page(b"png", "blank.png")
    assert out["ok"] is False and out["error"] == "no_text_found: OCR returned no text"
    assert "stages" not in out and out["seconds"] >= 0
    assert (out["first_on_container"], route.page(b"png", "next.png")["first_on_container"]) == (True, False)


def test_what_the_vendor_was_asked_for_one_page_is_counted_with_that_page_only(child, monkeypatch):
    monkeypatch.setattr(worker, "reader_for", lambda vendor, model: None)
    monkeypatch.delenv("MATHTTS_OCR_AT_ONCE", raising=False)
    route = _loaded("luna-cpu", monkeypatch)
    _fake_job(monkeypatch, {"stages": {}, "timings_s": {}})
    route.load_usage = {"calls": 1, "input_tokens": 9, "output_tokens": 1}
    route.usage.add({"ok": True, "seconds": 1.5, "input_tokens": 300, "output_tokens": 20})
    first = route.page(b"png", "a.png")
    assert first["usage"]["input_tokens"] == 300 and first["load_usage"]["input_tokens"] == 9
    assert route.page(b"png", "b.png")["usage"]["calls"] == 0


def test_a_block_still_with_the_vendor_when_its_page_fails_is_counted_with_that_page(child, monkeypatch):
    monkeypatch.setattr(worker, "reader_for", lambda vendor, model: None)
    monkeypatch.delenv("MATHTTS_OCR_AT_ONCE", raising=False)
    route = _loaded("haiku-cpu", monkeypatch)
    sent, answered = threading.Event(), threading.Event()

    def a_slow_block():
        with route.usage.with_the_vendor():
            sent.set()
            answered.wait(5)
            route.usage.add({"ok": True, "seconds": 9.0, "input_tokens": 400, "output_tokens": 30})
    threading.Thread(target=a_slow_block, daemon=True).start()
    assert sent.wait(5)
    threading.Timer(0.2, answered.set).start()
    _fake_job(monkeypatch, job.JobError("ocr_failed", "one block was declined"))
    failed = route.page(b"png", "a.png")
    assert failed["ok"] is False and failed["usage"]["calls"] == 1 and failed["usage"]["input_tokens"] == 400
    _fake_job(monkeypatch, {"stages": {}, "timings_s": {}})
    assert route.page(b"png", "b.png")["usage"]["calls"] == 0


def test_a_page_does_not_wait_for_ever_for_a_block_the_vendor_never_answers(child, monkeypatch):
    monkeypatch.setattr(worker, "reader_for", lambda vendor, model: None)
    monkeypatch.setattr(worker, "VENDOR_CALLS_S", 0.05)
    route = _loaded("haiku-cpu", monkeypatch)
    never = threading.Event()

    def a_stuck_block():
        with route.usage.with_the_vendor():
            never.wait(5)
    threading.Thread(target=a_stuck_block, daemon=True).start()
    _fake_job(monkeypatch, job.JobError("ocr_failed", "one block was declined"))
    assert route.page(b"png", "a.png")["usage"]["calls"] == 0
    never.set()


def test_a_route_is_not_usable_once_its_ocr_child_or_its_server_has_stopped(child, monkeypatch):
    server = _Server()
    monkeypatch.setattr(worker, "start_server", lambda: server)
    monkeypatch.setattr(worker, "wait_until_ready", lambda *a: None)
    route = _loaded("vllm-t4", monkeypatch)
    assert route.usable()
    server.code = -9
    assert not route.usable()
    server.code, child.made[0].up = None, False
    assert not route.usable()
    alone = _loaded("native-t4", monkeypatch)
    assert alone.usable()
    child.made[-1].up = False
    assert not alone.usable()


def test_closing_a_route_stops_its_ocr_child_and_its_server(child, monkeypatch):
    server, stopped = _Server(), []
    server.wait = lambda timeout: stopped.append(("waited", timeout))
    monkeypatch.setattr(worker, "start_server", lambda: server)
    monkeypatch.setattr(worker, "wait_until_ready", lambda *a: None)
    monkeypatch.setattr(worker.os, "killpg", lambda pid, sig: stopped.append((pid, sig)))
    route = _loaded("vllm-t4", monkeypatch)
    route.close()
    assert child.made[0].calls[-1] == ("close",)
    assert stopped == [(4242, worker.signal.SIGTERM), ("waited", 10)]


def test_a_server_that_will_be_snapshotted_is_started_so_that_it_can_be_put_to_sleep(tmp_path, monkeypatch):
    monkeypatch.setattr(worker, "SERVER_SETTINGS", tmp_path / "ocr-server.yaml")
    monkeypatch.setenv("KEPT_FROM_THE_CONTAINER", "yes")
    started = []
    worker.start_server(sleeps=True, popen=lambda argv, **options: started.append((argv, options)))
    argv, options = started[0]
    assert argv[:9] == ["/opt/vllm/bin/paddlex_genai_server", "--model_name", "PaddleOCR-VL-1.8-0.9B",
                        "--backend", "vllm", "--host", "127.0.0.1", "--port", "8118"]
    assert argv[9:] == ["--backend_config", str(tmp_path / "ocr-server.yaml")]
    assert "enable-sleep-mode: true" in (tmp_path / "ocr-server.yaml").read_text(encoding="utf-8").splitlines()
    assert options["start_new_session"] is True
    assert options["env"]["VLLM_SERVER_DEV_MODE"] == "1" and options["env"]["TORCHINDUCTOR_COMPILE_THREADS"] == "1"
    assert options["env"]["KEPT_FROM_THE_CONTAINER"] == "yes"


def _sleeping_server(tmp_path, monkeypatch):
    monkeypatch.setattr(worker, "SERVER_SETTINGS", tmp_path / "ocr-server.yaml")
    started = []
    worker.start_server(sleeps=True, popen=lambda argv, **options: started.append(options))
    return (tmp_path / "ocr-server.yaml").read_text(encoding="utf-8").splitlines(), started[0]["env"]


def test_a_server_that_sleeps_keeps_no_cache_of_the_images_it_has_processed(tmp_path, monkeypatch):
    settings, _ = _sleeping_server(tmp_path, monkeypatch)
    assert sorted(settings) == ["enable-sleep-mode: true", "mm-processor-cache-gb: 0"]


def test_a_server_that_sleeps_does_not_poll_a_store_that_a_restore_leaves_behind(tmp_path, monkeypatch):
    _, env = _sleeping_server(tmp_path, monkeypatch)
    assert env["TORCH_NCCL_DUMP_ON_TIMEOUT"] == "0"


def test_the_server_is_told_by_a_post_and_a_refusal_is_an_error():
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    asked = []

    class Told(BaseHTTPRequestHandler):
        def do_POST(self):
            asked.append((self.command, self.path, self.headers.get("Content-Length")))
            self.send_response(200 if self.path.startswith("/sleep") else 404)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Told)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        assert worker.tell(f"{base}/sleep?level=1", 5) == 200
        with pytest.raises(urllib.error.HTTPError):
            worker.tell(f"{base}/wake_up", 5)
    finally:
        server.shutdown()
    assert asked == [("POST", "/sleep?level=1", "0"), ("POST", "/wake_up", "0")]


def test_a_server_that_does_not_answer_is_not_waited_for_longer_than_asked():
    listening = socket.socket()
    listening.bind(("127.0.0.1", 0))
    listening.listen(1)
    began = time.monotonic()
    try:
        with pytest.raises((TimeoutError, urllib.error.URLError)):
            worker.tell(f"http://127.0.0.1:{listening.getsockname()[1]}/sleep?level=1", 0.3)
    finally:
        listening.close()
    assert time.monotonic() - began < 5


def _snapshotted(name, child, monkeypatch, told):
    started = []
    monkeypatch.setattr(worker, "start_server", lambda sleeps=False: started.append(sleeps) or _Server())
    monkeypatch.setattr(worker, "wait_until_ready", lambda *a: None)
    monkeypatch.setattr(worker, "tell", lambda url, timeout: told.append((url, timeout)))
    route = _loaded(name, monkeypatch)
    assert started == [True]
    return route


def test_a_snapshotted_route_puts_its_server_to_sleep_after_loading_and_wakes_it_after_the_restore(
        child, monkeypatch):
    told = []
    route = _snapshotted("vllm-a10-snap", child, monkeypatch, told)
    loaded = dict(route.load_s)
    monkeypatch.setenv("MODAL_TASK_ID", "ta-made")
    route.sleep(now=lambda: 1000.0)
    assert told == [("http://127.0.0.1:8118/sleep?level=1", 60)]
    assert child.made[0].calls[-1][0] == "run" and route.usable()
    monkeypatch.setenv("MODAL_TASK_ID", "ta-restored")
    ticks = iter([0.0, 2.5])
    route.wake(clock=lambda: next(ticks), now=lambda: 1900.0)
    assert told[1:] == [("http://127.0.0.1:8118/wake_up", 120)]
    assert route.load_s == {"snapshot_made_at": 1000, "snapshot_made_in": "ta-made", "snapshot_age": 900.0,
                            "total": 2.5, "before_snapshot": loaded}
    assert len(child.made) == 1 and child.made[0].calls[-1][0] == "run" and route.usable()


def test_a_route_that_is_not_snapshotted_starts_its_server_as_before(child, monkeypatch):
    started = []
    monkeypatch.setattr(worker, "start_server", lambda *a, **k: started.append((a, k)) or _Server())
    monkeypatch.setattr(worker, "wait_until_ready", lambda *a: None)
    _loaded("vllm-a10", monkeypatch)
    assert started == [((), {})]


def test_cpu_seconds_adds_every_process_and_the_children_it_has_waited_for(tmp_path):
    for pid, name, times in ((1, "python", "100 20 30 4"), (77, "vllm (api) 1", "50 10 7 3"), ("self", "python", "100 20 30 4")):
        (tmp_path / str(pid)).mkdir()
        (tmp_path / str(pid) / "stat").write_text(f"{pid} ({name}) S 0 1 1 0 -1 4194560 9 0 0 0 {times} 20 0 1 0")
    (tmp_path / "nothing").mkdir()
    assert worker.cpu_seconds(tmp_path) == pytest.approx(224 / os.sysconf("SC_CLK_TCK"))
    assert worker.cpu_seconds(tmp_path / "nothing") is None


def test_every_route_that_asks_anthropic_asks_for_haiku_5_5():
    asked = {spec["model"] for spec in routes.ROUTES.values() if spec.get("vendor") == "anthropic"}
    assert asked == {"claude-haiku-5-5"}


def test_only_the_routes_that_exist_can_be_chosen():
    assert routes.chosen("") == routes.ASKED_FOR
    assert routes.chosen("vllm-t4, haiku-cpu") == ["vllm-t4", "haiku-cpu"]
    with pytest.raises(SystemExit, match="vllm-h100"):
        routes.chosen("vllm-l4,vllm-h100")


def test_each_route_runs_on_the_hardware_its_name_says(monkeypatch):
    pytest.importorskip("modal")
    monkeypatch.delenv("MATHTTS_OCR_ROUTES", raising=False)
    from experiments.ocr_routes import app
    seen = {name: app.options_for(name) for name in routes.ROUTES}
    assert {name: o.get("gpu") for name, o in seen.items()} == {
        "native-t4": "T4", "vllm-t4": "T4", "vllm-l4": "L4", "vllm-a10": "A10",
        "vllm-a10-snap": "A10",
        "haiku-cpu": None, "haiku-t4": "T4", "luna-cpu": None}
    assert seen["haiku-cpu"]["cpu"] == 4 and seen["haiku-cpu"]["memory"] == 4096
    assert seen["native-t4"]["memory"] == 16384 and "cpu" not in seen["native-t4"]
    assert all(o["max_containers"] == 1 and o["retries"] == 0 for o in seen.values())
    assert all(o["scaledown_window"] == routes.SCALEDOWN_S < run.GONE_AFTER_S for o in seen.values())
    assert seen["vllm-l4"]["startup_timeout"] > app.LOAD_S + worker.SERVER_START_S + app.FIRST_CALL_S
    assert seen["native-t4"]["startup_timeout"] > app.LOAD_S + app.FIRST_CALL_S
    assert {name for name, o in seen.items() if o.get("secrets")} == {"haiku-cpu", "haiku-t4", "luna-cpu"}
    assert seen["vllm-l4"]["startup_timeout"] > seen["native-t4"]["startup_timeout"]
    assert all(worker.OCR_CUTOFF_S + worker.VENDOR_CALLS_S < o["timeout"] for o in seen.values())
    assert {type(getattr(app, routes.ROUTES[name]["cls"])).__name__ == "Cls" for name in routes.ASKED_FOR} == {True}
    assert isinstance(app.VllmT4, type)


def test_only_the_snapshot_route_asks_modal_for_a_snapshot_and_it_loads_before_it_and_wakes_after(monkeypatch):
    pytest.importorskip("modal")
    from modal._partial_function import _find_partial_methods_for_user_cls as hooks_of
    from modal._partial_function import _PartialFunctionFlags as hook
    monkeypatch.delenv("MATHTTS_OCR_ROUTES", raising=False)
    from experiments.ocr_routes import app
    seen = {name: app.options_for(name) for name in routes.ROUTES}
    snapshotted = {name for name, o in seen.items() if o.get("enable_memory_snapshot")}
    assert snapshotted == {"vllm-a10-snap"}
    assert all(seen[name]["experimental_options"] == {"enable_gpu_snapshot": True} for name in snapshotted)
    assert all("experimental_options" not in seen[name] for name in set(seen) - snapshotted)
    assert {name for name, spec in routes.ROUTES.items() if spec.get("snapshot")} == snapshotted
    assert all(seen[name]["memory"] == seen["vllm-a10"]["memory"] for name in snapshotted)
    assert all(seen[name]["startup_timeout"] == seen["vllm-a10"]["startup_timeout"] for name in snapshotted)
    assert {name: getattr(app, routes.ROUTES[name]["cls"]).route for name in snapshotted} == {
        name: name for name in snapshotted}
    assert sorted(hooks_of(app.VllmA10Snap, hook.ENTER_PRE_SNAPSHOT)) == ["load_and_sleep"]
    assert sorted(hooks_of(app.VllmA10Snap, hook.ENTER_POST_SNAPSHOT)) == ["wake"]
    assert sorted(hooks_of(app.VllmA10Snap, hook.EXIT)) == ["unload"]
    assert sorted(hooks_of(app._Route, hook.ENTER_PRE_SNAPSHOT)) == []
    assert sorted(hooks_of(app._Route, hook.ENTER_POST_SNAPSHOT)) == ["load"]
    assert sorted(hooks_of(app._Route, hook.EXIT)) == ["unload"]


def test_the_hooks_of_a_snapshot_route_load_then_sleep_and_later_wake(monkeypatch):
    pytest.importorskip("modal")
    from modal._partial_function import _find_partial_methods_for_user_cls as hooks_of
    from modal._partial_function import _PartialFunctionFlags as hook
    from experiments.ocr_routes import app
    done = []

    class Worker:
        load_s = {"total": 1.0}

        def sleep(self):
            done.append("sleep")

        def wake(self):
            done.append("wake")

    monkeypatch.setattr(app, "_loaded", lambda route: done.append(("loaded", route)) or Worker())
    one = types.SimpleNamespace(route="vllm-a10-snap")
    hooks_of(app._SnapshotRoute, hook.ENTER_PRE_SNAPSHOT)["load_and_sleep"].raw_f(one)
    assert done == [("loaded", "vllm-a10-snap"), "sleep"] and isinstance(one.worker, Worker)
    hooks_of(app._SnapshotRoute, hook.ENTER_POST_SNAPSHOT)["wake"].raw_f(one)
    assert done[2:] == ["wake"]
    other = types.SimpleNamespace(route="vllm-a10")
    hooks_of(app._Route, hook.ENTER_POST_SNAPSHOT)["load"].raw_f(other)
    assert done[3:] == [("loaded", "vllm-a10")] and isinstance(other.worker, Worker)


def test_a_container_loads_its_route_with_the_warm_up_page_and_the_limits_of_the_app(monkeypatch):
    pytest.importorskip("modal")
    from experiments.ocr_routes import app
    made = []

    class Route:
        def __init__(self, name, **spec):
            made.append((name, spec))

        def load(self, *given):
            made.append(given)

    monkeypatch.setattr(worker, "Route", Route)
    assert isinstance(app._loaded("vllm-a10-snap"), Route)
    assert made == [("vllm-a10-snap", routes.ROUTES["vllm-a10-snap"]),
                    (app.REPO / app.WARMUP_IMAGE, app.OCR_ENV, app.LOAD_S, app.FIRST_CALL_S)]


def test_a_route_named_at_deploy_is_the_only_one_deployed():
    pytest.importorskip("modal")
    import subprocess
    from experiments.ocr_routes import routes
    code = ("import importlib, os\n"
            "from experiments.ocr_routes import app, routes\n"
            "for name in routes.ROUTES:\n"
            "    os.environ['MATHTTS_OCR_ROUTES'] = name\n"
            "    importlib.reload(app)\n"
            "    print(name, [n for n, spec in routes.ROUTES.items() "
            "if type(getattr(app, spec['cls'])).__name__ == 'Cls'])\n")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120,
                         cwd=str(Path(__file__).resolve().parent.parent),
                         env={**os.environ, "MATHTTS_OCR_ROUTES": "vllm-a10-snap"})
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout.strip().splitlines()[-len(routes.ROUTES):] == [f"{name} ['{name}']" for name in routes.ROUTES]


def test_an_experiment_image_holds_what_its_route_runs(monkeypatch):
    pytest.importorskip("modal")
    from experiments.ocr_routes import app
    built = []
    monkeypatch.setattr(app, "pipeline_image", lambda device, extra=None: built.append((device, extra)) or "image")
    monkeypatch.setattr(app, "_with_experiment_source", lambda image: image)
    for name in ("native-t4", "vllm-a10", "haiku-t4", "luna-cpu"):
        app.image_for(name)
    assert built == [("gpu", None), ("gpu", app._server), ("gpu", app._vendor_clients),
                     ("cpu", app._page_models_only)]
    run_on_the_driver = {"app.py", "run.py", "table.py"}
    assert set(app.SOURCE) == {p.name for p in app.HERE.glob("*.py")} - run_on_the_driver


def test_the_two_settings_a_hosted_reader_takes_reach_the_container_when_set_at_deploy(monkeypatch):
    pytest.importorskip("modal")
    from experiments.ocr_routes import app
    monkeypatch.delenv("MATHTTS_OCR_AT_ONCE", raising=False)
    monkeypatch.delenv("MATHTTS_OCR_REASONING", raising=False)
    assert set(app.options_for("luna-cpu")["env"]) == {"MATHTTS_OCR_ROUTES"}
    monkeypatch.setenv("MATHTTS_OCR_AT_ONCE", "4")
    monkeypatch.setenv("MATHTTS_OCR_REASONING", "")
    env = app.options_for("luna-cpu")["env"]
    assert env["MATHTTS_OCR_AT_ONCE"] == "4" and env["MATHTTS_OCR_REASONING"] == ""
    assert set(env) == {"MATHTTS_OCR_ROUTES", "MATHTTS_OCR_AT_ONCE", "MATHTTS_OCR_REASONING"}


def test_the_extra_layers_of_an_experiment_image_go_under_the_pipeline_source(monkeypatch):
    pytest.importorskip("modal")
    from backend import modal_app
    given = []
    monkeypatch.setattr(modal_app, "_with_pipeline_source", lambda image: given.append(image) or image)
    plain = modal_app.pipeline_image("cpu")
    assert given == [plain]
    assert modal_app.pipeline_image("cpu", extra=lambda image: ("extra layers on", image))[0] == "extra layers on"
    assert given[1][0] == "extra layers on" and type(given[1][1]) is type(plain)


def _answer(page, ocr_s, problems=10, ok=True, **more):
    spoken = [{"label": str(i), "boxes": [[0, 0, 1, 1]],
               "speech": {"text": f"{i} 번", "ssml": f"<speak><voice name='v'>{i} 번</voice></speak>",
                          "strict_ok": True}} for i in range(1, problems + 1)]
    stages = {"ocr": {"text": "x"}, "problems": spoken} if problems > 1 else {
        "ocr": {"text": "x"}, "speech": {"text": "글", "ssml": "<speak>글</speak>", "strict_ok": True}}
    out = {"ok": ok, "page": page, "seconds": ocr_s + 1.0, "cpu_s": ocr_s, "timings_s": {"ocr": ocr_s, "speech": 0.5},
           "first_on_container": False, "container": "ta-1", "load_s": {"total": 40.0}, **more}
    if ok:
        out["stages"] = stages
    else:
        out["error"] = "ocr_failed: boom"
    return out


def _images(tmp_path, *names):
    out = []
    for name in names:
        path = tmp_path / "pages" / f"{name}.png"
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(name.encode())
        out.append(path)
    return out


def test_the_warm_pass_reads_one_unrecorded_page_first_and_saves_what_the_judge_reads(tmp_path, monkeypatch):
    sent = []

    def call(image_bytes, file_name):
        sent.append(file_name)
        return _answer(Path(file_name).stem, 4.0, problems=3 if file_name == "kice_p01.png" else 1)
    images = _images(tmp_path, "kice_p01", "kice_p02")
    rows = run.read_route(call, images, ("warm",), 0, tmp_path / "run" / "vllm-l4", say=lambda text: None)
    assert sent == ["question_1.png", "kice_p01.png", "kice_p02.png"]
    assert [(r["pass"], r["page"], r["problems"], r["ok"]) for r in rows] == [
        ("warm", "kice_p01", 3, True), ("warm", "kice_p02", 1, True)]
    assert rows[0]["timings_s"] == {"ocr": 4.0, "speech": 0.5} and rows[0]["azure_chars"] == 3 * len("1 번")
    assert rows[1]["azure_chars"] == len("글")
    assert json.loads((tmp_path / "run" / "vllm-l4" / "timing.json").read_text(encoding="utf-8")) == rows
    pytest.importorskip("requests")
    from scripts import grade_readings
    monkeypatch.setattr(grade_readings.meter_run, "run_dir", lambda name: tmp_path / name)
    assert grade_readings.readings("run", "kice_p01", "vllm-l4")["pipeline"] == ["1 번", "2 번", "3 번"]
    assert grade_readings.readings("run", "kice_p02", "vllm-l4")["pipeline"] == ["글"]


def test_only_the_first_pages_of_the_folder_are_read_when_a_limit_is_given(tmp_path):
    folder = _images(tmp_path, "b", "a", "c")[0].parent
    (folder / "notes.txt").write_text("not a page")
    assert [p.name for p in run.page_images(folder)] == ["a.png", "b.png", "c.png"]
    assert [p.name for p in run.page_images(folder, 2)] == ["a.png", "b.png"]
    with pytest.raises(SystemExit, match="heldout/SOURCES.md"):
        run.page_images(tmp_path / "nowhere")


def test_a_route_is_called_as_the_class_of_that_name_in_the_experiment_app(monkeypatch):
    looked_up, sent = [], []

    class Deployed:
        page = types.SimpleNamespace(remote=lambda image_bytes, file_name: sent.append((image_bytes, file_name))
                                     or {"ok": True})
    fake = types.ModuleType("modal")
    fake.Cls = types.SimpleNamespace(from_name=lambda app, name: looked_up.append((app, name)) or Deployed)
    monkeypatch.setitem(sys.modules, "modal", fake)
    assert run.remote_call("vllm-l4")(b"png", "a.png") == {"ok": True}
    assert looked_up == [("mathtts-ocr-routes", "VllmL4")] and sent == [(b"png", "a.png")]


def test_a_route_is_asked_how_many_containers_it_has_and_not_knowing_is_not_none(monkeypatch):
    looked_up, answers = [], [types.SimpleNamespace(num_total_runners=2), RuntimeError("no answer"),
                              types.SimpleNamespace(num_total_runners=0)]

    def stats():
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    class Deployed:
        page = types.SimpleNamespace(get_current_stats=stats)
    fake = types.ModuleType("modal")
    fake.Cls = types.SimpleNamespace(from_name=lambda app, name: looked_up.append((app, name)) or Deployed)
    monkeypatch.setitem(sys.modules, "modal", fake)
    containers = run.remote_containers("vllm-a10")
    assert [containers(), containers(), containers()] == [2, None, 0]
    assert looked_up == [("mathtts-ocr-routes", "VllmA10")]


def test_what_the_driver_saves_for_a_page_is_what_the_table_times_and_prices(tmp_path):
    ticks, waits = iter([0.0, 5.0, 10.0, 19.0, 100.0, 195.0]), []

    def call(image_bytes, file_name):
        return _answer(Path(file_name).stem, 6.0, first_on_container=bool(waits),
                       usage={"input_tokens": 20000, "output_tokens": 3000, "failed": 1, "cut_short": 2},
                       load_usage={"input_tokens": 1000, "output_tokens": 100})
    rows = run.read_route(call, _images(tmp_path, "exam_p01"), ("warm", "cold"), 1, tmp_path / "run" / "haiku-cpu",
                          [_timed("exam_p01", name="cold")], sleep=waits.append, clock=lambda: next(ticks),
                          say=lambda text: None)
    assert [(r["pass"], r["wall_s"]) for r in rows] == [("warm", 9.0), ("cold", 95.0)]
    line, _ = table.azure_line(BASELINE, BASELINE_CHARS)
    chars = 9 * len("1 번") + len("10 번")
    second = 0.000206 + 16 * 0.00000222
    gpu = table.summarize("vllm-l4", rows, BASELINE, BASELINE_CHARS, PRICES, None)
    assert gpu["warm_cost"] == pytest.approx(7.0 * (second + 6.0 / 7.0 * 0.0000131)
                                             + line(chars) * (second + 0.125 * 0.0000131) + chars * 15 / 1e6)
    assert gpu["cold_adds_cost"] == pytest.approx(40.0 * (second + 0.0000131) + 90 * (second + 0.125 * 0.0000131))
    assert (gpu["cold_adds_s"], gpu["cold_load_s"], gpu["failed_blocks"]) == (pytest.approx(86.0), 40.0, None)
    core_seconds = 4 * 0.00000222 + 4 * 0.0000131
    hosted = table.summarize("haiku-cpu", rows, BASELINE, BASELINE_CHARS, PRICES, None)
    assert hosted["warm_cost"] == pytest.approx((7.0 + line(chars)) * core_seconds + chars * 15 / 1e6
                                                + (20000 * 0.10 + 3000 * 0.50) / 1e6)
    assert hosted["cold_adds_cost"] == pytest.approx(130 * core_seconds + (1000 * 0.10 + 100 * 0.50) / 1e6)
    assert (hosted["failed_blocks"], hosted["cut_short"]) == (1, 2)


def _timed(page, problems=10, name="warm", done_s=40.0):
    return {"pass": name, "page": page, "status": "done", "problems": problems, "done_s": done_s}


def test_a_cold_page_is_one_the_timing_command_times_cold_sent_after_the_container_has_had_time_to_stop(tmp_path):
    waits, sent = [], []

    def call(image_bytes, file_name):
        sent.append(file_name)
        return _answer(Path(file_name).stem, 4.0, problems=3 if waits else 2, first_on_container=len(waits) > 0)
    images = _images(tmp_path, "exam_p01", "exam_p02", "exam_p03", "textbook_p01")
    like = [_timed("exam_p01"), _timed("exam_p02"), _timed("exam_p03"), _timed("textbook_p01", problems=2)]
    rows = run.read_route(call, images, ("warm", "cold"), 2, tmp_path / "out", like, sleep=waits.append,
                          say=lambda text: None)
    cold = [r for r in rows if r["pass"] == "cold"]
    assert [r["page"] for r in cold] == ["exam_p01", "exam_p03"]
    assert waits == [routes.SCALEDOWN_S + 25] * 2 and all(r["first_on_container"] for r in cold)
    assert sent[-2:] == ["exam_p01.png", "exam_p03.png"]
    for_the_judge = json.loads((tmp_path / "out" / "jobs" / "exam_p01.json").read_text(encoding="utf-8"))
    assert len(for_the_judge["stages"]["problems"]) == 2


def test_every_route_reads_the_same_pages_cold_whatever_it_made_of_them(tmp_path):
    images = _images(tmp_path, "exam_p01", "exam_p02", "exam_p03", "exam_p04", "textbook_p01")
    timed_cold = [_timed("exam_p02", name="cold"), _timed("exam_p04", name="cold"), _timed("exam_p01")]
    assert [i.stem for i in run.cold_choice(images, timed_cold, 5)] == ["exam_p02", "exam_p04"]
    assert [i.stem for i in run.cold_choice(images, timed_cold, 1)] == ["exam_p02"]
    never_cold = [_timed("exam_p01"), _timed("exam_p02", done_s=366.0), _timed("exam_p03"), _timed("exam_p04")]
    assert [i.stem for i in run.cold_choice(images, never_cold, 2)] == ["exam_p01", "exam_p04"]
    assert [i.stem for i in run.cold_choice(images, [], 2)] == ["exam_p01", "textbook_p01"]


@pytest.mark.parametrize("asked", [0, -1])
def test_no_cold_page_is_sent_when_none_is_asked_for(tmp_path, asked):
    waits = []
    images = _images(tmp_path, "exam_p01", "exam_p02")
    rows = run.read_route(lambda b, n: _answer(Path(n).stem, 4.0), images, ("warm", "cold"), asked,
                          tmp_path / "out", [_timed("exam_p01", name="cold")], sleep=waits.append,
                          say=lambda text: None)
    assert waits == [] and [r["pass"] for r in rows] == ["warm", "warm"]


def test_a_page_the_route_could_not_read_is_recorded_and_the_rest_still_run(tmp_path):
    def call(image_bytes, file_name):
        if file_name == "b.png":
            raise TimeoutError("the container did not start")
        return _answer(Path(file_name).stem, 2.0, ok=file_name != "c.png")
    rows = run.read_route(call, _images(tmp_path, "a", "b", "c", "d"), ("warm",), 0, tmp_path / "run" / "out",
                          say=lambda text: None)
    assert [(r["page"], r["ok"]) for r in rows] == [("a", True), ("b", False), ("c", False), ("d", True)]
    assert rows[1]["error"] == "TimeoutError: the container did not start"
    assert rows[2]["error"] == "ocr_failed: boom"


def test_a_page_the_route_could_not_read_goes_to_the_judge_as_nothing_read(tmp_path, monkeypatch):
    pytest.importorskip("requests")
    from scripts import grade_readings

    def call(image_bytes, file_name):
        if file_name == "b.png":
            raise TimeoutError("the container did not start")
        return _answer(Path(file_name).stem, 2.0, problems=2, ok=file_name != "c.png")
    run.read_route(call, _images(tmp_path, "a", "b", "c"), ("warm",), 0, tmp_path / "run" / "luna-cpu",
                   say=lambda text: None)
    monkeypatch.setattr(grade_readings.meter_run, "run_dir", lambda name: tmp_path / name)
    heard = {page: grade_readings.readings("run", page, "luna-cpu")["pipeline"] for page in "abc"}
    assert heard == {"a": ["1 번", "2 번"], "b": ["(nothing is read aloud for this one)"],
                     "c": ["(nothing is read aloud for this one)"]}


def test_a_run_stopped_between_two_pages_has_already_saved_the_pages_it_read(tmp_path):
    def call(image_bytes, file_name):
        if file_name == "b.png":
            raise KeyboardInterrupt
        return _answer(Path(file_name).stem, 2.0)
    out = tmp_path / "run" / "vllm-l4"
    with pytest.raises(KeyboardInterrupt):
        run.read_route(call, _images(tmp_path, "a", "b"), ("warm",), 0, out, say=lambda text: None)
    assert [r["page"] for r in json.loads((out / "timing.json").read_text(encoding="utf-8"))] == ["a"]
    assert [p.name for p in (out / "jobs").iterdir()] == ["a.json"]


def test_reading_the_cold_pages_again_keeps_the_warm_pages_they_are_compared_with(tmp_path):
    out = tmp_path / "out"
    images = _images(tmp_path, "exam_p01")
    run.read_route(lambda b, n: _answer(Path(n).stem, 9.0), images, ("warm", "cold"), 1, out,
                   sleep=lambda s: None, say=lambda text: None)
    rows = run.read_route(lambda b, n: _answer(Path(n).stem, 3.0), images, ("cold",), 1, out,
                          sleep=lambda s: None, say=lambda text: None)
    assert sorted((r["pass"], r["timings_s"]["ocr"]) for r in rows) == [("cold", 3.0), ("warm", 9.0)]
    assert json.loads((out / "timing.json").read_text(encoding="utf-8")) == rows


def test_a_cold_read_sends_no_page_that_has_no_warm_page_saved_to_compare_it_with(tmp_path):
    out, sent, said = tmp_path / "out", [], []
    images = _images(tmp_path, *[f"exam_p0{i}" for i in range(1, 7)])
    like = [_timed("exam_p02", name="cold"), _timed("exam_p05", name="cold")]

    def call(image_bytes, file_name):
        sent.append(file_name)
        return _answer(Path(file_name).stem, 2.0)
    run.read_route(call, images[:3], ("warm",), 2, out, like, say=lambda text: None)
    sent.clear()
    rows = run.read_route(call, images, ("cold",), 2, out, like, sleep=lambda s: None, say=said.append)
    assert sent == ["exam_p02.png"]
    assert [r["page"] for r in rows if r["pass"] == "cold"] == ["exam_p02"]
    assert [line for line in said if "not sent cold" in line] == [
        "  not sent cold, no warm page saved to compare them with: exam_p05"]


def test_a_page_that_failed_warm_is_not_sent_cold_and_the_wait_for_it_is_not_sat_out(tmp_path):
    sent, said, waits = [], [], []
    images = _images(tmp_path, "exam_p01", "exam_p02", "exam_p03")
    like = [_timed(image.stem, name="cold") for image in images]

    def call(image_bytes, file_name):
        sent.append(file_name)
        if file_name == "exam_p01.png" and len(sent) == 2:
            raise TimeoutError("the container did not start")
        return _answer(Path(file_name).stem, 2.0, ok=file_name != "exam_p03.png")
    rows = run.read_route(call, images, ("warm", "cold"), 3, tmp_path / "out", like, sleep=waits.append,
                          say=said.append)
    assert sent[4:] == ["exam_p02.png"] and len(waits) == 1
    assert [r["page"] for r in rows if r["pass"] == "cold"] == ["exam_p02"]
    assert "  not sent cold, no warm page saved to compare them with: exam_p01, exam_p03" in said


def test_reading_the_warm_pages_again_drops_the_cold_pages_of_the_earlier_read_and_says_so(tmp_path):
    out, said = tmp_path / "out", []
    images = _images(tmp_path, "exam_p01")
    for _ in range(2):
        run.read_route(lambda b, n: _answer(Path(n).stem, 9.0), images, ("warm", "cold"), 1, out,
                       sleep=lambda s: None, say=said.append)
    assert not any("--pass cold" in line for line in said)
    rows = run.read_route(lambda b, n: _answer(Path(n).stem, 3.0), images, ("warm",), 1, out, say=said.append)
    assert [(r["pass"], r["timings_s"]["ocr"]) for r in rows] == [("warm", 3.0)]
    assert json.loads((out / "timing.json").read_text(encoding="utf-8")) == rows
    assert sum("--pass cold" in line for line in said) == 1
    run.read_route(lambda b, n: _answer(Path(n).stem, 3.0), images, ("warm",), 1, out, say=said.append)
    assert sum("--pass cold" in line for line in said) == 1


def _whole(out, first):
    return (json.loads((out / "timing.json").read_text(encoding="utf-8")) == first
            and sorted(p.name for p in (out / "jobs").iterdir()) == ["a.json", "b.json"]
            and json.loads((out / "asked.json").read_text(encoding="utf-8")) == ["a", "b"])


def test_a_second_read_cut_off_in_its_first_page_keeps_the_first_read_whole(tmp_path):
    out = tmp_path / "run" / "vllm-l4"
    images = _images(tmp_path, "a", "b")
    first = run.read_route(lambda b, n: _answer(Path(n).stem, 2.0), images, ("warm", "cold"), 1, out,
                           sleep=lambda s: None, say=lambda text: None)
    assert _whole(out, first)

    def cut_off_in_the_first_page(image_bytes, file_name):
        if file_name == "a.png":
            raise KeyboardInterrupt
        return _answer(Path(file_name).stem, 3.0)
    with pytest.raises(KeyboardInterrupt):
        run.read_route(cut_off_in_the_first_page, images[:1], ("warm",), 0, out, say=lambda text: None)
    assert _whole(out, first)


def test_a_second_read_told_to_stop_before_its_first_page_is_back_keeps_the_first_read_whole(tmp_path):
    out, sent = tmp_path / "run" / "vllm-l4", []
    images = _images(tmp_path, "a", "b")
    first = run.read_route(lambda b, n: _answer(Path(n).stem, 2.0), images, ("warm",), 0, out, say=lambda text: None)

    def call(image_bytes, file_name):
        sent.append(file_name)
        return _answer(Path(file_name).stem, 3.0)
    for told in (lambda: bool(sent), lambda: True):
        assert run.read_route(call, images[:1], ("warm", "cold"), 1, out, sleep=lambda s: None,
                              say=lambda text: None, stopped=told) == []
        assert sent == ["question_1.png"] and _whole(out, first)


def test_a_route_told_to_stop_before_it_has_sent_anything_sends_nothing(tmp_path):
    sent = []
    assert run.read_route(lambda b, n: sent.append(n), _images(tmp_path, "a"), ("warm", "cold"), 1, tmp_path / "out",
                          sleep=sent.append, say=lambda text: None, stopped=lambda: True) == []
    assert sent == [] and not (tmp_path / "out" / "timing.json").exists()


def test_a_route_told_to_stop_sends_no_page_after_the_one_it_has(tmp_path):
    sent, out = [], tmp_path / "run" / "vllm-l4"

    def call(image_bytes, file_name):
        sent.append(file_name)
        return _answer(Path(file_name).stem, 2.0)
    rows = run.read_route(call, _images(tmp_path, "a", "b", "c"), ("warm", "cold"), 2, out,
                          sleep=lambda s: None, say=lambda text: None, stopped=lambda: "b.png" in sent)
    assert sent == ["question_1.png", "a.png", "b.png"]
    assert [(r["pass"], r["page"]) for r in rows] == [("warm", "a"), ("warm", "b")]
    assert json.loads((out / "timing.json").read_text(encoding="utf-8")) == rows


def test_a_route_told_to_stop_during_its_last_warm_page_does_not_wait_for_its_container_to_go(tmp_path):
    sent, waits, said = [], [], []

    def call(image_bytes, file_name):
        sent.append(file_name)
        return _answer(Path(file_name).stem, 2.0)
    rows = run.read_route(call, _images(tmp_path, "a", "b"), ("warm", "cold"), 2, tmp_path / "run" / "vllm-l4",
                          sleep=waits.append, say=said.append, stopped=lambda: "b.png" in sent)
    assert sent == ["question_1.png", "a.png", "b.png"] and waits == []
    assert [r["page"] for r in rows] == ["a", "b"] and not any("waiting" in line for line in said)


def test_a_route_told_to_stop_while_it_waits_for_its_container_to_go_sends_no_cold_page(tmp_path):
    sent, waits, out = [], [], tmp_path / "run" / "vllm-l4"

    def call(image_bytes, file_name):
        sent.append(file_name)
        return _answer(Path(file_name).stem, 2.0)
    rows = run.read_route(call, _images(tmp_path, "a", "b"), ("warm", "cold"), 2, out,
                          sleep=waits.append, say=lambda text: None, stopped=lambda: bool(waits))
    assert sent == ["question_1.png", "a.png", "b.png"] and waits == [run.GONE_AFTER_S]
    assert [r["pass"] for r in rows] == ["warm", "warm"]


def _cold_read(tmp_path, containers, stopped=lambda waits: False):
    sent, waits, said = [], [], []

    def call(image_bytes, file_name):
        sent.append(file_name)
        return _answer(Path(file_name).stem, 2.0)
    rows = run.read_route(call, _images(tmp_path, "a"), ("warm", "cold"), 1, tmp_path / "run" / "vllm-l4",
                          sleep=waits.append, say=said.append, stopped=lambda: stopped(waits),
                          containers=lambda: containers(waits))
    return sent, waits, said, rows


def test_a_cold_page_is_not_sent_while_the_route_still_has_a_container(tmp_path):
    asked = []

    def containers(waits):
        asked.append(len(waits))
        return [1, None, 0][len(asked) - 1]
    sent, waits, said, rows = _cold_read(tmp_path, containers)
    assert waits == [run.GONE_AFTER_S, run.STILL_UP_S, run.STILL_UP_S] and asked == [1, 2, 3]
    assert sent == ["question_1.png", "a.png", "a.png"] and [r["pass"] for r in rows] == ["warm", "cold"]
    assert not any("still has a container" in line for line in said)


def test_a_route_whose_container_never_stops_is_sent_its_cold_page_after_ten_minutes_and_named(tmp_path):
    sent, waits, said, rows = _cold_read(tmp_path, lambda waits: 1)
    assert waits[0] == run.GONE_AFTER_S and set(waits[1:]) == {run.STILL_UP_S}
    assert run.GONE_LIMIT_S == 600 <= sum(waits) < run.GONE_LIMIT_S + run.STILL_UP_S
    assert [line for line in said if "still has a container" in line] == [
        f"  still has a container after {sum(waits)} s: the page is sent, and is a cold start only if it "
        "starts a new one"]
    assert sent[-1] == "a.png" and [r["pass"] for r in rows] == ["warm", "cold"]


def test_a_route_told_to_stop_while_its_container_is_still_up_is_not_asked_again_and_sends_no_cold_page(tmp_path):
    asked = []
    sent, waits, said, rows = _cold_read(tmp_path, lambda waits: asked.append(len(waits)) or 1,
                                         stopped=lambda waits: len(waits) >= 3)
    assert waits == [run.GONE_AFTER_S, run.STILL_UP_S, run.STILL_UP_S] and asked == [1, 2]
    assert sent == ["question_1.png", "a.png"] and [r["pass"] for r in rows] == ["warm"]


def _stopped_by_hand(monkeypatch, tmp_path, argv, call, when, say=lambda text: None, reads=None):
    reads = [] if reads is None else reads

    class Pool(run.ThreadPoolExecutor):
        def submit(self, fn, *args):
            read = super().submit(fn, *args)
            reads.append(read)
            if len(reads) == 1:
                def ctrl_c_while_main_waits(timeout=None):
                    when()
                    raise KeyboardInterrupt
                read.result = ctrl_c_while_main_waits
            return read
    monkeypatch.setattr(run, "ThreadPoolExecutor", Pool)
    monkeypatch.setattr(run, "remote_call", lambda route: lambda b, name: call(route, name))
    monkeypatch.setattr(run, "say_it", say)
    monkeypatch.setattr(run, "ROOT", tmp_path)
    monkeypatch.setattr("sys.argv", ["run", "--run", "r", *argv])
    with pytest.raises(SystemExit) as stopped:
        run.main()
    return str(stopped.value)


def _saved(tmp_path, route):
    rows = json.loads((tmp_path / "work" / "metering" / "r" / route / "timing.json").read_text(encoding="utf-8"))
    return [(r["pass"], r["page"]) for r in rows]


def test_ctrl_c_lets_each_route_finish_the_page_it_has_and_no_route_begins_after_it(tmp_path, monkeypatch):
    sent, reads, both_have_a_page, told_to_stop = [], [], threading.Barrier(3), threading.Event()

    def call(route, file_name):
        sent.append((route, file_name))
        if file_name == "b.png":
            both_have_a_page.wait(20)
            assert told_to_stop.wait(20)
        return _answer(Path(file_name).stem, 2.0)

    def say(text):
        if text.startswith("stopping"):
            told_to_stop.set()
            wait(reads, timeout=20)
    images = _images(tmp_path, "a", "b", "c")
    argv = ["--routes", "native-t4,vllm-l4,vllm-a10", "--at-once", "2", "--pages", str(images[0].parent)]
    why = _stopped_by_hand(monkeypatch, tmp_path, argv, call, lambda: both_have_a_page.wait(20), say, reads)
    assert len(reads) == 3 and not any(read.cancelled() for read in reads)
    assert "stopped by hand; never started: vllm-a10." in why and f"modal app stop {routes.APP}" in why
    assert sorted(sent) == sorted((route, name) for route in ("native-t4", "vllm-l4")
                                  for name in ("question_1.png", "a.png", "b.png"))
    assert _saved(tmp_path, "native-t4") == _saved(tmp_path, "vllm-l4") == [("warm", "a"), ("warm", "b")]
    assert not (tmp_path / "work" / "metering" / "r" / "vllm-a10").exists()


def test_a_run_stopped_by_hand_says_so_only_once_the_page_each_route_had_is_saved(tmp_path, monkeypatch):
    has_a_page, told_to_stop = threading.Event(), threading.Event()

    def call(route, file_name):
        if file_name == "a.png":
            has_a_page.set()
            assert told_to_stop.wait(20)
            time.sleep(0.3)
        return _answer(Path(file_name).stem, 2.0)

    def say(text):
        if text.startswith("stopping"):
            told_to_stop.set()
    images = _images(tmp_path, "a")
    why = _stopped_by_hand(monkeypatch, tmp_path, ["--routes", "native-t4", "--pass", "warm",
                                                    "--pages", str(images[0].parent)],
                           call, lambda: has_a_page.wait(20), say)
    assert why.startswith("stopped by hand. The pages read so far are saved.")
    assert _saved(tmp_path, "native-t4") == [("warm", "a")]


def test_a_run_stopped_by_hand_does_not_sit_out_the_wait_for_a_container_to_go(tmp_path, monkeypatch):
    sent, waits, slept, in_the_wait, read_route = [], [], [], threading.Event(), run.read_route

    def call(route, file_name):
        sent.append(file_name)
        return _answer(Path(file_name).stem, 2.0)

    def watched(*args, **more):
        sleep = more.get("sleep", run.time.sleep)

        def wait_for_the_container_to_go(seconds):
            waits.append(seconds)
            in_the_wait.set()
            sleep(seconds)
        return read_route(*args, **{**more, "sleep": wait_for_the_container_to_go})
    images = _images(tmp_path, "a")
    monkeypatch.setattr(run, "read_route", watched)
    monkeypatch.setattr(run.time, "sleep", slept.append)
    _stopped_by_hand(monkeypatch, tmp_path, ["--routes", "native-t4", "--cold-pages", "1",
                                             "--pages", str(images[0].parent)],
                     call, lambda: in_the_wait.wait(20))
    assert sent == ["question_1.png", "a.png"] and waits == [run.GONE_AFTER_S] and slept == []
    assert _saved(tmp_path, "native-t4") == [("warm", "a")]


def test_a_page_that_fails_on_a_second_read_does_not_keep_the_first_reads_answer_for_the_judge(tmp_path):
    out, said = tmp_path / "run" / "vllm-l4", []
    images = _images(tmp_path, "a", "b")
    run.read_route(lambda b, n: _answer(Path(n).stem, 2.0), images, ("warm",), 0, out, say=said.append)
    assert sorted(p.name for p in (out / "jobs").iterdir()) == ["a.json", "b.json"]
    assert not any("judge" in line for line in said)
    (tmp_path / "run" / "judge-vllm-l4").mkdir()
    run.read_route(lambda b, n: _answer(Path(n).stem, 2.0, ok=n != "b.png"), images, ("warm",), 0, out,
                   say=said.append)
    assert json.loads((out / "jobs" / "b.json").read_text(encoding="utf-8")) == {"stages": {}}
    assert any("judge-vllm-l4" in line and "delete it" in line for line in said)


def test_a_page_that_is_not_sent_on_a_second_read_has_no_answer_left_for_the_judge(tmp_path):
    out = tmp_path / "run" / "vllm-l4"
    images = _images(tmp_path, "a", "b")
    run.read_route(lambda b, n: _answer(Path(n).stem, 2.0), images, ("warm",), 0, out, say=lambda text: None)
    run.read_route(lambda b, n: _answer(Path(n).stem, 2.0), images[:1], ("cold",), 1, out,
                   sleep=lambda s: None, say=lambda text: None)
    assert sorted(p.name for p in (out / "jobs").iterdir()) == ["a.json", "b.json"]
    run.read_route(lambda b, n: _answer(Path(n).stem, 2.0), images[:1], ("warm",), 0, out, say=lambda text: None)
    assert sorted(p.name for p in (out / "jobs").iterdir()) == ["a.json"]


def test_a_route_that_cannot_be_reached_on_a_second_read_keeps_the_first_reads_answers(tmp_path):
    out = tmp_path / "run" / "vllm-l4"
    images = _images(tmp_path, "a")
    run.read_route(lambda b, n: _answer(Path(n).stem, 2.0), images, ("warm",), 0, out, say=lambda text: None)

    def gone(image_bytes, file_name):
        raise RuntimeError("no such app")
    with pytest.raises(run.RouteNotRead):
        run.read_route(gone, images, ("warm",), 0, out, say=lambda text: None)
    assert [p.name for p in (out / "jobs").iterdir()] == ["a.json"]
    assert [r["page"] for r in json.loads((out / "timing.json").read_text(encoding="utf-8"))] == ["a"]


def test_a_run_that_cannot_reach_the_route_stops_before_any_page_is_sent(tmp_path):
    sent = []

    def call(image_bytes, file_name):
        sent.append(file_name)
        raise RuntimeError("no such app")
    with pytest.raises(run.RouteNotRead, match="no such app"):
        run.read_route(call, _images(tmp_path, "a"), ("warm",), 0, tmp_path / "out", say=lambda text: None)
    assert sent == ["question_1.png"]


def test_each_route_waits_for_its_own_containers_to_go(tmp_path, monkeypatch):
    seen, looked_up = {}, []

    def read_route(call, images, passes, cold_pages, out_dir, like, **more):
        seen[Path(out_dir).name] = (looked_up[:], more["containers"](), more["containers"]())
        return []

    def remote_containers(route):
        looked_up.append(route)
        return lambda: {"native-t4": 1, "vllm-l4": 0}[route]
    images = _images(tmp_path, "a")
    monkeypatch.setattr(run, "read_route", read_route)
    monkeypatch.setattr(run, "remote_call", lambda route: None)
    monkeypatch.setattr(run, "remote_containers", remote_containers)
    monkeypatch.setattr(run, "ROOT", tmp_path)
    monkeypatch.setattr("sys.argv", ["run", "--run", "r", "--routes", "native-t4,vllm-l4",
                                     "--pages", str(images[0].parent)])
    run.main()
    assert seen == {"native-t4": ([], 1, 1), "vllm-l4": (["native-t4", "native-t4"], 0, 0)}


def test_a_route_whose_first_page_fails_is_named_when_it_fails_and_every_other_route_is_still_read(
        tmp_path, monkeypatch, capsys):
    sent = []

    def remote_call(route):
        def call(image_bytes, file_name):
            sent.append((route, file_name))
            if route == "vllm-l4":
                raise RuntimeError("the container did not start")
            return _answer(Path(file_name).stem, 2.0, ok=(route, file_name) != ("haiku-cpu", "exam_p02.png"))
        return call
    images = _images(tmp_path, "exam_p01", "exam_p02")
    monkeypatch.setattr(run, "remote_call", remote_call)
    monkeypatch.setattr(run, "ROOT", tmp_path)
    monkeypatch.setattr("sys.argv", ["run", "--run", "r", "--routes", "native-t4,vllm-l4,vllm-a10,haiku-cpu",
                                     "--pages", str(images[0].parent), "--pass", "warm"])
    with pytest.raises(SystemExit, match="not read: vllm-l4"):
        run.main()
    assert [route for route, name in sent if name == "exam_p01.png"] == ["native-t4", "vllm-a10", "haiku-cpu"]
    out, err = capsys.readouterr()
    named = "vllm-l4: the first page did not come back: RuntimeError: the container did not start"
    assert named in err and err.index(named) < err.index("vllm-a10: 2 page(s), warm")
    assert out.splitlines() == ["native-t4: 2 page(s) on file, 0 failed", "vllm-a10: 2 page(s) on file, 0 failed",
                                "haiku-cpu: 2 page(s) on file, 1 failed"]
    assert not (tmp_path / "work" / "metering" / "r" / "vllm-l4" / "timing.json").exists()


def test_only_speech_that_would_be_sent_to_azure_is_counted_as_billable():
    stages = {"problems": [
        {"speech": {"ssml": "<speak><voice name='v'>가나<break time='1s'/></voice></speak>", "strict_ok": True}},
        {"speech": {"ssml": "<speak>다라마</speak>", "strict_ok": False}},
        {"speech": {"ssml": None, "strict_ok": True}}]}
    assert run.billable_chars(stages) == len("가나<break time='1s'/>")
    assert run.billable_chars({"speech": {"ssml": "<speak>글</speak>", "strict_ok": True}}) == 1


BASELINE = [
    {"page": "exam_p01", "problems": 10, "done_s": 42.0, "stages_s": {"ocr": 30.0, "speech": 1.6, "tts": 4.0}},
    {"page": "exam_p02", "problems": 9, "done_s": 366.0, "stages_s": {"ocr": 138.0, "speech": 2.0, "tts": 216.0}},
    {"page": "textbook_p01", "problems": 2, "done_s": 20.0, "stages_s": {"ocr": 12.0, "speech": 0.5, "tts": 1.0}},
]
BASELINE_CHARS = {"exam_p01": 8000, "exam_p02": 60000, "textbook_p01": 2000}


def _row(page, ocr_s, name="warm", **more):
    return {"pass": name, "page": page, "ok": True, "wall_s": ocr_s + 2, "seconds": ocr_s + 1, "cpu_s": ocr_s + 1,
            "timings_s": {"ocr": ocr_s, "speech": 0.5}, "azure_chars": BASELINE_CHARS[page],
            "first_on_container": name == "cold", "load_s": {"total": 40.0}, **more}


def test_azure_seconds_follow_the_baselines_normal_pages_not_its_looped_one():
    line, fitted_up_to = table.azure_line(BASELINE, BASELINE_CHARS)
    assert line(8000) == pytest.approx(4.0) and line(2000) == pytest.approx(1.0)
    assert line(60000) == pytest.approx(30.0) and fitted_up_to == 8000
    two = [{"page": "a", "stages_s": {"tts": 3.0}}, {"page": "b", "stages_s": {"tts": 5.0}}]
    line, _ = table.azure_line(two, {"a": 1000, "b": 2000})
    assert line(500) == pytest.approx(2.0) and line(0) == 0.0


def test_the_page_time_is_this_routes_ocr_and_speech_on_what_such_a_page_usually_spends_elsewhere():
    rows = [_row("exam_p01", 6.0), _row("exam_p02", 7.0, azure_chars=8000), _row("textbook_p01", 2.0)]
    s = table.summarize("vllm-l4", rows, BASELINE, BASELINE_CHARS, PRICES, None)
    assert (s["ocr_median_exam"], s["ocr_worst"], s["pages"], s["sent"]) == (6.0, 7.0, 3, 3)
    usual = 42.0 - 35.6
    assert table.rest_of_a_page(BASELINE, {"exam_p01", "exam_p02"}) == {
        True: pytest.approx(usual), False: pytest.approx(20.0 - 13.5)}
    assert s["done_median_exam"] == pytest.approx(usual + 6.0 + 0.5 + 4.0)
    assert s["done_worst"] == pytest.approx(usual + 7.0 + 0.5 + 4.0)
    rendered = table.render([s]).splitlines()
    assert rendered[0] == ("| route | pages read | OCR s, median exam page | OCR s, worst page | "
                           "done s (est.), median exam page | done s (est.), worst page | "
                           "cold start adds s (load), pages | $ per page, warm | cold start adds $ | correct | "
                           "anchor | failed pages / blocks / cut off |")
    assert rendered[2].startswith("| vllm-l4 | 3 of 3 | 6.0 | 7.0 | 16.9 | 17.9 |  | $0.")
    slow_textbook = table.summarize("vllm-l4", rows[:2] + [_row("textbook_p01", 40.0)], BASELINE, BASELINE_CHARS,
                                    PRICES, None)
    assert slow_textbook["done_worst"] == pytest.approx((20.0 - 13.5) + 40.0 + 0.5 + 1.0)
    assert slow_textbook["ocr_worst"] == 40.0 and slow_textbook["ocr_median_exam"] == 6.0
    assert s["correct"] is None and s["cold_adds_s"] is None and s["cold_adds_cost"] is None
    assert s["beyond_the_line"] == [] and s["not_read"] == []
    assert (s["not_estimated"], s["exam_not_estimated"]) == (0, 0)
    unknown = {**_row("exam_p01", 50.0), "page": "not_in_the_baseline"}
    more = table.summarize("vllm-l4", rows + [unknown], BASELINE, BASELINE_CHARS, PRICES, None)
    assert more["ocr_worst"] == 50.0 and more["done_worst"] == s["done_worst"]
    assert (more["not_estimated"], more["exam_not_estimated"], more["beyond_the_line"]) == (1, 0, [])


def test_no_time_is_estimated_for_a_page_with_far_more_to_say_than_the_azure_line_was_fitted_to():
    rows = [_row("exam_p01", 6.0), _row("exam_p02", 7.0), _row("textbook_p01", 2.0)]
    s = table.summarize("vllm-l4", rows, BASELINE, BASELINE_CHARS, PRICES, None)
    usual = 42.0 - 35.6
    assert s["beyond_the_line"] == ["exam_p02"] and (s["not_estimated"], s["exam_not_estimated"]) == (1, 1)
    assert s["done_worst"] == s["done_median_exam"] == pytest.approx(usual + 6.0 + 0.5 + 4.0)
    assert "| 6.0 | 7.0 | 16.9 (1 not est.) | 16.9 (1 not est.) |" in table.render([s])
    assert "- vllm-l4: no done s (est.) for exam_p02: more Azure characters" in table.under_the_table([s])
    just_inside = [_row("exam_p01", 6.0), _row("exam_p02", 7.0, azure_chars=12000)]
    assert table.summarize("vllm-l4", just_inside, BASELINE, BASELINE_CHARS, PRICES, None)["not_estimated"] == 0
    just_beyond = [_row("exam_p01", 6.0), _row("exam_p02", 7.0, azure_chars=12001)]
    assert table.summarize("vllm-l4", just_beyond, BASELINE, BASELINE_CHARS, PRICES, None)["not_estimated"] == 1


def test_every_row_is_over_the_pages_that_all_the_routes_read():
    failed = {"pass": "warm", "page": "exam_p02", "ok": False, "error": "ocr_failed: boom", "wall_s": 3.0}
    runs = {"vllm-l4": [_row("exam_p01", 6.0), _row("exam_p02", 30.0, azure_chars=8000), _row("textbook_p01", 2.0)],
            "haiku-cpu": [_row("exam_p01", 9.0), failed, _row("textbook_p01", 3.0)],
            "luna-cpu": [{**failed, "page": page} for page in ("exam_p01", "exam_p02", "textbook_p01")]}
    everyone = table.read_by_all(runs.values())
    assert everyone == {"exam_p01", "textbook_p01"}
    rows = [table.summarize(route, rows, BASELINE, BASELINE_CHARS, PRICES, None, only=everyone)
            for route, rows in runs.items()]
    assert [(s["pages"], s["sent"], s["compared"], s["ocr_worst"], s["failed_pages"]) for s in rows] == [
        (3, 3, 2, 6.0, 0), (2, 3, 2, 9.0, 1), (0, 3, 0, None, 3)]
    alone = table.summarize("vllm-l4", runs["vllm-l4"], BASELINE, BASELINE_CHARS, PRICES, None)
    assert alone["ocr_worst"] == 30.0 and alone["warm_cost"] > rows[0]["warm_cost"] and alone["left_out"] == []
    assert rows[0]["left_out"] == ["exam_p02"] and rows[1]["left_out"] == []
    text = table.render(rows)
    assert "| vllm-l4 | 3 of 3 | 6.0 | 6.0 |" in text and "| haiku-cpu | 2 of 3 | 9.0 | 9.0 |" in text
    assert "| luna-cpu | 0 of 3 |  |  |  |  |  |  |  |  |  | 3 / 0 / 0 |" in text
    assert ("- the OCR, done and $ per page columns are over the 2 page(s) every route above read; "
            "left out of them: exam_p02") in table.under_the_table(rows).splitlines()
    assert table.read_by_all([]) == set() and table.read_by_all([runs["luna-cpu"]]) == set()


def test_a_cold_page_is_compared_with_the_same_page_warm_even_when_another_route_did_not_read_it():
    rows = [_row("exam_p01", 6.0), _row("exam_p02", 7.0, azure_chars=8000),
            _row("exam_p02", 7.0, name="cold", wall_s=99.0)]
    s = table.summarize("vllm-l4", rows, BASELINE, BASELINE_CHARS, PRICES, None, only={"exam_p01"})
    assert (s["cold_pages"], s["cold_adds_s"]) == (1, pytest.approx(99.0 - 9.0))


def _spoken(chars):
    return {"stages": {"speech": {"ssml": "<speak>" + "가" * chars + "</speak>", "strict_ok": True}}}


THREE_PAGES = ["exam_p01", "exam_p02", "textbook_p01"]


def _graded(run_dir, route, readings, summary):
    (run_dir / route / "jobs").mkdir(parents=True, exist_ok=True)
    (run_dir / f"judge-{route}").mkdir(exist_ok=True)
    for page, heard in readings.items():
        (run_dir / route / "jobs" / f"{page}.json").write_text(json.dumps({"stages": {"problems": [
            {"label": str(i), "speech": {"text": text, "strict_ok": True}} for i, text in enumerate(heard, 1)]}}),
            encoding="utf-8")
        (run_dir / f"judge-{route}" / f"{page}.json").write_text(json.dumps({"page": page, "readings": heard}),
                                                                  encoding="utf-8")
    (run_dir / f"judge-{route}" / "summary.json").write_text(json.dumps(summary), encoding="utf-8")


def test_the_table_command_reads_each_routes_pages_its_judge_and_the_baseline_from_their_files(
        tmp_path, monkeypatch, capsys):
    run_dir = tmp_path / "work" / "metering" / "r"
    failed = {"pass": "warm", "page": "exam_p02", "ok": False, "error": "ocr_failed: boom", "wall_s": 3.0}
    saved = {"vllm-l4": [_row("exam_p01", 6.0), _row("exam_p02", 30.0, azure_chars=8000), _row("textbook_p01", 2.0)],
             "haiku-cpu": [_row("exam_p01", 9.0), failed, _row("textbook_p01", 3.0)]}
    for route, rows in saved.items():
        (run_dir / route).mkdir(parents=True)
        (run_dir / route / "timing.json").write_text(json.dumps(rows), encoding="utf-8")
    _graded(run_dir, "haiku-cpu", {page: ["일 번"] for page in THREE_PAGES},
            {"pages": 3, "problems": 140, "counts": {"pipeline": {"correct": 101}, "haiku": {"correct": 118}}})
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps({"rows": BASELINE + [
        {"pass": "cold", "page": "exam_p01", "problems": 10, "done_s": 140.0,
         "stages_s": {"ocr": 30.0, "speech": 1.6, "tts": 99.0}}]}), encoding="utf-8")
    answers = tmp_path / "answers"
    answers.mkdir()
    for page, chars in BASELINE_CHARS.items():
        (answers / f"{page}.json").write_text(json.dumps(_spoken(chars)), encoding="utf-8")
    assert table.baseline_billable_chars(answers) == BASELINE_CHARS
    monkeypatch.setattr(table.grade_readings.meter_run, "run_dir", lambda name: tmp_path / "work" / "metering" / name)
    monkeypatch.setattr("sys.argv", ["table", "--run", "r", "--routes", "vllm-l4,haiku-cpu,vllm-a10",
                                     "--baseline", str(baseline), "--baseline-answers", str(answers)])
    table.main()
    out = capsys.readouterr().out
    usual = 42.0 - 35.6
    assert f"| vllm-l4 | 3 of 3 | 6.0 | 6.0 | {usual + 6.0 + 0.5 + 4.0:.1f} | {usual + 6.0 + 0.5 + 4.0:.1f} |" in out
    assert f"| haiku-cpu | 2 of 3 | 9.0 | 9.0 | {usual + 9.0 + 0.5 + 4.0:.1f} |" in out
    assert "| 101 of 140 | 118 | 1 / 0 / 0 |" in out
    assert "- haiku-cpu did not read exam_p02 (warm): ocr_failed: boom" in out
    assert "over the 2 page(s) every route above read; left out of them: exam_p02" in out
    assert "- no page read yet: vllm-a10" in out and out.rstrip().endswith(table.NOTES.rstrip())
    monkeypatch.setattr("sys.argv", ["table", "--run", "nothing-here"])
    with pytest.raises(SystemExit, match="no route has been read yet"):
        table.main()


def _table_of(tmp_path, monkeypatch, capsys, saved, asked=None, routes="vllm-l4,vllm-a10"):
    run_dir = tmp_path / "work" / "metering" / "r"
    for route, rows in saved.items():
        (run_dir / route).mkdir(parents=True, exist_ok=True)
        (run_dir / route / "timing.json").write_text(json.dumps(rows), encoding="utf-8")
    for route, pages in (asked or {}).items():
        (run_dir / route / "asked.json").write_text(json.dumps(pages), encoding="utf-8")
    baseline, answers = tmp_path / "baseline.json", tmp_path / "answers"
    baseline.write_text(json.dumps({"rows": BASELINE}), encoding="utf-8")
    answers.mkdir(exist_ok=True)
    for page, chars in BASELINE_CHARS.items():
        (answers / f"{page}.json").write_text(json.dumps(_spoken(chars)), encoding="utf-8")
    monkeypatch.setattr(table.grade_readings.meter_run, "run_dir", lambda name: tmp_path / "work" / "metering" / name)
    monkeypatch.setattr("sys.argv", ["table", "--run", "r", "--routes", routes,
                                     "--baseline", str(baseline), "--baseline-answers", str(answers)])
    table.main()
    return capsys.readouterr().out


def test_a_route_whose_read_was_cut_short_is_named_and_does_not_cut_the_other_rows_down_to_its_pages(
        tmp_path, monkeypatch, capsys):
    whole = [_row("exam_p01", 6.0), _row("exam_p02", 30.0), _row("textbook_p01", 2.0)]
    out = _table_of(tmp_path, monkeypatch, capsys, {"vllm-l4": whole, "vllm-a10": [_row("exam_p01", 9.0)]},
                    {"vllm-l4": THREE_PAGES, "vllm-a10": THREE_PAGES})
    assert "| vllm-l4 | 3 of 3 | 6.0 | 30.0 |" in out and "| vllm-a10 | 1 of 3 | 9.0 | 9.0 |" in out
    assert "- vllm-a10 has 1 page(s) saved and its last read was asked for 3: the read was cut short" in out
    assert "vllm-l4 has" not in out and "left out of them" not in out


def test_a_route_sent_fewer_pages_than_another_is_named_and_does_not_cut_the_other_rows_down_to_its_pages(
        tmp_path, monkeypatch, capsys):
    whole = [_row("exam_p01", 6.0), _row("exam_p02", 30.0), _row("textbook_p01", 2.0)]
    saved = {"vllm-l4": whole, "vllm-a10": [_row("exam_p01", 9.0)]}
    _graded(tmp_path / "work" / "metering" / "r", "vllm-a10", {"exam_p01": ["일 번"]},
            {"pages": 1, "problems": 10, "counts": {"pipeline": {"correct": 7}, "haiku": {"correct": 9}}})
    for asked in (None, {"vllm-l4": THREE_PAGES, "vllm-a10": ["exam_p01"]}):
        out = _table_of(tmp_path, monkeypatch, capsys, saved, asked)
        assert "| vllm-l4 | 3 of 3 | 6.0 | 30.0 |" in out and "| vllm-a10 | 1 of 3 | 9.0 | 9.0 |" in out
        assert "| 7 of 10, 1 pages | 9 |" in out
        assert ("- vllm-a10 was not sent exam_p02, textbook_p01, which another route in the table was asked to read. "
                "Its row is over the pages it has, and the other rows are not cut down to them") in out.splitlines()
        assert "page(s) saved" not in out and "left out of them" not in out
    alone = _table_of(tmp_path, monkeypatch, capsys, saved, routes="vllm-a10")
    assert "| vllm-a10 | 1 of 1 | 9.0 | 9.0 |" in alone and "was not sent" not in alone
    assert "| 7 of 10 | 9 |" in alone


def test_a_page_read_only_cold_is_not_a_page_of_the_warm_read(tmp_path, monkeypatch, capsys):
    rows = [_row("exam_p01", 6.0), _row("exam_p02", 7.0, name="cold")]
    out = _table_of(tmp_path, monkeypatch, capsys, {"vllm-l4": rows}, {"vllm-l4": ["exam_p01"]}, routes="vllm-l4")
    assert "| vllm-l4 | 1 of 1 | 6.0 | 6.0 |" in out and "page(s) saved" not in out
    out = _table_of(tmp_path, monkeypatch, capsys, {"vllm-l4": rows}, {"vllm-l4": ["exam_p01", "exam_p02"]},
                    routes="vllm-l4")
    assert "| vllm-l4 | 1 of 2 | 6.0 | 6.0 |" in out
    assert "- vllm-l4 has 1 page(s) saved and its last read was asked for 2: the read was cut short" in out


def test_when_every_read_was_cut_short_the_rows_are_over_the_pages_they_all_have(tmp_path, monkeypatch, capsys):
    out = _table_of(tmp_path, monkeypatch, capsys,
                    {"vllm-l4": [_row("exam_p01", 6.0), _row("exam_p02", 30.0)],
                     "vllm-a10": [_row("exam_p01", 9.0), _row("textbook_p01", 2.0)]},
                    {"vllm-l4": THREE_PAGES, "vllm-a10": THREE_PAGES})
    assert "| vllm-l4 | 2 of 3 | 6.0 | 6.0 |" in out and "| vllm-a10 | 2 of 3 | 9.0 | 9.0 |" in out
    assert "over the 1 page(s) every route above read; left out of them: exam_p02, textbook_p01" in out


def test_when_no_read_was_whole_no_line_says_the_other_rows_are_not_cut_down(tmp_path, monkeypatch, capsys):
    out = _table_of(tmp_path, monkeypatch, capsys,
                    {"vllm-l4": [_row("exam_p01", 6.0), _row("exam_p02", 30.0)], "vllm-a10": [_row("exam_p01", 9.0)]},
                    {"vllm-l4": THREE_PAGES, "vllm-a10": THREE_PAGES})
    assert "| vllm-l4 | 2 of 3 | 6.0 | 6.0 |" in out
    assert "- vllm-l4 has 2 page(s) saved and its last read was asked for 3: the read was cut short" in out.splitlines()
    assert "not cut down" not in out
    assert "over the 1 page(s) every route above read; left out of them: exam_p02" in out
    out = _table_of(tmp_path, monkeypatch, capsys,
                    {"vllm-l4": [_row("exam_p01", 6.0), _row("exam_p02", 30.0)],
                     "vllm-a10": [_row("exam_p02", 9.0), _row("textbook_p01", 2.0)]},
                    {"vllm-l4": ["exam_p01", "exam_p02"], "vllm-a10": ["exam_p02", "textbook_p01"]})
    assert "- vllm-l4 was not sent textbook_p01, which another route in the table was asked to read" in out.splitlines()
    assert "not cut down" not in out


def test_what_a_read_was_asked_for_is_saved_with_its_first_page_and_only_by_a_warm_read(tmp_path):
    out = tmp_path / "run" / "vllm-l4"

    def asked():
        return json.loads((out / "asked.json").read_text(encoding="utf-8"))
    run.read_route(lambda b, n: _answer(Path(n).stem, 2.0), _images(tmp_path, "a"), ("warm",), 0, out,
                   say=lambda text: None)
    assert asked() == ["a"]
    with pytest.raises(run.RouteNotRead):
        run.read_route(lambda b, n: _answer(Path(n).stem, 2.0, ok=False), _images(tmp_path, "a", "b", "c"),
                       ("warm",), 0, out, say=lambda text: None)
    run.read_route(lambda b, n: _answer(Path(n).stem, 2.0), _images(tmp_path, "a", "b"), ("cold",), 1, out,
                   sleep=lambda s: None, say=lambda text: None)
    assert asked() == ["a"]

    def cut_off_in_the_second_page(image_bytes, file_name):
        if file_name == "b.png":
            raise KeyboardInterrupt
        return _answer(Path(file_name).stem, 2.0)
    with pytest.raises(KeyboardInterrupt):
        run.read_route(cut_off_in_the_second_page, _images(tmp_path, "a", "b", "c"), ("warm",), 0, out,
                       say=lambda text: None)
    assert asked() == ["a", "b", "c"]
    assert [r["page"] for r in json.loads((out / "timing.json").read_text(encoding="utf-8"))] == ["a"]


def _judge_that_answers(monkeypatch, verdicts):
    class Stream:
        def __enter__(self):
            return self

        def __exit__(self, *raised):
            return False

        def get_final_message(self):
            return types.SimpleNamespace(
                model="claude-fable-5-2", stop_reason="end_turn",
                usage=types.SimpleNamespace(input_tokens=10, output_tokens=5),
                content=[types.SimpleNamespace(type="text", text=json.dumps(verdicts))])
    client = types.SimpleNamespace(messages=types.SimpleNamespace(stream=lambda **asked: Stream()))
    errors = {name: type(name, (Exception,), {}) for name in
              ("AuthenticationError", "RateLimitError", "APIStatusError", "APIConnectionError")}
    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(Anthropic=lambda api_key: client, **errors))
    monkeypatch.setenv("CLAUDE_API_KEY", "not-a-key")
    monkeypatch.setattr(table.grade_readings, "load_dotenv", lambda: None)


def test_the_judges_count_is_shown_only_while_the_readings_it_graded_are_the_ones_saved_for_the_route(
        tmp_path, monkeypatch, capsys):
    grade_readings = table.grade_readings
    run_dir = tmp_path / "work" / "metering" / "r"
    job = run_dir / "vllm-l4" / "jobs" / "exam_p01.json"
    job.parent.mkdir(parents=True)
    (run_dir / "pages" / "exam").mkdir(parents=True)
    (run_dir / "pages" / "exam" / "exam_p01.png").write_bytes(b"png")

    def read(text):
        job.write_text(json.dumps({"stages": {"problems": [
            {"label": "1", "speech": {"text": text, "strict_ok": True}}]}}), encoding="utf-8")
    read("일 번")
    _judge_that_answers(monkeypatch, {"problems": [{"number": "1", "has_figure": False, "grades": [
        {"system": letter, "verdict": "correct", "note": ""} for letter in "ABC"]}]})
    monkeypatch.setattr(grade_readings.meter_run, "run_dir", lambda name: tmp_path / "work" / "metering" / name)
    asked = types.SimpleNamespace(run="r", judge="claude-fable-5-2", effort="medium", limit=1,
                                  pipeline_route="vllm-l4", grading="judge-vllm-l4")
    grade_readings.grade(asked)
    grade_readings.report(asked)
    verdict = run_dir / "judge-vllm-l4" / "exam_p01.json"
    assert json.loads(verdict.read_text(encoding="utf-8"))["readings"] == ["일 번"]
    capsys.readouterr()
    saved = {"vllm-l4": [_row("exam_p01", 6.0)]}
    assert "| 1 of 1 | 1 |" in _table_of(tmp_path, monkeypatch, capsys, saved, routes="vllm-l4")
    read("이 번")
    out = _table_of(tmp_path, monkeypatch, capsys, saved, routes="vllm-l4")
    assert "| 1 of 1 | 1 |" not in out
    assert ("- vllm-l4: no count is shown, because judge-vllm-l4 holds verdicts on other readings than the ones "
            "saved for the route (1 page(s):") in out and "--pipeline-route vllm-l4" in out
    read("일 번")
    assert "| 1 of 1 | 1 |" in _table_of(tmp_path, monkeypatch, capsys, saved, routes="vllm-l4")
    kept = verdict.read_text(encoding="utf-8")
    graded = json.loads(kept)
    del graded["readings"]
    verdict.write_text(json.dumps(graded), encoding="utf-8")
    made = (run_dir / "judge-vllm-l4" / "summary.json").stat().st_mtime_ns
    os.utime(verdict, ns=(made, made))
    out = _table_of(tmp_path, monkeypatch, capsys, saved, routes="vllm-l4")
    assert "| 1 of 1 | 1 |" not in out and "do not say which readings they graded (1 page(s)" in out
    verdict.write_text(kept, encoding="utf-8")
    os.utime(verdict, ns=(made, made))
    assert "| 1 of 1 | 1 |" in _table_of(tmp_path, monkeypatch, capsys, saved, routes="vllm-l4")
    job.unlink()
    assert "holds verdicts on other readings" in _table_of(tmp_path, monkeypatch, capsys, saved, routes="vllm-l4")


def test_a_count_that_was_not_made_from_the_verdicts_in_the_folder_is_not_shown(tmp_path, monkeypatch, capsys):
    run_dir = tmp_path / "work" / "metering" / "r"
    saved = {"vllm-l4": [_row("exam_p01", 6.0), _row("exam_p02", 7.0)]}
    count = {"pages": 2, "problems": 12, "counts": {"pipeline": {"correct": 11}, "haiku": {"correct": 10}}}
    summary = run_dir / "judge-vllm-l4" / "summary.json"
    _graded(run_dir, "vllm-l4", {"exam_p01": ["일 번"], "exam_p02": ["이 번"]}, count)
    assert "| 11 of 12 | 10 |" in _table_of(tmp_path, monkeypatch, capsys, saved, routes="vllm-l4")
    verdict = run_dir / "judge-vllm-l4" / "exam_p02.json"
    os.utime(verdict, ns=(summary.stat().st_mtime_ns + 1, summary.stat().st_mtime_ns + 1))
    out = _table_of(tmp_path, monkeypatch, capsys, saved, routes="vllm-l4")
    assert "| 11 of 12 | 10 |" not in out
    assert "- vllm-l4: no count is shown, because judge-vllm-l4/summary.json was not made from the verdicts" in out
    os.utime(verdict, ns=(summary.stat().st_mtime_ns, summary.stat().st_mtime_ns))
    assert "| 11 of 12 | 10 |" in _table_of(tmp_path, monkeypatch, capsys, saved, routes="vllm-l4")
    verdict.unlink()
    out = _table_of(tmp_path, monkeypatch, capsys, saved, routes="vllm-l4")
    assert "| 11 of 12 | 10 |" not in out and "run report again" in out


def test_verdicts_without_a_summary_say_why_no_count_is_shown(tmp_path, monkeypatch, capsys):
    run_dir = tmp_path / "work" / "metering" / "r"
    _graded(run_dir, "vllm-l4", {"exam_p01": ["일 번"]},
            {"pages": 1, "problems": 10, "counts": {"pipeline": {"correct": 7}}})
    (run_dir / "judge-vllm-l4" / "summary.json").unlink()
    out = _table_of(tmp_path, monkeypatch, capsys, {"vllm-l4": [_row("exam_p01", 6.0)]}, routes="vllm-l4")
    assert "- vllm-l4: no count is shown, because judge-vllm-l4 has verdicts but no summary.json: run report" in out
    (run_dir / "judge-vllm-l4" / "exam_p01.json").unlink()
    assert "no count is shown" not in _table_of(tmp_path, monkeypatch, capsys, {"vllm-l4": [_row("exam_p01", 6.0)]},
                                                routes="vllm-l4")


def test_a_verdict_that_does_not_name_its_readings_is_not_blamed_on_a_new_read(tmp_path, monkeypatch, capsys):
    run_dir = tmp_path / "work" / "metering" / "r"
    _graded(run_dir, "vllm-l4", {"exam_p01": ["일 번"], "exam_p02": ["이 번"]},
            {"pages": 2, "problems": 10, "counts": {"pipeline": {"correct": 7}}})
    (run_dir / "judge-vllm-l4" / "exam_p01.json").write_text(json.dumps({"page": "exam_p01"}), encoding="utf-8")
    summary = run_dir / "judge-vllm-l4" / "summary.json"
    summary.write_text(summary.read_text(encoding="utf-8"), encoding="utf-8")
    out = _table_of(tmp_path, monkeypatch, capsys, {"vllm-l4": [_row("exam_p01", 6.0), _row("exam_p02", 7.0)]},
                    routes="vllm-l4")
    assert "| 7 of 10 |" not in out and "read again" not in out
    assert "holds verdicts that do not say which readings they graded (1 page(s)" in out


def test_a_route_that_read_no_exam_page_shows_no_exam_figures():
    rows = [_row("textbook_p01", 2.0),
            {"pass": "warm", "page": "exam_p01", "ok": False, "error": "ocr_failed: boom", "wall_s": 3.0}]
    s = table.summarize("luna-cpu", rows, BASELINE, BASELINE_CHARS, PRICES, None)
    assert s["ocr_median_exam"] is None and s["done_median_exam"] is None
    assert s["ocr_worst"] == 2.0 and (s["pages"], s["sent"]) == (1, 2)
    assert "| luna-cpu | 1 of 2 |  | 2.0 |  |" in table.render([s])


def test_the_median_is_the_lower_middle_value_whatever_order_the_pages_came_in():
    assert table.median([9.0, 2.0, 5.0]) == 5.0 and table.median([4.0, 1.0, 3.0, 2.0]) == 2.0


def test_a_gpu_route_pays_for_its_gpu_and_a_hosted_route_for_its_cores_and_tokens():
    gpu = table.page_cost(_row("exam_p01", 9.0, cpu_s=25.0), routes.ROUTES["vllm-l4"], PRICES)
    assert gpu == pytest.approx(10 * (0.000206 + 16 * 0.00000222 + 2.5 * 0.0000131) + 8000 * 15 / 1e6)
    unmeasured = table.page_cost(_row("exam_p01", 9.0, cpu_s=None), routes.ROUTES["vllm-l4"], PRICES)
    assert unmeasured == pytest.approx(10 * (0.000206 + 16 * 0.00000222 + 1.0 * 0.0000131) + 8000 * 15 / 1e6)
    hosted = table.page_cost(_row("exam_p01", 9.0, cpu_s=5.0, usage={"input_tokens": 20000, "output_tokens": 3000}),
                             routes.ROUTES["haiku-cpu"], PRICES)
    assert hosted == pytest.approx(10 * (4 * 0.00000222 + 4 * 0.0000131) + 8000 * 15 / 1e6
                                   + (20000 * 0.10 + 3000 * 0.50) / 1e6)


def test_a_page_also_pays_for_the_seconds_its_worker_would_wait_for_azure():
    row, spec = _row("exam_p01", 9.0), routes.ROUTES["vllm-l4"]
    waited = table.page_cost(row, spec, PRICES, azure_s=lambda chars: chars / 2000)
    assert waited - table.page_cost(row, spec, PRICES) == pytest.approx(
        4.0 * (0.000206 + 16 * 0.00000222 + 0.125 * 0.0000131))


def test_a_cold_start_adds_the_load_the_ninety_seconds_a_worker_idles_and_the_first_calls_tokens():
    row = _row("exam_p01", 9.0, name="cold", load_usage={"input_tokens": 1000, "output_tokens": 100})
    second = 4 * 0.00000222 + 4 * 0.0000131
    assert table.cold_start_cost(row, routes.ROUTES["luna-cpu"], PRICES, 40.0) == pytest.approx(
        40 * second + 90 * second + (1000 * 0.10 + 100 * 0.50) / 1e6)


def test_what_a_cold_start_adds_is_the_same_page_cold_minus_warm_and_does_not_depend_on_the_page():
    rows = [_row("exam_p01", 6.0), _row("textbook_p01", 2.0),
            _row("exam_p01", 6.0, name="cold", wall_s=95.0),
            _row("exam_p01", 6.0, name="cold", wall_s=9.0, first_on_container=False),
            _row("exam_p02", 7.0, name="cold", wall_s=99.0),
            {"pass": "cold", "page": "textbook_p01", "ok": False, "error": "TimeoutError: boom", "wall_s": 420.0}]
    s = table.summarize("vllm-l4", rows, BASELINE, BASELINE_CHARS, PRICES, None)
    assert (s["cold_pages"], s["cold_adds_s"], s["cold_load_s"]) == (1, pytest.approx(95.0 - 8.0), 40.0)
    assert s["failed_pages"] == 0 and s["not_read"] == [("cold", "textbook_p01", "TimeoutError: boom")]
    assert s["cold_adds_cost"] == pytest.approx(
        40 * (0.000206 + 16 * 0.00000222 + 0.0000131) + 90 * (0.000206 + 16 * 0.00000222 + 0.125 * 0.0000131))
    assert f"| 87.0 (40.0), 1 | ${s['warm_cost']:.4f} | ${s['cold_adds_cost']:.4f} |" in table.render([s])
    assert s["warm_cost"] != pytest.approx(s["cold_adds_cost"], abs=0.00005)


def _from_a_snapshot(page, wall_s, container, **more):
    return _row(page, 6.0, name="cold", wall_s=wall_s, container=container,
                load_s={"snapshot_made_at": 1000, "snapshot_made_in": "ta-made", "snapshot_age": 600.0, "total": 0.1,
                        "before_snapshot": {"total": 97.4}}, **more)


def _snapshot_lines(summary):
    return [line for line in table.under_the_table([summary]).splitlines() if "snapshot" in line]


def test_a_container_restored_from_a_snapshot_counts_every_second_its_cold_start_added_as_load():
    rows = [_row("exam_p01", 6.0), _row("exam_p02", 7.0),
            _from_a_snapshot("exam_p01", 15.0, "ta-2"), _from_a_snapshot("exam_p02", 14.0, "ta-3")]
    s = table.summarize("vllm-a10-snap", rows, BASELINE, BASELINE_CHARS, PRICES, None)
    assert (s["cold_pages"], s["cold_adds_s"], s["cold_load_s"]) == (2, pytest.approx(5.0), pytest.approx(5.0))
    second = 0.000275 + 16 * 0.00000222
    assert s["cold_adds_cost"] == pytest.approx((7.0 + 5.0) / 2 * (second + 0.0000131)
                                                + 90 * (second + 0.125 * 0.0000131))
    assert (s["made_snapshot"], s["restored"]) == ([], 2)
    assert _snapshot_lines(s) == []
    faster_cold = [_row("exam_p01", 6.0), _from_a_snapshot("exam_p01", 7.5, "ta-2")]
    assert table.summarize("vllm-a10-snap", faster_cold, BASELINE, BASELINE_CHARS, PRICES, None)["cold_load_s"] == 0.0


def test_a_cold_start_that_made_the_snapshot_is_named_and_left_out_of_what_a_restore_adds():
    warm = [_row("exam_p01", 6.0), _row("exam_p02", 7.0)]
    made, restored = _from_a_snapshot("exam_p02", 114.0, "ta-made"), _from_a_snapshot("exam_p01", 15.0, "ta-2")
    s = table.summarize("vllm-a10-snap", warm + [made, restored], BASELINE, BASELINE_CHARS, PRICES, None)
    assert (s["cold_pages"], s["cold_read"], s["cold_adds_s"]) == (1, ["exam_p01"], pytest.approx(7.0))
    assert (s["made_snapshot"], s["restored"]) == ([pytest.approx(105.0)], 1)
    assert _snapshot_lines(s) == [
        "- vllm-a10-snap: 1 cold start(s) loaded in full and made the snapshot, adding 105.0 s: "
        "left out of the cold start columns, which are of restored containers"]
    alone = table.summarize("vllm-a10-snap", warm + [made], BASELINE, BASELINE_CHARS, PRICES, None)
    assert (alone["cold_pages"], alone["cold_adds_s"], alone["cold_load_s"]) == (
        1, pytest.approx(105.0), pytest.approx(105.0))
    assert _snapshot_lines(alone) == [
        "- vllm-a10-snap: 1 cold start(s) loaded in full and made the snapshot, adding 105.0 s: "
        "no container was restored, so the cold start columns are of these"]
    unknown = {**restored, "container": None, "load_s": {**restored["load_s"], "snapshot_made_in": None}}
    assert table.summarize("vllm-a10-snap", warm + [unknown], BASELINE, BASELINE_CHARS, PRICES, None)["restored"] == 1


def _cold_lines(reads):
    summaries = [table.summarize(route, rows, BASELINE, BASELINE_CHARS, PRICES, None) for route, rows in reads.items()]
    return [line for line in table.under_the_table(summaries).splitlines() if "cold start" in line]


def test_a_route_with_a_cold_start_for_fewer_pages_than_another_is_named_under_the_table():
    warm = [_row("exam_p01", 6.0), _row("exam_p02", 7.0), _row("textbook_p01", 2.0)]
    cold = {page: _row(page, 6.0, name="cold", wall_s=60.0) for page in ("exam_p01", "exam_p02", "textbook_p01")}
    both = warm + [cold["exam_p01"], cold["exam_p02"]]
    assert _cold_lines({"native-t4": both, "vllm-l4": warm + [cold["exam_p01"]]}) == [
        "- vllm-l4 has no cold start for exam_p02, which another route in the table has: "
        "the cold start columns are not over the same pages"]
    assert _cold_lines({"native-t4": both, "vllm-l4": warm}) == [
        "- vllm-l4 has no cold start for exam_p01, exam_p02, which another route in the table has: "
        "the cold start columns are not over the same pages"]
    swapped = _cold_lines({"native-t4": both, "vllm-l4": warm + [cold["textbook_p01"], cold["exam_p02"]]})
    assert [line.split(",")[0] for line in swapped] == ["- native-t4 has no cold start for textbook_p01",
                                                         "- vllm-l4 has no cold start for exam_p01"]
    assert _cold_lines({"native-t4": both, "vllm-l4": list(both)}) == []
    assert _cold_lines({"native-t4": warm, "vllm-l4": warm}) == []
    found_warm = warm + [cold["exam_p01"], {**cold["exam_p02"], "first_on_container": False}]
    assert [line.split(",")[0] for line in _cold_lines({"native-t4": both, "vllm-l4": found_warm})] == [
        "- vllm-l4 has no cold start for exam_p02"]


def test_the_table_names_what_a_route_did_not_read_and_says_which_counts_it_does_not_have():
    failed = {"pass": "warm", "page": "exam_p02", "ok": False, "error": "ocr_failed: boom", "wall_s": 3.0}
    counted = {"failed": 1, "cut_short": 2, "input_tokens": 0, "output_tokens": 0}
    rows = [_row("exam_p01", 6.0), _row("textbook_p01", 2.0, usage=counted), failed]
    judged = {"pages": 2, "problems": 131, "counts": {"pipeline": {"correct": 123, "wrong": 8},
                                                     "haiku": {"correct": 117}, "opus": {"correct": 134}}}
    hosted = table.summarize("haiku-cpu", rows, BASELINE, BASELINE_CHARS, PRICES, judged)
    native = table.summarize("native-t4", rows[:2], BASELINE, BASELINE_CHARS, PRICES,
                             {**judged, "pages": 2, "problems": 140})
    assert (hosted["failed_pages"], hosted["failed_blocks"], hosted["cut_short"]) == (1, 1, 2)
    assert (native["failed_pages"], native["failed_blocks"], native["cut_short"]) == (0, None, None)
    text = table.render([hosted, native])
    assert "| haiku-cpu | 2 of 3 | 6.0 | 6.0 |" in text and "| 123 of 131, 2 pages | 117 | 1 / 1 / 2 |" in text
    assert "| native-t4 | 2 of 2 |" in text and "| 123 of 140 | 117 | 0 / n/a / n/a |" in text
    assert len({line.count("|") for line in text.splitlines()}) == 1
    under = table.under_the_table([hosted, native], never_read=["vllm-a10"])
    assert under.splitlines() == ["- haiku-cpu did not read exam_p02 (warm): ocr_failed: boom",
                                  "- no page read yet: vllm-a10"]
    assert table.under_the_table([native]) == ""


def test_blocks_that_failed_or_were_cut_off_are_counted_once_for_a_page_read_warm_and_then_cold():
    counted = {"failed": 1, "cut_short": 2, "input_tokens": 0, "output_tokens": 0}
    failed = {"pass": "warm", "page": "exam_p02", "ok": False, "error": "ocr_failed: boom", "wall_s": 3.0,
              "usage": {"failed": 4, "cut_short": 0}}
    rows = [_row("exam_p01", 6.0, usage=counted), _row("exam_p01", 6.0, name="cold", usage=counted), failed]
    hosted = table.summarize("haiku-cpu", rows, BASELINE, BASELINE_CHARS, PRICES, None)
    assert (hosted["failed_blocks"], hosted["cut_short"]) == (5, 2)


def test_only_the_warm_pages_a_timing_run_finished_are_its_baseline():
    rows = [{"pass": "warm", "page": "a", "status": "done"}, {"pass": "cold", "page": "a", "status": "done"},
            {"pass": "again", "page": "a", "status": "done"}, {"pass": "warm", "page": "b", "status": "gave_up"},
            {"page": "c"}]
    assert [(r.get("pass"), r["page"]) for r in table.warm_pages(rows)] == [("warm", "a"), (None, "c")]


def test_a_route_sent_every_page_that_read_none_of_them_does_not_blank_the_other_rows(tmp_path, monkeypatch, capsys):
    failed = [{"pass": "warm", "page": page, "ok": False, "error": "ocr_failed: boom", "wall_s": 3.0}
              for page in THREE_PAGES]
    out = _table_of(tmp_path, monkeypatch, capsys, {"vllm-l4": failed, "vllm-a10": [_row("exam_p01", 9.0)]},
                    {"vllm-l4": THREE_PAGES, "vllm-a10": THREE_PAGES})
    assert "| vllm-a10 | 1 of 3 | 9.0 | 9.0 |" in out and "not cut down" not in out


def test_a_cut_short_route_whose_pages_are_left_out_is_not_said_to_have_its_row_over_them(
        tmp_path, monkeypatch, capsys):
    bad = [{"pass": "warm", "page": page, "ok": False, "error": "ocr_failed: boom", "wall_s": 3.0}
           for page in ("exam_p02", "textbook_p01")]
    out = _table_of(tmp_path, monkeypatch, capsys,
                    {"vllm-l4": [_row("exam_p01", 6.0)] + bad,
                     "vllm-a10": [_row("exam_p02", 9.0), _row("textbook_p01", 2.0)]},
                    {"vllm-l4": THREE_PAGES, "vllm-a10": THREE_PAGES})
    assert "- vllm-a10 has 2 page(s) saved and its last read was asked for 3: the read was cut short\n" in out
    assert "Its row is over the pages it has" not in out and "left out of them: exam_p02, textbook_p01" in out


def test_a_page_no_route_was_sent_is_not_said_to_have_been_sent_to_another(tmp_path, monkeypatch, capsys):
    out = _table_of(tmp_path, monkeypatch, capsys,
                    {"vllm-l4": [_row("exam_p01", 6.0), _row("exam_p02", 30.0)],
                     "vllm-a10": [_row("exam_p01", 9.0), _row("exam_p02", 20.0)]},
                    {"vllm-l4": ["exam_p01", "exam_p02"], "vllm-a10": THREE_PAGES})
    assert "which another route in the table was sent" not in out
    assert "- vllm-l4 was not sent textbook_p01, which another route in the table was asked to read" in out


def test_when_no_route_was_sent_every_page_no_row_is_said_to_be_over_its_own_pages(tmp_path, monkeypatch, capsys):
    failed = {"pass": "warm", "page": "exam_p01", "ok": False, "error": "ocr_failed: boom", "wall_s": 3.0}
    out = _table_of(tmp_path, monkeypatch, capsys,
                    {"vllm-l4": [failed, _row("exam_p02", 6.0)],
                     "vllm-a10": [_row("exam_p02", 9.0), _row("textbook_p01", 2.0)]},
                    {"vllm-l4": ["exam_p01", "exam_p02"], "vllm-a10": ["exam_p02", "textbook_p01"]})
    assert "- vllm-l4 was not sent textbook_p01, which another route in the table was asked to read\n" in out
    assert "not cut down" not in out and "left out of them: textbook_p01" in out


def test_verdicts_on_other_readings_say_so_before_a_missing_summary(tmp_path, monkeypatch, capsys):
    run_dir = tmp_path / "work" / "metering" / "r"
    _graded(run_dir, "vllm-l4", {"exam_p01": ["일 번"]}, {"pages": 1, "problems": 10, "counts": {"pipeline": {}}})
    (run_dir / "judge-vllm-l4" / "summary.json").unlink()
    (run_dir / "vllm-l4" / "jobs" / "exam_p01.json").write_text(json.dumps({"stages": {"problems": [
        {"label": "1", "speech": {"text": "이 번", "strict_ok": True}}]}}), encoding="utf-8")
    out = _table_of(tmp_path, monkeypatch, capsys, {"vllm-l4": [_row("exam_p01", 6.0)]}, routes="vllm-l4")
    assert "holds verdicts on other readings" in out and "run report" not in out


def test_the_notes_do_not_say_every_route_is_sent_the_same_pages_cold():
    assert "Every route is sent the same pages cold" not in table.NOTES


def test_a_cold_read_that_sends_nothing_reports_the_rows_still_on_file(tmp_path):
    out, images = tmp_path / "out", _images(tmp_path, "exam_p01", "exam_p02", "kice_p01")
    like = [_timed("exam_p02", name="cold")]
    run.read_route(lambda b, n: _answer(Path(n).stem, 2.0), images[:2], ("warm", "cold"), 1, out, like,
                   sleep=lambda s: None, say=lambda text: None)
    for picked, count in ((images[2:], 1), (images[:2], 0)):
        rows = run.read_route(lambda b, n: _answer(Path(n).stem, 2.0), picked, ("cold",), count, out, like,
                              sleep=lambda s: None, say=lambda text: None)
        assert rows == json.loads((out / "timing.json").read_text(encoding="utf-8"))
        assert [r["pass"] for r in rows] == ["warm", "warm", "cold"]


def test_routes_read_at_once_name_themselves_on_the_pages_they_did_not_send_cold(tmp_path, monkeypatch):
    said = []
    images = _images(tmp_path, "exam_p01", "exam_p02")
    like = tmp_path / "like.json"
    like.write_text(json.dumps({"rows": [_timed("exam_p02", name="cold")]}), encoding="utf-8")
    monkeypatch.setattr(run, "remote_call", lambda route: lambda b, name: _answer(
        Path(name).stem, 2.0, ok=not (route == "vllm-l4" and name == "exam_p02.png")))
    monkeypatch.setattr(run, "remote_containers", lambda route: lambda: 0)
    monkeypatch.setattr(run, "say_it", said.append)
    monkeypatch.setattr(run, "ROOT", tmp_path)
    monkeypatch.setattr("sys.argv", ["run", "--run", "r", "--routes", "native-t4,vllm-l4", "--at-once", "2",
                                     "--pages", str(images[0].parent), "--cold-like", str(like)])
    monkeypatch.setattr(run.threading, "Event", type("Ev", (threading.Event,), {"wait": lambda self, t=None: False}))
    run.main()
    assert [line for line in said if "not sent cold" in line] == [
        "vllm-l4:  not sent cold, no warm page saved to compare them with: exam_p02"]
