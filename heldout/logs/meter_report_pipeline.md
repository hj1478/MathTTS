# Pipeline cost and usage: run `heldout1`

5,217 records. Prices: scripts/meter_prices.json (OpenAI checked 2026-11-26, Azure 2026-11-26, Modal 2026-11-26).

## Route `modal-warm`

21 document(s)/job(s), 0 page(s) read by OCR in this route.

### Stages (measured)

| stage | runs | wall s total | mean | p50 | p95 | CPU s | failed | hardware | GPU util (sampled) |
|---|---|---|---|---|---|---|---|---|---|
| ocr | 21 | 577.3 | 27.49 | 27.92 | 33.79 | 0.2 | 0 | Tesla T4 | 43% mean, 100% max |
| normalize | 21 | 1.9 | 0.09 | 0.09 | 0.11 | 0.5 | 0 | Tesla T4 | - |
| speech | 21 | 35.4 | 1.69 | 2.14 | 2.50 | 471.4 | 0 | Tesla T4 | - |
| tts | 20 | 170.7 | 8.54 | 8.50 | 11.75 | 44.6 | 0 | Tesla T4 | - |

### Azure TTS, per problem

| units | Azure calls | retried | extra calls | failed | billable chars total (computed) | per unit mean | p50 | p95 | spoken chars mean | audio s total | audio s mean | latency mean / p95 s | cost/unit mean | p50 | p95 | total |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 140 | 140 | 0 | 0 | 0 | 89,632 | 640 | 530 | 1,236 | 137 | 4,454.4 | 31.8 | 2.78 / 5.06 | $0.0096 | $0.0080 | $0.0185 | $1.344 |

### Cost

|  | value | kind |
|---|---|---|
| Modal compute, whole pass | $0.247 | estimate |
| Azure TTS, whole pass | $1.344 | priced from computed chars |
| per page, incl. cold start and idle | $0.0758 | estimate |
| per page, active only: mean / p50 / p95 | $0.0720 / $0.0853 / $0.1268 | estimate (compute spread evenly over pages + that page's Azure) |
| per problem (141 problems on 21 pages) | $0.0113 | ALLOCATED: page cost / problems on the page set |
| projected per 1M problems | $11,285 | allocated estimate x 1M, at this pass's cold/idle share |

## Modal: active, cold-start and idle time

#### modal-warm

| jobs (pages) | done | worker containers | active s (jobs, measured) | cold start s (model load + warm-up call, measured) | idle s (measured) | client-seen s/job mean / p50 / p95 | est. active | est. cold start | est. idle | est. total |
|---|---|---|---|---|---|---|---|---|---|---|
| 21 | 21 | 2 | 806.0 | 38.2 | 352.9 | 42.01 / 42.89 / 51.73 | $0.168 | $0.008 | $0.071 | $0.247 |

Estimates are worker-container seconds x list rates (T4 + 16 GiB memory + CPU cores; cores = measured CPU seconds / active seconds for jobs, 1 assumed while loading, 0.125 minimum while idle). Not in the estimate: container boot before the model load starts, the OCR child's CPU, the web container, the hourly cleanup job, volume storage.

**Billed cost: not attached.** Pass --billing with the JSON of `modal billing report -r h --show-resources --json` for the run window.

## Summary

| route | pages | problems / TTS units | compute | Azure TTS | OpenAI | cost per problem or unit |
|---|---|---|---|---|---|---|
| modal-warm | 21 | 141 | $0.247 | $1.344 | - | $0.0113 |

