"""MathTTS as a web backend on Modal: image -> every stage's output + an mp3.

    modal deploy backend/modal_app.py      # production
    modal serve  backend/modal_app.py      # dev, hot-reloading temporary URL

The pipeline itself is backend/job.py, which calls the existing stage code
unchanged. This file is only the hosting around it:

  Worker (T4)   runs job.run_job on one image. OCR model loaded once per
                container (@modal.enter). Scales to zero after SCALEDOWN_S idle;
                at most MAX_WORKERS containers, so extra jobs queue instead of
                renting more GPUs.
  web (CPU)     FastAPI: POST /warmup, POST /jobs, GET /jobs/{id}, GET /audio/{id}.
                POST /jobs/{id}/formal-audio calls formal_tts (CPU, Azure only).
                Validates the upload and applies the per-IP limit BEFORE a GPU
                job is spawned. Never sees the Azure secret.
  cleanup       hourly: deletes job folders (upload, stage files), job records
                and audio older than RETENTION_S, and expired rate-limit slots.

Those three are the whole app. The OCR diagnostics are a separate app,
"mathtts-diag", in scripts/modal_diagnostics.py; they share pipeline_image().

State:
  Volume "mathtts-data"   /data/jobs/<id>/  upload.<ext>, ocr/, stitched/, audio.mp3
                          (worker only; kept for debugging, never read by the web)
  Dict   "mathtts-jobs"   job:<id> -> status record (what GET /jobs returns)
                          audio:<id> -> {"data": mp3 bytes, "created"} (GET /audio)
                          audio:<id>:<n> -> the same for problem n of a page (GET /audio/<id>/<n>)
                          audio:<id>:formal, audio:<id>:<n>:formal -> the formal reading's
                          MP3 (GET /audio/...?style=formal), made only when a
                          listener asks (POST /jobs/<id>/formal-audio -> formal_tts)
                          rl:<ip>|<hour>|<n> -> rate-limit slots (see limits.py)

Checked against the Modal Python SDK 1.6.2 (2026-10). Parameter names that
changed from older Modal versions: scaledown_window (was
container_idle_timeout), max_containers (was concurrency_limit),
@modal.concurrent (was allow_concurrent_inputs), add_local_* (was Mount).
"""
import os
import secrets
import shutil
import time
from pathlib import Path

import modal

# local: the repo, for add_local_* sources. In the container the repo files are
# copied to /root at the same relative paths; backend/job.py puts pipeline/ on
# sys.path.
REPO = Path(__file__).resolve().parent.parent if modal.is_local() else Path("/root")

# Module top level stays light: `modal deploy` imports this file on the laptop,
# and the weight-download build step imports it before backend/ is copied in.
# Pipeline, model and backend.* imports live inside the functions that use them.

# --- config ------------------------------------------------------------------
# Comma-separated browser origins allowed by CORS. Read at deploy/serve time and
# passed to the web container via env=, so this one value is the only setting:
#   MATHTTS_CORS_ORIGINS="https://app.example.com" modal deploy backend/modal_app.py
# Localhost dev servers are always added. Native mobile apps send no Origin and
# are unaffected.
DEV_ORIGINS = ["http://localhost:3000", "http://localhost:5173", "http://localhost:8081",
               "http://127.0.0.1:3000", "http://127.0.0.1:5173"]
CORS_ORIGINS = os.environ.get("MATHTTS_CORS_ORIGINS", "")

# --- metering (pipeline/meter.py) ----------------------------------------------
# Everything metering changes in this file hangs off this one flag, read at
# deploy time and passed to the containers:
#   MATHTTS_METER=1 modal deploy backend/modal_app.py
# deploys a SEPARATE app, "mathtts-meter", with its own URL, volume and job
# store, so its billed cost can be read on its own (`modal billing report`) and
# the production app is never touched. Its workers append the meter's records
# to /data/metering/<container>.jsonl. Its per-IP limits are not applied so one
# driver can run a whole sample (scripts/meter_modal.py); stop the app after.
# Without the flag none of this exists and the app deploys as before.
METER = os.environ.get("MATHTTS_METER", "") not in ("", "0")
METER_ENV = {"MATHTTS_METER": "1"} if METER else {}

RATE_LIMIT_PER_HOUR = 10       # jobs per client IP per clock hour (not applied when METER)
WARMUP_LIMIT_PER_HOUR = 30     # POST /warmup per client IP per clock hour (own budget)
FORMAL_AUDIO_LIMIT_PER_HOUR = 30  # POST /jobs/{id}/formal-audio that reach Azure, the same way
MAX_WORKERS = 2                # concurrent GPU containers
SCALEDOWN_S = 90               # idle seconds before a worker container stops
# The OCR model runs in a child process (backend/ocr_proc.py). An OCR call
# still running after OCR_CUTOFF_S is a hang: the worker SIGKILLs the child,
# which frees the GPU, and retires the container (docs/FINDINGS.md, 2026-10-16).
# Modal's own function timeout is only a backstop above that: it raises
# InputCancellation in the main thread and cannot stop a hung native call.
OCR_CUTOFF_S = 300
# Paddle's default auto_growth GPU allocator hangs the first OCR call in a fresh
# process most of the time; naive_best_fit went 10/10 on a T4 with identical
# output (PaddleOCR #17693, #17640; docs/FINDINGS.md, 2026-10-16). Set in the OCR
# child's environment before paddle is imported.
OCR_ENV = {"FLAGS_allocator_strategy": "naive_best_fit"}
JOB_TIMEOUT_S = OCR_CUTOFF_S + 120   # + speech (speak.js has its own 120 s limit) + TTS
STARTUP_TIMEOUT_S = 300              # container start + model load in the child
RETENTION_S = 24 * 3600        # uploads, audio and job records
# GET /jobs asks Modal whether a queued/running job's call has ended (crashed)
# only when its record has gone this long without an update: the check adds
# ~0.24 s to a poll (docs/FINDINGS.md, 2026-10-19), and a live worker writes at each stage.
LOST_CHECK_AFTER_S = 10
# ...and then not on every poll (one every 0.5 s) but this often, per web
# container: a lost job is reported at most this much later.
LOST_CHECK_EVERY_S = 5
# A running job's record is written at every stage and Modal stops the call at
# JOB_TIMEOUT_S, so a running record this old has no worker behind it, whatever
# Modal answers (or fails to answer) about the call.
RUNNING_LOST_AFTER_S = JOB_TIMEOUT_S + 60
# POST /jobs writes call:<id> right after the spawn. A queued job still without
# it after this long lost its spawn (the web container died between the two).
SPAWN_LOST_AFTER_S = 60
# One throwaway OCR call when a worker starts: the first inference in a fresh
# process takes ~6.5 s against ~3.7 s after it (docs/FINDINGS.md, 2026-10-19), and
# loading the model alone does not pay that. Hidden behind POST /warmup.
WARMUP_IMAGE = "fixtures/question_1.png"
WARMUP_CALL_S = 60             # cutoff for that call (it takes ~6.5 s)
GPU = "T4"
# The image build step that bakes the weights only needs paddle importable with
# a GPU build; keep it on one GPU type so changing GPU doesn't rebuild that layer.
WEIGHTS_BUILD_GPU = "T4"

