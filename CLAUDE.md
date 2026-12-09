# livekit-ops-agent

## Qué es
Demo de llamadas de voz sobre PDFs con **LiveKit Agents 1.6.8**. El navegador extrae texto por
página, la API prepara fragmentos efímeros en Upstash Redis y el worker consulta un índice BM25L
aislado por sala. El agente histórico de logística sigue disponible con `console`; la fuente de
verdad del flujo activo es `README.md` y `DEPLOY.md`, mientras `SPEC.md` conserva el histórico.

## Stack
- **CPython 3.12** (requires-python `>=3.11`), gestionado con **uv** (`uv.lock` commiteado).
- Voz: **livekit-agents 1.6.8** con extras `[deepgram,anthropic,elevenlabs]`
  (un solo paquete con extras, sin instalar el plugin Silero ONNX).
  STT Deepgram · LLM Anthropic/Claude · TTS ElevenLabs · VAD nativo local incluido por LiveKit (sin turn detector semántico).
- Config: **pydantic-settings 2.x** (`BaseSettings`) + **pydantic 2.x**. Estado efímero:
  **Upstash Redis REST**. Logging:
  **structlog**. RAG: **fastembed** (ONNX CPU, sin torch) + **numpy**, con
  **rank-bm25** como fallback determinista.
- Lint/format: **ruff**. Tipos: **mypy** (estable, config en `pyproject.toml`).
- Despliegue: web FastAPI en Vercel y worker administrado en LiveKit Cloud, con prefijos Redis
  separados por entorno (`Dockerfile.web` y `Dockerfile`).

## Comandos
Todo pasa por `uv run` (el entorno lo gestiona uv, no el Anaconda base). En **PowerShell**,
no en Git Bash (ver Gotchas).
```powershell
uv sync                          # instala deps del lock y crea .venv
uv run ops-agent console         # arranca en local (mic/altavoz). Fase 1.
uv run ops-agent dev             # worker contra LiveKit Cloud (fase 2, necesita LIVEKIT_*)
uv run ops-agent start           # igual que dev, sin hot-reload (worker persistente)
uv run pytest                    # evals + unit tests (sin audio)
uv run ruff check .              # lint
uv run ruff format .             # formato
uv run mypy                      # tipos (files = src, tests)
```

## Estructura
Solo lo no obvio:
- `src/ops_agent/agent.py` — **ÚNICA capa acoplada a LiveKit**: plugins, `OpsAgent`,
  `entrypoint(ctx)`, `AgentSession`, enganche de métricas, saludo directo por TTS,
  `main()->cli.run_app`. El
  mismo fichero corre en `console`/`dev`/`start` sin cambios de código.
- `src/ops_agent/config.py` — configuración tipada separada para LiveKit/worker y Redis demo.
  `LIVEKIT_AGENT_NAME` es común a firma y worker (default `assistant-22db`).
- `tools/shipments.py` y `rag/retriever.py` definen **Protocols**; el resto del código
  depende de la abstracción, no de la implementación. Hay dos retrievers tras el mismo
  Protocol: `Bm25Retriever` (runtime en voz) y `EmbeddingRetriever` (evaluación/uso offline).
- `data/` es contenido, no código: `shipments.json` (dataset fijo) y `docs/*.md` (corpus RAG).
- `src/ops_agent/web/` — servicio web (FastAPI) **aparte del worker**: `server.py` (endpoints
  `/api/documents` y `/api/calls` + sirve `static/`) y `static/` (landing: `index.html` +
  `pdf.js` + `styles.css` + `app.js` con el cliente de LiveKit). Se aloja
  como servicio separado del worker; los comandos están en `DEPLOY.md`.

Estado actual: **demo documental implementada; despliegue pendiente**. Hechos: `agent.py` (plugins + `OpsAgent` **con las
 tres tools registradas** + `AgentSession` con `AgentDeps` como `userdata` + `_build_deps`
[BM25 sin carga de inferencia en el camino de voz] +
saludo TTS sin LLM + preflight), `prompts.py`,
`observability/metrics.py` (`MetricsReporter`: línea `turn` por turno con latencias
STT/LLM/TTS y tokens + resumen al cierre), el dominio de envíos (`tools/shipments.py`) y el
RAG local (`rag/index.py` chunking por sección + `rag/retriever.py` con `Bm25Retriever` en
runtime y `EmbeddingRetriever` opcional tras el `Retriever` Protocol; abstención
por umbral vía `select_relevant`), las tres `@function_tool` (`lookup_shipment` / `search_docs`
/ `end_call` en `tools/agent_tools.py`) y `deps.AgentDeps` (`shipments` + `retriever` +
`settings`). `console` arranca la ida y vuelta STT→LLM→TTS con tools + RAG operativos.

Evals (`session.run` + `expect().judge`) en `conftest.py` + `test_uses_tool.py` /
`test_rag_answers.py` / `test_no_hallucination.py`: ejercitan el `OpsAgent` real en **modo
texto sin audio** (fixture `session`), con `AgentDeps` deterministas (dataset fijo +
`Bm25Retriever` offline) y asserts deterministas (tool llamada, campos exactos) junto a los
juzgados. Helpers de eventos en `tests/evalutils.py`. Usan el LLM real de Anthropic: si
`ANTHROPIC_API_KEY` no tiene valor en el `.env`, las evals se **saltan** (no fallan) para que
`uv run pytest` quede verde en CI/headless; con la clave puesta, corren y juzgan de verdad.

