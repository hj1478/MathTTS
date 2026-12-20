#!/usr/bin/env python3
"""Cost and usage report from the meter's records (pipeline/meter.py).

    python scripts/meter_report.py --run base1 [--billing billing.json] [--out report.md]

Reads work/metering/<run>/records.jsonl (the local routes and the Modal
driver's client records) and work/metering/<run>/modal/**/*.jsonl (the Modal
workers' records, fetched by scripts/meter_modal.py). Prices come from
scripts/meter_prices.json and nowhere else.

Every number is labelled by where it comes from:
  measured   read from a record: seconds, token counts from the API's usage
             field, audio seconds, counts of calls, failures and retries
  computed   Azure billable characters: counted from the text sent by Azure's
             published rule (Azure returns no count per request)
  priced     a measured or computed quantity times a list price
  estimate   Modal container cost from wall time times list rates
  billed     `modal billing report` (only with --billing)
  allocated  a page's cost divided among its problems

Units: OCR is per page. TTS is per problem where the route splits pages into
problems (Modal, the 30 problems) and per page file where it does not
(pipeline/run.py). Per-problem OCR cost appears only as an allocation.
"""
import argparse
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRICES = json.loads((ROOT / "scripts" / "meter_prices.json").read_text(encoding="utf-8"))
TIMED_TWICE = "modal-again"
MODAL_MEMORY_GIB = 16     # backend/modal_app.py Worker(memory=16384)
SCALEDOWN_S = 90          # backend/modal_app.py SCALEDOWN_S


# --- small helpers -----------------------------------------------------------------
def pct(values, q):
    """Nearest-rank percentile."""
    v = sorted(values)
    return v[min(len(v) - 1, max(0, math.ceil(q / 100 * len(v)) - 1))] if v else None


def stats(values):
    v = [x for x in values if x is not None]
    if not v:
        return {"n": 0, "sum": 0, "mean": None, "p50": None, "p95": None}
    return {"n": len(v), "sum": sum(v), "mean": sum(v) / len(v), "p50": pct(v, 50), "p95": pct(v, 95)}


def f(x, nd=2, unit=""):
    if x is None:
        return "-"
    return f"{x:,.{nd}f}{unit}"


def usd(x, nd=4):
    return "-" if x is None else f"${x:,.{nd}f}"


def table(head, rows):
    out = ["| " + " | ".join(head) + " |", "|" + "|".join("---" for _ in head) + "|"]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def load(run):
    base = ROOT / "work" / "metering" / run
    recs = []
    for p in [base / "records.jsonl", *sorted((base / "modal").rglob("*.jsonl"))]:
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    r = json.loads(line)
                    r["_file"] = p.name
                    recs.append(r)
    return recs


# --- prices ------------------------------------------------------------------------
def llm_cost(r):
    """One LLM attempt priced from its own usage counts. None when the model has no
    price in the config or the response carried no usage (a failed request)."""
    price = PRICES["openai"].get(r.get("model"))
    if price is None or r.get("input_tokens") is None:
        return None
    cached = r.get("cached_tokens") or 0
    return ((r["input_tokens"] - cached) * price["input_per_1m_tokens"]
            + cached * price["cached_input_per_1m_tokens"]
            + (r.get("output_tokens") or 0) * price["output_per_1m_tokens"]) / 1e6


def tts_cost(r):
    """Azure bills successfully processed requests only."""
    if not r.get("ok"):
        return 0.0
    return r.get("billable_chars", 0) * PRICES["azure_tts"]["neural_per_1m_billable_chars"] / 1e6


def modal_second(cpu_cores):
    m = PRICES["modal"]
    return (m["gpu_per_second"]["T4"] + MODAL_MEMORY_GIB * m["memory_per_gib_second"]
            + max(cpu_cores, 0.125) * m["cpu_per_core_second"])


# --- sections ----------------------------------------------------------------------
def retries(calls, key):
    """Calls grouped by what they were for -> (units, units that needed >1 call,
    extra calls, units whose last call failed)."""
    groups = defaultdict(list)
    for r in sorted(calls, key=lambda r: r["ts"]):
        groups[key(r)].append(r)
    retried = sum(1 for g in groups.values() if len(g) > 1)
    extra = sum(len(g) - 1 for g in groups.values())
    failed = sum(1 for g in groups.values() if not g[-1].get("ok"))
    return len(groups), retried, extra, failed


