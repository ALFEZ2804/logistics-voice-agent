# livekit-ops-agent

## Qué es

Agente de voz para una empresa de logística ficticia. Consulta envíos, responde sobre procedimientos mediante RAG local y ofrece una web para llamadas por navegador.

## Stack y comandos

- Python 3.12 con `uv`, LiveKit Agents 1.6.8, Deepgram, Anthropic, ElevenLabs, FastAPI, Upstash Redis REST y BM25L.
- `uv run --no-sync ruff check --no-cache .`, `uv run --no-sync mypy` y las pruebas offline pasan el 9 de diciembre de 2026.
- El arranque local y los tests están en `README.md`. Los servicios web y worker se despliegan por separado según `DEPLOY.md`.

## Estructura

- `src/ops_agent/agent.py` arranca el worker de voz.
- `src/ops_agent/document_store.py` contiene el almacén Redis efímero y sus operaciones atómicas.
- `src/ops_agent/rag/documents.py` valida y fragmenta el texto extraído por página.
- `src/ops_agent/web/` contiene la API documental y la interfaz web.
- `src/ops_agent/rag/` y `data/docs/` contienen recuperación y corpus.
- `tests/` contiene pruebas unitarias y evaluaciones.
- `SPEC.md` define el alcance.

## Forma de trabajar

- Planifica cambios de varios archivos antes de editar.
- Consulta las skills `reading-livekit-docs` y `python-clean-async` cuando cambies el agente o su código Python. Verifica las API de LiveKit contra la versión instalada.
- Comprueba si ya existe una utilidad o dependencia adecuada antes de añadir otra.
- Revisa los cambios con `cold-reviewer` cuando aporte una revisión independiente. Usa `fresh-eyes-review` si falla un comportamiento esperado.
- Contrasta los comandos y la arquitectura de `README.md`, `DEPLOY.md` y `CLAUDE.md` con el código antes de actualizar la documentación. Mantén `CLAUDE.md` compatible sin duplicar decisiones.
- Revisa el diff preparado y pide confirmación antes de `git commit` o `git push`.

## Gotchas

- El árbol de trabajo contiene cambios locales en la web, el despliegue y el agente. Consérvalos y comprueba su estado antes de editar.
- En Windows, usa PowerShell para `uv`; Git Bash puede no encontrarlo.
- El worker de voz y la web son procesos separados.
- El runtime usa BM25L para evitar carga de embeddings durante el audio; los chunks documentales conservan página.
- La web solo expone `POST /api/documents` y `POST /api/calls`; los endpoints históricos de token/callback están cerrados.
- La API requiere Redis configurado y `{DEMO_REDIS_PREFIX}:control:enabled = 1`; el modo `console` histórico no depende de Redis.
- Las evaluaciones pueden llamar al LLM real si hay credenciales disponibles. Verifica su alcance antes de ejecutarlas.
- Nunca leas ni modifiques `.env` con valores reales. Usa `.env.example` para nombres de variables.
