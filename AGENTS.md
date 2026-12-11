# livekit-ops-agent

## Alcance vigente

Agente de voz documental genérico. La web ofrece un ejemplo de logística ficticia y una biblioteca privada por cuenta. El modo por defecto es consulta con citas, con tutor y examen como opciones. La consola histórica usa datos locales de logística.

## Stack y estructura

Python 3.12, `uv`, LiveKit Agents 1.6.8, FastAPI, Supabase REST/Auth/Storage, PostgreSQL con `pgvector`, `httpx`, BM25L y `pypdf`. No hay modo local alternativo: desarrollo y producción comparten el backend Supabase. `agent.py` arranca voz y `document_job.py` vincula la llamada al participante. `document_queries.py` interpreta referencias al catálogo y `document_voice_agent.py` valida turnos y citas. `library_store.py` encapsula Supabase, `ingestion.py` prepara el índice y `pdf_extract.py` extrae el texto en un proceso aislado. `web/` sirve API y estáticos, `supabase/migrations/` versiona SQL y `data/sample-logistics/` contiene fuentes ficticias.

## Comandos

Usa PowerShell y los comandos de `README.md`. Web, ingesta y voz corren en tres terminales con igual nombre de dispatch; la ingesta requiere el proyecto Supabase sembrado (`seed-sample`) y usa cuentas invitadas. Para verificar el recorrido, prueba el ejemplo público y luego sube un PDF ficticio, comprueba `ready` y verifica que una cita abre la página de ese PDF. La suite offline excluye las evals de Anthropic tal como indica el README.

## Permisos y gotchas

Supabase es la persistencia documental; el bucket es privado, el registro público está desactivado y las filas privadas se autorizan por `owner_id`. Los documentos privados caducan a los 30 días. `DOCUMENT_CALLS_ENABLED` y `DOCUMENT_UPLOADS_ENABLED` son false por defecto. No leer ni modificar `.env`; usar `.env.example`. No hacer commit o push sin confirmación. Verificar la URL real tras desplegar.

Antes de cambios Python/LiveKit leer `python-clean-async` y `reading-livekit-docs`; si la documentación remota no responde, manda la API instalada. Antes de cerrar, ejecutar ruff, mypy, pruebas offline, `git diff --check`, revisión fría y coherence review.
