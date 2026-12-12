#!/usr/bin/env python3
"""Run the page sample through the METERING deployment on Modal, one job per page.

    MATHTTS_METER=1 modal deploy backend/modal_app.py      # deploys "mathtts-meter"
    python scripts/meter_modal.py run   --run base1 --pass warm --url https://...--mathtts-meter.modal.run
    python scripts/meter_modal.py run   --run base1 --pass cold --url ...
    python scripts/meter_modal.py fetch --run base1         # the workers' records, off the volume
    modal app stop mathtts-meter                            # when done: its job limit is lifted

It uses the HTTP API the way a client does (POST /jobs, poll GET /jobs/{id}
every 0.5 s, download the MP3), so the web container's cost is in the bill too.
Jobs go one at a time, so each one's time is its own.

  warm   one unrecorded job first to bring a worker up, then every page back to
         back on that warm worker.
  cold   before EVERY page, wait until the app has no running container (the
         worker stops 90 s after its last job), so each job pays a cold start.

Pages are the PNGs that `meter_run.py render` wrote for the same run
(work/metering/<run>/pages/<document>/; no OCR on this machine), or failing
that the ones `meter_run.py local` rendered, plus the image fixtures, so every
route reads exactly the same pixels.

This side records one "client_job" line per job in work/metering/<run>/records.jsonl
(route modal-warm / modal-cold): job id, page, seconds to OCR text / spoken text /
done, audio status, problems on the page. The worker's own records (stages, OCR,
TTS, container start and stop) are tagged with the job id; `fetch` downloads them
to work/metering/<run>/modal/ and scripts/meter_report.py joins the two on it.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

APP = "mathtts-meter"
VOLUME = "mathtts-meter-data"
POLL_S = 0.5           # what docs/API.md tells clients
JOB_TIMEOUT_S = 900    # a cold image pull + model load + the job
MODAL = str(Path(sys.executable).parent / "modal")


def pages(run):
    base = ROOT / "work" / "metering" / run
    out = sorted(base.glob("pages/*/*.png"))                    # meter_run.py render
    out = out or sorted(base.glob("local-default/*/pages/*.png"))  # meter_run.py local
    if not out:
        sys.exit(f"no page images for run {run}: run `scripts/meter_run.py render --run {run}` first")
    out += [ROOT / "fixtures" / "page.png", ROOT / "fixtures" / "question_1.png"]
    return out


def containers():
    """Running containers of the metering app (web and worker alike)."""
    apps = json.loads(subprocess.run([MODAL, "app", "list", "--json"], capture_output=True,
                                     text=True, check=True).stdout)
    app_id = next((a.get("App ID") or a.get("app_id") for a in apps
                   if (a.get("Description") or a.get("description")) == APP
                   and (a.get("State") or a.get("state")) == "deployed"), None)
    if app_id is None:
        sys.exit(f"no deployed app named {APP}")
    out = subprocess.run([MODAL, "container", "list", "--app-id", app_id, "--json"],
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out or "[]")


def wait_for_zero(what="worker"):
    """Block until the app has no running container. Returns seconds waited."""
    t = time.monotonic()
    while True:
        if not containers():
            return time.monotonic() - t
        time.sleep(10)


def run_job(base, image, meter, route, record=True):
    t0, t_wall = time.monotonic(), time.time()
    with open(image, "rb") as f:
        r = requests.post(f"{base}/jobs", files={"image": (image.name, f)}, timeout=60)
    if r.status_code != 202:
        if record:
            meter.record("client_job", "job", item=image.name, ok=False, problem=None,
                         error=f"POST /jobs {r.status_code}: {r.text[:200]}")
        return None
    job_id = r.json()["id"]
    seen, polls, body = {}, 0, {}
    while time.monotonic() - t0 < JOB_TIMEOUT_S:
        try:
            r = requests.get(f"{base}/jobs/{job_id}", timeout=60)
        except requests.ConnectionError:   # one dropped poll must not end a 58-page pass
            time.sleep(POLL_S)
            continue
        polls += 1
        body = r.json() if r.status_code == 200 else {}
        now = round(time.monotonic() - t0, 2)
        if body.get("status") == "running":
            seen.setdefault("running", now)
        for key in body.get("stages", {}):
            seen.setdefault(key, now)
        if body.get("status") in ("done", "failed"):
            break
        time.sleep(POLL_S)
    total = round(time.monotonic() - t0, 2)
    audio = body.get("audio") or {}
    if record and body:  # the job's own answer (every stage's text), kept for grading the readings
        jobs = ROOT / "work" / "metering" / os.environ["MATHTTS_METER_RUN"] / route / "jobs"
        jobs.mkdir(parents=True, exist_ok=True)
        (jobs / f"{image.stem}.json").write_text(json.dumps(body, ensure_ascii=False, indent=1),
                                                 encoding="utf-8")
    mp3_bytes = None
    if audio.get("status") == "ready":  # a client downloads it; that request is part of the cost
        mp3_bytes = len(requests.get(audio["url"], timeout=60).content)
    if record:
        os.environ["MATHTTS_METER_PROBLEM"] = job_id
        problems = (body.get("stages") or {}).get("problems")
        meter.record("client_job", "job", item=image.name, job=job_id, submitted=round(t_wall, 3),
                     ok=body.get("status") == "done", status=body.get("status"),
                     error=(body.get("error") or {}).get("code"),
                     wall_s=total, polls=polls, seen_s=seen, timings_s=body.get("timings_s"),
                     audio=audio.get("status"), mp3_bytes=mp3_bytes,
                     problems=len(problems) if problems else 1,
                     problem_audio=[p["status"] for p in audio.get("problems") or []],
                     strict_ok=((body.get("stages") or {}).get("speech") or {}).get("strict_ok"))
    return body.get("status"), total, audio.get("status")


def run(a):
    route = f"modal-{a.passname}"
    out = ROOT / "work" / "metering" / a.run
    os.environ.update(MATHTTS_METER="1", MATHTTS_METER_RUN=a.run, MATHTTS_METER_ROUTE=route,
                      MATHTTS_METER_FILE=str(out / "records.jsonl"))
    from pipeline import meter
    base = a.url.rstrip("/")
    todo = pages(a.run)
    if a.limit:
        todo = todo[:a.limit]
    if a.resume:  # only the pages an interrupted pass left without a saved job
        todo = [p for p in todo if not (out / route / "jobs" / f"{p.stem}.json").exists()]
    print(f"[meter] {route}: {len(todo)} page(s) -> {base}", flush=True)
    meter.record("pass", "start", pages=len(todo), url=base)
    if a.passname == "warm":
        print("  primer job (not recorded) to bring a worker up ...", flush=True)
        print("  ", run_job(base, ROOT / "fixtures" / "question_1.png", meter, route, record=False),
              flush=True)
    for i, image in enumerate(todo, 1):
        waited = None
        if a.passname == "cold":
            waited = round(wait_for_zero(), 1)
        res = run_job(base, image, meter, route)
        print(f"  {i:>2}/{len(todo)} {image.name}  {res}"
              + (f"  (waited {waited}s for zero containers)" if waited is not None else ""), flush=True)
    meter.record("pass", "end", pages=len(todo))
    print("[meter] waiting for the app to scale to zero (the idle tail is billed too) ...", flush=True)
    print(f"[meter] zero containers after {wait_for_zero():.0f}s", flush=True)
    meter.record("pass", "scaled_to_zero")


def fetch(a):
    dest = ROOT / "work" / "metering" / a.run / "modal"
    dest.mkdir(parents=True, exist_ok=True)
    subprocess.run([MODAL, "volume", "get", "--force", VOLUME, "metering/", str(dest)], check=True)
    files = sorted(dest.rglob("*.jsonl"))
    print(f"[meter] {len(files)} container file(s), "
          f"{sum(len(f.read_text(encoding='utf-8').splitlines()) for f in files)} record(s) in {dest}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="mode", required=True)
    r = sub.add_parser("run")
    r.add_argument("--run", required=True)
    r.add_argument("--pass", dest="passname", choices=["warm", "cold"], required=True)
    r.add_argument("--url", required=True, help="the metering app's URL (printed by modal deploy)")
    r.add_argument("--limit", type=int, help="only the first N pages")
    r.add_argument("--resume", action="store_true", help="skip pages whose job answer is already saved")
    f = sub.add_parser("fetch")
    f.add_argument("--run", required=True)
    a = ap.parse_args()
    {"run": run, "fetch": fetch}[a.mode](a)


if __name__ == "__main__":
    main()
