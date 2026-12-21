VL_MODEL = "PaddleOCR-VL-1.8-0.9B"
APP = "mathtts-ocr-routes"
SCALEDOWN_S = 30
PRODUCTION_SCALEDOWN_S = 90

ROUTES = {
    "native-t4": {"cls": "NativeT4", "kind": "native", "gpu": "T4", "memory_gib": 16},
    "vllm-t4": {"cls": "VllmT4", "kind": "vllm", "gpu": "T4", "memory_gib": 16},
    "vllm-l4": {"cls": "VllmL4", "kind": "vllm", "gpu": "L4", "memory_gib": 16},
    "vllm-a10": {"cls": "VllmA10", "kind": "vllm", "gpu": "A10", "memory_gib": 16},
    "vllm-a10-snap": {"cls": "VllmA10Snap", "kind": "vllm", "gpu": "A10", "memory_gib": 16, "snapshot": "all"},
    "vllm-a10-snapsrv": {"cls": "VllmA10SnapServer", "kind": "vllm", "gpu": "A10", "memory_gib": 16,
                         "snapshot": "server"},
    "haiku-cpu": {"cls": "HaikuCpu", "kind": "hosted", "vendor": "anthropic",
                  "model": "claude-haiku-5-5", "cores": 4, "memory_gib": 4},
    "haiku-t4": {"cls": "HaikuT4", "kind": "hosted", "vendor": "anthropic",
                 "model": "claude-haiku-5-5", "gpu": "T4", "memory_gib": 16},
    "luna-cpu": {"cls": "LunaCpu", "kind": "hosted", "vendor": "openai",
                 "model": "gpt-6-luna", "cores": 4, "memory_gib": 4},
}
ASKED_FOR = ["native-t4", "vllm-l4", "vllm-a10", "haiku-cpu", "luna-cpu"]


def chosen(names):
    picked = [n.strip() for n in names.split(",") if n.strip()] if names else list(ASKED_FOR)
    unknown = [n for n in picked if n not in ROUTES]
    if unknown:
        raise SystemExit(f"no such OCR route: {', '.join(unknown)} (there are: {', '.join(ROUTES)})")
    return picked
