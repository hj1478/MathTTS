#!/usr/bin/env python3
"""The "just send it to an LLM" route, on Claude: one page image -> one call ->
the Korean reading of every problem on the page.

    venv/bin/python scripts/direct_claude.py read   --run modal1 --model claude-opus-5-5 [--variant ssml] [--limit 2]
    venv/bin/python scripts/direct_claude.py report --run modal1

Same pages, same system prompt and same output shape as `meter_run.py direct`
(the OpenAI version), so the two can be set side by side. Text only: nothing is
sent to Azure. What Azure WOULD bill is computed from the text returned, by the
rule the meter uses (pipeline/meter.py azure_billable_chars).

  --variant plain   the reading as plain Korean text (meter_run.DIRECT_SYSTEM)
  --variant ssml    the model also writes the pacing markup our pipeline writes,
                    so both routes send Azure paced SSML

Light on this machine: pages go one at a time over HTTPS; no OCR, no model load.

Writes, under work/metering/<run>/:
  direct-<model>[-ssml]/text/<page>.json   the readings, one string per problem
  direct-claude.jsonl                      one record per call (tokens from the
                                           API's own usage object, never estimated)
Key: CLAUDE_API_KEY (or ANTHROPIC_API_KEY) in .env or the environment.
Prices: scripts/meter_prices.json, "anthropic".
"""
import argparse
import base64
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from pipeline import meter  # noqa: E402
from pipeline.azure_tts import load_dotenv  # noqa: E402

import meter_run  # noqa: E402  (DIRECT_SYSTEM, direct_pages, run_dir)

PRICES = json.loads((ROOT / "scripts" / "meter_prices.json").read_text(encoding="utf-8"))

SSML_SYSTEM = meter_run.DIRECT_SYSTEM + (
    "\n\nEach string is not plain text but SSML: the markup that goes INSIDE a <voice> element "
    "(do not write <speak> or <voice>). Pace it for a listener who has to hold the expression in "
    "their head, the way these two examples do: the whole problem inside <prosody rate=\"-15%\">, "
    "the problem number as <sub alias=\"구번\">9.</sub> followed by a 400ms break, single letters "
    "as <say-as interpret-as=\"characters\">, 250ms breaks where a bracket, fraction or term "
    "group begins or ends, and 제곱/세제곱 and a one-letter denominator slowed with a nested "
    "<prosody>. Use only <prosody>, <break>, <say-as> and <sub>, and keep it well-formed XML.\n\n"
    "Example (9. (3a²/b)³ × (−b²/9a)² 을 간단히 하시오.):\n"
    "<prosody rate=\"-15%\"><sub alias=\"구번\">9.</sub><break time=\"400ms\"/> 괄호 열고 "
    "<prosody rate=\"-25%\"><say-as interpret-as=\"characters\">b</say-as></prosody> 분의 삼 "
    "<say-as interpret-as=\"characters\">a</say-as> <prosody rate=\"-15%\">제곱</prosody> 괄호 닫고 "
    "<break time=\"250ms\"/> <prosody rate=\"-15%\">세제곱</prosody> 곱하기 <break time=\"250ms\"/> "
    "괄호 열고 <break time=\"250ms\"/> 마이너스 <break time=\"250ms\"/> 구 "
    "<say-as interpret-as=\"characters\">a</say-as> 분의 <say-as interpret-as=\"characters\">b</say-as> "
    "<prosody rate=\"-15%\">제곱</prosody> 괄호 닫고 <break time=\"250ms\"/> "
    "<prosody rate=\"-15%\">제곱</prosody> 을 간단히 하시오.</prosody>\n\n"
    "Example (22. 이차함수 y=−2x²+8x−5 의 그래프의 꼭짓점의 좌표와 y의 최댓값을 구하시오.):\n"
    "<prosody rate=\"-15%\"><sub alias=\"이십이번\">22.</sub><break time=\"400ms\"/> 이차함수 "
    "<break time=\"120ms\"/> <say-as interpret-as=\"characters\">y</say-as> 는 마이너스 이 "
    "<say-as interpret-as=\"characters\">x</say-as> <prosody rate=\"-15%\">제곱</prosody> 플러스 팔 "
    "<say-as interpret-as=\"characters\">x</say-as> <break time=\"250ms\"/> 마이너스 오 의 그래프의 "
    "꼭짓점의 좌표와 <break time=\"120ms\"/> <say-as interpret-as=\"characters\">y</say-as> 의 "
    "최댓값을 구하시오.</prosody>")

SCHEMA = {"type": "object",
          "properties": {"problems": {"type": "array", "items": {"type": "string"}}},
          "required": ["problems"], "additionalProperties": False}


def route_of(model, variant):
    return f"direct-{model}" + ("-ssml" if variant == "ssml" else "")


def log_path(run):
    return meter_run.run_dir(run) / "direct-claude.jsonl"