APP_NAME = "mathtts" if not METER else "mathtts-meter"
DATA = Path("/data")
JOBS_DIR = DATA / "jobs"

app = modal.App(APP_NAME, tags={"purpose": "metering"} if METER else None)
volume = modal.Volume.from_name(f"{APP_NAME}-data", create_if_missing=True)
store = modal.Dict.from_name(f"{APP_NAME}-jobs", create_if_missing=True)
azure = modal.Secret.from_name("azure-speech")  # SPEECH_KEY, SPEECH_REGION

# --- images ------------------------------------------------------------------
PADDLE_GPU_INDEX = "https://www.paddlepaddle.org.cn/packages/stable/cu126/"


def _download_weights():
    """Image build step: fetch the OCR weights into ~/.paddlex so cold starts don't.

    Same constructor arguments as ocr_vl.pipeline(photo_models=True), which is
    what the worker's OCR child loads, so it downloads exactly those models
    (the two page clean-up models for camera photos included).
    """
    from paddleocr import PaddleOCRVL
    PaddleOCRVL(vl_rec_backend="native", device="gpu",
                use_doc_orientation_classify=True, use_doc_unwarping=True,
                use_seal_recognition=False, use_chart_recognition=False)


def pipeline_image(paddle="gpu"):
    """The image with the whole pipeline: OCR, speak.js, Azure TTS.

    paddle="gpu" is the worker's image. paddle="cpu" swaps in the CPU build of
    the same Paddle version, for CPU-only diagnostics (scripts/modal_diagnostics.py):
    paddlepaddle-gpu cannot even be imported without the NVIDIA driver
    (docs/FINDINGS.md, 2026-10-16). Every other layer is the same.
    """
    image = (
        modal.Image.debian_slim(python_version="3.11")
        .apt_install("curl", "ca-certificates", "gnupg", "libgl1", "libglib2.0-0",
                     "libgomp1", "libssl3", "libasound2")
        # Node 22 LTS for pipeline/speech/speak.js (Debian's own nodejs is too old)
        .run_commands("curl -fsSL https://deb.nodesource.com/setup_22.x | bash -",
                      "apt-get install -y nodejs")
    )
    if paddle == "gpu":
        # pyproject.toml pins the CPU paddlepaddle==3.3.1; the worker needs the
        # CUDA build of the same version, which is published on Paddle's own index.
        image = image.pip_install("paddlepaddle-gpu==3.3.1", extra_index_url=PADDLE_GPU_INDEX)
    else:
        image = image.pip_install("paddlepaddle==3.3.1")
    image = image.uv_pip_install("paddleocr==3.8.0", "paddlex[ocr]==3.8.0",
                                 "azure-cognitiveservices-speech==1.50.0")
    if paddle == "gpu":
        image = image.run_function(_download_weights, gpu=WEIGHTS_BUILD_GPU)
    else:
        # the same models; a shell step, so the build doesn't import this module
        image = image.run_commands(
            'python -c "from paddleocr import PaddleOCRVL; '
            "PaddleOCRVL(vl_rec_backend='native', device='cpu', "
            "use_doc_orientation_classify=False, use_doc_unwarping=False, "
            'use_seal_recognition=False, use_chart_recognition=False)"')
    image = (
        image
        # pipeline/speech dependencies, from the lockfile (temml, speech-rule-engine)
        .add_local_file(REPO / "pipeline" / "speech" / "package.json", "/root/pipeline/speech/package.json",
                        copy=True)
        .add_local_file(REPO / "pipeline" / "speech" / "package-lock.json",
                        "/root/pipeline/speech/package-lock.json", copy=True)
        .run_commands("cd /root/pipeline/speech && npm ci --omit=dev")
    )
    return _with_pipeline_source(image)


