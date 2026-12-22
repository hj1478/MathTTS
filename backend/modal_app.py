import os
import secrets
import shutil
import time
from pathlib import Path

import modal

# "modal deploy backend/modal_app.py" mounts this file at /root/modal_app.py, not under /root/backend/.
REPO = Path(__file__).resolve().parent.parent if modal.is_local() else Path("/root")

# Modal imports this file in the weights build and in every container, some without pipeline/ or backend/.

DEV_ORIGINS = ["http://localhost:3000", "http://localhost:5173", "http://localhost:8081",
               "http://127.0.0.1:3000", "http://127.0.0.1:5173"]
CORS_ORIGINS = os.environ.get("MATHTTS_CORS_ORIGINS", "")

# Modal's containers do not inherit the environment of the shell that deploys them.
METER = os.environ.get("MATHTTS_METER", "") not in ("", "0")
METER_ENV = {"MATHTTS_METER": "1"} if METER else {}

RATE_LIMIT_PER_HOUR = 10
UPLOAD_LIMIT_PER_HOUR = 30
WARMUP_LIMIT_PER_HOUR = 10
FORMAL_AUDIO_LIMIT_PER_HOUR = 30
REQUEST_LIMIT_PER_MINUTE = 1200
MAX_WORKERS = 2
MAX_WEB_CONTAINERS = 4
MAX_QUEUED_JOBS = 20
SCALEDOWN_S = 90
WARM_AGAIN_AFTER_S = 45

# Everyone together. Days and months are UTC. Past these the service stops spending:
# no audio past the Azure ones, no new job or warmup past the GPU ones.
AZURE_CHARS = {"day": 100_000, "month": 450_000}   # the free tier (F0) gives 500,000 a month
GPU_USD = {"day": 2.0, "month": 20.0}              # Modal's free credits are $30 a month, for every app
# A worker's T4, CPU and memory together, from `modal billing report` for 2026-12-22.
GPU_USD_PER_S = 0.77 / 3600
COLD_START_S = 45
# Modal's function timeout raises InputCancellation in the main thread; it does not stop a hung native call.
OCR_CUTOFF_S = 300
# Paddle's default auto_growth GPU allocator hangs the first OCR call in a fresh process most of the time.
OCR_ENV = {"FLAGS_allocator_strategy": "naive_best_fit"}
JOB_TIMEOUT_S = OCR_CUTOFF_S + 120
STARTUP_TIMEOUT_S = 300
RETENTION_S = 24 * 3600
LOST_CHECK_AFTER_S = 10
LOST_CHECK_EVERY_S = 5
RUNNING_LOST_AFTER_S = JOB_TIMEOUT_S + 60
SPAWN_LOST_AFTER_S = 60
# Paddle's first OCR call in a fresh process is slower than later ones, even with the model already loaded.
WARMUP_IMAGE = "fixtures/question_1.png"
WARMUP_CALL_S = 60
GPU = "T4"
# Modal rebuilds a run_function layer whenever its gpu= changes.
WEIGHTS_BUILD_GPU = "T4"

APP_NAME = "mathtts" if not METER else "mathtts-meter"
DATA = Path("/data")
JOBS_DIR = DATA / "jobs"

app = modal.App(APP_NAME, tags={"purpose": "metering"} if METER else None)
volume = modal.Volume.from_name(f"{APP_NAME}-data", create_if_missing=True)
store = modal.Dict.from_name(f"{APP_NAME}-jobs", create_if_missing=True)
usage = modal.Dict.from_name(f"{APP_NAME}-usage", create_if_missing=True)
azure = modal.Secret.from_name("azure-speech")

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
    image = (
        modal.Image.debian_slim(python_version="3.11")
        .apt_install("curl", "ca-certificates", "gnupg", "libgl1", "libglib2.0-0",
                     "libgomp1", "libssl3", "libasound2")
        # Debian's own nodejs package is older than Node 22.
        .run_commands("curl -fsSL https://deb.nodesource.com/setup_22.x | bash -",
                      "apt-get install -y nodejs")
    )
    if paddle == "gpu":
        image = image.pip_install("paddlepaddle-gpu==3.3.1", extra_index_url=PADDLE_GPU_INDEX)
    else:
        image = image.pip_install("paddlepaddle==3.3.1")
    image = image.uv_pip_install("paddleocr==3.8.0", "paddlex[ocr]==3.8.0",
                                 "azure-cognitiveservices-speech==1.50.0")
    if paddle == "gpu":
        image = image.run_function(_download_weights, gpu=WEIGHTS_BUILD_GPU)
    else:
        image = image.run_commands(
            'python -c "from paddleocr import PaddleOCRVL; '
            "PaddleOCRVL(vl_rec_backend='native', device='cpu', "
            "use_doc_orientation_classify=False, use_doc_unwarping=False, "
            'use_seal_recognition=False, use_chart_recognition=False)"')
    image = (
        image
        .add_local_file(REPO / "pipeline" / "speech" / "package.json", "/root/pipeline/speech/package.json",
                        copy=True)
        .add_local_file(REPO / "pipeline" / "speech" / "package-lock.json",
                        "/root/pipeline/speech/package-lock.json", copy=True)
        .run_commands("cd /root/pipeline/speech && npm ci --omit=dev")
    )
    return _with_pipeline_source(image)


