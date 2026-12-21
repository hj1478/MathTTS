#!/usr/bin/env python3
import argparse
import json
import math
from pathlib import Path

from experiments.ocr_routes.routes import PRODUCTION_SCALEDOWN_S, ROUTES, chosen
from experiments.ocr_routes.run import billable_chars
from scripts import grade_readings
from scripts.page_timing import MANY_PROBLEMS, STAGES

ROOT = Path(__file__).resolve().parent.parent.parent
BASELINE = ROOT / "heldout" / "timing" / "baseline.json"
BASELINE_ANSWERS = ROOT / "heldout" / "results" / "paddle380_6e8045b" / "pipeline"
PRICES = ROOT / "scripts" / "meter_prices.json"
LOOPED_TTS_S = 60
BEYOND_THE_LINE = 1.5
IDLE_CORES = 0.125
ASSUMED_CORES = 1.0
FIXED_READINGS = "haiku"
ABOUT = ("One table from the pages read by experiments/ocr_routes/run.py: OCR seconds, estimated seconds "
         "until the page is done, what a cold start adds, cost per page and the judge's count, one row per route.")
NOTES = """\
- pages read: warm pages that came back, of the pages any route in the table was asked to read. The OCR, done
  and $ per page columns of every row are over the pages that all the routes in the table read, so that the rows
  compare; a page one of them did not read is named under the table. Leave a route out with --routes to compare
  the others on more pages. A route that was sent fewer pages than another, or whose read was cut short, is
  named there too: its row is over the pages it has, and it does not cut the others down as long as some route
  in the table was sent every page.
- OCR s: the worker's own seconds for stage 1, warm. Exam pages are the pages with 9 or more problems in the baseline.
- done s (est.): not measured. This route's OCR and speech seconds, plus the baseline's median seconds outside OCR,
  speech and Azure for that kind of page, plus Azure seconds from a straight line fitted to the baseline pages
  (seconds against billable characters, the looped page left out) at this route's billable characters. The
  line is the baseline run's own, so it carries however many problems that run sent to Azure at once: 3 before
  the change to 12, 12 after it. No estimate is made for a page with more than 1.5 times the characters the
  line was fitted to, or for a page the baseline does not have: "(1 not est.)" counts them.
- cold start adds s: a page sent to a route with no container, minus the same page on the warm container, both
  without audio. load is the part the worker spent loading models, starting its server and making its first OCR
  call. Every route is picked the same pages cold, and a page it has no warm page saved for is not sent; one
  that has a cold start for fewer of them than another is named under the table. Pages that found a warm
  container are not counted. A container restored from a memory snapshot cannot time its own restore: for it,
  load is every second the cold start added. A cold start that loaded in full and made the snapshot is named
  under the table and left out, unless the route has no restored one.
- $ per page, warm: an estimate from list prices (scripts/meter_prices.json). The page's seconds on the route's
  hardware, the seconds it would wait there for Azure, Azure at the billable characters of the SSML it produced,
  and vendor tokens. No audio was made in these runs.
- cold start adds $: the load seconds, the 90 s a production worker idles before it stops, and the vendor tokens of
  the first OCR call.
- correct: the judge's count for this route (scripts/grade_readings.py), over every page sent; blank until it
  has been graded, and when the count is not of the readings now saved for the route (the reason is under the
  table). A page the route did not read is judged as nothing read, so its problems count against it. A count
  over fewer pages than the table has says how many.
  anchor: the same judge run's count for the saved haiku readings, which never change. In the judge runs so far it
  was 115 to 120 of 140, so two rows 5 or less apart are not told apart by the judge.
- failed: warm pages that came back with an error / blocks the vendor did not read / blocks cut off at the token
  limit. Blocks are counted on the hosted routes only."""


def median(values):
    v = sorted(values)
    return v[math.ceil(len(v) / 2) - 1]


def azure_line(baseline_rows, baseline_chars):
    points = [(baseline_chars[r["page"]], r["stages_s"]["tts"]) for r in baseline_rows
              if r["page"] in baseline_chars and (r.get("stages_s") or {}).get("tts") is not None
              and r["stages_s"]["tts"] <= LOOPED_TTS_S]
    n = len(points)
    if n < 2:
        return (lambda chars: 0.0), 0
    mean_x, mean_y = sum(x for x, _ in points) / n, sum(y for _, y in points) / n
    spread = sum((x - mean_x) ** 2 for x, _ in points)
    slope = sum((x - mean_x) * (y - mean_y) for x, y in points) / spread if spread else 0.0
    return (lambda chars: max(mean_y + slope * (chars - mean_x), 0.0) if chars else 0.0), max(x for x, _ in points)


