#!/usr/bin/env python3
"""Time page images through a deployed backend, the way a client waits for them.

    python scripts/page_timing.py --url https://...--mathtts-meter.modal.run --save heldout/timing/NAME.json --note "code COMMIT, T4"
    python scripts/page_timing.py --show heldout/timing/NAME.json --against heldout/timing/OTHER.json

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
n pages, fewer than the group has: a page whose audio Azure refused or failed
is left out of first audio, done, tts and everything else, and a page whose
end or first audio was seen by a poll that came more than 2 s after the poll
before is left out of first audio, done and everything else (a poll is given
up on after 10 s). Exit status 1 if anything went wrong or the run was cut
short.

--save writes the file after every page, so a run that is cut short keeps what
it measured. The file names the pages the run set out to time, and a table
made from it says how many of them were not timed. --show takes several files
and, where two hold the same page of the same pass, uses the later file's, so
a second run can supply what the first one missed.

With --against FILE each number is followed by the other run's in brackets.
Each pair comes from the pages that finished in both runs and have that number
in both, grouped by the other run's problem counts, and a second table gives
the change page by page.

  warm   one job that is not recorded and has to come back with audio, then
         every page back to back, or --gap seconds apart. Azure's free tier
         takes 20 requests a minute and a page sends one per problem; which
         tier the key is on is not known, and the run of 2026-12-13 sent 21
         inside 60 s and lost none. The gap is at most 60 s: the worker stops
         90 s after its last job. A warm job that starts 10 s or more after
         its upload was answered is listed.
  again  the cold pass's pages a second time on the warm worker (--no-again
         leaves it out). The table says how far two timings of one page were
         apart; a change smaller than that has not been shown.
  cold   a few pages, each after --cold-gap seconds without a request (480; at
         least 420): the worker stops 90 s after its last job and the web
         container 300 s after its last request, and in the saved runs the app
         took 332 to 367 s to have no container left. A cold job that starts
         within 10 s of its upload being answered is listed, and the table
         names the quickest upload answered beside the same page's warm one:
         as quick as a warm upload means the web container was still up. The
         pages are those of --cold-like FILE's cold pass, so that two runs
         time the same ones. If that file has none
         (heldout/timing/baseline.json, the default), they are --cold-pages of
         its pages with 9 or more problems that were done within 120 s, spread
         over the list; if it knows none of the pages, --cold-pages of all of
         them. They are printed before the first job.

The seconds come from a clock that stands still while the computer sleeps. A
job during which it did is listed and left out of the numbers; keep the
computer awake for the hour a run takes (on a Mac: caffeinate -i python ...).

Point it at the metering deployment (MATHTTS_METER=1 modal deploy
backend/modal_app.py): the production app takes 10 jobs an hour from one
address, so a run of more than 10 jobs is refused unless --url names the
metering app, and a run stops at the first upload answered 429. It also stops
after 3 jobs in a row that gave no time to done or to first audio (a job that
failed, audio that Azure refused, a download that failed), before the rest is
paid for. Stopped by itself or by hand, it prints the table of what it
measured. Every job is billed: GPU seconds and Azure characters. The metering
app has no job limit, so stop it when the run is over: modal app stop mathtts-meter

--meter-run RUN also writes work/metering/RUN/records.jsonl, the client's
record of each job that scripts/meter_report.py prices a pass from (routes
modal-warm and modal-cold; the pages timed twice are route modal-again, whose
seconds the report keeps out of the warm pass), and waits 120 s at the end so
the last worker's idle time is in the workers' records. Then, for cost per page:
    python scripts/meter_modal.py fetch --run RUN
    python scripts/meter_report.py --run RUN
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
BASELINE = ROOT / "heldout" / "timing" / "baseline.json"
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
POLL_S = 0.5
POLL_TIMEOUT_S = 10
POLL_GAP_S = 2
JOB_TIMEOUT_S = 900
MANY_PROBLEMS = 9
SLOW_PAGE_S = 120
COLD_GAP_S = 480
COLD_GAP_MIN_S = 420
JOBS_AN_HOUR = 10
GIVE_UP_AFTER = 3
WORKER_STAYS_UP_S = 90
MAX_GAP_S = 60
QUICK_START_S = 10
ASLEEP_S = 1
METER_APP = "mathtts-meter"
METER_TAIL_S = 120
STAGES = ("ocr", "speech", "tts")
ROWS = (("first_audio_s", "first audio"), ("done_s", "done"), ("ocr", "  ocr"), ("speech", "  speech"),
        ("tts", "  tts"), ("other", "  everything else"), ("posted_s", "upload answered"),
        ("running_s", "waiting to start"))
NEEDS_ALL_AUDIO = ("first_audio_s", "done_s", "tts", "other")
SEEN_BY_A_POLL = ("first_audio_s", "done_s", "other")
NOT_AZURES_WORK = ("quota_reached", "failed")
WARM_PASSES = ("warm", "again")


def first_audio_url(body):
    audio = body.get("audio") or {}
    for entry in audio.get("problems") or body.get("audio_so_far") or [audio]:
        if not entry or not entry.get("status"):
            return None
        if entry["status"] == "ready":
            return entry.get("url")
    return None


def time_page(http, base, image, clock=time.monotonic, sleep=time.sleep, wall=time.time):
    t0, wall0 = clock(), wall()
    row = {"page": image.stem, "job": None, "at": round(wall0, 3), "status": None, "error": None, "problems": None,
           "posted_s": None, "first_audio_s": None, "done_s": None, "running_s": None, "stages_s": {},
           "audio": None, "problem_audio": [], "failed_polls": 0, "failed_downloads": 0, "asleep_s": None,
           "poll_gap_s": None}

    def elapsed():
        return round(clock() - t0, 2)

    def asleep():
        return round((wall() - wall0) - (clock() - t0), 2)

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
    try:
        row["job"] = r.json()["id"]
    except (ValueError, KeyError, TypeError):
        row.update(status="refused", error="POST /jobs answered 202 without a job id")
        return row
    try:
        return read_job(http, base, row, elapsed, asleep, clock, sleep)
    except (AttributeError, TypeError) as e:
        row.update(status="unreadable", error=f"an answer that is not a job's: {type(e).__name__}", asleep_s=asleep())
        return row


def read_job(http, base, row, elapsed, asleep, clock, sleep):
    body, answered, gap = {}, row["posted_s"], 0.0
    while True:
        poll_started = clock()
        try:
            r = http.get(f"{base}/jobs/{row['job']}", timeout=POLL_TIMEOUT_S)
            answer = r.json() if r.status_code == 200 else None
            if not isinstance(answer, dict):
                raise ValueError(r.status_code)
            body, gap, answered = answer, round(elapsed() - answered, 2), elapsed()
        except (OSError, ValueError):
            row["failed_polls"] += 1
        now = elapsed()
        final = body.get("status") in ("done", "failed")
        if row["running_s"] is None and body.get("status") == "running":
            row["running_s"] = now
        if final:
            row.update(done_s=now, asleep_s=asleep())
        url = first_audio_url(body) if row["first_audio_s"] is None else None
        if final or url:
            row["poll_gap_s"] = max(row["poll_gap_s"] or 0.0, gap)
        if url:
            try:
                got = http.get(url, timeout=60)
                if (got.status_code != 200 or not got.content
                        or not got.headers.get("Content-Type", "").startswith("audio/")):
                    raise ValueError(got.status_code)
                row["first_audio_s"] = elapsed()
            except (OSError, ValueError):
                row["failed_downloads"] += 1
        if final:
            break
        if now > JOB_TIMEOUT_S:
            row.update(status="gave_up", error=f"not finished after {JOB_TIMEOUT_S} s", asleep_s=asleep())
            return row
        sleep(max(0.0, POLL_S - (clock() - poll_started)))
    audio = body.get("audio") or {}
    problems = (body.get("stages") or {}).get("problems")
    row.update(status=body["status"], error=(body.get("error") or {}).get("code"),
               problems=len(problems) if problems else 1, stages_s=body.get("timings_s") or {},
               audio=audio.get("status"), problem_audio=[p.get("status") for p in audio.get("problems") or []])
    row["answer"] = body
    return row


def slept(row):
    return (row.get("asleep_s") or 0) > ASLEEP_S


def seen_late(row):
    return (row.get("poll_gap_s") or 0) > POLL_GAP_S


def finished(row):
    return row["status"] == "done" and not slept(row)


def measures(row):
    stages = row.get("stages_s") or {}
    out = {"first_audio_s": row.get("first_audio_s"), "done_s": row.get("done_s"), "posted_s": row.get("posted_s"),
           "running_s": row.get("running_s"), **{s: stages.get(s) for s in STAGES}}
    out["other"] = (round(row["done_s"] - sum(stages.get(s) or 0 for s in STAGES), 2)
                    if row.get("done_s") is not None and stages else None)
    if any(status in NOT_AZURES_WORK for status in row.get("problem_audio") or [row.get("audio")]):
        out.update(dict.fromkeys(NEEDS_ALL_AUDIO))
    if seen_late(row):
        out.update(dict.fromkeys(SEEN_BY_A_POLL))
    return out


def median(values):
    v = sorted(values)
    return v[math.ceil(len(v) / 2) - 1]


def summarize(rows, problems=None, in_both=()):
    done = [r for r in rows if finished(r)]
    problems = problems or {r["page"]: r["problems"] for r in done}
    groups = {}
    for name, members in ((f"{MANY_PROBLEMS}+ problems",
                           [r for r in done if (problems.get(r["page"]) or 0) >= MANY_PROBLEMS]),
                          ("all pages", done)):
        stats = {}
        for key, _ in ROWS:
            have = [(measures(r)[key], r["page"]) for r in members
                    if measures(r)[key] is not None and (key not in in_both or r["page"] in in_both[key])]
            if have:
                worst = max(have)
                stats[key] = {"median": median([v for v, _ in have]), "worst": worst[0],
                              "worst_page": worst[1], "pages": len(have)}
        groups[name] = {"pages": len(members), "members": members, "stats": stats}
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
        elif r["status"] == "unreadable":
            count(f"job that ended with {r['error']}")
        elif r["status"] == "done":
            if not r["problem_audio"] and r["audio"] != "ready":
                count(f"page without audio ({r['audio']})")
            for status in r["problem_audio"]:
                if status != "ready":
                    count(f"problem without audio ({status})")
        count("poll that got no answer", r.get("failed_polls") or 0)
        count("audio download that failed", r.get("failed_downloads") or 0)
        if slept(r):
            count("job timed while this computer's clock stood still (asleep?), left out")
        if seen_late(r):
            count(f"job whose end or first audio a poll saw more than {POLL_GAP_S} s after the poll before, "
                  "left out of first audio, done and everything else")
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


def change(mine, theirs, key):
    theirs = {r["page"]: measures(r)[key] for r in theirs}
    apart = sorted(round(measures(r)[key] - theirs[r["page"]], 2) for r in mine
                   if measures(r)[key] is not None and theirs.get(r["page"]) is not None)
    if not apart:
        return "-"
    return (f"{median(apart):+.1f} ({apart[0]:+.1f} to {apart[-1]:+.1f}), "
            f"{sum(1 for d in apart if d < 0)} of {len(apart)} lower")


def twice(first, again):
    again = {r["page"]: measures(r) for r in again if finished(r)}
    pairs = [(measures(r), again[r["page"]]) for r in first if finished(r) and r["page"] in again]
    apart = {label.strip(): max((abs(a[key] - b[key]) for a, b in pairs if None not in (a[key], b[key])),
                                default=None) for key, label in ROWS}
    return len(pairs), ", ".join(f"{label} {d:.1f} s" for label, d in apart.items() if d is not None)


def quickest_upload(cold, warm):
    answered = [(r["posted_s"], r["page"]) for r in cold if finished(r) and r.get("posted_s") is not None]
    if not answered:
        return []
    seconds, page = min(answered)
    same_page = [r["posted_s"] for r in warm if r["page"] == page and finished(r) and r.get("posted_s") is not None]
    return [f"  quickest upload answered: {seconds:.1f} s ({page})"
            + (f", the same page warm: {min(same_page):.1f} s" if same_page else "")
            + "; as quick as a warm upload means the web container was still up"]


def lay_out(heads, table, lines):
    width = max([17] + [2 + len(text) for _, cells in table for text in cells])
    per_group = len(table[0][1]) // len(heads)
    lines.append(f"  {'':18}" + "".join(f"{h:>{per_group * width}}" for h in heads))
    if per_group == 2:
        lines.append(f"  {'':18}" + "".join(f"{'median':>{width}}{'worst':>{width}}" for _ in heads))
    lines += [f"  {label:18}" + "".join(f"{text:>{width}}" for text in cells) for label, cells in table]


def not_timed(rows, planned):
    timed = {(r["pass"], r["page"]) for r in rows}
    left = {name: [page for page in pages if (name, page) not in timed] for name, pages in (planned or {}).items()}
    return ", ".join(f"{len(pages)} of {len(planned[name])} {name}" for name, pages in left.items() if pages)


def render(rows, against=None, note="", against_note="", planned=None):
    lines, fewer = ([note] if note else []), False
    if not_timed(rows, planned):
        lines.append(f"cut short: not timed, of the pages the run set out to time: {not_timed(rows, planned)}")
    for name in ("warm", "cold"):
        mine = [r for r in rows if r["pass"] == name]
        theirs = [r for r in against or [] if r["pass"] == name]
        if not mine:
            lines.append(f"{name}: not measured")
            continue
        before = only_one = None
        if theirs:
            both = {r["page"] for r in mine if finished(r)} & {r["page"] for r in theirs if finished(r)}
            only_one = sorted({r["page"] for r in mine + theirs if finished(r)} - both)
            problems = {r["page"]: r["problems"] for r in theirs}
            have = {key: [{r["page"] for r in run if measures(r)[key] is not None} for run in (mine, theirs)]
                    for key, _ in ROWS}
            in_both = {key: ours & other for key, (ours, other) in have.items() if ours and other}
            summary = summarize([r for r in mine if r["page"] in both], problems, in_both)
            before = summarize([r for r in theirs if r["page"] in both], problems, in_both)
        else:
            summary = summarize(mine)
        table = []
        for key, label in ROWS:
            cells = []
            for group in summary:
                stat, pages = summary[group]["stats"].get(key), summary[group]["pages"]
                was = before[group]["stats"].get(key) if before else None
                fewer = fewer or any(s and s["pages"] != pages for s in (stat, was))
                cells += [cell(stat, which, pages) + (f" ({cell(was, which, pages)})" if before else "")
                          for which in ("median", "worst")]
            table.append((label, cells))
        lines.append(f"{name}: {len(mine)} page(s)" + (f", {len(both)} done in both runs" if theirs else ""))
        heads = [f"{group} ({summary[group]['pages']})" for group in summary]
        lay_out(heads, table, lines)
        worst = summary["all pages"]["stats"].get("done_s")
        if worst:
            lines.append(f"  slowest page: {worst['worst_page']}")
        if name == "cold":
            lines += quickest_upload(mine, [r for r in rows if r["pass"] in WARM_PASSES])
        if before:
            lines.append("  page by page, this run minus the other:")
            lay_out(heads, [(label, [change(summary[g]["members"], before[g]["members"], key) for g in summary])
                            for key, label in ROWS], lines)
            if only_one:
                lines.append(f"  not done in both runs, left out: {', '.join(only_one)}")
        again = [r for r in rows if r["pass"] == "again"] if name == "warm" else []
        pages, apart = twice(mine, again)
        if pages:
            lines.append(f"  two timings of the same {pages} page(s) were up to this far apart: {apart}")
        wrong = went_wrong(mine + again, cold=name == "cold")
        lines.append("  went wrong: " + (", ".join(f"{n} x {what}" for what, n in wrong.items()) or "nothing"))
        wrong = went_wrong(theirs, cold=name == "cold")
        if wrong:
            lines.append("  went wrong in the other run: " + ", ".join(f"{n} x {what}" for what, n in wrong.items()))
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


def cold_choice(images, like, count):
    theirs = {r["page"] for r in like if r["pass"] == "cold"}
    if theirs:
        return [p for p in images if p.stem in theirs]
    fit = {r["page"] for r in like if r["pass"] == "warm" and r["status"] == "done"
           and (r["problems"] or 0) >= MANY_PROBLEMS and r["done_s"] <= SLOW_PAGE_S}
    return spread([p for p in images if p.stem in fit], count)


def page_images(folder, limit):
    found = sorted(p for p in Path(folder).rglob("*") if p.suffix.lower() in IMAGE_SUFFIXES)
    if not found:
        sys.exit(f"no page images in {folder} (the held-out pages are not in git: heldout/SOURCES.md)")
    names = [p.stem for p in found]
    twice_there = sorted({name for name in names if names.count(name) > 1})
    if twice_there:
        sys.exit(f"two images in {folder} have the same name, and a page is known by its name: "
                 + ", ".join(twice_there))
    return found[:limit] if limit else found


def plan(images, passes, cold_pages, like):
    cold = (cold_choice(images, like, cold_pages) or spread(list(images), cold_pages))[:max(cold_pages, 0)]
    return {name: list(images) if name == "warm" else cold for name in passes}


class Stopped(Exception):
    pass


def gave_no_time(row):
    return (not finished(row) or measures(row)["done_s"] is None
            or bool(row["first_audio_s"] is None and row.get("failed_downloads")))


def run_passes(http, base, plan, cold_gap, answers, sleep=time.sleep, say=None, gap=0, keep=lambda rows: None):
    say = say or (lambda text: print(text, file=sys.stderr, flush=True))
    rows = []

    def one(image, name):
        row = time_page(http, base, image)
        answer = row.pop("answer", None)
        rows.append({"pass": name, **row})
        keep(rows)
        if answers and answer:
            folder = Path(answers) / name / "jobs"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f"{image.stem}.json").write_text(json.dumps(answer, ensure_ascii=False, indent=1),
                                                       encoding="utf-8")
        how = row["status"] + (f" ({row['error']})" if row["error"] else "")
        if row["status"] == "refused" and str(row["error"]).endswith(" 429"):
            raise Stopped(f"POST /jobs answered 429 for {image.stem}. The production app takes {JOBS_AN_HOUR} jobs "
                          f"an hour from one address; the metering deployment ({METER_APP}) has no such limit")
        if len(rows) >= GIVE_UP_AFTER and all(gave_no_time(r) for r in rows[-GIVE_UP_AFTER:]):
            raise Stopped(f"the last {GIVE_UP_AFTER} jobs gave no time to done or to first audio "
                          f"(the last one, {image.stem}: {how}, audio {row['audio']}), so no more were sent")
        return how

    if "warm" in plan:
        say("warm: one job first, not recorded ...")
        primer = time_page(http, base, PRIMER)
        if primer["status"] != "done":
            sys.exit(f"the first job did not finish: {primer['status']} ({primer['error']})")
        if primer["first_audio_s"] is None:
            sys.exit(f"the first job came back without audio ({primer['audio']}): "
                     "does the deployment have its Azure secret, and quota left?")
        for name in WARM_PASSES:
            some = plan.get(name, [])
            for i, image in enumerate(some, 1):
                if gap:
                    sleep(gap)
                how = one(image, name)
                say(f"  {name} {i}/{len(some)} {image.stem}: {how} in {rows[-1]['done_s']} s, "
                    f"first audio {rows[-1]['first_audio_s']} s")
    if "cold" in plan:
        some = plan["cold"]
        for i, image in enumerate(some, 1):
            say(f"  cold {i}/{len(some)} {image.stem}: {cold_gap} s without a request first ...")
            sleep(cold_gap)
            http.close()
            how = one(image, "cold")
            say(f"  cold {i}/{len(some)} {image.stem}: {how} in {rows[-1]['done_s']} s, "
                f"upload answered after {rows[-1]['posted_s']} s, started after {rows[-1]['running_s']} s")
    return rows


def meter_records(rows, run, now):
    return [{"ts": r.get("at") or now, "run": run, "route": f"modal-{r['pass']}",
             "problem": r["job"], "stage": "job", "kind": "client_job", "item": r["page"], "job": r["job"],
             "ok": r["status"] == "done", "status": r["status"], "error": r["error"], "wall_s": r["done_s"],
             "timings_s": r["stages_s"], "audio": r["audio"], "problems": r["problems"],
             "problem_audio": r["problem_audio"]}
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


def what_was_run(run):
    gap = run.get("gap_s")
    return (run.get("note") or "") + (f" [warm pages {gap:g} s apart]" if gap else "")


def saved_rows(files):
    rows, about, planned = {}, "", {}
    for name in files:
        run = json.loads(Path(name).read_text(encoding="utf-8"))
        about = about or what_was_run(run)
        for row in run["rows"]:
            rows[row["pass"], row["page"]] = row
        for which, pages in (run.get("planned") or {}).items():
            planned[which] = planned.get(which, []) + [page for page in pages if page not in planned.get(which, [])]
    return list(rows.values()), about, planned


def can_be_written(path):
    path = Path(path)
    if path.is_dir():
        raise IsADirectoryError(f"{path} is a folder")
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    part.write_text("", encoding="utf-8")
    part.unlink()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", help="the deployment to time")
    ap.add_argument("--pages", default=str(PAGES), help="folder of page images (default: heldout/pages)")
    ap.add_argument("--limit", type=int, help="only the first N pages")
    ap.add_argument("--pass", dest="passes", choices=["warm", "cold", "both"], default="both")
    ap.add_argument("--gap", type=float, default=0, help="seconds to wait before each warm page (default: none)")
    ap.add_argument("--no-again", action="store_true", help="do not time the cold pass's pages twice on the warm worker")
    ap.add_argument("--cold-pages", type=int, default=5)
    ap.add_argument("--cold-gap", type=float, default=COLD_GAP_S)
    ap.add_argument("--cold-like", metavar="FILE", default=str(BASELINE),
                    help="a saved run whose cold pages this run times too (default: heldout/timing/baseline.json)")
    ap.add_argument("--save", help="write every page's times to this JSON file; a run needs it")
    ap.add_argument("--overwrite", action="store_true", help="let --save replace a file that is already there")
    ap.add_argument("--answers", help="keep every job's answer as FOLDER/<pass>/jobs/<page>.json; with FOLDER = "
                    "work/metering/RUN/NAME, scripts/grade_readings.py --run RUN --pipeline-route NAME/warm grades them")
    ap.add_argument("--meter-run", metavar="RUN", help="also write work/metering/RUN/records.jsonl for "
                    "scripts/meter_report.py; RUN must be new")
    ap.add_argument("--note", default="", help="what was deployed (code version, GPU); kept in the saved file; "
                    "a run needs it")
    ap.add_argument("--show", nargs="+", metavar="FILE", help="print saved runs' table instead of running")
    ap.add_argument("--against", help="a saved file to print beside the numbers")
    a = ap.parse_args(argv)
    if bool(a.url) == bool(a.show):
        ap.error("give --url to run, or --show FILE to print a saved run")
    passes = {"both": ("warm", "again", "cold"), "warm": ("warm", "again"), "cold": ("cold",)}[a.passes]
    if a.no_again:
        passes = tuple(name for name in passes if name != "again")
    if a.url and not a.save:
        ap.error("a run needs --save FILE: every job is billed and only the file keeps what was measured")
    if a.url and not a.note.strip():
        ap.error('a run needs --note "what was deployed": the saved file holds no other trace of the code version')
    if a.url and Path(a.save).exists() and not a.overwrite:
        ap.error(f"{a.save} is already there: give another name, or --overwrite")
    if not 0 <= a.gap <= MAX_GAP_S:
        ap.error(f"--gap is from 0 to {MAX_GAP_S} s: the worker stops {WORKER_STAYS_UP_S} s after its last job, "
                 "and a page uploaded close to that starts cold")
    if a.url and "cold" in passes and not COLD_GAP_MIN_S <= a.cold_gap < math.inf:
        ap.error(f"--cold-gap is at least {COLD_GAP_MIN_S} s: the app has taken up to 367 s to have no container left")
    if a.limit is not None and a.limit < 1:
        ap.error("--limit is 1 or more")
    cold_pages_named = a.url and ("again" in passes or "cold" in passes)
    if cold_pages_named and not Path(a.cold_like).is_file():
        ap.error(f"--cold-like {a.cold_like} is not there: it names the pages to time cold and twice")
    if a.meter_run and meter_file(a.meter_run).exists():
        ap.error(f"{meter_file(a.meter_run)} is already there: give --meter-run a new name")
    against = json.loads(Path(a.against).read_text(encoding="utf-8")) if a.against else {}
    stopped = False
    if a.show:
        rows, about, planned = saved_rows(a.show)
    else:
        import requests
        like = json.loads(Path(a.cold_like).read_text(encoding="utf-8"))["rows"] if cold_pages_named else []
        to_time = plan(page_images(a.pages, a.limit), passes, a.cold_pages, like)
        jobs = ("warm" in to_time) + sum(len(pages) for pages in to_time.values())
        if METER_APP not in a.url and jobs > JOBS_AN_HOUR:
            ap.error(f"this run sends {jobs} jobs, and only the metering deployment ({METER_APP}) takes more "
                     f"than {JOBS_AN_HOUR} an hour from one address: --url does not name it")
        try:
            for path in [a.save] + ([meter_file(a.meter_run)] if a.meter_run else []):
                can_be_written(path)
            for name in to_time if a.answers else ():
                (Path(a.answers) / name / "jobs").mkdir(parents=True, exist_ok=True)
        except OSError as e:
            ap.error(f"nothing was sent, because a file the run writes cannot be written: {e}")
        planned = {name: [page.stem for page in pages] for name, pages in to_time.items()}
        run = {"made": datetime.now(timezone.utc).isoformat(timespec="seconds"), "url": a.url.rstrip("/"),
               "note": a.note, "poll_s": POLL_S, "gap_s": a.gap, "cold_gap_s": a.cold_gap, "planned": planned}
        about, rows = what_was_run(run), []

        def keep(so_far):
            rows[:] = so_far
            save(a.save, {**run, "rows": rows})
            if a.meter_run:
                save(meter_file(a.meter_run), meter_records(rows, a.meter_run, time.time()), lines=True)

        def say(text):
            print(text, file=sys.stderr, flush=True)
        for name, pages in planned.items():
            say(f"{name}: {len(pages)} page(s)" + (": " + ", ".join(pages) if name != "warm" else ""))
        try:
            run_passes(requests.Session(), run["url"], to_time, a.cold_gap, a.answers, gap=a.gap, keep=keep)
            if a.meter_run:
                say(f"waiting {METER_TAIL_S} s for the last worker to stop: its idle time is part of the cost ...")
                time.sleep(METER_TAIL_S)
        except (KeyboardInterrupt, Stopped) as e:
            stopped = True
            say(f"stopped{': ' + str(e) if str(e) else ' by hand'}: {len(rows)} page(s) were timed"
                + (f" and are in {a.save}" if rows else "")
                + (". The last worker's idle time may be missing from the cost records" if a.meter_run else ""))
        finally:
            say(f"over. The metering app has no job limit: modal app stop {METER_APP}")
    if a.show and a.meter_run:
        save(meter_file(a.meter_run), meter_records(rows, a.meter_run, time.time()), lines=True)
    print(render(rows, against.get("rows"), about, what_was_run(against), planned))
    return 1 if stopped or not_timed(rows, planned) or any(
        went_wrong([r for r in rows if r["pass"] in names], cold=names == ("cold",))
        for names in (WARM_PASSES, ("cold",))) else 0


if __name__ == "__main__":
    sys.exit(main())
