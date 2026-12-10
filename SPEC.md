# SPEC - Agente documental de voz

## Alcance

Una persona invitada puede consultar por voz un corpus público de PDFs ficticios o, con una cuenta creada por el operador, su biblioteca privada. El modo por defecto es `ask`, con respuestas breves basadas en evidencia y citas de página. `tutor` guía con preguntas y `exam` pregunta y corrige. OCR, chat escrito, registro público, bibliotecas compartidas e historial persistente quedan fuera del MVP.

## Contratos

`POST /api/calls` recibe `{source: sample|library, document_ids: null|UUID[], mode: ask|tutor|exam, language: es|en}` y devuelve token LiveKit, URL, `call_id` y `max_call_seconds: 240`. `mode` e `language` usan `ask` y `es` por defecto. `sample` requiere `document_ids` omitido o `null`; `library` admite `null` para todos los PDF listos o entre 1 y 20 UUID distintos. Las selecciones inválidas devuelven 422. La biblioteca reserva PDF por ID idempotente, almacena en bucket privado, ingesta hasta 60 páginas/160.000 caracteres/512 chunks y expira a 30 días. El acceso privado requiere Bearer y `owner_id` en cada operación.

La recuperación mezcla FTS y coseno de embeddings `text-embedding-3-small` de 1536 dimensiones con RRF, top 5 y máximo dos chunks por página. El modo SQLite de desarrollo usa BM25L. Una respuesta factual con citas desconocidas o sin evidencia produce abstención. En vistas generales, si el resumen generado falla la validación, el agente lee extractos del PDF con sus citas y puede usar el idioma original del archivo. Los modos de estudio confirman sus transiciones al terminar de reproducir el turno.

## Privacidad y operación

Supabase guarda cuentas, PDFs, chunks, embeddings y metadatos. Deepgram, Anthropic, ElevenLabs, OpenAI y LiveKit reciben únicamente los datos necesarios para sus funciones. El operador debe completar el aviso de privacidad y comprobar retenciones, transferencias, región, logs y backups antes de publicar. Borrar desde la aplicación retira el documento y deja que el worker limpie Storage; no promete borrado inmediato de sistemas externos.

## Consola histórica

`uv run ops-agent console` conserva las tools de envíos y el RAG BM25L de logística. Usa el corpus de `data/docs/` y los envíos de `data/shipments.json`.
