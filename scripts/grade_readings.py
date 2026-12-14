#!/usr/bin/env python3
"""Grade three routes' readings of the same pages against the page image, blind.

    venv/bin/python scripts/grade_readings.py grade  --run modal2 [--limit 3] [--judge claude-fable-5-2]
    venv/bin/python scripts/grade_readings.py report --run modal2

Routes graded (plain reading text, the words a listener hears):
  pipeline   work/metering/<run>/modal-warm/jobs/<page>.json   (scripts/meter_modal.py)
  haiku      work/metering/modal1/direct-claude-haiku-5-5/text/<page>.json
  opus       work/metering/modal1/direct-claude-opus-5-5/text/<page>.json

One judge call per page: the page image and the three readings under the
labels A, B, C. Which route is which letter is shuffled per page (seeded by the
page name) and the judge is never told. The judge lists the numbered problems
it sees on the page and gives each route one verdict per problem.

The judge is a model, not a person, and it reads the same image the routes
read, so it can share a misreading with them. Its verdicts are a screen: every
verdict that is not "correct" is written to grading/flags.csv to be checked by
eye against the page.

Writes work/metering/<run>/grading/<page>.json, grading/judge.jsonl (one record
per call, tokens from the API) and, on report, grading/flags.csv.
"""
import argparse
import base64
import csv
import json
import os
import random
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from pipeline.azure_tts import load_dotenv  # noqa: E402

import meter_run  # noqa: E402

PRICES = json.loads((ROOT / "scripts" / "meter_prices.json").read_text(encoding="utf-8"))
ROUTES = ("pipeline", "haiku", "opus")
VERDICTS = ("correct", "wrong", "ambiguous", "missing", "extra")

SYSTEM = (
    "You grade spoken readings of Korean school math worksheets. A listener who cannot see the "
    "page hears a reading and must be able to work the problem from it.\n\n"
    "You get one page image and three readings of it, from systems A, B and C. Each reading is a "
    "list of strings, roughly one per problem, of the Korean words that would be spoken.\n\n"
    "First find every numbered problem on the page yourself, from the image. Headers, cover text, "
    "exam instructions, name fields and page numbers are not problems: ignore them, and ignore "
    "whether a system read them. If the page has no numbered problem, return an empty list.\n\n"
    "Then, for each problem and each system, give ONE verdict:\n"
    "- correct: the listener gets the problem's text, every expression and every answer choice, "
    "with nothing that changes the mathematics.\n"
    "- wrong: something heard differs from the page in a way that changes the problem: a wrong "
    "number, sign, operator, exponent, index, variable, bracket, word, or answer choice.\n"
    "- ambiguous: the words match the page but a listener could not tell which expression is "
    "meant, because where a fraction, root, exponent or bracket begins or ends is not said, and "
    "more than one reasonable reading gives different mathematics.\n"
    "- missing: the problem, or a part needed to work it (an expression, a condition, the answer "
    "choices, a table's values), is not read at all.\n"
    "- extra: the reading adds what is not on the page: a solution, an answer, a hint, commentary, "
    "invented content.\n"
    "If more than one applies, pick the one that would hurt the listener most.\n\n"
    "Do not mark down for style: digits read as native or Sino-Korean numerals, 'x 제곱' against "
    "'x의 제곱', letters read as 엑스 or as the letter, 플러스 against 더하기, casual against formal "
    "phrasing, or how a reading is split into strings. A figure, graph or diagram cannot be read "
    "aloud: do not mark a system down for not describing one, only for getting the text and "
    "mathematics around it wrong. Judge each system on its own; do not let one system's reading "
    "decide what the page says. Read small print on the page carefully before calling anything "
    "wrong, and when the page itself is illegible at that spot, say so in the note and give "
    "'correct'.\n\n"
    "For every verdict other than correct, write a note of one short sentence: what the page has "
    "and what was heard. For correct, the note is an empty string.")

SCHEMA = {
    "type": "object",
    "properties": {"problems": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "number": {"type": "string"},
            "has_figure": {"type": "boolean"},
            "grades": {"type": "array", "items": {
                "type": "object",
                "properties": {"system": {"type": "string", "enum": ["A", "B", "C"]},
                               "verdict": {"type": "string", "enum": list(VERDICTS)},
                               "note": {"type": "string"}},
                "required": ["system", "verdict", "note"], "additionalProperties": False}}},
        "required": ["number", "has_figure", "grades"], "additionalProperties": False}}},
    "required": ["problems"], "additionalProperties": False}


