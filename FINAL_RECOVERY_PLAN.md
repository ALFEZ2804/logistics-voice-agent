# FINAL RECOVERY PLAN — Logistics Voice Agent

Audit date: 2026-12-11 (Europe/Madrid). Auditor model: Muse Ember 1.1 Free.
Real GitHub repo: `ALFEZ2804/logistics-voice-agent` (local remote URL still says
`livekit-ops-agent.git`; GitHub redirects — cosmetically wrong, functionally OK).
Local checkout: `C:\Users\ALBERTO\livekit-ops-agent` (Windows, PowerShell, `uv`, Python 3.12).

This document is the single handoff for the implementation session. It supersedes
`RECOVERY_PROGRESS.md` (keep that file as history; append outcomes, do not rewrite).

---

## A. Executive summary

The application code is largely sound: offline suite passes (105 passed, 3 live-eval
files excluded), ruff and mypy are clean, and a real local voice call works when
question language matches PDF language. The product "does not work" for the user
because of five compounding causes, none of which is a core voice-pipeline bug:

1. **Production was never actually configured or redeployed.** The live Vercel
   deployment (`dpl_kFT4uQTUGT1Nepuuiqvu9q5QtFM7`, created 2026-12-11 00:45) predates
   the LiveKit/HMAC env vars added ~01:10, captured a wrong flag snapshot
   (`DOCUMENT_LOCAL_MODE=true`, calls on), and `SUPABASE_SECRET_KEY` has **never**
   been set on Vercel. Result: `/api/config` → `library_available:false`,
   `/api/sample` → `sample_available:false`, `POST /api/calls` → `call_unavailable`,
   `GET /api/documents` → `403 local_only`. Every production entry point is dead.
2. **No production voice worker exists for the document flow.** LiveKit Cloud has one
   agent, `assistant-22db` (`CA_i7FNSKT79H8u`): an Agent-Builder deployment from
   2026-12-07, status `Sleeping`, **zero secrets**. It cannot claim document calls
   (no Supabase key, no provider keys, delegates-era code). `lk agent list/secrets/status`
   verified 2026-12-11.
3. **The production sample corpus was never seeded** (0 ready sample documents in
   Supabase), so the public demo has no sources even if the backend were reachable.
4. **Local cross-language retrieval silently abstains.** Local mode uses BM25L only
   (`local_document_store.py:_search`). Commit `35d87db` (2026-12-10 23:34) changed the
   sample suggested questions and titles to English while the sample PDFs are Spanish.
   Lexical overlap for *"What is the deadline for requesting a return?"* against the
   Spanish chunks is zero → the agent abstains. Reproduced both offline (0 hits) and in a
   live call (`outcome:"abstain", chunks:0`). This is the user-visible local regression:
   the demo "worked" before the English-UI change because sample questions were Spanish.
   Spanish question → answered with page-2 citation (verified live). English *attempts*
   question → answered only because numerals/codes (`24`, `INC-DAN-02`) overlap.
5. **Zombie processes and wrong-project links make "local" mean three different apps.**
   Two stale uvicorn servers from 2026-12-10 20:07/20:08 still listen on port 3000
   serving pre-redesign code (`/api/config` there lacks `sample_calls_enabled` etc.);
   the working servers (started 2026-12-11 01:02) listen on 8010. The repo `.vercel/`
   link points at the **old** Vercel project `livekit-ops-agent`
   (`prj_X92ivJ9DzrHQNI2VTxtjFpWdXlUP`), whose site returns `{"detail":"Not Found"}` for
   `/api/config` — and 404s at `rag-voice-agent.vercel.app` belong to nobody on this team
   (`X-Vercel-Error: DEPLOYMENT_NOT_FOUND`; `vercel domains inspect` → no access).
   The preferred URL must be dropped; `https://logistics-voice-agent.vercel.app/` is the
   production URL.

**Recovery strategy (no rewrite):** (1) fix the one real code defect (local
cross-language fallback) plus three small hardening fixes; (2) finish the already-built
infrastructure — Supabase secret key + signup policy (dashboard), seed the sample,
deploy the existing Python worker to LiveKit Cloud with real secrets, add the missing
Vercel env var, **redeploy** (env changes do not apply retroactively); (3) decide the
ingestion host explicitly (Railway) or ship the labeled fallback in §J. Verify on the
real URLs with real voice calls, not diffs.

---

## B. Verified baseline (2026-12-11, this audit)