def rest_of_a_page(baseline_rows, exam):
    rest = {True: [], False: []}
    for r in baseline_rows:
        stages = r.get("stages_s") or {}
        if r.get("done_s") is not None and all(stages.get(s) is not None for s in STAGES):
            rest[r["page"] in exam].append(r["done_s"] - sum(stages[s] for s in STAGES))
    return {kind: median(seconds) if seconds else None for kind, seconds in rest.items()}


def estimated_done(row, rest, azure_s):
    mine = row["timings_s"]
    return rest + mine["ocr"] + mine.get("speech", 0) + azure_s(row.get("azure_chars") or 0)


def per_second(spec, prices, cores):
    modal = prices["modal"]
    gpu = modal["gpu_per_second"][spec["gpu"]] if spec.get("gpu") else 0.0
    return (gpu + spec["memory_gib"] * modal["memory_per_gib_second"]
            + max(cores, spec.get("cores") or IDLE_CORES) * modal["cpu_per_core_second"])


def tokens_cost(usage, spec, prices):
    if not usage or not spec.get("vendor"):
        return 0.0
    price = prices[spec["vendor"]][spec["model"]]
    return (usage["input_tokens"] * price["input_per_1m_tokens"]
            + usage["output_tokens"] * price["output_per_1m_tokens"]) / 1e6


def page_cost(row, spec, prices, azure_s=lambda chars: 0.0):
    seconds = row["seconds"]
    cores = row["cpu_s"] / seconds if row.get("cpu_s") and seconds else ASSUMED_CORES
    chars = row.get("azure_chars") or 0
    return (seconds * per_second(spec, prices, cores)
            + azure_s(chars) * per_second(spec, prices, IDLE_CORES)
            + chars * prices["azure_tts"]["neural_per_1m_billable_chars"] / 1e6
            + tokens_cost(row.get("usage"), spec, prices))


def made_its_snapshot(row):
    made_in = (row.get("load_s") or {}).get("snapshot_made_in")
    return made_in is not None and made_in == row.get("container")


def load_seconds(row, warm):
    load = row.get("load_s") or {}
    return max(row["wall_s"] - warm["wall_s"], 0.0) if "snapshot_made_at" in load else load.get("total", 0)


def cold_start_cost(row, spec, prices, load_s):
    return (load_s * per_second(spec, prices, ASSUMED_CORES)
            + PRODUCTION_SCALEDOWN_S * per_second(spec, prices, IDLE_CORES)
            + tokens_cost(row.get("load_usage"), spec, prices))


def sent_pages(rows):
    return {r["page"] for r in rows if r["pass"] == "warm"}


def asked_of(rows, asked):
    return sent_pages(rows) if asked is None else set(asked)


def judged(run, route):
    folder = grade_readings.meter_run.run_dir(run) / f"judge-{route}"
    summary = folder / "summary.json"
    verdicts = sorted(p for p in folder.glob("*.json") if p.name != "summary.json")
    if not summary.exists() and not verdicts:
        return None, None
    graded = {v.stem: json.loads(v.read_text(encoding="utf-8")) for v in verdicts}
    unmarked = [page for page, verdict in graded.items() if "readings" not in verdict]
    if unmarked:
        return None, (f"judge-{route} holds verdicts that do not say which readings they graded "
                      f"({len(unmarked)} page(s): graded before grade_readings.py saved them). "
                      "Delete that folder and grade again")
    other = [page for page, verdict in graded.items()
             if verdict["readings"] != grade_readings.readings(run, page, route)["pipeline"]]
    if other:
        return None, (f"judge-{route} holds verdicts on other readings than the ones saved for the route "
                      f"({len(other)} page(s): graded before the route was read again, or without "
                      f"--pipeline-route {route}). Delete that folder and grade again")
    if not summary.exists():
        return None, f"judge-{route} has verdicts but no summary.json: run report"
    counted, made = json.loads(summary.read_text(encoding="utf-8")), summary.stat().st_mtime_ns
    if counted.get("pages") != len(verdicts) or any(v.stat().st_mtime_ns > made for v in verdicts):
        return None, f"judge-{route}/summary.json was not made from the verdicts now in that folder: run report again"
    return counted, None


def read_by_all(runs):
    read = [{r["page"] for r in rows if r["pass"] == "warm" and r.get("ok")} for rows in runs]
    read = [pages for pages in read if pages]
    return set.intersection(*read) if read else set()


