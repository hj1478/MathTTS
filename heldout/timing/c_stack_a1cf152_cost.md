# Pipeline cost and usage: run `timing_c_stack_a1cf152`

10,443 records. Prices: scripts/meter_prices.json (OpenAI checked 2026-11-26, Azure 2026-11-26, Modal 2026-11-26).

## Route `modal-again`

5 document(s)/job(s), 0 page(s) read by OCR in this route.

### Stages (measured)

| stage | runs | wall s total | mean | p50 | p95 | CPU s | failed | hardware | GPU util (sampled) |
|---|---|---|---|---|---|---|---|---|---|
| ocr | 5 | 156.8 | 31.36 | 31.17 | 36.45 | 0.1 | 0 | Tesla T4 | 42% mean, 100% max |
| normalize | 5 | 0.5 | 0.09 | 0.09 | 0.10 | 0.4 | 0 | Tesla T4 | - |
| speech | 5 | 4.6 | 0.92 | 0.90 | 1.05 | 16.4 | 0 | Tesla T4 | - |
| tts | 5 | 8.5 | 1.70 | 1.78 | 1.83 | 21.8 | 0 | Tesla T4 | - |

### Azure TTS, per problem

| units | Azure calls | retried | extra calls | failed | billable chars total (computed) | per unit mean | p50 | p95 | spoken chars mean | audio s total | audio s mean | latency mean / p95 s | cost/unit mean | p50 | p95 | total |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 49 | 49 | 0 | 0 | 0 | 32,409 | 661 | 571 | 1,184 | 116 | 1,448.6 | 29.6 | 1.40 / 1.75 | $0.0099 | $0.0086 | $0.0178 | $0.486 |

### Cost

Compute here ran on this machine and has no price, so cost is API spend only: Azure $0.486 + OpenAI $0.0000 = **$0.486** over 49 TTS unit(s): mean $0.0099, p50 $0.0086, p95 $0.0178 per unit; x1M = $9,921.

## Route `modal-cold`

5 document(s)/job(s), 0 page(s) read by OCR in this route.

### Stages (measured)

| stage | runs | wall s total | mean | p50 | p95 | CPU s | failed | hardware | GPU util (sampled) |
|---|---|---|---|---|---|---|---|---|---|
| ocr | 5 | 174.1 | 34.82 | 32.22 | 45.60 | 0.1 | 0 | Tesla T4 | 39% mean, 100% max |
| normalize | 5 | 0.8 | 0.16 | 0.10 | 0.27 | 1.2 | 0 | Tesla T4 | - |
| speech | 5 | 6.3 | 1.26 | 1.17 | 1.70 | 17.8 | 0 | Tesla T4 | - |
| tts | 5 | 11.8 | 2.36 | 2.05 | 3.15 | 38.0 | 0 | Tesla T4 | - |

### Azure TTS, per problem

| units | Azure calls | retried | extra calls | failed | billable chars total (computed) | per unit mean | p50 | p95 | spoken chars mean | audio s total | audio s mean | latency mean / p95 s | cost/unit mean | p50 | p95 | total |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 49 | 49 | 0 | 0 | 0 | 32,409 | 661 | 571 | 1,184 | 116 | 1,448.6 | 29.6 | 1.98 / 2.87 | $0.0099 | $0.0086 | $0.0178 | $0.486 |

### Cost

