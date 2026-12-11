# Repository instructions

Servicing Studio: authenticated loan/card servicing with a deterministic financial engine, Gemini, public-policy RAG, and text/voice. Docker Compose is the deployment profile; SQLite and in-memory retrieval are isolated test adapters. See `README.md` for setup, `docs/ARCHITECTURE.md` for design, and `docs/PERFORMANCE.md` for measured evidence and limitations.

## Work rules

- Inspect `git status --short` and relevant source/tests before editing. Preserve existing user changes. Make the smallest coherent diff; preserve the responsibility-based package layout and avoid gratuitous abstraction.
- Keep Python functions readable, typed at new interfaces, and focused on one responsibility. Avoid compressed multi-statement lines in new code. Keep browser code dependency-free; preserve API contracts and DOM IDs unless updating all consumers together.
- Use existing services and adapters. No new package, service, model or paid dependency without a concrete need and explicit approval. Never read, print, copy or commit `.env` secrets.
- Do not delete volumes, reset customer records, run `docker compose down -v`, flush Redis globally, rewrite Git history, commit, push, or execute live financial mutation checks unless explicitly requested.
- Keep customer-facing wording natural, with accurate privacy and non-live-account disclosures. Do not claim real banking integration, guaranteed privacy or verified production capacity.

## Where to edit

`app/main.py` owns HTTP/WebSocket transport and composition. The intent router belongs to `app/ai/`; packages use explicit imports and do not re-export old flat modules. `app/core/config.py` resolves the repository root for assets and configuration.

| Change | Source of truth / entry point |
| --- | --- |
| UI text, layout, styling | `app/static/index.html`, `app/static/style.css`; behavior in `app/static/app.js` |
| Microphone consent, streaming and playback | `app/static/app.js`, `app/static/pcm-worklet.js`, `app/voice/live_voice.py`, voice routes in `app/main.py` |
| Greeting, thanks, service messages | Admin `/ops/knowledge` → Service messages; `app/retrieval/release.py` validates aliases against the bounded social vocabulary shown in the editor; `app/ai/router.py` routes them. Bundled defaults: `app/retrieval/service_messages.json`. |
| Policy content, extraction, approved answers | `knowledge/` bundled baseline; `app/retrieval/extraction.py` for local extraction/quality, `publication.py` for releases; operator `/ops/knowledge` |
| RAG, ranking, index and retrieval cache | `app/retrieval/knowledge.py`, `app/retrieval/chunking.py`, `app/infrastructure/services.py`, `scripts/ingest.py` |
| Public answer cache and coalescing | `app/infrastructure/answer_cache.py`, `app/infrastructure/services.py` |
| Intent, planning, model fallback and verification | `app/ai/router.py`, `app/ai/intent.py`, `app/ai/dialogue_state.py`, `app/ai/assistant.py`, `app/ai/model_provider.py` |
| Privacy and output checks | `app/security/privacy.py`, `app/security/guardrails.py`, `app/ai/assistant.py` |
| Financial tools and confirmation | `app/servicing/workflows/loan.py`, `app/servicing/workflows/card.py`, `app/servicing/workflows/shared.py`, `app/core/contracts.py`, `app/servicing/engine.py` |
| Request limits / abuse protection | `app/security/limits.py`, `app/main.py`, `compose.yaml` |
| Saved conversation history | `app/infrastructure/history.py`, `app/servicing/engine.py`, `app/static/app.js` |
| Account persistence, schema, sessions | `app/infrastructure/store.py`, `app/infrastructure/postgres.py`, `app/servicing/engine.py` |
| HTTP/WS contracts, config, deployment | `app/main.py`, `app/core/config.py`, `.env.example`, `compose.yaml`, `Dockerfile` |
| Metrics and tracing | `app/core/telemetry.py`; private `app/operations/dashboard.py` at `/ops/`, Jaeger at `127.0.0.1:16686` |
| Operator access and customer API projection | `app/security/operator.py`, `app/main.py`; never expose the operator key to browser code |

| Source-derived catalog and support contacts | `app/retrieval/catalog.py`, `contacts.py`; source files in `knowledge/`, reviewed overrides in `reviewed_policy.json`. |

## Non-negotiable invariants

