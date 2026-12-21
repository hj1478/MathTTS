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

## 2026-12-20 — What was written only in comments: 154 measurements, observations and known limits are now in this log, and 90 comments were false or out of date

**Question.** Which measurements, and which observations of how Azure, SRE,
temml, PaddleOCR and Modal behave, exist only in comments and docstrings? Which
comments are no longer true?

**What I did.** Read every comment and docstring of the 34 program files
(`backend/`, `pipeline/`, the three files in `pipeline/speech/`, `scripts/`) at
commit 6924075 and sorted each into: restates the code, tells the history of a
change, a measurement or an observation of an outside system, the reason for a
choice, a rule the code has to keep. Each measurement and observation was
looked for in `README.md`, `docs/`, `eval/` and `heldout/`. What was found
nowhere else is listed at the end of this entry. What could be run again was
run again on 2026-12-20: the readings with SRE 5.0.0-rc.4 and temml 0.13.3, the
claims about Python with Python. The paddlex 3.7.2 and 3.8.0 wheels were read,
not run (no GPU here). The Azure Speech SDK 1.50.0 was run against a stand-in
on localhost, not against Azure. A second reader then went through every
removed line of each group of files against the lists; `speak.js` was read in
three parts and then once more as a whole. The rules that were stated only in a
comment got tests, and each test was shown to fail when its rule is broken in a
scratch copy of the program.

**What happened.**

- In the 17 files of `backend/` and `pipeline/` (without `probe.js`), comments
  and docstrings were 125,653 of 304,195 characters, 41.3%. They are now 8,864
  of 181,967, 4.9%. In the 12 of them that the Modal images hold they went from
  115,038 of 273,110 (42.1%) to 8,513 of 161,593 (5.3%). Over all 34 files they
  went from 163,089 characters to 21,666.
- 154 items were only in comments: 32 measurements, 105 observations of an
  outside system, 4 version checks and 13 known limits.
- 90 comments were false or out of date. The ones most likely to mislead:
  - `speak.js` said a root over more than one term is read in a second voice.
    `VOICE_CHANGE` has been false since 2026-11-25, and since a4dd290
    (2026-12-18) such a root is read with its brackets said.
  - `speak.js` said SRE drops the brackets of a tuple of numbers. It is temml:
    it takes `3,4` with no space for one number, and SRE drops brackets around
    a single number. `(3, 4)` keeps them.
  - `speak.js` said `normalize.py` wraps every metric unit in `\mathrm{}`. It
    wraps cm, mm, km, kg, mL and ml. `3 m^2` stays as it is and is read "3 m
    제곱".
  - `ocr_vl.py` quoted, as verbatim model output, a line that the entry of
    2026-10-16 found had been edited by hand.
  - `ocr_vl.py` said `engine="transformers"` crashes because the layout model
    is paddle-only. paddlex 3.7.2 and 3.8.0 both carry a transformers predictor
    for the layout models. `engine=` is still handed to every sub-model. It was
    not run again, so whether it still crashes is not known; the entry of
    2026-07 stands as the warning.
  - `ocr_vl.py` named PP-DocLayoutV3. The pinned 3.8.0 loads PP-DocLayoutV4
    with PaddleOCR-VL-1.8.
  - `normalize.py` said Unicode has no superscript q and no subscript n. Both
    exist (U+107A5, U+2099); the tables in the file just do not hold them.
  - `normalize.py` said `14:00` would be read "14 콜론 00". `speak.js` has read a
    colon between two operands as 대 since the repository's first commit
    (2026-10-16), the commit the comment came in.
  - `meter.py` listed the places that write a record "and no others". Five more
    do.
- The second readers found 1 removed line that no list held, 13 items whose
  entry left out part of what the comment said, and 7 items marked as recorded
  elsewhere that were not. All are in the lists now. 11 of the lines that were
  kept said something wrong and are corrected, and 2 removed lines were put
  back.
- 166 rules were stated only in a comment. 162 have a test now; the other 4 are
  listed under "Still open".
- Eight scripts print the first paragraph of their module docstring as
  `--help`. Those docstrings are unchanged byte for byte: 11,511 characters, of
  which 684 are printed.

**Result.** Verified: `python scripts/same_program.py BASE`, with BASE the
commit this change was made on (a2cce09, which is 6924075 plus the page-timing
script), reports the same program for each of the 33 files that changed. For
Python that means equal syntax trees once docstrings are set aside, for
JavaScript equal trees from Node's own parser. `pytest` (852 passed, 2 skipped)
and `node --test` (158 tests) pass. Stages 2 and 3 give the same normalized
text, the same readings and the same SSML as before for the saved OCR text of
the 21 held-out pages (282 readings). Not verified: the items in the list that
say so, and nothing was run on a GPU, on Modal or against Azure. Two kept lines
in `speak.js` could not be checked: that Azure rejects a `<voice>` inside a
`<voice>` (only a paid call would show it, and the code under the line is idle
while `VOICE_CHANGE` is false), and that the OCR runs two answers together
inside a chain of relations (no stored OCR text has such a chain).

**Changed as a result.** Comments and docstrings are deleted, except: 110
single lines where an outside system forces what the code does (Azure, SRE,
temml, PaddleOCR, Modal; also the OpenAI and Claude APIs, Python, Node, Debian,
OpenMP, the PDF and MP3 formats and the operating system), three of them
one-line docstrings; the eight `--help` docstrings; the docstring of
`_download_weights` in `backend/modal_app.py`, because Modal builds the weights
layer from that function's source text and a change to it would rebuild the
layer; six `# noqa: E402`; and the `#!` first lines. The rules are tests now:
352 cases in five files under `tests/` (`test_backend_rules.py`,
`test_modal_app_rules.py`, `test_pipeline_rules.py`, `test_normalize_rules.py`,
`test_script_rules.py`) and 37 tests in `pipeline/speech/speak_rules.test.js`
and `casual_rules.test.js`; about 1,130 breakages of the program were tried
against them. `tests/test_normalize_steps.py` (35 cases) covers the steps of
`normalize.py` that could be deleted with no test failing and that only a
comment had guarded. The reasons for a choice that were only in comments (79)
and every false or out-of-date comment are in
`docs/findings/comments_2026-12-20.md`. `README.md` pointed at five removed
docstrings: four pointers lead to this log now, and the list of
`modal run scripts/modal_diagnostics.py::…` commands moved from the fifth into
the README itself. Its worked example showed a chain of relations read without
particles and shows today's reading. `scripts/same_program.py` is new.

**Still open.**

- Rules without a test, and why: `MAX_SIDE` and `JPEG_QUALITY` in
  `scripts/photo_eval.py` have to equal what the app does before an upload, and
  the app is in another repository; `fixture_of` in the same script is a
  function inside `main()`, and a wrong match changes only that probe's own
  table; the epoch seconds that `_trace` prints in `backend/modal_app.py` are a
  log format read by hand; running `_UNIT_DIGIT` before `_SUP_UNBRACE` in
  `normalize.py` only leaves a space inside the formula, and the text and SSML
  stay the same.
- Faults seen while checking and left alone, because this change may not alter
  what the program does. Each was run on 2026-12-20:
  - `speak.js`, `splitAbs()`: the last letter of a command before an absolute
    value is taken for a coefficient. `a \neq |x-1|` is read "a 는 곱하기 x 빼기 1 의
    절댓값 과 같지 않다" and `2 \times |x-1|` "2 곱하기 곱하기 x 빼기 1 의 절댓값"; the same after
    `\div`, `\pm` and `\cdot`.
  - `speak.js`: the rule that takes 곱하기 out between a closing bracket and a
    unit works in the text only. For `(6+a)\mathrm{cm}^2` the text is "… 괄호 닫고
    제곱센티미터" and the SSML, which is what is heard, still says "… 괄호 닫고 곱하기
    제곱센티미터", because a pause stands between the two words there.
  - `speak.js`: `(\frac{12}{3})^2` is read "3 분의 12 제곱" and `(\frac{3}{10})^2`
    "10 분의 3 제곱", the same words as a power of the numerator alone. SRE drops
    the brackets for a numerator of 1 to 19 over a denominator of 1 to 10; the
    rule that says them again takes one digit over one digit.
  - `speak.js`: a chain of relations that ends in a repeating decimal is not
    cut into its pairs. `-1 \leqslant x \leqslant 0.\dot{3}` is read "마이너스 1
    작거나 같다 x 작거나 같다 영 점 삼 삼 반복"; with 3 at the end it is "마이너스 1 은 x 보다 작거나 같다
    , x 는 3 보다 작거나 같다".
  - `speak.js`: `endsWithJong('1000000000000')` is true although 일조 ends
    without a 받침.
  - `speak.js`, code that can do nothing today: `--alt-voice` and the two
    `replaceAll` calls that write sibling voices, while `VOICE_CHANGE` is
    false; the check for `<merror>`, because temml 0.13.3 throws or writes
    `<span class="temml-error">` and never that tag; in `keepFractionBrackets`
    the skip for a fraction that "opens and closes" a bracket; the
    single-letter alternatives of `ROOT_FRACTION`.
  - `normalize.py` writes 와 and 는 for similar quadrilaterals whatever the last
    letter of the name is. `□ABCL∽□EFGN` is read "사각형 A B C L 와 사각형 E F G N 는
    닮음", while `△ABL∽△DEN` is read "삼각형 A B L 과 삼각형 D E N 은 닮음".
  - `normalize.py`: `□ABCD≡□EFGH` is read "사각형 A B C D 합동이다 사각형 EFGH".
  - `normalize.py`: inside dollar signs, a bracketed number before a bracket
    that holds a command of four or more letters is taken for a list marker.
    `$(1)(\sqrt{3}+1)$` becomes `(1) $(\sqrt{3}+1)$`; `$(2)(x+1)$` and
    `$(1)(\pi+1)$` stay products.
  - `normalize.py` puts a comma between two formulas that stand two or more
    spaces apart, but not when the first ends in an operator. An operator
    written as a command is missed: `$x \times$` and `$3$` two spaces apart
    become `$x \times$, $3$`, read "x 곱하기 , 3"; the same for `\div`, `\leq` and
    `\cdot`. After `$x =$` no comma is put.
  - `normalize.py`: a row of dots that stands with other text is read dot by
    dot. "답은 ······ 3이다" is read "답은 닷 닷 닷 닷 닷 닷 3 이다".
  - `normalize.py`: "값은 `$1-2$` 이다" loses its dollar signs, so the subtraction
    reaches the voice as the characters "1-2".
  - `normalize.py`: `$\lcm(4, 6)$` is read "(4, 6)"; `\operatorname{lcm}` is
    read 최소공배수.
  - `normalize.py`: the rule that drops a formula with hanja or U+FFFD in it
    drops four formulas in the stored PaddleOCR 3.7.0 text of the held-out
    pages. Three are real formulas in which the OCR wrote a blank or Hangul as
    hanja (`textbook_202237_p17` and two on `_p18`); the fourth (`_p20`,
    U+FFFD) is an icon. `tests/test_normalize.py` asserts the drop on `_p17`.
    The 3.8.0 text has no hanja in a formula.
  - `normalize.py`: a blank drawn as more than 13 boxes inside one another
    comes out as two blanks. The deepest in the stored text is 8.
  - `pipeline/dot_check.py`: `\ldots` after a decimal does not count as a sign
    of repetition, while `\cdots` and `...` do. A page whose only sign is
    `$ x=0.444\ldots $` is not sent to the check. PaddleOCR 3.8.0 writes that
    on `kice_2025_2_middle_math_p01`, which is sent only because it also holds
    the word 순환.
  - `backend/modal_app.py`: when the worker's call ends with an `OSError` or a
    Modal gRPC error, `call_ended()` reads it as "status unknown", and a job
    still marked queued stays queued until the 24-hour cleanup. Reproduced with
    the test fixture and a fake call, not on Modal.
  - `pipeline/azure_tts.py` and `scripts/question_audio.py` treat a file of 44
    bytes or fewer as no audio. The SDK's WAV header is 46 bytes and the file
    it leaves without audio is empty, so the check works, but 44 is not the
    header's size.
  - `scripts/meter_run.py`: `direct` waits 2 s after its second failed try as
    well, which the service does not. `SCALEDOWN_S` in
    `scripts/meter_report.py` is used nowhere; a test now ties it to the
    worker's window.