def _with_pipeline_source(image):
    """Pipeline source last: editing it doesn't rebuild the layers above.
    Only the stage files job.py runs — never .env (azure_tts would load it)."""
    return (
        image
        .add_local_file(REPO / "pipeline" / "speech" / "speak.js", "/root/pipeline/speech/speak.js")
        .add_local_file(REPO / "pipeline" / "speech" / "casual.js", "/root/pipeline/speech/casual.js")
        .add_local_file(REPO / "pipeline" / "normalize.py", "/root/pipeline/normalize.py")
        .add_local_file(REPO / "pipeline" / "ocr_vl.py", "/root/pipeline/ocr_vl.py")
        .add_local_file(REPO / "pipeline" / "azure_tts.py", "/root/pipeline/azure_tts.py")
        .add_local_file(REPO / "pipeline" / "meter.py", "/root/pipeline/meter.py")
        .add_local_file(REPO / "backend" / "job.py", "/root/backend/job.py")
        .add_local_file(REPO / "backend" / "limits.py", "/root/backend/limits.py")
        .add_local_file(REPO / "backend" / "ocr_proc.py", "/root/backend/ocr_proc.py")
        .add_local_file(REPO / "backend" / "problems.py", "/root/backend/problems.py")
        .add_local_file(REPO / WARMUP_IMAGE, f"/root/{WARMUP_IMAGE}")
    )


worker_image = pipeline_image("gpu")

web_image = (
    modal.Image.debian_slim(python_version="3.11")
    .uv_pip_install("fastapi[standard]==0.115.12", "pillow==11.2.1")
    .add_local_file(REPO / "backend" / "limits.py", "/root/backend/limits.py")
    .add_local_file(REPO / "backend" / "progress.py", "/root/backend/progress.py")
)


# Azure TTS alone, for the formal reading's MP3 on request (formal_tts): the
# Speech SDK and the stage-4 code, without the OCR stack or a GPU.
tts_image = (
    modal.Image.debian_slim(python_version="3.11")
    .apt_install("ca-certificates", "libssl3", "libasound2")
    .uv_pip_install("azure-cognitiveservices-speech==1.50.0")
    .add_local_file(REPO / "pipeline" / "normalize.py", "/root/pipeline/normalize.py")
    .add_local_file(REPO / "pipeline" / "azure_tts.py", "/root/pipeline/azure_tts.py")
    .add_local_file(REPO / "pipeline" / "meter.py", "/root/pipeline/meter.py")
    .add_local_file(REPO / "backend" / "job.py", "/root/backend/job.py")
    .add_local_file(REPO / "backend" / "limits.py", "/root/backend/limits.py")
    .add_local_file(REPO / "backend" / "problems.py", "/root/backend/problems.py")
)


# --- job records -------------------------------------------------------------
def _key(job_id):
    return f"job:{job_id}"


def _audio_key(job_id, problem=None, formal=False):
    # problem: 1-based, for one problem's MP3 on a page of several
    # formal: the formal reading's MP3 instead of the casual one
    key = f"audio:{job_id}" if problem is None else f"audio:{job_id}:{problem}"
    return key + ":formal" if formal else key


def _call_key(job_id):
    # its own key: the worker is the only writer of job:<id> once spawned
    return f"call:{job_id}"


def _job_dir(job_id):
    return JOBS_DIR / job_id


def _record_failure(job_id, code, message):
    rec = store.get(_key(job_id)) or {}
    rec.update(status="failed", stage=None, updated=time.time(),
               error={"code": code, "message": message})
    store.put(_key(job_id), rec)


def _trace(job_id, event, **fields):
    """One latency-profiling log line (docs/FINDINGS.md, 2026-10-19). Logging only.
    Wall-clock epoch, so worker and web lines can be merged."""
    extra = "".join(f" {k}={v}" for k, v in fields.items())
    print(f"[trace] {job_id} {time.time():.3f} {event}{extra}", flush=True)


def _retire_container():
    """Take no more inputs: the container exits once the current input returns.

    Used instead of crashing it: Modal reschedules a crashed container's input
    (indefinitely, for a deployed app, whatever retries= says), while an input
    that returns is finished.
    """
    import modal.experimental
    modal.experimental.stop_fetching_inputs()


# --- worker ------------------------------------------------------------------
@app.cls(image=worker_image, gpu=GPU, secrets=[azure], volumes={DATA: volume}, env=METER_ENV,
         max_containers=MAX_WORKERS, scaledown_window=SCALEDOWN_S, timeout=JOB_TIMEOUT_S,
         startup_timeout=STARTUP_TIMEOUT_S, retries=0, memory=16384)
