## Project Scope

This project is a functional, production-oriented Proof of Concept (PoC) developed to demonstrate AI-powered financial servicing, grounded knowledge retrieval, deterministic financial execution, reusable workflows, and operational reliability.

The implementation uses synthetic customer data and simulated enterprise integrations. While it incorporates production-oriented architectural patterns and security safeguards, it is not intended to be deployed directly into a live financial institution.

A production deployment would require additional controls, including:

- Enterprise identity and access management.
- Integration with actual financial systems.
- Distributed infrastructure, high availability, and disaster recovery.
- Durable background processing for document ingestion and publication.
- Centralized monitoring, alerting, and long-term telemetry retention.
- Enterprise-grade document security, malware scanning, and data loss prevention.
- Independent security, regulatory compliance, and large-scale performance validation.

These capabilities are intentionally outside the scope of this PoC.

# Servicing Studio

AI-assisted loan and credit-card servicing with text and voice, verified policy retrieval and deterministic financial operations. This assessment uses synthetic accounts and mock enterprise actions; no live financial accounts are affected.

## Scope

This is a functional proof of concept, not a production-grade banking system. It uses synthetic accounts and simulated integrations. Production would require enterprise identity, live-system integration, durable ingestion jobs, distributed availability and recovery, edge security, document security, compliance review and independent load/security validation.

## Quick start

