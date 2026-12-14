# Post-fix results on the held-out pages (NOT the held-out test result)

The held-out test result is the frozen run: commit 54de2c7, judge run 1,
`work/metering/heldout1/judge1/`. Everything below was measured AFTER fixes that
were developed by looking at these same 21 pages, so it is not evidence of how
the pipeline does on unseen pages.

Code: working tree on top of 54de2c7, uncommitted (2026-12-13).
Readings: stages 2-3 replayed locally on the OCR output the frozen run saved
(`work/metering/heldout1/ocr/`, `replay-post1/`); the OCR was not re-run.
Judge: same blind setup, one run (`judge-postfix1/`), judge's own count of 140.
Haiku and Opus readings are unchanged; their numbers move only by judge noise.

| route | frozen (judge run 1) | post-fix |
|---|---|---|
| pipeline | 93 / 140 (66.4%) | 108 / 140 (77.1%) |
| haiku | 119 / 140 (85.0%) | 117 / 140 (83.6%) |
| opus | 133 / 140 (95.0%) | 134 / 140 (95.7%) |

Post-fix pipeline labels: 9 wrong, 5 ambiguous, 16 missing, 2 extra.

## What was changed

backend/problems.py
- A block the OCR returns outside the reading order (choices printed under a
  figure come back as captions or footnotes) is placed by position inside its
  problem, not at the end or the start; several keep their row order.
- Such a block at the top of a column goes to the problem that began in the
  column before, not to the next problem.
- Third splitting pass: a number alone on its line ("3", "4 ☀☀☀") opens a
  problem when the page has no "1." or "34 text" numbers (textbook exercise pages).

pipeline/normalize.py
- `$$\textcircled{1}\frac{3}{5}$$` -> "① 3/5" (was heard "1 5분의 3").
- "38cm $^2$", "48 \, cm^2" -> one unit (were "센티미터 제곱", "48 곱하기 …").
- Boxes nested in boxes -> one blank; formulas containing hanja or U+FFFD
  (OCR of icons) dropped. Together these stop one bad span silencing a page.
- Stem-and-leaf tables: no "빈칸" for row padding; empty corner cell dropped.
- 핀 근이 / 헌근이 -> 한 근이, 점선의 점점 -> 접선의 접점, "(점)을 지닌다" -> 지난다.

## What is left (32 problems)

- 12 problems: the answer-choice row under a figure is not in the OCR output at
  all (no block for it). Cannot be fixed after the OCR stage.
- OCR character errors: 개 read as ≠0, 는? as ≥?, lost repeating-decimal dots,
  ㄱㄴㄷㄹ read as 7 L C 2, 밑변 as 밑면, dropped table cells.
- 5 ambiguous: where a root or fraction ends is not said in words.

## Checks

Python tests 246 pass; speech tests 111 pass; golden suite 72 pass, 5 known
struggles, 0 unexpected failures. The 58 earlier pages replayed with the new
code (`work/metering/modal2/replay-fixed5/`): 10 pages changed, not re-judged.
One known order slip there: kma3_p07 #30 reads "[1단계] [3단계] [2단계]".

## PaddleOCR 3.8.0 trial (2026-12-13)

Same 21 pages, same post-fix code, OCR re-run on the metering app with
paddleocr 3.8.0 / paddlex 3.8.0 (PaddleOCR-VL-1.8 + PP-DocLayoutV4) instead of
3.7.0 / 3.7.2. Run `heldout2`, judge `work/metering/heldout2/judge-paddle38/`,
one judge run, judge's count of 140.

| pipeline | correct | wrong | ambiguous | missing | extra |
|---|---|---|---|---|---|
| 3.7.0, post-fix | 108 (77.1%) | 9 | 5 | 16 | 2 |
| 3.8.0, post-fix | 120 (85.7%) | 7 | 6 | 3 | 4 |

Of the 25 problems lost to OCR under 3.7.0: 16 correct under 3.8.0, 9 still not
(4 wrong, 2 extra, 2 missing, 1 ambiguous). 6 problems that were correct under
3.7.0 are not under 3.8.0: two tables padded with "빈칸", one reading that loops
on "x는 -2, y는 -1" (that page's job took 372 s against about 50 s), "50°" read
as 450, exponents lost in one row of choices, one root extent.
Only the metering app was changed; `backend/modal_app.py` carries the 3.8.0 pin
in the working tree, `pyproject.toml` still pins 3.7.0, production is untouched.

## Everything rerun on PaddleOCR 3.8.0 with the code at 6e8045b (2026-12-14)

Pins changed in pyproject.toml, backend/modal_app.py, README.md (uncommitted).
Unit tests: Python 330 pass; speech 121 pass; golden 72 pass, 5 known struggles,
0 unexpected failures. One judge run per set, judge's own counts.

| set | pipeline | haiku | opus | where |
|---|---|---|---|---|
| 58 earlier pages (383) | 319 (83.3%) | 304 | 370 | work/metering/modal3/grading |
| 21 held-out pages (140) | 120 (85.7%) | 120 | 134 | work/metering/heldout3/judge |

For comparison on 3.7.0: 58 pages 325 (84.9%) with the code of 2026-12-12
(grading-fixed4); held-out 108 (77.1%) with the first post-fix code. The 58 pages
were never judged on 3.7.0 with the 6e8045b code, so the 6-problem drop there
cannot be split between the OCR version and the code changes.
No problem was silent in either set. The held-out page kice_2025_1_high_math_p01
again took 366 s (the looping reading); no page of the 58 took more than 81 s.
