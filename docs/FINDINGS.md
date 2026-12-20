# Findings

A dated log of what was tried, what happened, and what it changed. This is the
research record for the project; `README.md` carries the summary and the
conclusions, this file carries the trail that led to them.

> [!IMPORTANT]
> **This file is a scaffold being filled in.** See issue #12.
>
> Every blockquote marked **Guidance** is scaffolding, not content — delete each
> one as you use it, and delete this notice once the log is under way.
>
> **Order.** Oldest first; append new entries at the bottom. Read top to bottom
> and the file tells the story of the project, which is what a reader who is not
> you will want. You do not need a summary at the top — that is what the README's
> *Results* section is for.
>
> **Entries can be three lines.** The one thing that kills a log like this is
> feeling like homework. A short entry written the same day beats a thorough one
> that never gets written. If an experiment took two minutes, its entry can too.
>
> **Write it as you go, not at the end.** The details that matter — the exact
> error, the version, what you expected — are gone within a week.

## Entry template

> [!TIP]
> **Guidance.** Copy the block below for each new entry. Keep the headings; drop
> any line that has nothing to say. `Result` is the one to be careful with: state
> plainly whether you checked something or are assuming it, in the same way the
> code comments already do ("confirmed from real output, not assumed").

```markdown
## YYYY-MM-DD — one-line title

**Question.** What were you trying to find out?

**What I did.** Enough that you could repeat it — tool, version, input, command.

**What happened.** The actual observation. Paste real output when it is short.

**Result.** What you now believe, and whether it is verified or assumed.

**Changed as a result.** Code, design, or plan — or "nothing".

**Still open.** What this did not answer. (Delete if nothing.)
```

## Entries