- Not run again: `engine="transformers"` on the pinned versions; whether
  `pip install paddleocr` alone still raises DependencyError with 3.8.0;
  anything about the Azure voice.
- Out of date in the documents and not touched here:
  - `README.md`: the golden-suite counts (66 cases, 60 pass, 6 known; today 98,
    94 and 4).
  - `README.md` line 404 says the deployed app has only the worker, the web API
    and the hourly cleanup; `formal_tts` is a fourth function. `docs/API.md`
    lines 51-52 say no OCR runs on a warmup; a worker that starts, also when
    `/warmup` starts it, runs one OCR call.
  - This file: the entry of 2026-10-19 on `volume.commit()` and on the two
    `speak.js` passes; the entry of 2026-08 on the retry in
    `dot_reading_probe.py`, which has none; the entry of 2026-11-25 on a root's
    end being unmarked, which predates a4dd290 (also `eval/problems.md` line
    81); the line on `A^c` read "A 의 c 제곱", fixed on 2026-12-18; the lines on
    SRE dropping the brackets of "a fraction of two single digits", where SRE's
    range is 1 to 19 over 1 to 10 (the ✅ on `eval/problems.md` line 73 holds
    for single digits only).
  - `eval/problems.md` line 37 and `eval/topics.md` line 50 say ∽ is read 물결표;
    it is read 닮음 today. `eval/topics.md` line 60 spells 싸인 and 코싸인, which are
    read 사인 and 코사인.
  - The module docstring of `scripts/photo_eval.py` says both page clean-up
    models are off. It is kept because the script prints its first line.
- The guidance blocks in `README.md` and at the top of this file, the dated
  entries above (2026-07 on `engine=`, 2026-08 on the heuristic, the note of
  2026-11-29 in the entry of 2026-11-25 on where its figures were written down)
  and the worksheets for issues 12, 15 and 17 still send the reader to comments
  and docstrings of `ocr_vl.py`, `normalize.py`, `speak.js`, `probe.js`,
  `tts_probe.py`, `dot_check.py`, `dot_eval.py` and `run.py`. Those are gone;
  `git show 6924075:<path>` prints them.

### Only in comments until 2026-12-20

Line numbers are those of commit 6924075. An item with a date was measured on
that date; an item without one was read from the comment as it stood.

#### `pipeline/ocr_vl.py`

- PaddleOCRVL's engine= argument accepts five values: paddle, `paddle_static`,
  `paddle_dynamic`, transformers and onnxruntime (paddleocr 3.7.0). (L25-33;
  2026-07)
- `pip install paddleocr` alone raises DependencyError when the pipeline is
  created; paddlex[ocr] has to be installed as well. Seen with paddleocr 3.7.0
  and paddlex 3.7.2; not tried again with 3.8.0. (L35-37; 2026-07)
- With paddleocr 3.7.0 the layout model (PP-DocLayoutV3) and the PaddleOCR-VL
  weights download by themselves from HuggingFace to
  `~/.paddlex/official_models/` on the first run, hundreds of MB. The pinned
  3.8.0 uses PaddleOCR-VL-1.8 with PP-DocLayoutV4. (L38-39; 2026-07)
- PaddleOCR-VL loads the orientation classifier and the unwarping model only
  when the pipeline is built; each predict() call says whether they run, and a
  call cannot switch them on when they were not loaded. (L72-74)
- PaddleX's `save_to_markdown()` sets `res.save_path` to the file it wrote, so
  the path of the saved markdown is read back from the result and no file name
  is assumed. (L104-107, 129)
- With the photo clean-up on, the boxes in the saved JSON are in the cleaned-up
  page's coordinates and the quarter turn the page was given is in
  `doc_preprocessor_res.angle`; backend/problems.py turns the boxes back, but
  the flattening cannot be undone. (L109-115)
- PaddleOCRVL.predict() returns an iterable that can yield more than one result
  for one input; `run_image()` joins their markdown. (L127)

#### `pipeline/normalize.py`

- SRE reads two bracketed numbers side by side, '(3) (2)', as the product '3
  곱하기 2', so digit-only list markers are moved out of the math; with no space
  before real math, '(2)(x+1)' stays a product. (L22-24)
- SRE says "빈 칸" for an empty first row, an empty middle row, a last row that
  holds only "&", a leading "&", a trailing "&" and "&&", so the OCR's "&&",
  empty rows and empty leading cells are removed, and an environment left with
  one unaligned row is unwrapped. A bare `\\` before `\end`, the usual empty
  last row, is not spoken at all in cases, aligned, array and pmatrix, because
  temml drops that row (temml 0.13.3, SRE 5.0.0-rc.4, ko, clearspeak). (L42-43,
  205-206, 471-474; 2026-12-20)
- SRE reads `\vec{a}` as 'a 오른쪽 화살표', the words it also uses for the arrow of x
  `\to` …, so it is rewritten to `\text{벡터}a`; `\overrightarrow{AB}` is left
  alone as 반직선 AB. (L53-54, 305-307)
- An orphan bracket whose partner Hangul split off ('그래프(초3-4)') must be moved
  out before the math test, or it counts as the parentheses signal and a grade
  label is read '초 3 빼기 4 괄호 닫고'. (L55-57, 750-754)
- SRE (ko) reads ∠ 각, raw ° 도, ≡ 합동이다, ⊥ 수직이다, ∥ 평행하다, but ∽ 물결표, → 오른쪽 화살표,
  `^\circ` as function composition and `\cong` 거의 같다 (its words for ≈); hence ≅
  maps to `\equiv` and ° stays raw. (L101-108)
- SRE (ko) reads `\Box` as 흰색 정사각형; speak.js rewrites that to 네모 after SRE.
  (L113-114)
- HTML the OCR puts around figures and tables, left in, is wrapped as math and
  spelled letter by letter; only known structural tags are removed so prose
  like `<m, n>=k` is untouched. (L146-151)
- The OCR can cut a table off mid-way, leaving table tags that never close;
  only the tags are dropped so the cell text survives. (L153-154)
- SRE reads a `\quad-spaced` condition after a blank box, `\Box \quad (a<0)`,
  as a multiplication ('네모 곱하기 괄호 열고 a...'). (L190-191)
- A one-row array is unwrapped together with its column spec, or the spec is
  read as math ('r 빼기 4 콤마 ...'); a multi-row array keeps both because temml
  fails without the spec. (L212-215)
- PaddleOCR-VL corrupted 절댓값 (with its particle) on every KMA and 단원평가 sheet
  seen so far; the corrupted forms are not Korean a worksheet prints, so
  whole-word replacement is safe. (L255-257)
- 핀 근, 헌근 and 점선의 점점 are replaced wherever they occur because none of them is
  Korean and each stood in a problem about roots or tangents on the held-out
  exam pages. The stored 3.7.0 text has each once
  (`kice_2026_1_middle_math_p02` "핀 근이", `kice_2026_2_high_math_p01` "헌근이",
  `kice_2026_2_middle_math_p02` "점선의 점점"); the 3.8.0 text of the same 21 pages
  has none. (L259-260; 2026-12-13)
- In the PaddleOCR 3.8.0 runs 절댓값이 came out as 절망없이 and 절맞이, 바둑돌 as 바둑둑, 모둠 as
  모듈, 항상 as 향상, 고른 as 꼬는; real words are replaced only inside the phrase they
  were misread in. (L274-277; 2026-12-14)
- The OCR drops the ○ and × of '○표, ×표'; they are put back as the words 동그라미표
  and 가위표, since a bare ○ is not spoken and × would be read as a times sign.
  (L283-285; 2026-12-16)
- The OCR adds markdown heading and bold marks that are not on the page, and
  the voice reads each '#' aloud ('샵 샵 조건'). (L295-296)
- The OCR can stop mid-way and leave a `\begin{cases}` or `\end{cases}` that
  never closes; the tag is taken out of prose so its name is not read.
  (L335-336)
- A bare `\sqrt{..}` in prose must be kept whole before the command table turns
  `\sqrt` into √; otherwise its braces become literal and are spoken as 중괄호.
  (L338-339)
- A mixed number with a space and the integer outside the span
  (`우유 2 $\frac{3}{4}$`) was read '2 4 분의 3' and heard as 3/24; the integer
  moves into the span, except at the start of a line, where it may be a problem
  number. (L359-361)
- SRE reads a unit in brackets after a number (`=90(\mathrm{cm})`,
  `=22(\text{그루})`) as a product, '90 곱하기 괄호 열고 센티미터 괄호 닫고'; the brackets are
  removed. (L366-367)
- After π, a letter or a closing bracket a bracketed unit is read as a
  function's argument; its brackets go only for a unit of two or more letters
  or a one-letter unit with an exponent, since '(m)' or '(t)' may be f(m) or
  g(t). (L371-374)
- One letter and a colon before an equation is a label but was read as a ratio
  ('E 대 2', 'p 대 x'); it moves out only when that colon is the formula's only
  one and an '=' follows, so 'a : b = 2 : 3' stays a ratio. (L386-389)
- A part label the OCR put inside a display formula was read '2 곱하기 루트 ...'; it
  moves out when it stands straight before a root or a fraction. (L391-392,
  1037-1038)
- The OCR writes the 닮음 sign between two figures as ∼ (U+223C) as often as ∽
  (U+223D); only ∽ is in the symbol table, so ∼ was left unspoken. (L394-395)
- ≒ arrives from the OCR as `\doteq` or `\fallingdotseq`; SRE reads `\doteq` as
  '한계에 접근하다', so it is rewritten to `\approx`, read '거의 같다'. (L400-401)
- The OCR writes an arc as 'AB⌒', the mark after the letters, or as
  `\overset{\frown}{AB}`; both become `\widehat{AB}`. (L403)
- A run with a lowercase word of four or more letters is English prose, not
  math; wrapped, SRE spells it letter by letter. (L453-455)
- Math symbols left unwrapped inside an English-prose run (√ ± × ÷ ≤ ≥ π ∠ ° ²
  ³) are silently dropped by the TTS voice, so they are written as Korean
  words. (L457-458)