def summarize(route, rows, baseline_rows, baseline_chars, prices, judged, only=None, asked=None, wanted=None):
    spec = ROUTES[route]
    in_baseline = {r["page"] for r in baseline_rows}
    exam = {r["page"] for r in baseline_rows if (r.get("problems") or 0) >= MANY_PROBLEMS}
    azure_s, fitted_up_to = azure_line(baseline_rows, baseline_chars)
    rest = rest_of_a_page(baseline_rows, exam)
    sent = [r for r in rows if r["pass"] == "warm"]
    meant = asked_of(rows, asked)
    wanted = meant if wanted is None else set(wanted)
    read = {r["page"]: r for r in sent if r.get("ok")}
    warm = {page: r for page, r in read.items() if only is None or page in only}
    started = [r for r in rows if r["pass"] == "cold" and r.get("ok") and r.get("first_on_container")
               and r["page"] in read]
    made = [r for r in started if made_its_snapshot(r)]
    cold = [r for r in started if not made_its_snapshot(r)] or started
    loads = [load_seconds(r, read[r["page"]]) for r in cold]
    exam_warm = [r for r in warm.values() if r["page"] in exam]
    beyond = {page for page, r in warm.items() if (r.get("azure_chars") or 0) > BEYOND_THE_LINE * fitted_up_to}
    done = {page: estimated_done(r, rest[page in exam], azure_s) for page, r in warm.items()
            if page in in_baseline and rest[page in exam] is not None and page not in beyond}
    exam_done = [done[r["page"]] for r in exam_warm if r["page"] in done]
    hosted = spec["kind"] == "hosted"
    usage = [r.get("usage") or {} for r in sent]
    return {
        "route": route,
        "pages": len(read),
        "sent": len(sent),
        "asked": len(meant),
        "as_asked": sent_pages(rows) == meant,
        "wanted": len(wanted),
        "not_sent": sorted(wanted - meant),
        "compared": len(warm),
        "left_out": sorted(set(read) - set(warm)),
        "ocr_median_exam": median([r["timings_s"]["ocr"] for r in exam_warm]) if exam_warm else None,
        "ocr_worst": max((r["timings_s"]["ocr"] for r in warm.values()), default=None),
        "done_median_exam": median(exam_done) if exam_done else None,
        "done_worst": max(done.values(), default=None),
        "exam_not_estimated": len(exam_warm) - len(exam_done),
        "not_estimated": len(warm) - len(done),
        "cold_pages": len(cold),
        "cold_read": sorted({r["page"] for r in cold}),
        "cold_adds_s": median([r["wall_s"] - read[r["page"]]["wall_s"] for r in cold]) if cold else None,
        "cold_load_s": median(loads) if cold else None,
        "made_snapshot": [r["wall_s"] - read[r["page"]]["wall_s"] for r in made],
        "restored": len(started) - len(made),
        "warm_cost": (sum(page_cost(r, spec, prices, azure_s) for r in warm.values()) / len(warm)
                      if warm else None),
        "cold_adds_cost": (sum(cold_start_cost(r, spec, prices, load) for r, load in zip(cold, loads)) / len(cold)
                           if cold else None),
        "correct": judged and judged["counts"]["pipeline"].get("correct", 0),
        "problems": judged and judged["problems"],
        "judged_pages": judged and judged.get("pages"),
        "anchor": judged and (judged["counts"].get(FIXED_READINGS) or {}).get("correct"),
        "failed_pages": len(sent) - len(read),
        "failed_blocks": sum(u.get("failed") or 0 for u in usage) if hosted else None,
        "cut_short": sum(u.get("cut_short") or 0 for u in usage) if hosted else None,
        "not_read": [(r["pass"], r["page"], r.get("error")) for r in rows if not r.get("ok")],
        "beyond_the_line": sorted(beyond),
    }


def cell(value, digits=1, money=False):
    if value is None:
        return ""
    return f"${value:.4f}" if money else f"{value:.{digits}f}"


def count(value):
    return "n/a" if value is None else str(value)


def estimate(value, without):
    return " ".join(part for part in (cell(value), f"({without} not est.)" if without else "") if part)


