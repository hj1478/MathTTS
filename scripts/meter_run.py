#!/usr/bin/env python3
"""Drive the pipeline over a sample with metering on (pipeline/meter.py).

It runs the pipeline's own entry points and changes nothing about them; it
only sets MATHTTS_METER=1 and the run/route/problem tags, and gives each
document its own work folder so runs cannot read each other's files.

  render    stage 0 only: every PDF in the sample to PNGs, no OCR and no model
            (light; use it when the OCR is to run on Modal, not on this machine).
  local     pipeline/run.py, one process per document (a PDF or an image), as
            it is used by hand. Per-stage timing; OCR on this machine.
  stage34   "experiments/30 problems/problems_latex.txt", one problem per line, through
            the service's stage 3 and 4 code (backend/job.py): normalize ->
            speak.js (casual + formal) -> one Azure call for the casual
            reading, and one more for the formal reading (the on-demand
            request, recorded under stage tts_formal).
  direct    the comparison: no OCR, no normalize, no speak.js. Each page image
            goes to a vision LLM in ONE call that returns the Korean reading of
            every problem on it, and each reading goes to Azure as plain text
            (same voice, same MP3 format as the service). Reads the pages
            `render` wrote, so it sees the pixels Modal sees. Costs OpenAI
            tokens per page and Azure characters per problem.
  modal     the deployed metering app's HTTP API, one job per page image
            (scripts/meter_modal.py holds that driver).

Everything lands in work/metering/<run>/:
  records.jsonl             the meter's records, every route appended
  <route>/<document>/...    output, stitched, audio, pages
  pages/<document>/*.png    what `render` wrote

What costs money, and the flag that holds it back:
  Azure TTS   stage 4.  --phase text stops before it (run.py --skip-tts);
              --phase tts runs ONLY it, on the text an earlier --phase text left.
  OpenAI      stage 1.5, only with --dots.

Examples:
  python scripts/meter_run.py render --run modal1    # then scripts/meter_modal.py
  python scripts/meter_run.py local --run base1 --phase text
  python scripts/meter_run.py local --run base1 --phase tts
  python scripts/meter_run.py local --run base1 --dots --reuse-ocr local-default --phase text
  python scripts/meter_run.py stage34 --run base1 --phase text
  python scripts/meter_run.py direct --run modal1 --phase text --limit 2
  python scripts/meter_run.py sample            # list the sample, run nothing
"""
import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SAMPLE_DIRS = [ROOT / "work" / "inbox", ROOT / "fixtures"]
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}
PROBLEMS_30 = ROOT / "experiments" / "30 problems" / "problems_latex.txt"


def safe(name):
    return re.sub(r"[^\w.-]+", "_", name).strip("_")


def sample():
    """The documents to run: every PDF and image in work/inbox/ and fixtures/,
    a file with the same bytes as an earlier one counted once."""
    docs, seen, dropped = [], {}, []
    for d in SAMPLE_DIRS:
        for p in sorted(d.iterdir()):
            if p.suffix.lower() != ".pdf" and p.suffix.lower() not in IMAGE_EXTS:
                continue
            digest = hashlib.sha256(p.read_bytes()).hexdigest()
            if digest in seen:
                dropped.append((p, seen[digest]))
                continue
            seen[digest] = p
            docs.append(p)
    return docs, dropped


def page_count(p):
    if p.suffix.lower() != ".pdf":
        return 1
    import pypdfium2
    return len(pypdfium2.PdfDocument(str(p)))


def run_dir(run):
    return ROOT / "work" / "metering" / run


def meter_env(run, route, problem=None):
    env = dict(os.environ, MATHTTS_METER="1", MATHTTS_METER_RUN=run, MATHTTS_METER_ROUTE=route,
               MATHTTS_METER_FILE=str(run_dir(run) / "records.jsonl"))
    env.pop("MATHTTS_METER_STAGE", None)
    if problem:
        env["MATHTTS_METER_PROBLEM"] = problem
    return env


# --- render: stage 0 only, for the Modal route ----------------------------------
def render(a):
    """PDF pages -> work/metering/<run>/pages/<document>/*.png. No OCR, no model:
    the only thing this machine does before scripts/meter_modal.py takes over."""
    from pipeline import pdf_to_images
    docs, _ = sample()
    total = 0
    for doc in docs:
        if doc.suffix.lower() != ".pdf":
            continue   # an image is sent to Modal as it is
        out = run_dir(a.run) / "pages" / safe(doc.stem)
        done = sorted(out.glob("*.png"))
        if len(done) != page_count(doc):
            done = pdf_to_images.render(doc, out, a.dpi)
        total += len(done)
    print(f"[meter] run {a.run}: {total} page(s) under {run_dir(a.run) / 'pages'}")