- '[3,4]' used not to count as math, so its brackets were silent, while '(3,4)'
  at least reached the speech stage; '[' now counts as a math signal like '('.
  (L538-539)
- The OCR sometimes emits a table row, or a whole table, without `<td>`/`<th>`
  tags; its text is kept, since the cells are problem data. (L548-553)
- The OCR gives every table row as many cells as the widest row, so '7, 8, 4,
  9, 15, 5, 3' in a 10-wide grid was read with three 빈칸; right-edge columns
  empty in every row are padding. (L558-561)
- A first table row with one filled cell and the rest empty is a caption over
  the table, such as '(단위: 시간)', not blanks to fill in. (L579-580)
- The OCR sometimes takes a problem number into the math (`$5. (3x+4)$`), where
  SRE reads it '5 마침표 곱하기'. (L666-668)
- A choice mark the OCR pulled into a formula is moved out only for 1-5 at the
  very start of a span, because `\textcircled{7}` elsewhere is as often ㉠ as ⑦.
  (L821-824)
- The OCR sometimes marks only the exponent as math, `(x − 1)$^{2}$ + 3`, so
  the bracket before it stayed prose and was never spoken; a script-only
  formula is joined to what stands right before it. (L830-834)
- A formula with Chinese characters or U+FFFD in it is taken for an icon or
  decoration the OCR tried to read and is dropped, on the ground that Korean
  math worksheets print no hanja inside formulas; it is looked for only inside
  a span. In the stored PaddleOCR 3.7.0 text of the 21 held-out pages 4
  formulas have hanja or U+FFFD and only one is an icon
  `(textbook_202237_p20)`. The other three are real display formulas in which
  the OCR wrote a blank or Hangul as hanja (one on `textbook_202237_p17`, two
  on `textbook_202237_p18`), and the rule drops each of them whole;
  `tests/test_normalize.py` asserts the drop on p17. The 3.8.0 text of the same
  pages has no hanja in any formula. (L840-845; 2026-12-20)
- Two complete formulas on one line with only a wide gap between are two
  columns; read with no break they were heard as one product, so a comma goes
  between, unless the first ends in an operator or the second starts with one,
  a unit or a command. (L857-861)
- On every page of the held-out, 58-page and self-made sets where they occur
  the OCR read ㉠ as ⑦ (9 of 10) or `\textcircled{7}`, ㉡ as ⑧, ☺ (4 of 4 in a
  sentence) or once Ⓝ, ㉮ ㉯ as ⑦ ⑧, and ㄱ. in a 보기 list as '7.' with 나. 다. after
  it. (L884-891, 911; 2026-12-18)
- Prose can begin with `$` or with a `\begin` that never closes; told from a
  span by how it starts, it was read as a span and took the rest of the page
  into the formula, so parts are told apart by position. (L1017-1019)

#### `pipeline/speech/speak.js`

- SRE wraps an implied product such as 3x or ab in `<prosody rate="+25%">`, and
  on the Azure voice answer choices made only of such terms were heard to fly
  by (2026-11-10); that is why capRate() unwraps any prosody that speeds up.
  (L150-154; 2026-11-10)
- On the Azure voice "① 1" is exactly as long as "1" and "①" alone produces no
  audio at all (measured 2026-11-10), so the labels of answer choices were
  never heard. (L169-174; 2026-11-10)
- Of the one-character units the Azure voice is silent on ㎖, reads ㎠ and ㎤ in
  English, and reads ㎡ and ㎥ in Korean (measured 2026-11-11). (L221-223;
  2026-11-11)
- With a pause after the power the recognizer got 5 of 10, and the time from
  the power word to the next word was 455 ms plain, 575 ms at 25% slower, 705
  ms at 40% slower and 896 ms with the pause; slowed, 제곱 keeps the ㅂ that the
  pause loses. (L282-297; 2026-11-25)
- For (-2/3) the recognizer heard 일 for the 2 after 의; said slower, the 2 is
  recognized as 이 in both places tried ("삼 분의 이", "x 의 이 제곱"), while a pause
  between 의 and the 2 left 의 mumbled ("삼 분 이"). (L301-307; 2026-11-25)
- The comment above the closing-bracket rule gave the drop of the word before a
  pause as 4 to 9 dB. The entry of 2026-11-25 says 6–9 dB and its table runs
  from −5.8 to −8.9 dB; nothing records where the 4 came from. (L311-316;
  2026-11-25)
- The lone b before 분의 in (3a²/b)³ lasted 234 ms and was not recognized; 25%
  slower it lasts 312 ms and is heard as b, 40% slower it came back as "d", and
  a pause after it lowered it by 5.7 dB. (L329-333; 2026-11-25)
- A letter the sentence goes on from ("상수 a 의 값") measured at full level,
  unlike the r before a comma (16 ms after 길이가 and 7.6 dB down; -2.4 dB with a
  pause before it; slowing it did nothing). (L343-348; 2026-11-25)
- SRE puts a pause in front of the 는/은 it says for "=" after a longer left side
  ("삼 분의 y ‖ 는 이"), which left "는 이" between two pauses with its 2 at -11.8 dB.
  (L358-362; 2026-11-25)
- After a syllable with no 받침 the Azure voice swallows the glide of 와이, so the
  y of "이차함수 y 는 …" was recognized as "i" ("수와이" -> "수아이"); a slight pause
  before the letter brings it back. (L366-370; 2026-11-25)
- In the "사 사" of 0.4̇ the second syllable took 156 ms of the pair's 391 ms;
  with a comma or a pause between the two, the second dropped 10 to 16 dB and
  the recognizer lost 반복. (L377-381; 2026-11-25)
- Before a pause "루트 이" is recognized as "루트의" or just "루트" ((√5-√2) came back
  as "루트 오 마이너스 루트 괄호 닫고"); a very short pause between 루트 and the 2 keeps the
  number, and with no pause after it the 2 is heard. (L385-388; 2026-11-25)
- SRE (ko, clearspeak) reads `\overline{AB}` as "A B 윗줄": it names the bar and
  never says 선분, which happened 21 times in the corpus of the time (issue #20,
  the list marked with a cross); the span is cut before SRE rather than fixed
  in SRE's words afterwards because 선분 has to come first and in SSML the
  letters sit inside `<say-as>` tags. (L478-483)
