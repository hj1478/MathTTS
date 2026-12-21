# OCR routes: prototypes to choose from

Stage 1 takes 30.6 s of the 42.6 s a median exam page needs, because PaddleX's native backend reads one
text block at a time. These prototypes swap only the block reader. PaddleX still finds the blocks
(PP-DocLayoutV4), orders them and writes the markdown and the layout JSON, so `backend/problems.py`, the
per-problem split, the highlight boxes and every later stage run unchanged.

| route | block reader | hardware |
|---|---|---|
| `native-t4` | PaddleOCR-VL inside PaddleX, as in production | T4 |
| `vllm-t4`, `vllm-l4`, `vllm-a10` | PaddleOCR-VL behind PaddleX's own vLLM server in the same container; all blocks of a page are sent at once | T4, L4, A10 |
| `vllm-a10-snap`, `vllm-a10-snapsrv` | the same as `vllm-a10`, started from a Modal memory snapshot instead of loading: the server is loaded, warmed and put to sleep before the snapshot and woken after the restore | A10 |
| `haiku-cpu`, `haiku-t4` | `claude-haiku-5-5`, one request per block, thinking off | 4 cores, or T4 for the layout model |
| `luna-cpu` | `gpt-6-luna`, one request per block | 4 cores |

`pipeline/ocr_vl.py` reads `MATHTTS_OCR_URL` (and `MATHTTS_OCR_MODEL`): with it set, PaddleX sends each block
to that OpenAI-style address instead of loading the model. Without it nothing changes. The hosted routes put
a small local server at that address (`hosted.py`) which turns each block request into one vendor call and
hands tables back in the cell marks PaddleX converts to HTML.

Nothing here touches the production app. It is its own Modal app, `mathtts-ocr-routes`, and makes no audio.

## Running it

Everything below is billed. From the repository root:

```bash
modal secret create mathtts-ocr-anthropic CLAUDE_API_KEY=...
```

```bash
modal secret create mathtts-ocr-openai OPENAI_API_KEY=...
```

```bash
MATHTTS_OCR_ROUTES=native-t4,vllm-l4,vllm-a10,haiku-cpu,luna-cpu modal deploy experiments/ocr_routes/app.py
```

```bash
python -m experiments.ocr_routes.run --run heldout3 --routes native-t4,vllm-l4,vllm-a10,haiku-cpu,luna-cpu
```

```bash
route=vllm-l4; python scripts/grade_readings.py grade --run heldout3 --limit 21 --grading judge-$route --pipeline-route $route && python scripts/grade_readings.py report --run heldout3 --grading judge-$route
```

```bash
python -m experiments.ocr_routes.table --run heldout3
```

```bash
modal app stop mathtts-ocr-routes --yes
```

- `MATHTTS_OCR_ROUTES` picks what is deployed; a route that is left out needs no secret. Start with one page:
  `--limit 1 --pass warm`.
- The two snapshot routes are not among the five read by default: name them at deploy and to `run`. They ask
  Modal for a memory snapshot of the CPU and of the GPU; Modal calls the GPU part alpha. `vllm-a10-snap` keeps
  the OCR child, with its layout models on the GPU, inside the snapshot. `vllm-a10-snapsrv` keeps only the
  server and loads the OCR child after the restore, for the case that the first cannot be snapshotted. Modal
  takes a snapshot the first time a container starts after a deploy, and again for each kind of machine (its
  guide says 2 to 3 for a GPU type), so the first cold starts load in full and are slower than `vllm-a10`,
  not faster. A row's `load_s` says which snapshot its container came from (`snapshot_made_at`, the second
  the server went to sleep), how old that snapshot was (`snapshot_age`) and what the container did after the
  restore (`wake`, `models`, `total`); the load that went into the snapshot is under `before_snapshot`. The
  table takes every cold row as it comes: until the rows show what a restore looks like, read the cold pages
  twice and tell the two kinds of start apart by `snapshot_made_at`. Its cold $ column counts the seconds
  after the restore and not the restore itself.
- `run` reads the pages in `heldout/pages` (`--pages` for another folder). Per route it writes
  `work/metering/RUN/ROUTE/jobs/<page>.json`, which is what the judge reads, and `timing.json`, both after
  every page. A page a route could not read is saved as nothing read, so the judge counts its problems against
  the route. Reading a route's warm pages again replaces all of its saved answers and timings, the cold ones
  included, because a cold start is measured against the warm read of the same deploy: read the cold pages
  again with `--pass cold`. The earlier read goes when the first page of the new one is back; a read that is
  stopped or dies before that leaves it whole. After the app has been deployed again, read both passes: cold
  pages alone would be timed against the earlier deploy's warm ones. A route whose first page does not come
  back is named and skipped, the other routes are still read, and the exit status is 1.
