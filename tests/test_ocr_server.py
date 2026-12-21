import http.client
import signal
import socket
import subprocess
import threading
import time
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from backend import ocr_server

LAUNCHER = "/opt/somewhere/bin/paddlex_genai_server"


class _Server:
    def __init__(self, code=None, pid=4242):
        self.code, self.pid, self.waited = code, pid, []

    def poll(self):
        return self.code

    def wait(self, timeout):
        self.waited.append(timeout)


class _Answering(BaseHTTPRequestHandler):
    asked = []

    def _answer(self):
        type(self).asked.append((self.command, self.path, self.headers.get("Content-Length")))
        self.send_response(200 if self.path.startswith(("/sleep", "/health")) else 404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_GET = do_POST = _answer

    def log_message(self, *args):
        pass


@pytest.fixture
def listening():
    _Answering.asked = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Answering)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def _started(**options):
    started = []
    ocr_server.start(LAUNCHER, "Some-Model", 8118, popen=lambda argv, **given: started.append((argv, given)),
                     **options)
    return started[0]


def test_the_server_is_paddles_launcher_for_the_model_on_the_port_asked_for_in_a_session_of_its_own():
    argv, options = _started()
    assert argv == [LAUNCHER, "--model_name", "Some-Model", "--backend", "vllm", "--host", "127.0.0.1",
                    "--port", "8118"]
    assert options == {"start_new_session": True}


@pytest.fixture
def sleeping(tmp_path, monkeypatch):
    monkeypatch.setattr(ocr_server, "SETTINGS", tmp_path / "ocr-server.yaml")
    monkeypatch.setenv("KEPT_FROM_THE_CONTAINER", "yes")
    argv, options = _started(sleeps=True)
    return argv, options, (tmp_path / "ocr-server.yaml").read_text(encoding="utf-8").splitlines()


def test_a_server_that_will_sleep_is_started_with_settings_of_its_own_and_the_containers_environment(
        sleeping, tmp_path):
    argv, options, settings = sleeping
    assert argv[:9] == _started()[0] and argv[9:] == ["--backend_config", str(tmp_path / "ocr-server.yaml")]
    assert "enable-sleep-mode: true" in settings
    assert options["start_new_session"] is True
    assert options["env"]["VLLM_SERVER_DEV_MODE"] == "1" and options["env"]["TORCHINDUCTOR_COMPILE_THREADS"] == "1"
    assert options["env"]["KEPT_FROM_THE_CONTAINER"] == "yes"


def test_a_server_that_sleeps_keeps_no_cache_of_the_images_it_has_processed(sleeping):
    assert sorted(sleeping[2]) == ["enable-sleep-mode: true", "mm-processor-cache-gb: 0"]


def test_a_server_that_sleeps_does_not_poll_a_store_that_a_restore_leaves_behind(sleeping):
    assert sleeping[1]["env"]["TORCH_NCCL_DUMP_ON_TIMEOUT"] == "0"


def test_waiting_for_the_server_ends_when_it_answers():
    asked, slept = [], []
    ocr_server.wait_until_ready(_Server(), "http://x/health", 60,
                                ready=lambda url: asked.append(url) or len(asked) == 3, sleep=slept.append)
    assert asked == ["http://x/health"] * 3 and slept == [0.5, 0.5]


def test_a_server_has_answered_when_it_says_200_and_not_while_nothing_listens(listening):
    assert ocr_server.answers(f"{listening}/health") is True
    assert ocr_server.answers(f"{listening}/models") is False
    assert ocr_server.answers("http://127.0.0.1:9/health") is False


def test_a_server_that_stopped_is_not_waited_for():
    with pytest.raises(ocr_server.ServerNotReady, match="exit code 1"):
        ocr_server.wait_until_ready(_Server(code=1), "http://x/health", 60, ready=lambda url: False,
                                    sleep=lambda s: pytest.fail("slept"))


def test_a_server_that_never_answers_is_given_up_on():
    ticks, asked = iter(range(0, 1000, 10)), []
    with pytest.raises(ocr_server.ServerNotReady, match="within 60 s"):
        ocr_server.wait_until_ready(_Server(), "http://x/health", 60, ready=lambda url: asked.append(url),
                                    sleep=lambda s: None, clock=lambda: next(ticks))
    assert len(asked) == 7


def test_the_server_is_told_by_a_post_and_a_refusal_is_an_error(listening):
    assert ocr_server.tell(f"{listening}/sleep?level=1", 5) == 200
    with pytest.raises(urllib.error.HTTPError):
        ocr_server.tell(f"{listening}/wake_up", 5)
    assert _Answering.asked == [("POST", "/sleep?level=1", "0"), ("POST", "/wake_up", "0")]