def render(summaries):
    head = ["route", "pages read", "OCR s, median exam page", "OCR s, worst page",
            "done s (est.), median exam page", "done s (est.), worst page", "cold start adds s (load), pages",
            "$ per page, warm", "cold start adds $", "correct", "anchor", "failed pages / blocks / cut off"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for s in summaries:
        cold = (f"{cell(s['cold_adds_s'])} ({cell(s['cold_load_s'])}), {s['cold_pages']}"
                if s["cold_adds_s"] is not None else "")
        correct = f"{s['correct']} of {s['problems']}" if s["problems"] else ""
        if correct and s["judged_pages"] not in (None, s["wanted"]):
            correct += f", {s['judged_pages']} pages"
        lines.append("| " + " | ".join([
            s["route"], f"{s['pages']} of {s['wanted']}", cell(s["ocr_median_exam"]), cell(s["ocr_worst"]),
            estimate(s["done_median_exam"], s["exam_not_estimated"]), estimate(s["done_worst"], s["not_estimated"]),
            cold, cell(s["warm_cost"], money=True),
            cell(s["cold_adds_cost"], money=True), correct, "" if s["anchor"] is None else str(s["anchor"]),
            f"{s['failed_pages']} / {count(s['failed_blocks'])} / {count(s['cut_short'])}"]) + " |")
    return "\n".join(lines)


def under_the_table(summaries, never_read=(), no_count=()):
    lines = [f"- {s['route']} did not read {page} ({name}): {error}"
             for s in summaries for name, page, error in s["not_read"]]
    whole = any(s["as_asked"] and not s["not_sent"] and s["pages"] for s in summaries)

    def alone(s):
        return (". Its row is over the pages it has, and the other rows are not cut down to them"
                if whole and not s["left_out"] else "")

    lines += [f"- {s['route']} has {s['sent']} page(s) saved and its last read was asked for {s['asked']}: the read "
              f"was cut short{alone(s)}" for s in summaries if not s["as_asked"]]
    lines += [f"- {s['route']} was not sent {', '.join(s['not_sent'])}, which another route in the table was "
              f"asked to read{alone(s)}" for s in summaries if s["not_sent"]]
    any_cold = set().union(*(s["cold_read"] for s in summaries))
    lines += [f"- {s['route']} has no cold start for {', '.join(sorted(any_cold - set(s['cold_read'])))}, which "
              "another route in the table has: the cold start columns are not over the same pages"
              for s in summaries if any_cold - set(s["cold_read"])]
    lines += [f"- {s['route']}: {len(s['made_snapshot'])} cold start(s) loaded in full and made the snapshot, adding "
              f"{', '.join(f'{adds:.1f}' for adds in s['made_snapshot'])} s: "
              + ("left out of the cold start columns, which are of restored containers" if s["restored"]
                 else "no container was restored, so the cold start columns are of these")
              for s in summaries if s["made_snapshot"]]
    lines += [f"- {route}: no count is shown, because {why}" for route, why in no_count]
    lines += [f"- {s['route']}: no done s (est.) for {', '.join(s['beyond_the_line'])}: "
              "more Azure characters than the line was fitted to" for s in summaries if s["beyond_the_line"]]
    left_out = sorted({page for s in summaries for page in s["left_out"]})
    if left_out:
        lines.append(f"- the OCR, done and $ per page columns are over the {max(s['compared'] for s in summaries)} "
                     f"page(s) every route above read; left out of them: {', '.join(left_out)}")
    if never_read:
        lines.append(f"- no page read yet: {', '.join(never_read)}")
    return "\n".join(lines)


def baseline_billable_chars(folder):
    return {p.stem: billable_chars(json.loads(p.read_text(encoding="utf-8"))["stages"])
            for p in sorted(Path(folder).glob("*.json"))}


def warm_pages(rows):
    return [r for r in rows if r.get("pass", "warm") == "warm" and r.get("status", "done") == "done"]


def main():
    ap = argparse.ArgumentParser(description=ABOUT)
    ap.add_argument("--run", required=True, help="reads work/metering/RUN/ROUTE/timing.json")
    ap.add_argument("--routes", default="", help=f"comma-separated; there are: {', '.join(ROUTES)}")
    ap.add_argument("--baseline", default=str(BASELINE))
    ap.add_argument("--baseline-answers", default=str(BASELINE_ANSWERS))
    a = ap.parse_args()
    run = grade_readings.meter_run.run_dir(a.run)
    prices = json.loads(PRICES.read_text(encoding="utf-8"))
    baseline_rows = warm_pages(json.loads(Path(a.baseline).read_text(encoding="utf-8"))["rows"])
    baseline_chars = baseline_billable_chars(a.baseline_answers)
    runs, asked, never_read = {}, {}, []
    for route in chosen(a.routes):
        timing, listed = run / route / "timing.json", run / route / "asked.json"
        if timing.exists():
            runs[route] = json.loads(timing.read_text(encoding="utf-8"))
            asked[route] = json.loads(listed.read_text(encoding="utf-8")) if listed.exists() else None
        else:
            never_read.append(route)
    if not runs:
        raise SystemExit(f"no route has been read yet in {run}")
    wanted = set().union(*(asked_of(rows, asked[route]) for route, rows in runs.items()))
    everyone = read_by_all([rows for rows in runs.values() if sent_pages(rows) == wanted and read_by_all([rows])]
                           or runs.values())
    summaries, no_count = [], []
    for route, rows in runs.items():
        counted, why_not = judged(a.run, route)
        if why_not:
            no_count.append((route, why_not))
        summaries.append(summarize(route, rows, baseline_rows, baseline_chars, prices, counted,
                                   only=everyone, asked=asked[route], wanted=wanted))
    print(render(summaries))
    print()
    under = under_the_table(summaries, never_read, no_count)
    if under:
        print(under)
        print()
    print(NOTES)


if __name__ == "__main__":
    main()
