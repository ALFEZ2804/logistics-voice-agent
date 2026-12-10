# Rendimiento de voz: estado (2026-12-10)

## Auditoría arquitectónica

- Rama `feature-pdf-voice-demo`; checkpoint recuperable `b084566`. Decisión y plan en `ARCHITECTURE_AUDIT.md`: **REFACTOR**, conservar LiveKit y servicios documentales.
- Runtime: web local en 18010 respondió 200 en raíz/config/sample; reserva de llamada ficticia 201. Worker LiveKit Agents 1.6.8 se registró como `ops-documents-local`. Sin participante ni WAV: no hay medidas de audio. 8010 dejó de ser bloqueo al usar 18010 y mismo dispatch en ambos procesos.
- Revisión fría: las frases `ask` pueden oírse sin cita si el turno se interrumpe antes del evento final; un fallo de publicación tampoco llega a la UI. Son defectos demostrados, prioritarios antes de declarar grounding/citas fiables.
- Próximo paso: audio real auriculares/altavoces con interrupción y frase larga; correlacionar eventos de VAD/TTS/WebRTC. Después ligar citas a cada frase y medir rutas JSON completas antes de cambiar VAD o reconstruir el núcleo.

## Segunda iteración: referencia correcta y streaming

- Referencia correcta: [interactive-voice-demo-agent](https://github.com/ALFEZ2804/interactive-voice-demo-agent), no Karumi ni demo-pilot. Usa Node/browser, Deepgram opcional, ElevenLabs MP3 en streaming, frases breves y barge-in con filtro de eco y confirmación de transcripción. No usa LiveKit; no trasladar su lógica de transporte literalmente.
- En `DocumentVoiceAgent`, las preguntas ordinarias (`ask`) ahora piden JSONL: cada frase con IDs de evidencia se valida antes de emitirla hacia el TTS. La siguiente frase puede seguir generándose durante la primera locución. Resúmenes, inventario, tutor y examen conservan el flujo anterior.
- Se descartan frases repetidas. Si falla una frase posterior, se conserva lo ya emitido, se comunica que la respuesta quedó incompleta y se registra `partial`.
- Revisión fría: confirmó que la validación existente comprueba IDs y cantidades, pero no demuestra semánticamente cada afirmación. Esta limitación persiste; no afirmar grounding total. Detectó truncamiento silencioso y duplicados, corregidos.
- Sin credenciales de voz presentes en variables del proceso ni servidor local escuchando en 8010. No se leyó `.env`. No hay medición de audio real ni causa demostrada del stuttering; el filtro de eco de la referencia es una hipótesis, no un diagnóstico para LiveKit.
- Verificación final offline: 69 pruebas correctas, 7 omitidas; 19 focales correctas; ruff, mypy (41 archivos) y `git diff --check` correctos.
- Se intentó levantar la web local en 8010; Windows devolvió `WinError 10048` al enlazar el puerto. Una comprobación posterior no halló listener ni respuesta HTTP. La llamada de voz sigue sin poder medirse aquí.

## Línea base

- Regresión comunicada: respuesta lenta y cortes audibles. Sin cifras ni grabación antes/después.
- No había servidor local escuchando en `127.0.0.1:8010`; no se ejecutó una llamada real.
- El árbol de trabajo contiene cambios previos extensos; preservarlos.

## Hallazgos

- Ruta: navegador `app.js` → LiveKit → `agent.py` → `document_job.py` → `DocumentVoiceAgent.llm_node` → recuperador local/Supabase → Anthropic → validación de JSON/citas → ElevenLabs → pista remota.
- Antes del streaming, todas las llamadas documentales acumulaban JSON completo antes del TTS. Ahora solo `ask` emite frases progresivas; tutor/examen/resumen y detalles recientes conservan la barrera. Impacto en milisegundos pendiente de medir.
- La ruta Supabase puede hacer embedding remoto (límite 5 s) antes de consultar la base. La ruta local reconstruye BM25 por consulta. No hay evidencia aún de cuál domina.
- Los cortes audibles siguen sin causa demostrada. Hipótesis: interrupción VAD, proveedor TTS, jitter/WebRTC o reproducción local. No atribuirlos a RAG sin traza de audio.
- El script `scripts/check_live_voice.py` ya mide fin de voz del usuario → primera muestra audible y exige cita de página 2, pero no mide continuidad ni p95.

## Cambios y comprobación

- `document_voice_agent.py`: `document_turn` registra `generation_ms` separado de `retrieval_ms` y del total `validated_ms`, sin contenido privado. Los turnos cancelados durante recuperación o generación se registran aparte.
- `ruff` y `mypy` sobre `document_voice_agent.py`: correctos. Pruebas focales: 17 correctas. `git diff --check`: correcto.
- Suite offline del README: 67 correctas, 7 omitidas; aviso preexistente de pooling en `fastembed`.
- `uv run --offline` no pudo resolver `hatchling` desde una caché aislada; se ejecutaron los binarios existentes de `.venv`.
- Revisión fría: detectó cancelaciones sin registro, tiempo de generación inflado y ausencia de ID común entre logs. Se corrigieron los dos primeros; el tercero queda documentado como límite. Tras corregir: ruff, mypy, 17 pruebas focales y diff check correctos.

## Siguiente ejecución

1. Levantar web y worker con los comandos del README, usando la misma base SQLite y dispatch; no leer `.env`.
2. Ejecutar `scripts/check_live_voice.py` con PDF y WAV ficticios, varios turnos por idioma. Guardar latencias crudas; los logs `document_turn` y `turn` carecen aún de un ID común fiable para llamadas simultáneas.
3. Capturar audio/estadísticas WebRTC y eventos de interrupción durante una respuesta larga y barge-in. Aislar cortes del audio emitido frente a la reproducción del navegador.
4. Optimizar el tramo medido dominante. Mantener citas verificadas antes de respuestas factuales; no adelantar texto sin soporte.
