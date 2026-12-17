# Logistics Voice Agent

[![Tests](https://github.com/ALFEZ2804/logistics-voice-agent/actions/workflows/tests.yml/badge.svg)](https://github.com/ALFEZ2804/logistics-voice-agent/actions/workflows/tests.yml)

Agente de voz para conversar con PDFs con texto seleccionable. Puedes probar tres documentos ficticios sin cuenta o, en un entorno con subidas habilitadas, continuar con una sesión anónima y consultar tu biblioteca. La consola histórica de logística usa los Markdown y envíos locales.

## Desarrollo local con la demo compartida

En PowerShell, desde la raíz, usa Python 3.12 y `uv sync --frozen` al preparar el checkout. Necesitas las variables de LiveKit Cloud, Deepgram, Anthropic, ElevenLabs y OpenAI indicadas en `.env.example` y `DOCUMENT_CALLS_ENABLED=true`. El proceso tiene prioridad sobre `.env`. No se importa `.env.local` ni se usa `DOCUMENT_LOCAL_MODE`.

Para este checkout con Supabase vinculado, ejecuta:

```powershell
uv run --no-sync python -m ops_agent.dev --linked --trace --port 8011
```

Con `--linked`, Supabase CLI (probado con 3.6.0 instalado o en caché de npx) debe tener sesión y acceso a las claves del proyecto de `supabase/.temp/project-ref`. En una máquina nueva usa `supabase login` y `supabase link --project-ref <ref>` con el proyecto autorizado. El lanzador toma la URL y ambas claves de ese proyecto en memoria, por encima de las variables de Supabase. Si tienes las tres variables `SUPABASE_*` de un proyecto alojado con la demo lista, omite `--linked`. No compartas la salida de comandos que revelen claves.

1. Espera a `demo_registered` y a que termine el arranque de FastAPI. Abre [la web](http://127.0.0.1:8011), elige la demo logística, Español y consulta. Si el puerto está ocupado, cambia `--port` y abre la URL indicada.
2. Inicia una llamada, permite el micrófono y usa solo información ficticia. Con `--trace` la terminal muestra transcripciones y respuestas. Omite esa opción para trabajar sin contenido. Cada llamada usa proveedores reales y puede generar consumo.
3. Cruza `demo_dispatch` y `document_job_received` por `call_id`, sala y agente. El worker debe coincidir con `demo_registered`. El [dispatch explícito](https://docs.livekit.io/agents/server/agent-dispatch/) usa un nombre `ops-dev-…` nuevo por arranque. Nunca uses `ops-documents` en desarrollo.
4. Sigue `document_stt_final`, `document_user_turn_received`, `document_intent` y `document_reply` o `document_query`. `document_intent` registra la decisión, el tiempo del clasificador y si hubo que usar la alternativa. En `document_results` cada resultado muestra PDF, página y puntuaciones léxica y semántica. `document_turn` resume tiempos, citas y abstención. Busca `document_generation_failed`, `document_turn_cancelled` o `document_speech_finished.interrupted`. El evento `turn` cierra métricas al turno siguiente o al colgar. El tiempo al primer texto incluye clasificación y recuperación.
5. Cuelga y pulsa Ctrl+C en la terminal para cerrar web y worker. Para cambiar la interpretación de turnos, edita `document_intent.py`. Para cambiar las respuestas o la validación, edita `document_voice_agent.py`. Ejecuta las pruebas y repite el comando. Recarga la pestaña antes de volver a llamar.

El lanzador escucha en loopback y habilita solo los tres PDF de ejemplo. `sample_calls_enabled` y `sample_available` deben ser verdaderos. La biblioteca privada y las subidas se desactivan. No arranca ingesta ni limpieza contra el proyecto compartido. La RPC de reserva habitual incrementaría la cuota global de producción. En su lugar se insertan únicamente sesiones de prueba nuevas en `call_sessions` (máximo 12 por arranque), reclamadas y consultadas con las mismas RPC del worker. Rigen los 60 segundos de reserva y 240 de llamada. No se modifican los PDF ni las políticas.

Gotchas de entorno (aprendidos en la recuperación de 2026-12-11):

- Vercel tiene `DOCUMENT_LINKED_PREVIEW=1` solo en Preview para `codex/mvp-documental`. Esas Previews usan la API pública de producción para ambos espacios, con cuota real y almacenamiento real. El navegador mantiene una sesión anónima por origen. Usar material ficticio. No configurar esta variable para otras ramas ni PR externos. Para volver al aislamiento, quita la variable y redespliega. Las URL inmutables anteriores mantienen su configuración.

- En local solo debe quedar un servidor web (el puerto que elijas, normalmente 8010). Servidores viejos en otros puertos sirven código anterior y simulan una caída que no existe; ciérralos antes de depurar.
- El enlace `.vercel` del repo debe apuntar al proyecto `rag-voice-agent`; enlazar el proyecto antiguo despliega en el sitio equivocado sin error visible.
- Cambiar variables de entorno en Vercel no surte efecto hasta redesplegar: el despliegue captura la configuración al construirse.
- Para una Preview de logística sin secretos, usa `vercel deploy --target preview --env DOCUMENT_PUBLIC_DEMO_PREVIEW=1` desde una copia limpia vinculada a `rag-voice-agent`. La opción solo se activa en `VERCEL_ENV=preview` y solo para ese despliegue. Consulta la API pública de `logistics-voice-agent.vercel.app` y reserva llamadas de ejemplo con el worker de producción. Cada llamada usa cuota pública y las visitas pueden compartir la IP de salida. La biblioteca privada y las subidas quedan desactivadas. Comprueba `sample_calls_enabled` en `/api/config` y `sample_available` en `/api/sample`. Una nueva Preview automática de Git no hereda esa opción.
- Al tocar JS o CSS de `web/static`, sube el sufijo `?v=` de `index.html`; sin eso, el navegador conserva el bundle anterior (y `/api/config` se cachea durante la vida de la pestaña).
- `ops-agent dev` sigue funcionando, pero el CLI de Python avisa de que está deprecado frente a `lk agent dev`.

El idioma elegido se aplica a la transcripción, las respuestas y la voz. En español se usa Álvaro (`3xATW5paiEuC6JI5e3fg`) con `eleven_flash_v2_5` por defecto. Si el worker ya tiene un `ELEVENLABS_VOICE_ID_ES` configurado, actualízalo al nuevo ID para utilizar Álvaro. En inglés se conservan `ELEVENLABS_VOICE_ID` y `ELEVENLABS_MODEL`.

## Biblioteca privada en Supabase desechable

Usa Docker y la CLI de Supabase desde la raíz. El entorno de prueba `ops-mvp-local` usa API en 56321 y PostgreSQL en 56322. El perfil `OPS_LOCAL=1` exige esa API, credenciales inyectadas y dispatch exclusivo. Para una instalación nueva:

```powershell
supabase start
supabase migration up --local
supabase test db
. ./scripts/local.ps1
uv run --no-sync python scripts/check_local_supabase.py
uv run --no-sync uvicorn ops_agent.web.server:app --host 127.0.0.1 --port 8010
```

El script admite `-Cli` con la ruta del ejecutable. Usa una terminal dedicada por proceso. En las otras dos ejecuta `. ./scripts/local.ps1 -Dispatch <nombre-ops-dev-impreso-por-la-web>` sustituyendo el marcador por el nombre completo del primer perfil. Abre otra terminal limpia para salir del perfil. El comprobador crea dos identidades anónimas temporales y utiliza embeddings simulados. Si la CLI solicita la imagen ausente de PostgREST 17.1, consulta la variante local verificada en [PROGRESS.md](PROGRESS.md).

La voz y la ingesta real requieren autorización de gasto y credenciales inyectadas en el entorno. Usa exclusivamente un proyecto LiveKit de desarrollo. Con ese permiso, ejecuta `uv run --no-sync ops-agent-ingest seed-sample` una vez y luego `uv run --no-sync ops-agent-ingest run` en la segunda terminal. En la tercera ejecuta `uv run --no-sync ops-agent dev`. Nunca inicies la ingesta o limpieza contra Supabase compartido.

## Contratos y límites

La web expone `/api/config`, `/api/sample`, biblioteca privada y `POST /api/calls` con `{source, document_ids, mode, language}`. Los PDF privados se almacenan en `voice-documents`, caducan a los 30 días por defecto y se pueden borrar antes. DELETE /api/workspace revoca toda la biblioteca. El máximo es 10 MiB, 60 páginas, 160.000 caracteres y 512 chunks; no hay OCR. El cuerpo JSON de la API está limitado a 8 KiB. `/api/token` y `/api/callback` no existen.

`/api/config` publica los límites de PDF que muestra la web. Los errores permanentes de extracción indican qué límite o formato corregir; los fallos temporales de proveedor o tiempo de procesamiento admiten reintento tras aplicar la migración `202612100001_ingestion_retry_reasons.sql`. La [auditoría de límites](DOCUMENT_LIMITS_AUDIT.md) compara los techos actuales con una posible ampliación.

La llamada fija su selección al iniciarse. Inicia otra para incluir documentos que pasaron a estar disponibles después. La vista general usa extractos de páginas con texto y conserva sus citas; las preguntas concretas siguen usando la búsqueda documental. El planificador puede responder a interacciones sociales y resolver referencias. La comparación exige evidencia por fuente. Al perder una fuente se cierra la llamada. La transcripción con citas solo vive durante la llamada. La web encola y el consumidor publica y purga.

## Evaluaciones independientes

**A · Offline.** Para el conjunto documental rápido usa `uv run --no-sync pytest -q tests/test_demo_behavior.py tests/test_document_intent.py tests/test_document_queries.py tests/test_document_voice.py tests/test_dev.py`. Los PDF son reales y las respuestas del proveedor y la selección de evidencia están simuladas. El conjunto completo se ejecuta así:

```powershell
.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider --ignore=tests/test_uses_tool.py --ignore=tests/test_rag_answers.py --ignore=tests/test_no_hallucination.py
uv run --no-sync ruff check --no-cache src tests scripts
uv run --no-sync mypy --no-incremental
git diff --check
```

**B · Texto con proveedores reales.** Solo bajo petición, ejecuta `uv run --no-sync pytest -q -s tests/live_demo.py` desde la raíz con la CLI vinculada y las credenciales de voz. Evalúa el clasificador en ES/EN y tres consultas con búsqueda híbrida y citas. Solo las consultas crean reservas aisladas. Añade `-k live_intent` para probar solo la clasificación con Haiku o `-k devoluciones` para un caso de búsqueda. El fichero queda fuera de la recolección normal de pytest.

**C · Voz.** Con el lanzador anterior, prueba «Hola, ¿me escuchas? ¿Estás ahí?», «¿Cuántos intentos de entrega hacen?», «¿Puedes repetirlo?» y «¿Cuál es el plazo de devolución?». Espera dos intentos y 15 días naturales desde la entrega. Abre entregas y devoluciones en la página 2, interrumpe una respuesta y comprueba la recuperación. Contrasta los logs con lo que oyes. Las métricas del servidor no miden la reproducción física.

Para probar la biblioteca privada usa el navegador contra el entorno desechable. El script histórico `scripts/check_live_voice.py` presupone la subida directa a FastAPI y es incompatible con la subida firmada actual.

Con el stack desechable local arrancado, `supabase test db` comprueba RLS, permisos de RPC,
leases, aislamiento y caducidad. `uv run --no-sync python scripts/check_local_supabase.py`
usa el CLI vía `npx` para crear dos usuarios ficticios, verificar un PDF en Storage y retirar los
datos de esa prueba. El script solo permite URLs de loopback y no necesita proveedores de IA.

## Despliegue

Vercel Production sirve la web y procesa las subidas. LiveKit Cloud ejecuta el worker de voz. El perfil local usa un worker de ingesta independiente. El orden, rollback, variables y limpieza están en [`DEPLOY.md`](DEPLOY.md). La especificación vigente está en [`SPEC.md`](SPEC.md). Consulta [`ARCHITECTURE.md`](ARCHITECTURE.md) para el mapa y [`ARCHITECTURE_AUDIT.md`](ARCHITECTURE_AUDIT.md) para el diagnóstico de rendimiento.