def _with_pipeline_source(image):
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
        .add_local_file(REPO / "backend" / "budget.py", "/root/backend/budget.py")
        .add_local_file(REPO / "backend" / "ocr_proc.py", "/root/backend/ocr_proc.py")
        .add_local_file(REPO / "backend" / "problems.py", "/root/backend/problems.py")
        .add_local_file(REPO / WARMUP_IMAGE, f"/root/{WARMUP_IMAGE}")
    )


worker_image = pipeline_image("gpu")

web_image = (
    modal.Image.debian_slim(python_version="3.11")
    .uv_pip_install("fastapi[standard]==0.115.12", "pillow==11.2.1")
    .add_local_file(REPO / "backend" / "limits.py", "/root/backend/limits.py")
    .add_local_file(REPO / "backend" / "budget.py", "/root/backend/budget.py")
    .add_local_file(REPO / "backend" / "progress.py", "/root/backend/progress.py")
)


tts_image = (
    modal.Image.debian_slim(python_version="3.11")
    .apt_install("ca-certificates", "libssl3", "libasound2")
    .uv_pip_install("azure-cognitiveservices-speech==1.50.0")
    .add_local_file(REPO / "pipeline" / "normalize.py", "/root/pipeline/normalize.py")
    .add_local_file(REPO / "pipeline" / "azure_tts.py", "/root/pipeline/azure_tts.py")
    .add_local_file(REPO / "pipeline" / "meter.py", "/root/pipeline/meter.py")
    .add_local_file(REPO / "backend" / "job.py", "/root/backend/job.py")
    .add_local_file(REPO / "backend" / "limits.py", "/root/backend/limits.py")
    .add_local_file(REPO / "backend" / "budget.py", "/root/backend/budget.py")
    .add_local_file(REPO / "backend" / "problems.py", "/root/backend/problems.py")
)


def _key(job_id):
    return f"job:{job_id}"


def _audio_key(job_id, problem=None, formal=False):
    key = f"audio:{job_id}" if problem is None else f"audio:{job_id}:{problem}"
    return key + ":formal" if formal else key


def _call_key(job_id):
    return f"call:{job_id}"


def _job_dir(job_id):
    return JOBS_DIR / job_id


def _record_failure(job_id, code, message):
    rec = store.get(_key(job_id)) or {}
    rec.update(status="failed", stage=None, updated=time.time(),
               error={"code": code, "message": message})
    store.put(_key(job_id), rec)


def _trace(job_id, event, **fields):
    extra = "".join(f" {k}={v}" for k, v in fields.items())
    print(f"[trace] {job_id} {time.time():.3f} {event}{extra}", flush=True)


def _spend_chars(chars):
    from backend.budget import Ledger
    return None if METER else Ledger(usage).take("azure_chars", chars, AZURE_CHARS)


def _record_gpu(seconds):
    from backend.budget import Ledger
    if METER or seconds <= 0:
        return
    try:
        Ledger(usage).record("gpu_s", seconds, GPU_USD)
    except Exception as e:
        print(f"[budget] {seconds:.0f} GPU s not recorded: {type(e).__name__}: {e}", flush=True)


def _gpu_used_up():
    from backend.budget import Ledger
    if METER:
        return None
    return Ledger(usage).used_up("gpu_s", {p: usd / GPU_USD_PER_S for p, usd in GPU_USD.items()})


def _retire_container():
    # Modal reschedules a crashed container's input, whatever retries= says; one that returns is finished.
    import modal.experimental
    modal.experimental.stop_fetching_inputs()