def grading_dir(a):
    return meter_run.run_dir(a.run) / a.grading


def readings(run, stem, pipeline_route="modal-warm"):
    """{route: [str, ...]} for one page, or None for a route with nothing to grade."""
    out = {}
    job = meter_run.run_dir(run) / pipeline_route / "jobs" / f"{stem}.json"
    out["pipeline"] = None
    if job.exists():
        stages = json.loads(job.read_text(encoding="utf-8")).get("stages") or {}
        # A problem (or page) whose speech failed --strict gets no audio from the
        # service, so the listener hears nothing of it: it is shown as not read.
        def heard(speech, label=""):
            speech = speech or {}
            text = (speech.get("text") or "").strip()
            if not text or speech.get("strict_ok") is False:
                return f"({label + ': ' if label else ''}nothing is read aloud for this one)"
            return text
        probs = [heard(p.get("speech"), str(p.get("label") or "")) for p in stages.get("problems") or []]
        out["pipeline"] = probs or [heard(stages.get("speech"))]
    for route, model in (("haiku", "claude-haiku-5-5"), ("opus", "claude-opus-5-5")):
        p = ROOT / "work" / "metering" / "modal1" / f"direct-{model}" / "text" / f"{stem}.json"
        out[route] = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    return out


def labels(stem):
    order = list(ROUTES)
    random.Random(stem).shuffle(order)
    return dict(zip("ABC", order))


