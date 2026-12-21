import atexit
import functools
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

FLAG = "MATHTTS_METER"
ROOT = Path(__file__).resolve().parent.parent
_TAGS = ("run", "route", "problem")
_lock = threading.Lock()
_open = None
_hw = None
_warned = False


def on():
    return os.environ.get(FLAG, "") not in ("", "0")


def _tag(name):
    return os.environ.get(f"{FLAG}_{name.upper()}") or None


def set_tags(**tags):
    if not on():
        return
    for name, value in tags.items():
        key = f"{FLAG}_{name.upper()}"
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = str(value)


def run_id():
    rid = _tag("run")
    if not rid:
        rid = time.strftime("%Y%m%dT%H%M%S") + "-" + os.urandom(2).hex()
        set_tags(run=rid)
    return rid


def path():
    p = os.environ.get(f"{FLAG}_FILE")
    return Path(p) if p else ROOT / "work" / "metering" / f"{run_id()}.jsonl"


def record(kind, stage=None, **fields):
    global _warned
    if not on():
        return
    try:
        rec = {"ts": round(time.time(), 3), "run": run_id(), "route": _tag("route"),
               "problem": _tag("problem"), "stage": stage or _tag("stage"),
               "kind": kind, "pid": os.getpid(), **fields}
        line = json.dumps(rec, ensure_ascii=False, default=str) + "\n"
        out = path()
        with _lock:
            out.parent.mkdir(parents=True, exist_ok=True)
            with open(out, "a", encoding="utf-8") as f:  # O_APPEND: safe across processes
                f.write(line)
    except Exception as e:
        if not _warned:
            _warned = True
            print(f"[meter] could not write a record: {type(e).__name__}: {e}", file=sys.stderr)


@contextmanager
def span(kind, stage=None, **fields):
    if not on():
        yield {}
        return
    before = _tag("stage")
    if kind == "stage" and stage:
        set_tags(stage=stage)
    t0 = time.monotonic()
    try:
        yield fields
    except BaseException as e:
        fields["ok"] = False
        fields.setdefault("error", f"{type(e).__name__}: {e}"[:300])
        raise
    finally:
        fields.setdefault("ok", True)
        record(kind, stage, wall_s=round(time.monotonic() - t0, 4), **fields)
        if kind == "stage" and stage:
            set_tags(stage=before)


def _cpu():
    try:
        import resource
        s, c = resource.getrusage(resource.RUSAGE_SELF), resource.getrusage(resource.RUSAGE_CHILDREN)
        return s.ru_utime + s.ru_stime, c.ru_utime + c.ru_stime
    except Exception:
        return 0.0, 0.0


def stage(name, gpu=False, **fields):
    global _open
    if not on():
        return
    _close(ok=True)
    set_tags(**{k: fields.pop(k) for k in _TAGS if k in fields})
    set_tags(stage=name)
    if name:
        _open = {"name": name, "t0": time.monotonic(), "cpu0": _cpu(), "fields": fields,
                 "gpu": _GpuSampler() if gpu else None}


def _close(ok, error=None):
    global _open
    st, _open = _open, None
    if st is None:
        return
    wall = time.monotonic() - st["t0"]
    cpu = _cpu()
    extra = dict(st["fields"])
    if st["gpu"]:
        extra["gpu_util"] = st["gpu"].stop()
    if error:
        extra["error"] = error
    record("stage", st["name"], wall_s=round(wall, 4), ok=ok,
           cpu_self_s=round(cpu[0] - st["cpu0"][0], 3),
           cpu_children_s=round(cpu[1] - st["cpu0"][1], 3), hw=hardware(), **extra)
    set_tags(stage=None)


def staged(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        if not on():
            return fn(*args, **kwargs)
        try:
            result = fn(*args, **kwargs)
        except BaseException as e:
            _close(ok=False, error=f"{type(e).__name__}: {e}"[:300])
            raise
        _close(ok=True)
        return result
    return wrapper


atexit.register(lambda: _close(ok=False, error="process exited with the stage open"))


def _nvidia_smi(query):
    if not shutil.which("nvidia-smi"):
        return None
    try:
        out = subprocess.run(["nvidia-smi", f"--query-gpu={query}", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10).stdout.strip()
        return out.splitlines()[0].strip() if out else None
    except Exception:
        return None


def hardware():
    global _hw
    if _hw is None:
        cpu = platform.processor() or platform.machine()
        try:
            if sys.platform == "darwin":
                cpu = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"],
                                     capture_output=True, text=True, timeout=5).stdout.strip() or cpu
            elif Path("/proc/cpuinfo").exists():
                m = re.search(r"model name\s*:\s*(.+)", Path("/proc/cpuinfo").read_text())
                cpu = m.group(1).strip() if m else cpu
        except Exception:
            pass
        _hw = {"cpu": cpu, "cores": os.cpu_count(), "gpu": _nvidia_smi("name"),
               "platform": platform.platform()}
    return _hw


class _GpuSampler:
    def __init__(self):
        self.samples, self.proc = [], None
        if not shutil.which("nvidia-smi"):
            return
        try:
            self.proc = subprocess.Popen(
                ["nvidia-smi", "--query-gpu=utilization.gpu,memory.used",
                 "--format=csv,noheader,nounits", "-lms", "500"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
            threading.Thread(target=self._read, daemon=True).start()
        except Exception:
            self.proc = None

    def _read(self):
        for line in self.proc.stdout:
            try:
                util, mem = (float(x) for x in line.split(","))
                self.samples.append((util, mem))
            except ValueError:
                pass

    def stop(self):
        if self.proc is None:
            return None
        self.proc.terminate()
        util = sorted(u for u, _ in self.samples)
        if not util:
            return {"samples": 0}
        return {"samples": len(util), "interval_s": 0.5,
                "mean_pct": round(sum(util) / len(util), 1),
                "p50_pct": util[len(util) // 2], "max_pct": util[-1],
                "max_mem_mib": max(m for _, m in self.samples)}


def llm_usage(m, response):
    if not on():
        return
    try:
        m["http_status"] = response.status_code
        body = response.json()
        if not isinstance(body, dict):
            return
        m["model_served"] = body.get("model")
        usage = body.get("usage")
        if isinstance(usage, dict):
            m["input_tokens"] = usage.get("prompt_tokens")
            m["output_tokens"] = usage.get("completion_tokens")
            m["cached_tokens"] = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
            m["reasoning_tokens"] = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens")
    except Exception:
        pass


_SPEAK_VOICE_TAGS = re.compile(r"</?(?:speak|voice)\b[^>]*>")
_HAN = re.compile("[⺀-⿟㐀-䶿一-鿿豈-﫿\U00020000-\U0003ffff]")


def azure_billable_chars(text, is_ssml):
    # Azure bills every character sent, tags too, except <speak> and <voice>; a Han ideograph counts as two.
    if is_ssml:
        text = _SPEAK_VOICE_TAGS.sub("", text)
    return len(text) + len(_HAN.findall(text))


def tts_request(m, text, ssml):
    if not on():
        return
    sent = ssml if ssml else (text or "")
    m["mode"] = "ssml" if ssml else "text"
    m["chars_sent"] = len(sent)
    m["billable_chars"] = azure_billable_chars(sent, bool(ssml))
    if ssml:
        m["chars_spoken"] = len(re.sub(r"<[^>]+>", "", ssml))
