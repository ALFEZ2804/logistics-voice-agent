# Recovery progress

## Baseline (2026-12-11)
- Local checkout: `codex/closed-domain-upload-ux` at `2e88f88`; six tracked files are already modified. Preserve these edits and the untracked user files.
- Git remote `ALFEZ2804/livekit-ops-agent` redirects to the canonical `ALFEZ2804/logistics-voice-agent`; `origin/main` is `0ded5f5`, matching production. Recovery branch: `codex/recovery-20261211` from `2e88f88`. A diff checkpoint is saved in ignored `work/recovery-baseline.patch`.
- Current Vercel project `rag-voice-agent` (`prj_qMOVU71mHn1Fja8hX5JqZCBZeWsN`) serves `logistics-voice-agent.vercel.app`, latest deployment `dpl_GoF6j3gTH9rnkDY6dygEZDbEx27V`. Its production environment-variable list is empty.
- Deployment timeline: the initial production deployment served `3e0f52d`; later production deploys served `6accc4b` (PR #2) and `0ded5f5` (PR #3). All are code changes; none can supply the missing production environment. No first bad application commit for the core outage is established.
- Connected Supabase account lists only `affiliate-program` and inactive `karumi-oficial`; no identified document-platform database. Do not write to either without evidence that it is the correct project.
- `rag-voice-agent.vercel.app` domain lookup returned 403 from Vercel; ownership unresolved.
- Local settings resolve LiveKit URL/key/secret and all voice provider fields, but no complete Supabase credentials. Local mode uses SQLite.

## Verified local runtime
- Outside the command sandbox, web on `127.0.0.1:18010` returned 200 for `/`, `/api/config`, `/api/sample` and sample PDF. Config reported library/calls/sample calls available. Worker registered as `ops-documents-local` on LiveKit Agents 1.6.8. The command sandbox blocked localhost and LiveKit DNS; this was not an application failure.
- An isolated disposable PDF passed reserve 201, upload 201/ready, list, preview 200 with matching bytes, call reservation 201 with token, sample call reservation 201, and deletion 202. Existing user PDFs were not touched.
- One live audio test connected and received the greeting. STT correctly transcribed the English question, but the Spanish sample PDF yielded 0 retrieved chunks and a documented abstention; no citation. First response audio started 1120 ms after the question. A same-language English PDF was prepared, but automatic approval review rejected a second provider call; audio/citation acceptance remains unverified.

## Confirmed defects and changes
- P1: landing errors were written into the hidden workspace, so failed entry clicks appeared inert. Added a visible landing status.
- P1: `/api/config` could advertise calls/uploads on Vercel when local mode would make `get_backend` reject them. Aligned availability with the backend and added regression coverage. Also validate the LiveKit URL scheme before advertising calls.
- P2 UX: removed environment-variable names from user-facing errors, hid the fixed three-source claim unless samples are ready, compacted the library error panel, hid irrelevant controls on library failure, and made disabled call CTA neutral.
- Independent read-only reviewer found the two P1 defects above; both were fixed.
- Quality gates after changes: 98 offline tests passed, 7 skipped; ruff, mypy (41 files), JavaScript syntax and `git diff --check` passed. Desktop UI was observed in the browser in normal and unavailable states; a requested 390 px viewport override did not take effect in the in-app browser, so mobile remains unverified.

## Production blockers
- `rag-voice-agent` Vercel project has **zero environment variables**. The connected Supabase account has no identified document project. No safe target for migrations, seeding or workers is established. Calls and uploads remain disabled in production.
- Vercel domain lookup and same-team CLI fallback both returned 403 for `rag-voice-agent.vercel.app`; do not reassign it without ownership evidence.
- Auto-review rejected `vercel_web_fetch_vercel_url` because it may create a temporary authenticated share link. Actual public production API response was not retrieved through that tool.
- Auto-review initially rejected the prepared Git commit because it did not treat the pasted request as explicit authorization under `AGENTS.md`; Alberto subsequently authorized commit, push and draft PR directly. He declined a second provider voice test, which remains pending.
- No Railway CLI was found. LiveKit Cloud lists one deployed agent `assistant-22db` (`CA_i7FNSKT79H8u`), version `hwxYVrCKQRya`, status `Sleeping`, deployed 2026-12-07; its compatibility with the current document flow is unverified. The local worker registration alone does not establish production readiness.

## Acceptance matrix
| Gate | Local | Production |
| --- | --- | --- |
| Both entry buttons | PASS | NOT TESTED |
| Sample PDFs ready/open | PASS | BLOCKED |
| Authorized private library | NOT TESTED (local mode has no Auth) | BLOCKED |
| Disposable upload ready | PASS | BLOCKED |
| Selection, preview, deletion | PASS (API; selection observed in UI) | BLOCKED |
| Call starts, worker joins | PASS | BLOCKED |
| Grounded answer with citation | BLOCKED (one wrong-language test abstained; second call rejected) | BLOCKED |
| Natural acknowledgment | NOT TESTED | BLOCKED |
| Repetition/context | NOT TESTED | BLOCKED |
| Out-of-domain refusal | NOT TESTED (unmatched query abstained) | BLOCKED |
| Spanish/English voice | NOT TESTED | BLOCKED |
| Tutor/exam/summary runtime | NOT TESTED | BLOCKED |
| Audio continuity | NOT TESTED | BLOCKED |
| English UI/error states | PASS (local desktop) | NOT TESTED |
| Desktop/mobile | PASS desktop; NOT TESTED mobile | NOT TESTED |

## Next
- Finish quality gates and responsive visual checks. Decide how to publish the recovery branch without merging while production prerequisites remain absent.
- Obtain access to the correct Supabase project and ingestion/voice hosting, and clarify ownership of the desired Vercel hostname. Then configure, seed and verify production end to end.