- Ctrl-C stops a run: each route finishes the page it has, which is saved, and no other page or route is
  started. A second Ctrl-C ends it at once and loses that page. The containers stop by themselves after their
  idle time; `modal app stop` ends them at once. The table names a route that has fewer pages saved than its
  last read was asked for (`asked.json`), or that was asked for fewer pages than another route in the table,
  and does not cut the other routes' columns down to its pages as long as some route in the table was sent
  every page and read at least one. When none was, every row is over the pages they all read.
- The cold pages are the ones `scripts/page_timing.py` times cold (`--cold-like`, default
  `heldout/timing/baseline.json`), so every route and the baseline are compared on the same pages. A cold
  page the route has no warm page saved for is named and not sent, since nothing would be shown for it (a
  `--pass cold` after a warm read of fewer pages, or a page that failed warm). The table names a route that
  has a cold start for fewer of the pages than another route. Before a cold page the driver waits 55 s, then
  asks Modal every 10 s until the route has no container, for 10 minutes at most: in the first run a
  container was still serving 55 s after its last page, with a 30 s idle window.
- The judge is run once per route, with `--grading judge-ROUTE --pipeline-route ROUTE` (the command above
  takes the name once); the table picks the counts up from there. It
  needs the page images under `work/metering/RUN/pages/`, as for any other run. It keeps the verdicts it has:
  delete `work/metering/RUN/judge-ROUTE` before grading a route that was read again. Each verdict file keeps
  the readings it was given, and the table shows no count for a route whose saved readings are no longer
  those (a route read again after grading, or a grading run without `--pipeline-route ROUTE`), or whose
  `summary.json` was not made from the verdicts in the folder (`report` not run again), or is missing, or
  whose verdicts do not keep their readings (graded by an older `grade_readings.py`). The reason is under the
  table.
- The table's cold columns are what a cold start adds, in seconds and in dollars, on top of the warm columns.
  Its OCR, done and $ per page columns are over the pages every route in the table read, so that the rows
  compare; a page one of them did not read is named under the table.
- To try another vendor that speaks the OpenAI chat API, add a route in `routes.py` with its model name and put
  `OPENAI_BASE_URL` in the `mathtts-ocr-openai` secret. `MATHTTS_OCR_REASONING` sets (or, empty, leaves out)
  the reasoning setting; `MATHTTS_OCR_AT_ONCE` limits how many blocks are with the vendor at once. Both are
  read from the shell at `modal deploy`, like `MATHTTS_OCR_ROUTES`.

## Known limits

- With `MATHTTS_OCR_AT_ONCE` set, a page PaddleX gives up on (one block declined or failed) still has its
  waiting blocks sent to the vendor: under a cent a page at list prices, booked on that page, and the next
  page waits behind them. Left unset, as by default, it takes a vendor that refuses in under 0.1 s (measured
  with PaddleX 3.8.0's client against a stand-in vendor, 2026-12-20).
- The $ columns price the worker's CPU seconds (seconds of logical CPUs, from /proc) at Modal's rate per
  core, as `scripts/meter_report.py` does, while `scripts/meter_prices.json` says a core is two of them. If
  Modal bills that way the $ per page is high by at most 1.3% (native-t4) and no route changes place. The
  first paid run can settle it: compare the CPU core-seconds of
  `modal billing report --for today -r h --show-resources --json` for the hour of a route's warm pass with
  the sum of `cpu_s` in its `timing.json`.
- Cold pages read alone after a new deploy are timed against the earlier deploy's warm pages: nothing saved
  says which deploy a page was read on.

## What has and has not been run

Run on a laptop-class CPU with no GPU and no vendor key (2026-12-20): the layout model with a block reader
behind `MATHTTS_OCR_URL`, the OCR child process, the speech stage and the problem split, end to end with a
stand-in vendor; table answers through PaddleX's own converter; the vLLM server's install and its start up
to "no CUDA device".

Run on Modal (2026-12-21, two entries in `docs/FINDINGS.md`; the timing rows and the judge's summaries are
in `heldout/results/ocr_routes_71c7bdd/`): `native-t4`, `vllm-l4` and `vllm-a10`, the 21 pages warm and
five cold, none failed. In the first read most cold pages found a container still up, which is why the
driver now asks Modal before a cold page; read again, every one started a container. The judge has graded
`native-t4` and `vllm-l4` in full and `vllm-a10` on 18 of the 21 pages: its key reached a usage limit.

Not run: either vendor's API (`haiku-cpu`, `haiku-t4`, `luna-cpu`), the judge on the last three pages of
`vllm-a10`, a page end to end with audio on a vLLM route, and any way of shortening a vLLM container's
start (98 s on the A10 and 175 s on the L4 against 25 s natively). The two snapshot routes are written for
that, from Modal's guide to memory snapshots and its vLLM example, and have never been deployed: whether
vLLM 0.19.0 behind PaddleX's launcher sleeps and wakes, whether a snapshot can be taken with Paddle's
models on the same GPU, and what a restore takes are all unknown. `vllm-t4` is there to try: whether the
vLLM server and the layout model fit a T4's 16 GB together is not known.