|  | value | kind |
|---|---|---|
| Modal compute, whole pass | $0.197 | estimate |
| Azure TTS, whole pass | $0.486 | priced from computed chars |
| per page, incl. cold start and idle | $0.1367 | estimate |
| per page, active only: mean / p50 / p95 | $0.1059 / $0.0988 / $0.1327 | estimate (compute spread evenly over pages + that page's Azure) |
| per problem (49 problems on 5 pages) | $0.0139 | ALLOCATED: page cost / problems on the page set |
| projected per 1M problems | $13,949 | allocated estimate x 1M, at this pass's cold/idle share |

## Route `modal-warm`

21 document(s)/job(s), 0 page(s) read by OCR in this route.

### Stages (measured)

| stage | runs | wall s total | mean | p50 | p95 | CPU s | failed | hardware | GPU util (sampled) |
|---|---|---|---|---|---|---|---|---|---|
| ocr | 21 | 609.7 | 29.04 | 29.35 | 38.78 | 0.3 | 0 | Tesla T4 | 44% mean, 100% max |
| normalize | 21 | 1.9 | 0.09 | 0.09 | 0.11 | 2.8 | 0 | Tesla T4 | - |
| speech | 21 | 17.7 | 0.85 | 0.84 | 1.07 | 61.4 | 0 | Tesla T4 | - |
| tts | 21 | 42.3 | 2.02 | 1.67 | 3.69 | 68.0 | 0 | Tesla T4 | - |

### Azure TTS, per problem

| units | Azure calls | retried | extra calls | failed | billable chars total (computed) | per unit mean | p50 | p95 | spoken chars mean | audio s total | audio s mean | latency mean / p95 s | cost/unit mean | p50 | p95 | total |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 141 | 141 | 0 | 0 | 0 | 98,567 | 699 | 602 | 1,354 | 149 | 4,891.6 | 34.7 | 1.50 / 1.84 | $0.0105 | $0.0090 | $0.0203 | $1.479 |

### Cost

|  | value | kind |
|---|---|---|
| Modal compute, whole pass | $0.190 | estimate |
| Azure TTS, whole pass | $1.479 | priced from computed chars |
| per page, incl. cold start and idle | $0.0794 | estimate |
| per page, active only: mean / p50 / p95 | $0.0771 / $0.0870 / $0.1308 | estimate (compute spread evenly over pages + that page's Azure) |
| per problem (141 problems on 21 pages) | $0.0118 | ALLOCATED: page cost / problems on the page set |
| projected per 1M problems | $11,832 | allocated estimate x 1M, at this pass's cold/idle share |

## Modal: active, cold-start and idle time

#### modal-cold

| jobs (pages) | done | worker containers | active s (jobs, measured) | cold start s (model load + warm-up call, measured) | idle s (measured) | client-seen s/job mean / p50 / p95 | est. active | est. cold start | est. idle | est. total |
|---|---|---|---|---|---|---|---|---|---|---|
| 5 | 5 | 5 | 212.8 | 100.2 | 660.5 | 73.98 / 68.08 / 94.25 | $0.043 | $0.021 | $0.133 | $0.197 |
#### modal-warm

| jobs (pages) | done | worker containers | active s (jobs, measured) | cold start s (model load + warm-up call, measured) | idle s (measured) | client-seen s/job mean / p50 / p95 | est. active | est. cold start | est. idle | est. total |
|---|---|---|---|---|---|---|---|---|---|---|
| 21 | 21 | 1 | 695.0 | 20.3 | 224.4 | 35.42 / 35.21 / 46.43 | $0.140 | $0.004 | $0.045 | $0.190 |

5 job(s) on these containers timed a page a second time (route modal-again): their 178.2 s are in none of the figures above.

Estimates are worker-container seconds x list rates (T4 + 16 GiB memory + CPU cores; cores = measured CPU seconds / active seconds for jobs, 1 assumed while loading, 0.125 minimum while idle). Not in the estimate: container boot before the model load starts, the OCR child's CPU, the web container, the hourly cleanup job, volume storage.

#### Billed (`modal billing report`)

- object_id: ap-4Rm6SnqRL5rOvPXlM22CJ6, description: mathtts-meter, environment: main, interval_start: 2026-12-21T05:00:00, resource: Network Egress, cost: 0.00065655
- object_id: ap-4Rm6SnqRL5rOvPXlM22CJ6, description: mathtts-meter, environment: main, interval_start: 2026-12-21T05:00:00, resource: Memory, cost: 0.04027094
- object_id: ap-4Rm6SnqRL5rOvPXlM22CJ6, description: mathtts-meter, environment: main, interval_start: 2026-12-21T05:00:00, resource: T4, cost: 0.16835319
- object_id: ap-4Rm6SnqRL5rOvPXlM22CJ6, description: mathtts-meter, environment: main, interval_start: 2026-12-21T05:00:00, resource: CPU, cost: 0.01536872
- object_id: ap-4Rm6SnqRL5rOvPXlM22CJ6, description: mathtts-meter, environment: main, interval_start: 2026-12-21T06:00:00, resource: Network Egress, cost: 0.00012499
- object_id: ap-4Rm6SnqRL5rOvPXlM22CJ6, description: mathtts-meter, environment: main, interval_start: 2026-12-21T06:00:00, resource: Memory, cost: 0.03585263
- object_id: ap-4Rm6SnqRL5rOvPXlM22CJ6, description: mathtts-meter, environment: main, interval_start: 2026-12-21T06:00:00, resource: T4, cost: 0.14861893
- object_id: ap-4Rm6SnqRL5rOvPXlM22CJ6, description: mathtts-meter, environment: main, interval_start: 2026-12-21T06:00:00, resource: CPU, cost: 0.00926586

**Billed total for the app: $0.419** vs wall-time estimate $0.387 (difference $0.031). Hourly rows cannot be split between the warm and the cold pass unless the passes ran in different hours.

## Summary

| route | pages | problems / TTS units | compute | Azure TTS | OpenAI | cost per problem or unit |
|---|---|---|---|---|---|---|
| modal-again | - | 49 | not priced (local) | $0.486 | $0.0000 | $0.0099 |
| modal-cold | 5 | 49 | $0.197 | $0.486 | - | $0.0139 |
| modal-warm | 21 | 141 | $0.190 | $1.479 | - | $0.0118 |