class Worker:
    @modal.enter()
    def load(self):
        # azure_tts.make_config reads AZURE_SPEECH_*; the Modal secret is named
        # SPEECH_*. Map once here so the stage code stays unchanged.
        os.environ["AZURE_SPEECH_KEY"] = os.environ.get("SPEECH_KEY", "")
        os.environ["AZURE_SPEECH_REGION"] = os.environ.get("SPEECH_REGION", "")
        os.environ.pop("AZURE_SPEECH_ENDPOINT", None)
        from backend.ocr_proc import OcrProcess
        from pipeline import meter
        t_load = time.monotonic()
        if METER:  # one file per container (set before the OCR child inherits it)
            self.task = os.environ.get("MODAL_TASK_ID", "unknown")
            os.environ["MATHTTS_METER_FILE"] = str(DATA / "metering" / f"{self.task}.jsonl")
            os.environ["MATHTTS_METER_ROUTE"] = "modal"
        # the model loads once per container, in the child; killed if loading hangs
        self.ocr = OcrProcess("gpu", env=OCR_ENV)
        # load + warm-up call stay inside Modal's startup_timeout, with 30 s for the
        # container itself, so a slow start fails here (logged, child killed)
        # rather than being cut off by Modal mid-load
        self.ocr.start(timeout=STARTUP_TIMEOUT_S - 30 - WARMUP_CALL_S)
        # raises (and so fails this container's start) if the call hangs or errors
        t = time.monotonic()
        self.ocr.run(REPO / WARMUP_IMAGE, Path("/tmp/warmup-ocr"), timeout=WARMUP_CALL_S)
        print(f"[worker] OCR process ready: {self.ocr.info}; warm-up OCR call "
              f"{time.monotonic() - t:.1f}s", flush=True)
        if METER:
            meter.record("container", "start", task=self.task, gpu=GPU, hw=meter.hardware(),
                         load_s=round(time.monotonic() - t_load, 2),
                         warmup_call_s=round(time.monotonic() - t, 2))

    @modal.exit()
    def unload(self):
        self.ocr.close()
        if METER:
            from pipeline import meter
            meter.record("container", "stop", task=self.task)
            volume.commit()  # the records written since the last background commit

    @modal.method()
    def warm(self):
        """POST /warmup: no work. Calling it starts a container (load() above)
        if none is idle; the container then stays up for SCALEDOWN_S."""
        return self.ocr.info

    @modal.method()
    def run(self, job_id, image_bytes, ext, photo=False):
        done = False
        if METER:
            from pipeline import meter
            meter.set_tags(problem=job_id)
            t_job = time.monotonic()
        try:
            done = self._run(job_id, image_bytes, ext, photo)
        finally:
            if METER:  # the whole job as the worker saw it, failed ones included
                meter.record("job", "job", task=self.task, ok=done,
                             wall_s=round(time.monotonic() - t_job, 3))
            # Nothing the web serves is on the volume; a job's files are kept for
            # debugging. Commit at once only when the job failed. A finished job's
            # files go in Modal's background commit (or at container exit), which
            # keeps the ~0.5-0.9 s commit off the path to this worker's next job.
            if not done:
                _trace(job_id, "volume_commit_start")
                volume.commit()
                _trace(job_id, "volume_commit_end")

    def _run(self, job_id, image_bytes, ext, photo):
        _trace(job_id, "worker_picked_up", photo=photo)
        from modal.exception import InputCancellation

        from backend import job
        from backend.ocr_proc import OcrTimeout

        # Run once. A job that already started reaches here again only if Modal
        # rescheduled it after its container crashed; report that, don't re-run.
        rec = store.get(_key(job_id)) or {}
        _trace(job_id, "started_check_read")
        if rec.get("started"):
            print(f"[job {job_id}] rescheduled after a crash; not re-running")
            if rec.get("status") != "failed":
                _record_failure(job_id, "worker_lost", job.JOB_ERROR_MESSAGES["worker_lost"])
            return False
        if rec.get("status") == "failed":
            # already reported to the client (GET /jobs gave up on it while it
            # queued); "failed" is final, so don't run it into "done"
            print(f"[job {job_id}] already failed before it started; not running")
            return False

        def update(**fields):
            # Once spawned, the worker is the only writer of job:<id> (the web
            # writes it only after the call has ended), so it keeps the record
            # here and puts it whole: one round trip, no get first.
            rec.update(fields, updated=time.time())
            what = ",".join(fields)
            _trace(job_id, "write_start", fields=what)
            store.put(_key(job_id), rec)
            _trace(job_id, "write_end", fields=what)

        workdir = _job_dir(job_id)
        workdir.mkdir(parents=True, exist_ok=True)
        image = workdir / f"upload{ext}"
        image.write_bytes(image_bytes)
        _trace(job_id, "upload_saved", bytes=len(image_bytes))
        update(status="running", stage="ocr", started=time.time())

        def ocr(img, out_dir, device, photo=False):  # ocr_vl.run_image, in the killable child
            _trace(job_id, "ocr_start")
            try:
                return self.ocr.run(img, out_dir, timeout=OCR_CUTOFF_S, photo=photo)
            finally:
                _trace(job_id, "ocr_end")

        stages, unsent = {}, False

        def on_stage(s):
            # one write per stage change, carrying the outputs finished before it
            nonlocal unsent
            _trace(job_id, f"stage_{s}_start")
            if s != rec.get("stage") or unsent:
                update(stage=s, stages=stages)
                unsent = False

        def output(key, value):  # GET /jobs shows each stage's text from the next write on
            nonlocal unsent
            _trace(job_id, f"output_{key}_ready")
            stages[key] = value
            unsent = True

        try:
            result = job.run_job(image, workdir, "gpu", ocr=ocr,
                                 on_stage=on_stage, on_output=output, photo=photo)
            _trace(job_id, "run_job_returned")
        except InputCancellation:  # Modal's backstop timeout, or a cancel
            print(f"[job {job_id}] cancelled; killing OCR and retiring this container")
            self.ocr.kill()
            _record_failure(job_id, "timeout", job.JOB_ERROR_MESSAGES["timeout"])
            _retire_container()
            return False
        except job.JobError as e:
            code = "timeout" if isinstance(e.__cause__, OcrTimeout) else e.code
            print(f"[job {job_id}] failed: {code}: {e.detail}")
            update(status="failed", stage=None, stages=stages,
                   error={"code": code, "message": job.JOB_ERROR_MESSAGES[code]})
            # Killed at the cutoff, crashed, or still stuck after SIGKILL: either
            # way no usable model here now. An OCR timeout retires the container
            # even if the child looks alive, rather than trust that GPU again.
            if isinstance(e.__cause__, OcrTimeout) or not self.ocr.alive():
                _retire_container()
            return False
        except Exception as e:
            print(f"[job {job_id}] internal error: {type(e).__name__}: {e}")
            update(status="failed", stage=None, stages=stages,
                   error={"code": "internal_error",
                          "message": job.JOB_ERROR_MESSAGES["internal_error"]})
            return False

        # Storing the audio can fail too (a missing MP3, a Dict error). Caught
        # here, it is an internal_error; escaping, the record would stay
        # "running" and later read as worker_lost.
        try:
            detail = result["audio"].pop("_detail", "")
            for i, pa in enumerate(result["audio"].get("problems") or [], 1):
                pdetail = pa.pop("_detail", "")
                if pa["status"] == "ready":
                    data = (workdir / job.problem_audio_name(i)).read_bytes()
                    store.put(_audio_key(job_id, i), {"data": data, "created": rec["created"]})
                else:
                    print(f"[job {job_id}] problem {i} audio {pa['status']}: {pdetail}")
            if result["audio"]["status"] == "ready":
                # in the Dict, not on the volume: no commit/reload between the worker
                # and GET /audio (docs/FINDINGS.md, 2026-10-19). Written before "done".
                data = (workdir / job.AUDIO_NAME).read_bytes()
                store.put(_audio_key(job_id), {"data": data, "created": rec["created"]})
                _trace(job_id, "audio_put", bytes=len(data))
            else:
                print(f"[job {job_id}] audio {result['audio']['status']}: {detail}")
        except Exception as e:
            print(f"[job {job_id}] internal error storing audio: {type(e).__name__}: {e}")
            update(status="failed", stage=None, stages=stages,
                   error={"code": "internal_error",
                          "message": job.JOB_ERROR_MESSAGES["internal_error"]})
            return False
        # GET /jobs reads a done job's stages from result; the running copy would
        # only double every later poll's read
        rec.pop("stages", None)
        update(status="done", stage=None, result=result)
        _trace(job_id, "worker_return")
        return True