def read(a):
    import anthropic
    load_dotenv()
    key = os.environ.get("CLAUDE_API_KEY") or os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        sys.exit("no CLAUDE_API_KEY or ANTHROPIC_API_KEY in .env or the environment")
    client = anthropic.Anthropic(api_key=key)
    route = route_of(a.model, a.variant)
    out_dir = meter_run.run_dir(a.run) / route / "text"
    out_dir.mkdir(parents=True, exist_ok=True)
    system = SSML_SYSTEM if a.variant == "ssml" else meter_run.DIRECT_SYSTEM
    todo = meter_run.direct_pages(a.run)
    if a.limit:
        todo = todo[:a.limit]
    print(f"[direct] run {a.run}  route {route}  {len(todo)} page(s)")
    for i, image in enumerate(todo, 1):
        text_path = out_dir / f"{image.stem}.json"
        if text_path.exists():
            print(f"  {i:>2}/{len(todo)} {image.name}  already read", flush=True)
            continue
        mime = "image/png" if image.suffix.lower() == ".png" else "image/jpeg"
        data = base64.standard_b64encode(image.read_bytes()).decode("utf-8")
        rec = {"ts": round(time.time(), 3), "run": a.run, "route": route, "problem": image.stem,
               "kind": "llm", "provider": "anthropic", "model": a.model, "ok": False}
        t0 = time.monotonic()
        problems = []
        try:
            # No refusal fallback on purpose: a call silently served by another
            # model would be priced as this one. A refusal is recorded as a failure.
            r = client.messages.create(
                model=a.model, max_tokens=16000, system=system,
                output_config={"format": {"type": "json_schema", "schema": SCHEMA}},
                messages=[{"role": "user", "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": mime, "data": data}},
                    {"type": "text", "text": "Read this page."}]}])
            del data
            rec.update(model_served=r.model, stop_reason=r.stop_reason,
                       input_tokens=r.usage.input_tokens, output_tokens=r.usage.output_tokens,
                       cache_read_tokens=r.usage.cache_read_input_tokens,
                       cache_write_tokens=r.usage.cache_creation_input_tokens,
                       request_id=r._request_id)
            if r.stop_reason == "end_turn":
                text = next((b.text for b in r.content if b.type == "text"), "")
                problems = [str(x).strip() for x in json.loads(text).get("problems") or []
                            if str(x).strip()]
                rec["ok"] = bool(problems)
            if not rec["ok"]:
                rec["error"] = f"stop_reason {r.stop_reason}, {len(problems)} problem(s)"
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
        rec["problems"] = len(problems)
        with open(log_path(a.run), "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        if rec["ok"]:
            text_path.write_text(json.dumps(problems, ensure_ascii=False, indent=1), encoding="utf-8")
            note = (f"{len(problems)} problem(s)  in {rec['input_tokens']:,} / out "
                    f"{rec['output_tokens']:,} tok  {rec['wall_s']:.0f} s")
        else:
            note = "FAILED: " + rec.get("error", "?")
        print(f"  {i:>2}/{len(todo)} {image.name}  {note}", flush=True)


def report(a):
    path = log_path(a.run)
    if not path.exists():
        sys.exit(f"no records at {path}")
    recs = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    azure = PRICES["azure_tts"]["neural_per_1m_billable_chars"] / 1e6
    rows = []
    for route in sorted({r["route"] for r in recs}):
        rr = [r for r in recs if r["route"] == route]
        ok = [r for r in rr if r["ok"]]
        price = PRICES["anthropic"].get(rr[0]["model"])
        if not price or not ok:
            rows.append(f"{route}: {len(ok)}/{len(rr)} calls ok, not priced")
            continue
        # failed calls are billed too when they returned usage
        tin = sum(r.get("input_tokens") or 0 for r in rr)
        tout = sum(r.get("output_tokens") or 0 for r in rr)
        llm = tin / 1e6 * price["input_per_1m_tokens"] + tout / 1e6 * price["output_per_1m_tokens"]
        ssml = route.endswith("-ssml")
        chars = problems = 0
        text_dir = meter_run.run_dir(a.run) / route / "text"
        for r in ok:
            for reading in json.loads((text_dir / f"{r['problem']}.json").read_text(encoding="utf-8")):
                chars += meter.azure_billable_chars(reading, ssml)
                problems += 1
        az = chars * azure
        pages = len(ok)
        walls = sorted(r["wall_s"] for r in ok)
        rows.append(
            f"{route}\n"
            f"  calls {len(rr)} ({len(rr) - len(ok)} failed)   pages read {pages}   problems {problems}\n"
            f"  tokens in {tin:,}  out {tout:,}   per page in {tin / len(rr):,.0f}  out {tout / len(rr):,.0f}\n"
            f"  LLM ${llm:.3f}   Azure (computed, {chars:,} billable chars, {chars / problems:.0f}/problem) ${az:.3f}\n"
            f"  per page ${(llm + az) / pages:.4f}  (LLM ${llm / pages:.4f} + Azure ${az / pages:.4f})"
            f"   per problem ${(llm + az) / problems:.4f}\n"
            f"  seconds per page: mean {sum(walls) / len(walls):.1f}  p50 {walls[len(walls) // 2]:.1f}  max {walls[-1]:.1f}")
    print("\n\n".join(rows))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="mode", required=True)
    rp = sub.add_parser("read")
    rp.add_argument("--run", required=True)
    rp.add_argument("--model", default="claude-opus-5-5")
    rp.add_argument("--variant", choices=["plain", "ssml"], default="plain")
    rp.add_argument("--limit", type=int, help="only the first N pages")
    sub.add_parser("report").add_argument("--run", required=True)
    a = ap.parse_args()
    {"read": read, "report": report}[a.mode](a)


if __name__ == "__main__":
    main()
