import os

import modal

from backend.modal_app import OCR_ENV, REPO, WARMUP_IMAGE, _retire_container, pipeline_image
from experiments.ocr_routes.routes import APP, ROUTES, SCALEDOWN_S, VL_MODEL, chosen

HERE = REPO / "experiments" / "ocr_routes"
SOURCE = ["routes.py", "worker.py", "hosted.py", "claude_reader.py", "openai_reader.py"]
TORCH_CUDA_INDEX = "https://download.pytorch.org/whl/cu129"
CLIENT = "openai==3.74.1"
LOAD_S = 240
FIRST_CALL_S = 120
STARTUP_S = {"vllm": 900}
PAGE_TIMEOUT_S = 420
DEPLOYED = chosen(os.environ.get("MATHTTS_OCR_ROUTES", ""))
SET_AT_DEPLOY = ("MATHTTS_OCR_AT_ONCE", "MATHTTS_OCR_REASONING")

app = modal.App(APP, tags={"purpose": "experiment"})


def _server(image):
    return image.uv_pip_install(CLIENT).run_commands(
        "python -m venv /opt/vllm",
        f"PIP_EXTRA_INDEX_URL={TORCH_CUDA_INDEX} /opt/vllm/bin/pip install --no-cache-dir "
        "'paddlex[genai-vllm-server]==3.8.0'",
        "/opt/vllm/bin/python -c \"from paddlex.inference.genai.models import get_model_dir; "
        f"print(get_model_dir('{VL_MODEL}', 'vllm'))\"")


def _vendor_clients(image):
    return image.uv_pip_install(CLIENT, "anthropic==2.19.0")


def _page_models_only(image):
    return _vendor_clients(image).run_commands(
        'python -c "from paddleocr import PaddleOCRVL; '
        "PaddleOCRVL(vl_rec_backend='vllm-server', vl_rec_server_url='http://127.0.0.1:9/v1', "
        f"vl_rec_api_model_name='{VL_MODEL}', device='cpu', "
        "use_doc_orientation_classify=True, use_doc_unwarping=True, "
        'use_seal_recognition=False, use_chart_recognition=False)"')


def _with_experiment_source(image):
    for name in SOURCE:
        image = image.add_local_file(HERE / name, f"/root/experiments/ocr_routes/{name}")
    return image.add_local_file(REPO / "backend" / "modal_app.py", "/root/backend/modal_app.py")


def image_for(route):
    spec = ROUTES[route]
    if spec["kind"] == "vllm":
        return _with_experiment_source(pipeline_image("gpu", extra=_server))
    if spec["kind"] == "hosted":
        return _with_experiment_source(
            pipeline_image("gpu", extra=_vendor_clients) if spec.get("gpu")
            else pipeline_image("cpu", extra=_page_models_only))
    return _with_experiment_source(pipeline_image("gpu"))


def options_for(route):
    spec = ROUTES[route]
    options = dict(image=image_for(route), max_containers=1, scaledown_window=SCALEDOWN_S,
                   timeout=PAGE_TIMEOUT_S, retries=0, memory=spec["memory_gib"] * 1024,
                   startup_timeout=STARTUP_S.get(spec["kind"], LOAD_S + FIRST_CALL_S + 60),
                   env={"MATHTTS_OCR_ROUTES": ",".join(DEPLOYED),
                        **{name: os.environ[name] for name in SET_AT_DEPLOY if name in os.environ}})
    if spec.get("gpu"):
        options["gpu"] = spec["gpu"]
    if spec.get("cores"):
        options["cpu"] = spec["cores"]
    if spec.get("vendor"):
        options["secrets"] = [modal.Secret.from_name(f"mathtts-ocr-{spec['vendor']}")]
    if spec.get("snapshot"):
        options.update(enable_memory_snapshot=True, experimental_options={"enable_gpu_snapshot": True})
    return options


def _loaded(route):
    from experiments.ocr_routes.worker import Route
    worker = Route(route, **ROUTES[route])
    worker.load(REPO / WARMUP_IMAGE, OCR_ENV, LOAD_S, FIRST_CALL_S)
    return worker


class _Served:
    route = None

    @modal.exit()
    def unload(self):
        self.worker.close()

    @modal.method()
    def page(self, image_bytes, file_name):
        try:
            return self.worker.page(image_bytes, file_name)
        finally:
            if not self.worker.usable():
                _retire_container()


class _Route(_Served):
    @modal.enter()
    def load(self):
        self.worker = _loaded(self.route)
        print(f"[{self.route}] ready: {self.worker.load_s}", flush=True)


class _SnapshotRoute(_Served):
    @modal.enter(snap=True)
    def load_and_sleep(self):
        self.worker = _loaded(self.route)
        self.worker.sleep()
        print(f"[{self.route}] asleep for its snapshot: {self.worker.load_s}", flush=True)

    @modal.enter(snap=False)
    def wake(self):
        self.worker.wake()
        print(f"[{self.route}] ready: {self.worker.load_s}", flush=True)


def _deploy(route, cls):
    return app.cls(**options_for(route))(cls) if route in DEPLOYED else cls


class NativeT4(_Route):
    route = "native-t4"


class VllmT4(_Route):
    route = "vllm-t4"


class VllmL4(_Route):
    route = "vllm-l4"


class VllmA10(_Route):
    route = "vllm-a10"


class VllmA10Snap(_SnapshotRoute):
    route = "vllm-a10-snap"


class VllmA10SnapServer(_SnapshotRoute):
    route = "vllm-a10-snapsrv"


class HaikuCpu(_Route):
    route = "haiku-cpu"


class HaikuT4(_Route):
    route = "haiku-t4"


class LunaCpu(_Route):
    route = "luna-cpu"


NativeT4 = _deploy("native-t4", NativeT4)
VllmT4 = _deploy("vllm-t4", VllmT4)
VllmL4 = _deploy("vllm-l4", VllmL4)
VllmA10 = _deploy("vllm-a10", VllmA10)
VllmA10Snap = _deploy("vllm-a10-snap", VllmA10Snap)
VllmA10SnapServer = _deploy("vllm-a10-snapsrv", VllmA10SnapServer)
HaikuCpu = _deploy("haiku-cpu", HaikuCpu)
HaikuT4 = _deploy("haiku-t4", HaikuT4)
LunaCpu = _deploy("luna-cpu", LunaCpu)
