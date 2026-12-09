# livekit-ops-agent

Demo de llamadas de voz sobre PDFs: el navegador extrae el texto por página, la API prepara
fragmentos efímeros y un worker de LiveKit responde por voz usando BM25L. La documentación de
logística sigue disponible en `console` como modo histórico.

## Arranque local

Requiere Python 3.12, `uv`, un PDF con texto seleccionable para la web y credenciales de voz.
Redis y LiveKit son necesarios para la llamada documental.

```powershell
uv sync
copy .env.example .env
uv run uvicorn ops_agent.web.server:app --host 0.0.0.0 --port 8000
uv run ops-agent dev
```

Abre `http://localhost:8000`. Los procesos web y worker son independientes. El modo histórico
se ejecuta con `uv run ops-agent console`; `uv run ops-agent start` es el comando de producción
del worker.

## Flujo documental

La web admite un PDF de hasta 10 MiB, 60 páginas y 160.000 caracteres extraídos. El PDF nunca
se sube: solo se envía el texto extraído. Cada preparación caduca en 15 minutos y solo autoriza
una llamada de hasta cuatro minutos. Los fragmentos de una sala se consumen una vez y viven en
Redis temporal. La respuesta cita la página cuando existe evidencia. OCR, varios documentos,
cuentas, historial y chat escrito están fuera de alcance.

La demo usa Vercel/FastAPI para la web, Upstash Redis REST para el estado efímero, LiveKit Cloud
para la sala y el worker, Deepgram para STT, Anthropic para LLM y ElevenLabs para TTS. Las
políticas de retención de cada proveedor son independientes de los TTL de la aplicación.

## Variables

Consulta `.env.example`. Además de las credenciales de voz, la web y el worker documental deben
compartir `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN`, `DEMO_REDIS_PREFIX` y el mismo
`LIVEKIT_AGENT_NAME`. Activa la demo escribiendo `{prefix}:control:enabled = 1` en Redis. No
incluyas valores reales en el repositorio.

## Comprobaciones

```powershell
uv run --no-sync ruff check --no-cache .
uv run --no-sync mypy
uv run --no-sync pytest -q -p no:cacheprovider
```

Las evals de `tests/test_uses_tool.py`, `tests/test_rag_answers.py` y
`tests/test_no_hallucination.py` usan Anthropic real si hay credenciales; sin ellas se omiten.
La prueba del flujo documental usa un almacén falso y no hace llamadas de pago.

El despliegue separado y la lista de variables por servicio están en [`DEPLOY.md`](DEPLOY.md).
La versión histórica se conserva en [`SPEC.md`](SPEC.md).
