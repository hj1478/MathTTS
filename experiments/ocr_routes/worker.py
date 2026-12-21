import http.client
import os
import shutil
import signal
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

from backend import job
from backend.ocr_proc import OcrProcess
from experiments.ocr_routes.routes import VL_MODEL

SERVER = "/opt/vllm/bin/paddlex_genai_server"
SERVER_PORT = 8118
SERVER_START_S = 420
SERVER_SETTINGS = Path(tempfile.gettempdir()) / "ocr-server.yaml"
SLEEP_S = 60
WAKE_S = 120
OCR_CUTOFF_S = 300
VENDOR_CALLS_S = 60
WARMUP_DIR = Path("/tmp/warmup-ocr")


class ServerNotReady(Exception):
    pass


def start_server(sleeps=False, popen=subprocess.Popen):
    argv = [SERVER, "--model_name", VL_MODEL, "--backend", "vllm", "--host", "127.0.0.1", "--port", str(SERVER_PORT)]
    options = {"start_new_session": True}
    if sleeps:
        SERVER_SETTINGS.write_text("enable-sleep-mode: true\nmm-processor-cache-gb: 0\n", encoding="utf-8")
        argv += ["--backend_config", str(SERVER_SETTINGS)]
        options["env"] = {**os.environ, "VLLM_SERVER_DEV_MODE": "1", "TORCHINDUCTOR_COMPILE_THREADS": "1",
                          "TORCH_NCCL_DUMP_ON_TIMEOUT": "0"}
    return popen(argv, **options)


def tell(url, timeout):
    with urllib.request.urlopen(urllib.request.Request(url, method="POST"), timeout=timeout) as reply:
        return reply.status


def answers(url):
    try:
        with urllib.request.urlopen(url, timeout=2) as reply:
            return reply.status == 200
    except (OSError, http.client.HTTPException):
        return False


def wait_until_ready(server, url, timeout, ready=answers, sleep=time.sleep, clock=time.monotonic):
    started = clock()
    while True:
        if server.poll() is not None:
            raise ServerNotReady(f"the OCR server stopped with exit code {server.poll()} before it was ready")
        if ready(url):
            return
        if clock() - started > timeout:
            raise ServerNotReady(f"the OCR server did not answer {url} within {timeout} s")
        sleep(0.5)


def cpu_seconds(proc=Path("/proc")):
    ticks = found = 0
    for stat in proc.glob("[0-9]*/stat"):
        try:
            fields = stat.read_text().rsplit(")", 1)[1].split()
            ticks += sum(int(x) for x in fields[11:15])
            found += 1
        except (OSError, IndexError, ValueError):
            continue
    return ticks / os.sysconf("SC_CLK_TCK") if found else None


def reader_for(vendor, model):
    if vendor == "anthropic":
        from experiments.ocr_routes import claude_reader
        return claude_reader.reader(model)
    from experiments.ocr_routes import openai_reader
    return openai_reader.reader(model)


class Route:
    def __init__(self, name, kind, gpu=None, vendor=None, model=None, snapshot=None, **_):
        self.name, self.kind, self.vendor, self.model, self.snapshot = name, kind, vendor, model, snapshot
        self.device = "gpu" if gpu else "cpu"
        self.server = self.usage = self.ocr = self.load_usage = self.asleep_at = None
        self.load_s = {}
        self.pages = 0

    def load(self, warmup_image, ocr_env, load_timeout, warmup_timeout, clock=time.monotonic):
        started = clock()
        env = dict(ocr_env)
        if self.kind == "vllm":
            self.server = start_server(sleeps=True) if self.snapshot else start_server()
            env.update(MATHTTS_OCR_URL=f"http://127.0.0.1:{SERVER_PORT}/v1", MATHTTS_OCR_MODEL=VL_MODEL)
        elif self.kind == "hosted":
            from experiments.ocr_routes import hosted
            at_once = int(os.environ.get("MATHTTS_OCR_AT_ONCE") or 0) or None
            url, self.usage = hosted.serve(reader_for(self.vendor, self.model), self.model, at_once=at_once)
            env.update(MATHTTS_OCR_URL=url, MATHTTS_OCR_MODEL=self.model)
        self.ocr_env, self.load_timeout = env, load_timeout
        self.ocr = OcrProcess(self.device, env=env)
        self.ocr.start(timeout=load_timeout)
        self.load_s["models"] = round(clock() - started, 1)
        if self.server is not None:
            wait_until_ready(self.server, f"http://127.0.0.1:{SERVER_PORT}/health", SERVER_START_S)
            self.load_s["server"] = round(clock() - started, 1)
        before = clock()
        self.ocr.run(warmup_image, WARMUP_DIR, timeout=warmup_timeout)
        self.load_s["first_call"] = round(clock() - before, 1)
        self.load_s["total"] = round(clock() - started, 1)
        if self.usage is not None:
            self.load_usage = self.usage.take(VENDOR_CALLS_S)

    def sleep(self, now=time.time):
        if self.snapshot == "server":
            self.ocr.close()
            self.ocr = None
        tell(f"http://127.0.0.1:{SERVER_PORT}/sleep?level=1", SLEEP_S)
        self.asleep_at = now()

    def wake(self, clock=time.monotonic, now=time.time):
        started = clock()
        waking = {"snapshot_made_at": round(self.asleep_at), "snapshot_age": round(now() - self.asleep_at, 1)}
        tell(f"http://127.0.0.1:{SERVER_PORT}/wake_up", WAKE_S)
        waking["wake"] = round(clock() - started, 1)
        if self.ocr is None:
            self.ocr = OcrProcess(self.device, env=self.ocr_env)
            self.ocr.start(timeout=self.load_timeout)
            waking["models"] = round(clock() - started, 1)
        waking["total"] = round(clock() - started, 1)
        self.load_s = {**waking, "before_snapshot": self.load_s}

    def _ocr(self, image, out_dir, device, photo=False):
        return self.ocr.run(image, out_dir, timeout=OCR_CUTOFF_S, photo=photo)

    def page(self, image_bytes, file_name, clock=time.monotonic):
        work = Path(tempfile.mkdtemp(prefix="ocr-route-"))
        image = work / Path(file_name).name
        image.write_bytes(image_bytes)
        out = {"route": self.name, "page": image.stem, "first_on_container": self.pages == 0,
               "container": os.environ.get("MODAL_TASK_ID"), "load_s": dict(self.load_s),
               "load_usage": self.load_usage}
        self.pages += 1
        cpu, started = cpu_seconds(), clock()
        try:
            result = job.run_job(image, work, self.device, tts=False, ocr=self._ocr)
            out.update(ok=True, stages=result["stages"], timings_s=result["timings_s"])
        except job.JobError as e:
            out.update(ok=False, error=f"{e.code}: {e.detail}"[:500])
        finally:
            out["seconds"] = round(clock() - started, 2)
            used = cpu_seconds()
            out["cpu_s"] = round(used - cpu, 2) if cpu is not None and used is not None else None
            if self.usage is not None:
                out["usage"] = self.usage.take(VENDOR_CALLS_S)
            shutil.rmtree(work, ignore_errors=True)
        return out

    def usable(self):
        return (self.ocr is not None and self.ocr.alive()
                and (self.server is None or self.server.poll() is None))

    def close(self):
        if self.ocr is not None:
            self.ocr.close()
        if self.server is not None and self.server.poll() is None:
            try:
                os.killpg(self.server.pid, signal.SIGTERM)
                self.server.wait(10)
            except ProcessLookupError:
                pass
            except subprocess.TimeoutExpired:
                os.killpg(self.server.pid, signal.SIGKILL)