# --- local: pipeline/run.py per document ----------------------------------------
def local(a):
    route = a.route or ("local-dots" if a.dots else "local-default")
    docs, _ = sample()
    if a.only:
        docs = [d for d in docs if a.only in d.name]
    base = run_dir(a.run) / route
    print(f"[meter] run {a.run}  route {route}  phase {a.phase}  {len(docs)} document(s)")
    failed = []
    for doc in docs:
        name = safe(doc.stem)
        d = base / name
        cmd = [sys.executable, str(ROOT / "pipeline" / "run.py"),
               "--output", d / "output", "--stitched", d / "stitched",
               "--audio", d / "audio", "--pages", d / "pages"]
        if a.phase == "tts":      # stage 4 only, on what --phase text left behind
            cmd += ["--skip-ocr", "--skip-normalize", "--skip-speak"]
        elif a.reuse_ocr:         # stage 1's markdown from another route of this run
            src = run_dir(a.run) / a.reuse_ocr / name / "output"
            (d / "output").mkdir(parents=True, exist_ok=True)
            for md in src.glob("*.md"):
                if not md.name.endswith((".norm.md", ".dots.md")):
                    shutil.copy2(md, d / "output" / md.name)
            cmd += ["--skip-ocr"]
        if a.phase == "text":
            cmd += ["--skip-tts"]
        if a.dots and a.phase != "tts":
            cmd += ["--dots"]
        if a.phase == "tts" or a.reuse_ocr:
            cmd += ["--dir", d / "pages"]   # run.py wants an input; --skip-ocr never reads it
        else:
            cmd += [doc]
        t = time.monotonic()
        proc = subprocess.run([str(c) for c in cmd], cwd=ROOT, env=meter_env(a.run, route, name),
                              capture_output=True, text=True)
        (d / f"run-{a.phase}.log").write_text(proc.stdout + "\n--- stderr\n" + proc.stderr,
                                              encoding="utf-8")
        tail = (proc.stderr.strip().splitlines() or [""])[-1][:160] if proc.returncode else ""
        print(f"  [{'ok' if proc.returncode == 0 else 'FAIL'}] {name}  {time.monotonic() - t:.0f}s  {tail}",
              flush=True)
        if proc.returncode:
            failed.append(name)
    print(f"[meter] {len(docs) - len(failed)}/{len(docs)} document(s) finished"
          + (f"; failed: {', '.join(failed)}" if failed else ""))


# --- stage34: the 30 problems through the service's stage 3 and 4 ---------------
def stage34(a):
    os.environ.update(meter_env(a.run, a.route or "stage34-30problems"))
    from backend import job
    from pipeline import meter, normalize

    lines = [l.strip() for l in PROBLEMS_30.read_text(encoding="utf-8").splitlines() if l.strip()]
    base = run_dir(a.run) / (a.route or "stage34-30problems")
    for sub in ("norm", "audio"):   # Azure does not create the folder it writes into
        (base / sub).mkdir(parents=True, exist_ok=True)
    print(f"[meter] run {a.run}  {len(lines)} problem(s)  phase {a.phase}")
    for i, line in enumerate(lines, 1):
        pid = f"p{i:02d}"
        norm = base / "norm" / f"{pid}.norm.md"
        ssml_path = base / "stitched" / f"{pid}.stitched.ssml"
        formal_path = base / "stitched_formal" / f"{pid}.stitched.ssml"
        note = ""
        if a.phase != "tts":
            meter.stage("normalize", problem=pid)
            norm.write_text(normalize.normalize_math(line), encoding="utf-8")
            meter.stage("speech", problems=1)
            try:
                (_, _, strict_ok, _), _ = job._both_readings(
                    norm, base / "stitched", base / "stitched_formal")
                note = "" if strict_ok else "strict failed"
            except job.JobError as e:
                note = f"speech failed: {e}"
            meter.stage(None)
        if a.phase != "text":
            # what job.run_job does for one problem: its casual SSML, one Azure call
            if ssml_path.exists():
                meter.stage("tts", problem=pid)
                status, _ = job._synthesize(ssml_path.read_text(encoding="utf-8").strip(),
                                            base / "audio" / f"{pid}.mp3")
                meter.stage(None)
                note += f" casual {status}"
            # POST /jobs/{id}/formal-audio: the formal reading, only when asked for
            if formal_path.exists():
                meter.set_tags(problem=pid)
                status, _, _ = job.formal_audio(formal_path.read_text(encoding="utf-8").strip())
                note += f" formal {status}"
        print(f"  {pid} {note}", flush=True)


# --- direct: page image -> vision LLM -> Azure ----------------------------------
DIRECT_SYSTEM = (
    "You read Korean school math worksheets aloud for a listener who cannot see the page. "
    "You are given one page image. Return a JSON object {\"problems\": [\"...\", ...]} with one "
    "string per problem on the page, in page order. Each string is the complete spoken Korean "
    "reading of that problem: its number, its text, every expression and every answer choice, "
    "with all mathematics written out in Korean words the way a Korean math teacher says it "
    "(for example 이 분의 일, 엑스 제곱, 루트 삼). No LaTeX, no symbols, no digits inside "
    "expressions, no commentary, and do not solve anything. A page with no numbered problems is "
    "one string.")


def direct_pages(run):
    out = sorted((run_dir(run) / "pages").glob("*/*.png"))
    if not out:
        sys.exit(f"no page images for run {run}: run `scripts/meter_run.py render --run {run}` first")
    return out + [ROOT / "fixtures" / "page.png", ROOT / "fixtures" / "question_1.png"]