@app.cls(image=worker_image, gpu=GPU, secrets=[azure], volumes={DATA: volume}, env=METER_ENV,
         max_containers=MAX_WORKERS, scaledown_window=SCALEDOWN_S, timeout=JOB_TIMEOUT_S,
         startup_timeout=STARTUP_TIMEOUT_S, retries=0, memory=16384)
class Worker:
    @modal.enter()
    def load(self):
        os.environ["AZURE_SPEECH_KEY"] = os.environ.get("SPEECH_KEY", "")
        os.environ["AZURE_SPEECH_REGION"] = os.environ.get("SPEECH_REGION", "")
        os.environ.pop("AZURE_SPEECH_ENDPOINT", None)
        from backend.ocr_proc import OcrProcess
        from pipeline import meter
        t_load = time.monotonic()
        # Paid ahead: the idle time before Modal stops this container, and a start that may never finish.
        _record_gpu(COLD_START_S + SCALEDOWN_S)
        if METER:
            self.task = os.environ.get("MODAL_TASK_ID", "unknown")
            os.environ["MATHTTS_METER_FILE"] = str(DATA / "metering" / f"{self.task}.jsonl")
            os.environ["MATHTTS_METER_ROUTE"] = "modal"
        self.ocr = OcrProcess("gpu", env=OCR_ENV)
        self.ocr.start(timeout=STARTUP_TIMEOUT_S - 30 - WARMUP_CALL_S)
        t = time.monotonic()
        self.ocr.run(REPO / WARMUP_IMAGE, Path("/tmp/warmup-ocr"), timeout=WARMUP_CALL_S)
        print(f"[worker] OCR process ready: {self.ocr.info}; warm-up OCR call "
              f"{time.monotonic() - t:.1f}s", flush=True)
        if METER:
            meter.record("container", "start", task=self.task, gpu=GPU, hw=meter.hardware(),
                         load_s=round(time.monotonic() - t_load, 2),
                         warmup_call_s=round(time.monotonic() - t, 2))
        self.recorded_at = time.monotonic()
        _record_gpu(self.recorded_at - t_load - COLD_START_S)

    def _record_time(self):
        since, self.recorded_at = self.recorded_at, time.monotonic()
        _record_gpu(self.recorded_at - since)

    @modal.exit()
    def unload(self):
        self.ocr.close()
        if METER:
            from pipeline import meter
            meter.record("container", "stop", task=self.task)
            volume.commit()

    @modal.method()
    def warm(self):
        self._record_time()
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
            self._record_time()
            if METER:
                meter.record("job", "job", task=self.task, ok=done,
                             wall_s=round(time.monotonic() - t_job, 3))
            # Modal commits the volume in the background and at container exit; one here delays the next job.
            if not done:
                _trace(job_id, "volume_commit_start")
                volume.commit()
                _trace(job_id, "volume_commit_end")

    def _run(self, job_id, image_bytes, ext, photo):
        _trace(job_id, "worker_picked_up", photo=photo)
        from modal.exception import InputCancellation

        from backend import job
        from backend.ocr_proc import OcrTimeout

        # Modal runs an input again after its container crashes, even with retries=0.
        rec = store.get(_key(job_id)) or {}
        _trace(job_id, "started_check_read")
        if rec.get("started"):
            print(f"[job {job_id}] rescheduled after a crash; not re-running")
            if rec.get("status") != "failed":
                _record_failure(job_id, "worker_lost", job.JOB_ERROR_MESSAGES["worker_lost"])
            return False
        if rec.get("status") == "failed":
            print(f"[job {job_id}] already failed before it started; not running")
            return False

        def update(**fields):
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

        def ocr(img, out_dir, device, photo=False):
            _trace(job_id, "ocr_start")
            try:
                return self.ocr.run(img, out_dir, timeout=OCR_CUTOFF_S, photo=photo)
            finally:
                _trace(job_id, "ocr_end")

        stages, unsent = {}, False

        def on_stage(s):
            nonlocal unsent
            _trace(job_id, f"stage_{s}_start")
            if s != rec.get("stage") or unsent:
                update(stage=s, stages=stages)
                unsent = False

        def output(key, value):
            nonlocal unsent
            _trace(job_id, f"output_{key}_ready")
            stages[key] = value
            unsent = True

        try:
            result = job.run_job(image, workdir, "gpu", ocr=ocr,
                                 on_stage=on_stage, on_output=output, photo=photo,
                                 spend=_spend_chars)
            _trace(job_id, "run_job_returned")
        except InputCancellation:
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
            if isinstance(e.__cause__, OcrTimeout) or not self.ocr.alive():
                _retire_container()
            return False
        except Exception as e:
            print(f"[job {job_id}] internal error: {type(e).__name__}: {e}")
            update(status="failed", stage=None, stages=stages,
                   error={"code": "internal_error",
                          "message": job.JOB_ERROR_MESSAGES["internal_error"]})
            return False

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
                # The web container sees a Modal Volume file only after a commit here and a reload there.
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
        rec.pop("stages", None)
        update(status="done", stage=None, result=result)
        _trace(job_id, "worker_return")
        return True


