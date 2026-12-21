import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from backend import job, ocr_server
from backend.ocr_proc import OcrProcess
from experiments.ocr_routes.routes import VL_MODEL

SERVER = "/opt/vllm/bin/paddlex_genai_server"
SERVER_PORT = 8118
SERVER_START_S = 420
OCR_CUTOFF_S = 300
VENDOR_CALLS_S = 60
WARMUP_DIR = Path("/tmp/warmup-ocr")


def start_server(sleeps=False, popen=subprocess.Popen):
    return ocr_server.start(SERVER, VL_MODEL, SERVER_PORT, sleeps=sleeps, popen=popen)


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
        self.server = self.usage = self.ocr = self.load_usage = self.asleep_at = self.asleep_in = None
        self.load_s = {}
        self.pages = 0

    def load(self, warmup_image, ocr_env, load_timeout, warmup_timeout, clock=time.monotonic):
        started = clock()
        env = dict(ocr_env)
        if self.kind == "vllm":
            self.server = start_server(sleeps=True) if self.snapshot else start_server()
            env.update(MATHTTS_OCR_URL=ocr_server.url(SERVER_PORT, "/v1"), MATHTTS_OCR_MODEL=VL_MODEL)
        elif self.kind == "hosted":
            from experiments.ocr_routes import hosted
            at_once = int(os.environ.get("MATHTTS_OCR_AT_ONCE") or 0) or None
            url, self.usage = hosted.serve(reader_for(self.vendor, self.model), self.model, at_once=at_once)
            env.update(MATHTTS_OCR_URL=url, MATHTTS_OCR_MODEL=self.model)
        self.ocr = OcrProcess(self.device, env=env)
        self.ocr.start(timeout=load_timeout)
        self.load_s["models"] = round(clock() - started, 1)
        if self.server is not None:
            ocr_server.wait_until_ready(self.server, ocr_server.url(SERVER_PORT, "/health"), SERVER_START_S)
            self.load_s["server"] = round(clock() - started, 1)
        before = clock()
        self.ocr.run(warmup_image, WARMUP_DIR, timeout=warmup_timeout)
        self.load_s["first_call"] = round(clock() - before, 1)
        self.load_s["total"] = round(clock() - started, 1)
        if self.usage is not None:
            self.load_usage = self.usage.take(VENDOR_CALLS_S)

    def sleep(self, now=time.time):
        ocr_server.sleep(SERVER_PORT)
        self.asleep_at, self.asleep_in = now(), os.environ.get("MODAL_TASK_ID")

    def wake(self, clock=time.monotonic, now=time.time):
        started = clock()
        age = round(now() - self.asleep_at, 1)
        ocr_server.wake(SERVER_PORT)
        self.load_s = {"snapshot_made_at": round(self.asleep_at), "snapshot_made_in": self.asleep_in,
                       "snapshot_age": age, "total": round(clock() - started, 1), "before_snapshot": self.load_s}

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
        if self.server is not None:
            ocr_server.stop(self.server)