def grade(a):
    import anthropic
    load_dotenv()
    key = os.environ.get("CLAUDE_API_KEY") or os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        sys.exit("no CLAUDE_API_KEY or ANTHROPIC_API_KEY in .env or the environment")
    client = anthropic.Anthropic(api_key=key)
    out_dir = grading_dir(a)
    out_dir.mkdir(parents=True, exist_ok=True)
    todo = meter_run.direct_pages(a.run)
    if a.limit:
        todo = todo[:a.limit]
    print(f"[grade] run {a.run}  judge {a.judge}  {len(todo)} page(s)")
    for i, image in enumerate(todo, 1):
        dest = out_dir / f"{image.stem}.json"
        if dest.exists():
            print(f"  {i:>2}/{len(todo)} {image.name}  already graded", flush=True)
            continue
        got = readings(a.run, image.stem, a.pipeline_route)
        if got["pipeline"] is None:   # the pipeline's pass has not reached this page: nothing to compare
            print(f"  {i:>2}/{len(todo)} {image.name}  skipped: no pipeline job saved", flush=True)
            continue
        key_map = labels(image.stem)
        parts = []
        for letter, route in key_map.items():
            body = got[route]
            parts.append(f"System {letter}:\n" + (json.dumps(body, ensure_ascii=False, indent=1)
                                                  if body else "(this system returned nothing for the page)"))
        mime = "image/png" if image.suffix.lower() == ".png" else "image/jpeg"
        data = base64.standard_b64encode(image.read_bytes()).decode("utf-8")
        rec = {"ts": round(time.time(), 3), "run": a.run, "page": image.stem, "kind": "judge",
               "model": a.judge, "ok": False}
        t0 = time.monotonic()
        result = None
        try:
            with client.messages.stream(
                    model=a.judge, max_tokens=32000, system=SYSTEM,
                    output_config={"effort": a.effort,
                                   "format": {"type": "json_schema", "schema": SCHEMA}},
                    messages=[{"role": "user", "content": [
                        {"type": "image", "source": {"type": "base64", "media_type": mime, "data": data}},
                        {"type": "text", "text": "\n\n".join(parts)}]}]) as stream:
                r = stream.get_final_message()
            del data
            rec.update(model_served=r.model, stop_reason=r.stop_reason,
                       input_tokens=r.usage.input_tokens, output_tokens=r.usage.output_tokens)
            if r.stop_reason == "end_turn":
                text = next((b.text for b in r.content if b.type == "text"), "")
                result = json.loads(text)
                rec["ok"] = True
            else:
                rec["error"] = f"stop_reason {r.stop_reason}"
        except anthropic.AuthenticationError as e:
            sys.exit(f"the Claude key was rejected: {e.message}")
        except anthropic.RateLimitError as e:
            rec["error"] = f"rate limited after retries: {e.message}"[:300]
        except anthropic.APIStatusError as e:
            rec["error"] = f"HTTP {e.status_code}: {e.message}"[:300]
        except anthropic.APIConnectionError as e:
            rec["error"] = f"connection: {e}"[:300]
        except ValueError as e:
            rec["error"] = f"answer was not the JSON asked for: {e}"[:300]
        rec["wall_s"] = round(time.monotonic() - t0, 3)
        with open(out_dir / "judge.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        if rec["ok"]:
            dest.write_text(json.dumps({"page": image.stem, "labels": key_map, "judge": a.judge,
                                        "returned": {r_: bool(got[r_]) for r_ in ROUTES},
                                        "problems": result["problems"]},
                                       ensure_ascii=False, indent=1), encoding="utf-8")
            note = (f"{len(result['problems'])} problem(s)  in {rec['input_tokens']:,} / out "
                    f"{rec['output_tokens']:,} tok  {rec['wall_s']:.0f} s")
        else:
            note = "FAILED: " + rec.get("error", "?")
        print(f"  {i:>2}/{len(todo)} {image.name}  {note}", flush=True)


def report(a):
    out_dir = grading_dir(a)
    files = sorted(p for p in out_dir.glob("*.json") if p.name != "summary.json")
    if not files:
        sys.exit(f"nothing graded in {out_dir}")
    counts = {r: Counter() for r in ROUTES}
    by_doc = defaultdict(lambda: {r: Counter() for r in ROUTES})
    flags, problems, pages_with = [], 0, 0
    for f in files:
        g = json.loads(f.read_text(encoding="utf-8"))
        doc = g["page"].rsplit("_p", 1)[0]
        pages_with += bool(g["problems"])
        for p in g["problems"]:
            problems += 1
            seen = {x["system"]: x for x in p["grades"]}
            for letter, route in g["labels"].items():
                x = seen.get(letter) or {"verdict": "missing", "note": "the judge gave no verdict"}
                counts[route][x["verdict"]] += 1
                by_doc[doc][route][x["verdict"]] += 1
                if x["verdict"] != "correct":
                    flags.append([g["page"], p["number"], route, x["verdict"], x["note"],
                                  "figure" if p["has_figure"] else ""])
    with open(out_dir / "flags.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["page", "problem", "route", "verdict", "judge's note", "figure", "checked by eye"])
        w.writerows(flags)
    print(f"{len(files)} page(s) graded, {pages_with} with numbered problems, {problems} problem(s)\n")
    print(f"{'route':<10}" + "".join(f"{v:>11}" for v in VERDICTS) + f"{'correct %':>11}")
    for r in ROUTES:
        n = sum(counts[r].values())
        print(f"{r:<10}" + "".join(f"{counts[r][v]:>11}" for v in VERDICTS)
              + f"{100 * counts[r]['correct'] / n:>10.1f}%")
    print("\ncorrect %, by document")
    for doc in sorted(by_doc):
        n = sum(by_doc[doc]["pipeline"].values())
        print(f"  {doc[:44]:<44} n={n:<4}" + "  ".join(
            f"{r} {100 * by_doc[doc][r]['correct'] / n:5.1f}%" for r in ROUTES))
    judge = [json.loads(l) for l in (out_dir / "judge.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    price = PRICES["anthropic"].get(judge[0]["model"])
    if price:
        cost = sum((j.get("input_tokens") or 0) / 1e6 * price["input_per_1m_tokens"]
                   + (j.get("output_tokens") or 0) / 1e6 * price["output_per_1m_tokens"] for j in judge)
        print(f"\njudge: {len(judge)} call(s), {sum(not j['ok'] for j in judge)} failed, ${cost:.2f}")
    print(f"flags to check by eye: {len(flags)} in {out_dir / 'flags.csv'}")
    (out_dir / "summary.json").write_text(json.dumps(
        {"pages": len(files), "problems": problems,
         "counts": {r: dict(counts[r]) for r in ROUTES}}, ensure_ascii=False, indent=1), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="mode", required=True)
    g = sub.add_parser("grade")
    g.add_argument("--run", required=True)
    g.add_argument("--judge", default="claude-fable-5-2")
    g.add_argument("--effort", default="medium")
    g.add_argument("--limit", type=int)
    g.add_argument("--pipeline-route", default="modal-warm",
                   help="where the pipeline's job answers are: modal-warm, or a scripts/replay_speech.py route")
    r = sub.add_parser("report")
    for x in (g, r):
        x.add_argument("--grading", default="grading", help="folder for the verdicts (default grading)")
    r.add_argument("--run", required=True)
    a = ap.parse_args()
    {"grade": grade, "report": report}[a.mode](a)


if __name__ == "__main__":
    main()
