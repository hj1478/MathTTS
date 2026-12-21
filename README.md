# MathTTS

Reads Korean math problems aloud: image → OCR (Korean + LaTeX) → spoken Korean math via SRE → TTS.

> [!IMPORTANT]
> **This README is a scaffold being filled in.** See issues #12 and #10.
>
> Every blockquote below marked **Guidance** is scaffolding, not content. Work
> top to bottom, write the section, then delete its guidance block — a leftover
> guidance block means that section is not done yet. Delete this notice and the
> self-check at the bottom last.
>
> The mechanical sections (Approach table, Running it, Limitations, Verified
> versions, Tools used) are filled in; the research narrative — the problem,
> the questions, the results, the worked example — can only come from the
> person who did the work.
>
> **Language.** This file is in English, matching the code comments and
> docstrings. Writing the research narrative in Korean instead is fine — switch
> deliberately and say so in one line. Being consistent is what matters, not
> which language you pick (issue #12, guideline 9).

## The problem

> [!TIP]
> **Guidance.** Three to five sentences. Answer:
> - Who has trouble, and in what situation?
> - What do they do today, and why is that not good enough?
> - What changes for them if this works?
>
> This is the one thing missing from the repository entirely. Without it, a
> reader cannot tell why any of the rest is needed.
>
> Common mistake: opening with the technology ("this connects OCR to TTS…").
> Open with the person and the situation instead.

TODO

## Research questions

> [!TIP]
> **Guidance.** Two to four questions, one or two sentences each. This section is
> what makes the document a piece of research rather than a description of a tool.
>
> Answer:
> - What exactly were you trying to find out when you started?
> - What result would count as success, and what would count as failure?
> - What did you not know at the outset — what might have turned out not to work
>   at all?
>
> Where to find them: two tools here were built to answer specific questions
> already. What question is `pipeline/speech/probe.js` asking? What is each of the four
> test cases in `scripts/tts_probe.py` checking? Those are your candidates — this is a
> matter of writing down what you already know.
>
> Do not put the answers here. The answers go under **Results**.

TODO

## Approach

| Stage | Entry point | In → out | What it does |
|---|---|---|---|
| 0 (optional) | `pdf_to_images.py` | `*.pdf` → `work/pages/*.png` | Renders PDF pages to PNGs the OCR can read (200 DPI default) |
| 1. OCR | `ocr_vl.py` | `*.png` → `work/output/*.md` | PaddleOCR-VL, locally on CPU: Korean prose + inline `$...$` LaTeX |
| 1.5 Dots (opt-in) | `dot_check.py` | `*.md` → `*.dots.md` | `run.py --dots` only. Text-only LLM pass restoring 순환소수 dots the OCR dropped; writes beside the raw page, which stage 2 then prefers |
| 2. Normalize | `normalize.py` | `*.md` → `*.norm.md` | Canonicalizes the OCR's inconsistent math (unicode, bare runs, stray `$`) into `$...$` LaTeX |
| 3. Math → speech | `pipeline/speech/speak.js` | `*.norm.md` → `work/stitched/*.stitched.txt` / `.ssml` | temml → MathML → SRE (locale ko); stitches Korean speech back into the prose. `--casual` (what the service uses) reads it as a person would: "A 1", "x 마이너스 1 분의 x 플러스 1", "3 이상" (`pipeline/speech/casual.js`) |
| 4. TTS | `tts_full.py` | `work/stitched/*` → `work/audio/*.wav` | Azure Neural TTS; plain and SSML versions per problem for A/B listening |

The split exists because no single tool crosses the whole gap: the OCR emits
math notation, not words, so its output cannot go straight to a TTS voice
(which would spell out or skip the LaTeX). Stage 2 exists because the OCR
emits math in three inconsistent shapes (`$...$`, unicode `x²≤`, plain
`2x(3x+1)`) — without it, stage 3 would only find the spans that happened to
arrive already delimited. Stage 3 is the actual subject of the project:
turning LaTeX into *Korean* math speech, which only SRE attempts.

Two files are investigation tools, not stages: `pipeline/speech/probe.js` (does SRE
support Korean math speech at all, and in which domains/styles?) and
`scripts/tts_probe.py` (is the resulting Korean speech intelligible by ear? A/B wavs).
What each one established is in docs/FINDINGS.md, the two 2026-08 entries "SRE
speaks Korean math" and "Is the Korean math speech intelligible by ear?".

## Results

> [!TIP]
> **Guidance.** The section most often left empty, and the most important one.
>
> Answer:
> - For each research question above, what was the answer?
> - How far did it get, and where did it stall?
> - What is that judgement based on — what did you see or hear?
> - What turned out differently from what you expected?
>
> One rule: distinguish what you actually verified from what you are assuming.
> The code comments already do this ("confirmed from real output, not assumed" /
> "verify by ear"). If something has not been checked, write that it has not
> been checked — a document that says so is more trustworthy, not less.
>
> Give the things that did not work the same weight as the things that did. In
> research a negative result is a result, not an appendix.

**Verified.** The LaTeX → Korean stage reads most of the 초·중 curriculum
correctly. 60 notations drawn from the curriculum were run through the real
chain and judged on one criterion — can a listener reconstruct the expression
from sound alone? 43 read correctly, 9 read awkwardly, 4 were not conveyed at
all (issue #20 carries the full table). Arithmetic, equations, functions and
fractions read well at every level; the failures cluster in geometry symbols
and ratio notation. The strongest single result is the quadratic formula: SRE
spells the fraction out as 분모가/분자가, so a compound expression keeps its
structure in sound.

A 66-case golden suite (`eval/cases.json`) runs the OCR → normalize → speech
chain on labelled snippets and checks the Korean against `must`/`mustnot`
substrings. 60 pass; 6 are marked `known`, which is how this project records a
struggle it has chosen to document rather than fix.

**Negative results, same weight.** Three things did not work, and one of them
shapes the whole design:

- *SRE cannot read 순환소수 at all.* It names the decoration — `$0.2̇4̇$` →
  "0 마침표 2 위의 점 4 위의 점" — identically for the combining-dot, `\dot{}`
  and `\overline{}` encodings. No domain or style helps. A reading exists only
  because `speak.js` intercepts the span before SRE sees it (#17).
- *OCR loses the notation before any of that matters.* PaddleOCR-VL drops the
  printed dots, so the number arrives as a plain `0.24`. `dot_check.py` can
  restore them from context, but a plain `run.py` never calls it (#15).
- *Single-span measurement overstated coverage.* The 60-notation sweep used one
  labelled span each and reported `5cm` as correct. It is — but the form real
  worksheets produce, `$r = 3 cm$` with a space, was spelled "3 c m" until it
  was caught by running the whole `work/runs/` corpus through the chain instead. The
  method, not the engine, was the failure.

**Not checked.** Everything above is the LaTeX → Korean stage. Whether the
result is *intelligible by ear* is a separate question and largely open: the
`<say-as>` markup shipped without an ear check, the four grouping cases in
`tts_probe.py` have no recorded verdict, and the chosen 순환소수 reading was
picked on paper rather than by listening (#17). Where a number passes through
as digits, how the Azure voice pronounces it is unmeasured.

## Worked example

> [!TIP]
> **Guidance.** Take one problem and show every stage of it: source image, OCR
> output, normalized LaTeX, the Korean speech string, the audio file. Paste the
> real output of each stage in a code block and keep the commentary minimal.
>
> Why bother: it is faster to understand than any description, and it doubles as
> a reference point later — "this is what it used to produce".
>
> Which problem: `question_1.png` is the candidate. Its OCR output contains a
> real broken-parenthesis case, so the example itself shows what the normalize
> stage is for. That is more useful than an example where everything already works.

`fixtures/question_1.png`, a 중3 inequality problem, at every stage. It is the useful
example precisely because the OCR gets something wrong.

**1. OCR** — `python pipeline/ocr_vl.py fixtures/question_1.png` → `work/output/question_1.md`

```
24. $x$에 대한 일차부등식 $3(x-k)\leq2x+5$가 모든 음의 정수 $x$에 대하여
성립하고, 자연수 $x$에 대하여 성립하지 않는다고 할 때, 상수 $k$의 값의 범위는
$p\leq k<q(p, q$는 상수)이다. 이때 $p^{2}+9q^{2}$의 값을 구하시오.
```

Note `$p\leq k<q(p, q$` — the model put the closing `$` too late, so the math
span swallowed "(p, q" and the Korean that follows it.

**2. Normalize** — `python pipeline/normalize.py work/output/question_1.md`

```
24. $x$에 대한 일차부등식 $3(x-k)\leq2x+5$가 모든 음의 정수 $x$에 대하여
성립하고, 자연수 $x$에 대하여 성립하지 않는다고 할 때, 상수 $k$의 값의 범위는
$p\leq k<q$(p, q는 상수)이다. 이때 $p^2+9q^2$의 값을 구하시오.
```

Two changes: the span is cut at the unmatched `(` so the prose is ejected back
out of the math, and `^{2}` is canonicalized to `^2`. This is the one place
`normalize.py` deliberately cuts up content it was handed.

**3. Speech** — `node pipeline/speech/speak.js --write ./work/stitched "…norm.md"`

```
24. x 에 대한 일차부등식 3 곱하기 괄호 열고 x 빼기 k 괄호 닫고 는 2 x 더하기 5
보다 작거나 같다 가 모든 음의 정수 x 에 대하여 성립하고, 자연수 x 에 대하여
성립하지 않는다고 할 때, 상수 k 의 값의 범위는 p 는 k 보다 작거나 같다 , k 는 q
보다 작다 (p, q는 상수)이다. 이때 p 제곱 더하기 9 q 제곱 의 값을 구하시오.
```

With `--casual`, which the web service uses, the same problem reads:

```
24. x 에 대한 일차부등식 3 괄호 열고 x 마이너스 k 괄호 닫고 는 2 x 플러스 5
이하 가 모든 음의 정수 x 에 대하여 성립하고, …
```

Had the span not been repaired at stage 2, "(p, q" would have been read as
arithmetic and the Korean inside it spelled out letter by letter.

**4. Audio** — `python pipeline/tts_full.py` → `work/audio/question_1-full-plain.wav` and
`-full-ssml.wav`, for A/B listening.

The chain $p\leq k<q$ is read as two statements, "p 는 k 보다 작거나 같다 , k 는 q
보다 작다": `speak.js` cuts a chain into its pairs. SRE alone says "p 작거나
같다 k 작다 q", with no particles, which is the reading `tts_probe.py` case 3
exists to test by ear.

## Layout

| Path | What is there |
|---|---|
| `pipeline/` | `run.py` runs the whole pipeline, image or PDF → wav. One file per stage: `pdf_to_images.py` (0), `ocr_vl.py` (1), `dot_check.py` (1.5), `normalize.py` (2), `tts_full.py` (4); `llm.py` and `azure_tts.py` are their OpenAI and Azure clients. Stage 3, LaTeX → Korean speech, is Node: `pipeline/speech/` (`speak.js`, `casual.js`; `probe.js` is the experiment the folder began as) |
| `backend/` | The pipeline as a web API on Modal |
| `scripts/` | Eval harnesses, listening probes and the backend smoke test — nothing the pipeline needs |
| `fixtures/` | Sample inputs with their `.expect` sidecars, and the span-grammar cases both test suites read |
| `eval/` | Golden cases and the record of problems found |
| `tests/` | pytest suite |
| `docs/` | API reference, the findings log (`docs/FINDINGS.md`), worksheets |
| `experiments/` | The listening experiments: `30 problems/` (problems, both sets of audio, the script that made them), `survey/` and `survey_full/` (what listeners heard, choices, answer key), and the two survey zip files as sent out |
| `heldout/` | The held-out accuracy test: sources, readings and judge verdicts (`results/`), hand-grading sheets, logs. The page images are not in git |
| `demo/` | Screenshots of the website and the phone app |

Everything the pipeline and the eval scripts write goes under `work/`, which is
not in git: `work/pages/`, `work/output/`, `work/stitched/` and `work/audio/`
from the stages, `work/runs/` from the eval scripts, and `work/inbox/`, where
you drop PDFs for `inbox_eval.py`.

## Running it

Two dependency trees — Python **and** Node:

```sh
python3.11 -m venv venv && venv/bin/pip install -e ".[all]"
cd pipeline/speech && npm install && cd ../..
```

The install is editable: it puts `pipeline/` and `backend/` on the path as
packages, which the scripts and the backend import from. The dependencies are
grouped in `pyproject.toml`, so a smaller install works too — `.[tts]` for
stage 4 alone, `.[test]` for the tests without the OCR stack.

**First run is expensive:** `ocr_vl.py` downloads model weights (hundreds of
MB) to `~/.paddlex/official_models/`, and CPU inference takes tens of seconds
per image. Both are printed at runtime; it is not hung.

**Credentials** — a plain run is fully local except stage 4. Two things cost
money, and both are opt-in:

| What | Needs | When it is charged |
|---|---|---|
| Stage 4, Azure TTS | `AZURE_SPEECH_KEY` + `AZURE_SPEECH_ENDPOINT` (or `AZURE_SPEECH_REGION`) | Every run that reaches it; skip with `--skip-tts` |
| Stage 1.5, dot restore | `OPENAI_API_KEY` | Only with `run.py --dots`, and only for a page carrying both a decimal and a repetition signal |
| `scripts/inbox_eval.py`, `scripts/dot_eval.py` | `OPENAI_API_KEY` | Eval drivers, run on demand |

Stages 0–3 are otherwise local: OCR runs on your CPU and the speech stage is a
local Node process. Copy `.env.example` to `.env` in the repo root, or
export the same variables.

`pipeline/run.py` chains everything:

```sh
python pipeline/run.py fixtures/question_1.png          # image → wav
python pipeline/run.py fixtures/kma_sheet_13_8_prob.pdf      # PDF → pages → wav
python pipeline/run.py --dir work/pages --skip-tts       # stop before Azure synthesis
```

Per-stage skip flags (`--skip-ocr`, `--skip-normalize`, `--skip-speak`,
`--skip-tts`) reuse the previous stage's artifacts, and every stage is still
runnable alone:

```sh
python pipeline/ocr_vl.py fixtures/question_1.png --out ./work/output
python pipeline/normalize.py --dir work/output
node pipeline/speech/speak.js --ssml --write ./work/stitched --dir ./work/output
python pipeline/tts_full.py --stitched ./work/stitched --out ./work/audio
```

Checks:

```sh
venv/bin/python -m pytest tests/       # normalize.py contract + span grammar
cd pipeline/speech && node --test            # JS span grammar (same fixtures) + SSML checker
python pipeline/ocr_vl.py --eval fixtures       # OCR each image, score against *.expect sidecars
```

- `<image>.expect` sidecars hold ground truth (`math` / `none`); images
  without one score as `unverified`.
- `speak.js` prints a per-file `SUMMARY:` line and, with `--strict`, exits
  non-zero when a formula stitched as salvage or a placeholder (`run.py` uses
  this to stop before paying Azure to read a placeholder aloud).
- Larger harnesses, in `scripts/`: `tts_eval.py` (golden cases + lint),
  `inbox_eval.py` (drop PDFs in `work/inbox/`, OCR → stitch → LLM judge),
  `dot_eval.py` (순환소수 dot restoration), `photo_eval.py` (phone photos of a
  fixture read with and without PaddleOCR's page clean-up, scored against the
  clean original), `tts_hear.py` (what Azure's recognizer hears in the audio).

## Web backend (Modal)

The Expo app that uses it (iOS, Android, web) is kept outside this repository.

`backend/modal_app.py` runs the same pipeline as a web API on
[Modal](https://modal.com): `POST /jobs` with an image, poll `GET /jobs/{id}`
for every stage's output, then fetch the MP3 from `GET /audio/{id}`. Each
stage's text is returned as soon as it is ready, so a client can show the OCR
and spoken text before the audio is done, and `POST /warmup` lets the app start
a GPU worker when it opens, before the user uploads. The endpoints, JSON and
error codes are in [docs/API.md](docs/API.md).
`backend/job.py` calls the existing stage code unchanged. It differs from
`run.py` only where a service needs it to: the OCR model stays loaded, stage 4
synthesizes only the SSML version, and an exhausted Azure quota still returns
the text stages, reported as `audio.status: "quota_reached"`.

Everything heavy runs on Modal: the image builds remotely and OCR runs on an A10.
Your machine only needs the Modal client (`pip install -e ".[backend]"`, then
`modal setup`). Azure credentials come from a Modal Secret, never from `.env`:

```sh
modal secret create azure-speech SPEECH_KEY=<key> SPEECH_REGION=<region>   # once
```

**Deploy.** The first deploy builds the image: the CUDA Paddle install, Node,
the stage 3 Node packages, PaddleX's vLLM server in a virtual environment of
its own (`/opt/vllm`), and the OCR weights baked in so cold starts don't
download them. This takes a while. Later deploys reuse those layers unless
dependencies change.

The worker starts from a Modal memory snapshot that holds the GPU's memory too
(alpha at Modal). The first container after a deploy loads everything, puts
the OCR server to sleep and is snapshotted; a later container is restored and
only wakes the server. A deploy makes the snapshot obsolete, and Modal's
documentation says a GPU function needs two or three snapshots per GPU type,
so the first starts after a deploy load in full: 94 s on the A10 in the
experiment, against 18 s for the worker before it (docs/FINDINGS.md,
2026-12-21). Start a worker a few times before users do: the smoke test below,
three times, two minutes apart. If the server does not wake after a restore,
the worker starts it again in full and says so in its log. After changing the
`azure-speech` secret, deploy again, so that no worker is restored with the
key it had at its snapshot.

```sh
modal deploy backend/modal_app.py
# -> https://<workspace>--mathtts.<region>.modal.run  (the exact URL is printed)
```

**Dev server.** Hot-reloads on file changes and stops on Ctrl-C:

```sh
modal serve backend/modal_app.py
# -> https://<workspace>--mathtts-dev.<region>.modal.run
```

**CORS origins.** Browser origins come from one value, read at deploy/serve
time. Separate several with commas. Localhost dev ports (3000, 5173, 8081) are
always allowed, and non-browser clients are not affected:

```sh
MATHTTS_CORS_ORIGINS="https://app.example.com,https://www.example.com" modal deploy backend/modal_app.py
```

**Smoke test** against the deployed URL. It only sends HTTP requests and
checks every stage:

```sh
python scripts/smoke_test.py https://<workspace>--mathtts.<region>.modal.run
python scripts/smoke_test.py https://<workspace>--mathtts.<region>.modal.run --repeat 2   # cold, then warm
python scripts/smoke_test.py https://<workspace>--mathtts.<region>.modal.run --warmup-lead 20   # /warmup 20 s before the upload
```

**Page timing** against the metering deployment (`MATHTTS_METER=1 modal deploy
backend/modal_app.py`; every job is billed, and that app has no job limit, so
stop it when the run is over). It prints the median and the worst page for
first audio and for done, per stage, warm and cold, and counts what went wrong:

```sh
python scripts/page_timing.py --url https://<workspace>--mathtts-meter.<region>.modal.run --save heldout/timing/NAME.json --note "code COMMIT, A10"
modal app stop mathtts-meter
python scripts/page_timing.py --show heldout/timing/NAME.json --against heldout/timing/OTHER.json
```

A run is 21 warm pages, 5 of them a second time (how far two timings of one
page are apart is the smallest change the table can show; `--no-again` leaves
it out) and the same 5 cold: 32 jobs and about 75 minutes, 40 of them waiting.
Its clock stands still while the computer sleeps: keep the computer awake (on
a Mac, `caffeinate -i python scripts/page_timing.py ...`). A job timed across
a sleep is listed and left out. The run stops by itself at an upload answered
429 and after 3 jobs in a row without a time to done or to first audio; the
saved file names the pages it set out to time, and `--show FILE FILE` reads a
cut-short run and the run that timed the rest as one.

`heldout/timing/baseline.json` was rebuilt from a run that
`scripts/meter_modal.py` timed (a new connection for every request, and 0.5 s
of sleep after each answer), so its seconds to done were not measured the way
this command measures them; a simulation of the two loops puts the old one
about 0.3 s later. Compare two runs of this command where both exist, and keep
`baseline.json` for the three stage rows, which are the server's own seconds.

With `--answers work/metering/heldout3/NAME` the same jobs can be graded:
`python scripts/grade_readings.py grade --run heldout3 --limit 21 --pipeline-route NAME/warm --grading judge-NAME`.
With `--meter-run RUN` (a new name) they can be priced, before the app is
stopped: `python scripts/meter_modal.py fetch --run RUN`, then
`python scripts/meter_report.py --run RUN`. The pages timed twice are route
`modal-again` there, and their seconds are kept out of the warm pass's cost.

Limits, all set at the top of `backend/modal_app.py` and `backend/limits.py`:
5 MB uploads, image types only, 10 jobs per IP per hour, 2 concurrent GPU
workers, a 90 s idle scale-down, and 24 h retention for uploads, audio and job
records. Rejected uploads never start a GPU job. OCR runs in a child process
(`backend/ocr_proc.py`) with `FLAGS_allocator_strategy=naive_best_fit`: Paddle's
default GPU allocator hangs the first OCR call in a fresh process most of the
time. The child is also killed if a call takes over 300 s, so a hung OCR call
cannot keep a GPU running (see docs/FINDINGS.md, 2026-10-16). The child finds
the blocks of a page and has them read by PaddleX's vLLM server, which the
worker starts beside it in the same container (`backend/ocr_server.py`) and
which reads the blocks of a page at the same time: OCR of the median exam page
took 1.3 s that way on an A10 against 31 s one block at a time on a T4
(docs/FINDINGS.md, 2026-12-21). `tests/test_backend.py`
covers the upload, quota and rate-limit helpers and the per-stage status
(`backend/progress.py`) without Modal.

The OCR checks behind those findings are a separate Modal app, `mathtts-diag`
in `scripts/modal_diagnostics.py`, run with `modal run` and never deployed. The
deployed `mathtts` app has only the worker, the web API and the hourly cleanup.
Its GPU checks load PaddleOCR-VL in the OCR process itself, as the worker did
until it was given the server. The worker image no longer holds that copy of
the model, so PaddleX downloads it when a check loads its models.

```bash
modal run scripts/modal_diagnostics.py::selftest       # CPU only: hard kill of a fake hang
modal run scripts/modal_diagnostics.py::fresh_test     # first OCR call in N fresh processes
    --gpu T4|L4  --allocator naive_best_fit|default  --n 10
modal run scripts/modal_diagnostics.py::output_check   # golden images: OCR text vs work/output/
modal run scripts/modal_diagnostics.py::stack_check    # native state of a default-allocator hang
modal run scripts/modal_diagnostics.py::cpu_check      # one image, device="cpu", no GPU
modal run scripts/modal_diagnostics.py::warm_timing    # load, 1 first call, N warm calls
    --gpu T4|L4  --n 5
```

Known OCR error: on a question image that is no longer in the repo (it was
`kr question 2.png`; see git history) the model drops the braces in
−2⁵ ÷ {(−2)⁴ × (−2)}, on GPU and CPU alike, which changes the math that is read
aloud. Its saved output from then, which had the braces, was not raw model
output (it appears to have been edited by hand) and was never an OCR reference
(docs/FINDINGS.md, 2026-10-16).

## Limitations and what is unverified

Deliberately not handled (the reasoning is in docs/FINDINGS.md, 2026-08 "Why a
heuristic, not a LaTeX parser"):
a lone variable with no math signal stays unwrapped (`x의` stays `x의` — the
alternative risks `A형` → `$A$형`); bare numbers and list numbering stay
text; ambiguous digit ranges are accepted as a known edge.

Not yet checked: whether SRE's `<say-as>` tags audibly improve the speech.
The attribute is now rewritten to Azure's documented `"characters"` (see
`speak.js`), but the A/B ear check with `tts_probe.py` has not been done.
Whether SRE's Korean fraction/relation grouping is intelligible by ear is
likewise an open listening question — `tts_probe.py`'s four cases exist for
it.

순환소수 (repeating decimals) had two independent problems. Both are now
addressed — but the first repair is opt-in, so a *default* run still mis-reads
a printed one. That is a deliberate choice, not a gap, and it is the honest
caveat on this whole section.

*The notation is lost (repaired by `--dots`).* PaddleOCR-VL drops the small
dots printed above the repeating digits, so `0.2̇4̇` arrives as a plain `0.24`
and would be spoken as if it terminated. Stage 1.5 (`run.py --dots`, settled
in #15) restores them from surrounding context with a text-only LLM pass. It
is off by default for two reasons that outlive each other: it is the only
stage besides Azure TTS that costs money, and a wrong dot **corrupts** a
correct number where a missing one merely reproduces the status quo —
`scripts/dot_eval.py` measures precision and recall per number for exactly that
asymmetry. Without `--dots`, a printed 순환소수 is still read as terminating.

*The reading (decided, #17).* SRE itself cannot read the notation — it names
the decoration instead of interpreting it, whatever the encoding; measured
against SRE 5.0.0-rc.4 (clearspeak/default, 2026-08):

| Span | Spoken by SRE |
|---|---|
| `$0.2̇4̇$` (combining U+0307, what OCR and `dot_check.py` produce) | `0 마침표 2 위의 점 4 위의 점` |
| `$0.\dot{2}\dot{4}$` (what `normalize.py` emits for the row above) | identical to the row above |
| `$0.\overline{24}$` | `0 마침표 24 윗줄` |
| `$0.1\dot{6}$` | `0.1 6 위의 점` |

So `speak.js` now intercepts `\dot{}`/`\overline{}` decimals before SRE and
speaks them directly as **reading C** from the #17 experiment — pattern twice,
then 반복: `0.2̇4̇` → "영 점 이사 이사 반복". Chosen 2026-09-21 over two
competing candidates (`scripts/dot_reading_probe.py` generates all three, and the
A/B wavs to compare them). One limit is recorded rather than cleared: on a
PARTIAL repetend, C separates `0.12̇3̇` from `0.1̇23̇` by phrasing alone, which
a TTS voice may flatten. See `docs/findings/17_repeating_decimals.md`.

Known failure: `page.png`'s pseudo-LaTeX integral does not parse; it stitches
via the best-effort salvage path (visible in the `SUMMARY:` line).

## Verified versions

| Component | Version | Date checked |
|---|---|---|
| paddleocr / paddlex / paddlepaddle | 3.8.0 / 3.8.0 / 3.3.1 | 2026-12 |
| speech-rule-engine | 5.0.0-rc.4 | 2026-07 |
| temml | ^0.13.3 | 2026-07 |
| azure-cognitiveservices-speech | 1.50.0 | 2026-07 |
| Azure SSML say-as docs (`characters`) | page dated 2026-02 | 2026-08 |
| pypdfium2 | 5.11.0 | 2026-08 |

Environment used: macOS arm64 (Apple Silicon), Python 3.11 venv, CPU-only
(no CUDA).

## Tools used

- [PaddleOCR-VL](https://github.com/PaddlePaddle/PaddleOCR) — local Korean + math OCR (stage 1)
- [temml](https://temml.org/) — LaTeX → MathML (stage 3)
- [speech-rule-engine](https://github.com/Speech-Rule-Engine/speech-rule-engine) — MathML → Korean math speech (stage 3)
- [Azure Speech](https://learn.microsoft.com/azure/ai-services/speech-service/) — Korean neural TTS (stage 4)
- [pypdfium2](https://github.com/pypdfium2-team/pypdfium2) — PDF page rendering (stage 0)

---

> [!IMPORTANT]
> **Self-check — go through this once everything is filled in, then delete this block.**
>
> It is done when someone who never opens the source can answer all of these from
> this README alone.
>
> - [ ] Whose problem does this solve, and what is it? (one sentence)
> - [ ] What was being investigated?
> - [ ] Did it work, and what is the evidence?
> - [ ] What was tried that did not work?
> - [x] Can I run one problem through to audio on my own machine, and do I know in
>       advance what the first run costs in time and disk?
> - [x] Which parts are known-broken, and which are simply unverified?
> - [x] Which claims were actually verified, against which versions, on what date?
>
> And one that applies to you specifically as the author:
>
> - [x] Six months from now, reading this README, will you still know why math is
>       normalized to `$...$` and why `engine="transformers"` must not be added?
>       (both are recorded in docs/FINDINGS.md, the two 2026-07 entries — issue #3)
>
> If any of these has no answer, that section is not finished.
