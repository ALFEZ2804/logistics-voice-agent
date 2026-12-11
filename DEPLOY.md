# Despliegue

Web, worker de voz y worker de ingesta se despliegan por separado.

## Orden

1. Crear un proyecto Supabase de preview y aplicar todas las migraciones, incluida la del catálogo de llamada, antes de actualizar el worker de voz.
2. Activar los inicios de sesión anónimos de Auth; el registro público por email está desactivado.
3. Ejecutar `ops-agent-ingest seed-sample` y comprobar que las tres fichas están `ready`.
4. Publicar ingesta con `uv run --no-sync ops-agent-ingest run`.
5. Publicar el worker de voz con `uv run --no-sync ops-agent start` (dispatch `ops-documents`; el `--no-sync` evita reinstalar el grupo `dev` al arrancar el contenedor ya construido con `--no-dev`).
6. Publicar FastAPI en Vercel con el entrypoint de `pyproject.toml`. Comprueba en la URL real `/api/config`, el ejemplo y la apertura de sus citas. Prueba la biblioteca con dos cuentas de preview y confirma la selección y el borrado.

Web necesita `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `SUPABASE_SECRET_KEY`, `LIVEKIT_*`, `DOCUMENT_CALLS_ENABLED`, `DOCUMENT_UPLOADS_ENABLED` y `DOCUMENT_IP_HMAC_SECRET`. Voz usa las variables de LiveKit, la URL y clave de servidor de Supabase, `OPENAI_API_KEY` y los proveedores Deepgram, Anthropic y ElevenLabs. Ingesta usa la misma imagen raíz con URL y clave de servidor de Supabase y `OPENAI_API_KEY`, en un servicio privado de Railway con límite de memoria. No existe modo local alternativo: el desarrollo usa este mismo backend.

El worker usa Álvaro con `eleven_flash_v2_5` por defecto para español. Si el entorno ya fija `ELEVENLABS_VOICE_ID_ES`, actualiza ese valor al ID documentado en el README para usar la voz nueva.

Usa proyecto Supabase y dispatch distintos en preview y producción. Aplica las migraciones versionadas y ejecuta el seed en preview. El rollback recupera en conjunto web y workers de la misma versión y conserva la base. Si vuelves a la demo efímera anterior necesitarás sus variables de Redis. Mantén las subidas desactivadas para la demo pública general y crea una cuenta separada por evaluador.

La API aplica tres reservas públicas por IP y hora, treinta públicas al día por entorno y doce privadas por persona y hora. Guarda el ámbito público mediante HMAC y elimina las ventanas de más de 48 horas. Los documentos privados se excluyen al vencer sus 30 días. El borrado retira páginas y embeddings de la búsqueda y la limpieza borra el original cuando vence cualquier token de subida, incluido el margen de seguridad. Las lecturas firmadas duran hasta 60 segundos.

Tras una prueba, borra los documentos desde la aplicación, comprueba que la limpieza retiró los originales y después retira la cuenta de Auth. Revisa logs, regiones, transferencias, retención y backups de cada proveedor. Completa el aviso con los datos del operador antes de abrir llamadas a terceros. Consulta el recorrido de datos en `SPEC.md` y utiliza materiales ficticios, públicos o preparados expresamente para compartir.
