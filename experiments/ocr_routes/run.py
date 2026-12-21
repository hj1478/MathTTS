#!/usr/bin/env python3
import argparse
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from experiments.ocr_routes.routes import APP, ROUTES, SCALEDOWN_S, chosen
from pipeline import meter
from scripts import page_timing

ROOT = Path(__file__).resolve().parent.parent.parent
PAGES = ROOT / "heldout" / "pages"
PRIMER = ROOT / "fixtures" / "question_1.png"
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
COLD_PAGES = 5
GONE_AFTER_S = SCALEDOWN_S + 25
STILL_UP_S = 10
GONE_LIMIT_S = 600
KEPT = ("ok", "error", "seconds", "cpu_s", "timings_s", "first_on_container", "container", "load_s",
        "usage", "load_usage")
ABOUT = ("Read page images through the OCR routes of the experiment app (experiments/ocr_routes/app.py, "
         "deployed first) and save, per route, the answers the judge reads and the seconds each page took. "
         "A page a route could not read is saved as nothing read, so the judge counts it against the route. "
         "warm: one page that is not recorded, then every page back to back. cold: the pages that "
         "scripts/page_timing.py times cold, the same for every route, each sent after the route's container "
         "has stopped; a page the route has no warm page for is not sent. Every page is billed: Modal "
         "seconds, and vendor tokens on the hosted routes. No audio is made. Ctrl-C stops a run after the page "
         "each route already has. Exit status 1 if a route could not be read at all, or the run was stopped.")


class RouteNotRead(Exception):
    pass


def page_images(folder, limit=None):
    found = sorted(p for p in Path(folder).rglob("*") if p.suffix.lower() in IMAGE_SUFFIXES)
    if not found:
        sys.exit(f"no page images in {folder} (the held-out pages are not in git: heldout/SOURCES.md)")
    return found[:limit] if limit else found


def billable_chars(stages):
    spoken = [p["speech"] for p in stages.get("problems") or []] or [stages.get("speech") or {}]
    return sum(meter.azure_billable_chars(s["ssml"], True) for s in spoken
               if s.get("strict_ok") and s.get("ssml"))


def read_page(call, image, name, clock=time.monotonic):
    started = clock()
    try:
        answer = call(image.read_bytes(), image.name)
    except Exception as e:
        return {"pass": name, "page": image.stem, "ok": False, "wall_s": round(clock() - started, 2),
                "error": f"{type(e).__name__}: {e}"[:500]}, None
    row = {"pass": name, "page": image.stem, "wall_s": round(clock() - started, 2),
           **{key: answer.get(key) for key in KEPT}}
    stages = answer.get("stages")
    if stages:
        row["problems"] = len(stages.get("problems") or []) or 1
        row["azure_chars"] = billable_chars(stages)
    return row, stages


def cold_choice(images, like, count):
    images = list(images)
    picked = page_timing.cold_choice(images, like, count) or page_timing.spread(images, count)
    return picked[:max(count, 0)]


def say_it(text):
    print(text, file=sys.stderr, flush=True)


def wait_for_no_container(containers, sleep, stopped, say):
    waited = GONE_AFTER_S
    sleep(GONE_AFTER_S)
    while not stopped() and containers() != 0:
        if waited >= GONE_LIMIT_S:
            say(f"  still has a container after {waited} s: the page is sent, and is a cold start only if it "
                "starts a new one")
            return
        sleep(STILL_UP_S)
        waited += STILL_UP_S


