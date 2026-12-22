#!/usr/bin/env python3
import argparse
import json
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from backend import limits, problems
from pipeline import meter, normalize

ROOT = Path(__file__).resolve().parent.parent

SPEAK_JS = ROOT / "pipeline" / "speech" / "speak.js"
VOICE = "ko-KR-SunHiNeural"
AUDIO_NAME = "audio.mp3"
SPEAK_TIMEOUT_S = 120
PARALLEL_PROBLEMS = 4
PARALLEL_TTS = 12
# The median page of the saved runs bills about 6,200 characters, the 95th percentile about 9,800.
MAX_PAGE_CHARS = 20_000
# Azure refuses more than 64 KB of SSML in one request.
MAX_SSML_BYTES = 64_000

AUDIO_MESSAGES = {
    "ready": "음성이 준비되었습니다.",
    "quota_reached": "이번 달 음성 합성 한도에 도달했습니다. 텍스트 결과는 정상적으로 확인할 수 있습니다.",
    "skipped": "인식할 수 없는 수식이 있어 음성을 만들지 않았습니다. 텍스트 결과를 확인해 주세요.",
    "failed": "음성 합성에 실패했습니다. 텍스트 결과는 정상적으로 확인할 수 있습니다.",
    "not_requested": "음성 합성을 건너뛰었습니다.",
}
JOB_ERROR_MESSAGES = {
    "ocr_failed": "이미지에서 글자를 읽지 못했습니다. 다른 사진으로 다시 시도해 주세요.",
    "no_text_found": "이미지에서 문제를 찾지 못했습니다. 문제 하나가 잘 보이도록 다시 찍어 주세요.",
    "speech_stage_failed": "수식을 읽는 단계에서 오류가 발생했습니다.",
    "internal_error": "처리 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요.",
    "timeout": "처리 시간이 너무 오래 걸려 중단했습니다. 다시 시도해 주세요.",
    "worker_lost": "처리가 중단되었습니다. 다시 시도해 주세요.",
}


class JobError(Exception):
    def __init__(self, code, detail=""):
        super().__init__(f"{code}: {detail}")
        self.code, self.detail = code, detail


def _speak(norm_path, out_dir, casual=True):
    proc = _node(_speak_command([norm_path], out_dir, casual), norm_path, casual)
    return proc.returncode, [ln.strip() for ln in proc.stdout.splitlines() if ln.startswith(_SUMMARY)]


def _speak_command(norm_paths, out_dir, casual):
    cmd = ["node", str(SPEAK_JS), "--strict", "--combos", "clearspeak/default",
           "--voice", VOICE, "--write", str(out_dir), "--both"]
    if casual:
        cmd.insert(3, "--casual")
    return cmd + [str(p) for p in norm_paths]


def _node(cmd, first_path, casual, files=1):
    try:
        with meter.span("subprocess", item=Path(first_path).name, both=True, casual=casual, files=files) as m:
            proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                                  timeout=SPEAK_TIMEOUT_S)
            m["exit"], m["ok"] = proc.returncode, proc.returncode in (0, 2)
    except subprocess.TimeoutExpired as e:
        raise JobError("speech_stage_failed", f"speak.js timed out after {SPEAK_TIMEOUT_S}s") from e
    if proc.returncode not in (0, 2):
        tail = (proc.stderr or proc.stdout).strip().splitlines()[-1:] or [""]
        raise JobError("speech_stage_failed", tail[0])
    return proc


def _speak_many(norm_paths, out_dir, casual=True):
    proc = _node(_speak_command(norm_paths, out_dir, casual), norm_paths[0], casual, len(norm_paths))
    passes = {str(p): [] for p in norm_paths}
    lines = None
    for ln in proc.stdout.splitlines():
        if ln in passes:
            lines = []
            passes[ln].append(lines)
        elif lines is not None and ln.startswith(_SUMMARY):
            lines.append(ln.strip())
    told = {}
    for path in norm_paths:
        mine = passes[str(path)]
        strict_failed = proc.returncode != 0 and not all(p and _CLEAN.search(p[-1]) for p in mine)
        told[path] = (2 if strict_failed else 0, [ln for p in mine for ln in p])
    return told


