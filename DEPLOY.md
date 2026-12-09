# Despliegue

La web FastAPI y el worker de LiveKit se despliegan por separado. Ambos usan el mismo
`DEMO_REDIS_PREFIX`; el worker no expone un puerto público.

## Web

Configura `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`, `LIVEKIT_AGENT_NAME`,
`UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN` y `DEMO_REDIS_PREFIX` en Vercel. El entrypoint
es `src.ops_agent.web.server:app`. Para probar la misma orden local:

```powershell
uv run uvicorn ops_agent.web.server:app --host 0.0.0.0 --port 8000
```

## Worker

Configura en LiveKit Cloud las credenciales de Deepgram, Anthropic y ElevenLabs, además de Redis,
`DEMO_REDIS_PREFIX` y `LIVEKIT_AGENT_NAME`. LiveKit inyecta sus credenciales de conexión.
El contenedor raíz ejecuta:

```sh
uv run ops-agent start
```

Para desarrollo local usa `uv run ops-agent dev`. Mantén un nombre de dispatch y un prefijo Redis
distintos para dev, preview y producción.

## Redis y seguridad operativa

Antes de probar llamadas activa únicamente el prefijo autorizado con
`SET voice-doc:v1:dev:control:enabled 1`. Un valor ausente o distinto de `1` devuelve `503`.
No copies secretos al chat ni al repositorio. La API no registra tokens, texto, audio, IP ni
argumentos de herramientas.

## Verificación

Publica primero el worker de pruebas y después la preview web con sus credenciales. Abre la URL
real, carga `sample-logistics.json` desde el botón de ejemplo, pregunta por los intentos de
entrega y comprueba la cita de la página 2. Verifica también que `/api/token` devuelve 404 y que
`/api/callback` no existe. Repite el flujo en producción solo después de autorizarlo.