def test_a_server_that_does_not_answer_is_not_waited_for_longer_than_asked():
    silent = socket.socket()
    silent.bind(("127.0.0.1", 0))
    silent.listen(1)
    began = time.monotonic()
    try:
        with pytest.raises((TimeoutError, urllib.error.URLError)):
            ocr_server.tell(f"http://127.0.0.1:{silent.getsockname()[1]}/sleep?level=1", 0.3)
    finally:
        silent.close()
    assert time.monotonic() - began < 5


def test_the_server_is_put_to_sleep_with_its_weights_kept_and_woken_at_its_own_port(monkeypatch):
    told = []
    monkeypatch.setattr(ocr_server, "tell", lambda address, timeout: told.append((address, timeout)))
    ocr_server.sleep(8118)
    ocr_server.wake(8118)
    assert told == [("http://127.0.0.1:8118/sleep?level=1", 60), ("http://127.0.0.1:8118/wake_up", 120)]


@pytest.fixture
def started_again(monkeypatch):
    events, fresh = [], _Server(pid=5000)
    monkeypatch.setattr(ocr_server, "stop", lambda server: events.append(("stopped", server)))
    monkeypatch.setattr(ocr_server, "start",
                        lambda *args, **options: events.append(("started", args, options)) or fresh)
    monkeypatch.setattr(ocr_server, "wait_until_ready",
                        lambda server, address, timeout: events.append(("waited for", server, address, timeout)))
    return SimpleNamespace(events=events, fresh=fresh)


def test_a_server_that_wakes_is_the_one_that_goes_on(started_again, monkeypatch):
    told = []
    monkeypatch.setattr(ocr_server, "tell", lambda address, timeout: told.append(address) or 200)
    asleep = _Server()
    assert ocr_server.woken_or_started_again(asleep, LAUNCHER, "Some-Model", 8118, 300) is asleep
    assert told == ["http://127.0.0.1:8118/wake_up"] and started_again.events == []


@pytest.mark.parametrize("failure", [
    ConnectionRefusedError("nothing listens"), TimeoutError("no answer"),
    urllib.error.HTTPError("http://127.0.0.1:8118/wake_up", 500, "Internal Server Error", None, None),
    http.client.RemoteDisconnected("closed without an answer"), http.client.BadStatusLine("?"),
], ids=lambda failure: type(failure).__name__)
def test_a_server_that_does_not_wake_is_stopped_and_one_that_never_sleeps_is_started_and_waited_for(
        started_again, monkeypatch, failure):
    def not_woken(address, timeout):
        raise failure
    monkeypatch.setattr(ocr_server, "tell", not_woken)
    asleep = _Server()
    assert ocr_server.woken_or_started_again(asleep, LAUNCHER, "Some-Model", 8118, 300) is started_again.fresh
    assert started_again.events == [
        ("stopped", asleep), ("started", (LAUNCHER, "Some-Model", 8118), {}),
        ("waited for", started_again.fresh, "http://127.0.0.1:8118/health", 300)]


def test_a_server_that_refuses_to_wake_counts_as_one_that_did_not(started_again, listening):
    port = int(listening.rpartition(":")[2])
    assert ocr_server.woken_or_started_again(_Server(), LAUNCHER, "Some-Model", port, 300) is started_again.fresh
    assert _Answering.asked == [("POST", "/wake_up", "0")]


def test_an_error_that_is_not_the_servers_is_not_taken_for_a_server_that_did_not_wake(started_again, monkeypatch):
    def broken(address, timeout):
        raise ValueError("a mistake of ours")
    monkeypatch.setattr(ocr_server, "tell", broken)
    with pytest.raises(ValueError):
        ocr_server.woken_or_started_again(_Server(), LAUNCHER, "Some-Model", 8118, 300)
    assert started_again.events == []


@pytest.fixture
def signals(monkeypatch):
    sent = []
    monkeypatch.setattr(ocr_server.os, "killpg", lambda pid, sig: sent.append((pid, sig)))
    return sent


def test_stopping_the_server_ends_its_whole_process_group_and_waits_for_it(signals):
    server = _Server()
    ocr_server.stop(server)
    assert signals == [(4242, signal.SIGTERM)] and server.waited == [10]


def test_a_server_that_does_not_end_when_asked_is_killed(signals):
    server = _Server()

    def never_ends(timeout):
        raise subprocess.TimeoutExpired("server", timeout)
    server.wait = never_ends
    ocr_server.stop(server)
    assert signals == [(4242, signal.SIGTERM), (4242, signal.SIGKILL)]


def test_a_server_that_has_already_stopped_is_sent_nothing(signals, monkeypatch):
    ocr_server.stop(_Server(code=0))
    assert signals == []

    def gone(pid, sig):
        raise ProcessLookupError
    monkeypatch.setattr(ocr_server.os, "killpg", gone)
    ended_between = _Server()
    ocr_server.stop(ended_between)
    assert ended_between.waited == []
