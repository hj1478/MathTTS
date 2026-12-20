#!/usr/bin/env python3
"""Time page images through a deployed backend, the way a client waits for them.

    python scripts/page_timing.py --url https://...--mathtts-meter.modal.run --save heldout/timing/NAME.json
    python scripts/page_timing.py --show heldout/timing/NAME.json --against heldout/timing/baseline.json

Uploads each page (POST /jobs), polls GET /jobs/{id} every 0.5 s and downloads
the first problem's MP3 as soon as the job offers it. Prints the median and the
worst page, for pages with 9 or more problems and for all pages:

  first audio       upload until the first problem's MP3 is downloaded (the
                    first problem in page order that gets audio)
  done              upload until the job is done
  ocr, speech, tts  the server's own seconds for each stage (timings_s)
  everything else   done minus those three: upload, queue, normalize, storing
                    the audio, the poll that notices
  upload answered   upload until POST /jobs answers; part of everything else,
                    and on a cold pass it holds the web container's start
  waiting to start  upload until a poll sees the job running; part of
                    everything else, and on a cold pass it is the worker's start

then what went wrong, counted. The median is the nearest-rank one (of an even
count, the lower of the two middle pages). A number followed by [n] comes from
n pages, fewer than the group has. Exit status 1 if anything went wrong.
--save writes the file after every page, so a run that is cut short keeps what
it measured.

--meter-run RUN also writes work/metering/RUN/records.jsonl, the client's
record of each job that scripts/meter_report.py prices a pass from (routes
modal-warm and modal-cold), and waits 120 s at the end so the last worker's
idle time is in the workers' records. Then, for cost per page:
    python scripts/meter_modal.py fetch --run RUN
    python scripts/meter_report.py --run RUN

  warm   one job that is not recorded and has to come back with audio, then
         every page back to back, or --gap seconds apart: Azure's free tier
         takes 20 requests a minute and a page sends one per problem, so fast
         pages back to back lose audio to it. The gap is at most 60 s: the
         worker stops 90 s after its last job. A warm job that starts 10 s or
         more after its upload was answered is listed.
  cold   a few pages (--cold-pages; spread over the 9+ problem pages of the warm
         pass), each after --cold-gap seconds without a request (480; at least
         380): the worker stops 90 s after its last job and the web container
         300 s after its last request, and in the saved runs the app took 332
         to 367 s to have no container left. A cold job that starts within
         10 s of its upload being answered is listed.

Point it at the metering deployment (MATHTTS_METER=1 modal deploy
backend/modal_app.py): the production app takes 10 jobs an hour from one
address, and the run stops at the first upload answered 429. Every job is
billed: GPU seconds and Azure characters. The metering app has no job limit,
so stop it when the run is over: modal app stop mathtts-meter
"""
import argparse
import json
import math
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGES = ROOT / "heldout" / "pages"
PRIMER = ROOT / "fixtures" / "question_1.png"
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
POLL_S = 0.5
JOB_TIMEOUT_S = 900
MANY_PROBLEMS = 9
COLD_GAP_S = 480
COLD_GAP_MIN_S = 380
WORKER_STAYS_UP_S = 90
MAX_GAP_S = 60
QUICK_START_S = 10
METER_APP = "mathtts-meter"
METER_TAIL_S = 120
STAGES = ("ocr", "speech", "tts")
ROWS = (("first_audio_s", "first audio"), ("done_s", "done"), ("ocr", "  ocr"), ("speech", "  speech"),
        ("tts", "  tts"), ("other", "  everything else"), ("posted_s", "upload answered"),
        ("running_s", "waiting to start"))


def first_audio_url(audio):
    for entry in (audio or {}).get("problems") or [audio or {}]:
        if entry.get("status") == "ready":
            return entry.get("url")
    return None