- A 선분 or a repeating decimal inside a fraction, a root or a power cannot be
  cut out of the span, because the pieces around it (`\frac{` and `}{2}`) are
  not formulas; before the fix such a span fell back to the uncut reading ("C D
  윗줄 분의 A B 윗줄", "2 분의 0 마침표 3 위의 점"), and now the words are written into the
  LaTeX as `\text` and SRE reads them in place ("분모가 선분 C D 이고 분자가 선분 A B 인
  분수"). (L509-514)
- The corpus of the time had 50 real coordinate pairs and one problem whose
  whole point is telling a 자릿점 (thousands) comma from a 순서쌍 comma; in SRE's
  clearspeak reading (locale ko) "(3,4)", "[3,4]" and a bare "3,4" all came out
  "3 콤마 4" while "(a,b)" kept its brackets, so the brackets of a numeric tuple
  are said by speak.js to make it consistent with the symbolic one. (L534,
  536-541)
- SRE's clearspeak (locale ko) drops square brackets around a single number or
  letter: [x] came out "x" and [2.7] + [-1.2], the 가우스 기호 of a worksheet, "2.7
  더하기 마이너스 1.2" (2026-12-17); the index of a root, `\sqrt[3]{x}`, is not such a
  bracket. (L545-547; 2026-12-17)
- SRE's clearspeak (locale ko) reads `\perp` between two letters with no
  particles, "l 수직이다 m", though `\parallel` comes out right ("l 은 m 과 평행하다");
  the particle follows the 받침 of the letter's Korean name, so l, m, n and r
  take 은/과 while x, s and f take 는/와, which SRE's own readings confirm ("x 는 3
  보다", "s 는 3 보다", "f 는 3 보다", "r 은 3"), and an earlier version of the list
  wrongly had f, s and x. (L550-558)
- In the chain pattern a term is a letter or number, a fraction, a root, a
  Greek letter or an absolute value, with an optional superscript and with
  braces nested at most one level deep; without the lookbehind a match could
  start inside a term and slice `x^2` into `x^` and "2". (L591-595)
- The OCR ran two answers together into one span, `c \leq 3 4-2 \leq d`; "3
  4-2" is not one operand, so such a span is not cut as a chain. (L631)
- When only the first relations of a longer chain were taken, the rest
  (`\leq r`) was left as a piece of its own and SRE's clearspeak read it as a
  clause with no subject; the pattern therefore takes every link of a chain.
  (L682-683)
- temml rejects `p\leqk`, a relation command run into the letter after it, as
  an unknown command, so the pieces of a chain are joined with spaces. (L690)
- With the marker moved, `3 < |x-1|` was spoken "3 은 보다 작다 x 빼기 1 의 절댓값": SRE's
  clearspeak closes a relation inside the piece it is given, so right after a
  relation the absolute value keeps SRE's own reading, "3 은 절댓값 x 빼기 1 보다 작다".
  (L708-711)
- SRE (locale ko, either rule set) reads a piece that ends in a sign minus
  ("y=-" before `|x-1|`, a lone "-" before `0.\dot{3}` or a root) with a
  dangling "빼기"; the sign belongs to what follows, so speak.js says it as a
  word of its own, 마이너스. (L769-771)
- SRE's clearspeak (locale ko) reads a relation left alone between two cut-out
  pieces without particles ("=" alone is "같다", ">" alone "크다"), so
  `\overline{AB}=\overline{AC}` was "선분 A B 같다 선분 A C" and `|a-b|=|b-a|` "a 빼기
  b 의 절댓값 같다 b 빼기 a 의 절댓값" (found in the 2026-12 review; the first is in the
  held-out readings), and a piece that ends in an inequality strands its verb
  ("x>" is "x 는 보다 크다"; `\leq 2` before a 선분 is "는 2 보다 작거나 같다 선분 C D");
  speak.js now says 은/는 where the sign is and the verb after the right-hand
  side, picks the particle from the 받침 of what was said before, and leaves
  "x=", "=2" and ">2" at the start of a piece to SRE. (L804-815, 823; 2026-12)
- SRE reads `\Box` and `\square` as "흰색 정사각형"; fixMisreads says 네모.
  (L1114-1136)
- SRE says a squared or cubed unit unit-first ("9 센티미터 제곱" for
  `9\mathrm{cm}^2`); fixMisreads turns 센티미터, 밀리미터, 킬로미터 and 미터 around.
  (L1114-1136)
- SRE reads `\triangle` as "흰색 상향 삼각형", the Unicode name of the character;
  fixMisreads says 삼각형. (L1114-1136)
- SRE writes sin and cos as 싸인 and 코싸인; fixMisreads respells them 사인 and 코사인,
  as textbooks do. (L1114-1136)
- Every "콜론" SRE says becomes 대, so a colon that is not a ratio (set-builder
  notation, the name of a condition) is read as a ratio unless an earlier step
  takes it out. (L1114-1136)
- Two of the notations that fixMisreads() rewrites were on the ❌ list (not
  conveyed at all) of the 60-notation sweep of issue #20: △, which SRE reads by
  its Unicode name "흰색 상향 삼각형" (rewritten to 삼각형), and ∽, which it reads "역
  물결표" (rewritten to 닮음이다). The ∽ rewrite rests on an assumption: in this
  pipeline ∽ only ever means 닮음. The sweep's table is in the issue, not in the
  repository; README.md gives its counts (43 read correctly, 9 awkwardly, 4 not
  conveyed). (L1124-1126)
- SRE's clearspeak reads x `\leqslant` 3 as "x 작거나 같다 3", with no particles,
  where x `\leq` 3 is "x 는 3 보다 작거나 같다"; speak.js renames `\leqslant` and
  `\geqslant` to `\leq` and `\geq`. (L1150-1153)
- SRE 5.0.0-rc.4 (ko, clearspeak) drops the brackets around `\frac{n}{d}` for
  exactly n = 1..19 over d = 1..10, under a power and right under a root alike;
  mathspeak never does. (L1216-1218; 2026-12-20)
- (12/3)² and (3/10)² still lose their brackets in the text and in the SSML:
  SRE drops them up to 19 over 10, the rule covers one digit over one digit.
  (L1216-1218; 2026-12-20)
- Once radicands were said in brackets, √((2/3)²) lost the brackets of its
  fraction: the bracket that opens the radicand was taken for the fraction's
  own. (L1231-1233)
- SRE also drops the brackets that bracketRadicands puts around a fraction of
  numbers right under a root, so √(3/7) came out "루트 7 분의 3", the casual
  reading of 3/√7. (L1243-1245)
- The relation word is moved to the end only in a span with exactly one
  relation between two figures; a span that also has a comma, an equation or a
  second relation keeps SRE's order. (L1266-1271; 2026-11-25)
- In SSML SRE puts a break after the 의 it says between F, G and H, so a rule
  that allowed only spaces there fixed the text and left the audio saying "삼각형
  F 의 G H" and "네모 F 의 G 의 H I". (L1289-1292; 2026-12)
- Until the review of 2026-12-13 the vertex rule also removed the 의 of a
  function written with brackets, so P(A) was read "P A"; SRE says "F 의 G" for
  FG and for F(G) alike, so the brackets are looked for in the LaTeX.
  (L1295-1298; 2026-12)
- SRE says 곱하기 between a closing bracket and a unit, "괄호 닫고 곱하기 센티미터 제곱" for
  (6+a)cm²; fixMisreads takes it out of the text. (L1318; 2026-12-16)
- SRE reads a power of a power with nothing between the two, "a 세제곱 세제곱" for
  `(a^3)^3`; fixMisreads puts 의 between them. (L1320)
- SRE reads `\langle` and `\rangle` as "구부러진 대괄호 열고" and "닫고"; fixMisreads says
  꺾쇠괄호. (L1322)
- SRE picks 은/는 correctly after a digit or a letter, but after any symbol it
  says as a word (도, 팩토리얼) it repeats the particle it said last. (L1327-1330;
  2026-11-11)
- A span SRE says nothing for, such as `$\quad$`, comes back as an empty string
  in plain mode and as a bare `<speak><prosody>` envelope in SSML mode, so
  before saysNothing it failed --strict in the plain pass and passed silently
  in the SSML pass. (L1359-1362)
- Without throwOnError temml writes a parse error into its output instead of
  throwing, and SRE reads the message aloud. (L1439-1441)
- With fixMisreads run before joinTextWords, `\text{남는}` (which SRE says "남 는")
  came out "남 은": the 은/는 rule took the lone 는 for a particle. (L1471-1473)
- SRE reads the sign that opens a piece given to it alone as unary ("+1" is
  "플러스 1", "-1" "마이너스 1"), so a piece cut off after an operand has it turned
  back into 더하기 or 빼기. (L1531-1534)
- For a piece that starts with "=" SRE cannot see the word before it and says
  는, or 은 when 은 was the particle it said last, which gave "… 의 절댓값 는 5";
  renderSpan picks the particle from the 받침 of what was said before.
  (L1539-1541)
- Azure rejected SSML with a `<voice>` inside a `<voice>`, with an error that
  read "[voice] should not contain [voice]", so the second voice is written as
  sibling `<voice>` elements. (L1549-1551, 1600-1601)
- backend/job.py gives the last line of speak.js's stderr as the reason of
  `speech_stage_failed`, and that line used to be the `}` that closes Node's
  print-out of the error object. (L1658-1661)

#### `pipeline/speech/casual.js`

- SRE's clearspeak reads `x_1` as "x 아래첨자 1" and the group `x{1}` as "x 1",
  heard as one name ("엑스 일"); a simple subscript under a power is rewritten too
  (`x_{1}^{2}` -> `x{1}^{2}`, "x 1 제곱"); a{1}`is read "a 1 피트" (feet), so a_1`
  keeps 아래첨자. In mathspeak `x_1` is already "x 1", `x{1}` is "x 기준 1" and
  `a{1}'` is "a 1 프라임" (SRE 5.0.0-rc.4). (L22-27; 2026-12-20)
- In clearspeak SRE has already picked 과 or 와 by the 받침 of the word before 같지
  않다 ("x 는 0 과 같지 않다", "x 는 2 와 같지 않다"), so the rewrite takes 이 from 과 and 가
  from 와 without working the 받침 out again. mathspeak says "x 같지 않다 0", with
  neither (SRE 5.0.0-rc.4). (L89; 2026-12-20)
- In SRE's SSML (clearspeak) a single letter is wrapped in
  `<say-as interpret-as="character">`, and that opening tag contains a space,
  so the base of `\log_a` cannot be matched with `\S+`. The first 로그 rule
  (1b321d5, 2026-11-07) used `\S+` and did not match in the SSML pass; 047afc0
  (2026-11-10) added the `<say-as>` alternative. (L92-93)

#### `pipeline/speech/probe.js`

- `sre -c ko --opt` prints a column-aligned table, locale `|` modality `|`
  domain `|` style, in which a continuation row leaves its leading cells empty;
  the parser therefore carries the last locale, modality and domain forward.
  (L36-45)
- temml.renderToString returns one self-contained `<math>` element. The xml
  option only adds the xmlns attribute, and SRE's speech is the same with and
  without it (35 expressions, plain and SSML, SRE 5.0.0-rc.4). (L76;
  2026-12-20)
- For locale ko, SRE sets up mathspeak without an error when asked for the
  domain default or emacspeak, although `sre -c ko --opt` lists both, so 5 of
  the 9 (domain, style) rows the probe prints are mathspeak readings. (L172;
  2026-12-20)

#### `pipeline/azure_tts.py`

- Checked against the Azure Speech SDK 1.50.0 docs in 2026-07: key + region
  auth is still supported though the docs prefer endpoint auth;
  ko-KR-SunHiNeural and ko-KR-InJoonNeural are current and HD variants exist;
  `speak_ssml_async()` / `speak_text_async()` are the calls; success is
  ResultReason.SynthesizingAudioCompleted and failure details are on
  `.cancellation_details`. (L6-12; 2026-07)
- Also measured in the review of this change, with
  azure-cognitiveservices-speech 1.50.0 on Linux against a stand-in on
  localhost (not Azure): a file already at the output path is emptied when the
  synthesizer is built; a refused connection gives Canceled and a 0-byte file;
  an endpoint with a trailing slash is fine, but a path pasted after the host
  is requested as given (/sts/v1.0/issuetoken went out unchanged), which is
  what the cut in `make_config()` guards against. (L89; 2026-12-20)
- The Azure Speech SDK can report SynthesizingAudioCompleted when no audio
  arrived, and the file it leaves is then empty (0 bytes). When audio does
  arrive the WAV header it writes is 46 bytes, so the `size <= 44` check
  catches the empty file only. Measured with azure-cognitiveservices-speech
  1.50.0 on Linux against a stand-in for the service on localhost, not against
  Azure. (L89; 2026-12-20)

#### `pipeline/tts_full.py`

- The voice inside a .ssml file's `<voice>` tag is fixed when speak.js writes
  the file (speak.js --voice); `tts_full.py` --voice changes only the
  plain-text versions. (L12-13)

#### `pipeline/run.py`

- The loaded PaddleOCR-VL model holds several GB of memory and, left loaded,
  starves the node process (speak.js) that stage 3 starts;
  `scripts/inbox_eval.py` drops the model for the same reason. (L135-136)

#### `pipeline/meter.py`

- Azure returns no billable-character count per request, so it is computed from
  the text sent by Azure's published rule: every character counts (letters,
  punctuation, spaces, tabs, other white space, all SSML markup) except the
  `<speak>` and `<voice>` tags, and each Han ideograph counts as two while
  Hangul counts as one. (L30-33, 302, 307-316; 2026-11-26 (the date in
  `scripts/meter_prices.json`, which the comment points to))
- The CPU seconds on a stage record cover this process and only those child
  processes that have already finished; a child still running when the stage
  closes is not counted. (L146)

#### `pipeline/llm.py`

- OpenAI 500 responses often need a few seconds to clear, so the second and
  third attempt wait 10 s and 15 s. (L42-43)

#### `pipeline/dot_check.py`

- The LLM does not quote LaTeX from the page verbatim: it adds or drops `$` and
  spaces, doubles backslashes, or writes `\(..\)` where the page has `$..$`.
  Evidence is therefore compared after LaTeX delimiter pairs, white space, `$`
  and backslashes are taken out of both sides. (L62-65)
- Only the first 15000 characters of a page are sent to the model; worksheet
  pages are normally far shorter, and a number past the cut would not be
  checked. (L83)

#### `backend/modal_app.py`

- The Modal parameter names this file uses were checked against Modal Python
  SDK 1.6.2 in 2026-10; four of them replaced older names. (L34-37; 2026-10
  (stated in the comment))
- Modal imports this file on the deploying machine and inside the weights build
  step, where backend/ and pipeline/ are not in the image yet, so project,
  model and FastAPI imports have to stay inside the functions that use them.
  (L52-54)
- Modal rebuilds the `run_function` layer that bakes the OCR weights when its
  gpu= argument changes, so the build GPU is fixed at T4 independently of the
  worker's GPU. (L118-119)
- The image installs Node 22 from NodeSource because the nodejs package of the
  Debian release under `modal.Image.debian_slim` was too old for the stage-3
  packages. (L160)
- The CUDA build paddlepaddle-gpu 3.3.1 is installed from Paddle's own package
  index (https://www.paddlepaddle.org.cn/packages/stable/cu126/), the same
  version as the CPU pin in pyproject.toml. (L165-166)
- A middleware added before CORSMiddleware runs inside it, so the 500 it
  produces still carries the CORS headers; without that a browser reports a
  CORS failure instead of the error body. (L526-528)
- FunctionCall.get(timeout=0) raises the builtin TimeoutError while the call
  has no output yet, raises the call's outcome (FunctionTimeoutError,
  InternalFailure, RemoteError, OutputExpiredError or the function's own
  exception) once it has ended, and a GRPCError (modal's NotFoundError and
  others derive from it), modal's ConnectionError, ClientClosed or OSError when
  Modal cannot be reached. (L677-678, 708, 713-714)