SSML_PASS = "(ssml) "
_SUMMARY = ("SUMMARY:", SSML_PASS + "SUMMARY:")
_CLEAN = re.compile(r"ok: \d+$")


def _synthesize(ssml_text, audio_path):
    import azure.cognitiveservices.speech as speechsdk
    from pipeline.azure_tts import make_config, synth
    try:
        cfg = make_config(VOICE)
    except SystemExit:
        return "failed", "Azure credentials not configured"
    cfg.set_speech_synthesis_output_format(
        speechsdk.SpeechSynthesisOutputFormat.Audio24Khz48KBitRateMonoMp3)
    ok, detail = False, ""
    for attempt in (1, 2):  # Azure intermittently fails with "Codec decoding is not started within 2s"
        try:
            ok, detail = synth(cfg, audio_path, ssml=ssml_text)
        except Exception as e:
            ok, detail = False, f"{type(e).__name__}: {e}"
        if ok:
            break
        if attempt == 1:
            time.sleep(2)
    if ok:
        return "ready", detail
    audio_path.unlink(missing_ok=True)
    return ("quota_reached" if limits.is_quota_error(detail) else "failed"), detail


def _speech(norm_path, stitch_dir, casual=True):
    _forget_stitched(norm_path, stitch_dir)
    style = {} if casual else {"casual": False}
    return _stitched(norm_path, stitch_dir, *_speak(norm_path, stitch_dir, **style))


def _stitched_paths(norm_path, stitch_dir):
    base = norm_path.name.removesuffix(".norm.md")
    return stitch_dir / f"{base}.stitched.txt", stitch_dir / f"{base}.stitched.ssml"


def _forget_stitched(norm_path, stitch_dir):
    for p in _stitched_paths(norm_path, stitch_dir):
        p.unlink(missing_ok=True)


def _stitched(norm_path, stitch_dir, code, summary):
    txt_path, ssml_path = _stitched_paths(norm_path, stitch_dir)
    plain = [s for s in summary if not s.startswith(SSML_PASS)]
    with_ssml = [s for s in summary if s.startswith(SSML_PASS)]
    strict_ok = code == 0 and ssml_path.exists()
    if code != 0 and (not all(_CLEAN.search(s) for s in plain)
                      or all(_CLEAN.search(s) for s in with_ssml)):
        summary = plain
        ssml_path.unlink(missing_ok=True)
    if not txt_path.exists():
        raise JobError("speech_stage_failed", "speak.js wrote no text output")
    spoken = txt_path.read_text(encoding="utf-8").strip()
    ssml = ssml_path.read_text(encoding="utf-8").strip() if ssml_path.exists() else None
    return spoken, ssml, strict_ok, summary


def _speech_many(norm_paths, stitch_dir, casual=True):
    survivable = JobError if casual else Exception
    style = {} if casual else {"casual": False}

    def alone(path):
        try:
            return _speech(path, stitch_dir, **style)
        except survivable as e:
            return e

    def from_shared_run(path):
        try:
            return _stitched(path, stitch_dir, *told[path])
        except survivable as e:
            return e

    for path in norm_paths:
        _forget_stitched(path, stitch_dir)
    try:
        told = _speak_many(norm_paths, stitch_dir, **style)
    except survivable:
        with ThreadPoolExecutor(PARALLEL_PROBLEMS) as pool:
            return list(pool.map(alone, norm_paths))
    return [from_shared_run(path) for path in norm_paths]


def _formal_speech(norm_path, formal_dir):
    try:
        return _formal_entry(norm_path, _speech(norm_path, formal_dir, casual=False))
    except Exception as e:
        return _formal_entry(norm_path, e)