def time_page(http, base, image, clock=time.monotonic, sleep=time.sleep):
    row = {"page": image.stem, "job": None, "status": None, "error": None, "problems": None,
           "posted_s": None, "first_audio_s": None, "done_s": None, "running_s": None, "stages_s": {},
           "audio": None, "problem_audio": [], "failed_polls": 0, "failed_downloads": 0}
    t0 = clock()

    def elapsed():
        return round(clock() - t0, 2)

    try:
        with open(image, "rb") as f:
            r = http.post(f"{base}/jobs", files={"image": (image.name, f)}, timeout=60)
    except OSError as e:
        row.update(status="refused", error=f"POST /jobs got no answer: {type(e).__name__}")
        return row
    row["posted_s"] = elapsed()
    if r.status_code != 202:
        row.update(status="refused", error=f"POST /jobs answered {r.status_code}")
        return row
    row["job"] = r.json()["id"]
    body = {}
    while True:
        poll_started = clock()
        try:
            r = http.get(f"{base}/jobs/{row['job']}", timeout=60)
            if r.status_code != 200:
                raise ValueError(r.status_code)
            body = r.json()
        except (OSError, ValueError):
            row["failed_polls"] += 1
        now = elapsed()
        final = body.get("status") in ("done", "failed")
        if row["running_s"] is None and body.get("status") == "running":
            row["running_s"] = now
        if final:
            row["done_s"] = now
        url = first_audio_url(body.get("audio")) if row["first_audio_s"] is None else None
        if url:
            try:
                got = http.get(url, timeout=60)
                if got.status_code != 200 or not got.content:
                    raise ValueError(got.status_code)
                row["first_audio_s"] = elapsed()
            except (OSError, ValueError):
                row["failed_downloads"] += 1
        if final:
            break
        if now > JOB_TIMEOUT_S:
            row.update(status="gave_up", error=f"not finished after {JOB_TIMEOUT_S} s")
            return row
        sleep(max(0.0, POLL_S - (clock() - poll_started)))
    audio = body.get("audio") or {}
    problems = (body.get("stages") or {}).get("problems")
    row.update(status=body["status"], error=(body.get("error") or {}).get("code"),
               problems=len(problems) if problems else 1, stages_s=body.get("timings_s") or {},
               audio=audio.get("status"), problem_audio=[p.get("status") for p in audio.get("problems") or []])
    row["answer"] = body
    return row


def measures(row):
    stages = row.get("stages_s") or {}
    out = {"first_audio_s": row.get("first_audio_s"), "done_s": row.get("done_s"), "posted_s": row.get("posted_s"),
           "running_s": row.get("running_s"), **{s: stages.get(s) for s in STAGES}}
    out["other"] = (round(row["done_s"] - sum(stages.get(s) or 0 for s in STAGES), 2)
                    if row.get("done_s") is not None and stages else None)
    return out


def median(values):
    v = sorted(values)
    return v[math.ceil(len(v) / 2) - 1]


def summarize(rows):
    done = [r for r in rows if r["status"] == "done"]
    groups = {}
    for name, members in ((f"{MANY_PROBLEMS}+ problems", [r for r in done if (r["problems"] or 0) >= MANY_PROBLEMS]),
                          ("all pages", done)):
        stats = {}
        for key, _ in ROWS:
            have = [(measures(r)[key], r["page"]) for r in members if measures(r)[key] is not None]
            if have:
                worst = max(have)
                stats[key] = {"median": median([v for v, _ in have]), "worst": worst[0],
                              "worst_page": worst[1], "pages": len(have)}
        groups[name] = {"pages": len(members), "stats": stats}
    return groups


def went_wrong(rows, cold=False):
    counts = {}

    def count(what, n=1):
        if n:
            counts[what] = counts.get(what, 0) + n

    for r in rows:
        if r["status"] == "refused":
            count(f"upload refused ({r['error']})")
        elif r["status"] == "gave_up":
            count("job not finished when the client gave up")
        elif r["status"] == "failed":
            count(f"job failed ({r['error']})")
        elif r["status"] == "done":
            if not r["problem_audio"] and r["audio"] != "ready":
                count(f"page without audio ({r['audio']})")
            for status in r["problem_audio"]:
                if status != "ready":
                    count(f"problem without audio ({status})")
        count("poll that got no answer", r.get("failed_polls") or 0)
        count("audio download that failed", r.get("failed_downloads") or 0)
        if r.get("running_s") is not None:
            quick = r["running_s"] - (r.get("posted_s") or 0) < QUICK_START_S
            if cold and quick:
                count(f"cold job that started within {QUICK_START_S} s (a worker was still up?)")
            if not cold and not quick:
                count(f"warm job that waited {QUICK_START_S} s or more to start (a new worker?)")
    return counts


def cell(stat, key, pages=None):
    if stat is None:
        return "-"
    return f"{stat[key]:.1f}" + (f" [{stat['pages']}]" if pages not in (None, stat["pages"]) else "")


