# Held-out results (21 pages, 140 problems by the judge's count)

Copied from `work/metering/` (not tracked). Page images are not included; see `../SOURCES.md` for where they came from.

| Folder | Code | PaddleOCR | Pipeline correct (judge) |
|---|---|---|---|
| `frozen_54de2c7_paddle370/` | `54de2c7` (frozen) | 3.7.0 | 93 of 140 in run 1, 95 in run 2 |
| `postfix_paddle370/` | first post-fix code, replayed on the frozen OCR text | 3.7.0 | 108 of 140 |
| `paddle380_6e8045b/` | `6e8045b` | 3.8.0 | 120 of 140 |
| `paddle380_3b3f6f4/` | `3b3f6f4`, replayed on the 3.8.0 OCR text | 3.8.0 | 120 of 140 |
| `ocr_routes_71c7bdd/native-t4/` | `71c7bdd`, the production reader in the OCR experiment's harness; reads as main `6924075` does bar the looped problem | 3.8.0 | 130 of 140 |
| `ocr_routes_71c7bdd/vllm-l4/` | `71c7bdd`, PaddleOCR-VL behind a vLLM server on an L4 | 3.8.0 | 129 of 140 |
| `ocr_routes_71c7bdd/vllm-a10/` | `71c7bdd`, the same on an A10 | 3.8.0 | 123 of 133: the judge reached 18 of the 21 pages |

Only the first row is the held-out result. The others were measured after fixes made with these pages in view; `../POSTFIX.md` has the details.

- `pipeline/` holds one job answer per page (the text each stage produced).
- `haiku/` and `opus/` hold what each Claude model read from the page image (frozen run only; the later judge runs reuse them).
- `judge*/` holds the judge's verdicts per page, `flags.csv` (every reading not marked correct) and `summary.json`. In `paddle380_3b3f6f4/judge` only `kice_2026_2_high_math_p02` was judged again; the other 20 pages' readings were byte-identical and keep their earlier verdicts.
- `ocr_routes_71c7bdd/` holds less: per route `timing.json` (one row per page read, 21 warm and 5 cold, no audio made) and `judge/summary.json` and `judge/flags.csv`. The job answers and the verdicts per page are not here; they are under `work/metering/heldout3/` on the machine that ran it. `docs/FINDINGS.md` (2026-12-21, the two entries on the OCR routes) has the run.

`../counts.csv` (problems per page, counted by hand) and the verdict column of `../hand_grading.csv` are not filled in yet, so every count above rests on the judge alone.