def direct(a):
    import base64
    import json
    route = a.route or f"direct-{a.model}"
    os.environ.update(meter_env(a.run, route))
    from backend import job
    from pipeline import llm, meter
    base = run_dir(a.run) / route
    (base / "text").mkdir(parents=True, exist_ok=True)
    (base / "audio").mkdir(parents=True, exist_ok=True)
    todo = direct_pages(a.run)
    if a.limit:
        todo = todo[:a.limit]
    cfg = llm.openai_cfg(a.model)
    print(f"[meter] run {a.run}  route {route}  phase {a.phase}  {len(todo)} page(s)")
    for i, image in enumerate(todo, 1):
        meter.set_tags(problem=image.stem)
        text_path = base / "text" / f"{image.stem}.json"
        note = ""
        if a.phase != "tts" and not text_path.exists():
            mime = "image/png" if image.suffix.lower() == ".png" else "image/jpeg"
            data = base64.b64encode(image.read_bytes()).decode()
            user = [{"type": "text", "text": "Read this page."},
                    {"type": "image_url",
                     "image_url": {"url": f"data:{mime};base64,{data}", "detail": "high"}}]
            meter.stage("llm_read")
            got, err = llm.chat_json(cfg, DIRECT_SYSTEM, user, image.name)
            meter.stage(None)
            problems = [str(x).strip() for x in (got or {}).get("problems") or [] if str(x).strip()]
            if not problems:
                print(f"  {i:>2}/{len(todo)} {image.name}  no reading: {err or 'empty answer'}", flush=True)
                continue
            text_path.write_text(json.dumps(problems, ensure_ascii=False, indent=1), encoding="utf-8")
            note = f"{len(problems)} problem(s) read"
        if a.phase != "text" and text_path.exists():
            import azure.cognitiveservices.speech as speechsdk
            from pipeline.azure_tts import make_config, synth
            tts = make_config(job.VOICE)
            tts.set_speech_synthesis_output_format(
                speechsdk.SpeechSynthesisOutputFormat.Audio24Khz48KBitRateMonoMp3)
            problems = json.loads(text_path.read_text(encoding="utf-8"))
            meter.stage("tts", problems=len(problems))
            ok = 0
            for n, reading in enumerate(problems, 1):
                out = base / "audio" / f"{image.stem}.{n:02d}.mp3"
                if out.exists():
                    ok += 1
                    continue
                for attempt in (1, 2):   # the service's one retry (backend/job.py _synthesize)
                    try:
                        good, _ = synth(tts, out, text=reading)
                    except Exception:
                        good = False
                    if good:
                        ok += 1
                        break
                    out.unlink(missing_ok=True)
                    time.sleep(2)
            meter.stage(None)
            note += f"  audio {ok}/{len(problems)}"
        print(f"  {i:>2}/{len(todo)} {image.name}  {note.strip()}", flush=True)


def show_sample(a):
    docs, dropped = sample()
    total = 0
    for p in docs:
        n = page_count(p)
        total += n
        print(f"  {n:>3} page(s)  {p.relative_to(ROOT)}")
    for p, first in dropped:
        print(f"    - skipped {p.relative_to(ROOT)}: same bytes as {first.relative_to(ROOT)}")
    n30 = sum(1 for l in PROBLEMS_30.read_text(encoding="utf-8").splitlines() if l.strip())
    print(f"{len(docs)} document(s), {total} page(s) for the full path; "
          f"{n30} problem(s) in {PROBLEMS_30.relative_to(ROOT)} for stages 3-4")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="mode", required=True)
    for name in ("local", "stage34", "direct"):
        p = sub.add_parser(name)
        p.add_argument("--run", required=True, help="run id (the folder under work/metering/)")
        p.add_argument("--route", help="route tag (default: by mode)")
        p.add_argument("--phase", choices=["text", "tts", "all"], default="all",
                       help="text = stop before Azure; tts = Azure only; all = both")
    lp = sub.choices["local"]
    lp.add_argument("--dots", action="store_true", help="run.py --dots (OpenAI, stage 1.5)")
    lp.add_argument("--reuse-ocr", metavar="ROUTE",
                    help="skip stage 1: copy that route's OCR markdown from this run")
    lp.add_argument("--only", help="only documents whose name contains this")
    sub.add_parser("sample")
    dp = sub.choices["direct"]
    dp.add_argument("--model", default="gpt-4o", help="the vision model (default gpt-4o)")
    dp.add_argument("--limit", type=int, help="only the first N pages")
    rp = sub.add_parser("render")
    rp.add_argument("--run", required=True, help="run id (the folder under work/metering/)")
    rp.add_argument("--dpi", type=int, default=200, help="as pipeline/run.py renders (default 200)")
    a = ap.parse_args()
    if a.mode != "sample":
        os.makedirs(run_dir(a.run), exist_ok=True)
    {"local": local, "stage34": stage34, "sample": show_sample, "render": render,
     "direct": direct}[a.mode](a)


if __name__ == "__main__":
    main()