- int() raises ValueError on a digit string longer than 4300 digits (Python's
  integer string conversion limit), which made GET `/audio/{id}/{n}` a 500
  instead of a 404 before the 4-digit cap. (L719-721)
- The formal-audio endpoint updates the job record by read-then-write, so two
  simultaneous requests for two problems can lose one 'formal' entry while its
  MP3 stays stored; the next request mends the record without a second Azure
  call. (L768-771, 787-789)

#### `backend/job.py`

- The web service never runs stage 1.5 (the repeating-decimal dot check): it
  needs an OpenAI key and the service has none. A repeating decimal whose dots
  the OCR dropped is therefore read as a terminating one. (L32-33)
- speak.js --both returns one exit status for the plain pass and the SSML pass:
  2 when --strict failed in either, with both files still written. Which pass
  failed is read from the SUMMARY lines (the SSML pass's start "(ssml) "): the
  plain pass failed if its lines show it, or if the SSML pass's show nothing
  wrong. The entry of 2026-10-19 still describes two node processes, each with
  its own exit status. (L107-109, 133-134, 177-179)
- Azure reports a passing request-rate limit (429) in the same words as a
  used-up quota. The one retry two seconds later gets past the first kind, so
  only a problem that fails twice counts as `quota_reached`, and after it the
  page's other problems are not sent. (L252-253)
- The MP3 bytes Azure returns can be joined by writing them back to back; the
  result is one MP3. Checked on the 126 MP3 files under experiments/: 60,080
  frames, all MPEG-2 Layer III at 48 kbit/s, 24 kHz, mono; no ID3v2 or ID3v1
  tag and no Xing, Info or VBRI frame; every file ends on a frame boundary; two
  files joined parse as 397 + 386 = 783 frames. Those files were written from
  `result.audio_data`. The service's files are written by the Speech SDK itself
  (AudioOutputConfig(filename=...)); the repository holds no MP3 made by the
  service and no joined audio.mp3, so neither was checked. (L274-275)

#### `backend/ocr_proc.py`

- A child stuck in the GPU driver can still be there 10 s after SIGKILL;
  OcrProcess then counts it as gone (alive() is False), so that the worker
  retires the container instead of sending it more jobs. (L48-49)

#### `backend/problems.py`

- PaddleOCR-VL saves its layout result as `<stem>`_res.json next to the
  markdown: the page's width and height in pixels and `parsing_res_list`, one
  entry per block with `block_label`, `block_bbox` [x0, y0, x1, y1] in pixels,
  `block_order` and `block_content`. backend/problems.py splits the page from
  this file. (L3-10)
- A problem number on a line of its own may be followed by a row of up to six
  marks before the problem's text starts on the next line ("4 ☀☀☀"): the marks
  are a textbook's difficulty stars. heldout/POSTFIX.md has the pass and the
  example, not what the marks are. (L58-59)
- A block at the top of a column, above the first problem that starts there, is
  the rest of the problem that began in the column before. That problem has no
  box of its own up there because what continues there may be a figure, or
  nothing the OCR kept. (L152-154)
- PaddleOCR-VL returns some text blocks with empty content; they are dropped so
  that their boxes do not stretch a problem's highlight. (L224)
- PaddleOCR-VL gives no `block_order` to figures, tables, captions and
  footnotes; such blocks are placed in a problem by their position on the page.
  (L231)
- PaddleOCR-VL writes a figure block's content as HTML markup
  (`<div><img ...>`); it is left out of the problem's text, while a table's
  HTML is kept for normalize.py to turn into cell text. (L305-308)
- For a camera photo PaddleOCR reports `doc_preprocessor_res.angle`, the
  degrees it turned the page counter-clockwise (0, 90, 180, 270; -1 when the
  orientation was not looked at), and its block boxes are on the turned page;
  problems.py turns them back onto the uploaded photo. The unwarping after the
  turn is not undone, so on a curled page a box can sit a little off.
  (L327-333)

#### `backend/limits.py`

- Pillow's own guard against a decompression bomb starts only at about 89
  megapixels; uploads are refused above 40 megapixels so that a crafted image
  never reaches the GPU worker. (L14-15)
- The worker saves an upload as upload`<ext>` and PaddleOCR picks its reader
  from that suffix, so the extension `limits.sniff_image` returns must be one
  PaddleOCR reads; HEIC and AVIF are not among them. (L18-19, 43)
- How Azure words an exhausted quota in the Speech SDK's error details is not
  documented and has never been observed in this project; only '429' / 'Too
  many requests' has been seen, so `quota_reached` is detected by a loose match
  on 429, 'too many requests' or 'quota'. (L68-72)

#### `scripts/direct_claude.py`

- A Claude call that fails after returning usage is billed, except a refusal
  before any output outside the categories bio, `frontier_llm` and
  `reasoning_extraction`, which returns token counts but is not billed
  (documentation read 2026-12-20). (L168; 2026-12-20)

#### `scripts/dot_eval.py`

- `eval/dot_cases_extra.json` is a second labelled suite for the dot-restore
  pass: 15 cases, 7 that expect dots and 8 that expect none, none marked known.
  (L19-20; 2026-11-25 (commit 9f35bd0, which last changed the lines; the
  comment has no date))

#### `scripts/inbox_eval.py`

- A page's OCR text and its speech are normally far shorter than 15,000
  characters, the most the judge is sent of each. (L61)
- Given a PDF path, PaddleOCR-VL's predict() yields one result per page, in
  page order; `inbox_eval` hands it the PDF itself instead of rendering the
  pages first. (L78)
- speak.js runs that ended with a nonzero exit code and an empty stderr were
  node being killed by the operating system under memory pressure; the same
  command is run once more. (L122-124)
- A judge finding whose `speech_quote` does not occur literally in the speech
  was almost always a hallucinated finding, which is why such findings are
  dropped. (L216-218, 225)
- With the PaddleOCR-VL model (several GB) still loaded in the Python process,
  the node process that runs speak.js was starved of memory, so the model is
  dropped first. (L345)
- `OMP_NUM_THREADS` limits Paddle's CPU threads only if it is set before paddle
  is imported; --gentle therefore sets it at the start of main(), before
  `ocr_pages()` imports paddle through `ocr_vl.auto_device()`. (L437)

#### `scripts/meter_report.py`

- The Modal estimate takes a worker container's life from the start of its
  model load (the start record's time minus `load_s`) to its stop record, so
  container boot before the model load is not in the estimate. (L217-219)

#### `scripts/meter_run.py`

- The Azure Speech SDK does not create the parent folder of the audio file it
  is told to write, so the caller has to create the folder first. (L176-177)

#### `scripts/modal_diagnostics.py`

- In the diagnostics app `backend/modal_app.py` is an imported module and not
  the app's own file, so it has to be added to each image by hand for
  `from backend.modal_app import ...` to work inside the container. (L16-17)
- The model-load, first-call and warm-call times of `warm_timing` (the T4 / L4
  table of 2026-10-19) are clocked inside the worker around OcrProcess.start
  and OcrProcess.run, not at the client. (L111-112)

#### `scripts/photo_eval.py`

- Before upload the app shrinks a photo to 2400 px on its long side and saves
  it as JPEG at quality 90 (its src/lib/image.ts); `photo_eval` copies those
  two values by hand. (L45; 2026-11-25 (commit c937ea2, which last changed the
  line; the comment has no date))
- PaddleOCR-VL loads the orientation classifier and the unwarping model only
  when the pipeline is built, and each predict() call can switch them off; the
  four configs (off, orient, unwarp, both) are therefore read by one loaded
  pipeline, with one layout model and one recognizer. (L55-57; 2026-11-21
  (commit 76732f5, which added the lines; the comment has no date))
- The fixtures are small screenshots and a phone photo of the same problem has
  far more pixels, so --synth enlarges each fixture to at least 1600 px on its
  long side. (L141; 2026-11-21 (commit 76732f5, which added the line; the
  comment has no date))

#### `scripts/question_audio.py`

- PaddleOCR-VL sometimes writes a run of emoji into a page header that is not
  on the page; one page had 📊 seventy times and gave more than ten minutes of
  audio. (L37-38)
- fixtures/page.png is an English page ("A Short Note on Integrals": two
  paragraphs around one formula), not a question, which is why
  `question_audio.py` makes no wav for a markdown file whose name starts with
  "page". README and the 2026-11-26 entry say only that its formula does not
  parse. (L80; 2026-12-20)
- The same question number can occur more than once in the OCR text of one
  page, for example in the columns of an answer key; without a suffix the later
  wav would overwrite the earlier one. (L98-99)

#### `scripts/smoke_test.py`

- Because the smoke test polls every 0.5 s plus the round trip, a stage whose
  output appears just before the job finishes may never be seen before 'done',
  which is why only the OCR text is required to arrive early. (L99)

#### `scripts/tts_eval.py`

- A run of four or more single lowercase letters in the speech is taken for
  text that was spelled out by mistake; capitals are left out of the detector
  because SRE reads the vertices of a figure as spaced capitals. (L47-48)

## 2026-12-20 — One OCR block may write 1,024 tokens: the largest real problem is 490, the block that looped ran to the 4,096 default

**Question.** `kice_2025_1_high_math_p01` took 366 s: 138 s of OCR and 216 s of
Azure. What limit stops a block that repeats itself without cutting a real one?

**What I did.** Read PaddleX 3.8.0 for what the native backend passes to
`generate`, and counted, with the model's own tokenizer, every paragraph and
every whole problem of the 84 saved job answers
(`heldout/tools/block_tokens.py`).

**What happened.**
- The native backend ignores `repetition_penalty` and honors `max_new_tokens`;
  its default is 4,096.
- The largest paragraph is 209 tokens (an 822-character table). The
  2,142-character table is 76 tokens: the model writes one tag per cell and
  PaddleX adds the HTML afterwards. The largest whole problem is 490 tokens.
  The problem that looped is 4,097.

**Result.** Counted on saved output, not measured on a GPU. `pipeline/ocr_vl.py`
passes `max_new_tokens=1024`, twice the largest problem. An estimate for the
page: its neighbours with 10 problems take about 31 s of OCR, so the loop cost
about 107 s for 4,097 tokens, 26 ms a token; 1,024 tokens would be about 27 s
and the page's OCR about 58 s instead of 138 s.

**Changed as a result.** `pipeline/ocr_vl.py` (`MAX_NEW_TOKENS`),
`heldout/tools/block_tokens.py`, tests in `tests/test_pipeline_tools.py`.

**Still open.**
- The page's OCR time with the cap, on the T4.
- If the estimate holds, the cap alone leaves the page over 60 s. 512 tokens
  would halve the loop again but sits right on the largest problem (490).
- The cap bounds the OCR's time only. A quarter of the loop is still about
  3,900 characters of speech for Azure to read: the next entry.

## 2026-12-20 — The loop is read once: the looped page's billable characters go from 60,944 to 7,860

**Question.** With the token cap, does the page that took 366 s come under a
minute?

**What I did.** Took the page's saved answer
(`heldout/results/paddle380_6e8045b/pipeline/kice_2025_1_high_math_p01.json`)
through stages 2 and 3 on this machine, before and after a change to
`pipeline/normalize.py`, and ran the same change over every text in the
repository.

**What happened.**
- The loop is two lines, `{x=−2}` and `{y=−1}`, written 289 times in problem 8:
  15,735 characters of speech and 53,861 of the page's 60,944 billable
  characters. Azure spent 216 s on them.
- PaddleX has a guard (`truncate_repetitive_content`), but it drops a repeated
  line only when one line makes up 80% of a block. Two lines taking turns pass.
- A cap of 1,024 tokens leaves about a quarter of the loop, which is still
  some 3,900 characters to read aloud.
- `normalize_math` now starts by keeping one round of lines that come round
  again: a unit of up to 8 lines, repeated 5 times or more over 10 lines or
  more, blank lines not counted, with a last round the cap cut short. Problem 8
  goes to 156 characters of speech and 777 billable; the page to 7,860. The
  other nine problems' speech and SSML are byte-identical.
- Of 753 texts (the OCR text and every problem of the four held-out runs, the
  golden cases, the markdown files) only that page changes.

**Result.** Measured for stages 2 and 3 on saved output. Not measured: the
page's time on the deployment with the cap and this.

**Changed as a result.** `pipeline/normalize.py` (`_read_a_loop_once`), tests
in `tests/test_normalize.py`, one of which fails if any other saved page is cut.

**Still open.** The page on the deployment. Ten identical lines in a row that a
page really prints would be read once.

## 2026-12-20 — Stage 3 in one node process per reading: an exam page's speech goes from 4.9 s to 0.9 s on two cores, readings byte-identical

**Question.** A page of problems started two node processes per problem. Does
one per reading give the same readings, and how much faster?

**What I did.** `backend/job.py` gives speak.js every problem of the page in
one run per reading (casual, formal) and reads each problem's status and
SUMMARY lines from its own section of the output. If the shared run crashes or
times out, each problem gets a process of its own, as before. Replayed the 21
saved pages of `heldout/results/paddle380_3b3f6f4/pipeline/` through stage 3
with the code before and after, pinned to two cores (`taskset -c 0,1`), twice
each, and compared a digest of every reading's text, SSML, strict status and
summary.

**What happened.** 282 readings; the digests before and after are the same
file. Stage 3, best of two runs:

| | before | after |
|---|---|---|
| exam pages (9+ problems), median | 4.94 s | 0.93 s |
| exam pages, worst | 5.51 s | 1.12 s |
| all 21 pages together | 69.1 s | 16.7 s |

Pages with one problem do not change. The machine was busy during the runs, so
the times are upper bounds.

**Result.** Measured on this machine, not on the worker. The saved run's speech
stage was 1.6 s on the median exam page (the worker has more cores), so the
gain there will be smaller than 4 s.

**Changed as a result.** `backend/job.py` (`_speech_many`), tests in
`tests/test_speech_job.py` and `tests/test_problems.py`.

**Still open.** The speech stage on the deployment.

## 2026-12-21 — The five changes on the worker: the median exam page is done at 38.7 s instead of 47.9 s and the page that looped at 62.9 s instead of 373 s; OCR is 78 to 86% of an exam page that does not loop, and none of the five shortens that

**Question.** What do the token cap, the loop read once, one node process per
reading, audio offered per problem and 12 Azure calls at once do to the timing
run's figures, each on its own?

**What I did.** Deployed the metering app from a1cf152, which is those five on
the code the first timing run measured (4a69300), and ran that run's commands
with `--save heldout/timing/c_stack_a1cf152.json`: one job that is not
recorded, the 21 pages on one worker (05:38 to 05:51 UTC), five exam pages a
second time (to 05:54), then the same five each on a new worker after 480 s
without a job (06:02 to 06:40). It is one pass for the five together, so each
change is read from the figure that only it can move: the looped page's OCR
seconds (the cap), that page's characters (the loop read once), the speech
stage (one process per reading), the audio stage against the sum of its calls'
seconds (12 at once) and the first audio against done (audio per problem).
Where a job's seconds go on the server is from the app's `[trace]` lines, for
both runs (`modal app logs <app id> --search "[trace]"`).

**What happened.** Nothing went wrong: 31 jobs done with audio for every
problem, no failed poll or download, and none of the 239 Azure calls on
recorded jobs failed or was retried. Seconds, the first run's in brackets
(`python scripts/page_timing.py --show heldout/timing/c_stack_a1cf152.json
--against heldout/timing/main_6924075.json`):

| warm, 21 pages | 9+ problems (12 pages): median | worst | all 21 pages: median | worst |
|---|---|---|---|---|
| first audio | 38.3 (48.3) | 61.4 (373.7) | 33.8 (44.2) | 61.4 (373.7) |
| done | 38.7 (47.9) | 62.9 (373.4) | 34.0 (43.5) | 62.9 (373.4) |
| ocr | 31.4 (32.6) | 55.1 (146.8) | 29.3 (30.3) | 55.1 (146.8) |
| speech | 0.8 (1.8) | 1.0 (2.4) | 0.8 (1.6) | 1.0 (2.4) |
| tts | 1.7 (9.4) | 3.7 (218.7) | 1.7 (8.5) | 6.9 (218.7) |
| everything else | 3.9 (3.7) | 5.4 (6.0) | 3.5 (3.5) | 5.4 (6.0) |
| upload answered | 1.5 (0.8) | 2.1 (1.4) | 1.5 (0.8) | 2.1 (1.4) |
| waiting to start | 2.0 (2.1) | 2.6 (2.3) | 2.0 (2.1) | 2.8 (2.4) |

| cold, 5 exam pages | median | worst |
|---|---|---|
| first audio | 65.3 (65.5) | 91.3 (99.6) |
| done | 66.5 (65.0) | 94.2 (99.0) |
| ocr | 32.1 (33.0) | 45.4 (46.0) |
| speech | 0.9 (1.7) | 1.2 (2.6) |
| tts | 2.0 (4.5) | 3.1 (9.1) |
| everything else | 31.5 (29.4) | 44.5 (41.4) |
| upload answered | 3.9 (4.1) | 6.7 (7.4) |
| waiting to start | 33.2 (28.9) | 36.7 (36.2) |

In each pass one job's end was seen by a poll more than 2 s after the poll
before it (2.23 and 2.18 s). The command leaves such a job out of first audio,
done and everything else, in both runs' columns, and exits with status 1.

- The readings. Against the first run: the same OCR text on 20 of the 21
  pages, the same SSML on 140 of 141 problems, the same labels and boxes on
  all 21, and the same billable characters page for page on those 20. The
  page that differs is the one that looped, and the problem is its problem 8.
  The five pages timed three times read the same each time.
- Two speeds of Azure again. The first run's warm pass had Azure at half
  speed (entry of that run), so its warm column flatters every change to the
  audio stage. Its second timings, 8 to 20 minutes later, had the faster
  speed. This run's calls of 60 s of audio or less took 0.051 to 0.054 s per
  second of audio with about ten in flight, against 0.043 s with three in
  flight in those second timings and 0.089 s in the slow pass, so this run
  had the faster speed or close to it. Page by page on the exam pages, this
  run minus the first:

  | | warm pass, the 11 pages that did not loop | second timings, 5 pages |
  |---|---|---|
  | done | -9.0 (-10.6 to -7.1) | -3.7 (-4.6 to -2.6) |
  | first audio | -9.9 (-11.3 to -7.8) | -3.9 (-5.8 to -3.3) |
  | ocr | -1.1 (-2.2 to +0.6) | -0.7 (-1.4 to -0.3) |
  | speech | -0.9 (-1.6 to -0.6) | -0.9 (-1.0 to -0.8) |
  | tts | -7.7 (-12.5 to -5.5) | -2.2 (-2.7 to -1.8) |
  | everything else | +0.1 (-0.4 to +1.8) | +0.6 (-0.3 to +0.9) |

  Every page was lower on done, first audio, speech and tts in both columns
  (done, first audio and everything else are from 10 of the 11 pages).
- The cap. The looped page's OCR took 55.1 s, not 146.8 s: 3,072 fewer
  tokens were 91.7 s, 0.030 s a token, so the block that loops is still about
  30 s of that page's 55 s. No other page's OCR text changed.
- The loop read once. That page sent 7,983 billable characters instead of
  61,067 and got 301 s of audio back instead of 3,687 s; its audio stage took
  3.7 s instead of 218.7 s.
- One process per reading. The speech stage is 0.9 s shorter on every exam
  page, in all three passes (cold: -0.8, -1.4 to -0.5), and uses 2.3 to 4.0
  CPU seconds a page instead of 16.8 to 29.4. On the nine pages with 1 to 5
  problems it did not move (0.66 and 0.60 s, page by page 0.0). Two timings
  of a page put the stage 0.1 s apart, so 0.9 s is a measured change; it is a
  fifth of the 4 s seen on two cores (entry above), as that entry expected.
- 12 Azure calls at once. On the exam pages that did not loop the audio stage
  took 1.5 to 2.0 s in both timings: the stage's seconds are now the sum of
  its calls' seconds divided by 7.3 to 9.1 (2.5 to 2.9 before), which is the
  page's slowest call. A call took a median 1.44 and 1.36 s with 9 to 11 in
  flight, against 1.10 s with three in flight at Azure's faster speed. The
  most calls that ended inside any 60 s was 21, as in the first run: pages
  were sent one at a time. On the nine pages with 1 to 5 problems the stage
  went from 6.2 to 1.5 s, and eight of them have at most three problems,
  whose calls all ran at once before as well: that fall is Azure's speed in
  the two hours, not this change.
- Audio per problem. On the warm exam pages that did not loop the first
  problem's MP3 was in hand 0.4 to 0.9 s before the job was done, against
  0.3 s after it in the first run: 0.7 to 1.2 s sooner, set against done. In
  the second timings 1.2 s sooner at the median, with one page of the five
  0.3 s later; on four cold pages 1.2 to 3.8 s sooner. On six of the nine
  short pages it came after done, as before. So a client that plays from
  `audio_so_far` starts about 1 s sooner on a page of 9 or more problems and
  no sooner on a page of one or two. The timing command is the only such
  client; the app is not in this repository.
- Done is not moved by audio per problem. Between the last Azure call and the
  worker's own "done" there are 1.5 s in both runs, most of it 10 or 11 MP3s
  stored one after another: 1.3 s before `run_job` is back and 0.2 s after it
  now, 0.1 s and 1.4 s in the first run. The worker writes the job's record
  14 to 16 times a job instead of 5.
- The upload was answered 0.7 s later on every warm page (0 of 21 lower),
  and that is not the changes. The web container's own calls to Modal were
  slower in this run's warm pass: reading a job's record for a poll took
  0.102 s (1,794 polls) against 0.041 s in the first run (3,505 polls), and
  0.039 s in this run's cold pass, on other web containers and the same code.
  The worker had the job 1.3 s after the upload arrived in both runs, so no
  page was done later for it. It is the likely reason the six short pages
  had their first audio 0.6 to 1.9 s after done, against 0.3 to 0.8 s in the
  first run: the code that serves a page's MP3 did not change.
- OCR was 1.1 s lower on the median exam page that did not loop and lower on
  10 of 11. Two timings of a page were up to 1.3 s apart in the first run and
  1.1 s in this one, so the cap is not shown to have changed it.
- Where an exam page's 37.8 s on the server go now (median of the 11, upload
  received to worker done): 1.3 s until the worker has the job, OCR 31.4 s,
  speech 0.9 s, Azure 1.7 s, storing the MP3s 1.5 s, the rest 1.0 s. The
  pages were done in 32.7 to 46.4 s (41.5 to 58.1 s), OCR 78 to 86% of that.
- Cold. No change is shown. The worker had the job 28.9 s after it was
  started (21.2 to 29.3 s), against 22.8 s (21.2 to 31.2 s), and its own
  record of loading the model is 17.3 to 22.2 s of that (16.7 to 22.1 s).
  Done was 20 to 48 s later than the same page warm (19 to 41 s). The first
  OCR on a new worker took 8 and 9 s longer than the same page warm on two
  of the five pages (8.5 and 3.9 s in the first run).
- Cost (`heldout/timing/c_stack_a1cf152_cost.md`): a warm page is $0.0794
  with cold start and idle time ($0.1216), the median page $0.0870 with
  active time only ($0.0916), a cold page $0.1367 ($0.1391). The difference
  is the page that looped: 53,084 fewer characters ($0.80) and a worker busy
  for 695 s on the 21 pages instead of 1,160 s. Azure is 89% of the warm
  pass, as before.
- The run: 164,168 Azure characters ($2.46) and $0.419 billed by Modal for
  the app's two hours (the report's seconds make it $0.387); $2.88.