# --- the formal reading's audio, on request ------------------------------------
@app.function(image=tts_image, secrets=[azure], timeout=120, scaledown_window=120,
              max_containers=2, retries=0, env=METER_ENV)
def formal_tts(ssml):
    """One formal reading through Azure -> (status, detail, MP3 bytes or None).
    Runs only when a listener presses the button (POST /jobs/{id}/formal-audio)."""
    # azure_tts.make_config reads AZURE_SPEECH_*; the Modal secret is named SPEECH_*
    os.environ["AZURE_SPEECH_KEY"] = os.environ.get("SPEECH_KEY", "")
    os.environ["AZURE_SPEECH_REGION"] = os.environ.get("SPEECH_REGION", "")
    os.environ.pop("AZURE_SPEECH_ENDPOINT", None)
    from backend import job
    return job.formal_audio(ssml)


# same wording as job.AUDIO_MESSAGES (job.py is not in the web image)
FORMAL_AUDIO_MESSAGES = {
    "ready": "음성이 준비되었습니다.",
    "quota_reached": "이번 달 음성 합성 한도에 도달했습니다. 텍스트 결과는 정상적으로 확인할 수 있습니다.",
    "skipped": "인식할 수 없는 수식이 있어 음성을 만들지 않았습니다. 텍스트 결과를 확인해 주세요.",
    "failed": "음성 합성에 실패했습니다. 텍스트 결과는 정상적으로 확인할 수 있습니다.",
}


# --- web API -----------------------------------------------------------------
def _origins():
    extra = [o.strip().rstrip("/") for o in CORS_ORIGINS.split(",") if o.strip()]
    return list(dict.fromkeys(extra + DEV_ORIGINS))


@app.function(image=web_image, env={"MATHTTS_CORS_ORIGINS": CORS_ORIGINS, **METER_ENV},
              scaledown_window=300)
