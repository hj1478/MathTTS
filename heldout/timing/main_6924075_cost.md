# Pipeline cost and usage: run `timing_main_6924075`

9,923 records. Prices: scripts/meter_prices.json (OpenAI checked 2026-11-26, Azure 2026-11-26, Modal 2026-11-26).

## Route `modal-again`

5 document(s)/job(s), 0 page(s) read by OCR in this route.

### Stages (measured)

| stage | runs | wall s total | mean | p50 | p95 | CPU s | failed | hardware | GPU util (sampled) |
|---|---|---|---|---|---|---|---|---|---|
| ocr | 5 | 160.7 | 32.14 | 31.46 | 37.36 | 0.0 | 0 | Tesla T4 | 41% mean, 100% max |
| normalize | 5 | 0.6 | 0.12 | 0.12 | 0.13 | 0.0 | 0 | Tesla T4 | - |
| speech | 5 | 9.2 | 1.83 | 1.81 | 2.03 | 99.4 | 0 | Tesla T4 | - |
| tts | 5 | 19.8 | 3.95 | 4.05 | 4.48 | 8.3 | 0 | Tesla T4 | - |

### Azure TTS, per problem

| units | Azure calls | retried | extra calls | failed | billable chars total (computed) | per unit mean | p50 | p95 | spoken chars mean | audio s total | audio s mean | latency mean / p95 s | cost/unit mean | p50 | p95 | total |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 49 | 49 | 0 | 0 | 0 | 32,409 | 661 | 571 | 1,184 | 116 | 1,448.6 | 29.6 | 1.13 / 1.41 | $0.0099 | $0.0086 | $0.0178 | $0.486 |

### Cost

Compute here ran on this machine and has no price, so cost is API spend only: Azure $0.486 + OpenAI $0.0000 = **$0.486** over 49 TTS unit(s): mean $0.0099, p50 $0.0086, p95 $0.0178 per unit; x1M = $9,921.

## Route `modal-cold`

5 document(s)/job(s), 0 page(s) read by OCR in this route.

### Stages (measured)

| stage | runs | wall s total | mean | p50 | p95 | CPU s | failed | hardware | GPU util (sampled) |
|---|---|---|---|---|---|---|---|---|---|
| ocr | 5 | 173.6 | 34.72 | 33.24 | 46.24 | 0.0 | 0 | Tesla T4 | 39% mean, 100% max |
| normalize | 5 | 0.8 | 0.16 | 0.12 | 0.27 | 0.6 | 0 | Tesla T4 | - |
| speech | 5 | 10.9 | 2.17 | 1.92 | 3.05 | 102.4 | 0 | Tesla T4 | - |
| tts | 5 | 27.2 | 5.44 | 4.52 | 9.13 | 11.9 | 0 | Tesla T4 | - |

### Azure TTS, per problem

| units | Azure calls | retried | extra calls | failed | billable chars total (computed) | per unit mean | p50 | p95 | spoken chars mean | audio s total | audio s mean | latency mean / p95 s | cost/unit mean | p50 | p95 | total |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 49 | 49 | 0 | 0 | 0 | 32,409 | 661 | 571 | 1,184 | 116 | 1,448.6 | 29.6 | 1.50 / 2.35 | $0.0099 | $0.0086 | $0.0178 | $0.486 |

### Cost