def _formal_entry(norm_path, reading):
    if isinstance(reading, Exception):
        print(f"[speech] no formal reading for {norm_path.name}: {type(reading).__name__}: {reading}",
              file=sys.stderr)
        return None
    text, ssml, strict_ok, summary = reading
    if not text:
        return None
    return {"text": text, "ssml": ssml, "strict_ok": strict_ok, "summary": summary}


def _both_readings(norm_path, stitch_dir, formal_dir):
    with ThreadPoolExecutor(1) as pool:
        formal = pool.submit(_formal_speech, norm_path, formal_dir)
        return _speech(norm_path, stitch_dir), formal.result()


def _speech_entry(spoken, formal):
    text, ssml, strict_ok, summary = spoken
    entry = {"text": text, "ssml": ssml, "strict_ok": strict_ok, "summary": summary}
    if formal:
        entry["formal"] = formal
    return entry


TOO_LONG_MESSAGE = "글이 너무 길어 음성을 만들지 않았습니다. 텍스트 결과는 정상적으로 확인할 수 있습니다."
TODAY_MESSAGE = "오늘 음성 합성 한도에 도달했습니다. 텍스트 결과는 정상적으로 확인할 수 있습니다."
_TOO_LONG = "too long to read aloud"
_NO_BUDGET = "not sent: no character budget left this "


def _message(status, detail):
    return {_TOO_LONG: TOO_LONG_MESSAGE, _NO_BUDGET + "day": TODAY_MESSAGE}.get(detail, AUDIO_MESSAGES[status])


def _voice(ssml, audio_path, spend=None):
    chars = meter.azure_billable_chars(ssml, True)
    if chars > MAX_PAGE_CHARS or len(ssml.encode("utf-8")) > MAX_SSML_BYTES:
        return "skipped", _TOO_LONG
    return _refused(chars, spend) or _synthesize(ssml, audio_path)


def _refused(chars, spend):
    try:
        period = spend(chars) if spend and chars else None
    except Exception as e:
        return "failed", f"not sent: the budget could not be read: {type(e).__name__}: {e}"
    if period:
        return "quota_reached", _NO_BUDGET + period
    return None


def _that_fit_a_page(items):
    """-> (characters to pay for, whether each problem is among them), in page order."""
    total, fits = 0, []
    for p in items:
        sp = p["speech"]
        ssml = sp["ssml"] if sp["strict_ok"] and sp["ssml"] else ""
        chars = meter.azure_billable_chars(ssml, True)
        fits.append(total + chars <= MAX_PAGE_CHARS and len(ssml.encode("utf-8")) <= MAX_SSML_BYTES)
        total += chars if fits[-1] else 0
    return total, fits


def problem_audio_name(i):
    return f"audio_{i}.mp3"


def formal_audio(ssml, spend=None):
    import tempfile
    if not ssml:
        return "skipped", "no formal SSML", None
    with tempfile.TemporaryDirectory() as tmp, meter.span("stage", "tts_formal"):
        path = Path(tmp) / AUDIO_NAME
        status, detail = _voice(ssml, path, spend)
        return status, detail, path.read_bytes() if status == "ready" else None


def _no_audio(crashed):
    if crashed:
        return "failed", "speech_stage_failed"
    return "skipped", "speak.js --strict failed"


def _synthesize_problems(items, workdir, crashed=None, spend=None):
    crashed = crashed or [False] * len(items)
    chars, fits = _that_fit_a_page(items)
    # Paid for once for the page: its calls run at the same time and would wait for one another's entries.
    refused = _refused(chars, spend)
    quota = threading.Event()
    def one(i, p):
        sp = p["speech"]
        if not sp["strict_ok"] or not sp["ssml"]:
            return _no_audio(crashed[i - 1])
        if not fits[i - 1]:
            return "skipped", _TOO_LONG
        if refused:
            return refused
        if quota.is_set():
            return "quota_reached", "not sent: the quota was reached on an earlier problem"
        status, detail = _synthesize(sp["ssml"], Path(workdir) / problem_audio_name(i))
        if status == "quota_reached":
            quota.set()
        return status, detail
    with ThreadPoolExecutor(PARALLEL_TTS) as pool:
        return list(pool.map(one, range(1, len(items) + 1), items))


