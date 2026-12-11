# Logistics Voice Agent

[![Tests](https://github.com/ALFEZ2804/logistics-voice-agent/actions/workflows/tests.yml/badge.svg)](https://github.com/ALFEZ2804/logistics-voice-agent/actions/workflows/tests.yml)

Agente de voz para conversar con PDFs con texto seleccionable. Puedes probar tres documentos ficticios sin cuenta o, en un entorno con subidas habilitadas, continuar con una sesión anónima y consultar tu biblioteca. La consola histórica de logística usa los Markdown y envíos locales.

## Desarrollo local (el mismo modo que producción)

No hay modo local alternativo: en desarrollo se usa el mismo backend Supabase, la misma ingesta y el mismo worker de voz que en producción, para que lo probado en local sea lo que se despliega.

Configura en el `.env` ignorado por Git las mismas variables que en producción (nombres en `.env.example`): `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `SUPABASE_SECRET_KEY`, `OPENAI_API_KEY`, `DOCUMENT_IP_HMAC_SECRET`, los proveedores de voz (`ANTHROPIC_API_KEY`, `DEEPGRAM_API_KEY`, `ELEVENLABS_*`), `DOCUMENT_CALLS_ENABLED=true`, `DOCUMENT_UPLOADS_ENABLED=true` y el mismo `LIVEKIT_AGENT_NAME` en web y worker. La web y el worker cargan el mismo `.env` desde la raíz del repositorio.

Con las migraciones aplicadas en el proyecto Supabase, siembra la demo una vez y arranca los tres procesos en PowerShell:

```powershell
uv sync
uv run --no-sync ops-agent-ingest seed-sample

# Terminal ingesta (procesa las subidas privadas)
uv run --no-sync ops-agent-ingest run

# Terminal web
uv run --no-sync uvicorn ops_agent.web.server:app --host 127.0.0.1 --port 8010

# Terminal voz
uv run --no-sync ops-agent dev
```

Abre [la web local](http://127.0.0.1:8010). Desde el ejemplo de logística puedes preguntar cuántos intentos hace Rutas del Prado y abrir la página citada. Para la biblioteca privada continúa con una sesión anónima de Supabase Auth (sin email ni contraseña): en **Usar mis documentos**, selecciona o arrastra uno o varios PDF; la ingesta los procesa y cada fila indica cuándo están disponibles para preguntar. Los fallos temporales ofrecen reintento; para un PDF inválido, corrige el archivo y vuelve a seleccionarlo.

La recuperación es la híbrida de producción (embeddings de OpenAI + ranking en SQL; funciona entre idiomas, p. ej. pregunta en inglés sobre un PDF en español). La voz requiere LiveKit, Deepgram, Anthropic y ElevenLabs. Si el navegador se conecta y no llega el saludo, comprueba el nombre de dispatch en ambas terminales y que el worker se registró en el mismo proyecto LiveKit.

Gotchas de entorno (aprendidos en la recuperación de 2026-12-11):

- En local solo debe quedar un servidor web (el puerto que elijas, normalmente 8010). Servidores viejos en otros puertos sirven código anterior y simulan una caída que no existe; ciérralos antes de depurar.
- El enlace `.vercel` del repo debe apuntar al proyecto `rag-voice-agent`; enlazar el proyecto antiguo despliega en el sitio equivocado sin error visible.
- Cambiar variables de entorno en Vercel no surte efecto hasta redesplegar: el despliegue captura la configuración al construirse.
- Al tocar JS o CSS de `web/static`, sube el sufijo `?v=` de `index.html`; sin eso, el navegador conserva el bundle anterior (y `/api/config` se cachea durante la vida de la pestaña).
- `ops-agent dev` sigue funcionando, pero el CLI de Python avisa de que está deprecado frente a `lk agent dev`.

El idioma elegido se aplica a la transcripción, las respuestas y la voz. En español se usa Álvaro (`3xATW5paiEuC6JI5e3fg`) con `eleven_flash_v2_5` por defecto. Si el worker ya tiene un `ELEVENLABS_VOICE_ID_ES` configurado, actualízalo al nuevo ID para utilizar Álvaro. En inglés se conservan `ELEVENLABS_VOICE_ID` y `ELEVENLABS_MODEL`.

## Desarrollo con Supabase

En un entorno local desechable con Docker y el CLI:

```powershell
supabase start
supabase db reset
uv run --no-sync ops-agent-ingest seed-sample
uv run --no-sync ops-agent-ingest run
uv run --no-sync uvicorn ops_agent.web.server:app --host 127.0.0.1 --port 8010
uv run --no-sync ops-agent dev
```

Inyecta URL, clave publicable y clave de servidor del entorno local usando la salida de `supabase status`. El CLI puede nombrar esas claves `anon` y `service_role` en entornos legacy. No pegues sus valores al chat. Para indexar, añade `OPENAI_API_KEY`. Los tres últimos comandos van en terminales distintas. Habilita los inicios de sesión anónimos en Auth y desactiva el registro por email. Activa `DOCUMENT_CALLS_ENABLED`, configura `DOCUMENT_IP_HMAC_SECRET` con un valor aleatorio privado en la web y, si vas a probar la biblioteca, activa `DOCUMENT_UPLOADS_ENABLED`.

## Contratos y límites

La web expone `/api/config`, `/api/sample`, biblioteca privada y `POST /api/calls` con `{source, document_ids, mode, language}`. Los PDF privados se almacenan en `voice-documents`, caducan a los 30 días y se pueden borrar antes. El máximo es 10 MiB, 60 páginas, 160.000 caracteres y 512 chunks; no hay OCR. El cuerpo JSON de la API está limitado a 8 KiB. `/api/token` y `/api/callback` no existen.

`/api/config` publica los límites de PDF que muestra la web. Los errores permanentes de extracción indican qué límite o formato corregir; los fallos temporales de proveedor o tiempo de procesamiento admiten reintento tras aplicar la migración `202612100001_ingestion_retry_reasons.sql`. La [auditoría de límites](DOCUMENT_LIMITS_AUDIT.md) compara los techos actuales con una posible ampliación.

La llamada fija su selección al iniciarse. Inicia otra para incluir documentos que pasaron a estar disponibles después. La vista general usa extractos de páginas con texto y conserva sus citas; las preguntas concretas siguen usando la búsqueda documental. Si el resumen generado falla la validación, el agente puede leer extractos originales en el idioma del PDF.

## Comprobaciones offline

```powershell
.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider --ignore=tests/test_uses_tool.py --ignore=tests/test_rag_answers.py --ignore=tests/test_no_hallucination.py
uv run --no-sync ruff check --no-cache src tests scripts
uv run --no-sync mypy --no-incremental
git diff --check
```

La orden de pytest anterior excluye las evals con Anthropic y verifica el ciclo de subida, reserva, búsqueda y borrado contra Supabase (transporte simulado) y los turnos documentales reproducibles. La comprobación de audio, opcional y con proveedores reales, se ejecuta con `uv run --no-sync python scripts/check_live_voice.py <pdf> <pregunta.wav> --language es`. Repite con `--language en` para inglés. Usa un WAV PCM16 mono a 16 kHz y un PDF de prueba con la respuesta en la página dos. La biblioteca exige sesión: exporta antes un access token de sesión (anónima o invitada) en `LIBRARY_ACCESS_TOKEN`.

Con el stack desechable local arrancado, `supabase test db` comprueba RLS, permisos de RPC,
leases, aislamiento y caducidad. `uv run --no-sync python scripts/check_local_supabase.py`
usa el CLI vía `npx` para crear dos usuarios ficticios, verificar un PDF en Storage y retirar los
datos de esa prueba. El script solo permite URLs de loopback y no necesita proveedores de IA.

## Despliegue

Web, worker de voz y worker de ingesta se despliegan por separado. El orden, rollback, variables y limpieza están en [`DEPLOY.md`](DEPLOY.md). La especificación vigente está en [`SPEC.md`](SPEC.md); consulta [`ARCHITECTURE.md`](ARCHITECTURE.md) para el mapa y [`ARCHITECTURE_AUDIT.md`](ARCHITECTURE_AUDIT.md) para el diagnóstico de rendimiento.
