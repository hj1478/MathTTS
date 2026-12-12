"""Usage metering: one JSONL record per LLM call, OCR call, TTS call and stage.

OFF unless MATHTTS_METER=1. With the flag unset every function here returns at
once and writes nothing, so the pipeline runs exactly as it did; the flag is
the only switch. Measuring only: nothing here changes what a stage does or
returns, and a failure inside the meter is printed and swallowed, never raised.

Stdlib only. The pipeline calls it in these places and no others:
  pipeline/llm.py        chat_json         one "llm" record per HTTP attempt
  pipeline/ocr_vl.py     run_image         one "ocr" record per image
                         pipeline()        "compute" record for the model load
  pipeline/azure_tts.py  synth             one "tts" record per Azure call
  pipeline/run.py        stage(...)        one "stage" record per stage
  backend/job.py         stage(...), _speak   the same, for the service's job
  backend/modal_app.py   container start/stop ("container" records)

Every record carries:  ts, run, route, problem, stage, kind, pid  + its own
fields. run/route/problem are tags the driver sets (scripts/meter_run.py); they
live in the environment so child processes (node, tts_full.py) inherit them:
  MATHTTS_METER_RUN      run id (made up on first use if unset)
  MATHTTS_METER_ROUTE    e.g. local-default, local-dots, modal-warm
  MATHTTS_METER_PROBLEM  the unit the driver is working on (a document, a job)
  MATHTTS_METER_FILE     where to append (default work/metering/<run>.jsonl)
`item` on a record is the finer unit that one call was about (a page image, an
output audio file).

Failed and retried calls are records too: each attempt is its own line with
ok=false, so nothing is dropped and retries are counted from the lines.

Token counts come from the API response's own `usage` object and are never
estimated. Azure returns no billable-character count, so that one figure is
computed here from the text sent, by Azure's published rule (see
azure_billable_chars); the raw length is recorded beside it.
"""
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
_open = None        # the open driver stage: {"name", "t0", "cpu0", "fields", "gpu"}
_hw = None
_warned = False


def on():
    return os.environ.get(FLAG, "") not in ("", "0")


def _tag(name):
    return os.environ.get(f"{FLAG}_{name.upper()}") or None


def set_tags(**tags):
    """run= / route= / problem= for every later record, here and in child processes."""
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
    """Append one record. Never raises."""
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
    """Time a block and record it. Yields the record's fields, to add to:

        with meter.span("tts", provider="azure") as m:
            ...
            m["audio_s"] = 3.2

    ok defaults to True; an exception leaving the block makes it False and is
    re-raised untouched. Pass ok=False to make the block prove success itself.
    A "stage" span also names the stage for the records made inside it.
    """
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


# --- driver stages -------------------------------------------------------------
def _cpu():
    """(this process, its finished children) CPU seconds, user + system."""
    try:
        import resource
        s, c = resource.getrusage(resource.RUSAGE_SELF), resource.getrusage(resource.RUSAGE_CHILDREN)
        return s.ru_utime + s.ru_stime, c.ru_utime + c.ru_stime
    except Exception:
        return 0.0, 0.0


def stage(name, gpu=False, **fields):
    """A driver's stage marker: closes the stage that was open and opens `name`
    (None only closes). The closed stage becomes one "stage" record with its
    wall time, CPU seconds and, for gpu=True, GPU utilization sampled while it
    ran. run=/route=/problem= here set those tags."""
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
    """Decorator for a function that calls stage(): closes its last stage when
    it returns, or marks the open stage failed when it raises."""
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


# a process that exits with a stage still open (sys.exit on a failed stage) did not finish it
atexit.register(lambda: _close(ok=False, error="process exited with the stage open"))


# --- hardware --------------------------------------------------------------------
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
    """CPU model, core count and GPU name of this machine (looked up once)."""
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
    """GPU utilization and memory, sampled twice a second by ONE nvidia-smi
    process in loop mode (not a new process per sample). No GPU, no samples."""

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


# --- what each kind of call records ----------------------------------------------
def llm_usage(m, response):
    """Copy an OpenAI chat-completions response's own `usage` into span fields m.
    A response with no usage object (an error body) leaves the counts absent."""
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
# Han ideographs (hanja/kanji/hanzi): CJK Unified + Extension A + Compatibility + Extension B..
_HAN = re.compile("[⺀-⿟㐀-䶿一-鿿豈-﫿\U00020000-\U0003ffff]")


def azure_billable_chars(text, is_ssml):
    """Characters Azure bills for one text-to-speech request, by its published rule
    (source and the date it was checked: scripts/meter_prices.json, "azure_tts"):

      - everything sent counts: letters, punctuation, spaces, tabs, every other
        white-space character, and all SSML markup,
      - EXCEPT the <speak> and <voice> tags themselves,
      - and each Han ideograph (hanja in Korean text) counts as two. Hangul is one.

    Azure reports no such count per request, so this is computed, not read back.
    """
    if is_ssml:
        text = _SPEAK_VOICE_TAGS.sub("", text)
    return len(text) + len(_HAN.findall(text))


def tts_request(m, text, ssml):
    """The size of one Azure request into span fields m."""
    if not on():
        return
    sent = ssml if ssml else (text or "")
    m["mode"] = "ssml" if ssml else "text"
    m["chars_sent"] = len(sent)
    m["billable_chars"] = azure_billable_chars(sent, bool(ssml))
    if ssml:  # what is spoken, with every tag stripped: for chars per second of audio
        m["chars_spoken"] = len(re.sub(r"<[^>]+>", "", ssml))
