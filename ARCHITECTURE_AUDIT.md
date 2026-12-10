# Auditoría de arquitectura de voz — 2026-12-10

## Alcance y estado

Rama `feature-pdf-voice-demo`; checkpoint `b084566`. El repositorio local es la fuente de verdad.
Objetivo: voz fluida con biblioteca privada, citas, modos ask/tutor/exam, español/inglés y consola histórica.
Referencia externa: [interactive-voice-demo-agent](https://github.com/ALFEZ2804/interactive-voice-demo-agent). Comparar principios de streaming y anti-eco; su transporte browser/Node no equivale a LiveKit.

## Arquitectura real

`app.js` (livekit-client 2.26.3, una pista remota en `agentAudio`, micro publicado) → LiveKit Cloud → `agent.py` (Agents 1.6.8; Deepgram nova-3, Anthropic, ElevenLabs; VAD-only) → `document_job.py` (claim y sesión por participante) → `DocumentVoiceAgent.llm_node` → recuperación → LLM → TTS → pista WebRTC.

La web FastAPI emite token y reserva llamada. Persistencia: SQLite local o Supabase REST/Postgres/Storage; ingesta PDF en proceso aparte para Supabase. En voz local, SQLite corre en `to_thread` pero deserializa todos los chunks y reconstruye BM25 por consulta. En Supabase, el embedding remoto precede secuencialmente a la búsqueda. El cliente `httpx` se comparte por llamada y se cierra al terminar. Las citas se envían por text stream al finalizar el elemento de conversación.

La consola logística sigue otra ruta `OpsAgent` con tools y corpus local. El agente documental concentra routing de catálogo, modo de estudio, prompts, generación y estado de citas en una clase; la infraestructura de tiempo real la lleva LiveKit. No se halló un motivo probado para sustituir LiveKit o el monolito modular.
El nodo `llm_node` y el control nativo de turnos corresponden al modelo de [pipeline nodes](https://docs.livekit.io/agents/logic/nodes/) y [turns](https://docs.livekit.io/agents/logic/turns/) de LiveKit; se contrastaron con Agents 1.6.8 instalado. Dockerfiles y README apuntan a los mismos entrypoints de web/worker en sus respectivos modos.

## Evidencia y límites de ejecución

- Confirmado: `ask` emite frases validadas incrementalmente desde `document_voice_agent.py:_stream_answer`. Tutor, examen, resumen y `recent_detail` esperan el JSON completo en `_generate`, antes de TTS.
- Confirmado: las citas se publican desde `on_conversation_item` solo para mensaje no interrumpido. Una frase ya audible de `ask` pierde citas si el usuario interrumpe antes del cierre del turno. Si `_publish` falla, solo deja un warning.
- Confirmado: `validated_answer` verifica IDs y ciertas cantidades, pero no la correspondencia semántica entre frase y evidencia. Cita existente no equivale a grounding probado.
- Confirmado: `LocalDocumentStore._search` reconstruye BM25 cada turno. Coste real sin medir.
- Confirmado: `HybridRetriever.search` espera embedding remoto (límite 5 s) antes de consulta. Si falla, degrada a léxico; coste real sin medir.
- Confirmado: `agent.py:_build_session` usa interrupción VAD, endpointing mínimo 0,3 s y desactiva preemptive generation en documentos. No demuestra por sí solo falsos barge-ins.
- El puerto 8010 dio conflicto en la iteración anterior. En esta, web local en 18010 respondió 200 en `/`, `/api/config`, `/api/sample`; `/api/calls` para muestra ficticia respondió 201. Worker local se registró en LiveKit 1.6.8 como `ops-documents-local`. Sin participante conectado, audio, latencia ni jitter medidos.
- La primera conexión desde sandbox falló por DNS; fuera de sandbox registró worker. El nombre heredado del entorno era `assistant-22db`; para la prueba se fijó explícitamente `ops-documents-local` en web y worker, como indica README.
- Histórico `c66a137`: pipeline más simple, sin biblioteca privada ni validación JSON; usaba plugin Silero/turn detector local. No prueba que la DB/RAG cause los cortes. La referencia pública usa audio MP3 HTTP streaming y debounce de transcripción; no usa LiveKit.

## Hipótesis priorizadas (pendientes de prueba)

1. Cortes por falsas interrupciones VAD/eco: comparar auriculares y altavoces, eventos de interrupción, transcripción y muestras remotas. Mantener barge-in real.
2. Cortes por TTS/transport: medir gaps de frames, eventos de TTS, jitter/pérdida WebRTC y track resets. La UI adjunta solo una pista; no se observó duplicación estática.
3. Espera por serialización RAG + LLM + TTS, especialmente modos de JSON completo; separar con trazas por turno. `ask` ya solapa generación y locución.
4. Trabajo BM25/SQLite, embedding y tamaño de contexto: medir antes de cachear o alterar búsqueda.

## Decisión: REFACTOR

| Opción | Latencia/audio | Complejidad, riesgo y compatibilidad |
| --- | --- | --- |
| A Retain + parches | Puede atacar un cuello concreto; deja contratos de citas y rutas bloqueantes divergentes. | Menor esfuerzo inmediato; deuda y fallos demostrados persisten. |
| B Refactor parcial | Conserva LiveKit y servicios; permite citas ligadas a frases, streaming consistente y límites de I/O. Audio requiere diagnóstico antes de tocar VAD. | Esfuerzo medio, migración gradual, bajo coste operativo adicional; conserva modos, datos y UI. **Recomendado.** |
| C Rebuild voice core | Sin evidencia de defecto intrínseco de LiveKit o transporte. Latencia prometida no demostrable. | Mayor regresión en interrupciones, sesiones, citas y aislamiento; coste alto. No justificado. |

Mantener: LiveKit como dueño de STT/turnos/TTS/WebRTC, web/API, reservas por llamada, stores, ingesta fuera de voz, catálogo y bibliotecas. Modificar: protocolo de respuesta/citas, frontera recuperación-generación, índice local, pruebas runtime. Eliminar solo duplicaciones que queden demostradas tras separar el estado de estudio del transporte; no añadir infraestructura.

## Plan ejecutable y aceptación

| Prioridad | Cambio, dependencia y riesgo | Aceptación y validación |
| --- | --- | --- |
| P0 | Aislar cortes con audio real y eventos de interrupción/TTS/WebRTC; `agent.py`, `app.js`, script de llamada. Requiere participante/WAV; riesgo bajo. | Respuesta larga y barge-in: clasificar cada corte como interrupción, falta de frames o transporte; cero cortes involuntarios en escenarios de prueba. |
| P0 | Asociar cita a cada frase antes o junto con audio; `document_voice_agent.py`, `document_job.py`, cliente. Riesgo medio por interrupción/cancelación. | Interrumpir tras primera frase: cita visible para lo oído; fallo de publicación explícito; ningún documento ajeno. |
| P1 | Unificar estrategia de streaming para tutor/examen/resumen sin perder validación y cobertura; medir LLM/TTS primero. Riesgo alto en grounding. | Primera frase fundamentada antes del fin de generación, citas correctas, comparaciones y resúmenes por documento preservados. |
| P1 | Medir embedding/SQL/BM25; cachear índice por llamada solo si domina, invalidar al cambiar selección. Riesgo medio por aislamiento y memoria. | Latencia de recuperación menor en turnos repetidos, mismos resultados y límites de documento/usuario. |
| P2 | Extraer planificación de estudio y composición de prompt de `DocumentVoiceAgent`; mantener un solo `AgentSession`. Riesgo medio de regresión de modos. | Tests ask/tutor/exam y cancelación iguales; menos estado mutable en nodo LLM. |
| P3 | Automatizar corrida de audio con frases largas, interrupción, ES/EN, varios turnos, fallo TTS y concurrente con ingesta. | Registrar muestras crudas y p50/p95 solo con N suficiente; objetivo aspiracional simple <800 ms y RAG <1500 ms. |

Prueba manual inmediata: arrancar web y worker con `DOCUMENT_LOCAL_MODE=true` y el mismo `LIVEKIT_AGENT_NAME`, puerto 18010 disponible. Abrir la web, hablar sin RAG y con PDF ficticio, frase larga, interrupción deliberada, auriculares y altavoces, español e inglés. Registrar `document_turn`, `turn`, errores TTS, estadísticas WebRTC y si la cita abrió la página. El script `scripts/check_live_voice.py` exige WAV PCM16 mono 16 kHz y un PDF con respuesta en página 2; no mide continuidad. Sin estas medidas no se declara resuelta la regresión.

En dos terminales PowerShell, con credenciales ya configuradas en el entorno local:

```powershell
# Web
$env:DOCUMENT_LOCAL_MODE='true'
$env:DOCUMENT_CALLS_ENABLED='true'
$env:DOCUMENT_UPLOADS_ENABLED='true'
$env:LIVEKIT_AGENT_NAME='ops-documents-local'
.venv\Scripts\python.exe -m uvicorn ops_agent.web.server:app --host 127.0.0.1 --port 18010
```

```powershell
# Voz
$env:DOCUMENT_LOCAL_MODE='true'
$env:LIVEKIT_AGENT_NAME='ops-documents-local'
.venv\Scripts\python.exe -m ops_agent.agent dev
```