@app.function(image=tts_image, secrets=[azure], timeout=120, scaledown_window=120,
              max_containers=2, retries=0, env=METER_ENV)
def formal_tts(ssml):
    os.environ["AZURE_SPEECH_KEY"] = os.environ.get("SPEECH_KEY", "")
    os.environ["AZURE_SPEECH_REGION"] = os.environ.get("SPEECH_REGION", "")
    os.environ.pop("AZURE_SPEECH_ENDPOINT", None)
    from backend import job
    return job.formal_audio(ssml, spend=_spend_chars)


FORMAL_AUDIO_MESSAGES = {
    "ready": "음성이 준비되었습니다.",
    "quota_reached": "이번 달 음성 합성 한도에 도달했습니다. 텍스트 결과는 정상적으로 확인할 수 있습니다.",
    "skipped": "인식할 수 없는 수식이 있어 음성을 만들지 않았습니다. 텍스트 결과를 확인해 주세요.",
    "failed": "음성 합성에 실패했습니다. 텍스트 결과는 정상적으로 확인할 수 있습니다.",
}


def _origins():
    extra = [o.strip().rstrip("/") for o in CORS_ORIGINS.split(",") if o.strip()]
    return list(dict.fromkeys(extra + DEV_ORIGINS))


@app.function(image=web_image, env={"MATHTTS_CORS_ORIGINS": CORS_ORIGINS, **METER_ENV},
              scaledown_window=300, max_containers=MAX_WEB_CONTAINERS)