_PAGE_STATUS_ORDER = ("quota_reached", "failed", "skipped")


def _whole_page(problem_audio, workdir, audio_path):
    # Azure's MP3 is MPEG frames only, with no header or tag, so files written back to back are one MP3.
    statuses = [st for st, _ in problem_audio]
    if all(st == "ready" for st in statuses):
        with open(audio_path, "wb") as out:
            for i in range(1, len(statuses) + 1):
                out.write((Path(workdir) / problem_audio_name(i)).read_bytes())
        return "ready", f"{len(statuses)} problems"
    status = next(st for st in _PAGE_STATUS_ORDER if st in statuses)
    return status, "; ".join(f"{i}: {st} {d}" for i, (st, d) in enumerate(problem_audio, 1)
                             if st != "ready")


@meter.staged
def run_job(image, workdir, device, tts=True, on_stage=lambda stage: None, ocr=None,
            on_output=lambda key, value: None, photo=False, spend=None):
    from pipeline import ocr_vl

    ocr = ocr or ocr_vl.run_image
    workdir = Path(workdir)
    ocr_dir, stitch_dir = workdir / "ocr", workdir / "stitched"
    formal_dir = workdir / "stitched_formal"
    timings = {}

    on_stage("ocr")
    meter.stage("ocr", gpu=device == "gpu")
    t = time.monotonic()
    try:
        text, md_path = ocr(image, ocr_dir, device, photo=photo)
    except Exception as e:
        raise JobError("ocr_failed", f"{type(e).__name__}: {e}") from e
    timings["ocr"] = round(time.monotonic() - t, 2)
    md = Path(md_path) if md_path else None
    if md and md.exists():
        ocr_text = md.read_text(encoding="utf-8")
    else:
        md = ocr_dir / f"{Path(image).stem}.md"
        md.write_text(text, encoding="utf-8")
        ocr_text = text
    if not ocr_text.strip():
        raise JobError("no_text_found", "OCR returned no text")
    stages = {"ocr": {"text": ocr_text}}
    on_output("ocr", stages["ocr"])

    on_stage("normalize")
    meter.stage("normalize")
    norm_text = normalize.normalize_math(ocr_text)
    norm_path = md.with_suffix(".norm.md")
    norm_path.write_text(norm_text, encoding="utf-8")
    spans, korean = ocr_vl.analyze(norm_text)
    stages["normalized"] = {"text": norm_text}
    stages["math_spans"] = [
        {"source": s, "latex": s.strip("$").strip(), "display": s.startswith("$$")}
        for s in spans
    ]
    on_output("normalized", stages["normalized"])
    on_output("math_spans", stages["math_spans"])

    parts = problems.split_dir(ocr_dir)
    on_stage("speech")
    meter.stage("speech", problems=len(parts) or 1)
    t = time.monotonic()
    if parts:
        for i, part in enumerate(parts, 1):
            part["normalized"] = normalize.normalize_math(part["text"])
            part["norm_path"] = ocr_dir / f"problem{i}.norm.md"
            part["norm_path"].write_text(part["normalized"], encoding="utf-8")
        paths = [part["norm_path"] for part in parts]
        with ThreadPoolExecutor(1) as pool:
            formal_readings = pool.submit(_speech_many, paths, formal_dir, False)
            readings = _speech_many(paths, stitch_dir)
            formal_readings = formal_readings.result()
        errors = [r for r in readings if isinstance(r, JobError)]
        if len(errors) == len(parts):
            raise errors[0]
        crashed = [isinstance(r, JobError) for r in readings]
        spoken_parts = [
            (("", None, False, [f"speech_stage_failed: {r.detail}"]), None) if isinstance(r, JobError)
            else (r, _formal_entry(path, formal))
            for path, r, formal in zip(paths, readings, formal_readings)]
        stages["problems"] = [{
            "label": part["label"],
            "boxes": part["boxes"],
            "normalized": {"text": part["normalized"]},
            "speech": _speech_entry(spoken, formal),
        } for part, (spoken, formal) in zip(parts, spoken_parts)]
        stages["speech"] = {
            "text": "\n\n".join(p["speech"]["text"] for p in stages["problems"]),
            "ssml": None,
            "strict_ok": all(p["speech"]["strict_ok"] for p in stages["problems"]),
            "summary": [f"[{p['label']}] {line}" for p in stages["problems"]
                        for line in p["speech"]["summary"]],
            "korean_present": korean,
        }
        formals = [p["speech"].get("formal") for p in stages["problems"]]
        if all(formals):
            stages["speech"]["formal"] = {
                "text": "\n\n".join(f["text"] for f in formals),
                "ssml": None,
                "strict_ok": all(f["strict_ok"] for f in formals),
                "summary": [],
            }
        on_output("problems", stages["problems"])
    else:
        stages["speech"] = _speech_entry(*_both_readings(norm_path, stitch_dir, formal_dir))
        stages["speech"]["korean_present"] = korean
    timings["speech"] = round(time.monotonic() - t, 2)
    on_output("speech", stages["speech"])

    audio_path = workdir / AUDIO_NAME
    problem_audio = None
    if not tts:
        audio_status, audio_detail = "not_requested", ""
    elif parts and not any(p["speech"]["strict_ok"] and p["speech"]["ssml"]
                           for p in stages["problems"]):
        problem_audio = [_no_audio(c) for c in crashed]
        audio_status, audio_detail = _whole_page(problem_audio, workdir, audio_path)
    elif parts:
        on_stage("tts")
        meter.stage("tts")
        t = time.monotonic()
        problem_audio = _synthesize_problems(stages["problems"], workdir, crashed, spend)
        audio_status, audio_detail = _whole_page(problem_audio, workdir, audio_path)
        timings["tts"] = round(time.monotonic() - t, 2)
    elif not stages["speech"]["strict_ok"] or not stages["speech"]["ssml"]:
        audio_status, audio_detail = "skipped", "speak.js --strict failed"
    else:
        on_stage("tts")
        meter.stage("tts")
        t = time.monotonic()
        audio_status, audio_detail = _voice(stages["speech"]["ssml"], audio_path, spend)
        timings["tts"] = round(time.monotonic() - t, 2)

    audio = {
        "status": audio_status,
        "message": _message(audio_status, audio_detail),
        "_detail": audio_detail,
    }
    if problem_audio is not None:
        audio["problems"] = [{"status": st, "message": _message(st, d), "_detail": d}
                             for st, d in problem_audio]

    return {"stages": stages, "audio": audio, "timings_s": timings}


def main():
    ap = argparse.ArgumentParser(description="Run the backend job on one image, locally.")
    ap.add_argument("image")
    ap.add_argument("--workdir", default="./work/runs/backend-job")
    ap.add_argument("--device", choices=["cpu", "gpu"])
    ap.add_argument("--skip-tts", action="store_true")
    ap.add_argument("--photo", action="store_true", help="a camera photo: clean the page up before OCR")
    a = ap.parse_args()
    from pipeline import ocr_vl
    device = a.device or ocr_vl.auto_device()
    try:
        result = run_job(a.image, a.workdir, device, tts=not a.skip_tts, photo=a.photo,
                         on_stage=lambda s: print(f"[stage] {s}", file=sys.stderr))
    except JobError as e:
        sys.exit(f"job failed — {e}")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