> [!TIP]
> **Guidance.** Write entries below this line, oldest first.
>
> Nothing here yet — but the project has already produced findings that live only
> in code comments, where a reader will not find them. Those are your first
> entries, and most of the content already exists; it needs a date and a sentence
> of conclusion. Work through them in whatever order you remember them.
>
> - [x] **Does SRE support Korean math speech at all, and in which domains and
>   styles?** This is what `sre-probe/index.js` was built to answer. Include the
>   part that was surprising: clearspeak "styles" turned out to be combinatorial
>   preference toggles rather than distinct named styles.
> - [x] **What does PaddleOCR-VL's raw output actually look like?** The whole
>   downstream chain depends on the `$...$` convention. Record what you saw that
>   confirmed it — `ocr_vl.py` says it was confirmed from real output, but the
>   evidence itself is now lost (issue #3).
> - [x] **`engine="transformers"` crashes the paddle-only layout model.** A trap
>   worth writing down before someone tries swapping the VL backend again — which
>   will be you (issue #3).
> - [x] **Why a heuristic instead of a LaTeX parser?** `normalize.py` states the
>   decision; the log is where the reasoning and the alternatives you rejected go.
> - [x] **SRE's SSML envelope is rejected by Azure.** SRE emits
>   `<speak version="1.1" xml:lang="ko">` with no `<voice>`; Azure wants
>   `version="1.0"`, `xml:lang="ko-KR"` and a `<voice>` tag, so `speak.js` strips
>   and re-wraps it. Worth an entry because it is a non-obvious incompatibility
>   between two tools that both claim to speak SSML.
> - [x] **Is the Korean math speech actually intelligible by ear?** `tts_probe.py`
>   was built to answer this — four test cases, `1a` vs `1b` being the fraction
>   grouping test. The answer is not recorded anywhere. This is the single most
>   valuable missing entry: it is the question the whole project rests on.
> - [x] **Azure's transient "Codec decoding is not started within 2s".** Handled
>   with one retry in `tts_full.py:47`. Short entry — what you saw, how often, what
>   fixed it.
> - [x] **`interpret-as="character"` vs `"characters"`.** Still unresolved
>   (issue #9). Log it as an open question now, and add the answer when you check
>   it — a dated "unresolved" entry is a legitimate entry.
>
> Two of these — the OCR output convention and the `engine="transformers"` crash —
> are the findings issue #3 is about recovering. Writing them here is the same work.

---

> Entries below marked *(backfilled 2026-09-21)* were recovered from code
> comments and issue history rather than written at the time. Where the original
> evidence was lost, the entry says so instead of reconstructing it.

## 2026-07 — PaddleOCR-VL emits inline math as `$...$` *(backfilled 2026-09-21)*

**Question.** What does the OCR's raw output actually look like? Every stage
downstream assumes a `$...$` convention.

**What I did.** Ran `ocr_vl.py` over the repo fixtures on macOS arm64 CPU —
paddleocr 3.7.0 / paddlex 3.7.2 / paddlepaddle 3.3.1 — and read the markdown it
wrote to `output/`.

**What happened.** Inline math arrives wrapped in single dollars, verbatim:

```
4.  $ -2^5 \div \{(-2)^4 \times (-2)\} $를 계산하시오.
... 범위는 $p\leq k<q(p, q$는 상수)이다. 이때 $p^{2}+9q^{2}$의 값을 ...
```

The second line also shows the model closing a span too late, swallowing
"(p, q" and the Korean after it.

> **Correction (2026-10-16).** The first line is not verbatim model output.
> The model wrote it without the braces; see the 2026-10-16 entry "OCR drops the
> braces in `kr question 2.png`". The `$...$` convention itself stands: the
> unedited output uses it too.

**Result.** Verified from real output, not assumed. The model cannot be made to
emit any other delimiter, so `normalize.py` canonicalizes whatever arrives.

**Changed as a result.** The `$...$` grammar became the single contract between
stages — `normalize.SPAN`, imported by `ocr_vl.py` and mirrored in `speak.js`,
with `eval/fixtures/span_cases.json` checked by both test suites (#4).

**Still open.** The original run's console output is gone; only the fixture
markdown in `output/` survives as evidence. That loss is what issue #3 was
about, and it is the reason this log exists.

## 2026-07 — `engine="transformers"` crashes the pipeline *(backfilled 2026-09-21)*

**Question.** Can the VL recognizer be swapped to a transformers backend?

**What I did.** Passed `engine="transformers"` to `PaddleOCRVL(...)`.

**What happened.** The pipeline crashed. `engine=` is a GLOBAL switch applied to
every sub-model, including the PP-DocLayoutV3 layout model, which is paddle-only.

**Result.** Verified. The knob that actually selects the VL recognizer backend
is the separate `vl_rec_backend=` ("native" = in-process, no server; the
`*-server` values need a running server and `vl_rec_server_url`).

**Changed as a result.** `ocr_vl.py` leaves `engine` unset and passes
`vl_rec_backend="native"`, with the trap written into its module docstring.

**Still open.** Nothing — but this is the entry to reread before trying it again.

## 2026-08 — SRE speaks Korean math; its "styles" are preference toggles *(backfilled 2026-09-21)*

**Question.** Does speech-rule-engine support Korean math speech at all, and in
which domains and styles?

**What I did.** `sre-probe/index.js`, against SRE 5.0.0-rc.4. Capabilities come
from `sre -c ko --opt`, which lists only LOADED locales — hence the `-c ko`.
Re-measured 2026-09-21 while writing this entry.

**What happened.** Korean is supported in both `clearspeak` and `mathspeak`.
The surprise was the shape of "style": `mathspeak` has three real named styles
(brief, default, sbrief), while `clearspeak` exposes ~30 COMBINATORIAL
preference toggles instead — `Fraction_Over`, `Paren_Speak`,
`AbsoluteValue_AbsEnd`, `ImpliedTimes_None` and so on. They are not alternative
voices; they are individual switches.

**Result.** Verified. Also, two API facts worth keeping: `setupEngine()` returns
a Promise and must be awaited, while `toSpeech()` is then synchronous.

**Changed as a result.** `clearspeak/default` became the register used for the
stitched view, `mathspeak/default` the unambiguous cross-check.

**Still open.** The toggles were never systematically tried, and that turned out
to matter — see the 2026-09-21 entry on `Paren_Speak`.

## 2026-08 — SRE's SSML envelope is rejected by Azure *(backfilled 2026-09-21)*

**Question.** Can SRE's SSML output be handed straight to Azure Neural TTS?

**What happened.** No. Two tools that both claim to speak SSML disagree on the
envelope. SRE emits `<speak version="1.1" xml:lang="ko">` with no `<voice>`;
Azure requires `version="1.0"`, `xml:lang="ko-KR"` and a `<voice>` element.
Azure rejects SRE's document outright.

**Result.** Verified. `speak.js` strips each span to its inner markup and
re-wraps the whole document in the Azure envelope.

**Changed as a result.** `ssmlInner()` plus `AZURE_SSML()` in `speak.js`. Since
that envelope is assembled by string-joining regex-extracted markup and nothing
parses it until Azure does, `checkWellFormed()` was added to catch a stray `<`,
an unclosed tag or bad nesting locally rather than as a stage-4 synthesis error
(#11).

## 2026-08 — `interpret-as="character"` is not a documented Azure value *(backfilled 2026-09-21)*

**Question.** SRE writes `interpret-as="character"`. Does Azure accept it?

**What I did.** Checked Azure's SSML pronunciation page on learn.microsoft.com
(page dated 2026-02, checked 2026-08) against SRE's output.

**What happened.** Azure's `say-as` table lists `characters` and `spell-out`.
The singular `character` is not a documented value, so Azure would silently
ignore the tag — and the disambiguation the whole SSML path exists for would be
lost, with no error to notice.

**Result.** Verified against documentation, NOT by ear. `ssmlInner()` rewrites
the attribute during the re-wrap (issue #9).

**Still open.** Whether the `say-as` tags audibly change anything at all is
unmeasured. Shipping a fix for a silent failure on documentation alone is
exactly the kind of thing this log should flag.

## 2026-08 — Azure's transient "Codec decoding is not started within 2s" *(backfilled 2026-09-21)*

**What happened.** Synthesis calls intermittently failed with
`Codec decoding is not started within 2s`. Not reproducible on demand and not
tied to any particular input.

**Result.** Treated as transient, on the evidence that a retry succeeds. One
retry has been enough every time observed; no frequency was recorded, which is
the one thing this entry should have and does not.

**Changed as a result.** One retry in `tts_full.py`, and the same pattern in
`question_audio.py` and `dot_reading_probe.py`. A failure is printed rather than
raised so one bad call cannot kill a batch.

## 2026-08 — Why a heuristic, not a LaTeX parser *(backfilled 2026-09-21)*

**Question.** `normalize.py` has to find math in OCR text that arrives in three
inconsistent shapes (`$...$`, unicode `x²≤`, plain `2x(3x+1)`). Parse it, or
pattern-match it?

**Result.** A heuristic, deliberately. A parser needs to know where math STARTS,
and that is the part the OCR does not tell you: there is no reliable way to
distinguish a lone variable from a stray letter, so "x의 값" must stay prose
while "3x" becomes math. The rule adopted is to err toward NOT wrapping — a
missed span is read as prose, while a false one is spelled out letter by letter,
which is far worse to listen to.

**Changed as a result.** `normalize.py` wraps a bare run only on a clear signal
(super/subscript, unicode math symbol, letter-digit adjacency, an operator
between operands, a leading negative, parenthesised alphanumerics, an
absolute-value pair, a ratio, a repeating-decimal dot). Its docstring lists the
DOESN'T cases as deliberate misses, and `tests/test_normalize.py` keeps the
should-not cases alongside the should ones.

**Still open.** The heuristic keeps being wrong in ways only real pages reveal —
seven separate wrapping bugs were found in one 2026-09-21 session by running the
whole corpus, none by the unit tests.

## 2026-08 — Is the Korean math speech intelligible by ear? UNRESOLVED

**Question.** The question the whole project rests on. `tts_probe.py` was built
to answer it: four cases, `1a` vs `1b` being the fraction-grouping test — does a
300 ms pause make "2 분의 x 더하기 1" group as (x+1)/2 rather than x/2 + 1?

**What happened.** The wavs can be generated. **No verdict has been recorded**,
here or anywhere else.

**Result.** Unknown, and logged as unknown deliberately. Everything the project
claims about quality is currently about the LaTeX → Korean stage; whether the
result is *understandable* is unmeasured. The same gap covers the `<say-as>`
markup (above) and the 순환소수 reading (below), which was chosen on paper.

**Still open.** All of it. Cost: `python tts_probe.py`, then listen to eight
files. This is the cheapest high-value experiment left in the repository.

## 2026-09-21 — 순환소수 need a reading of their own; SRE cannot supply one

**Question.** What should a listener hear for `0.2̇4̇`, and which candidate
Korean reading stays unambiguous by ear?

**What I did.** Measured what SRE-ko emits for every encoding of a repeating
decimal (SRE 5.0.0-rc.4, `clearspeak/default`, via `sre-probe/speak.js`), then
wrote three candidate readings as functions in `dot_reading_probe.py` and
generated its five-case table with `python dot_reading_probe.py --dry-run`.

**What happened.** SRE names the decoration instead of reading the number, and
does so identically whatever the encoding:

```
$0.2̇4̇$             ->  0 마침표 2 위의 점 4 위의 점
$0.\dot{2}\dot{4}$  ->  (identical to the row above)
$0.\overline{24}$   ->  0 마침표 24 윗줄
```

**Result.** Verified, by running the chain and not by reading the code: no SRE
domain or style produces a reading, so the reading has to be produced *before*
SRE sees the span. Reading C — "영 점 이사 이사 반복", the repetend twice then
반복 — was adopted as the project default on 2026-09-21. Recorded plainly: that
was a choice among the three candidates as written, **not** the outcome of the
listening test `dot_reading_probe.py` exists for. Its Prediction and Result
lines in `docs/findings/17_repeating_decimals.md` are still blank.

**Changed as a result.** `speak.js` intercepts `\dot{}`/`\overline{}` decimals
before temml/SRE and emits reading C directly, in both the plain and SSML
paths. Two regression cases in `eval/cases.json` — `repeating-decimal-dots` and
`repeating-decimal-overline` — assert "이삼 이삼 반복" and forbid "위의 점" and
"윗줄". They would have failed before the change: "위의 점" and "윗줄" are
exactly what the measurement above produced.

**Still open.** Whether reading C survives the case3-vs-case5 pair by ear. On a
partial repetend it separates 0.12̇3̇ ("일 이삼 이삼") from 0.1̇23̇ ("일이삼 일이삼")
by phrasing alone, and a TTS voice may flatten phrasing — that pair is the whole
point of the probe. Reading B marks the boundary with a word ("영 점 일 **다음**
이삼이 반복") and is the ready fallback; swapping `readRepeating()` is the change.
Separately, the dots are still *lost* before any of this can help: OCR drops
them and nothing in `run.py` calls `dot_check.py` (#15).

## 2026-09-21 — SRE has preference toggles for two things I fixed by interception

**Question.** Written while backfilling the entry above, which noted that
clearspeak's ~30 preference toggles were never systematically tried. Were any
of them relevant to the readings just fixed by hand?

**What I did.** Ran each candidate toggle against the `ko` locale directly:

```
Paren_Auto             (3,4)      ->  3 콤마 4
Paren_Speak            (3,4)      ->  괄호 열고 3 콤마 4 괄호 닫고
Paren_CoordPoint       (3,4)      ->  3 콤마 4
Paren_Interval         [3,4]      ->  3 콤마 4
AbsoluteValue_Auto     |x-2|+3    ->  절댓값 x 빼기 2 더하기 3
AbsoluteValue_AbsEnd   |x-2|+3    ->  절댓값시작 x 빼기 2 절댓값끝 더하기 3
```

**What happened.** `Paren_Speak` produces exactly the output `splitFences` was
written to produce, from a supported engine setting instead of a regex.
`AbsoluteValue_AbsEnd` solves the same scope problem `splitAbs` solves, by
bracketing the operand rather than moving the marker after it.

`Paren_CoordPoint` and `Paren_Interval` appeared to do nothing. That reading
was WRONG, and the correction is the more useful half of this entry: they do
work, in both `ko` and `en`, and they produce good Korean —

```
Paren_CoordPoint   (3, 4)   ->  좌표 3 콤마 4
Paren_Interval     (3, 4)   ->  열린 구간 3 에서 4 까지
```

— but only when the comma survives into the MathML. temml lexes `(3,4)` with
no space as a SINGLE token, `<mn>3,4</mn>`, reading the comma as a thousands
separator; `(3, 4)` with a space becomes `<mn>3</mn><mo separator>,</mo>
<mn>4</mn>`. No paren preference can fire on the first form because there is no
list there to recognize.

The consequence is bigger than the preferences. With the comma tokenized,
`Paren_Auto` — the DEFAULT — already speaks the fence:
`(-3, 4)` -> "괄호 열고 마이너스 3 콤마 4 괄호 닫고". The corpus writes 48 of
its 50 coordinate pairs with the space. So the real defect was never the
missing fence: it was `_INNER_MARKER` swallowing the pair before it reached
SRE at all, and once that was fixed the default reading was already correct.

**Result.** Verified by running them, in both locales. `AbsoluteValue_AbsEnd`
is a real alternative to `splitAbs`, though not a straight swap: it applies to
every absolute value including `|-4|`, where the prefix reading is already
complete, and "절댓값시작 / 절댓값끝" are compounds where the postfix form is
ordinary Korean.

`splitFences`' tuple half is a different story: it is mostly redundant. It
duplicates what `Paren_Auto` already does for the 48 spaced pairs, and the 2
unspaced ones would be better served by normalizing the spacing at the source
— which would also make `Paren_CoordPoint` and `Paren_Interval` available,
since they need the same tokenization.

**Changed as a result.** Nothing yet — recorded, not acted on. Swapping
`splitFences`' tuple half for `Paren_Speak` is the strongest candidate and
would delete code.

**Still open.** Two lessons, and the second only surfaced because the first
was written down wrong. I reached for interception without checking whether the
engine had a supported knob — and then, on finding two toggles that seemed
inert, concluded "listed but not implemented" from a single unspaced test case
instead of asking why. Testing `en` alongside `ko` would have shown the same
behaviour in both and pointed at temml rather than at SRE.

The other ~28 toggles remain untried. `ImpliedTimes_None`, `Fraction_Over` and
`Ellipses_AndSoOn` all look relevant to open items (the 번분수 collision,
`\cdots`), and the tokenization caveat above applies to all of them: a toggle
that looks inert may just be missing the structure it matches on.

## 2026-10-16 — PaddleOCR-VL hangs on a T4 container's first OCR call; neither more CPUs nor turning off queue mode fixes it

**Question.** The first deployed job on Modal (T4) never finished: it sat in
the OCR stage until the 600 s function timeout. Why, and what fixes it?

**What I did.** Diagnostic Modal functions on the worker image (in
`backend/modal_app.py`) that print the device, dtype and weight locations, time
OCR calls on `kr question 1.png`, and dump every thread's stack
(`faulthandler`) if a call is still running after 60 s. paddle 3.3.1 (CUDA
12.6 build), paddleocr 3.7.0, paddlex 3.7.2, Tesla T4.

Ruled out first: the model is on the GPU (`DocVLMLocalPredictor:
device=gpu`), the weights are baked into the image (no runtime download), and
the dtype is float32. paddlex only picks bfloat16 when
`paddle.amp.is_bfloat16_supported()`, which is False on a T4.

Then two hypotheses, each tested and each wrong:

1. **My prediction: the CPU allocation.** The default container has `nproc` = 1
   (so `OMP_NUM_THREADS` = 1); `cpu=4` would fix it. 10 calls in one container
   per configuration.
2. **The concurrency explanation.** paddlex's queue mode (`use_queues=True`, its
   default) runs layout (CV) and VLM in separate threads, which would touch the
   GPU for the first time concurrently. Test: `use_queues=False` (paddlex runs
   the stages one after the other in the calling thread), 20 fresh containers,
   one OCR call each.

**What happened.** Both were wrong.

```
cpu=default                     10 ok, 0 hangs   9.8 s first call, then 4.5–4.7 s
cpu=4                            0 ok, 1 hang    hung on call 1 (GPU 0 %, after 60 s)
use_queues=False, 20 fresh      13 hangs         run stopped early: success count never printed
```

With `use_queues=False` the hang is single-threaded. Each of the 13 stack dumps
has exactly three threads: the OCR call, Modal's event loop and the main
thread, with no paddlex worker threads. Every one is stuck at the same place,
with the GPU idle:

```
ocr-call (the only thread doing OCR; use_queues=False)
  ocr_vl.py:102  run_image -> pipeline(device).predict(...)
  paddleocr/_pipelines/paddleocr_vl.py:186  predict
  paddlex/inference/pipelines/_parallel.py:161  predict
  .../paddleocr_vl/pipeline.py:1189  predict -> _process_vlm        (non-queue path)
  .../paddleocr_vl/pipeline.py:959   _process_vlm
  .../paddleocr_vl/pipeline.py:743   get_layout_parsing_results
  .../paddleocr_vl/pipeline.py:517   _paddleocr_vl_run_vl_recognition_batches
  .../models/doc_vlm/predictor.py:248  process -> self.infer.generate(
  .../doc_vlm/modeling/paddleocr_vl/_paddleocr_vl.py:817  generate
  .../common/transformers/generation/utils.py:1116  generate -> greedy_search
  .../common/transformers/generation/utils.py:1284  greedy_search -> self(**model_inputs)
  .../doc_vlm/modeling/paddleocr_vl/_paddleocr_vl.py:668  forward -> self.model.embed_tokens(input_ids)
  paddle/nn/functional/input.py:335  embedding -> _C_ops.embedding(...)   <- never returns
```

With queue mode on (the cpu=4 hang), the stack below `_process_vlm` is
identical; it just runs in paddlex's `_worker_vlm` thread while the caller
polls `queue_vlm.get(timeout=0.5)` at `pipeline.py:1170`.

Totals on T4, all the same image: **3 of 5 first calls in a fresh container
hung** before the queue test, and **at least 13 of the (at most) 20** in it;
**0 of 9 later calls** in a container whose first call succeeded.

**Result.** A first-call hang in the native `_C_ops.embedding` op on the first
decoding step, GPU idle, on a T4 with this Paddle build. Verified: it is not
the CPU allocation, not paddlex's threading, not a CPU fallback, not a runtime
weight download, and not the dtype. The underlying cause inside Paddle is NOT
known; I am not debugging Paddle internals.

Hosting lessons, all verified on Modal:
- Modal's function timeout raises `InputCancellation` in the main thread only.
  A hung paddlex thread keeps running, and keeps the GPU, after the job is
  cancelled.
- A container that crashes has its input rescheduled by Modal: until a
  failure rate is exceeded for an ephemeral app, and indefinitely for a
  deployed one, regardless of `retries=0`.
- Retiring the container (`stop_fetching_inputs`) does not reliably free the
  GPU either. Several hung containers in the 20-container test ran until
  Modal's 900 s runner heartbeat timeout, and two were still listed after
  `modal app stop` and `modal container stop`.

**Changed as a result.** The OCR call moves into a child process that the
worker kills outright at the cutoff, so a hang cannot hold a GPU past it.
Next test: the same 10-fresh-container check on an L4. If the L4 also hangs,
the plan is to switch OCR to the PaddleOCR-VL hosted API.

**Still open.** Whether the hang is specific to the T4 (L4 test pending), and
why `_C_ops.embedding` never returns. *Answered in the next entry: not
T4-specific, and the cause is Paddle's `auto_growth` allocator.*

> **Note (2026-10-17).** The diagnostic commands in this and the next two
> entries were run as `modal run backend/modal_app.py::<name>`. They have since
> moved to their own app: `modal run backend/diagnostics.py::<name>`
> ("mathtts-diag"), so the production app holds only Worker, web and cleanup.
> `cpu_check` now runs in a CPU-only container with the CPU paddlepaddle build
> of the same version, not on a T4 with the GPU unused as described below.

## 2026-10-16 — The first-call hang is Paddle's `auto_growth` allocator; `FLAGS_allocator_strategy=naive_best_fit` fixes it (10/10)

**Question.** Is the first-call hang in the previous entry specific to the T4,
and is there a fix short of switching to the hosted API?

**What I did.** First, the same check on an L4: 10 fresh containers, one OCR call
each, `kr question 1.png`, 60 s cutoff, default allocator. Then I searched the
PaddleOCR issue tracker before debugging further, and found two matching reports:

- [PaddleOCR #17693](https://github.com/PaddlePaddle/PaddleOCR/issues/17693):
  PaddleOCR-VL hangs on the first inference in an endless `ioctl` loop inside
  Paddle's default `auto_growth` GPU allocator. The workaround is
  `FLAGS_allocator_strategy=naive_best_fit`. A py-spy native stack in that
  thread matches ours (`embed_tokens` → `_C_ops.embedding`). The same comment
  reports v1.6 hanging 6/8 on Paddle 3.2.1 while `pipeline_version="v1"` was
  stable, so pinning an older Paddle is unlikely to help.
- [PaddleOCR #17640](https://github.com/PaddlePaddle/PaddleOCR/issues/17640):
  the same symptom. Its reporter got 10/10 with `naive_best_fit`.

Then the flag test: the 10-fresh-container check on a T4 with
`FLAGS_allocator_strategy=naive_best_fit` set in the OCR child process's
environment before paddle is imported (`OcrProcess(env=...)`). Each child
reported the strategy paddle actually uses, from `paddle.get_flags`. Run with
`modal run backend/modal_app.py::fresh_test --gpu T4 --allocator naive_best_fit`.

**What happened.**

```
L4,  default allocator (auto_growth)    1 ok, 9 hangs     the 1 ok: first call 8.6 s
T4,  naive_best_fit                    10 ok, 0 hangs     first call 6.0–7.2 s (median 6.8)
                                                          model load 9.1–17.1 s
```

Every T4 child reported `allocator_strategy: naive_best_fit`, paddle 3.3.1, and
was gone at the end (hard kill not needed). GPU memory with the flag, after the
first call: nvidia-smi 7,941–8,026 MiB used; paddle peak 8,121 MiB allocated,
8,431–8,509 MiB reserved. Earlier default-allocator runs on the T4 showed about
10,095 MiB used, so the flag uses less memory, not more.

The same day, the default allocator hung again on a T4. In the golden-output
check below, its first process was killed at 60 s, and a fresh process then
succeeded.

**Result.** Verified on T4: with `naive_best_fit`, 10 of 10 fresh first calls
succeed, against 3/5 and at least 13/20 hangs with the default allocator in
the previous entry. The hang is not specific to the T4 (the L4 hung 9/10). The
mechanism (the `ioctl` loop inside `auto_growth`) is taken from #17693, and only
partly observed here.

The native-stack check (`modal run backend/modal_app.py::stack_check`): a fresh
default-allocator process, with the threads inspected once the first call is
still running at 25 s. The call hung in both of the two runs (GPU 0 %, the same
Python stack ending in `_C_ops.embedding`, killed at 60 s). But no native stack
can be had on Modal: ptrace is not permitted in the container (gdb:
`ptrace: Operation not permitted`; py-spy: `Permission denied (os error 13)`),
and gVisor's `/proc` has no `wchan` or `syscall` files. What `/proc/<pid>/task/*/stat`
does show: of the hung child's 25 threads, exactly one is running (state `R`)
in all three samples 2 s apart, and the rest are sleeping. So the hung call is
a busy loop on the CPU with the GPU idle, which is consistent with #17693's
endless `ioctl` loop. That it is `ioctl` is not shown.

The allocator does not change OCR output. The six golden images (kr question
1–5, page) gave byte-identical markdown with `naive_best_fit` and with the
default allocator on the same T4
(`modal run backend/modal_app.py::output_check`).

Predictions that were wrong, for the record:
- "The CPU allocation": `cpu=4` hung on its first call (previous entry).
- "Concurrency between paddlex's threads": it still hung with `use_queues=False`
  (previous entry).
- "It is a T4 problem, so an L4 will fix it": the L4 hung 9/10.
- "The 3.3.1 build is at fault, so pin Paddle 3.2.1": not run. #17693 reports
  the hang on 3.2.1.

**Changed as a result.** The production worker sets
`FLAGS_allocator_strategy=naive_best_fit` in the OCR child's environment. The
child-process hard kill stays as a backstop. No switch to the hosted API.

**Still open.** Whether the busy loop is the `ioctl` loop of #17693. Checking
would need a host where ptrace is allowed. `pipeline_version="v1"` was not tried.

## 2026-10-16 — OCR drops the braces in `kr question 2.png`; the saved `output/` markdown was hand-edited

**Question.** In the golden-output check, `kr question 2.png` differed from the
saved `output/kr question 2.md`. Which one is right, and where does the
difference come from?

**What I did.** Looked at the image, then ran the same pipeline and settings
(`ocr_vl.pipeline`, paddle 3.3.1, paddleocr 3.7.0, paddlex 3.7.2) with
`device="cpu"`: `modal run backend/modal_app.py::cpu_check`. It runs on a T4
container with the GPU unused, because paddlepaddle-gpu cannot even import in
a CPU-only container (`ImportError: libcuda.so.1: file too short`). I also
compared the file dates in `output/`.

**What happened.** The image reads −2⁵ ÷ {(−2)⁴ × (−2)}, with braces. Every
run of the model drops them:

```
image (by eye)        -2^5 ÷ {(-2)^4 × (-2)}
GPU, T4, both allocators  4.  $ -2^5 \div (-2)^4 \times (-2) $를 계산하시오.
CPU (x86, Modal)          4.  $ -2^5 \div (-2)^4 \times (-2) $를 계산하시오.     26.6 s
output/kr question 2_res.json   (Jul 1, the original run)   the same, no braces
output/kr question 2.md         (Jul 18)  4.  $ -2^5 \div \{(-2)^4 \times (-2)\} $를 계산하시오.
```

The `.md` is the only file with the braces. It is dated Jul 18, while the
`_res.json` written by the same `run_image` call is dated Jul 1, and its
`block_content` has no braces. No commit records the edit (`output/` is not in
git).

**Result.** A known OCR error, verified on GPU and CPU: PaddleOCR-VL drops the
braces in this image. That changes the meaning: −2⁵ ÷ {16 × (−2)} = 1, but the
OCR text reads (−2⁵ ÷ 16) × (−2) = 4, and the problem is read aloud wrong. GPU
and CPU agree here, so this is not a GPU-vs-CPU difference.

`output/kr question 2.md` was edited by hand on Jul 18. That is inferred from
the file dates and the `_res.json`, not recorded anywhere. It should not be
used as a golden reference for OCR output until that is confirmed. The other
five golden images match their saved markdown exactly. The `$...$` entry above
quoted the edited line as verbatim output; it now carries a correction.

**Changed as a result.** Nothing in the pipeline. The correction note on the
2026-07 entry.

**Still open.** Who edited the file and why (perhaps to check the downstream
stages on the correct formula). How often the OCR drops grouping braces across
the 58-page corpus.

## 2026-10-17 — `POST /warmup` 20 s ahead cuts a cold job from 50 s to 35 s; early text shows OCR at 24–40 s

**Question.** How much of the user's wait do the two new latency features
remove: `POST /warmup` (start a worker while the user picks a photo) and
`GET /jobs/{id}` returning each stage's text as soon as it is ready?

**What I did.** Deployed `mathtts`, confirmed with `modal container list` that
no worker container was up before each run, and ran one cold job per case on
`kr question 1.png` with `scripts/smoke_test.py` (T4, polling every 1.5 s;
times are from the upload, as the client sees them):

    A  python scripts/smoke_test.py <url>                     # no warmup
    B  python scripts/smoke_test.py <url> --warmup-lead 20    # /warmup, 20 s, upload

**What happened.**

| | queued (cold start) until | OCR text visible | spoken text visible | done (wav ready) |
|---|---|---|---|---|
| A, no warmup | 29.4 s | 39.8 s | 42.4 s | **49.9 s** |
| B, `/warmup` 20 s before | 11.8 s | 23.5 s | 28.0 s | **34.9 s** |

Server stage timings were the same in both (OCR 9.8 / 9.4 s, speech 1.4 /
2.3 s, TTS 3.3 / 3.5 s), so the whole 15 s difference is the cold start. Both
jobs produced the same 7-span result and the same 1,557,646 B wav.

**Result.** Measured, one run each, so expect a few seconds of variance. A cold
start costs about 30 s (container start plus model load in the OCR child). A
20 s lead removes 20 of it, leaving ~9 s, so a lead of about 30 s or more
should hide it fully. Early text means the user can read the OCR text about
10 s, and the spoken text about 7 s, before the audio is ready. Poll timing
adds up to 1.5 s to every "visible" figure.

**Changed as a result.** docs/API.md tells the frontend to call `/warmup` when
the app opens and to show `stages` text as it arrives.

**Still open.** Scheduled keep-warm (`min_containers` via
`Function.autoscaler.update()` from a `modal.Cron`), GPU memory snapshots (alpha
in Modal's docs; whether a model held by a child process can be captured is not
documented) and fallback GPU types (`gpu=["T4", "L4"]`) were checked against
the Modal docs but not tried.


## 2026-10-19 — Warm job: 8.6–8.8 s to done, OCR text visible at 6.7–6.9 s; OCR is 3.7 s of it

**Question.** Where does a warm job's time go? Earlier the same day, a warm
smoke-test job took 15.9 s with only 3.7 s of OCR.

**What I did.** Two measurements on `kr question 1.png`, T4, deployed `mathtts`.

1. `python scripts/smoke_test.py <url> --repeat 2` with no worker up (cold, then warm).
2. Logging-only `[trace]` lines in `backend/modal_app.py`, giving wall-clock
   epoch times for: POST received / body read / validated / rate-limit slot
   taken / record put / spawned; worker picked up; upload saved; OCR start/end;
   each stage start and output; the start and end of every job-record write;
   `volume.commit()`; and GET /jobs received / record read / returned. Then a
   client script sent `POST /warmup`, waited 45 s, and ran 3 jobs back to back,
   polling every 1.5 s as the app does now. Client and server times were merged
   per job. They come from different clocks, but the ordering is consistent
   (no read ever sees a write before it ends).

**What happened.**

Smoke test (times from upload, client side):

| | OCR (server) | OCR text visible | spoken text visible | done |
|---|---|---|---|---|
| cold | 7.7 s | 28.9 s | 31.9 s | 34.4 s |
| warm | 3.7 s | 10.4 s | 13.4 s | 15.9 s |

Profiled jobs. Job 1 was the first OCR call on a container started by
`/warmup`; jobs 2 and 3 were on the same container after it.

| from POST send | job 1 | job 2 | job 3 |
|---|---|---|---|
| POST returns | 1.99 | 1.63 | 1.77 |
| OCR starts (worker) | 1.97 | 1.59 | 1.74 |
| OCR ends | 8.19 (6.2 s) | 5.35 (3.8 s) | 5.44 (3.7 s) |
| OCR text in record | 8.26 | 5.44 | 5.51 |
| OCR text seen by client | 9.34 | 6.65 | 6.88 |
| speech text in record | 9.69 | 6.92 | 6.88 |
| TTS done (`run_job` returns) | 10.60 | 7.66 | 7.52 |
| `volume.commit()` | 0.82 s | 0.49 s | 0.85 s |
| done in record | 11.48 | 8.22 | 8.43 |
| done seen by client | 13.52 | 8.59 | 8.83 |
| wav downloaded (1.56 MB) | 16.04 | 9.70 | 9.62 |

Warm-job time outside OCR, speak.js and TTS (jobs 2–3):

- POST to OCR start: 1.6–1.7 s. Of that: network in 0.18; rate-limit slot
  0.47–0.65 (`take_slot` tries slot keys one Dict round trip at a time, so it
  gets slower with each job already used this hour); queued-record put 0.12;
  `spawn` 0.46–0.51; three Dict operations in the worker before OCR starts, 0.2.
- Job-record writes: each `update()` is a Dict get plus a put, 60–120 ms, and
  all of them are in line with the stages. Between OCR end and speech start
  there are 5 writes (~0.35 s); there are about 13 per job.
- `volume.commit()` before the done write: 0.49–0.85 s.
- Polling: GET /jobs takes 0.67–0.77 s round trip while running and 0.44 s
  once done. The difference is `call_ended()` (`FunctionCall.get(timeout=0)`,
  ~0.24 s), which runs on every poll of a running job. Text reached the client
  1.2–1.4 s after it was written.
- Speech (two speak.js runs, one after the other): 1.0 s. TTS: 0.6 s.

**Result.** Measured, 3 warm jobs. A warm job is done at 8.6–8.8 s, not 15.9 s,
and OCR text is visible at 6.7–6.9 s. The 15.9 s smoke-test run was not
reproduced, and with no traces from that run I can't explain it. The first OCR
call on a fresh container is slow (6.2 s against 3.7 s) even after `/warmup`,
because warmup loads the model but runs no inference. The Volume is not on the
status path (job records are in the Dict), except for `volume.commit()`, which
the done write waits for.

**Changed as a result.** The `[trace]` logging stays in `backend/modal_app.py`.
The fixes are in the next entry.

**Still open.** The 15.9 s outlier. Whether the 3.7 s OCR is faster on an L4.

## 2026-10-19 — After the warm-path fixes: warm job done at 6.8–8.6 s, text at 5.2–6.2 s; cold job with `/warmup` 20 s ahead done at 12.5 s

**Question.** How much do the fixes from the profile above recover, and does an
L4 run OCR faster than the T4?

**What changed** (`backend/modal_app.py`, `backend/job.py`):

1. GET /jobs asks Modal whether the call ended (`call_ended`) only when the
   record has gone `LOST_CHECK_AFTER_S` = 10 s without an update. Clients poll
   every 0.5 s (docs/API.md, `scripts/smoke_test.py`).
2. The worker keeps the job record itself and puts it whole, with no get before
   each put. It writes once per stage change, carrying the outputs finished
   before it: 5 writes per job instead of ~13, still in order on the main thread.
3. Rate-limit slot: all 10 slot keys are read at once (`contains`, in
   parallel), then the first free one is claimed with put-if-absent.
4. Audio is MP3 (Azure `Audio24Khz48KBitRateMonoMp3`), stored in the Dict as
   `audio:<id>` before "done" is written, and served by GET /audio from there.
   The web function no longer mounts the Volume. `volume.commit()` runs after
   the outcome is written. Hourly cleanup removes `audio:` entries older than
   24 h, using the same `created` rule as `job:` and `call:`.
5. The plain and SSML speak.js passes run at the same time. When the plain pass
   fails `--strict`, the SSML pass's output (or error) is discarded, as in
   run.py (unit-tested).
6. `Worker.load` makes one OCR call on `kr question 1.png` after loading the
   model, so a job never gets the slow first inference.

**What I did.** Deployed. Ran one cold job (`smoke_test.py --warmup-lead 20`,
no worker up), then the same profile as above: `/warmup`, 45 s, 3 jobs back to
back, now polling every 0.5 s. For L4 against T4, ran
`modal run backend/diagnostics.py::warm_timing --gpu L4|T4 --n 5` (one
container each: model load, first call, 5 warm calls on `kr question 1.png`).

**What happened.**

Warm jobs, seconds from POST send (before = jobs 2–3 of the profile above):

| | before | after (jobs 1 / 2 / 3) |
|---|---|---|
| POST returns | 1.63, 1.77 | 0.98 / 0.94 / 0.84 |
| OCR starts | 1.59, 1.74 | 1.42 / 1.42 / 1.07 |
| OCR (server) | 3.8, 3.7 | 3.97 / 3.82 / 3.78 |
| OCR text in record | 5.44, 5.51 | 5.54 / 5.35 / 4.95 |
| OCR text seen by client | 6.65, 6.88 | 6.18 / 6.12 / **5.19** |
| speech text seen | 8.59, 8.83 | 7.82 / 6.94 / 6.01 |
| done in record | 8.22, 8.43 | 8.30 / 6.91 / 6.50 |
| done seen by client | 8.59, 8.83 | 8.63 / **7.75** / **6.82** |
| audio downloaded | 9.70, 9.62 (1.56 MB wav) | 9.52 / 8.25 / 7.37 (195 KB mp3) |

- speak.js: 1.0 s → 0.51–0.55 s. Rate-limit slot: 0.47–0.65 s → 0.14–0.28 s.
  Running polls: 0.67–0.77 s → 0.30–0.34 s round trip.
- The first job after `/warmup` ran OCR in 3.97 s, against 6.2 s before fix 6.
- Job 1 had one Dict write that took 1.1 s (6.17 → 7.28 s), which alone put it
  over 8 s.
- The client's poll period is 0.5 s of sleep plus a 0.3 s round trip, so
  ~0.8 s. In job 2, "done" was in the record 0.85 s before the client saw it.
- Cold job with `/warmup` 20 s ahead: queued until 6.0 s, OCR 3.74 s, text seen
  at 11.3 s, **done at 12.5 s**, against 34.9 s on 2026-10-17. Not the same
  conditions: the 2026-10-17 job also paid the slow first OCR call (9.4 s).

L4 against T4, OCR only, same image, same harness:

| | model load | first call | 5 warm calls | median |
|---|---|---|---|---|
| T4 | 14.97 s | 6.58 s | 3.75 3.86 3.64 4.04 3.69 | **3.75 s** |
| L4 | 18.16 s | 8.95 s | 4.52 4.65 4.62 4.98 4.96 | **4.65 s** |

Same text length (155 chars) on both.

**Result.** Measured, 3 warm jobs and 1 cold job. Done is under 8 s in 2 of 3
warm jobs (median 7.75 s). Text is seen at a median of 6.12 s; the server has
it at 4.95–5.54 s, and the rest is the poll period. The L4 is about 24% slower
than the T4 at OCR here (the native PaddleOCR-VL generate loop, one image at a
time), and its model load and first call are slower too. At Modal's list prices
(2026-10-19: T4 $0.000164/s, L4 $0.000222/s, memory $0.00000222/GiB/s × 16 GiB)
a warm job holds the worker ~6.3 s on a T4 and ~7.2 s on an L4: **≈ $0.0013 vs
$0.0019 per job**. A lone job that also pays the start (load + warm-up call)
and the 90 s idle tail: **≈ $0.024 (T4) vs $0.032 (L4)**.

**Changed as a result.** The fixes above. Staying on the T4.

**Still open.** The 1.1 s Dict write outlier, and how often it happens. Polling
on a fixed start-to-start interval would cut the ~0.8 s poll period to 0.5 s.
That is client code, and the frontend does not exist yet.

## 2026-11-07 — A casual reading of the math (`speak.js --casual`), now what the service speaks

**Question.** SRE's Korean clearspeak is exact but reads like a screen reader
spelling the notation out: "A 아래첨자 1", "분모가 x 빼기 1 이고 분자가 x 더하기
1 인 분수", "x 는 3 보다 크거나 같다". Can the stitched speech sound like a
teacher reading the problem aloud without becoming ambiguous?

**What I did.** Probed 50 typical 중학교 expressions through SRE 5.0.0-rc.4
(clearspeak/default, plain and SSML), and wrote rewrite rules in a new
`sre-probe/casual.js`, applied by `speak.js --casual`. There are two layers:

- On the LaTeX, before temml: a one-letter variable with a number or
  one-letter subscript (`A_1`, `a_{n}`, `S_{10}`) is rewritten to a group
  (`A{1}`), which SRE reads "A 1". Not after a backslash, so `\log_2` is untouched.
- On each span's speech, after SRE (prose is never touched):

| SRE | casual |
|---|---|
| 분모가 B 이고 분자가 A 인 분수 | B 분의 A |
| 더하기 / 빼기 | 플러스 / 마이너스 |
| 3 곱하기 괄호 열고 … | 3 괄호 열고 … |
| 보다 크거나 같다 / 보다 작거나 같다 | 이상 / 이하 |
| 0 과 같지 않다 | 0 이 아니다 |
| 밑이 2 인 로그 의 8 | 로그 2 의 8 |
| f 의 x, f 프라임 의 x | f x, f 프라임 x |
| 1 콤마 2 콤마 3 | 1, 2, 3 (a pause) |

The speech rules also run on SRE's SSML. A rule may swallow spaces and
`<break/>` between words, but no other tag, so it can never drop a
`</prosody>`. A rule that cannot match without crossing such a tag leaves the
text as it was.

**What happened.** On `output/` and `output_kma/` (15 pages), `--casual` gives
the same `SUMMARY` counts as before (every span ok) in both modes, and no SSML
came out malformed. One rule was wrong in its first version: dropping every
"곱하기" before "괄호 열고" also dropped the written × in
`(-1)^{n+1}\times(-1)^{n+2}` ("… 제곱 괄호 열고 …", which no longer says
multiply). It now drops it only right after a number or a letter
(`3(x-k)`, `2x(3x+1)`, `784(a-7)`). After "제곱" or "괄호 닫고" it stays.

**Result.** Verified on text, not by ear: `sre-probe/casual.test.js` checks
each rule on real SRE output in plain text and in SSML (well-formed, and
saying the same words). Kept on purpose:

- A compound subscript keeps 아래첨자: `a_{n+1}` → "a 아래첨자 n 플러스 1",
  because "a n 플러스 1" would sound the same as `a_n + 1`.
- Powers are unchanged ("a 의 n 제곱" is already how it is said).
- Parentheses still say 열고/닫고: `(-2)^4` and `-2^4` must not sound the same.
- A written × keeps 곱하기 after "제곱" or "괄호 닫고": `(-1)^n \times (-1)^m`.
- A fraction inside a fraction keeps the long 분모가/분자가 form, so the parts
  stay clear.
- Readings that were already short are untouched: "루트 x", "절댓값 x",
  "2 분의 1".
- Everything else in the pipeline is the same: OCR, normalization, the voice
  and the `--strict` guard. Only the wording of the math changes.

**Changed as a result.** `backend/job.py` runs speak.js with `--casual`, so the
service's spoken text and audio use it. `backend/modal_app.py` ships
`casual.js` to the worker. Without the flag, speak.js gives the old reading.

**Still open.**

- No A/B listening test on Azure yet.
- 플러스/마이너스 is the 중학교 classroom habit. 초등 students may expect
  더하기/빼기, and that would be a one-line switch.
- ~~"곱하기 괄호" after a letter assumes the × was implied. A written
  `a \times (b+c)` loses its 곱하기 too.~~ Fixed 2026-11-09 (next entry).

## 2026-11-09 — Bug review of the pipeline and the app: what was found, what was fixed

**Question.** After the per-problem reading and `--casual` went live, what is
broken? Three reviews ran side by side (backend, speech step, app), each
reproducing what it reported. The worst bugs changed what a student hears.

**Speech (`sre-probe/`), all reproduced, all fixed:**

| Input | Before | After |
|---|---|---|
| `x^{n+1}` | x n 플러스 1 제곱 (sounds like x·n+1 squared) | x 의 n 플러스 1 제곱 |
| `2 \times (3+4)` | 2 괄호 열고 3 플러스 4 괄호 닫고 | 2 곱하기 괄호 열고 … |
| `2\|(x-1)(x+2)\|` | 2 괄호 열고 … 의 절댓값 (sounds like \|2(x−1)(x+2)\|) | 2 곱하기 괄호 열고 … |
| `\log_a x` | plain "로그 a x", SSML "밑이 a 인 로그 의 x" | 로그 a 의 x, in both |
| `\tilde{x}+1` | x 닮음이다 플러스 1 | x 물결표 플러스 1 |
| `a_1'` | a 1 피트 (feet) | a 아래첨자 1 프라임 |
| `\mathrm{A_1}` | 암페어 곱하기 1 | 암페어 아래첨자 1 |
| `\frac{x+1}{x-1} = 3` | … 플러스 1 는 3 | … 플러스 1 은 3 |

How:
- "f 의 x → f x" no longer applies when a 제곱 follows before the argument
  ends (는, 이고, 콤마, …). SRE reads a power "x 의 EXP 제곱" and f(x)
  "f 의 x", so only the later 제곱 tells them apart. `f(x)+x^2` now keeps its
  의 ("f 의 x 플러스 x 제곱"): longer, but never wrong.
- SRE says 곱하기 for a written × and for implied multiplication alike, so
  the speech alone cannot tell them apart. speak.js now passes
  `keepTimes` for a span with `\times`/`\cdot`, or with a 곱하기 it put in
  itself (splitAbs), and casual keeps every 곱하기 there.
- ∽: normalize.py writes it `\sim`, which SRE reads "물결표", the same as the
  `\tilde` accent. speak.js now turns `\sim` into `\backsim` ("역 물결표") and
  only that becomes 닮음이다. This applies with or without `--casual`.
- `casualLatex` skips a subscript before a prime and anything inside
  `\mathrm{}`/`\text{}`; the fraction rewrite re-picks 은/는 from the
  numerator's last sound.

Every case is in `casual.test.js` / `span.test.js` (83 pass). On all saved
`output/` and `output_kma/` pages the stitched casual speech is byte-identical
before and after, so the fixes changed nothing else.

**Backend, all fixed with tests in `tests/test_problems.py`:**
- An intro line and "1." in one OCR block ("[1~2] 다음을 읽고…\n1. …") merged
  problems 1 and 2 under the label "2". The block is now cut there too.
- A sub-item numbered higher than its problem ("3)" or "3번 학생" inside
  problem 1) started a fake problem and swallowed the real problem 2. Every
  problem must now be labelled the way the first one is ("1." page → "N.").
- A page where speak.js crashed on every problem was reported `done`, with
  the "인식할 수 없는 수식" message. It now fails with `speech_stage_failed`;
  a single crashed problem's audio is `failed`, not `skipped`.
- With no readable problem, stage 4 no longer "starts" (no `tts` stage, no
  `timings_s.tts`), matching the single-page path and docs/API.md.
- `GET /audio/{id}/²` was a 500 (`"²".isdigit()` is true); now a 404.
- An error while storing the MP3s now records `internal_error` instead of
  leaving the job `running` until it reads as `worker_lost`.
- Cleanup could delete audio of a job created while it was listing keys; a
  missing job record is now looked up again before its audio is dropped.

**App, fixed (type check passes; not yet tried by hand on a phone):**
- Native: un-saving and re-saving a saved reading deleted its photo and MP3
  for good. Un-save now keeps the files (as history's 되돌리기 does), and a
  local MP3 that is gone is stored as `expired`, never as `ready`.
- Moving to another problem kept the previous player's status (highlight,
  `finished`), visibly so when the new problem had no audio.
- The "문제를 다 읽었어요" announcement / focus jump re-fired on every problem
  change; now once per reading.
- Web "다시 읽기" on a saved reading re-sent the 800 px thumbnail; it now sends
  the full photo when this device still has it.
- A job opened by link never timed out if the server never answered.
- "다시 찍기" on the "문제를 찾지 못했어요" screen lost the pick error and, on
  desktop, opened a file dialog instead of the live camera.
- A `failed` job opened by link said "결과를 찾을 수 없어요"; problem boxes
  at the photo's edge were shifted up to 4 px.

**Still open.**
- Span grammar: a stray `$` (`$$x+1$ 이고 $y$`) or `\$5` reaches the speech
  and `--strict` does not catch it. The grammar is shared with normalize.py
  through `eval/fixtures/span_cases.json`, so it is a change on both sides.
- `\cdot` is read "닷".
- `f(x)^2` is "f 의 x 제곱" (SRE's own reading, ambiguous with f^x).
- No listening test of the casual reading on Azure yet.


## 2026-11-11 — Azure never speaks ① ② ③; three phone scans that came out wrong, and what fixed them

**Question.** Two pages photographed on a phone (a workbook that prints "34
삼차방정식 …" with no dot after the number) came back wrong: one with no audio
and `array 3x>6 <10-x array .` in the text, one with audio but "the answer
options aren't read aloud". Why?

**What I did.** Read the job records and layout JSON from the `mathtts-jobs`
Dict and the `mathtts-data` volume, ran the stored OCR text through
`normalize.py` and `speak.js` locally, and asked Azure for word-boundary events
and audio length on short SSML probes. After the fix, re-sent the second photo
to the deployed service.

**What happened.**

| Seen | Cause | Now |
|---|---|---|
| Choices read as bare values, no numbers | Azure (`ko-KR-SunHiNeural`) skips ①–⑳ entirely: "① 1" is the same audio as "1". Also silent: ㉠ ㈎ ⑴ ⓐ ○ □, `( )`, `____` | `<sub alias="일번">①</sub>`; 기역/니은, 가/나, 동그라미, 네모, 빈칸 for the rest. The alias is spelled out: with "2번" Azure says "두 번" (twice), heard on a phone the same day |
| No audio; `array 3x>6 <10-x array .` | normalize stripped the `{l}` column spec from every array. A multi-row array without it does not parse in temml, the span is salvaged, and `--strict` refuses audio for the whole page | The spec is kept; only a one-row array is unwrapped |
| "총 케이스 수 2 케이스 1: … 케이스 2: …" | SRE's Korean for rows under one brace | "첫째, … 둘째, …" (`fixMisreads`) |
| "10 괄호 열고 13 플러스 5 i …" for problem 10 | A bare problem number in front of `(13+5i)+…` was taken into the math run | At the start of a line, 1–3 digits, a space, then a bracket or letter: the number stays prose |
| One block, no 이전 / 다음 | `problems.NUMBER` needs "34." / "34)" / "[34]" / "34번" / "문제 34" | A second pass accepts a bare number, only when the first pass finds fewer than two problems. The text gets "34. " so the number is heard with a pause |
| "## 주목" read aloud | OCR markdown headings and `**bold**` reached Azure; each `#` is about 0.6 s of speech. 127 heading lines in 81 stored OCR files | Dropped at the start of `normalize_math` |
| "AB//CD" → "나누기 슬래시"; 선분 AB : 선분 BC → "콜론" | no rule | 평행하다; 대 |

**Result.** Verified: 205 Python tests and 89 Node tests pass; the bare-number
rule changes none of the 105 stored OCR pages and the bare-number split changes
none of the 13 stored layout files. The re-sent photo came back from the
deployed service as six problems (10–15), each with audio, and "1번" in every
SSML. Not verified: nobody has listened to the new audio.

**Changed as a result.** Commit `54f8c90` (`normalize.py`, `sre-probe/speak.js`,
`backend/problems.py`, `app/src/lib/format.ts`, tests); backend redeployed. In
the app, `phrases()` counts a choice number as about ten characters of speech,
so the highlight keeps pace now that the numbers take time to say.

**Still open.**
- OCR errors are passed through: "두 근을" read as "뒤 근을", and print showing
  through from the back of the sheet ("(소성생자치0 30)") becomes text. In one
  scan the answer key at the foot of the page was attached to the last problem.
- When OCR puts two problems in one block, the second one's box is cut from
  that block in proportion, and can sit in the wrong place (problem 13 here).
- `{}_5\mathrm{C}_2` reads "섭씨", `P(A \mid B)` reads "약수이다", and
  "a = b = c" reads "a 같다 b 같다 c".
- A printed line break inside a word ("서\n윤이가") is read as two words.
- Android build 5 predates tap-to-replay and the highlight change above.

## 2026-11-11 — Azure mixes 하나/둘 and 일/이 for digits in a formula; the SSML now spells them

**Question.** On a phone, problem 11 of a scan ("(6+4i)+(4-2i)=24+2i" and three
more choices) was heard with two number systems mixed. Which numbers, and why?

**What I did.** Synthesized each line of the job's SSML with
`ko-KR-SunHiNeural`, then sent the audio to Azure speech recognition
(`OutputFormat.Detailed`, the `Lexical` field) to read back the words said.

**What happened.** The voice picks by the word after the digit: "4 마이너스 2 i"
→ "네 마이너스 이 아이", "2 마이너스 i" → "두 마이너스 아이", "10 마이너스" →
"열 마이너스", "1 마이너스 i 분의 1" → "한 마이너스 아이 분의 일"; next to
them "6 플러스 4 i" → "육 플러스 사 아이". Choice numbers sent as
`alias="2번"` were "두 번".

**Result.** Verified by the same round trip after the change: every number on
the page comes back 일/이/삼 ("사 마이너스 이 아이", "일번 영 이번 이 삼번 사
사번 육"). The recognizer is not a listener; nobody has checked by ear.

**Changed as a result.** `speak.js`: in the SSML, every number inside a math
span is written in Hangul (`spellNumbers`: 24 → 이십사, 3.14 → 삼 점 일 사), and
so is a bare number right after a choice mark. A number with Hangul attached
("3개") is left to the voice, as are numbers in prose ("2016년 1회", "2일 때").
The displayed text keeps its digits. Choice aliases are 일번, 이번, ….

**Still open.** A bare number in prose that is not a choice value ("상수 2 를")
is still the voice's choice.

## 2026-11-11 — Why the number mix-up was not caught, and what a hear-back pass found

**Question.** Every test passed while the voice was saying "네 마이너스 이
아이". What was missing, and what else is hiding in the same blind spot?

**Why it was missed.** The tests compare the words the pipeline writes. What
Azure does with those words was only ever checked by word-boundary events,
which echo the input text, and by audio length. Nothing listened. The entry of
2026-08 ("intelligible by ear? UNRESOLVED") and the 11-09 review's "no listening
test yet" both said so and stayed open.

**What I did.** `tts_hear.py`: each line goes through `normalize.py` and
`speak.js`, Azure speaks the SSML, and Azure speech recognition transcribes the
audio (`Lexical` form). 87 lines of ordinary problem text in
`eval/hear_lines.txt`; I read sent against heard by eye. Then ran the 89 stored
OCR pages before and after each change and read the diff.

**What happened.** Found and fixed:

| Input | Was | Now |
|---|---|---|
| `0\leq\theta<2\pi` | 쎄타 는 2 보다 작다 파이 | 쎄타 는 2 파이 보다 작다 |
| `a<x<b+1` | x 는 b 보다 작다 플러스 1 | x 는 b 플러스 1 보다 작다 |
| `\sin 30°=\frac12` after any "… 은 …" | 사인 30 도 은 2 분의 1 | 도 는 |
| `\frac{\text{거리}}{\text{시간}}` | 시 간 분의 거 리 | 시간 분의 거리 |
| 250㎖, 3ℓ | heard "이백오십삼 리터" (㎖ silent) | 밀리리터, 리터 |
| 9㎠, 27㎤ | 스퀘어 센티미터, 큐빅센티미터 | 제곱센티미터, 세제곱센티미터 |
| 3:30에 만나서 | 삼 대 삼십 에 | 3시 30분에 |
| `\vec{a}` | a 오른쪽 화살표 | 벡터 a |
| `3\text{개}` after the number change | 삼 개 | 3 개 (the voice says 세 개) |

- The chain splitter matched single atoms, so a chain ending in `2\pi` or `b+1`
  was cut after the 2 or the b: a different statement. A span, or each
  comma-separated piece of one, that is a single chain is now cut at its
  top-level relations whatever the operands are.
- The 은/는 after ° is an SRE fault with memory: alone, "30 도 는 x"; after any
  formula that used 은, "30 도 은 x". One process reads all problems of a page,
  so it depends on what came earlier on the page. Now re-picked from the 받침 of
  the Hangul word before it.

The corpus diff caught two mistakes of mine before they shipped:
`\overrightarrow{AB}` → 벡터 was wrong (it is 반직선 AB, and the OCR writes it
for 선분), and the first chain guard lost "a-b>a>0, b-a<b<0".

**Result.** Verified by the same hear-back on the fixed lines, 210 Python and
94 Node tests, and a corpus diff showing only the intended changes. The
recognizer mishears letters and short words ("P" at the start of a line was
dropped by it but adds 0.3 s of audio), so a difference is a lead to check, not
proof.

**Still open** (heard, not fixed):
- `{}_5C_2` "아래첨자 오 C 이"; `A^c` "A 의 c 제곱" (여집합); `f''(x)` "프라임
  프라임"; `\lim_{n\to\infty}` "n 오른쪽 화살표 무한대 에 대한 리미트".
- Units written with letters: `8 m^3` "팔 m 세제곱", 100m "백 m", 1L, 500mL,
  80km/h "킬로미터 나누기 h", 25°C "도 C".
- 1/2 in prose is "일 나누기 이"; "2-1번" is heard "이 대 일번".
- A bare number in prose that is not a choice value is still the voice's pick.

## 2026-11-11 — The problem number is said "십 번", then a pause

**What happened.** "10. (13+5i)+…" was heard "십 괄호 열고 십삼 …": the problem
number runs into the formula like a coefficient (reported from a phone).

**Changed as a result.** `speak.js` `speakProblemLabels`: in the SSML, "N." at
the start of a line becomes `<sub alias="십번">10.</sub>` and a 400 ms break.
Spelled out because the voice reads "10번" as 열 번. Heard back as "십 번 | 괄호
열고 …". Other label styles ("3)", "[3]", "문제 3") are unchanged.

## 2026-11-25 — Listening to 30 problems: a pause costs the word before it 6–9 dB, so most pacing is now done by slowing a word

**Question.** A set of 30 middle-school problems (ten topics, three each) was
made to survey our reading against the plain Azure voice. Listened to one by
one, a dozen things were wrong: the exponent ran into the next term, "(−2/3)"
sounded like "(−a/3)", a denominator of several terms went by too fast, a lone
"b" or "r" was unclear, 제곱 sounded like "제고", the vertices of a triangle
were in another tone, "△ABC∽△DEF" was phrased wrong. What causes each, and what
fixes it without breaking something next to it?

**What I did.** Nothing here was judged by ear by me. Three instruments instead:

1. Hear-back: synthesize the SSML, transcribe it with Azure's recognizer, and
   compare with what was sent (as `scripts/tts_hear.py`, on whole problems).
2. Level and length of one word: Azure's word-boundary events locate the word
   in the PCM; its RMS against the RMS of the voiced frames of the whole clip,
   and its duration. For short words the loudest 30 ms inside the window is
   more robust than the mean, since a window can include the pause after it.
3. Collisions: 50 pairs of formulas that are easy to confuse, run through
   `speak.js`; a pair with identical SSML is the same audio by construction.

Each fix was chosen by synthesizing several variants of the same sentence and
measuring them, then re-transcribing the real problem.

**What happened.**

The measurement behind most of the day:

| Word before a pause | With the pause | Without |
|---|---|---|
| 이 in "삼 분의 이 ‖ 괄호 닫고" | −8.9 dB | −0.6 dB |
| 이 in "루트 이 ‖ 괄호 닫고" | −7.4 dB | −0.4 dB |
| 사 in "삼 분의 사 ‖" | −6.3 dB | — |
| 삼 in "마이너스 삼 ‖" | −5.8 dB | — |
| r in "길이가 r ," | −7.6 dB | −2.4 dB with a pause *before* it |

The level is the same for a 60 ms pause as for a 250 ms one: it is the pause
existing, not its length, that makes the voice trail off. A `volume` or `pitch`
attribute on a `<prosody>` nested inside the rate one changed nothing in the
audio; `rate` did.

What was heard, why, and what it is now:

| Heard | Cause | Now |
|---|---|---|
| Exponent and the next term too fast | nothing between "x 제곱" and "플러스" | the power word is said 25% slower |
| 제곱 sounded like "제고" | my first fix, a 300 ms pause after the power: the ㅂ is not released into silence. Recognizer: 14 of 31 powers | no pause after a power; slowed instead: 28 of 31 (26 at 40% slower, where 세제곱 twice came back "칠곱") |
| (−2/3) heard as (−a/3) | 의 is said [에], so "분의 이" is "…에이" | a 2 after 의/는/은 is said 25% slower. A pause between them left 의 mumbled |
| The 2 of (−2/3) mumbled and quiet | it sat before SRE's pause in front of "괄호 닫고" | nothing pauses before a closing bracket |
| a/(2²×3×5) too fast | denominator, 분의 and numerator in one run | several-term denominator: a pause between its terms, a longer one before 분의, one after |
| "사 사 반복" too fast (0.4̇) | two identical syllables, 391 ms together | a one-digit 순환마디 pair is said 40% slower (641 ms). A comma between them dropped the second 10–16 dB |
| (−3xy²)²: which letter is squared | "x y 제곱" run together | a 120 ms pause before the letter that carries the power |
| First "b" of (3a²/b)³ unclear | one syllable, 234 ms, in front of 분의; the recognizer did not hear it | a one-letter denominator is said 25% slower. 40% slower came back "d" |
| "길이가 r" slurred | r is the tail of the phrase before a comma, 16 ms after 길이가 | a 120 ms pause before a letter that ends a phrase before a comma. Slowing it did nothing |
| Vertices in an odd voice | SRE raises capitals 30% in pitch | pitch changes are dropped (as on the unmerged `fix/one-tone-outside-radicals`) |
| "삼각형 ABC 닮음이다 삼각형 DEF 이고" | the relation word sits between the figures, as a verb | "삼각형 A B C 와 삼각형 D E F 는 닮음 이고"; the same for ≡, ⊥, ∥ between two figures |
| A pause before 도 in sin²60° | SRE's pause between the angle and its unit | removed |

Found by the instruments, not by ear:

- (2/3)² and 2²/3 were the same audio and the same text: SRE drops the brackets
  around a fraction of two single digits. The brackets are said again.
- (2x−1)/3 and 2x/3−1 were the same audio. A several-term numerator is now one
  run after a pause; the other has its pause before the 마이너스.
- △FGH was "삼각형 F 의 G H" and ∠FGH "각 F 의 G H": SRE takes F, G, H for
  functions. `\square EFGH` in math was the blank "네모", not 사각형. Both fixed.
- "루트 이 ‖ 괄호 닫고" lost its 2 ("루트의 괄호 닫고").
- "y 는 이" between two pauses had its 2 at −11.8 dB; the "=" particle now
  joins the word before it.
- Adding one tag re-renders the neighbours: with a `<prosody>` put around two
  syllables, every other word kept its duration and level, but three of them
  matched their earlier waveform at only 0.65–0.71. The same SSML twice
  matches at 0.996 or better.

Also changed on request: everything is read 20% under the voice's own pace (was
10%), and the second voice for what is under a root is off (`VOICE_CHANGE` in
`speak.js`).

**Result.** Verified: 234 Python tests and 109 Node tests pass; `scripts/tts_eval.py`
is 72 pass, 5 known, 0 unexpected, after five golden cases that still expected
the wording from before 2026-11-11 ("케이스 1:", "공 배 수") were brought up to
date. All 30 clips were rebuilt from the final rules and transcribed back. Not
verified: I have not heard any of it; the listening was done by the person who
reported each item, one clip at a time, and nobody has listened to the final
set end to end. None of this is deployed: the backend still reads the old way.

> **Correction (2026-11-29).** "None of this is deployed" stopped being true two
> minutes after it was committed. Production was deployed from that commit
> (`d00dc58`) on 2026-11-25 at 12:03 UTC, and `scripts/smoke_test.py` passed
> against it. So production reads by the rules in this entry: 20% under the
> voice's pace, powers 25% slower.
>
> **Later the same day (recorded 2026-11-29).** Three more changes were made
> after that deploy, on reports from the same listener. They were left
> uncommitted until 2026-11-29 and are **not deployed**:
>
> - Powers are said 15% slower, not 25%. The power's slow-down sits inside the
>   overall one, so at 25% a power was at 0.6 of the voice's pace, and
>   (-2x²y)³ ÷ 4x³y² × (-3xy²)², with six of them, dragged. At 15% the
>   recognizer heard 27 of 31 powers (28 at 25%).
> - Everything is read 15% under the voice's own pace, not 20% (`MAX_RATE`).
>   The 30 clips total 451 s, down from 495 s.
> - Nothing pauses in front of a one-letter denominator. After the pause that
>   follows "괄호 열고", the b of (3a²/b)³ was heard as "d", by the listener and
>   by the recognizer; run on from the word before, it comes back as b. It is
>   still said 25% slower.
>
> The figures in this note are the ones written down at the time, in the code
> comments and the session; they were not measured again on 2026-11-29. The
> `mathtts` clips in `experiments/survey_full/` and `experiments/30 problems/ours/` were made with these
> three changes, so they are 5% faster than what production reads today.

**Changed as a result.** `pipeline/speech/speak.js` and its tests (commits on
`feat/speech-pacing`), `eval/cases.json`, `eval/problems.md` section H. The 30
problems, both sets of audio, the choices and the answer key are in
`experiments/survey_full/`.

**Still open.**
- With the second voice off, a root's end is not marked: √(2+1) and √2+1, and
  √(4a²) and √4·a², differ only by where a pause falls.
- (1/2)/3 and 1/(2/3) are still the same audio. 1+2/(x+1) and 2/(1+x+1) differ
  by one pause.
- `A < 90°` is read "A 는 90 보다 작다 도": the unit lands after the comparison.
  Found while writing a survey problem, which was reworded around it.
- "y 는 이" still comes back as "와이 느니", and "사 괄호 닫고" as "사과로 닫고":
  each is the cost of the rule that keeps the number before it at level.
- Three of 31 powers are still misheard on a given run, not the same three.
- Every remaining pause still takes 6–9 dB off the word before it. Only the
  ones reported were dealt with.
- The pause lengths and slow-down amounts (120, 250, 400 ms; 25%, 40%) were
  picked from a few variants each, not tuned.

## 2026-11-26 — What a page costs on Modal: $0.048 warm, $0.073 cold; 82% of the warm cost is Azure, and 70% of what Azure bills is SSML markup

**Question.** What does our pipeline cost per page and per problem, so that it
can be set against sending the page image straight to a vision model?

**What I did.** Metering is `pipeline/meter.py` (off unless `MATHTTS_METER=1`),
driven by `scripts/meter_run.py` and `scripts/meter_modal.py`, priced by
`scripts/meter_report.py` from the list prices in `scripts/meter_prices.json`
(all checked 2026-11-26). The sample is every PDF and image in `work/inbox/` and
`fixtures/`: 11 documents, 58 pages.

Nothing heavy ran on the laptop. An earlier attempt (`base1`, the `local`
route) loaded PaddleOCR-VL locally, took about 10 GB and crashed the machine
after 4 pages. This run is `modal1`:

```bash
python scripts/meter_run.py render --run modal1          # PDF -> PNG only, no OCR
MATHTTS_METER=1 modal deploy backend/modal_app.py        # a separate app, mathtts-meter
python scripts/meter_modal.py run --run modal1 --pass warm --url <its URL>
python scripts/meter_modal.py run --run modal1 --pass cold --limit 6 --url <its URL>
python scripts/meter_modal.py fetch --run modal1
modal billing report --for today -r h --show-resources --json > work/metering/modal1/billing.json
python scripts/meter_report.py --run modal1 --billing work/metering/modal1/billing.json
modal app stop mathtts-meter --yes
```

Warm = one unrecorded job to bring a worker up, then all 58 pages back to back.
Cold = the driver waits for zero containers before every page, so each job
starts its own worker; 6 pages only, because the web container takes 5 minutes
to stop and 58 pages would have been about 7 hours of waiting.

**What happened.**

| pass | pages | problems | Modal compute | Azure TTS | per page | per problem |
|---|---|---|---|---|---|---|
| warm | 58 | 335 | $0.483 | $2.274 | $0.0475 | $0.0082 |
| cold | 6 | 26 | $0.182 | $0.256 | $0.0730 | $0.0168 |

- Warm, Azure is 82% of the cost. The T4 work is under a cent a page.
- Azure billed 455 characters per problem to speak 133 (warm pass, 333 calls,
  none retried, none failed). About 70% of the billed characters are SSML tags.
- Cold, the worker's 90 s scale-down window is the cost: 667 s idle against
  125 s of jobs and 102 s of model load over 6 jobs. Compute per page is $0.030
  cold against $0.008 warm.
- Seen by the client: a page is done in 32.8 s warm (p50 29.2, p95 62.3), of
  which OCR is 21.5 s; 56.7 s cold.
- Two warm pages have no whole-page audio because a span failed `--strict`:
  `korean_math_tts_stress_test_p05` (problem 7 of 7; the other six have audio)
  and `fixtures/page.png`.
- `POST /jobs` hung on the first deploy. The metering app raised the per-IP
  limit to 100,000, and `take_slot` asks the Dict about every slot at once, so
  each request made 100,000 lookups and Modal answered 303 after 150 s. The
  metering app now skips the limiter; without the flag nothing changes.

**Result.** Measured: seconds, call counts, audio seconds. Computed: Azure
billable characters, from the text sent, by Azure's published rule. Estimated:
Modal compute, from worker-container seconds times list rates. Modal's own
bill for `mathtts-meter` that day was $0.710 against the estimate's $0.665 for
both passes; the bill also holds the web container and the three hung requests,
and its last hour may not have been final when it was read. Azure's invoice was
not checked, and neither was which tier the Speech resource is on; every
character is priced at the pay-as-you-go rate.

The comparison itself is **not done**. The direct route is written
(`meter_run.py direct`: one vision-model call per page returning the Korean
reading of each problem, then the same Azure voice on plain text) but has never
run: OpenAI answers 401 to the `OPENAI_API_KEY` in `.env`. My guess of about
$0.03 a page for it is a guess.

**Changed as a result.** `scripts/meter_run.py` (`render`, `direct`),
`scripts/meter_modal.py` (reads the rendered pages), `scripts/meter_report.py`
(labels for the direct route), `backend/modal_app.py` (the limiter bypass under
the flag). Not committed, like the rest of the metering code. The run's records
and report are in `work/metering/modal1/` (ignored by git). `mathtts-meter` is
stopped; the production app was not touched.

**Still open.**
- The direct route, on the same 58 pages, once there is a working OpenAI key.
- Cost alone does not settle it: both routes' readings have to be scored for
  correctness, and the figure to compare is cost per correctly read problem.
- Whether the SSML can be made shorter without changing what is heard. It is
  the largest cost there is.
- The cold figure is from 6 pages of one document (`kma3`).
- The report says "0 page(s) read by OCR" for the Modal routes: the workers'
  OCR records are not being counted under the pass. The stage table beside it
  is right (58 OCR stages).

## 2026-12-10 — Pipeline against a vision model on the same 58 pages: cheaper than Opus 5.5, dearer than Haiku 5.5, and graded least accurate of the three

**Question.** The comparison the 2026-11-26 entry left open: what does "send the
page image to a vision model" cost against our pipeline, like for like, and
which reads the problems correctly?

**What I did.** OpenAI still answers 401, so the direct route ran on Claude
(`scripts/direct_claude.py`, same system prompt as `meter_run.py direct`): one
call per page, Opus 5.5 and Haiku 5.5, each returning plain text and, in a
second arm, paced SSML written to two examples of ours. Nothing went to Azure
for those arms; what Azure would bill is computed from the returned text by the
meter's rule. The pipeline ran again on Modal as run `modal2`, this time keeping
each job's answer (`meter_modal.py` now writes `modal-warm/jobs/<page>.json`).
The first pass died on a dropped poll at page 49; `--resume` read the other 9.

Grading is `scripts/grade_readings.py`: one judge call per page (Fable 5.2,
effort medium) with the page image and the three plain readings under shuffled
labels A/B/C. The judge lists the numbered problems and gives each route one
verdict per problem.

```bash
venv/bin/python scripts/direct_claude.py read --run modal1 --model claude-opus-5-5 [--variant ssml]
venv/bin/python scripts/direct_claude.py report --run modal1
venv/bin/python scripts/meter_modal.py run --run modal2 --pass warm [--resume] --url <metering URL>
venv/bin/python scripts/grade_readings.py grade --run modal2
venv/bin/python scripts/grade_readings.py report --run modal2
```

**What happened.**

| route | per page | of which Azure | s per page |
|---|---|---|---|
| pipeline, paced SSML (modal2) | $0.0472 | $0.0392 | 30.9 |
| pipeline, plain text (arithmetic, not a run) | about $0.019 | about $0.011 | - |
| Haiku 5.5, plain | $0.0126 | $0.0114 | 6.6 |
| Haiku 5.5, paced SSML | $0.0444 | $0.0422 | 12.4 |
| Opus 5.5, plain | $0.0518 | $0.0121 | 8.7 |
| Opus 5.5, paced SSML | $0.1217 | $0.0480 | 18.3 |

The pipeline's Azure characters are the same 151,626 as on 2026-11-26. Modal
billed $0.458 against the estimate's $0.462. All 232 Claude calls succeeded and
all 779 SSML readings are well-formed XML.

Graded, 383 problems on 53 pages (5 pages have none):

| route | correct | wrong | ambiguous | missing | extra | correct % |
|---|---|---|---|---|---|---|
| pipeline | 282 | 38 | 18 | 44 | 1 | 73.6% |
| Haiku 5.5 | 300 | 46 | 30 | 7 | 0 | 78.3% |
| Opus 5.5 | 369 | 0 | 14 | 0 | 0 | 96.3% |

The pipeline's flags, read through: tables and boxed expressions not read at
all, the unread problem 7 of `stress_test_p05` counted once per sub-item, OCR
slips (최댓값 as 최앗값, α as a, ㉠㉡㉢ as digits, repeating-decimal dots lost,
segment/ray/line all read as 오른쪽 화살표), and fractions or roots whose extent
is not said.

**Result.** Measured: Claude's tokens and seconds, the pipeline's seconds and
Azure characters. Computed: every Azure figure. Estimated: Modal compute.
The grading is one model's reading of the page, not a person's, and none of the
198 flags in `work/metering/modal2/grading/flags.csv` has been checked by eye.
Two things about it are known to be unfair or unknown:
- "ambiguous" was judged on text. Our pacing exists to mark where a fraction or
  root ends, and the judge cannot hear it. With every "ambiguous" counted as
  correct the order is the same: 78.3%, 86.2%, 100%.
- The judge and Opus are from the same maker and may misread a page the same
  way. Opus's zero "wrong" has not been checked.
The paced Claude arms were priced but not graded, and no Claude audio exists.

**Changed as a result.** New: `scripts/direct_claude.py`,
`scripts/grade_readings.py`; `anthropic` prices in `scripts/meter_prices.json`;
`scripts/meter_modal.py` keeps job answers, survives a dropped poll, and has
`--resume`. `anthropic` is installed in `venv/`. Not committed. `mathtts-meter`
is stopped.

**Still open.**
- Check the flags by eye, the pipeline's "wrong" and Opus's "ambiguous" first.
- Whether pacing does resolve the "ambiguous" readings: synthesize them and
  listen, or run the survey with a third arm.
- Tables are not read. That is the largest single block of "missing".
- `kma_sheet_13_8_prob_p04` problem 17: the SSML says "… 일 은 보다 크다 오 분의
  …", the inequality word before its right-hand side; the plain text has it in
  the right place. 2 of 335 readings match that pattern.

## 2026-12-10 — Tables were dropped on purpose and their cells ran together; read now, graded accuracy 73.6% to 77.8%

**Question.** Which of the misses in the entry above are ours to fix, without
touching the OCR?

**What I did.** The Modal pass's OCR output is still on the metering volume
(`jobs/<id>/ocr/upload.md`, `upload_res.json`). `scripts/replay_speech.py`
puts it through `backend/job.py`'s own `run_job` with the OCR call replaced and
stage 4 off: all 58 pages in two minutes on the laptop, 236 MB, no cloud spend.
Unchanged code replays to exactly Modal's readings on 58 of 58 pages. After each
fix the pages whose readings changed were re-graded by the same judge
(`grade_readings.py --pipeline-route … --grading …`); the other pages keep
their verdicts.

**What happened.** Three changes:
- `backend/problems.py`: a table block was skipped ("an HTML table is not read
  aloud"), so a problem about a frequency table was read without it. It now
  goes with its problem, before the text when it is printed above it.
- `pipeline/normalize.py` `_table_text`: cells were joined by a space, so "9"
  and "0.30" in neighbouring cells became one math run read "90.30", and
  "3 | -1/2 | -2" was heard as a subtraction. Cells are joined by a comma, and
  an empty cell in a row that has others is said as 빈칸.
- `pipeline/speech/speak.js` `splitFractions`: a long fraction on the right of
  an inequality was split off, leaving "x 마이너스 일 은 보다 크다 오 분의 …". It
  now stays in the relation's piece: "… 은 오 분의 이 x 마이너스 삼 보다 크다".

| pipeline | correct | wrong | ambiguous | missing | extra | correct % |
|---|---|---|---|---|---|---|
| before | 282 | 38 | 18 | 44 | 1 | 73.6% |
| tables kept | 289 | 48 | 19 | 25 | 2 | 75.5% |
| and cells kept apart | 298 | 41 | 17 | 24 | 3 | 77.8% |

Without the synthetic stress-test document (270 problems): 81.5% as graded,
85.6% with "ambiguous" not counted, against Haiku 5.5's 75.2% / 83.0% and
Opus 5.5's 97.0% / 100%.

**Result.** Measured by replay and the same model judge; still no flag checked
by eye. The fixes are in the working tree only: not committed, not deployed, and
no audio was made from the new readings.

**Changed as a result.** The three files above, `scripts/replay_speech.py`,
`--pipeline-route` and `--grading` on `grade_readings.py`, and one new test
each in `tests/test_problems.py`, `tests/test_normalize.py` and
`pipeline/speech/span.test.js` (236 Python, 110 speech tests pass).

**Still open.**
- A table shared by several problems is read with the first one only.
- `kma_21_p02`: "4.a가양수일때" (no space after the number) is not seen as a
  problem start, so the page is labelled 1, 2, 3, 7.
- `정수와_유리수_p04`: the OCR put problems 19 and 20 in one block above the
  table, so the table goes to 20.
- The 16 sub-problems of `stress_test_p05` still fall under one problem and one
  failed span silences them all.
- `<<a, 3>, 3>` is read as inequalities.

## 2026-12-12 — Five more misses that were ours: sections that restart their numbers, marks over two points, OCR misspellings; re-graded at 325 of 383

**Question.** Of the 85 pipeline flags left in `grading-fixed2`, which are ours
to fix without touching the OCR?

**What I did.** Read every flag against the page's saved OCR output and the
replayed reading, changed the code, and replayed the 58 pages into
`work/metering/modal2/replay-fixed3/`.

**What happened.** About half of the 85 are not reachable from here: the OCR
returns a boxed expression as an `image` block with no text (kma3 28, kma_21 6,
18, 27), loses repeating-decimal dots, reads ㉠ as `\textcircled{7}` and ◆ as
`\diamond`, and drops or invents characters (`AC이고` as `ACO이고`, `32=2⁵` as
`32=2`). The 17 "ambiguous" verdicts are about where a fraction or root ends,
judged on text. Five things were ours:

- `backend/problems.py`: a number had to go up, so on a worksheet in sections
  ("7-1.", "7-2.", each starting again at 1) everything after the first section
  fell under its last problem, and one span that failed `--strict` silenced 16
  sub-problems of `stress_test_p05`. Right after a section heading a "1." now
  opens a problem; its label carries the section ("2-1"). The lines between the
  heading and that "1." go with it, not with the problem before the heading.
- `pipeline/normalize.py`: a root sign with nothing under it ("표기 대상: ±√,")
  became `\sqrt` alone, which does not parse; that was the failed span. It is
  `\sqrt{}` now, read 루트.
- `pipeline/speech/speak.js`: `\overrightarrow{AB}`, `\overleftrightarrow{AB}`
  and `\widehat{AB}` were read "A B 오른쪽 화살표", "좌우 화살표", "곡절 악센트";
  now 반직선, 직선, 호 A B. The OCR writes `\overrightarrow` for a segment's bar
  too, so `normalize.py` turns every one in a text into `\overline` when one of
  them is used as a length (set equal to something, or in a ratio).
- `normalize.py` `_OCR_TYPOS`: 최앗값, 절맞감, 절맛없, 절딪값, 최대공액수,
  옮지/올지 않은, 못과 나머지, 끌로 고치, 어떤 끝이어야, 닭음, 나늦셈, 겪은선.
- `normalize.py` `_table_text`: empty cells at the end of a table's last row
  are padding and are no longer said as 빈칸.

20 pages' readings changed; no page fails. `stress_test_p05` is 22 problems,
all with audio (was 7, one silent).

**Result.** Not measured. The 20 pages have not been re-graded: there is no
Claude key in `.env` or the environment of this session. `grading-fixed3/` holds
the other 38 pages' verdicts, ready for
`grade_readings.py grade --run modal2 --pipeline-route replay-fixed3 --grading grading-fixed3`.
By my reading the changes touch 24 to 27 of the 85 flags; that is a count of
flags, not a verdict. Not committed, not deployed, no audio made.

**Changed as a result.** The three files above; two golden cases in
`eval/cases.json` whose expected text was out of date (`html-table-content`,
`salvage-symbol-list`); tests in `tests/test_problems.py`,
`tests/test_normalize.py`, `pipeline/speech/span.test.js` (242 Python, 111
speech, 72 golden with 5 known gaps).

**Still open.**
- `\overrightarrow` with no length anywhere in the text stays 반직선, also where
  the page has a segment or a line (`stress_test_p07` 6 and 7).
- A boxed expression is an image to the OCR. Reading it needs a second look at
  that region, which is a change to stage 1.
- Labels now can be "2-1"; the client shows them as given and has not been
  checked with one.

### Re-graded the same day: 325 of 383 (84.9%)

A Claude key was added to `.env`, so the judge ran on the changed pages; the
other pages keep their round-3 verdicts.

- First pass (`replay-fixed3` → `grading-fixed3`, 20 pages re-judged, $2.61):
  pipeline 321 of 383. It showed a regression from the section fix: on
  `untested-topics-worksheet_p04` the answer key under the heading "정답
  (Answer key)" became its own run of problems, and the judge marked 21–25
  "extra" because the answers were read aloud. Before the fix the key had been
  glued to problem 25, unnoticed.
- Fix: a `paragraph_title` that opens an answer key (정답, 해답, 모범 답안,
  answer key) ends the page's problems; nothing after it is read
  (`backend/problems.py`, `ANSWERS`). Only in the per-problem split: a page
  read as one piece still reads its key.
- Second pass (`replay-fixed4` → `grading-fixed4`, the 2 pages that changed
  re-judged): pipeline 325 correct, 32 wrong, 15 ambiguous, 9 missing, 2 extra.
- Haiku and Opus print 303 and 372, up from 300 and 370, on readings that did
  not change: the judge was re-run on those 20 pages and gave different
  verdicts. Two pipeline problems also lost "correct" on unchanged or
  typo-only readings (`kma_21_p04` #11, `소인수분해_p07` #7). So about ±3 of
  any of these numbers is the judge, not the readings.

## 2026-12-20 — A baseline for page time from the saved run: the median exam page is done at 42.6 s, the worst at 366 s; first audio and cold starts are still unmeasured

**Question.** How long does a student wait for a page, and which stage is it
spent in?

**What I did.** Wrote `scripts/page_timing.py`. It uploads each page as a
client does, polls every 0.5 s, downloads the first problem's MP3 as soon as
the job offers it, and prints the median and the worst page for first audio and
for done, per stage, warm and cold, with what went wrong counted. This session
had no page images and no credentials, so the baseline was rebuilt from what
the run of 2026-12-13 left behind (code 6e8045b, PaddleOCR 3.8.0, T4): seconds
to done from `heldout/logs/paddle38_heldout3_pipeline.log` and each job's
`timings_s` from `heldout/results/paddle380_6e8045b/pipeline/`. It is saved as
`heldout/timing/baseline.json`:
`python scripts/page_timing.py --show heldout/timing/baseline.json`.

**What happened.** 21 pages, warm, seconds:

| | 9+ problems (12 pages): median | worst | all 21 pages: median | worst |
|---|---|---|---|---|
| done | 42.6 | 366.0 | 39.0 | 366.0 |
| ocr | 30.6 | 137.8 | 29.5 | 137.8 |
| speech | 1.6 | 1.9 | 1.5 | 1.9 |
| tts | 3.7 | 216.4 | 3.3 | 216.4 |
| everything else | 5.4 | 9.9 | 5.0 | 9.9 |

"Everything else" is done minus the three stages. It is 4.08 to 5.05 s on the
nine pages with 1 to 5 problems and 4.85 to 7.33 s on the exam pages (9.90 s on
the page that looped), so most of it is paid once per page, not per problem.

**Result.** Rebuilt from a saved run; the command itself has not been run
against a deployment. The saved run recorded neither the time to the first
audio nor the time a job waited to start, and it has no cold pass. Its seconds
to done were measured by `scripts/meter_modal.py`, which opens a new connection
for every request and sleeps 0.5 s after each answer; `page_timing.py` keeps one
connection and polls every 0.5 s, so a run of it is not measured the same way.
A simulation of the two loops against the same job puts the old one about
0.3 s later on done (not a measurement). The table prints the compared run's
note for that reason, and the first run of this command, not `baseline.json`,
is the "before" for done, first audio and everything else.

Three reviews of the command before its first paid run, each checked by a
second reader who tried to refute it, found twenty-eight ways a run could
mislead or be wasted. Each is changed and has a test.

- What a run needs: `--save`, which does not replace a file, and `--note`, the
  only trace of the code version in the saved file. Before the first job it
  checks that every file it writes can be written, that the `--cold-like` file
  is there, and that no two images share a name.
- When it stops: when the first, unrecorded job comes back without audio; at
  the first upload answered 429 (the production app's limit; a run of more
  than 10 jobs is refused unless the URL names the metering app); and after 3
  jobs in a row that gave no time to done or to first audio. On a page whose
  audio Azure refuses, the job is still "done", so without that last stop a
  run whose quota ran out would upload and wait out the other 28 jobs. Stopped
  by itself or by hand, it prints the table of what it measured and names the
  app to stop.
- What it lists: a warm job that waited 10 s or more to start, as a cold job
  that started within 10 s already was, both counted from the answer to the
  upload; a job during which this computer's clock stood still (the seconds
  come from a clock that stops while a laptop sleeps, and a run has 40 minutes
  of waiting in it), which is also left out of the numbers; a job whose end or
  first audio was seen by a poll that came more than 2 s after the poll
  before, which is left out of first audio, done and everything else (a poll
  that hung for the old 60 s timeout would have put a minute on one page; it
  is given up on after 10 s now).
- Cold pages: the wait before one is 480 s, not 400 s, and at least 420 s,
  because the app took 332, 359, 361 and 367 s to have no container left in
  the four saved runs; it is uploaded on a new connection. The 10 s check sees
  a worker that was still up but not a web container, so the cold table names
  its quickest "upload answered" beside the same page's warm one. The pages
  are chosen by name from a saved run (`--cold-like`, by default the baseline:
  five of its exam pages that were done within 120 s), never from how this
  run went, so two runs time the same five and not the page that takes six
  minutes.
- Noise: those five pages are timed a second time on the warm worker, and the
  table says how far the two timings of a page were apart. A change smaller
  than that has not been shown.
- Comparing (`--against`): each pair of numbers comes from the pages that
  finished in both runs and have that number in both, grouped by the other
  run's problem counts, with the pages left out named; a second table gives
  the change page by page (median, range, how many pages got lower); the other
  run's faults and the gap between its warm pages are printed.
- A run that was cut short: the saved file names the pages the run set out to
  time, and a table made from it says how many were not timed and exits 1.
  `--show` reads several files as one run, so a second run can supply the rest.
- Smaller: a figure that comes from fewer pages than its group says so; a page
  whose audio Azure refused or failed is left out of first audio, done, tts
  and everything else; "waiting to start" is only set by a poll that saw the
  job running; "upload answered" is a new row; an answer that is not shaped
  like a job's is a row, not a crash.

Cost per page comes from the meter, as on 2026-11-26. `--meter-run RUN` writes
the client's record of each job where `scripts/meter_report.py` reads it, so
one paid pass gives the times and, after `scripts/meter_modal.py fetch`, the
cost. The pass is built the way that entry's passes were: one unrecorded job,
then the pages on one worker, then a worker of its own for each cold page. The
five second timings run on the warm pass's worker. They are recorded as route
`modal-again`, and `meter_report.py` now takes their seconds out of that
worker's idle time; left in, a simulation put the warm pass's compute 17% up.

**Changed as a result.** New: `scripts/page_timing.py`,
`tests/test_page_timing.py`, `heldout/timing/baseline.json`.

**Still open.**
- Run it on the metering deployment: warm on the 21 pages, 5 of them a second
  time, the same 5 cold. By the saved readings that is 214,002 Azure characters
  ($3.21, of which the page that looped is 60,944) and about $0.5 of GPU.
- What the 4 to 5 s outside the stages is. The row "waiting to start" will
  split it at the moment the worker takes the job.
- Which Azure tier the key is on. The free tier takes 20 requests in 60 s and
  an exam page sends 9 to 11. In the run of 2026-12-13 two exam pages back to
  back put 20 requests inside 60 s eight times and 21 once, and all 141
  problems have audio. The free tier also ends at 500,000 characters a month,
  and the pipeline runs of 2026-12-10, 12-12 and the two of 12-13 add up to
  about 540,000 (151,626 + 89,632 + twice 149,500, the last two by the saved
  readings), with no audio lost in the last one. Both point at the paid tier;
  neither is a look at the Azure portal. Pages that take 20 s back to back
  would send about 30 requests a minute; `--gap` spaces them, and both runs of
  a comparison need the same gap.