def render(rows, against=None, note="", against_note=""):
    lines, fewer = ([note] if note else []), False
    for name in ("warm", "cold"):
        mine = [r for r in rows if r["pass"] == name]
        theirs = [r for r in against or [] if r["pass"] == name]
        if not mine:
            lines.append(f"{name}: not measured")
            continue
        summary, before = summarize(mine), summarize(theirs) if theirs else None
        table = []
        for key, label in ROWS:
            cells = []
            for group in summary:
                stat, pages = summary[group]["stats"].get(key), summary[group]["pages"]
                was = before[group]["stats"].get(key) if before else None
                fewer = fewer or bool(stat and stat["pages"] != pages)
                cells += [cell(stat, which, pages) + (f" ({cell(was, which)})" if before else "")
                          for which in ("median", "worst")]
            table.append((label, cells))
        width = max(17, 2 + max(len(text) for _, cells in table for text in cells))
        lines.append(f"{name}: {len(mine)} page(s)")
        heads = [f"{group} ({summary[group]['pages']})" for group in summary]
        lines.append(f"  {'':18}" + "".join(f"{h:>{2 * width}}" for h in heads))
        lines.append(f"  {'':18}" + "".join(f"{'median':>{width}}{'worst':>{width}}" for _ in heads))
        lines += [f"  {label:18}" + "".join(f"{text:>{width}}" for text in cells) for label, cells in table]
        worst = summary["all pages"]["stats"].get("done_s")
        if worst:
            lines.append(f"  slowest page: {worst['worst_page']}")
        wrong = went_wrong(mine, cold=name == "cold")
        lines.append("  went wrong: " + (", ".join(f"{n} x {what}" for what, n in wrong.items()) or "nothing"))
    if fewer:
        lines.append("[n]: the figure comes from n pages, fewer than the group has")
    if against:
        lines.append("(in brackets: the run it is compared against" + (f": {against_note}" if against_note else "") + ")")
    return "\n".join(lines)