**Result.** Measured once. Against the aim (median exam page done under 20 s,
first problem playable under 15 s, no page over 60 s): 38.7 s, 38.3 s, and one
page at 62.9 s. Cold start not better, cost per page lower.

- The cap and the loop read once are the whole of the fall from 373 s to
  62.9 s on the page that looped. It is still over 60 s because the capped
  block loops for 30 s.
- 12 calls at once takes 2.2 s off an exam page when Azure is fast and 5 to
  12 s when it is slow, with no failed call in 239.
- One process per reading takes 0.9 s off an exam page.
- Audio per problem moves nothing until a client plays from `audio_so_far`,
  and then about 1 s on the first audio of a page with 9 or more problems.
- What is left is OCR: 31 s of the 38 s. The other 6.4 s on the server are
  1.3 s until the worker has the job, 0.9 s speech, 1.7 s Azure, 1.5 s
  storing MP3s and 1.0 s of the rest.

**Changed as a result.** New: `heldout/timing/c_stack_a1cf152.json`,
`heldout/timing/c_stack_a1cf152_cost.md`. No code.

**Still open.**
- The judge has not read these readings, and its saved 120 of 140
  (`heldout/results/paddle380_3b3f6f4/`) is for 3b3f6f4. The OCR text is the
  same on all 21 pages, and main 6924075 words 23 of the 141 readings
  differently from the ones that were graded: the judge had 9 of those as
  correct, 4 wrong, 4 ambiguous, 2 extra and 1 missing (the looped problem),
  and 3 carry no number it graded. This run reads as main does, bar the
  looped problem, so the count is open for both.