def read_route(call, images, passes, cold_pages, out_dir, like=(), sleep=time.sleep, clock=time.monotonic,
               say=say_it, stopped=lambda: False, containers=lambda: 0):
    out_dir = Path(out_dir)
    (out_dir / "jobs").mkdir(parents=True, exist_ok=True)
    timing = out_dir / "timing.json"
    judged = out_dir.parent / f"judge-{out_dir.name}"
    if "warm" in passes and judged.exists():
        say(f"  {judged} holds the judge's verdicts on an earlier read: delete it before grading this one")
    earlier = json.loads(timing.read_text(encoding="utf-8")) if timing.exists() else []
    rows = [] if "warm" in passes else [r for r in earlier if r["pass"] != "cold"]

    def keep(row):
        rows.append(row)
        timing.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
        note = "" if row["ok"] else f"  FAILED: {row['error']}"
        say(f"  {row['pass']} {row['page']}  {row['wall_s']} s{note}")

    if "warm" in passes and not stopped():
        primer, _ = read_page(call, PRIMER, "primer", clock)
        if not primer["ok"]:
            raise RouteNotRead(f"the first page did not come back: {primer['error']}")
        say(f"  first page (not recorded) {primer['wall_s']} s, container load {primer.get('load_s')}")
        for n, image in enumerate(images):
            if stopped():
                return rows
            row, stages = read_page(call, image, "warm", clock)
            if not n:
                for answer in (out_dir / "jobs").glob("*.json"):
                    answer.unlink()
                (out_dir / "asked.json").write_text(json.dumps([page.stem for page in images]), encoding="utf-8")
                if "cold" not in passes and any(r["pass"] == "cold" for r in earlier):
                    say("  the cold pages of the earlier read went with it: read them again with --pass cold")
            (out_dir / "jobs" / f"{image.stem}.json").write_text(
                json.dumps({"stages": stages or {}}, ensure_ascii=False, indent=1), encoding="utf-8")
            keep(row)
    if "cold" in passes:
        timed = {r["page"] for r in rows if r["ok"]}
        picked = cold_choice(images, like, cold_pages)
        untimed = [image.stem for image in picked if image.stem not in timed]
        if untimed:
            say(f"  not sent cold, no warm page saved to compare them with: {', '.join(untimed)}")
        for image in (image for image in picked if image.stem in timed):
            if stopped():
                return rows
            say("  waiting for the container to stop ...")
            wait_for_no_container(containers, sleep, stopped, say)
            if stopped():
                return rows
            row, _ = read_page(call, image, "cold", clock)
            keep(row)
    if "warm" not in passes and not any(r["pass"] == "cold" for r in rows):
        return earlier
    return rows


def remote_call(route):
    import modal
    worker = modal.Cls.from_name(APP, ROUTES[route]["cls"])()
    return lambda image_bytes, file_name: worker.page.remote(image_bytes, file_name)


def remote_containers(route):
    import modal
    page = modal.Cls.from_name(APP, ROUTES[route]["cls"])().page

    def count():
        try:
            return page.get_current_stats().num_total_runners
        except Exception:
            return None
    return count


def main():
    ap = argparse.ArgumentParser(description=ABOUT)
    ap.add_argument("--run", required=True, help="results go to work/metering/RUN/ROUTE/")
    ap.add_argument("--routes", default="", help=f"comma-separated; there are: {', '.join(ROUTES)}")
    ap.add_argument("--pages", default=str(PAGES), help="folder of page images (default: heldout/pages)")
    ap.add_argument("--limit", type=int, help="only the first N pages")
    ap.add_argument("--pass", dest="passes", choices=["warm", "cold", "both"], default="both")
    ap.add_argument("--cold-pages", type=int, default=COLD_PAGES)
    ap.add_argument("--cold-like", metavar="FILE", default=str(page_timing.BASELINE),
                    help="a run saved by scripts/page_timing.py whose cold pages are read cold here too "
                         "(default: heldout/timing/baseline.json)")
    ap.add_argument("--at-once", type=int, default=1, help="routes read at the same time (default 1)")
    a = ap.parse_args()
    routes = chosen(a.routes)
    images = page_images(a.pages, a.limit)
    passes = ("warm", "cold") if a.passes == "both" else (a.passes,)
    like = json.loads(Path(a.cold_like).read_text(encoding="utf-8"))["rows"] if Path(a.cold_like).exists() else []

    stop, begun = threading.Event(), []

    def one(route):
        if stop.is_set():
            return None
        begun.append(route)
        say_it(f"{route}: {len(images)} page(s), {' then '.join(passes)}")
        try:
            return read_route(remote_call(route), images, passes, a.cold_pages,
                              ROOT / "work" / "metering" / a.run / route, like, sleep=stop.wait,
                              say=lambda text: say_it(f"{route}:{text}"), stopped=stop.is_set,
                              containers=lambda: remote_containers(route)())
        except RouteNotRead as why:
            say_it(f"{route}: {why}")
            return None

    unread = []
    pool = ThreadPoolExecutor(max(a.at_once, 1))
    reads = [(route, pool.submit(one, route)) for route in routes]
    try:
        for route, read in reads:
            rows = read.result()
            if rows is None:
                unread.append(route)
                continue
            bad = sum(1 for r in rows if not r["ok"])
            print(f"{route}: {len(rows)} page(s) on file, {bad} failed")
    except KeyboardInterrupt:
        stop.set()
        say_it("stopping: no further page is sent; waiting for the page a route already has")
        pool.shutdown()
        never = [route for route in routes if route not in begun]
        sys.exit(f"stopped by hand{'; never started: ' + ', '.join(never) if never else ''}. The pages read so far "
                 f"are saved. The containers stop by themselves; to stop them at once: modal app stop {APP}")
    pool.shutdown()
    if unread:
        sys.exit(f"not read: {', '.join(unread)}")


if __name__ == "__main__":
    main()
