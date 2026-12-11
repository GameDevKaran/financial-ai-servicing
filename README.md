# Servicing Studio

AI-assisted loan and credit-card servicing with text and continuous voice, grounded policy answers, and deterministic financial actions. Built as a runnable engineering assessment using synthetic accounts and simulated enterprise integrations, not a live banking system.

## Run locally

Prerequisites: Docker Desktop / Compose v2 and a Gemini API key with access to the configured chat, embedding and audio models.

1. Copy `.env.example` to `.env` only if it does not exist. Set `AI_API_KEY`, `OPS_PASSWORD` (at least 24 characters), and `POSTGRES_PASSWORD` (random URL-safe hexadecimal secret). Do not commit `.env`. Generate independent passwords with this PowerShell command, once for each password:

   ```powershell
   $bytes = New-Object byte[] 32
   $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
   $rng.GetBytes($bytes); $rng.Dispose()
   Set-Clipboard -Value ([BitConverter]::ToString($bytes).Replace("-", "").ToLowerInvariant())
   ```

2. From the repository root:

   ```powershell
   docker compose up --build -d
   docker compose ps -a
   ```

   Ingestion should exit with code 0; API readiness is at `/api/ready`. Initial vector ingestion consumes provider quota. Subsequent optional vector/cache outages may degrade policy retrieval without stopping deterministic reads.

| Interface | Address | Access |
|---|---|---|
| Customer | [localhost:8000](http://127.0.0.1:8000/) | CUST-1001 / 2468 or CUST-1002 / 1357 (synthetic) |
| Operations | [localhost:8000/ops/](http://127.0.0.1:8000/ops/) | `operator` and local `OPS_PASSWORD` |
| Knowledge | [localhost:8000/ops/knowledge](http://127.0.0.1:8000/ops/knowledge) | Operator |
| OpenAPI | [localhost:8000/ops/openapi.json](http://127.0.0.1:8000/ops/openapi.json) | Operator |
| Traces | [localhost:16686](http://127.0.0.1:16686/) | Local Jaeger |

To apply `.env` changes, use `docker compose up -d --no-deps --force-recreate api`. Changing an existing database password also requires rotation of the PostgreSQL role. `docker compose down` preserves volumes; do not use `down -v` unless intentionally deleting stored data.

## Demonstrate the assignment

| Capability | Try |
|---|---|
| Deterministic account query | “What is my outstanding loan balance?” then “When is my next EMI?” and “And the date?” |
| Grounded hybrid answer | “What is my outstanding loan balance and what is the foreclosure policy?” Inspect the citation and repeat a standalone policy question to exercise cache reuse. |
| Financial action | “Pay 1000”; review the proposal and cancel or confirm. Only synthetic balances change. Voice alone cannot confirm. |
| Reusable second workflow | Switch to credit cards, query the card status and prepare a card lock; statement-request infrastructure is also shared. |
| Continuous voice | Use the microphone with synthetic speech and consent. Ask an account question and a follow-up. Exit with X. |
| Session isolation | Open a new conversation or sign in as the second synthetic customer; previous conversation context must not authorize actions. |
| Operations | Inspect the authenticated dashboard, health probes and traces. |

Up to three explicit read/policy questions may be combined; mutations must be separate. Saved conversations are historical snapshots. Private speech uses a local device voice or screen; hosted STT receives consented synthetic microphone audio, and hosted TTS receives only eligible public text or a fixed notice. Never use actual customer information. The service contact addresses are unmonitored demonstration addresses.

## Verify

```powershell
docker compose exec -T api python -m pytest -q -p no:cacheprovider --ignore=tests/test_voice.py
docker compose exec -T api python -m pytest -q -p no:cacheprovider tests/test_voice.py
docker compose exec -T api python -m scripts.verify_live --retrieval --audio evidence/fixtures/next-emi.webm
docker compose exec -T api python -m scripts.verify_stack --public-cache --requests 100 --ai-requests 4 --concurrency 4
```

The last two commands consume live provider quota; the default stack check does not mutate financial balances. `--mutations` explicitly applies a simulated payment and should be run only on disposable synthetic state or with approval. Raw reports are ignored in Git. `docker compose exec -T api python -m scripts.release_evidence` prints a sanitized Markdown aggregate of successful reports. See [performance evidence](docs/PERFORMANCE.md) for methodology and limitations.

Optional browser smoke: host Python with Playwright and Chromium, `python -m tests.browser_smoke`. Manually validate physical microphone, voice naturalness, interruptions, and context. In DevTools:

```javascript
console.table(performance.getEntriesByType('measure')
  .filter(e => e.name.startsWith('servicing.voice.'))
  .map(e => ({turn: e.detail?.turn, stage: e.name, ms: Math.round(e.duration)})));
```

Interim-to-final includes time spent speaking; these metrics are not acoustic round-trip latency. The isolated retrieval benchmark compares 36 authored questions on identical privacy-projected queries. Set `RAG_RANKING_STRATEGY=rrf` for equal-weight fusion; `adaptive` remains the default. No independent relevance or production capacity claim is made.

## Manage knowledge

Use the operator knowledge workspace to upload or replace reviewed public PDF, Markdown, UTF-8 text, PNG or JPEG. Inspect extraction and warnings, explicitly approve public processing and publish. Local OCR is bounded and not a general layout parser. Publication validates and indexes before atomically switching the active release; rollback is available. Service-message settings are independent of document drafts and do not require new embeddings. The bundled `knowledge/` sources and hash-bound reviewed overrides seed the initial release; generated catalog and extraction artifacts are ignored. Rebuild for trusted bundled source changes; this does not overwrite an existing active dashboard release. See architecture for limits and storage trade-offs.

## Design and limitations

FastAPI modular monolith, PostgreSQL, Qdrant, Redis, Gemini and OpenTelemetry/Jaeger. Model planning is read-only; authorization, deterministic execution, evidence checks and scoped state remain in the application. See [architecture](docs/ARCHITECTURE.md), [editable diagrams](docs/architecture.drawio) and [repository instructions](AGENTS.md).

Production would require enterprise IAM, actual financial integrations, TLS, durable ingestion and audit, data governance, independent security/compliance testing, distributed availability, and realistic load testing. This local synthetic deployment does not establish those properties.
