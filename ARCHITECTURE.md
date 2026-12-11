# Arquitectura vigente

El agente documental responde por voz sobre PDFs ficticios o una biblioteca privada por cuenta. La consola histórica de envíos sigue disponible. El [README](README.md) contiene los comandos y [SPEC.md](SPEC.md) los contratos; [ARCHITECTURE_AUDIT.md](ARCHITECTURE_AUDIT.md) documenta los problemas de rendimiento aún abiertos.

## Ruta de llamada

La web FastAPI (`web/server.py`) reserva la selección documental y entrega un token para una sala LiveKit. `web/static/app.js` conecta el micrófono, reproduce una pista remota y muestra las citas. `agent.py` crea un `AgentSession` con Deepgram, Anthropic y ElevenLabs; LiveKit controla VAD, turnos, interrupciones y audio WebRTC. `document_job.py` reclama la llamada para el participante autorizado, crea los recuperadores y cierra sus recursos al terminar.

`document_voice_agent.py` interpreta preguntas, tutor y examen, recupera evidencia, genera respuestas y comprueba IDs de cita y ciertas cantidades. En preguntas ordinarias emite frases validadas hacia TTS mientras el modelo continúa; resúmenes y otros modos esperan la respuesta completa. Las citas se envían por un text stream separado. Una cita válida por sí sola no prueba que cada afirmación esté sustentada.

## Datos y procesos

Supabase Auth, REST, Storage y PostgreSQL con pgvector guardan la biblioteca privada. `library_store.py` aplica el ámbito de llamada y usuario. `ingestion.py` extrae y vectoriza PDFs fuera del proceso de voz. Desarrollo y producción comparten este backend (sin modo local alternativo); los ejemplos son ficticios. La consola logística usa `data/docs/` y `data/shipments.json`.

Web, worker de voz y worker de ingesta se ejecutan por separado, con el mismo nombre de dispatch y configuración de almacenamiento donde corresponda. Ninguna clave se entrega al navegador salvo la publicable de Supabase. Los archivos privados y las filas se autorizan por cuenta; los documentos privados caducan a los 30 días.
