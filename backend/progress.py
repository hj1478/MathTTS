STAGES = ("ocr", "normalize", "speech", "tts")
_OUTPUT = {"ocr": "ocr", "normalize": "normalized", "speech": "speech"}
_AUDIO = {"ready": "done", "skipped": "skipped", "not_requested": "skipped",
          "quota_reached": "failed", "failed": "failed"}


def _tts_skipped(stages):
    speech = stages.get("speech")
    if speech is None:
        return False
    speeches = [p["speech"] for p in stages.get("problems") or []] or [speech]
    return not any(sp.get("strict_ok") and sp.get("ssml") for sp in speeches)


def stage_status(status, stages, audio_status=None):
    stages = stages or {}
    if status == "done":
        out = {name: "done" for name in _OUTPUT}
        out["tts"] = _AUDIO.get(audio_status, "failed")
        return out
    out, reached = {}, False
    for name in STAGES:
        if name == "tts" and _tts_skipped(stages):
            out[name] = "skipped"
        elif name in _OUTPUT and _OUTPUT[name] in stages:
            out[name] = "done"
        elif status == "queued" or reached:
            out[name] = "pending" if status in ("queued", "running") else "skipped"
        else:
            out[name] = "running" if status == "running" else "failed"
            reached = True
    return out