def spread(items, n):
    if n >= len(items):
        return list(items)
    if n == 1:
        return [items[len(items) // 2]]
    return [items[round(i * (len(items) - 1) / (n - 1))] for i in range(n)]


def page_images(folder, limit):
    found = sorted(p for p in Path(folder).rglob("*") if p.suffix.lower() in IMAGE_SUFFIXES)
    if not found:
        sys.exit(f"no page images in {folder} (the held-out pages are not in git: heldout/SOURCES.md)")
    return found[:limit] if limit else found


def run_passes(http, base, images, passes, cold_pages, cold_gap, answers, sleep=time.sleep, say=None, gap=0,
               keep=lambda rows: None):
    say = say or (lambda text: print(text, file=sys.stderr, flush=True))
    rows = []

    def one(image, name):
        row = time_page(http, base, image)
        answer = row.pop("answer", None)
        if answers and answer:
            folder = Path(answers) / name / "jobs"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f"{image.stem}.json").write_text(json.dumps(answer, ensure_ascii=False, indent=1),
                                                       encoding="utf-8")
        rows.append({"pass": name, **row})
        keep(rows)
        if row["status"] == "refused" and str(row["error"]).endswith(" 429"):
            sys.exit(f"stopped: POST /jobs answered 429 for {image.stem}. The production app takes 10 jobs an hour "
                     f"from one address; the metering deployment ({METER_APP}) has no such limit.")
        return row["status"] + (f" ({row['error']})" if row["error"] else "")

    if "warm" in passes:
        say("warm: one job first, not recorded ...")
        primer = time_page(http, base, PRIMER)
        if primer["status"] != "done":
            sys.exit(f"the first job did not finish: {primer['status']} ({primer['error']})")
        if primer["first_audio_s"] is None:
            sys.exit(f"the first job came back without audio ({primer['audio']}): "
                     "does the deployment have its Azure secret, and quota left?")
        for i, image in enumerate(images, 1):
            if gap:
                sleep(gap)
            how = one(image, "warm")
            say(f"  warm {i}/{len(images)} {image.stem}: {how} in {rows[-1]['done_s']} s, "
                f"first audio {rows[-1]['first_audio_s']} s")
    if "cold" in passes:
        many = {r["page"] for r in rows if r["status"] == "done" and r["problems"] >= MANY_PROBLEMS}
        chosen = spread([p for p in images if p.stem in many] or images, cold_pages)
        for i, image in enumerate(chosen, 1):
            say(f"  cold {i}/{len(chosen)} {image.stem}: {cold_gap} s without a request first ...")
            sleep(cold_gap)
            http.close()
            how = one(image, "cold")
            say(f"  cold {i}/{len(chosen)} {image.stem}: {how} in {rows[-1]['done_s']} s, "
                f"upload answered after {rows[-1]['posted_s']} s, started after {rows[-1]['running_s']} s")
    return rows


def meter_records(rows, run, now):
    return [{"ts": now, "run": run, "route": f"modal-{r['pass']}", "problem": r["job"], "stage": "job",
             "kind": "client_job", "item": r["page"], "job": r["job"], "ok": r["status"] == "done",
             "status": r["status"], "error": r["error"], "wall_s": r["done_s"], "timings_s": r["stages_s"],
             "audio": r["audio"], "problems": r["problems"], "problem_audio": r["problem_audio"]}
            for r in rows if r.get("job")]


def meter_file(run):
    return ROOT / "work" / "metering" / run / "records.jsonl"


def save(path, run, lines=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    part.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in run) if lines
                    else json.dumps(run, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    part.replace(path)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", help="the deployment to time")
    ap.add_argument("--pages", default=str(PAGES), help="folder of page images (default: heldout/pages)")
    ap.add_argument("--limit", type=int, help="only the first N pages")
    ap.add_argument("--pass", dest="passes", choices=["warm", "cold", "both"], default="both")
    ap.add_argument("--gap", type=float, default=0, help="seconds to wait before each warm page (default: none)")
    ap.add_argument("--cold-pages", type=int, default=5)
    ap.add_argument("--cold-gap", type=float, default=COLD_GAP_S)
    ap.add_argument("--save", help="write every page's times to this JSON file; a run needs it")
    ap.add_argument("--overwrite", action="store_true", help="let --save replace a file that is already there")
    ap.add_argument("--answers", help="keep every job's answer as FOLDER/<pass>/jobs/<page>.json; with FOLDER = "
                    "work/metering/RUN/NAME, scripts/grade_readings.py --run RUN --pipeline-route NAME/warm grades them")
    ap.add_argument("--meter-run", metavar="RUN", help="also write work/metering/RUN/records.jsonl for "
                    "scripts/meter_report.py; RUN must be new")
    ap.add_argument("--note", default="", help="what was deployed; kept in the saved file")
    ap.add_argument("--show", help="print a saved file's table instead of running")
    ap.add_argument("--against", help="a saved file to print beside the numbers")
    a = ap.parse_args(argv)
    if bool(a.url) == bool(a.show):
        ap.error("give --url to run, or --show FILE to print a saved run")
    passes = ("warm", "cold") if a.passes == "both" else (a.passes,)
    if a.url and not a.save:
        ap.error("a run needs --save FILE: every job is billed and only the file keeps what was measured")
    if a.url and Path(a.save).exists() and not a.overwrite:
        ap.error(f"{a.save} is already there: give another name, or --overwrite")
    if not 0 <= a.gap <= MAX_GAP_S:
        ap.error(f"--gap is from 0 to {MAX_GAP_S} s: the worker stops {WORKER_STAYS_UP_S} s after its last job, "
                 "and a page uploaded close to that starts cold")
    if a.url and "cold" in passes and a.cold_gap < COLD_GAP_MIN_S:
        ap.error(f"--cold-gap is at least {COLD_GAP_MIN_S} s: the app has taken up to 367 s to have no container left")
    if a.meter_run and meter_file(a.meter_run).exists():
        ap.error(f"{meter_file(a.meter_run)} is already there: give --meter-run a new name")
    against = json.loads(Path(a.against).read_text(encoding="utf-8")) if a.against else {}
    if a.show:
        saved = json.loads(Path(a.show).read_text(encoding="utf-8"))
        rows, note = saved["rows"], saved.get("note") or ""
    else:
        import requests
        images = page_images(a.pages, a.limit)
        made = datetime.now(timezone.utc).isoformat(timespec="seconds")

        def keep(rows):
            save(a.save, {"made": made, "url": a.url.rstrip("/"), "note": a.note, "poll_s": POLL_S,
                          "gap_s": a.gap, "cold_gap_s": a.cold_gap, "rows": rows})
            if a.meter_run:
                save(meter_file(a.meter_run), meter_records(rows, a.meter_run, time.time()), lines=True)
        rows = run_passes(requests.Session(), a.url.rstrip("/"), images, passes, a.cold_pages, a.cold_gap, a.answers,
                          gap=a.gap, keep=keep)
        note = a.note
        if a.meter_run:
            print(f"waiting {METER_TAIL_S} s for the last worker to stop: its idle time is part of the cost ...",
                  file=sys.stderr, flush=True)
            time.sleep(METER_TAIL_S)
        print(f"over. The metering app has no job limit: modal app stop {METER_APP}", file=sys.stderr, flush=True)
    if a.show and a.meter_run:
        save(meter_file(a.meter_run), meter_records(rows, a.meter_run, time.time()), lines=True)
    print(render(rows, against.get("rows"), note, against.get("note") or ""))
    return 1 if any(went_wrong([r for r in rows if r["pass"] == name], cold=name == "cold")
                    for name in ("warm", "cold")) else 0


if __name__ == "__main__":
    sys.exit(main())