**Prerequisites:** Docker Desktop with Compose v2 and a [Gemini API key](https://aistudio.google.com/api-keys).

1. If `.env` does not exist, copy `.env.example` to `.env`. Set `AI_API_KEY` to your own key. Set `OPS_PASSWORD` and `POSTGRES_PASSWORD` to independent random secrets using the command below. Keep `.env` private.
2. From the repository root, start the services:

   ```powershell
   docker compose up --build -d
   docker compose ps -a
   ```

   The one-time ingestion container should exit with code 0; the API should become ready. `/api/live` checks process availability, `/api/ready` checks essential dependencies, and `/api/health` reports optional cache/vector degradation. Operator diagnostics expose individual dependency status. Pending confirmations prepared before this upgrade must be prepared again.

## Open the application

| Interface | URL | Sign in |
|---|---|---|
| Customer workspace | [http://127.0.0.1:8000/](http://127.0.0.1:8000/) | Use a synthetic account below |
| Private admin dashboard | [http://127.0.0.1:8000/ops/](http://127.0.0.1:8000/ops/) | `operator` / your `OPS_PASSWORD` |

| Synthetic account | Access PIN |
|---|---|
| CUST-1001 | 2468 |
| CUST-1002 | 1357 |

Generate a random secret (PowerShell; copies 64 hexadecimal characters to the clipboard). Run separately for each password and paste into the corresponding `.env` entry:

```powershell
$bytes = New-Object byte[] 32
$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
$rng.GetBytes($bytes); $rng.Dispose()
Set-Clipboard -Value ([BitConverter]::ToString($bytes).Replace("-", "").ToLowerInvariant())
```

If already configured, read it privately from `.env`. Restart the API with `docker compose up -d --force-recreate api` after changing the password. Neither password has a committed default. For an existing PostgreSQL volume, changing `POSTGRES_PASSWORD` also requires rotating the database role password in PostgreSQL before recreating the API; changing only `.env` is not sufficient.

## Demo

- Start a chat and ask for a loan balance and next EMI together, or ask about the loan balance and foreclosure policy. Up to three explicit read/policy questions are supported per turn; ask financial actions separately. Reopen any of the latest 10 saved conversations; earlier replies are historical snapshots, not live account state. Repeat a public policy question to demonstrate answer-cache reuse. Inspect citations, prepare a payment and explicitly confirm it. Switch to credit cards and lock a card.
- Open [admin](http://127.0.0.1:8000/ops/) for diagnostics and [Jaeger](http://127.0.0.1:16686/) for traces. The [API schema](http://127.0.0.1:8000/ops/openapi.json) requires operator authentication.
- In [Knowledge Management](http://127.0.0.1:8000/ops/knowledge), add or replace a PDF, Markdown, UTF-8 text, PNG or JPEG (same filename). Extraction and topic metadata are automatic; scan/image pages use local English OCR. Download originals from the inventory and review extracted pages and warnings, approve public processing, then publish. Advanced reviewed answers are optional; never auto-approve excerpts. The prior release stays active until validation and indexing finish. Activate a previous release from history if needed. Up to 20 rollback releases plus the bundled baseline remain selectable; older snapshots are archived on disk, not deleted during live requests. No rebuild is required for dashboard-managed changes. In **Service-message settings**, select Edit service messages to open the dedicated message section, update matching phrases and replies, then select Save service messages. The editor lists supported conversational words and reports duplicate or unsupported aliases explicitly. This is independent of document drafts and needs no new embeddings.

Only upload reviewed public synthetic policy material. The local release manager uses a persistent Docker volume, bounded file/page limits, immutable candidate indexes and an atomic pointer shared across workers. The bundled `knowledge/` files are trusted, reviewed deployment inputs, not the mutable live store. The generated catalog and extraction sidecars are excluded from Git and the Docker build context. Startup derives them from the bundled sources inside each container. Changing a repository document requires `docker compose up --build -d`; an already published dashboard release remains active until explicitly switched. New or changed source files lose old reviewed answer shortcuts and receive freshly extracted metadata. The deliberately reviewed overrides and service-message defaults remain in `app/retrieval/reviewed_policy.json` and `service_messages.json`. Do not edit generated metadata. Indexing may take time and consumes Gemini quota. Publication is synchronous in the operator request; a lost connection requires checking the active release before retrying. Unpublished drafts are never used by inference. Malformed, unreadable, low-confidence OCR and likely sensitive sources are rejected with actionable errors. Extraction runs locally with bounded file, page, pixel and OCR limits. New sources use sentence-aware overlapping chunks with source offsets and bounded neighboring context; the existing bundled index remains compatible. OCR does not interpret charts, table relationships or handwriting reliably; upload a reviewed accessible source for complex layouts. Structural checks are not malware scanning, DLP or independent approval.

## Verify

Text and voice transcripts use the same bounded compound-question pipeline. The chat begins with one privacy notice. Click the microphone to enter continuous voice mode with live transcription, and X to return to text. Browser microphone permissions still apply. Voice sessions are bounded to approximately three minutes. Spoken confirmation never executes a financial action. Review a visible pending proposal or request a fresh action if none is displayed. Private responses use available local device speech or remain on screen. Public support contacts are extracted from approved documents, not embedded in application code. The bundled `knowledge/SVC-CONTACTS.txt` uses unmonitored demonstration addresses. Add declarations such as `Support email (fraud): fraud@example.com` to an accessible PDF, Markdown or text policy; supported roles are general, hardship, fraud, payment, complaints, statements and card. Review the directory in the dashboard before publication. Unlabelled emails, conflicting role assignments and OCR-only addresses are rejected. Links use the active release and contacts are removed from hosted RAG text. When no contact is published, the assistant directs customers to official lender channels without inventing an address. Crisis responses recommend immediate real-world emergency help rather than mock support. The UI shows a pending indicator; text mode progressively reveals the **already verified** answer, while voice mode displays it immediately before playback. Browser audio setup overlaps microphone permission, and private speech prefers locally installed natural English voices with exact currency/date pronunciation. Local speech keeps the selected voice for the voice session and verbalizes email punctuation without changing the displayed address. Voice quality depends on the installed device voice; no private financial text is sent to hosted TTS. Scoped read follow-ups resolve against the current conversation, and explicit policy recaps re-ground against the current policy version. Common spoken EMI acronym variants are handled only for explicit read-only loan questions; payment commands retain strict parsing. A short reference such as “pay it” immediately after a successful next-EMI read can prepare a fresh proposal using the current schedule, but never execute it. Ambiguous bills, negative amounts, ranges and calculations require clarification. Context is bounded to the signed-in conversation; completed actions and unrelated turns do not authorize another payment. Currency information and basic assistant identity are local responses. Real microphone and acoustic latency require manual testing. Browser DevTools: `performance.getEntriesByType("measure").filter(e => e.name.startsWith("servicing.voice." )).map(e => ({turn:e.detail?.turn, stage:e.name, ms:Math.round(e.duration)}))` reports setup and per-turn transcription/verified-response/playback stages for the latest voice session. Interim-to-final includes speech duration; browser speech-end-to-final is available only when the browser emits the speech-end event. Local speech-start is counted once per utterance. These are not acoustic end-to-end measurements.

```powershell
docker compose exec api python -m pytest -q -p no:cacheprovider
docker compose exec api python -m scripts.verify_stack --public-cache --ai-requests 4 --concurrency 4
```

Generated reports are in `evidence/`. Retrieval fusion is configurable with `RAG_RANKING_STRATEGY=adaptive` (default) or `rrf` in `.env`; recreate the API to change it. The isolated retrieval verifier compares four ranking approaches on 36 authored questions using identical privacy-projected queries. The live checks use the bundled policy fixtures; run them against that release. Optional isolated provider/retrieval and recorded audio evaluation: `docker compose exec api python -m scripts.verify_live --retrieval --audio evidence/fixtures/next-emi.webm`. The optional synthetic PDF generator uses host Python with ReportLab (`python -m pip install reportlab`); it is not required for runtime or testing. Regenerating fixtures changes their hashes and invalidates old reviewed overrides. The optional browser test uses host Python/Playwright/Chromium (`python -m tests.browser_smoke`). Test live microphone behavior manually with synthetic speech. Hosted audio cannot be anonymized before transmission. No real personal information should be used. Model fallback depends on configured `AI_FALLBACK_MODEL` availability.

## Architecture and operations

FastAPI, PostgreSQL, Qdrant, Redis, OpenTelemetry/Jaeger and Gemini. The backend keeps financial execution, authorization and private records separate from hosted inference. Public policy answers are versioned and cacheable; private account reads use live database state. See [architecture](docs/ARCHITECTURE.md), [editable diagrams](docs/architecture.drawio) and [coding-agent instructions](AGENTS.md).

Stop with `docker compose down` (preserves named volumes). Never use `down -v` unless intentionally deleting stored data. Customer chats are private PostgreSQL history (10 conversations, up to 50 turns each; user questions are minimized). Financial audit/idempotency records have separate retention. Shared database-backed rate limits protect login, API, chat, decisions, voice and operator mutations. Chat text is capped at 1,000 characters; normal mutation bodies at 16 KiB. The SQLite profile is for isolated tests. This single-host deployment is not a production cluster, enterprise IAM, or a production capacity benchmark.