@modal.concurrent(max_inputs=50)
@modal.asgi_app(label=APP_NAME)
def web():
    import asyncio

    from fastapi import FastAPI, Request
    from fastapi.middleware.cors import CORSMiddleware
    from fastapi.responses import JSONResponse, Response
    from starlette.exceptions import HTTPException

    from backend import limits, progress

    def error(status, code, message, headers=None):
        return JSONResponse({"error": {"code": code, "message": message}},
                            status_code=status, headers=headers)

    def catch_all(app):
        """An unhandled exception -> 500 in the standard error body. Added before
        CORS so it runs inside it: the 500 still carries the CORS headers, and a
        browser client sees the error instead of a CORS failure."""
        async def wrapped(scope, receive, send):
            if scope["type"] != "http":
                return await app(scope, receive, send)
            started = False

            async def send_tracked(message):
                nonlocal started
                started = started or message["type"] == "http.response.start"
                await send(message)
            try:
                await app(scope, receive, send_tracked)
            except Exception as e:
                if started:
                    raise
                print(f"[web] internal error on {scope.get('path')}: {type(e).__name__}: {e}",
                      flush=True)
                await error(500, "internal_error",
                            "서버 오류가 발생했습니다. 잠시 후 다시 시도해 주세요.")(scope, receive, send)
        return wrapped

    api = FastAPI(title="MathTTS", docs_url=None, redoc_url=None, openapi_url=None)
    api.add_middleware(catch_all)
    api.add_middleware(CORSMiddleware, allow_origins=_origins(),
                       allow_methods=["GET", "POST"], allow_headers=["*"],
                       expose_headers=["Retry-After"])

    @api.exception_handler(HTTPException)
    async def http_error(request, exc):
        # FastAPI's own 404 (unknown path) and 405 (wrong method), in the same body
        if exc.status_code == 404:
            return error(404, "not_found", "요청한 주소가 없습니다.")
        if exc.status_code == 405:
            return error(405, "method_not_allowed", "이 주소에서 지원하지 않는 요청 방식입니다.",
                         headers=exc.headers)
        code = "internal_error" if exc.status_code >= 500 else "bad_request"
        return error(exc.status_code, code, str(exc.detail), headers=exc.headers)

    async def take_slot(who, limit=RATE_LIMIT_PER_HOUR):
        """-> (slot key or None, retry_after_seconds).
        Read every slot at once, then claim a free one with put-if-absent: two
        round trips, instead of one per slot already used this hour. A taken
        slot stays taken for the window, so only free ones are worth trying."""
        now = time.time()
        if METER:  # no limit on the metering app: one driver runs a whole sample
            return f"rl:meter:{who}:{now}", 0
        keys = [f"rl:{k}" for k in limits.slot_keys(who, now, limit)]
        taken = await asyncio.gather(*(store.contains.aio(k) for k in keys))
        for key, used in zip(keys, taken):
            if not used and await store.put.aio(key, now, skip_if_exists=True):
                return key, 0
        return None, limits.retry_after(now)

    def client_ip(request):
        # an IPv6 client is counted by its /64 (limits.client_key)
        return limits.client_key(request.client.host if request.client else "unknown")

    @api.post("/warmup", status_code=202)
    async def warmup(request: Request):
        # its own slots ("warm:<ip>"), so warming never uses up a job slot
        slot, wait = await take_slot(f"warm:{client_ip(request)}", WARMUP_LIMIT_PER_HOUR)
        if slot is None:
            return error(429, "rate_limited",
                         f"요청이 너무 많습니다. 한 시간에 {WARMUP_LIMIT_PER_HOUR}번까지 요청할 수 있습니다.",
                         headers={"Retry-After": str(wait)})
        # fire and forget: the container start (and model load) happens in the
        # background; this returns before it
        await Worker().warm.spawn.aio()
        return {"status": "warming"}

    @api.post("/jobs", status_code=202)
    async def create_job(request: Request):
        t_recv = time.time()
        # 1. size: refuse on the declared length before reading the body
        # (no length = chunked upload, whose size is unknown until it is all read)
        declared = request.headers.get("content-length", "")
        if not declared.isdigit():
            return error(411, "length_required", "Content-Length 헤더가 필요합니다.")
        if int(declared) > limits.MAX_UPLOAD_BYTES + limits.MULTIPART_SLACK:
            return error(413, "file_too_large", "이미지는 5MB 이하만 올릴 수 있습니다.")
        try:
            form = await request.form(max_files=1, max_fields=1)
        except Exception:
            return error(400, "bad_request", "multipart/form-data 형식의 'image' 필드가 필요합니다.")
        upload = form.get("image")
        if upload is None or not hasattr(upload, "read"):
            return error(400, "bad_request", "multipart/form-data 형식의 'image' 필드가 필요합니다.")
        data = await upload.read(limits.MAX_UPLOAD_BYTES + 1)
        # optional: "camera" = taken with a camera just now, so the page may be
        # tilted, curled or sideways and the OCR cleans it up first
        photo = form.get("source") == "camera"
        await form.close()
        t_body = time.time()
        if len(data) > limits.MAX_UPLOAD_BYTES:
            return error(413, "file_too_large", "이미지는 5MB 이하만 올릴 수 있습니다.")
        if not data:
            return error(400, "empty_file", "빈 파일입니다.")

        # 2. type: the bytes decide, not the declared Content-Type
        ext = limits.sniff_image(data)
        if ext is None:
            if limits.is_heic(data):
                return error(415, "heic_not_supported",
                             "HEIC 사진은 지원하지 않습니다. JPEG 또는 PNG로 저장해 다시 올려 주세요.")
            return error(415, "unsupported_type", "PNG, JPEG, WebP, BMP, TIFF 이미지만 올릴 수 있습니다.")
        # Pillow parses up to 5 MB: off the event loop, so it doesn't stall the
        # other requests this container is serving (up to 50 at once)
        reason = await asyncio.to_thread(limits.check_decodes, data)
        if reason:
            print(f"[upload] rejected undecodable image: {reason}")
            return error(422, "invalid_image", "이미지를 열 수 없습니다. 다른 파일로 다시 시도해 주세요.")

        t_valid = time.time()
        # 3. per-IP limit, shared across web containers via the Dict
        slot, wait = await take_slot(client_ip(request))
        t_slot = time.time()
        if slot is None:
            return error(429, "rate_limited",
                         f"요청이 너무 많습니다. 한 시간에 {RATE_LIMIT_PER_HOUR}개까지 처리할 수 있습니다.",
                         headers={"Retry-After": str(wait)})

        # 4. only now: a GPU job
        job_id = secrets.token_hex(12)
        now = time.time()
        await store.put.aio(_key(job_id), {"status": "queued", "stage": None,
                                           "created": now, "updated": now})
        t_rec = time.time()
        try:
            call = await Worker().run.spawn.aio(job_id, data, ext, photo)
        except Exception as e:
            # No GPU job exists. Give the slot back (nothing ran) and close the
            # record, so it never sits "queued" with no worker behind it.
            print(f"[job {job_id}] spawn failed: {type(e).__name__}: {e}", flush=True)
            await store.put.aio(_key(job_id), {
                "status": "failed", "stage": None, "created": now, "updated": time.time(),
                "error": {"code": "internal_error",
                          "message": "처리를 시작하지 못했습니다. 잠시 후 다시 시도해 주세요."}})
            await store.pop.aio(slot, None)
            return error(503, "service_unavailable",
                         "지금은 처리를 시작할 수 없습니다. 잠시 후 다시 시도해 주세요.")
        t_spawn = time.time()
        await store.put.aio(_call_key(job_id), {"id": call.object_id, "created": now})
        for event, t in (("post_received", t_recv), ("post_body_read", t_body),
                         ("post_validated", t_valid), ("post_slot_taken", t_slot),
                         ("post_record_put", t_rec), ("post_spawned", t_spawn)):
            print(f"[trace] {job_id} {t:.3f} {event}", flush=True)
        _trace(job_id, "post_return")
        return {"id": job_id, "status": "queued", "status_url": f"/jobs/{job_id}"}

    # Failures to reach Modal at all, as opposed to an outcome of the call: a gRPC
    # error (modal's NotFoundError etc. derive from it), a dropped connection.
    from grpclib import GRPCError
    from modal.exception import ClientClosed, ConnectionError as ModalConnectionError
    unreachable = (GRPCError, ModalConnectionError, ClientClosed, OSError)

    # job id -> [its call's id once read (it never changes), when this container
    # last asked about it]
    asked = {}

    async def call_ended(job_id, rec):
        """True once the spawned call has certainly finished, by return or by crash
        (out-of-memory, timeout, lost container). False while it may still run,
        when Modal can't be asked right now, and when it was asked less than
        LOST_CHECK_EVERY_S ago: failed is final, so a live job must not be
        marked failed over a network blip."""
        if len(asked) > 1000:  # jobs long finished; a job still polled is read again
            asked.clear()
        seen = asked.setdefault(job_id, [None, 0.0])
        if time.time() - seen[1] < LOST_CHECK_EVERY_S:
            return False
        seen[1] = time.time()
        if seen[0] is None:
            call = await store.get.aio(_call_key(job_id))
            if not call:
                # spawn in flight, or lost with the web container that made it
                return time.time() - rec["created"] > SPAWN_LOST_AFTER_S
            seen[0] = call["id"]
        try:
            await modal.FunctionCall.from_id(seen[0]).get.aio(timeout=0)
        except TimeoutError:
            return False  # builtin TimeoutError: no output yet, still queued or running
        except unreachable as e:
            print(f"[job {job_id}] call status unknown: {type(e).__name__}: {e}", flush=True)
            return False
        except Exception:
            # the call's outcome: FunctionTimeoutError, InternalFailure (crash),
            # RemoteError, OutputExpiredError, or run()'s own exception
            return True
        return True

    def problem_number(s):
        """A problem's 1-based number from the URL, or None. isascii: "²".isdigit()
        is True, but int("²") raises; the length: int() also raises on a digit
        string longer than 4300 (a 500, not a 404), and no page has 10,000 problems."""
        return int(s) if s.isascii() and s.isdigit() and len(s) <= 4 else None

    def audio_url(request, name, **params):
        proto = request.headers.get("x-forwarded-proto")
        url = request.url_for(name, **params)
        return str(url.replace(scheme=proto) if proto else url)

    @api.post("/jobs/{job_id}/formal-audio")
    async def make_formal_audio(job_id: str, request: Request, problem: str = ""):
        """The formal reading's MP3, made now if it has not been: the one place the
        formal reading reaches Azure. `problem` (1-based) on a page of several."""
        rec = await store.get.aio(_key(job_id)) if job_id.isalnum() else None
        if rec is None:
            return error(404, "not_found", "작업을 찾을 수 없습니다. 24시간이 지나 삭제되었을 수 있습니다.")
        if rec.get("status") != "done":
            return error(409, "not_done", "아직 처리가 끝나지 않았습니다.")
        n = problem_number(problem) if problem else None
        if problem and n is None:
            return error(404, "not_found", "문제를 찾을 수 없습니다.")

        def pick(result):
            """-> (speech, audio entry) of the page or of problem n, or None."""
            parts = result["stages"].get("problems")
            if n is None:
                return None if parts else (result["stages"]["speech"], result["audio"])
            entries = result["audio"].get("problems") or []
            if not parts or not 1 <= n <= len(parts) or len(entries) != len(parts):
                return None
            return parts[n - 1]["speech"], entries[n - 1]

        found = pick(rec["result"])
        formal = found and found[0].get("formal")
        if not formal:
            return error(404, "no_formal_reading", "이 문제에는 정확하게 읽기가 없습니다.")
        name, params = (("get_audio", {}) if n is None
                        else ("get_problem_audio", {"n": str(n)}))
        url = audio_url(request, name, job_id=job_id, **params) + "?style=formal"

        def answer(status):
            return {"status": status, "message": FORMAL_AUDIO_MESSAGES[status],
                    "url": url if status == "ready" else None}

        if (found[1].get("formal") or {}).get("status") == "ready":
            return answer("ready")  # made before: no second Azure call
        if not formal["strict_ok"] or not formal["ssml"]:
            return answer("skipped")
        # The MP3 can be stored without the record saying so: the record is read
        # and then written (below), so of two requests at once for two problems
        # the later write drops the other's entry. Then only the record is
        # mended here; Azure is not asked again.
        if not await store.contains.aio(_audio_key(job_id, n, formal=True)):
            slot, wait = await take_slot(f"tts:{client_ip(request)}", FORMAL_AUDIO_LIMIT_PER_HOUR)
            if slot is None:
                return error(429, "rate_limited",
                             f"요청이 너무 많습니다. 한 시간에 {FORMAL_AUDIO_LIMIT_PER_HOUR}번까지 요청할 수 있습니다.",
                             headers={"Retry-After": str(wait)})
            try:
                status, detail, data = await formal_tts.remote.aio(formal["ssml"])
            except Exception as e:
                status, detail, data = "failed", f"{type(e).__name__}: {e}", None
            if status != "ready" or not data:
                print(f"[job {job_id}] formal audio {problem or 'page'} {status}: {detail}", flush=True)
                return answer(status if status != "ready" else "failed")  # not recorded: may be asked again
            await store.put.aio(_audio_key(job_id, n, formal=True),
                                {"data": data, "created": rec["created"]})
        # the job is done, so the worker no longer writes its record; re-read it
        # right before the write, another problem's formal audio may have been
        # recorded meanwhile
        rec = await store.get.aio(_key(job_id)) or rec
        pick(rec["result"])[1]["formal"] = {"status": "ready",
                                             "message": FORMAL_AUDIO_MESSAGES["ready"]}
        await store.put.aio(_key(job_id), rec)
        return answer("ready")

    @api.get("/jobs/{job_id}")
    async def get_job(job_id: str, request: Request):
        t_get = time.time()
        rec = await store.get.aio(_key(job_id)) if job_id.isalnum() else None
        if rec is not None:
            print(f"[trace] {job_id} {t_get:.3f} get_received", flush=True)
            _trace(job_id, "get_read", status=rec.get("status"),
                   stages=",".join(rec.get("stages") or {}) or "-")
        if rec is None:
            return error(404, "not_found", "작업을 찾을 수 없습니다. 24시간이 지나 삭제되었을 수 있습니다.")
        status = rec.get("status")
        quiet = time.time() - rec.get("updated", rec["created"])
        if status in ("queued", "running") and quiet > LOST_CHECK_AFTER_S and (
                (status == "running" and quiet > RUNNING_LOST_AFTER_S)
                or await call_ended(job_id, rec)):
            # the worker writes its outcome before returning, so re-read first
            rec = await store.get.aio(_key(job_id)) or rec
            status = rec.get("status")
            if status in ("queued", "running"):
                # same wording as job.JOB_ERROR_MESSAGES (job.py is not in this image)
                rec.update(status="failed", stage=None, error={
                    "code": "worker_lost", "message": "처리가 중단되었습니다. 다시 시도해 주세요."})
                await store.put.aio(_key(job_id), rec)
                status = "failed"
        result = rec.get("result") if status == "done" else None
        stages = result["stages"] if result else rec.get("stages") or {}
        audio_status = result["audio"]["status"] if result else None
        stage_status = progress.stage_status(status, stages, audio_status)
        # the worker writes a stage's output just before it names the next stage;
        # take "stage" from stage_status so the two never disagree
        stage = next((k for k, v in stage_status.items() if v == "running"), rec.get("stage"))
        body = {"id": job_id, "status": status, "stage": stage,
                "stage_status": stage_status,
                "created_at": int(rec["created"]),
                "expires_at": int(rec["created"] + RETENTION_S)}
        if stages:  # each stage's output as soon as it exists, before the audio
            body["stages"] = stages
        if result:
            def with_urls(entry, name, **params):
                # the entry with its MP3's URL, and its formal reading's (there
                # once someone asked for it: POST /jobs/{id}/formal-audio) the same way
                url = audio_url(request, name, job_id=job_id, **params)
                out = {**entry, "url": url if entry["status"] == "ready" else None}
                if "formal" in entry:
                    formal = entry["formal"]
                    out["formal"] = {**formal, "url": url + "?style=formal"
                                     if formal["status"] == "ready" else None}
                return out

            audio = with_urls(result["audio"], "get_audio")
            if "problems" in audio:
                audio["problems"] = [with_urls(pa, "get_problem_audio", n=str(i))
                                     for i, pa in enumerate(audio["problems"], 1)]
            body.update(audio=audio, timings_s=result["timings_s"])
        elif status == "failed":
            body["error"] = rec.get("error")
        _trace(job_id, "get_return", status=status)
        return body

    @api.get("/audio/{job_id}", name="get_audio")
    async def get_audio(job_id: str, style: str = ""):
        if not job_id.isalnum():
            return error(404, "not_found", "음성 파일이 없습니다.")
        audio = await store.get.aio(_audio_key(job_id, formal=style == "formal"))
        if audio is None:
            return error(404, "not_found", "음성 파일이 없습니다. 24시간이 지나 삭제되었을 수 있습니다.")
        return Response(audio["data"], media_type="audio/mpeg", headers={
            "Content-Disposition": f'attachment; filename="mathtts-{job_id}.mp3"'})

    @api.get("/audio/{job_id}/{n}", name="get_problem_audio")
    async def get_problem_audio(job_id: str, n: str, style: str = ""):
        number = problem_number(n)
        if not job_id.isalnum() or number is None:
            return error(404, "not_found", "음성 파일이 없습니다.")
        audio = await store.get.aio(_audio_key(job_id, number, formal=style == "formal"))
        if audio is None:
            return error(404, "not_found", "음성 파일이 없습니다. 24시간이 지나 삭제되었을 수 있습니다.")
        return Response(audio["data"], media_type="audio/mpeg", headers={
            "Content-Disposition": f'attachment; filename="mathtts-{job_id}-{n}.mp3"'})

    return api


