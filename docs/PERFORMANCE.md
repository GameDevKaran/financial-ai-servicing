# Verification and performance

## Verified Step 2 results — 11 December 2026

Source: Windows Docker Compose terminal output supplied by the assessment author. Application revision `1ad149f` passed **175 regression tests** (163 backend and 12 voice) and the staged source scan reported no leaks. The immediately preceding Step 2 build passed six isolated live checks and seven Compose checks on retry; the final interaction correction was regression-tested, not live-benchmarked at that point.

| Concurrent AI experiment | First attempt | Retry |
|---|---:|---:|
| Requests / concurrency | 4 / 4 | 4 / 4 |
| Successful model-planned grounded turns | 2 | 4 |
| Fallback or invalid turns | 2 | 0 |
| p50 HTTP latency | 6,235.864 ms | 1,465.400 ms |
| p95 / p99 HTTP latency | 7,820.753 ms | 3,614.949 ms |
| Throughput | 0.50 req/s | 1.08 req/s |

All four turns in each experiment reported approved-extract verification. The initial provider failures were classified as `unavailable_or_invalid`; the precise cause was not established. The retry is not evidence of a guaranteed success rate. With four requests, p95 and p99 are the maximum observation. Throughput includes session setup and scheduling; per-turn latency excludes login.

One manually sampled browser voice turn: initialization 323 ms, interim-to-final transcript 2,266 ms (includes speech duration), final transcript to verified response 58 ms, final transcript to speech-start callback 505 ms, local speech startup 446 ms. An additional unassociated local-speech measurement of 602 ms is excluded from the turn. No acoustic or cold-versus-warm latency distribution is established.

## Methodology and limitations

- `verify_live`: isolated SQLite/TestClient integration, real hosted chat, grounded answer and verifier, input guard, recorded synthetic WebM transcription and eligible TTS. It is not a physical microphone or full-duplex benchmark.
- Retrieval: 36 authored questions (12 original, 12 paraphrases, 12 challenge). Compare BM25, dense, equal-weight RRF and adaptive RRF on identical privacy-projected queries. Dense/fusion timings include the shared measured embedding cost. In-memory ranking is not Qdrant HTTP latency; no independent held-out relevance labels.
- `verify_stack`: actual local Compose HTTP, two synthetic customers, database isolation, compound requests, Qdrant, Redis public-answer cache, concurrent account reads and optional concurrent AI. Internal `total_ms` excludes some persistence/transport work; HTTP timings are separate. No real payment, production SLA or capacity claim.
- Default checks are read-only for financial balances. The optional `--mutations` experiment requires explicit approval. Dependency failure behavior is covered by regression tests, not a certified live chaos exercise.
- Raw JSON and audio are local ignored evidence. The release summary below exports only fixed check names and allowlisted finite numeric aggregates; no raw responses, prompts, credentials, identifiers or audio. Rerun the commands in README against the intended bundled release before publishing a new summary.

<!-- FINAL-RUN -->

## Final measured run

All six required live checks and seven required Compose checks passed.

| HTTP experiment | Samples | Concurrency | p50 (ms) | p95 (ms) | p99 (ms) | req/s |
|---|---:|---:|---:|---:|---:|---:|
| Account reads | 100 | 4 | 52.235 | 62.876 | 67.479 | 87.25 |
| Grounded AI turns | 4 | 4 | 1854.597 | 4324.873 | 4324.873 | 0.91 |

| Retrieval (all 36 questions) | Recall@3 | MRR@3 | Median (ms) |
|---|---:|---:|---:|
| BM25 | 72.22% | 0.704 | 0.512 |
| Dense | 86.11% | 0.819 | 573.260 |
| Equal-weight RRF | 80.56% | 0.745 | 583.423 |
| Adaptive RRF | 80.56% | 0.741 | 589.133 |

| Recorded audio (isolated HTTP stages) | ms |
|---|---:|
| Transcription | 2121.053 |
| Verified chat | 26.254 |
| Eligible speech synthesis | 4447.683 |
| Sum of stages | 6594.990 |

| Cache / direct read (internal backend timing) | ms |
|---|---:|
| First policy request (not guaranteed cold) | 5.430 |
| Repeated public answer | 5.370 |
| Direct private read | 3.924 |

These are synthetic, small-sample measurements, not production or acoustic performance guarantees.