def section_stages(recs, route):
    rows = []
    stage_recs = [r for r in recs if r["route"] == route and r["kind"] == "stage"]
    order = ["ocr", "dots", "normalize", "speech", "tts", "tts_formal"]
    for st in sorted({r["stage"] for r in stage_recs}, key=lambda s: order.index(s) if s in order else 99):
        rs = [r for r in stage_recs if r["stage"] == st]
        w = stats([r["wall_s"] for r in rs])
        cpu = sum(r.get("cpu_self_s", 0) + r.get("cpu_children_s", 0) for r in rs)
        hw = rs[0].get("hw") or {}
        gpu = [r["gpu_util"] for r in rs if r.get("gpu_util") and r["gpu_util"].get("samples")]
        util = (f"{sum(g['mean_pct'] for g in gpu) / len(gpu):.0f}% mean, {max(g['max_pct'] for g in gpu):.0f}% max"
                if gpu else "-")
        rows.append([st, w["n"], f(w["sum"], 1), f(w["mean"]), f(w["p50"]), f(w["p95"]), f(cpu, 1),
                     sum(1 for r in rs if not r.get("ok")),
                     hw.get("gpu") or hw.get("cpu", "-"), util])
    return table(["stage", "runs", "wall s total", "mean", "p50", "p95", "CPU s", "failed",
                  "hardware", "GPU util (sampled)"], rows) if rows else "_no stage records_"


def section_llm(recs, route):
    calls = [r for r in recs if r["route"] == route and r["kind"] == "llm"]
    if not calls:
        return None, 0.0
    units, retried, extra, failed = retries(calls, lambda r: (r["problem"], r.get("item"), r["stage"]))
    tok = {k: sum(r.get(k) or 0 for r in calls)
           for k in ("input_tokens", "cached_tokens", "output_tokens", "reasoning_tokens")}
    costs = [llm_cost(r) for r in calls]
    unpriced = sum(1 for r, c in zip(calls, costs) if c is None and r.get("input_tokens") is not None)
    total = sum(c for c in costs if c is not None)
    lat = stats([r["wall_s"] for r in calls])
    models = sorted({f"{r.get('model')} (served: {r.get('model_served')})" for r in calls})
    text = table(["pages sent", "HTTP attempts", "retried pages", "extra attempts", "failed pages",
                  "input tok", "of which cached", "output tok", "of which reasoning",
                  "latency mean / p95 s", "cost (priced)"],
                 [[units, len(calls), retried, extra, failed, f"{tok['input_tokens']:,}",
                   f"{tok['cached_tokens']:,}", f"{tok['output_tokens']:,}", f"{tok['reasoning_tokens']:,}",
                   f"{f(lat['mean'])} / {f(lat['p95'])}", usd(total)]])
    text += f"\n\nModel: {'; '.join(models)}. Token counts are the API's own `usage` values (measured)."
    if unpriced:
        text += f" {unpriced} call(s) used a model with no price in meter_prices.json and are NOT in the cost."
    return text, total


def section_ocr(recs, route):
    calls = [r for r in recs if r["route"] == route and r["kind"] == "ocr"]
    if not calls:
        return None
    warm = stats([r["wall_s"] for r in calls if r.get("model_loaded") and r.get("ok")])
    first = stats([r["wall_s"] for r in calls if not r.get("model_loaded") and r.get("ok")])
    loads = stats([r["wall_s"] for r in recs if r["route"] == route and r["stage"] == "ocr_model_load"])
    return table(["provider", "device", "pages", "failed", "s/page mean", "p50", "p95",
                  "first call in a process (incl. model load) mean s", "model loads", "load mean s"],
                 [[calls[0].get("provider"), calls[0].get("device"), len(calls),
                   sum(1 for r in calls if not r.get("ok")), f(warm["mean"]), f(warm["p50"]), f(warm["p95"]),
                   f(first["mean"]), loads["n"], f(loads["mean"])]])