# --- retention -----------------------------------------------------------------
@app.function(image=web_image, volumes={DATA: volume}, schedule=modal.Period(hours=1),
              env=METER_ENV)
def cleanup():
    from backend import limits

    now = time.time()
    cutoff = now - RETENTION_S
    current = int(now // 3600)
    stale, audio, created = [], [], {}
    for key in store.keys():
        if key.startswith(("job:", "call:")):
            rec = store.get(key)
            if key.startswith("job:") and rec:
                created[key[4:]] = rec.get("created", 0)
            if rec and rec.get("created", 0) < cutoff:
                stale.append(key)
        elif key.startswith("audio:"):
            audio.append(key)
        elif key.startswith("rl:"):
            bucket = limits.slot_bucket(key)
            if bucket is not None and bucket < current:
                stale.append(key)
    # An audio entry's "created" is its job's, so the job record dates it, and
    # the MP3 bytes aren't downloaded just to read a timestamp. Audio whose job
    # record is already gone is past retention too.
    # audio:<id> and audio:<id>:<problem>, each also with ":formal". A job created while keys() was being
    # listed can have its audio (or its folder) listed but not its record: look
    # that record up again rather than delete fresh audio.
    def job_created(job_id):
        if job_id not in created:
            rec = store.get(_key(job_id))
            created[job_id] = rec.get("created", 0) if rec else 0
        return created[job_id]
    stale += [key for key in audio if job_created(key.split(":")[1]) < cutoff]
    # A job's folder is dated by its record too, read once above; a folder whose
    # record is gone, by its newest file.
    removed = 0
    if JOBS_DIR.exists():
        for d in JOBS_DIR.iterdir():
            made = job_created(d.name) or max(
                (p.stat().st_mtime for p in d.rglob("*")), default=d.stat().st_mtime)
            if made < cutoff:
                shutil.rmtree(d, ignore_errors=True)
                removed += 1
        volume.commit()
    for key in stale:
        store.pop(key, None)
    print(f"[cleanup] removed {removed} job folder(s), {len(stale)} record(s)")
