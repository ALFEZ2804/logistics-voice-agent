# Despliegue

La web y el worker de voz se despliegan por separado. En Vercel Production la API
procesa los PDF en segundo plano tras la subida. Las consultas de la biblioteca
reintentan tareas pendientes del propietario respetando el bloqueo temporal de la base.
Configura `DOCUMENT_SAMPLE_VERSION=v2`, `OPENAI_API_KEY` y `CRON_SECRET` en producción.
El cron de `vercel.json` solicita la limpieza diaria a las 04:15 UTC y recupera una
tarea pendiente. Comprueba que sin autorización devuelve 401. El perfil local sigue
usando el worker independiente. Para revertir, conserva las migraciones y las guías
anteriores y restaura las versiones compatibles de Vercel y LiveKit.

## Orden

1. Crear un proyecto Supabase de preview y aplicar todas las migraciones, incluida la del catálogo de llamada, antes de actualizar el worker de voz.
2. Activar los inicios de sesión anónimos de Auth; el registro público por email está desactivado.
3. Ejecutar `ops-agent-ingest seed-sample` y comprobar que las tres fichas están `ready`.
4. Fuera de Vercel Production, publicar ingesta con `uv run --no-sync ops-agent-ingest run`.
5. Publicar el worker de voz con `uv run --no-sync ops-agent start` (dispatch `ops-documents`; el `--no-sync` evita reinstalar el grupo `dev` al arrancar el contenedor ya construido con `--no-dev`).
6. Publicar FastAPI en Vercel con el entrypoint de `pyproject.toml`. Comprueba en la URL real `/api/config`, el ejemplo y la apertura de sus citas. Prueba la biblioteca con dos sesiones anónimas de preview y confirma la selección y el borrado.

Web necesita `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `SUPABASE_SECRET_KEY`, `LIVEKIT_*`, `DOCUMENT_CALLS_ENABLED`, `DOCUMENT_UPLOADS_ENABLED` y `DOCUMENT_IP_HMAC_SECRET`. Voz usa las variables de LiveKit, la URL y clave de servidor de Supabase, `OPENAI_API_KEY` y los proveedores Deepgram, Anthropic y ElevenLabs. El perfil OPS_LOCAL se limita al entorno desechable. Verifica la ingesta antes de abrir subidas a terceros.

El worker usa Álvaro con `eleven_flash_v2_5` por defecto para español. Si el entorno ya fija `ELEVENLABS_VOICE_ID_ES`, actualiza ese valor al ID documentado en el README para usar la voz nueva.

Usa proyecto Supabase y dispatch distintos en preview y producción. Aplica las migraciones versionadas y ejecuta el seed en preview. El rollback recupera en conjunto web y workers de la misma versión y conserva la base. Si vuelves a la demo efímera anterior necesitarás sus variables de Redis. Verifica la purga, la revocación y las cuotas de workspace_limits antes de abrir subidas anónimas.

La API aplica doce reservas públicas por IP y hora, cien públicas al día y doce privadas por identidad y hora. Los topes privados iniciales por día son 100 subidas y 100 llamadas por entorno. Guarda el ámbito público mediante HMAC y elimina las ventanas de más de 48 horas. Los documentos privados se excluyen al vencer el plazo configurado (30 días por defecto). El borrado retira páginas y embeddings de la búsqueda y la limpieza borra el original cuando vence cualquier token de subida, incluido el margen de seguridad. Las lecturas firmadas duran hasta 60 segundos.

Tras una prueba, borra los documentos desde la aplicación, comprueba que la limpieza retiró los originales y después retira la cuenta de Auth. Revisa logs, regiones, transferencias, retención y backups de cada proveedor. Completa el aviso con los datos del operador antes de abrir llamadas a terceros. Consulta el recorrido de datos en `SPEC.md` y utiliza materiales ficticios, públicos o preparados expresamente para compartir.