### Git
- Branch `codex/recovery-20261211` @ `4492c39` (= PR #4 head, OPEN, DRAFT, MERGEABLE,
  checks green). `main`/`origin/main` @ `0ded5f5` (PR #3 merged). Production serves
  `0ded5f5`, **not** PR #4 (PR #4 changes: `03973e6` readiness/error alignment + docs).
- Working tree: 2 modified files, whitespace-only (`sample_corpus.py`,
  `tests/test_document_local.py`, one trailing blank line each — verified via
  `git diff --numstat` `0 1`). Untracked: `.agents/`, `HANDOFF.md`, `PLAN_TUTOR_VOZ.md`,
  `skills-lock.json`. **Preserve all of this; do not discard.**
- Last known working revision for the *Spanish* demo: `29653dc` lineage with Spanish
  sample questions. Suspected regression commit for the reported breakage: `35d87db`
  (English sample manifest, see A.4), compounded by UI redesign `f388230`/`2e88f88`.

### Local runtime (reproduced)
- Processes: stale ×2 on :3000 (2026-12-10 20:07–20:08, old code) → both entry points
  dead (`SAMPLE SOURCES UNAVAILABLE`, library `Library setup required`).
  Current ×1 web + ×1 worker on :8010 (2026-12-11 01:02, `ops-agent dev`,
  `LIVEKIT_AGENT_NAME=ops-documents-local`, `DOCUMENT_LOCAL_MODE=true` in `.env`):
  `/api/config` all-enabled, `/api/sample` available, library lists 3 ready user PDFs.
- Isolated audit stack (web :18020 + worker `audit-docs-20261211`, temp SQLite, own
  dispatch name; tore down after): browser sample call EN — greeting OK;
  "How many delivery attempts…?" → answered, citation Entregas p2, first audio 1984 ms;
  "What is the deadline for requesting a return?" → **abstain, 0 chunks** (worker log);
  "What is the capital of France?" → abstain (correct); ES return question → answered,
  Devoluciones p2, 1868 ms. Offline retrieval probe on temp SQLite: EN return 0 hits,
  ES return 4 hits p2-first, EN attempts 2 hits incl. correct p2, out-of-domain 0 hits.
- Tests: `pytest -q --ignore=<3 live-eval files>` → **105 passed**. ruff clean, mypy clean (41 files).
- Playwright 375/1024/1440: no horizontal body scroll, no truncated titles; **375px hero
  text overlaps** (see D-13). Console clean on both entry points.

### Production (https://logistics-voice-agent.vercel.app — deployment `dpl_kFT4uQTUGT1Nepuuiqvu9q5QtFM7`, 0ded5f5)
- `GET /api/config` 200: `library_available:false`, `calls_enabled:false`
  (`library_unavailable`), `uploads_enabled:false`. `GET /api/sample` 200:
  `sample_available:false`, `sample_error_code:"sample_unavailable"`.
- `POST /api/calls {source:sample}` → 503 `call_unavailable` "Falta la configuración de LiveKit."
- `GET /api/documents` → 403 `local_only` (deployment captured `DOCUMENT_LOCAL_MODE=true`).
- Static `/`, `/app.js`, `/examples/entregas.pdf` → 200 (HIT cache). PDFs exist; backend is the failure.
- Vercel project `rag-voice-agent` (`prj_qMOVU71mHn1Fja8hX5JqZCBZeWsN`), team
  `alfez2804s-projects`. Env vars (Production only, verified via CLI from a temp link):
  `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `LIVEKIT_URL`, `LIVEKIT_API_KEY`,
  `LIVEKIT_API_SECRET`, `DOCUMENT_IP_HMAC_SECRET`, `DOCUMENT_LOCAL_MODE=false`,
  `DOCUMENT_CALLS_ENABLED=false`, `DOCUMENT_UPLOADS_ENABLED=false`.
  **Missing: `SUPABASE_SECRET_KEY`, `LIVEKIT_AGENT_NAME`.** No Preview-scoped vars.
- `https://rag-voice-agent.vercel.app/` → 404 `DEPLOYMENT_NOT_FOUND`, domain not owned
  by this team. **Abandon this URL.**
- `https://livekit-ops-agent.vercel.app/` (old project) → `/api/config` 404 `{"detail":"Not Found"}`.

### Supabase (project `rag-voice-agent`, ref `lnczdocrckxdvouujbzi`, `https://lnczdocrckxdvouujbzi.supabase.co`)
- Reachable with the publishable key. `GET /auth/v1/settings` → **`disable_signup:false`**,
  `mailer_autoconfirm:false` (public signup OPEN — contradicts invite-only design).
- Anon REST on `documents` → 42501 permission denied (grants correct). RPC probes with
  publishable key: all six app functions exist (PGRST202 without params; 42501 with
  params) → migrations through `202612100001` are applied, including
  `call_document_catalog`, `call_document_matches`. Bucket `voice-documents` is created
  by migration `202612090001_documents.sql:85` (private, 10 MiB, PDF-only) — applied,
  but content (rows/objects) unverified from anon; service-role check is task T5.
- Schema not yet seeded: `sample_unavailable` = query OK, <3 ready sample rows.

### LiveKit Cloud (project `p_3v09asagh5i`, `wss://voice-agent-0umm3gin.livekit.cloud`, `lk` 2.20.2)
- One deployed agent: `assistant-22db` (`CA_i7FNSKT79H8u`), us-east, version
  `hwxYVrCKQRya` (2026-12-07), attributes `{"agent_builder_version":"abv_2yw2f6c5fne"}`,
  status **Sleeping**, `lk agent secrets` → **empty**. This is a no-code Builder agent;
  it is not running this repo's code and has no credentials.
- Local dev workers register fine in EU West B as `ops-documents-local` /
  `audit-docs-20261211` (Agents 1.6.8) — credentials and pipeline work locally.
- Plan (Build, $0): includes **1 agent deployment**, 1000 session-minutes; cold scale-to-zero
  adds ~10–20 s on first call. The Builder agent occupies the single deployment slot.

### Tooling present/absent on this machine
Present: `uv`, `gh` 2.91, `vercel` 58.5.1 (logged in as `alfez2804`), `lk` 2.20.2, `docker` 27.5, `npx`.
Absent: `supabase` CLI, `railway` CLI. (Supabase work = dashboard + REST/RPC probes; no CLI needed.)

---

## C. Architecture map (actual)

```
Browser (web/static: index.html + app.js + styles.css, CDN livekit-client 2.26.3, supabase-js 2.120.0)
  │  GET /api/config, /api/sample        POST /api/documents, /complete, /retry, DELETE, /file
  │  POST /api/calls {source,document_ids,mode,language} → {url,token,call_id,max_call_seconds:240}
  ▼
FastAPI (src/ops_agent/web/server.py) — Vercel Function (pyproject [tool.vercel] entrypoint) or uvicorn local
  │  get_backend(): DOCUMENT_LOCAL_MODE ? LocalDocumentStore(SQLite, loopback+non-Vercel only)
  │                               : SupabaseLibrary (REST/Auth/Storage via httpx, service key server-side)
  │  sample calls need DOCUMENT_IP_HMAC_SECRET scope; quotas enforced in SQL reserve_call
  ▼
LiveKit room `web-docs-<hex>` (JWT 60 s, dispatch metadata {v:2,kind:"documents",call_id}, agent_name=LIVEKIT_AGENT_NAME)
  ▼
Voice worker (agent.py entrypoint → document_job.py claim → document_voice_agent.py llm_node)
  │  STT Deepgram nova-3 → per-turn: retrieve → Anthropic (JSON answer+citation_ids, validated) → ElevenLabs TTS
  │  citations via text stream `documents.citations.v1`; greeting via session.say after mic-track subscribed
  │  local retrieval: BM25L (local_document_store._search)      prod retrieval: HybridRetriever (OpenAI vector + SQL RRF ≥0.4)
  ▼
Providers: Deepgram, Anthropic (claude-haiku-4-5 default), ElevenLabs (ES Álvaro/flash_v2_5, EN env), OpenAI embeddings (prod only)

Ingestion (prod only): ops-agent-ingest (ingestion.py) polls Supabase RPC claim_ingestion →
  download Storage object → pypdf extract subprocess (pdf_extract.py limits 10MiB/60pp/160k chars/512 chunks)
  → OpenAI text-embedding-3-small 1536d batches of 64 → RPC finish_ingestion (pages+chunks+ready, lease-guarded)
  seed-sample: same path inline for the 3 PDFs in web/static/examples/.
Local mode: upload POSTs PDF to FastAPI, extraction+chunking inline, BM25 index stored as JSON in SQLite. No ingestion worker, no Auth.
Console (historical, untouched): `ops-agent console` OpsAgent + BM25 over data/docs + shipments tools.
```

Key files: `web/server.py` (API+JWT), `local_document_store.py`, `library_store.py`
(SupabaseLibrary), `document_job.py`, `document_voice_agent.py` (737 lines, turn engine),
`document_queries.py` (catalog/conversation intents), `ingestion.py`, `pdf_extract.py`,
`rag/{documents,embeddings,hybrid,retriever,index}.py`, `config.py`, `agent.py`,
`supabase/migrations/*.sql` (6), `tests/` (12 files).

---

## D. Defect register

Severity: P0 = product does not work · P1 = incorrect/security/deploy reliability ·
P2 = maintainability/important UX · P3 = polish.

### D-01 · P0 · Production deployment has incomplete/stale env snapshot; backend unreachable
- **Evidence:** §B production probes (`library_available:false`; `/api/documents` 403
  `local_only`; `/api/calls` 503 `call_unavailable`) vs `vercel env ls` (no
  `SUPABASE_SECRET_KEY`; LiveKit/HMAC vars created ~01:10, deployment 00:45).
- **Files:** Vercel project settings (no repo file); `web/server.py:get_backend` (79–86),
  `config` (157–200) behave correctly given the env they captured.
- **Root cause:** env vars added after the deployment was built; Vercel binds env at
  deploy time. Missing secret key is permanent until added. Previous sessions verified
  the *project* env list, not the *deployment's* effective config.
- **Fix:** T5+T7+T10 (add secret, align flags, redeploy, verify `/api/config` fields).
- **Regression risk:** none (config only). **Verification:** curl checks in §H.

### D-02 · P0 · No code-based voice worker deployed; only a secret-less Builder agent
- **Evidence:** `lk agent list` (assistant-22db, 2026-12-07, Builder attributes),
  `lk agent secrets` empty, `lk agent status` Sleeping.
- **Files:** `agent.py:main/entrypoint` (correct local code), `Dockerfile` (worker image),
  `config.py:20` default dispatch name ties web to this dead agent.
- **Root cause:** worker was only ever run locally (`ops-agent dev`); LiveKit Cloud
  deployment step never executed.
- **Fix:** T6. **Risk:** Build plan = 1 deployment; may need to delete Builder agent first.
- **Verification:** `lk agent status` Active + real prod call (§H).

### D-03 · P0 · Production sample corpus never seeded
- **Evidence:** prod `/api/sample` → `sample_available:false`/`sample_unavailable`;
  `library_store.py:147-153` requires all 3 `sample_key` rows `ready`.
- **Files:** `ingestion.py:seed_sample` (100–123) exists and is synchronous — never run against prod.
- **Fix:** T8. **Risk:** low; idempotent, hash-guarded (`sample_has_changed` on drift).
- **Verification:** `/api/sample` → `sample_available:true`.

### D-04 · P0 · Local retrieval is lexical-only → cross-language questions abstain
- **Evidence:** offline probe EN return = 0 hits (ES = 4 hits, p2 first); live audit call
  EN return → worker log `outcome:"abstain", chunks:0`; EN attempts answered only via
  numeral overlap. `local_document_store.py:331` `select_relevant(Bm25Retriever(...), query, 12)`;
  tokenizer `rag/retriever.py:_tokenize` (stopwords ES+EN, no translation/stemming).
- **Root cause:** `35d87db` switched sample questions/titles ES→EN; BM25 has no
  cross-lingual bridge. Production path already has one (OpenAI embeddings + SQL `≥0.4`
  semantic branch) — local path never got its `EmbeddingRetriever`.
- **Fix:** T2 (BM25 primary, cached fastembed fallback on zero hits).
- **Risk:** first-use model download latency; false positives on out-of-domain (guarded by
  existing 0.20 cosine floor + new test). **Verification:** §H local gate L2/L3.

### D-05 · P0 · Wrong/stale local servers and wrong Vercel project link
- **Evidence:** PIDs 12396/27576 trees listening :3000 since 2026-12-10 20:07 serving old
  `/api/config` shape; `.vercel/project.json` → `prj_X92ivJ9DzrHQNI2VTxtjFpWdXlUP`
  (old project; its `/api/config` 404s).
- **Root cause:** previous sessions started servers on assorted ports (3000/8010/18010)
  and linked the temp dir to the new project instead of the repo.
- **Fix:** T1. **Risk:** killing PIDs is user-machine state only. **Verification:** §H L1.

### D-06 · P1 · Dispatch-name default silently targets the dead Builder agent
- **Evidence:** `config.py:20` `DEFAULT_LIVEKIT_AGENT_NAME="assistant-22db"`;
  `_agent_name_default_if_blank` (50–56) maps blank→default; `tests/test_config.py:136,145,154,160-163`
  assert it; `.env.example:29` says `ops-documents`; Vercel has no `LIVEKIT_AGENT_NAME`.
- **Root cause:** two authorities (code default vs example file) disagree; blank env is
  silently "valid".
- **Fix:** T3 (code default → `ops-documents`, update tests, set env explicitly everywhere).
- **Risk:** low; console mode unaffected (name unused there). **Verification:** test_config + §H.

### D-07 · P1 · Worker/web Docker CMD re-syncs dev deps at container start
- **Evidence:** `Dockerfile:26` `CMD ["uv","run","ops-agent","start"]` after
  `uv sync --frozen --no-dev`; same in `Dockerfile.web:21`. Verified via uv docs
  (Context7): the `dev` dependency group is synced by default on `uv run`.
- **Root cause:** image built `--no-dev`, runtime `uv run` re-syncs dev group → slow/fragile
  cold start in LiveKit Cloud/Railway, possible failure without network.
- **Fix:** T3 (`uv run --no-sync …`). **Risk:** none if `.venv` from build is present (it is).
- **Verification:** `docker build` + run ingest/worker smoke in T6/T9.

### D-08 · P1 · Citation publication hangs on exact text equality; interrupted streamed answers lose citations
- **Evidence:** `document_voice_agent.py:731`
  `item.text_content != pending.text` → drop (no publish, no state advance);
  `PERFORMANCE_PROGRESS.md:7` independently found heard-but-uncited streamed sentences on interrupt.
- **Root cause:** pending text reconstructed by Python (`answer + " "`, 533–539) must byte-match
  LiveKit's recorded ChatMessage; any whitespace normalization silently loses citations *and*
  exam/tutor state transitions (all inside the same guard, 733–745).
- **Fix:** T4 (whitespace-normalized comparison; on interrupt with already-spoken sentences,
  still publish citations but do not advance study state).
- **Risk:** medium-low; covered by `tests/test_document_voice.py` patterns. **Verification:** unit tests + live interrupt check §H.

### D-09 · P1 · `llm_node` reads only the last user ChatMessage
- **Evidence:** `document_voice_agent.py:280-291` (first reversed match).
- **Root cause:** if STT emits two consecutive user items (split utterance, endpointing),
  earlier text is dropped from question/context.
- **Fix:** T4 (join trailing consecutive user messages). **Risk:** low.
- **Verification:** unit test with two consecutive user messages.

### D-10 · P1 · Supabase public signup is enabled (invite-only design violated)
- **Evidence:** live `GET /auth/v1/settings` → `"disable_signup":false`.
- **Files:** dashboard setting only; intended policy in `AGENTS.md:17`, `SPEC.md`.
- **Fix:** T5 (dashboard). **Risk:** none for existing users. **Verification:** re-GET settings.

### D-11 · P1 · Vercel install command references nonexistent `requirements.txt`
- **Evidence:** `vercel project inspect rag-voice-agent` → Install Command
  ``pip install -r requirements.txt``; `Test-Path requirements.txt` → False. Deployments
  succeed via the pyproject `[tool.vercel]` entrypoint detector, so this is latent fragility.
- **Fix:** T7 (commit `uv export` requirements.txt or clear the install command; prove with a preview deploy).
- **Risk:** touching build config — gate on preview deployment success. **Verification:** §H P1.

### D-12 · P1 · No persistent ingestion host in production (private uploads would queue forever)
- **Evidence:** no Railway service/CLI found; `ingestion.py:run_worker` must run 24/7;
  `DEPLOY.md:14` already prescribes Railway but it was never provisioned.
- **Fix:** T9 (Railway) **or** fallback F1 (§J) — explicit user decision, do not silently pick.
- **Verification:** §H P6 (upload → ready) if enabled.

### D-13 · P2 · Mobile hero overlaps at ≤700px
- **Evidence:** Playwright 375px screenshot: `.hero h1` collides with `.hero__side` paragraph.
  `styles.css:1570` sets `.hero{grid-template-columns:minmax(0,1fr) minmax(280px,.72fr)}`
  *after* the ≤700px block (1614 sets only `display:grid`) — later equal-specificity rule wins.
- **Fix:** T3 (single-column override inside the later ≤700px media block). **Verification:** screenshots 375/1024/1440.

### D-14 · P2 · Frontend defaults to Spanish call language inside an English UI
- **Evidence:** `app.js:58` `language:"es"`, `app.js:1484` `setLanguage("es")`,
  `index.html:163` ES preselected; UI copy + sample questions are English.
- **Fix:** T3 (default `en`; update both preselected states). **Risk:** minimal.
- **Verification:** browser check §H.

### D-15 · P2 · Privacy page is Spanish placeholder text in an English product
- **Evidence:** `web/static/privacidad/index.html` (Spanish, "el operador debe publicar…").
  `SPEC.md` requires operator identity/legal basis before opening to third parties.
- **Fix:** T12 (translate; operator data must come from the user — placeholder remains until then, labeled).
- **Verification:** page renders; no claim of completeness without user data.

### D-16 · P2 · Process gotchas that burned previous sessions (document, don't code around)
- Env changes require redeploy (D-01). Static assets versioned by `?v=ops-redesign-20261210-1`
  (`index.html:12,253`) — bump on any JS/CSS change or users keep stale bundles (CDN HIT ~1h observed).
- `app.js:215-218` caches `/api/config` for the tab lifetime — reload after redeploys.
- Do **not** run `vercel env pull` in repo root: it overwrites `.env.local` (currently only
  `VERCEL_OIDC_TOKEN`) and invites secret-file confusion. The app reads `.env` (local) or
  process env (deployed) only — `config.py:37-43`.
- `lk agent rollback` instant rollback is paid-plan only; on Build, redeploy previous code.
- **Fix:** T12 doc updates. **Preliminary fix also in T1:** relink `.vercel` to `rag-voice-agent`.

### D-17 · P3 · CI has no lint/type gate; local `.env` carries stale legacy Supabase vars
- **Evidence:** `.github/workflows/tests.yml` runs only `uv run pytest -q`;
  local `.env` has `SUPABASE_URL` (old project `hcydoyltomckuvgcevyw`) + `SUPABASE_KEY`
  (name never read by `DocumentSettings`, which wants `SUPABASE_SECRET_KEY`/`SUPABASE_PUBLISHABLE_KEY`).
- **Fix:** T12 (optional CI lint job; comment/clean `.env` Supabase lines — user machine file, ask first).

### Verified non-defects (do not "fix")
Voice pipeline (Deepgram→Anthropic→ElevenLabs, VAD turn handling, `preemptive_generation`
off for documents, 240 s deadline, greeting-after-subscribe race guard in
`document_job.py:225-235`), citation validation (IDs resolved server-side, quantity check),
SQL RLS/grants (anon denied everywhere probed), quota RPCs, PDF limits/extraction subprocess,
local upload→ready→search→delete flow (API-probed in prior session + library observed here),
offline tests/ruff/mypy. `0ded5f5`→PR branch diff is additive; no regression in core logic found.

---

## E. Ordered implementation tasks

Conventions: PowerShell from repo root. "User" = Alberto in a dashboard. **Never paste
secret values into chat, commits, or tracked files.** Secrets travel only:
dashboard → host env UI, or dashboard → user's own terminal process env / temp file
outside the repo (deleted after use). Commit/push only with explicit authorization
(`AGENTS.md:17`); PR #4 authorization does not extend automatically — ask once, get a yes.

### T1 · P0 · Clean local state: kill stale servers, relink Vercel project
- **Depends on:** nothing. **User interaction:** approve killing PIDs.
- **Actions:**
  1. Stop the two :3000 trees (PIDs 12396/27576 and children, started 2026-12-10) — close their terminals or `Stop-Process`. Keep the :8010 pair (01:02) or restart both fresh with README commands.
  2. `vercel link --project rag-voice-agent` in repo root; confirm `.vercel/project.json` → `prj_qMOVU71mHn1Fja8hX5JqZCBZeWsN`.
  3. Confirm exactly one web (`127.0.0.1:8010`) + one worker (`ops-agent dev`) listening; `.env` has `DOCUMENT_LOCAL_MODE=true`, `DOCUMENT_UPLOADS_ENABLED=true`, `DOCUMENT_CALLS_ENABLED=true`, `LIVEKIT_AGENT_NAME=ops-documents-local` (already true — verify, don't rewrite credentials).
- **Expected:** `curl http://127.0.0.1:8010/api/config` shows all-enabled shape (§H L1).
- **Rollback:** n/a (process state). **Tests:** §H L1.

### T2 · P0 · Local cross-language retrieval fallback (code)
- **Depends on:** T1. **Files:** `src/ops_agent/local_document_store.py` (`_search` 315–356,
  class `__init__` 34–35), `tests/test_document_local.py`.
- **Instructions:**
  1. Keep BM25 (`B25Retriever` + `select_relevant`) as primary.
  2. If BM25 yields no relevant chunks, fall back to `rag.retriever.EmbeddingRetriever`
     (fastembed multilingual model, existing `DEFAULT_EMBEDDING_MIN_SCORE=0.20`) over the
     same authorized chunk set. Cache retrievers on the store instance keyed by a hash of
     the serialized chunks (web and worker are separate processes; each caches its own).
     Construction/Model errors (`RuntimeError`) → return `[]` (abstain), never raise into the turn.
  3. Reuse the existing page-cap loop; set `semantic_score` (not `lexical_score`) for embedding hits.
  4. Add tests: EN return question over sample corpus → hits include `devoluciones.pdf` p2;
     out-of-domain EN question ("capital of France") → `[]`; ES questions unchanged.
- **Expected:** §H L2/L3 pass; first cross-language call may be slow (model download) — subsequent fast.
- **Tests:** `pytest tests/test_document_local.py tests/test_retriever.py -q` + full offline suite.
- **Rollback:** revert the single commit; BM25-only behavior returns.
- **Note:** do not touch production SQL path (cosine ≥0.4 already cross-lingual — verify in T10).

### T3 · P0/P1/P2 · Small config & front-end fixes (code, one commit each if preferred)
- **Depends on:** T1 (parallel with T2). **Files:**
  - `src/ops_agent/config.py:20,50-56` → `DEFAULT_LIVEKIT_AGENT_NAME = "ops-documents"`
    (match `.env.example:29`); keep blank→default behavior. Update
    `tests/test_config.py:136,145,154,160-163` expectations.
  - `Dockerfile:26` → `CMD ["uv","run","--no-sync","ops-agent","start"]`;
    delete `Dockerfile.web` after `rg Dockerfile.web` shows zero references (Vercel uses
    pyproject entrypoint; Railway uses root Dockerfile).
  - `src/ops_agent/web/static/app.js:58,1484` → default language `en`;
    `index.html:163-164` → English button preselected (`is-active`, `aria-pressed="true"`).
  - `styles.css` inside the later `@media (max-width:700px)` block (near 1670) add
    `.hero { grid-template-columns: 1fr; }`.
  - Bump `?v=` in `index.html:12,253` (e.g. `ops-redesign-20261211-1`) — mandatory for JS/CSS changes.
- **Expected:** §H L4 (375px screenshot clean), config tests green.
- **Rollback:** per-commit revert. **Tests:** offline suite + browser screenshots.

### T4 · P1 · Citation/state robustness in the turn engine (code)
- **Depends on:** T2 (same file family; do after). **Files:** `document_voice_agent.py`
  (`on_conversation_item` 726–761, `llm_node` 280–291), `tests/test_document_voice.py`.
- **Instructions:**
  1. Join trailing consecutive user ChatMessages before taking `question`.
  2. Compare pending vs recorded text whitespace-normalized (`" ".join(x.split())`).
  3. If a streamed `ask` turn was interrupted but sentences were already spoken and cited,
     still publish citations; do not advance exam/tutor transitions (keep current guard for state).
- **Expected:** existing 345-line voice test file stays green; new tests for (1)(2) and interrupted-stream publish.
- **Rollback:** revert commit. **Risk:** touch nothing in `_stream_answer` validation logic.

### T5 · P0 · Supabase dashboard completion (user)
- **Depends on:** nothing (parallel). **User interaction:** signed-in dashboard session required; values entered by user only.
- **Actions (project `rag-voice-agent` / `lnczdocrckxdvouujbzi`):**
  1. Authentication settings: disable "Allow new users to sign up" (match D-10 evidence).
  2. Storage: confirm bucket `voice-documents` exists, private (migration created it).
  3. Settings → API: reveal/copy the **service role secret** (`SUPABASE_SECRET_KEY` candidate) — to be pasted by the user directly into Vercel (T7), LiveKit secrets (T6), and ingestion env (T9). Never into chat/git.
  4. Create one invited Auth user for evaluator acceptance (email from user; auto-confirm).
- **Expected:** `GET /auth/v1/settings` → `disable_signup:true`. **Rollback:** re-enable toggle (not recommended).

### T6 · P0 · Deploy voice worker to LiveKit Cloud (infra)
- **Depends on:** T3 (Dockerfile fix), T5 (secret key). **User interaction:** approvals; secret values typed by user.
- **Actions:**
  1. `lk agent list` — confirm only Builder `assistant-22db` exists. On Build plan (1 deployment), delete it first (dashboard Agents page or CLI per `lk agent --help` — verify subcommand, don't guess) **or** create the code agent if the CLI allows replacing it.
  2. In repo root: `lk agent config` (generates `livekit.toml`; commit it — it is not in `.dockerignore`), choose dispatch name **`ops-documents`**.
  3. Build a temp secrets file **outside the repo** (e.g. `%TEMP%\lk-secrets.env`, deleted after) with only:
     `ANTHROPIC_API_KEY, DEEPGRAM_API_KEY, ELEVENLABS_API_KEY, ELEVENLABS_VOICE_ID, ELEVENLABS_MODEL, SUPABASE_URL, SUPABASE_SECRET_KEY, OPENAI_API_KEY, DOCUMENT_LOCAL_MODE=false, LIVEKIT_AGENT_NAME=ops-documents`
     (values from user's own `.env`/dashboards; ES voice/model default in code — set explicitly only if overriding Álvaro default).
     Then `lk agent create --secrets-file=<temp>` or `lk agent update-secrets --secrets-file=<temp> --overwrite` (per `lk agent create --help`; CLI copies all except `LIVEKIT_*`, which the platform injects).
  4. `lk agent deploy` (root `Dockerfile`, CMD fixed in T3). Watch build via `lk agent status`.
  5. `lk agent secrets` (names only) to confirm all keys present; delete temp file.
- **Expected:** deployment Active; dispatch name exactly `ops-documents`; cold start ≤ ~20 s tolerated by frontend 60 s agent timer.
- **Rollback:** redeploy previous commit (no instant rollback on Build); Builder agent cannot be restored by rollback — it was useless, acceptable.
- **Alternative:** GitHub Action `livekit/deploy-action@v2.12.2` with `SECRET_LIST` (docs verified) — only if user prefers CI deploys; not required for deadline.

### T7 · P0 · Vercel env completion + build-command hygiene (infra)
- **Depends on:** T5 (secret), T6 (dispatch name final). **User interaction:** paste secret in dashboard/CLI prompt.
- **Actions:**
  1. Add to Production (dashboard or `vercel env add … production` with user-entered value): `SUPABASE_SECRET_KEY`, `LIVEKIT_AGENT_NAME=ops-documents`.
  2. Verify existing `LIVEKIT_API_KEY` id matches `lk project list` (masked `APIMqtbm…`/`APIJ6UG…` — there are two keys on the project; ensure Vercel uses the same project `voice-agent-0umm3gin`, key pair complete). Replace if mismatched.
  3. Keep for now: `DOCUMENT_LOCAL_MODE=false`, `DOCUMENT_CALLS_ENABLED=false`, `DOCUMENT_UPLOADS_ENABLED=false`.
  4. Build hygiene (D-11): generate `requirements.txt` via `uv export --format requirements-txt --no-hashes -o requirements.txt` and commit it, **or** clear the install command in project settings. Prove with a Preview deployment before touching Production.
- **Expected:** project env list = 11 vars; preview `/api/config` shape sane.
- **Rollback:** remove added vars; redeploy previous deployment.

### T8 · P0 · Seed production sample corpus
- **Depends on:** T5 (secret), OPENAI_API_KEY available to the seeding process. **User interaction:** enter creds in own terminal.
- **Actions:** in a fresh PowerShell, set process env only (never write to repo files):
  `SUPABASE_URL`, `SUPABASE_SECRET_KEY`, `OPENAI_API_KEY` (prod values), then
  `uv run --no-sync ops-agent-ingest seed-sample`.
  (Process env overrides `.env` in pydantic-settings; ensure `DOCUMENT_LOCAL_MODE` unset/false in that shell.)
- **Expected:** command exits 0 (it raises unless all 3 sample docs `ready`); prod
  `GET /api/sample` → `sample_available:true`.
- **Rollback:** n/a (idempotent; `sample_has_changed` guards drift). **Tests:** §H P2.

### T9 · P1 · Ingestion hosting decision (user) — Railway or fallback F1
- **Depends on:** T5. **User interaction:** explicit yes/no on Railway cost (~Hobby credit plan; confirm current pricing in Railway dashboard before creating — do not assume free).
- **If Railway:** new service from this repo, root `Dockerfile`, **Start Command override**
  `uv run --no-sync ops-agent-ingest run`, envs `SUPABASE_URL`, `SUPABASE_SECRET_KEY`,
  `OPENAI_API_KEY`, `DOCUMENT_LOCAL_MODE=false`; no public domain/port; memory ≥512 MiB.
  Verify with a disposable upload (T11) reaching `ready`.
- **If declined:** adopt fallback **F1** (§J): production uploads stay disabled; do not
  flip `DOCUMENT_UPLOADS_ENABLED`. Record the decision in `RECOVERY_PROGRESS.md`.
- **Rollback:** stop/delete service; uploads remain disabled.

### T10 · P0 · Merge, deploy, enable calls (release)
- **Depends on:** T2–T8 (+T9 if uploads desired later). Order in §I.
- **Actions:** push branch → PR #4 checks green → merge to `main` → Vercel production
  deploy (git integration) → verify §H P1/P2 on the real URL → set
  `DOCUMENT_CALLS_ENABLED=true` (Production) → **redeploy** → verify `/api/config` →
  `calls_enabled:true, sample_calls_enabled:true` → real browser voice call §H P3.
- **Contingency (only if prod EN sample question abstains):** measure semantic scores;
  if lexical branch misses and cosine <0.4, lower threshold via **new migration**
  replacing `search_call_chunks` (`0.4`→`0.30`), redeploy worker-agnostic (SQL only),
  retest including out-of-domain abstention. Do not tune blind.
- **Rollback:** Vercel → previous deployment `Promote`; set `DOCUMENT_CALLS_ENABLED=false` + redeploy.

### T11 · P1 · Production library acceptance (needs T9 for uploads)
- **Depends on:** T5 (invited user), T10. **Actions:** sign in as invited user; if uploads
  enabled: upload disposable text PDF → `ready` → ask question → citation opens correct
  page → delete → row/object gone after cleanup cycle. Isolation: second account (or anon)
  GET document/file → 404/401. If F1: verify uploads hidden/disabled message and library
  sign-in still works; label custom-docs-in-prod as not in this release.
- **Rollback:** delete test docs via UI.

### T12 · P2 · Docs & hygiene (same commits where possible)
- Update `RECOVERY_PROGRESS.md` (append outcomes per gate), `README.md` gotchas
  (kill :3000 zombies; repo `.vercel` must link `rag-voice-agent`; redeploy-after-env;
  bump `?v=`; `lk agent dev` deprecation note), `DEPLOY.md` (dispatch `ops-documents`),
  translate `privacidad/index.html` (operator fields from user; keep honest placeholder
  line until supplied). Optional CI lint/type job (D-17). Ask before editing local `.env` legacy lines.

---

## F. Cleanup plan (allowlist only — evidence required per item)

| Item | Action | Evidence / safety |
|---|---|---|
| `Dockerfile.web` | Delete | No references expected — verify `rg -n Dockerfile.web` first; Vercel uses `pyproject.toml:[tool.vercel]`; prod Function built without it (§B). |
| `livekit.toml` | **Add** (generated T6) | Required by `lk agent` CLI; keep committed. |
| `HANDOFF.md`, `PLAN_TUTOR_VOZ.md` | Keep untracked, never commit | Already excluded via `.vercelignore`/`.dockerignore`; HANDOFF flagged sensitive historically. |
| `RECOVERY_PROGRESS.md` | Keep; append, don't delete | Historical evidence chain; FINAL plan supersedes as instruction. |
| fastembed/`EmbeddingRetriever`/`SwitchableRetriever` | **Keep** | Become load-bearing in T2; used by tests today. |
| `ARCHITECTURE_AUDIT.md`, `PERFORMANCE_PROGRESS.md`, `DOCUMENT_LIMITS_AUDIT.md` | Keep | Portfolio evidence; referenced by README. |
| Whitespace-only diffs (`sample_corpus.py`, `test_document_local.py`) | Include in next commit or leave | Verified blank-line only; either is safe. |
| `supabase/.branches`, `supabase/.temp` | Leave (gitignored) | Local CLI state, already ignored. |
| Old Vercel project `livekit-ops-agent` | Leave untouched | Deleting projects is out of scope; just stop linking/deploying to it (T1). |
| `data/local-demo.sqlite3` gitignore line | Leave | Harmless stale ignore. |

Explicitly **not** cleanup targets: `document_voice_agent.py` streaming/citation machinery,
SQL migrations (additive only), console `OpsAgent` path.

## G. Environment & deployment matrix (names only — no secret values)

Legend: ✓ set · ✗ missing · — not required · `false/true` = non-secret flag value.

| Variable | Local (.env) | Vercel Production | LiveKit agent secrets | Ingestion (Railway) |
|---|---|---|---|---|
| `LIVEKIT_URL/KEY/SECRET` | ✓ (wss voice-agent-0umm3gin) | ✓ (verify key id, T7) | injected by platform | — |
| `LIVEKIT_AGENT_NAME` | `ops-documents-local` | ✗ → set `ops-documents` (T7) | `ops-documents` (T6) | — |
| `SUPABASE_URL` | stale old host (unused in local mode) | ✓ `lncz…bzi` | → set (T6) | → set (T9) |
| `SUPABASE_PUBLISHABLE_KEY` | ✗ (local mode: not needed) | ✓ | — | — |
| `SUPABASE_SECRET_KEY` | ✗ (`SUPABASE_KEY` legacy name unread) | **✗ → set (T7)** | → set (T6) | → set (T9) |
| `OPENAI_API_KEY` | ✗ (not needed local) | — | → set (T6) | → set (T9) |
| `ANTHROPIC/DEEPGRAM/ELEVENLABS_*` | ✓ | — | → set ELEVENLABS_* incl. `VOICE_ID`,`MODEL` (T6) | — |
| `DOCUMENT_LOCAL_MODE` | `true` | `false` | `false` | `false` |
| `DOCUMENT_CALLS_ENABLED` | `true` | `false` → `true` at T10 | — | — |
| `DOCUMENT_UPLOADS_ENABLED` | `true` | `false` (public demo; `true` only post-T9) | — | — |
| `DOCUMENT_IP_HMAC_SECRET` | — (local IP scope) | ✓ | — | — |
| `DOCUMENT_LOCAL_DB` | `work/documents.sqlite3` | — | — | — |

Preview env: none defined. If preview deploys are used for T7 verification, scope test vars to Preview only; never point Preview at prod Supabase silently. Production URL: `https://logistics-voice-agent.vercel.app/` (drop `rag-voice-agent.vercel.app`, D-16/B).

## H. Acceptance tests (gates — all must pass, in order)

### Local gates
- **L1 Process/config:** one web :8010 + one worker; `curl /api/config` →
  `library_available:true, calls_enabled:true, sample_calls_enabled:true, uploads_enabled:true`;
  `/api/sample` → `sample_available:true`. No listener on :3000 from this project.
- **L2 Sample voice EN:** browser → Logistics Demo → English → Start conversation;
  ask *"What is the deadline for requesting a return?"* → spoken answer citing
  Devoluciones **page 2**; citation "Open" opens PDF at `#page=2`. Ask attempts question → Entregas p2.
- **L3 Abstention ES+EN:** *"What is the capital of France?"* / ES equivalent → abstention, zero citations.
- **L4 Custom doc:** upload disposable text PDF → `ready` → select → ask known fact → correct page citation → delete → gone after refresh. Deselect-exclusion: ask about excluded doc's unique fact → abstention.
- **L5 Modes:** Tutor gives hint without revealing, then solution on request/2nd attempt; Exam asks → answer → verdict with citation → next question on request. (Smoke-level, one exchange each.)
- **L6 UX:** 375/1024/1440 screenshots: no hero overlap, no body h-scroll, titles fully readable, call start/hangup work by keyboard; interruption (barge-in) does not wedge the call.
- **L7 Offline suite:** `pytest` (README command) + ruff + mypy + `git diff --check` all green.

### Production gates (real URL, after T10)
- **P1 Config:** `curl https://logistics-voice-agent.vercel.app/api/config` →
  `library_available:true, calls_enabled:true, sample_calls_enabled:true, uploads_enabled:false`
  (or `true` only under T9-live), `supabase_url` = `lncz…bzi`.
- **P2 Sample:** `/api/sample` → `sample_available:true, sample_error_code:null`.
- **P3 Voice:** browser (HTTPS) sample call EN return question → answer + Devoluciones p2 citation + PDF opens at page 2; ES repeat of same → Spanish answer/voice; out-of-domain → abstention. First call may take ~20 s (cold start) — acceptable if agent connects within frontend 60 s timer.
- **P4 Auth:** invited user can sign in; signup disabled (`disable_signup:true`); wrong-password error shown inline; sign-out returns to login.
- **P5 Access control:** anonymous `GET /api/documents` → 401; second user → documents 404 (IDs not enumerable in UI).
- **P6 Uploads (only if T9 Railway live):** disposable PDF → `ready` within ~1 min → question+citation → delete → storage object removed after cleanup.
- **P7 Mobile:** 375px production screenshot: hero clean, sample call startable from mobile bar.

## I. Release plan

1. **Branch:** implement T2–T4 on `codex/recovery-20261211` (PR #4). Keep user whitespace diffs; commit only with authorization.
2. **Infra before merge where independent:** T5 (dashboard), T6 (LiveKit deploy), T7 (Vercel env) can proceed in parallel with coding.
3. **Merge:** PR #4 → `main` (CI `Tests` + Vercel checks must be green). Git-integration production deploy triggers automatically.
4. **Seed:** T8 after `SUPABASE_SECRET_KEY` is live on Vercel (seed itself uses process env; order flexible, but verify P2 before enabling calls).
5. **Enable:** flip `DOCUMENT_CALLS_ENABLED=true` → redeploy → P1–P5 gates. Uploads (`DOCUMENT_UPLOADS_ENABLED=true`) only after T9 + P6.
6. **Rollback points:** Vercel previous deployment (promote) for web; redeploy previous commit for LiveKit worker; env flag flips for calls/uploads. DB migrations are additive/replace-function only — no down-migration needed for code rollback to `0ded5f5`/`4492c39` (all RPC signatures used by old code retained).
7. **Post-release:** port 3000 zombies stay dead; record gate results in `RECOVERY_PROGRESS.md` appendix; update README/DEPLOY per T12 in the same release train.

## J. Portfolio release scope

**Essential (deadline tomorrow):** local custom-document agent fully working (upload→voice→citations, EN+ES); production sample demo working end-to-end on
`https://logistics-voice-agent.vercel.app/` (seeded, EN+ES, citations, tutor/exam smoke);
invited-user sign-in with signup closed; clean 375/1024/1440 screenshots; tests green.
This alone is a complete, honest portfolio story.

**Optional (only after essentials pass):** production private uploads via Railway (T9/P6);
interruption-citation polish (T4.3); CI lint/type gates; `requirements.txt` build hygiene
if preview proves it needed; privacy-page operator details; custom domain.

**FALLBACK RELEASE F1 (explicit, if Railway is declined or blocked):** Production =
sample demo only (`DOCUMENT_UPLOADS_ENABLED=false`); custom documents are a **local-mode**
feature, labeled as such in the UI/README ("documentos propios solo en local; en producción
solo la demo logística"). Do not silently ship queued-forever uploads. The UI already
supports this state (`uploadsOff` notice) — no code change needed beyond keeping the flag off.

## K. Handoff instructions for the implementation session

**Read first:** this file, then `AGENTS.md`, `README.md`, `DEPLOY.md`, `RECOVERY_PROGRESS.md`.
Do not redo the audit; do not redesign. Execute in this exact order:

`T1 → T2 ∥ T3 → T4 → (T5 ∥ T6 ∥ T7 infra) → T8 → T9 decision → T10 → T11 → T12`

**Checkpoints (stop and report if any fails):**
- **CP1 (after T2):** local EN return question answers with Devoluciones p2 citation (L2).
- **CP2 (after T6):** `lk agent status` Active, dispatch `ops-documents`, secrets names complete.
- **CP3 (after T8+T10 deploy):** prod `/api/config` = P1 expected JSON **and** `/api/sample` available.
- **CP4 (after enabling calls):** real HTTPS browser call, EN + ES, citations open correct pages (P3).

**Hard constraints:**
- No secrets in chat, git, tracked files, or screenshots. Temp secrets file lives outside the repo and is deleted (T6).
- Never `git reset --hard` / discard; the 2 whitespace diffs + untracked files are the user's.
- Env change ⇒ redeploy ⇒ re-verify by curl/browser on the real URL (diffs prove nothing — D-01/D-16).
- Bump `?v=` asset version for any JS/CSS change (T3).
- Repo `.vercel` must link `rag-voice-agent` before any `vercel deploy` from root (T1).
- Only port **8010** locally (README); kill :3000 zombies first (T1).
- Ask before: commits/pushes beyond existing authorization, deleting the Builder LiveKit agent, Railway spend, editing local `.env`.
- Dashboard-only blockers (Supabase signup toggle, secret reveal, invited user, Vercel secret paste, LiveKit/Railway creation) → give the user exact clicks; you cannot do them from the repo.

**Definition of done:** §H gates L1–L7 and P1–P5 (+P6/P7 if T9 live) pass on the real
URLs, `RECOVERY_PROGRESS.md` appendix records results, and the final message states —
in Spanish, ≤250 words — root causes fixed, gate outcomes, any F1 fallback in effect,
and the production URL verified working.