- Storing a page's MP3s at the same time instead of one after another: up to
  1.3 s off done on an exam page. Not tried.
- A lower cap. The largest real block is 209 tokens and the largest whole
  problem 490 (entry of the cap). At 768 the looped page would be about 8 s
  shorter (about 55 s), at 512 about 15 s (about 48 s). Not tried.
- 12 calls at once when several pages arrive together: one page at a time
  never put more than 21 calls inside 60 s, and the Azure tier is still not
  known.

## 2026-12-21 — Audio per problem is taken out again: about 1 s on the first audio of a long page, nothing on done

**Question.** Does offering each problem's audio as soon as it is made
(5dda70e) earn its place?

**What happened.** From the run above. On a page of 9 or more problems the
first MP3 was in hand 0.7 to 1.2 s sooner than before, set against done (1.2
to 3.8 s on four cold pages), and no sooner on a page of one or two. Done did
not move. With 12 calls at once the audio stage of such a page is 1.5 to
2.0 s, which is all there is to win, and no client plays from `audio_so_far`:
the app is not in this repository.

**Result.** It does not clearly help.

**Changed as a result.** 5dda70e is reverted. `audio_so_far` is out of the
API and of `docs/API.md`, the worker stores a page's MP3s after `run_job` is
back, as before, and `scripts/page_timing.py` takes the first audio from the
finished job. The code was not timed again without it: from the run above,
done stays where it was and the first audio comes about 0.3 s after done
instead of 0.4 to 0.9 s before it.

**Still open.** It would win more if the audio stage grew again: fewer calls
at once, or pages far longer than these.

## 2026-12-21 — Three OCR routes on the same 21 pages: PaddleOCR-VL behind a vLLM server reads an exam page in 1.3 to 1.6 s against 31 s, takes 100 to 183 s to load against 16 to 23 s, and words 23 to 32 of the 141 problems differently

**Question.** What does each way of reading a page's blocks do to the page's
time, its cold start, its cost and its readings, on the same pages
(`experiments/ocr_routes/`)?

**What I did.** Deployed the experiment's own app from 71c7bdd with its three
GPU routes, read one page on one route, then the 21 pages on all three at
once, from a laptop:

```bash
MATHTTS_OCR_ROUTES=native-t4,vllm-l4,vllm-a10 modal deploy experiments/ocr_routes/app.py
python -m experiments.ocr_routes.run --run heldout3 --routes vllm-l4 --limit 1 --pass warm
python -m experiments.ocr_routes.run --run heldout3 --routes native-t4,vllm-l4,vllm-a10 \
    --at-once 3 --cold-like heldout/timing/main_6924075.json
python -m experiments.ocr_routes.table --run heldout3 --routes native-t4,vllm-l4,vllm-a10 \
    --baseline heldout/timing/c_stack_a1cf152.json \
    --baseline-answers work/metering/heldout3/c_stack_a1cf152/warm/jobs
```

The routes make no audio. `native-t4` is the production reader inside the
experiment's harness. The two hosted routes (`haiku-cpu`, `luna-cpu`) were not
deployed: their keys are not on Modal. The judge was not run.

**What happened.** Every route read all 21 pages and none failed.

| route | OCR s, median exam page | worst page | done s (est.), median exam page | worst page | load s, each start | $ per page, warm |
|---|---|---|---|---|---|---|
| native-t4 | 31.3 | 53.1 | 38.0 | 59.8 | 16.4, 20.7, 22.8 | $0.0766 |
| vllm-l4 | 1.6 | 5.6 | 8.3 | 12.5 | 152.9, 159.9, 182.9 | $0.0713 |
| vllm-a10 | 1.3 | 3.6 | 7.7 | 10.0 | 99.6 | $0.0712 |

- "done s (est.)" is not measured: it is the route's OCR and speech seconds
  plus what the timing run of the five changes (entry above) spends on the
  rest of such a page and on Azure. For `native-t4` that reckoning gives
  38.0 s where that run measured 38.7 s, and 59.8 s for the page that looped
  where it measured 62.9 s.
- Warm, OCR and speech together on the worker: 32.3 s on the median exam page
  natively, 2.5 s on the L4 (worst page 6.7 s), 1.9 s on the A10 (4.2 s).
  The 21 pages took 615, 59 and 44 worker seconds.
- The page that loops natively does not loop behind vLLM: its OCR took 1.4 s
  on the L4 and 1.2 s on the A10, and its problem 8 was read in full.
- Load. A new vLLM container was 100 to 183 s from its start to its first
  page read: 28 s for the models PaddleX loads itself, then the server, ready
  92 s after the start on the A10 and 141 to 170 s on the L4, then a first
  call of 7 to 12 s. Inside the server's start on the L4, about 92 s pass
  before the engine starts to initialise; the weights (1.82 GiB) load in 7 s;
  the encoder cache is profiled for 16 s; `torch.compile` takes 25 s, and its
  result is not kept between starts. vLLM 0.19.0.
- The cold pages mostly were not cold. The driver waited 55 s after a
  route's last page, the idle window is 30 s, and a container was still up
  and took the page: all five times on the A10, four of five on the L4,
  three of five on the T4. That leaves one cold page for `vllm-l4` (167.1 s
  for a page that takes 2.9 s warm) and two for `native-t4` (33 s more than
  warm). The table counts only pages that started a container.
- Cost. $ per page is the route's hardware seconds at list prices plus Azure
  at the characters of the SSML it produced. Azure is nine tenths of it
  natively and nearly all of it on the vLLM routes, which is why the three
  rows are within half a cent. A cold start adds $0.0205 natively and
  $0.0626 on the L4 by the table's reckoning (load seconds plus the 90 s a
  production worker idles).
  Modal billed $0.684 for the app: in the run's main hour L4 $0.158, T4
  $0.180, A10G $0.148, memory $0.089, CPU $0.024.
- The readings, native. `native-t4` gave the OCR text, SSML, labels and
  boxes of the timing run above on all 141 problems: the native reader
  repeats itself exactly and the harness changes nothing.
- The readings, vLLM. Against `native-t4`, `vllm-l4` has the same SSML on
  118 of the 141 problems and `vllm-a10` on 109; on no page is the OCR text
  the same. The two vLLM runs have the same SSML on 123 of 141, so the route
  does not repeat itself either. PaddleX sends `temperature: 0`, so that is
  not sampling. The one-page trial on the L4 matched `native-t4` on all 11
  problems of its page, the full run on 10.
- The split and the boxes. The labels are the same on every page but one:
  on `vllm-a10`, `kice_2026_2_middle_math_p01` came back as 10 problems, not
  11. The text of problem 1 was not read, and "2 22", from its factor tree,
  stands in front of problem 2. One box differs by 0.0005 of the page's
  height on both vLLM routes (`textbook_202237_p12`, problem 2-1).
- Some differences change the problem, in both directions. Both vLLM runs
  lack the data list and the four answer choices of
  `kice_2025_2_middle_math_p02` problem 20, which the native reader has.
  Both read problem 8 of the looped page in full, which the native reader
  does not. `kice_2024_2_middle_math_p02` problem 12 has a clause the native
  text lacks ("의 해를 구하기 위하여"). The rest is spacing, `$\overline{GH}$`
  for GH, and tables and trees laid out differently.

**Result.** Measured once, warm, without audio; the page times are estimates.
Read against the aim, a vLLM route would put the median exam page at about
8 s and the worst page at 10 to 13 s. It does not meet "cold start no worse":
100 to 183 s of loading against 16 to 23 s. Whether it meets 120 of 140 is
not known, and the readings differ enough that it cannot be assumed.

**Changed as a result.** `experiments/ocr_routes/run.py` waits until Modal
reports no container before a cold page (aeb8622). The table's note on the
Azure line no longer says the baseline sent 3 problems at once: with the
timing run above as the baseline it is 12.

**Still open.**
- The cold pages again, with the new wait.
- The two hosted routes.
- The judge, for each route worth choosing. `native-t4` reads as the timing
  run above does, so one grading covers both.
- A page's time on a vLLM route measured end to end, with audio.
- The vLLM load: what the 92 s before the engine starts are, and whether the
  compiled code and a snapshot of the loaded server can be kept between
  starts.
