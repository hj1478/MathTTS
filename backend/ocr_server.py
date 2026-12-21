import http.client
import os
import signal
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

SETTINGS = Path(tempfile.gettempdir()) / "ocr-server.yaml"
SLEEP_S = 60
WAKE_S = 120
STOP_S = 10


class ServerNotReady(Exception):
    pass


def url(port, path=""):
    return f"http://127.0.0.1:{port}{path}"


def start(launcher, model, port, sleeps=False, popen=subprocess.Popen):
    argv = [launcher, "--model_name", model, "--backend", "vllm", "--host", "127.0.0.1", "--port", str(port)]
    options = {"start_new_session": True}
    if sleeps:
        SETTINGS.write_text("enable-sleep-mode: true\nmm-processor-cache-gb: 0\n", encoding="utf-8")
        argv += ["--backend_config", str(SETTINGS)]
        options["env"] = {**os.environ, "VLLM_SERVER_DEV_MODE": "1", "TORCHINDUCTOR_COMPILE_THREADS": "1",
                          "TORCH_NCCL_DUMP_ON_TIMEOUT": "0"}
    return popen(argv, **options)


def tell(address, timeout):
    with urllib.request.urlopen(urllib.request.Request(address, method="POST"), timeout=timeout) as reply:
        return reply.status


def answers(address):
    try:
        with urllib.request.urlopen(address, timeout=2) as reply:
            return reply.status == 200
    except (OSError, http.client.HTTPException):
        return False


def wait_until_ready(server, address, timeout, ready=answers, sleep=time.sleep, clock=time.monotonic):
    started = clock()
    while True:
        if server.poll() is not None:
            raise ServerNotReady(f"the OCR server stopped with exit code {server.poll()} before it was ready")
        if ready(address):
            return
        if clock() - started > timeout:
            raise ServerNotReady(f"the OCR server did not answer {address} within {timeout} s")
        sleep(0.5)


def sleep(port):
    tell(url(port, "/sleep?level=1"), SLEEP_S)


def wake(port):
    tell(url(port, "/wake_up"), WAKE_S)


def woken_or_started_again(server, launcher, model, port, timeout):
    try:
        wake(port)
        return server
    except (OSError, http.client.HTTPException) as e:
        print(f"[ocr server] did not wake ({type(e).__name__}: {e}); starting it again", flush=True)
    stop(server)
    server = start(launcher, model, port)
    wait_until_ready(server, url(port, "/health"), timeout)
    return server


def stop(server):
    if server.poll() is not None:
        return
    try:
        os.killpg(server.pid, signal.SIGTERM)
        server.wait(STOP_S)
    except ProcessLookupError:
        pass
    except subprocess.TimeoutExpired:
        os.killpg(server.pid, signal.SIGKILL)