@modal.concurrent(max_inputs=50)
@modal.asgi_app(label=APP_NAME)
def web():
    import asyncio

    from fastapi import FastAPI, Request
    from fastapi.middleware.cors import CORSMiddleware
    from fastapi.responses import JSONResponse, Response
    from starlette.exceptions import HTTPException

    from backend import budget, limits, progress

    def error(status, code, message, headers=None):
        return JSONResponse({"error": {"code": code, "message": message}},
                            status_code=status, headers=headers)

    def catch_all(app):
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

    seen_this_minute = {"minute": None, "clients": {}}

    def slow_down(app):
        async def wrapped(scope, receive, send):
            if scope["type"] == "http" and not METER:
                now = time.time()
                if seen_this_minute["minute"] != now // 60:
                    seen_this_minute.update(minute=now // 60, clients={})
                who = limits.client_key((scope.get("client") or ("unknown",))[0])
                clients = seen_this_minute["clients"]
                clients[who] = clients.get(who, 0) + 1
                if clients[who] > REQUEST_LIMIT_PER_MINUTE:
                    return await error(429, "rate_limited", "요청이 너무 많습니다. 잠시 후 다시 시도해 주세요.",
                                       headers={"Retry-After": str(limits.retry_after(now, 60))})(scope, receive, send)
            await app(scope, receive, send)
        return wrapped

    api = FastAPI(title="MathTTS", docs_url=None, redoc_url=None, openapi_url=None)
    api.add_middleware(slow_down)
    api.add_middleware(catch_all)
    api.add_middleware(CORSMiddleware, allow_origins=_origins(),
                       allow_methods=["GET", "POST"], allow_headers=["*"],
                       expose_headers=["Retry-After"])

    @api.exception_handler(HTTPException)
    async def http_error(request, exc):
        if exc.status_code == 404:
            return error(404, "not_found", "요청한 주소가 없습니다.")
        if exc.status_code == 405:
            return error(405, "method_not_allowed", "이 주소에서 지원하지 않는 요청 방식입니다.",
                         headers=exc.headers)
        code = "internal_error" if exc.status_code >= 500 else "bad_request"
        return error(exc.status_code, code, str(exc.detail), headers=exc.headers)

    async def take_slot(who, limit=RATE_LIMIT_PER_HOUR):
        now = time.time()
        if METER:
            return f"rl:meter:{who}:{now}", 0
        keys = [f"rl:{k}" for k in limits.slot_keys(who, now, limit)]
        taken = await asyncio.gather(*(store.contains.aio(k) for k in keys))
        for key, used in zip(keys, taken):
            if not used and await store.put.aio(key, now, skip_if_exists=True):
                return key, 0
        return None, limits.retry_after(now)

    def client_ip(request):
        return limits.client_key(request.client.host if request.client else "unknown")

    async def closed():
        """The 503 to answer with while the GPU budget is used up, or None."""
        period = await asyncio.to_thread(_gpu_used_up)
        if period is None:
            return None
        print(f"[budget] this {period}'s GPU budget is used up", flush=True)
        when = "오늘" if period == budget.DAY else "이번 달"
        return error(503, "budget_reached",
                     f"{when} 처리할 수 있는 양을 모두 사용했습니다. 나중에 다시 시도해 주세요.",
                     headers={"Retry-After": str(budget.seconds_left(period, time.time()))})

    async def queue_is_full():
        if METER:
            return False
        try:
            return (await Worker().run.get_current_stats.aio()).backlog >= MAX_QUEUED_JOBS
        except Exception as e:
            print(f"[web] queue length unknown: {type(e).__name__}: {e}", flush=True)
            return False

    @api.post("/warmup", status_code=202)
    async def warmup(request: Request):
        if refusal := await closed():
            return refusal
        now = time.time()
        if not METER and now - (await store.get.aio("warm:last") or 0) < WARM_AGAIN_AFTER_S:
            return {"status": "warming"}
        slot, wait = await take_slot(f"warm:{client_ip(request)}", WARMUP_LIMIT_PER_HOUR)
        if slot is None:
            return error(429, "rate_limited",
                         f"요청이 너무 많습니다. 한 시간에 {WARMUP_LIMIT_PER_HOUR}번까지 요청할 수 있습니다.",
                         headers={"Retry-After": str(wait)})
        await store.put.aio("warm:last", now)
        await Worker().warm.spawn.aio()
        return {"status": "warming"}

    @api.post("/jobs", status_code=202)
    async def create_job(request: Request):
        t_recv = time.time()
        declared = request.headers.get("content-length", "")
        if not declared.isdigit():
            return error(411, "length_required", "Content-Length 헤더가 필요합니다.")
        if int(declared) > limits.MAX_UPLOAD_BYTES + limits.MULTIPART_SLACK:
            return error(413, "file_too_large", "이미지는 5MB 이하만 올릴 수 있습니다.")
        # All before the body is read.
        attempt, wait = await take_slot(f"up:{client_ip(request)}", UPLOAD_LIMIT_PER_HOUR)
        if attempt is None:
            return error(429, "rate_limited",
                         f"요청이 너무 많습니다. 한 시간에 {UPLOAD_LIMIT_PER_HOUR}번까지 올릴 수 있습니다.",
                         headers={"Retry-After": str(wait)})
        if refusal := await closed():
            return refusal
        if await queue_is_full():
            return error(503, "busy", "지금은 이용자가 많습니다. 잠시 후 다시 시도해 주세요.",
                         headers={"Retry-After": "60"})
        try:
            form = await request.form(max_files=1, max_fields=1)
        except Exception:
            return error(400, "bad_request", "multipart/form-data 형식의 'image' 필드가 필요합니다.")
        upload = form.get("image")
        if upload is None or not hasattr(upload, "read"):
            return error(400, "bad_request", "multipart/form-data 형식의 'image' 필드가 필요합니다.")
        data = await upload.read(limits.MAX_UPLOAD_BYTES + 1)
        photo = form.get("source") == "camera"
        await form.close()
        t_body = time.time()
        if len(data) > limits.MAX_UPLOAD_BYTES:
            return error(413, "file_too_large", "이미지는 5MB 이하만 올릴 수 있습니다.")
        if not data:
            return error(400, "empty_file", "빈 파일입니다.")

        ext = limits.sniff_image(data)
        if ext is None:
            if limits.is_heic(data):
                return error(415, "heic_not_supported",
                             "HEIC 사진은 지원하지 않습니다. JPEG 또는 PNG로 저장해 다시 올려 주세요.")
            return error(415, "unsupported_type", "PNG, JPEG, WebP, BMP, TIFF 이미지만 올릴 수 있습니다.")
        reason = await asyncio.to_thread(limits.check_decodes, data)
        if reason:
            print(f"[upload] rejected undecodable image: {reason}")
            return error(422, "invalid_image", "이미지를 열 수 없습니다. 다른 파일로 다시 시도해 주세요.")

        t_valid = time.time()
        slot, wait = await take_slot(client_ip(request))
        t_slot = time.time()
        if slot is None:
            return error(429, "rate_limited",
                         f"요청이 너무 많습니다. 한 시간에 {RATE_LIMIT_PER_HOUR}개까지 처리할 수 있습니다.",
                         headers={"Retry-After": str(wait)})

        job_id = secrets.token_hex(12)
        now = time.time()
        await store.put.aio(_key(job_id), {"status": "queued", "stage": None,
                                           "created": now, "updated": now})
        t_rec = time.time()
        try:
            call = await Worker().run.spawn.aio(job_id, data, ext, photo)
        except Exception as e:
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

    from grpclib import GRPCError
    from modal.exception import ClientClosed, ConnectionError as ModalConnectionError
    unreachable = (GRPCError, ModalConnectionError, ClientClosed, OSError)

    asked = {}

    async def call_ended(job_id, rec):
        if len(asked) > 1000:
            asked.clear()
        seen = asked.setdefault(job_id, [None, 0.0])
        if time.time() - seen[1] < LOST_CHECK_EVERY_S:
            return False
        seen[1] = time.time()
        if seen[0] is None:
            call = await store.get.aio(_call_key(job_id))
            if not call:
                return time.time() - rec["created"] > SPAWN_LOST_AFTER_S
            seen[0] = call["id"]
        try:
            await modal.FunctionCall.from_id(seen[0]).get.aio(timeout=0)
        except TimeoutError:
            return False
        except unreachable as e:
            print(f"[job {job_id}] call status unknown: {type(e).__name__}: {e}", flush=True)
            return False
        except Exception:
            return True
        return True

    def problem_number(s):
        # "²".isdigit() is True but int("²") raises; int() also raises on a digit string longer than 4300.
        return int(s) if s.isascii() and s.isdigit() and len(s) <= 4 else None

    def audio_url(request, name, **params):
        proto = request.headers.get("x-forwarded-proto")
        url = request.url_for(name, **params)
        return str(url.replace(scheme=proto) if proto else url)

    @api.post("/jobs/{job_id}/formal-audio")
    async def make_formal_audio(job_id: str, request: Request, problem: str = ""):
        rec = await store.get.aio(_key(job_id)) if job_id.isalnum() else None
        if rec is None:
            return error(404, "not_found", "작업을 찾을 수 없습니다. 24시간이 지나 삭제되었을 수 있습니다.")
        if rec.get("status") != "done":
            return error(409, "not_done", "아직 처리가 끝나지 않았습니다.")
        n = problem_number(problem) if problem else None
        if problem and n is None:
            return error(404, "not_found", "문제를 찾을 수 없습니다.")

        def pick(result):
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
            return answer("ready")
        if not formal["strict_ok"] or not formal["ssml"]:
            return answer("skipped")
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
                return answer(status if status != "ready" else "failed")
            await store.put.aio(_audio_key(job_id, n, formal=True),
                                {"data": data, "created": rec["created"]})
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
            rec = await store.get.aio(_key(job_id)) or rec
            status = rec.get("status")
            if status in ("queued", "running"):
                rec.update(status="failed", stage=None, error={
                    "code": "worker_lost", "message": "처리가 중단되었습니다. 다시 시도해 주세요."})
                await store.put.aio(_key(job_id), rec)
                status = "failed"
        result = rec.get("result") if status == "done" else None
        stages = result["stages"] if result else rec.get("stages") or {}
        audio_status = result["audio"]["status"] if result else None
        stage_status = progress.stage_status(status, stages, audio_status)
        stage = next((k for k, v in stage_status.items() if v == "running"), rec.get("stage"))
        body = {"id": job_id, "status": status, "stage": stage,
                "stage_status": stage_status,
                "created_at": int(rec["created"]),
                "expires_at": int(rec["created"] + RETENTION_S)}
        if stages:
            body["stages"] = stages
        if result:
            def with_urls(entry, name, **params):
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


@app.function(image=web_image, volumes={DATA: volume}, schedule=modal.Period(hours=1),
              env=METER_ENV)
def cleanup():
    from backend import limits
    from backend.budget import Ledger

    Ledger(usage).forget_old()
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
    def job_created(job_id):
        if job_id not in created:
            rec = store.get(_key(job_id))
            created[job_id] = rec.get("created", 0) if rec else 0
        return created[job_id]
    stale += [key for key in audio if job_created(key.split(":")[1]) < cutoff]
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