def section_tts(recs, route, stage):
    calls = [r for r in recs if r["route"] == route and r["kind"] == "tts" and r["stage"] == stage]
    if not calls:
        return None, {}
    units, retried, extra, failed = retries(calls, lambda r: (r["problem"], r.get("item"), r.get("mode")))
    ok = [r for r in calls if r.get("ok")]
    per_unit = defaultdict(float)
    for r in calls:
        per_unit[(r["problem"], r.get("item"), r.get("mode"))] += tts_cost(r)
    c = stats(list(per_unit.values()))
    bill, spoken, audio = (stats([r.get(k) for r in ok]) for k in ("billable_chars", "chars_spoken", "audio_s"))
    lat = stats([r["wall_s"] for r in ok])
    rows = [[units, len(calls), retried, extra, failed, f"{bill['sum']:,.0f}", f(bill["mean"], 0),
             f(bill["p50"], 0), f(bill["p95"], 0), f(spoken["mean"], 0), f(audio["sum"], 1), f(audio["mean"], 1),
             f"{f(lat['mean'])} / {f(lat['p95'])}", usd(c["mean"]), usd(c["p50"]), usd(c["p95"]), usd(c["sum"], 3)]]
    text = table(["units", "Azure calls", "retried", "extra calls", "failed", "billable chars total (computed)",
                  "per unit mean", "p50", "p95", "spoken chars mean", "audio s total", "audio s mean",
                  "latency mean / p95 s", "cost/unit mean", "p50", "p95", "total"], rows)
    return text, {"units": units, "cost": c, "billable": bill, "audio": audio, "failed": failed,
                  "retried": retried, "per_unit": dict(per_unit)}


def section_modal(recs, billing):
    out = []
    jobs = {r["problem"]: r for r in recs if r["kind"] == "client_job" and r.get("job")}
    worker_jobs = {r["problem"]: r for r in recs if r["kind"] == "job"}
    starts = {r["task"]: r for r in recs if r["kind"] == "container" and r["stage"] == "start"}
    stops = {r["task"]: r for r in recs if r["kind"] == "container" and r["stage"] == "stop"}
    if not jobs:
        return "_No Modal records in this run._", {}
    cpu_by_job = defaultdict(float)
    for r in recs:
        if r["kind"] == "stage" and r["problem"] in worker_jobs:
            cpu_by_job[r["problem"]] += r.get("cpu_self_s", 0) + r.get("cpu_children_s", 0)
    result = {}
    for route in sorted({r["route"] for r in jobs.values()} - {TIMED_TWICE}):
        mine = {j: r for j, r in jobs.items() if r["route"] == route}
        tasks = sorted({worker_jobs[j]["task"] for j in mine if j in worker_jobs})
        active = sum(worker_jobs[j]["wall_s"] for j in mine if j in worker_jobs)
        twice = [worker_jobs[j]["wall_s"] for j, r in jobs.items()
                 if r["route"] == TIMED_TWICE and j in worker_jobs and worker_jobs[j]["task"] in tasks]
        load = sum(starts[t]["load_s"] for t in tasks if t in starts)
        # a container's life as its records show it: model-load start -> its stop record
        life = sum(stops[t]["ts"] - (starts[t]["ts"] - starts[t]["load_s"]) for t in tasks
                   if t in starts and t in stops)
        open_tasks = [t for t in tasks if t not in stops]
        idle = life - load - active - sum(twice)
        cpu = sum(cpu_by_job[j] for j in mine)
        cores = cpu / active if active else 0.125
        est_active, est_load, est_idle = (s * modal_second(c) for s, c in
                                          ((active, cores), (load, 1.0), (idle, 0.125)))
        client = stats([r["wall_s"] for r in mine.values() if r.get("ok")])
        result[route] = {"jobs": len(mine), "ok": sum(1 for r in mine.values() if r.get("ok")),
                         "active_s": active, "load_s": load, "idle_s": idle, "containers": len(tasks),
                         "est": est_active + est_load + est_idle, "est_active": est_active,
                         "problems": sum(r.get("problems") or 1 for r in mine.values()),
                         "job_ids": set(mine)}
        out.append(f"#### {route}\n\n" + table(
            ["jobs (pages)", "done", "worker containers", "active s (jobs, measured)",
             "cold start s (model load + warm-up call, measured)", "idle s (measured)",
             "client-seen s/job mean / p50 / p95", "est. active", "est. cold start", "est. idle",
             "est. total"],
            [[len(mine), result[route]["ok"], len(tasks), f(active, 1), f(load, 1), f(idle, 1),
              f"{f(client['mean'])} / {f(client['p50'])} / {f(client['p95'])}",
              usd(est_active, 3), usd(est_load, 3), usd(est_idle, 3), usd(result[route]["est"], 3)]]))
        if open_tasks:
            out.append(f"\n{len(open_tasks)} container(s) left no stop record; their idle tail is missing above.")
        if twice:
            out.append(f"\n{len(twice)} job(s) on these containers timed a page a second time (route "
                       f"{TIMED_TWICE}): their {f(sum(twice), 1)} s are in none of the figures above.")
    out.append("\nEstimates are worker-container seconds x list rates (T4 + 16 GiB memory + CPU cores; "
               "cores = measured CPU seconds / active seconds for jobs, 1 assumed while loading, 0.125 "
               "minimum while idle). Not in the estimate: container boot before the model load starts, "
               "the OCR child's CPU, the web container, the hourly cleanup job, volume storage.")
    if billing:
        out.append("\n#### Billed (`modal billing report`)\n\n" + billing)
    else:
        out.append("\n**Billed cost: not attached.** Pass --billing with the JSON of "
                   "`modal billing report -r h --show-resources --json` for the run window.")
    return "\n".join(out), result


