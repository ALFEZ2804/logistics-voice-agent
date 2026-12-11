# Recovery progress

## Baseline (2026-12-11)
- Local checkout: `codex/closed-domain-upload-ux` at `2e88f88`; six tracked files are already modified. Preserve these edits and the untracked user files.
- Git remote `ALFEZ2804/livekit-ops-agent` redirects to the canonical `ALFEZ2804/logistics-voice-agent`; `origin/main` is `0ded5f5`, matching production. Recovery branch: `codex/recovery-20261211` from `2e88f88`. A diff checkpoint is saved in ignored `work/recovery-baseline.patch`.
- Current Vercel project `rag-voice-agent` (`prj_qMOVU71mHn1Fja8hX5JqZCBZeWsN`) serves `logistics-voice-agent.vercel.app`, latest deployment `dpl_GoF6j3gTH9rnkDY6dygEZDbEx27V`. Its production environment-variable list is empty.
- Deployment timeline: the initial production deployment served `3e0f52d`; later production deploys served `6accc4b` (PR #2) and `0ded5f5` (PR #3). All are code changes; none can supply the missing production environment. No first bad application commit for the core outage is established.
- At baseline, the connected Supabase account listed only `affiliate-program` and inactive `karumi-oficial`; neither was an identified document-platform database.
- `rag-voice-agent.vercel.app` domain lookup returned 403 from Vercel; ownership unresolved.
- Local settings resolve LiveKit URL/key/secret and all voice provider fields, but no complete Supabase credentials. Local mode uses SQLite.

## Verified local runtime
- The previous effective `.env` values were `DOCUMENT_LOCAL_MODE=false`, `DOCUMENT_UPLOADS_ENABLED=false`, `DOCUMENT_CALLS_ENABLED=false` and dispatch `assistant-22db`; these explain failures when launching without the README's terminal overrides. The ignored `.env` now persists `true` for the three flags and `ops-documents-local` for both processes; existing credentials and documents were preserved. All three sample PDFs exist on disk. Local SQLite requires no Supabase or ingestion worker.
- Web and worker were restarted with the plain `uv run --no-sync` commands (no temporary environment overrides). `/api/config` reports library/calls/uploads enabled, `/api/sample` reports the three PDFs ready, and LiveKit registered `ops-documents-local` in EU West B.
- Outside the command sandbox, web on `127.0.0.1:18010` returned 200 for `/`, `/api/config`, `/api/sample` and sample PDF. Config reported library/calls/sample calls available. Worker registered as `ops-documents-local` on LiveKit Agents 1.6.8. The command sandbox blocked localhost and LiveKit DNS; this was not an application failure.
- An isolated disposable PDF passed reserve 201, upload 201/ready, list, preview 200 with matching bytes, call reservation 201 with token, sample call reservation 201, and deletion 202. Existing user PDFs were not touched.
- The first live audio test connected and received the greeting. STT correctly transcribed the English question, but the Spanish sample PDF yielded 0 retrieved chunks and a documented abstention; no citation. First response audio started 1120 ms after the question. Alberto later authorized necessary live tests. A second call with a same-language English PDF and question connected, heard the greeting, retrieved two chunks, produced the correct answer (fifteen days after delivery), emitted a page 2 citation and audio after 2725 ms. The disposable PDF was deleted. A third call transcribed `Can you hear me?`, emitted audio after 850 ms and the worker logged `Yes, I can hear you. What would you like to ask?`; the generic test script exited with an assertion because it requires a citation even for non-documentary acknowledgments. Interruption and subjective audio quality remain unverified.

## Confirmed defects and changes
- P1: landing errors were written into the hidden workspace, so failed entry clicks appeared inert. Added a visible landing status.
- P1: `/api/config` could advertise calls/uploads on Vercel when local mode would make `get_backend` reject them. Aligned availability with the backend and added regression coverage. Also validate the LiveKit URL scheme before advertising calls.
- P2 UX: removed environment-variable names from user-facing errors, hid the fixed three-source claim unless samples are ready, compacted the library error panel, hid irrelevant controls on library failure, and made disabled call CTA neutral.
- Independent read-only reviewer found the two P1 defects above; both were fixed.
- Quality gates after changes: 98 offline tests passed, 7 skipped; ruff, mypy (41 files), JavaScript syntax and `git diff --check` passed. Desktop UI was observed in the browser in normal and unavailable states; a requested 390 px viewport override did not take effect in the in-app browser, so mobile remains unverified.

## Production blockers
- Alberto authorized a new Supabase project in `ALFEZ2804's Org` (`lwdczodbrovsvaatkesr`) and `eu-west-1` after the cost quote returned $0/month. Project `rag-voice-agent` (`lnczdocrckxdvouujbzi`) is `ACTIVE_HEALTHY`. All six repository migrations were applied; their remote history was aligned to the repository timestamps. Six public tables have RLS enabled, the `voice-documents` bucket is private and PDF-only, and Supabase security/performance/health checks returned no warnings. No sample documents or users are present yet.
- Vercel Production now has the Supabase URL and publishable key, the matching LiveKit URL/key/secret, and a newly generated HMAC secret. The three secrets are scoped to Production as sensitive variables; their values were never printed. `DOCUMENT_LOCAL_MODE=false`, `DOCUMENT_CALLS_ENABLED=false` and `DOCUMENT_UPLOADS_ENABLED=false` were reverified after an unexpected observation of `true` in the project configuration. The Supabase server secret is still missing: the connector does not expose it and the Dashboard requires Alberto to sign in. Ingestion also lacks a configured OpenAI key and confirmed persistent host. Calls and uploads remain disabled in production.
- A later production deployment `dpl_kFT4uQTUGT1Nepuuiqvu9q5QtFM7` still serves `0ded5f5` but includes the new non-secret environment. Actual public HTTP checks returned `/api/config` 200 with `library_available=false`, `calls_enabled=false`, `uploads_enabled=false`; `/api/sample` 200 with `sample_available=false`; and the static `entregas.pdf` 200. This is a confirmed backend configuration failure, not a missing static PDF.
- The new Supabase database currently has 0 Auth users, documents, pages and Storage objects. `pgvector` 0.8.2 is installed; 17 public indexes and five document functions exist. All six application tables have RLS, no browser-role table grants, and the bucket is private. The public Auth settings endpoint reports `disable_signup=false`, contrary to the intended invite-only policy; this must be changed in the Dashboard before inviting testers. No private-library or ingestion runtime check has passed.
- Vercel domain lookup and same-team CLI fallback both returned 403 for `rag-voice-agent.vercel.app`; do not reassign it without ownership evidence.
- Auto-review rejected `vercel_web_fetch_vercel_url` because it may create a temporary authenticated share link. Actual public production API response was not retrieved through that tool.
- Auto-review initially rejected the prepared Git commit because it did not treat the pasted request as explicit authorization under `AGENTS.md`; Alberto subsequently authorized commit, push and draft PR directly. A later request authorized necessary provider voice tests; the second test passed locally as recorded above.
- No Railway CLI was found. LiveKit Cloud lists one deployed agent `assistant-22db` (`CA_i7FNSKT79H8u`), version `hwxYVrCKQRya`, status `Sleeping`, deployed 2026-12-07; its secrets listing is empty. Its compatibility with the current document flow is unverified. The local worker registration alone does not establish production readiness.

## Acceptance matrix
| Gate | Local | Production |
| --- | --- | --- |
| Both entry buttons | PASS | NOT TESTED |
| Sample PDFs ready/open | PASS | BLOCKED |
| Authorized private library | NOT TESTED (local mode has no Auth) | BLOCKED |
| Disposable upload ready | PASS | BLOCKED |
| Selection, preview, deletion | PASS (API; selection observed in UI) | BLOCKED |
| Call starts, worker joins | PASS | BLOCKED |
| Grounded answer with citation | PASS (English PDF, correct answer, page 2 citation, audible track) | BLOCKED |
| Natural acknowledgment | PASS (worker transcript and audio; generic citation assertion fails) | BLOCKED |
| Repetition/context | NOT TESTED | BLOCKED |
| Out-of-domain refusal | NOT TESTED (unmatched query abstained) | BLOCKED |
| Spanish/English voice | NOT TESTED | BLOCKED |
| Tutor/exam/summary runtime | NOT TESTED | BLOCKED |
| Audio continuity | NOT TESTED | BLOCKED |
| English UI/error states | PASS (local desktop) | NOT TESTED |
| Desktop/mobile | PASS desktop; NOT TESTED mobile | NOT TESTED |

## Next
- Draft PR #4 is open from `codex/recovery-20261211`; its code change at `03973e6` passed GitHub Tests and its Vercel preview was `READY`. Documentation was updated at `9b099b1`. The PR is not merged and production still serves `0ded5f5`.
- Alberto must sign in to the Supabase Dashboard so the server secret and Auth registration settings can be configured without sending credentials through chat. Then configure the remaining secrets in the appropriate hosts, seed the three sample PDFs, deploy ingesta and voz, redeploy web, and verify the actual production URL end to end. Resolve ownership of the desired Vercel hostname separately.
- Interruption, subjective audio quality and mobile visual check remain pending. Alberto supplied an email for an invited Auth test account, but Dashboard authentication is still needed before the invite.