|  | value | kind |
|---|---|---|
| Modal compute, whole pass | $0.209 | estimate |
| Azure TTS, whole pass | $0.486 | priced from computed chars |
| per page, incl. cold start and idle | $0.1391 | estimate |
| per page, active only: mean / p50 / p95 | $0.1066 / $0.0996 / $0.1334 | estimate (compute spread evenly over pages + that page's Azure) |
| per problem (49 problems on 5 pages) | $0.0142 | ALLOCATED: page cost / problems on the page set |
| projected per 1M problems | $14,196 | allocated estimate x 1M, at this pass's cold/idle share |

## Route `modal-warm`

21 document(s)/job(s), 0 page(s) read by OCR in this route.

### Stages (measured)

| stage | runs | wall s total | mean | p50 | p95 | CPU s | failed | hardware | GPU util (sampled) |
|---|---|---|---|---|---|---|---|---|---|
| ocr | 21 | 717.5 | 34.17 | 30.43 | 39.25 | 0.1 | 0 | Tesla T4 | 44% mean, 100% max |
| normalize | 21 | 2.4 | 0.12 | 0.12 | 0.13 | 0.7 | 0 | Tesla T4 | - |
| speech | 21 | 30.6 | 1.46 | 1.70 | 2.49 | 300.6 | 0 | Tesla T4 | - |
| tts | 21 | 381.9 | 18.19 | 8.52 | 14.57 | 71.7 | 0 | Tesla T4 | - |

### Azure TTS, per problem

| units | Azure calls | retried | extra calls | failed | billable chars total (computed) | per unit mean | p50 | p95 | spoken chars mean | audio s total | audio s mean | latency mean / p95 s | cost/unit mean | p50 | p95 | total |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 141 | 141 | 0 | 0 | 0 | 151,651 | 1,076 | 602 | 1,361 | 263 | 8,277.5 | 58.7 | 4.35 / 6.15 | $0.0161 | $0.0090 | $0.0204 | $2.275 |

### Cost

|  | value | kind |
|---|---|---|
| Modal compute, whole pass | $0.278 | estimate |
| Azure TTS, whole pass | $2.275 | priced from computed chars |
| per page, incl. cold start and idle | $0.1216 | estimate |
| per page, active only: mean / p50 / p95 | $0.1196 / $0.0916 / $0.1377 | estimate (compute spread evenly over pages + that page's Azure) |
| per problem (141 problems on 21 pages) | $0.0181 | ALLOCATED: page cost / problems on the page set |
| projected per 1M problems | $18,105 | allocated estimate x 1M, at this pass's cold/idle share |

## Modal: active, cold-start and idle time

#### modal-cold

| jobs (pages) | done | worker containers | active s (jobs, measured) | cold start s (model load + warm-up call, measured) | idle s (measured) | client-seen s/job mean / p50 / p95 | est. active | est. cold start | est. idle | est. total |
|---|---|---|---|---|---|---|---|---|---|---|
| 5 | 5 | 5 | 227.1 | 94.3 | 709.0 | 75.76 / 68.81 / 99.05 | $0.047 | $0.020 | $0.143 | $0.209 |
#### modal-warm

| jobs (pages) | done | worker containers | active s (jobs, measured) | cold start s (model load + warm-up call, measured) | idle s (measured) | client-seen s/job mean / p50 / p95 | est. active | est. cold start | est. idle | est. total |
|---|---|---|---|---|---|---|---|---|---|---|
| 21 | 21 | 1 | 1,160.0 | 19.1 | 186.9 | 57.02 / 44.22 / 58.11 | $0.236 | $0.004 | $0.038 | $0.278 |

5 job(s) on these containers timed a page a second time (route modal-again): their 198.2 s are in none of the figures above.

Estimates are worker-container seconds x list rates (T4 + 16 GiB memory + CPU cores; cores = measured CPU seconds / active seconds for jobs, 1 assumed while loading, 0.125 minimum while idle). Not in the estimate: container boot before the model load starts, the OCR child's CPU, the web container, the hourly cleanup job, volume storage.

**Billed cost: not attached.** Pass --billing with the JSON of `modal billing report -r h --show-resources --json` for the run window.

## Summary

| route | pages | problems / TTS units | compute | Azure TTS | OpenAI | cost per problem or unit |
|---|---|---|---|---|---|---|
| modal-again | - | 49 | not priced (local) | $0.486 | $0.0000 | $0.0099 |
| modal-cold | 5 | 49 | $0.209 | $0.486 | - | $0.0142 |
| modal-warm | 21 | 141 | $0.278 | $2.275 | - | $0.0181 |