## Flujo de trabajo obligatorio
Aplícalo sin que Alberto lo pida. Trabaja solo y sin revisión humana.

### 1. Antes de escribir código — planificar
- Cambio que toca más de un fichero o introduce un concepto nuevo: modo plan antes de
  editar. Fixes de una línea: directos.

### 2. Antes de implementar una utilidad — comprobar que no existe ya
- Antes de escribir retries, parseo, validación, chunking, similitud, etc.: aplica
  `managing-dependencies`. Nunca cites un paquete sin verificar que existe y su versión.
- **Los símbolos de la API de livekit-agents (`AgentSession`, `@function_tool`,
  `cli.run_app`, `MetricsCollectedEvent`, `session.run`/`expect().judge`) se verifican
  contra la versión instalada (1.6.8) vía `context7`/introspección — NUNCA de memoria.**
  La API 1.x se mueve rápido.

### 3. Al escribir — el estándar de calidad
- Aplica la skill **`python-clean-async`**: tipos en las fronteras, errores propagados con
  contexto (nada de `except: pass`), **timeout explícito en toda llamada de red**, sin
  credenciales en el código.
- Debe quedar limpio: `uv run ruff check . && uv run mypy && uv run pytest` sin errores.

### 4. Antes de cada commit — revisión con contexto frío
- `/review-pr` sobre el `git diff` (funciona sin PR). Mínimo `silent-failure-hunter` y
  `code-reviewer`; si tocaste tipos o tests, añade `type-design-analyzer` y `pr-test-analyzer`.
- Si algo "debería funcionar y no funciona", usa `fresh-eyes-review`.
- **Verifica el artefacto, no solo el código**: tras cambiar `agent.py`, arranca de verdad
  `uv run ops-agent console` y mira que responde lo nuevo. Un build en verde puede seguir
  sirviendo lo viejo.
- Si el cambio movió ficheros, cambió el stack, añadió comandos o dejó código muerto,
  actualiza este CLAUDE.md en el **mismo commit**.
- **Pregunta antes de `git commit` y antes de `git push`.** Sin excepción.
- En los commits para Alberto, **NO** añadas `Co-Authored-By: Claude` ni atribución a IA.
  Mensajes en español.

## Gotchas
- **`uv` no venía instalado.** Se instaló con `pip install uv` (está en
  `C:\Users\ALBERTO\anaconda3\Scripts\uv.exe`). **Git Bash NO lo ve en PATH**; usa
  PowerShell (o la ruta completa) para cualquier comando `uv`.
- **`console` está deprecated en livekit-agents 1.6.8** (sugiere `lk agent console`). La
  SPEC exige `uv run ops-agent console` y funciona bien: es un WARNING, no un error. **No**
  migres a `lk agent console`.
- **VAD en Windows**: se deja que `AgentSession` use el VAD nativo local de LiveKit, sin
  prewarm ni descarga manual. No pasar `silero.VAD.load()`: el plugin ONNX se retrasó varios
  segundos en una llamada de Windows y bloqueó la transcripción.
- **Modelo de embeddings del RAG (fastembed)**: no se carga en el proceso de voz porque
  competía por CPU con el audio. El runtime usa BM25. Los tests del `EmbeddingRetriever`
  se saltan si el modelo no está cacheado. El umbral de coseno de abstención está calibrado en
  `DEFAULT_EMBEDDING_MIN_SCORE = 0.30` (cubiertas >~0.40, fuera de dominio <~0.14).
- **Claves del `.env`**: las de fase 1 (Deepgram/Anthropic/ElevenLabs) y las `LIVEKIT_*` están
  puestas en el `.env` local (gitignored; **nunca** se toca con herramientas ni se sube — ver
  `permissions.deny` global). Si faltara alguna, un preflight (`_check_phase1_credentials`)
  **falla al arrancar con un `RuntimeError` que la nombra** antes de que el plugin reviente con
  un error opaco. Nota: `Settings` acepta cadenas vacías en campos requeridos (son `str`
  válidos); por eso el preflight vive en `agent.py` y no en la validación de `config.py`.
- **Deepgram, doble nombre**: el canónico es `DEEPGRAM_API_KEY`; el código acepta
  `DEEPGRAM_KEY` como fallback (en Karumi la var se llamaba así).
- **hatchling** exige que exista `README.md` (campo `readme` del `pyproject.toml`) o el
  build del paquete falla. Layout `src/`: el paquete se declara en
  `[tool.hatch.build.targets.wheel] packages = ["src/ops_agent"]`.
- **mypy**: los overrides `ignore_missing_imports` de `livekit.*`/`fastembed.*`/`rank_bm25.*`
  cubren librerías sin stubs y no rompen el chequeo de nuestro código. numpy sí trae tipos
  (`numpy.typing.NDArray`), por eso las matrices del retriever van tipadas.

## No tocar
- `.env` — secretos reales, gitignored. Nunca lo commitees ni pegues sus valores en un chat.
- `SPEC.md` — fuente de verdad del alcance; no la reescribas al implementar.
- `uv.lock` — no lo edites a mano; se regenera con `uv lock` / `uv sync`.
- Modelos `*.onnx` descargados por los plugins — generados, gitignored.
