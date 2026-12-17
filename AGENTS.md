# livekit-ops-agent

## Alcance vigente

Agente de voz documental genérico. La web ofrece un ejemplo de logística ficticia y una biblioteca privada por sesión anónima. La web admite consulta con citas. La consola histórica usa datos locales de logística.

## Stack y estructura

Python 3.12, `uv`, LiveKit Agents 1.6.8, FastAPI, Supabase REST/Auth/Storage, PostgreSQL con `pgvector`, `httpx`, BM25L y `pypdf`. La prueba privada usa Supabase local desechable con scripts/local.ps1 y OPS_LOCAL=1. Solo la demo vinculada usa Supabase compartido. `agent.py` arranca voz y `document_job.py` vincula la llamada al participante. `document_intent.py` planifica el turno con el LLM de la sesión, `document_queries.py` resuelve referencias al catálogo autorizado y `document_voice_agent.py` ejecuta la decisión y valida las citas. `library_store.py` encapsula Supabase, `ingestion.py` prepara el índice y `pdf_extract.py` extrae el texto en un proceso aislado. `web/` sirve API y estáticos, `supabase/migrations/` versiona SQL y `data/sample-logistics/` contiene fuentes ficticias.

## Comandos

En Vercel Production, FastAPI procesa los PDF tras la subida y recupera trabajos pendientes durante el sondeo de la biblioteca. El cron autenticado de `vercel.json` ejecuta la limpieza diaria. Ver `DEPLOY.md`. El perfil local conserva su worker de ingesta independiente.

Usa PowerShell y los comandos de `README.md`. Para la demo compartida ejecuta `uv run --no-sync python -m ops_agent.dev --linked --trace --port 8011`. `dev.py` registra un worker con nombre único y arranca la web en loopback. Solo admite reservas de prueba de la demo. No arranques ingesta, limpieza ni siembra en Supabase compartido. La prueba de subida privada y los tres procesos independientes corresponden al Supabase desechable. La suite offline excluye las evals de Anthropic del README. El nivel B documental se ejecuta explícitamente con `tests/live_demo.py`.

## Permisos y gotchas

Supabase es la persistencia documental; el bucket es privado, el registro público está desactivado y las filas privadas se autorizan por `owner_id`. Los documentos privados caducan a los 30 días por defecto. `DOCUMENT_CALLS_ENABLED` y `DOCUMENT_UPLOADS_ENABLED` son false por defecto. No leer ni modificar `.env`; usar `.env.example`. No hacer commit o push sin confirmación. Verificar la URL real tras desplegar.

Antes de cambios Python/LiveKit leer `python-clean-async` y `reading-livekit-docs`; si la documentación remota no responde, manda la API instalada. Antes de cerrar, ejecutar ruff, mypy, pruebas offline, `git diff --check`, revisión fría y coherence review.