- Why two vLLM runs differ on 18 problems at temperature 0, and whether
  sending a page's blocks one at a time removes it.
- The CPU price (Known limits in the README) is not settled by this run: the
  bill's hour holds three routes' loading and idle time as well as their
  pages.

## 2026-12-21 — The three OCR routes, cold and graded: a cold start adds 98 s on the A10 and 175 s on the L4 against 25 s, and the judge has 130 of 140 natively, 129 on the L4 and 123 of the 133 it reached on the A10

**Question.** The two things the first run of the routes (entry above) left
open: what a cold start adds when the page really starts a container, and
how many of the 140 problems the judge marks correct on each route.

**What I did.** Nothing was deployed again: the app is the one from 71c7bdd.
With the driver of aeb8622, which asks Modal before each cold page, read the
five cold pages again on the three routes. Then ran the judge
(`claude-fable-5-2`, its default) on each route's 21 warm readings, with the
saved haiku and opus readings beside them as in every judge run:

```bash
python -m experiments.ocr_routes.run --run heldout3 --routes native-t4,vllm-l4,vllm-a10 \
    --pass cold --at-once 3 --cold-like heldout/timing/main_6924075.json
route=native-t4; python scripts/grade_readings.py grade --run heldout3 --limit 21 \
    --grading judge-$route --pipeline-route $route \
    && python scripts/grade_readings.py report --run heldout3 --grading judge-$route
python -m experiments.ocr_routes.table --run heldout3 --routes native-t4,vllm-l4,vllm-a10 \
    --baseline heldout/timing/c_stack_a1cf152.json \
    --baseline-answers work/metering/heldout3/c_stack_a1cf152/warm/jobs
```

**What happened.** The table, with the warm columns of the entry above:

| route | OCR s, median exam page | done s (est.), median exam page | done s (est.), worst page | cold start adds s (load) | $ per page, warm | cold start adds $ | correct | haiku in the same judge run |
|---|---|---|---|---|---|---|---|---|
| native-t4 | 31.3 | 38.0 | 59.8 | 25.1 (17.6) | $0.0766 | $0.0203 | 130 of 140 | 115 |
| vllm-l4 | 1.6 | 8.3 | 12.5 | 175.2 (154.9) | $0.0713 | $0.0624 | 129 of 140 | 118 |
| vllm-a10 | 1.3 | 7.7 | 10.0 | 98.0 (93.6) | $0.0712 | $0.0584 | 123 of 133, 18 pages | 115 of 133 |

Cold starts:

- All 15 cold pages started a container this time: five containers per
  route, none of them one that had read a warm page. None failed.
- What a cold start adds to a page (the same page cold minus warm, median of
  five, range): 25.1 s natively (19.9 to 29.1), 175.2 s on the L4 (154.1 to
  187.2), 98.0 s on the A10 (96.4 to 99.4). The load inside it: 17.6 s
  (16.0 to 19.0), 154.9 s (149.3 to 172.9), 93.6 s (92.6 to 95.6). The rest
  is Modal starting the container, 3 to 12 s, and once 38 s on the L4.
- So a cold exam page would be done about 63 s after upload natively (the
  timing run of the five changes measured 66.5 s), about 106 s on the A10
  and about 184 s on the L4. These add the table's estimate to what the
  cold start adds; no audio was made.
- Natively the load is the models (10.9 to 12.8 s) and a first call (5.1 to
  6.3 s). On a vLLM route it is the server, healthy 85 to 88 s after the
  start on the A10 and 138 to 159 s on the L4, and a first call of 7.2 to
  7.9 s and 11.2 to 13.7 s.
- The server's own log says where its start goes (`modal app logs`: two
  starts on the A10, three on the L4). None of it is download, and the
  weights load in 0.6 to 1.4 s. On the A10 and on the L4: Python imports
  until the server's first line 19 and 42 s; reading the config and building
  the model 9 and 16 s; starting the engine's process 16 and 22 to 25 s; the
  model onto the GPU 8 and 14 s; the engine's set-up 29 to 30 and 49 to 54 s
  (in it, profiling the encoder cache 9 and 16 s, `torch.compile` 14 and 24
  to 27 s, capturing CUDA graphs 2 and 4 to 5 s); the API's warm-up 3 and
  6 s. Every step is about 1.7 times slower on the machine that carries the
  L4, the imports included, which never touch the GPU. The routes reserve no
  CPU.
- A cold start's cost, by the table's reckoning (load seconds plus the 90 s
  a production worker idles): $0.020 natively, $0.058 on the A10, $0.062 on
  the L4.
- One cold page was read differently from its warm read on the same route:
  `kice_2024_2_middle_math_p01` on the L4 gave SSML of 7,692 billable
  characters cold, as the native reader and the A10 do, and 7,508 warm. The
  other 14 cold pages have their warm page's count.

The judge:

| readings | pipeline correct | haiku | opus |
|---|---|---|---|
| saved run for 3b3f6f4 | 120 of 140 | 120 | 134 |
| native-t4 | 130 of 140 | 115 | 130 |
| vllm-l4 | 129 of 140 | 118 | 131 |
| vllm-a10 | 123 of 133 | 115 of 133 | 126 of 133 |
| on the 133 problems every run graded: saved, native-t4, vllm-l4, vllm-a10 | 115, 124, 123, 123 | 115, 110, 113, 115 | 128, 124, 125, 126 |

- The A10 run stopped three pages short. The judge's API key reached the
  usage limit set for its organisation, and the calls for
  `textbook_202237_p18`, `p19` and `p20` (7 problems) were refused. The L4's
  readings of `p19` and `p20` have the same words and were judged 5 correct
  and 1 ambiguous; the A10's are not graded. With all 7 counted against it
  the A10 has 123 of 140.
- How far the judge repeats itself. The haiku and opus readings are the same
  bytes in every run. Between two of the four runs its verdict differs on 6
  to 11 of the haiku readings and on 1 to 6 of the opus readings. On pipeline
  readings with the same words on two routes it differs on 1 of 113
  (native-t4 and vllm-l4), 3 of 111 (native-t4 and vllm-a10) and 2 of 120
  (the two vLLM routes). The haiku count moved by 5 between runs on the same
  133 problems (110 to 115), and on those the three routes have 124, 123
  and 123: the judge does not tell them apart.
- It also misses errors. Problem 20 of `kice_2026_2_high_math_p02` reads
  축구 as '夸子' on all three routes, with the same words, and one run of
  the three marked it wrong. The counts are upper bounds.
- Why native-t4 has 130 where the saved run has 120. It reads as the timing
  run of the five changes does, and that run as main does bar the looped
  problem, which is not correct either way (entries above). So this is the
  count for main and for the changes alike. The OCR text is the saved run's
  on 20 of the 21 pages; the looped page's is shorter, by the cap. Matched
  by the judge's problem numbers, 112 readings have the words that were
  graded for 3b3f6f4, 20 have other words and 8 could not be matched. The
  20 are the ones the entry of the timing run counted: the
  judge had 9 of them correct and 11 not. The verdict differs on 9 of the
  20, every one from not correct to correct: 9 of the 11 are now correct
  and none that was correct is lost. It also differs on 3 of the 112, which
  cancel out, and on 1 of the 8, to correct. The 9 are on pages whose OCR
  text has not changed, so they are main's own changes since 3b3f6f4. In the
  same run the judge marked fewer of the unchanged haiku and opus readings
  correct than in the saved run (115 and 130 against 120 and 134), so it was
  not more lenient this time.
- Where a vLLM route and the native reader really differ, by words and by
  verdict. Both vLLM routes lose two problems the native reader has right:
  `kice_2025_2_middle_math_p02` problem 20, whose data list and four choices
  are not read, and `textbook_202237_p16` problem 5, where 'O X 퀴즈' is read
  as '쿼쿼를 푸시오'. Both gain one: problem 8 of the page that loops, read
  in full. `kice_2024_2_middle_math_p02` problem 12 is correct on neither:
  natively a phrase is missing, behind vLLM the brace closes after the first
  equation. On the A10 alone problem 1 of `kice_2026_2_middle_math_p01` is
  not read at all; the other two routes read its choices garbled, so it is
  correct on none. No other difference in wording moved a verdict: 15 of the
  19 readings whose words differ between native-t4 and vllm-l4 have the same
  verdict on both, and 12 of the 16 between native-t4 and vllm-a10.
- Not correct natively (10): `kice_2024_2_middle_math_p01` 11 (extra),
  `kice_2024_2_middle_math_p02` 12 (missing), `kice_2025_1_high_math_p01` 8
  (missing, the looped problem), `kice_2025_1_high_math_p02` 18 (ambiguous),
  `kice_2025_2_middle_math_p01` 6 and 8 (wrong), `kice_2026_1_middle_math_p01`
  8 (missing), `kice_2026_2_middle_math_p01` 1 (wrong), `textbook_202237_p14`
  2 (missing), `textbook_202237_p20` 2 (ambiguous). Each route's list, with
  the judge's notes, is in `flags.csv`.

Cost. The judge: $2.66, $2.64 and $2.36, $7.66 in all. The cold pages:
Modal billed $0.71 for their hour ($0.25 for the A10, $0.25 for the L4,
$0.09 for the T4, $0.10 for memory and $0.03 for CPU), which is $0.048 a
cold page, 30 s of idling each included. The estimate put to the user
beforehand was $0.50. With the warm pages before ($0.68), the three GPU
routes have cost $1.40.

**Result.**

- The count the aim asks for, 120 of 140 with the same judge, is met on all
  three routes: 130, 129, and no fewer than 123 on the A10. The judge cannot
  rank them. Reading the differences one at a time, a vLLM route is two
  problems worse and one better than the native reader on these pages.
- "Cold start no worse than the baseline" is not met by a vLLM route as it
  is built: 98 s or 175 s added against 25 s, and three times the dollars. A
  page that finds a warm container is done in about 8 s instead of 38 s; a
  page that does not is done in about 106 s (A10) or 184 s (L4) instead of
  63 s.
- Of the two GPUs, the A10: it loads in 0.6 of the L4's time, reads no
  slower and costs the same per warm page, because Azure is nearly all of
  that cost.

**Changed as a result.** New: `heldout/results/ocr_routes_71c7bdd/`, with
each route's timing rows and the judge's summary and flags. The table's note
on the haiku count says 115 to 120 of 140 and 5 or less apart; it said 116
to 120 and 4. No other code.

**Still open.**
- The judge on the A10's last three pages, when the key can be used again.
- The two hosted routes: their keys are still not on Modal, and the Claude
  key is the one at its limit unless another is used.
- A page on a vLLM route end to end, with audio. The done column is an
  estimate.
- The vLLM load is start-up work on the CPU, the same every time. Not tried:
  a memory snapshot of the loaded server, reserving CPU for the container
  (the L4's machine is 1.7 times slower at the same steps), keeping
  `torch.compile`'s cache between starts or leaving the compile out. Nor
  priced against it from a measurement: one container kept up, which at
  list prices is $0.99 an hour for the A10 alone and $0.74 for the L4.
- Why a vLLM route reads the same page two ways at temperature 0 (the L4's
  cold and warm reads above; 18 problems between the two routes, entry
  above).
- The CPU price (Known limits in the README): still not settled.