- Derive customer identity from the authenticated session, not user text or model output. Scope reads and writes to that identity. Store money in integer minor units; no model-generated account values.
- Models select allowed reads only. Financial mutations require explicit intent, a session-owned proposal, confirmation, transactional locking and replay/idempotency checks. Never bypass these for a faster demo.
- Keep provider calls outside financial write transactions; use bounded timeouts, retries and fallback. Invalid plans or unsupported answers must fail safely. Preserve useful deterministic reads when AI is unavailable.
- Treat user input, all uploaded documents and model output as untrusted. Apply outbound minimization, approved-document checks, evidence validation and final delivery checks. Never send account records or secrets to providers; raw hosted microphone audio is the disclosed exception and must require consent. Use only synthetic data.
- Share-cache only eligible standalone public policy references; never personal responses, balances, raw prompts or authorization state. Revalidate references against the current release. Do not broaden eligibility via fuzzy matching or strip numbers/negation to manufacture cache hits.
- Policy edits use an operator draft, reviewed public-content approval, validation and indexing before atomic publication. Do not mutate an active release, bypass approvals, or delete the release volume. Keep the bounded rollback list and archive older entries without deleting pinned data or shared vector collections online. Conversational turns and policy reads pin their active release; financial decisions execute the stored proposal independently of policy availability. Keep distinct corpus, vector, policy and publication identities; policy references change with reviewed metadata, not message-only releases. only approved topic vocabulary extends outbound query projection. Preserve versioned retrieval/answer keys; never approve a changed document blindly. Bind extraction sidecars to source hashes; generate topics locally, keep exact answer approval explicit, and flag failed or uncertain extraction. Do not send raw documents/images to a hosted parser or silently drop unreadable pages. Service-message edits use a dedicated operator-only save endpoint and immutable settings release. They leave document drafts untouched and preserve vector and policy-answer cache versions. Document publication carries forward the latest active messages. Keep aliases restricted to conversational vocabulary and replies free of private data and financial promises. Preserve existing live releases when changing bundled fixtures. The generated catalog and extraction sidecars must not be tracked; rebuild bundled metadata from trusted source files during startup. Keep explicitly reviewed answer overrides bound to their original source bytes. Resolve support contacts only from approved, labelled public document declarations, retain provenance, reject conflicting roles, and remove addresses from hosted text. Never add a hardcoded support address to application logic or browser code.
- Keep conversation history private and scoped by authenticated customer; never replay historical action controls. Preserve shared admission limits on HTTP and WebSocket paths, body bounds before JSON parsing, and fail-closed security counters. New document chunks must retain exact normalized source spans and complete coverage; do not silently omit unreadable pages.
- Keep secrets, prompt bodies, private identifiers and raw audio out of logs, shared cache and telemetry. Use existing trace IDs and safe numeric metrics. Customer access must not grant operator access. `OPS_PASSWORD` is a local operator-only secret; `POSTGRES_PASSWORD` is an independent database secret. No committed defaults. Rotate the PostgreSQL role when changing an existing volume.

## Verification and handoff

Run from the repository root (PowerShell or shell):

```sh
docker compose up --build -d
docker compose ps -a
docker compose exec api python -m pytest -q -p no:cacheprovider
```

- For cache/retrieval/AI changes, run `docker compose exec api python -m scripts.verify_stack --public-cache --ai-requests 4 --concurrency 4` when live quota use is authorized. Never add `--mutations` without approval. Reports are in `evidence/`; keep generated reports out of Git unless explicitly selected and sanitized.
- Use `tests/test_financial_actions.py` for execution/replay, `test_dialogue.py` for context, `test_ai_planning.py` for planning, `test_retrieval.py` for retrieval, `test_security.py` for privacy and isolation, and `test_voice.py` for audio transport. Shared fixtures and HTTP helpers live in `tests/conftest.py` and `tests/support.py`. Add focused regression tests for behavior changes.
- `scripts/verify_live.py` uses isolated fixtures; hosted audio/retrieval consumes quota. `tests/browser_smoke.py` needs host Playwright/Chromium and uses isolated local fixtures. Real microphone/interrupt behavior needs manual browser verification. Do not install tools silently.
- Inspect `git diff --check` and the final diff. Update existing README/architecture/draw.io only when relevant. Keep performance evidence in `docs/PERFORMANCE.md`; use `scripts.release_evidence` to aggregate only allowed numeric fields from successful live reports. Do not commit raw reports. Report changed files, commands actually executed, measured results, and any unverified behavior. If asked to inspect only, do not edit or run tests.

- Compound read/policy questions: `app/ai/compound.py` and `Engine.compound_chat`; max three explicit parts, no mixed mutations, one scoped transaction and idempotent turn. Keep original input gate and outbound projection; do not stream unchecked model output. `tests/test_dialogue.py` exercises HTTP/WS, isolation, fallback and action guards.

- Acceptance boundaries: parse monetary values as integer paise from an unambiguous full command; reject multiple amounts, negation and hypothetical mutations. Use the latest relevant workflow context, not accumulated unrelated topics. Keep support/crisis responses local; the example support address is not monitored. Voice uses one mic/X control, bounded continuous capture and interruption cancellation. Never execute a decision from a transcript; keep the on-screen confirmation control.

- Service-message editing opens a separate page with its own save/reset controls and active-release concurrency check. Speech recognition variants may be resolved only for bounded read-only loan queries; never normalize monetary commands. The synthetic audio verification must still assert the expected due tool and seeded data; retain safe failure diagnostics instead of skipping failed checks.

- Dialogue follow-ups: `app/ai/conversation.py` and `Engine.context_snapshot` retain only bounded semantic markers. An explicit payment reference can prepare the current next EMI only after the immediately preceding successful standalone due read in the same conversation/workflow. Never reuse an amount from history or execute a proposal from a transcript. Invalid monetary expressions require clarification; local identity/currency/help replies must not invent lender details. Keep context-payment tests for both channels and conversation isolation.

- Keep `/api/live` dependency-free and `/api/ready` restricted to essential storage and valid local knowledge; report optional vector/cache failures as degraded in `/api/health`. Persist proposal conversation scope independently of visible history; omitted or mismatched scope must not authorize confirmation or reuse payment context.

- Voice UI: prepare the audio worklet concurrently with permission, retain the ready handshake before sending PCM, and display verified voice replies without text animation. Prefer installed local English voices for private responses, keep the selected voice for the session, verbalize email punctuation without altering the displayed address, and make approval guidance conditional on a visible proposal; never send private account text to hosted speech. Browser performance measures contain stage timings only. Scoped read-only follow-ups and current-policy recaps must not create payment authority or cross conversation boundaries.

- Preserve the shared `is_followup` predicate and explicit workflow selection before scoped context retrieval. Keep the read-only planner contract strict; do not relax payment parsing for paraphrases. `RAG_RANKING_STRATEGY` selects adaptive or equal-weight RRF; cache identity includes the strategy. Evaluate against identical projected queries; the challenge set is authored and no accuracy gain is implied. Voice metrics use a session-local turn ordinal and one speech-start sample per utterance; interim-to-final is not acoustic latency.