def billing_text(path, modal_est):
    rows = json.loads(Path(path).read_text(encoding="utf-8"))
    rows = [r for r in rows if "mathtts-meter" in json.dumps(r, ensure_ascii=False)]
    if not rows:
        return "The billing JSON has no row for the mathtts-meter app."
    total, lines = 0.0, []
    for r in rows:
        cost = float(r.get("cost") or r.get("Cost") or 0)
        total += cost
        lines.append("- " + ", ".join(f"{k}: {v}" for k, v in r.items()))
    est = sum(v["est"] for v in modal_est.values())
    return ("\n".join(lines) + f"\n\n**Billed total for the app: {usd(total, 3)}** vs wall-time estimate "
            f"{usd(est, 3)} (difference {usd(total - est, 3)}). Hourly rows cannot be split between "
            "the warm and the cold pass unless the passes ran in different hours.")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--run", required=True)
    ap.add_argument("--billing", help="JSON from `modal billing report -r h --show-resources --json`")
    ap.add_argument("--out", help="write the report here as well as printing it")
    a = ap.parse_args()
    recs = load(a.run)
    if not recs:
        sys.exit(f"no records under work/metering/{a.run}/")
    # the workers do not know which pass a job belongs to: take it from the client record
    route_of = {r["problem"]: r["route"] for r in recs if r["kind"] == "client_job" and r.get("job")}
    for r in recs:
        if r["route"] == "modal" and r["problem"] in route_of:
            r["route"] = route_of[r["problem"]]

    out = [f"# Pipeline cost and usage: run `{a.run}`", "",
           f"{len(recs):,} records. Prices: scripts/meter_prices.json "
           f"(OpenAI checked {PRICES['openai']['gpt-4o']['checked']}, Azure {PRICES['azure_tts']['checked']}, "
           f"Modal {PRICES['modal']['checked']}).", ""]
    routes = sorted({r["route"] for r in recs if r["route"] and r["route"] != "modal"})
    summary = []
    modal_text, modal_est = section_modal(recs, None)
    if a.billing:
        modal_text, modal_est = section_modal(recs, billing_text(a.billing, modal_est))

    for route in routes:
        rr = [r for r in recs if r["route"] == route]
        pages = sum(1 for r in rr if r["kind"] == "ocr")
        docs = len({r["problem"] for r in rr if r["kind"] in ("stage", "client_job")})
        out += [f"## Route `{route}`", "",
                f"{docs} document(s)/job(s), {pages} page(s) read by OCR in this route.", "",
                "### Stages (measured)", "", section_stages(recs, route), ""]
        ocr = section_ocr(recs, route)
        if ocr:
            out += ["### OCR, per page (measured)", "", ocr, ""]
        llm, llm_total = section_llm(recs, route)
        if llm:
            what = "the page image read by a vision model" if route.startswith("direct") else "stage 1.5"
            out += [f"### LLM, {what} (tokens measured, cost priced)", "", llm, ""]
        tts, t = section_tts(recs, route, "tts")
        if tts:
            unit = ("page file (plain and SSML are separate units)" if route.startswith("local")
                    else "problem as the model split the page (plain text, no SSML)"
                    if route.startswith("direct") else "problem")
            out += [f"### Azure TTS, per {unit}", "", tts, ""]
        ftts, _ = section_tts(recs, route, "tts_formal")
        if ftts:
            out += ["### Azure TTS, formal reading: a separate cost per listener request, "
                    "not part of a job", "", ftts, ""]
        # ---- cost per unit
        azure_total = t["cost"]["sum"] if t else 0.0
        if route in modal_est:
            m = modal_est[route]
            n_pages, n_prob = m["jobs"], m["problems"]
            per_page = (m["est"] + azure_total) / n_pages if n_pages else None
            by_job = defaultdict(float)
            for (job, _, _), c in (t.get("per_unit") or {}).items():
                by_job[job] += c
            page_costs = [by_job.get(j, 0.0) + m["est_active"] / n_pages for j in m["job_ids"]]
            c = stats(page_costs)
            out += ["### Cost", "",
                    table(["", "value", "kind"], [
                        ["Modal compute, whole pass", usd(m["est"], 3), "estimate"],
                        ["Azure TTS, whole pass", usd(azure_total, 3), "priced from computed chars"],
                        ["per page, incl. cold start and idle", usd(per_page), "estimate"],
                        ["per page, active only: mean / p50 / p95",
                         f"{usd(c['mean'])} / {usd(c['p50'])} / {usd(c['p95'])}",
                         "estimate (compute spread evenly over pages + that page's Azure)"],
                        [f"per problem ({n_prob} problems on {n_pages} pages)",
                         usd((m["est"] + azure_total) / n_prob if n_prob else None),
                         "ALLOCATED: page cost / problems on the page set"],
                        ["projected per 1M problems",
                         usd((m["est"] + azure_total) / n_prob * 1e6 if n_prob else None, 0),
                         "allocated estimate x 1M, at this pass's cold/idle share"]]), ""]
            summary.append([route, n_pages, n_prob, usd(m["est"], 3), usd(azure_total, 3), "-",
                            usd((m["est"] + azure_total) / n_prob if n_prob else None)])
        else:
            units = (t.get("units") or 0) if t else 0
            total = azure_total + llm_total
            n_llm = len({r["problem"] for r in rr if r["kind"] == "llm" and r.get("ok")})
            where = (f"No compute of ours: cost is API spend only ({n_llm} page(s) read, "
                     f"{usd(total / n_llm if n_llm else None)} per page all in): "
                     if route.startswith("direct") else
                     "Compute here ran on this machine and has no price, so cost is API spend only: ")
            out += ["### Cost", "",
                    where +
                    f"Azure {usd(azure_total, 3)} + OpenAI {usd(llm_total, 4)} = **{usd(total, 3)}**"
                    + (f" over {units} TTS unit(s): mean {usd(t['cost']['mean'])}, p50 {usd(t['cost']['p50'])}, "
                       f"p95 {usd(t['cost']['p95'])} per unit; x1M = {usd(t['cost']['mean'] * 1e6, 0)}."
                       if units else "."), ""]
            if route.startswith("direct"):
                summary.append([route, n_llm or "-", units or "-", "none (API only)", usd(azure_total, 3),
                                usd(llm_total, 4), usd(total / units) if units else "-"])
            else:
                summary.append([route, pages or "-", units or "-", "not priced (local)", usd(azure_total, 3),
                                usd(llm_total, 4), usd(t["cost"]["mean"]) if units else "-"])
    out += ["## Modal: active, cold-start and idle time", "", modal_text, "",
            "## Summary", "",
            table(["route", "pages", "problems / TTS units", "compute", "Azure TTS", "OpenAI",
                   "cost per problem or unit"], summary), ""]
    text = "\n".join(out)
    print(text)
    if a.out:
        Path(a.out).write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
