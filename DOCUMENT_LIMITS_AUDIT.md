# Auditoría de límites documentales (10-12-2026)

## Límites efectivos

| Límite | Valor y aplicación | Motivo operativo |
| --- | --- | --- |
| Archivo | 10 MiB en `pdf_extract.py`, `models.py`, `web/server.py`, migración `202612090001_documents.sql` (columna y bucket), y `web/static/app.js` vía `/api/config`. | Acota transferencia, memoria de parsing y almacenamiento. |
| Páginas | 60 en `pdf_extract.py`, antes de extraer texto. | Acota tiempo de pypdf. |
| Texto | 160 000 caracteres en `pdf_extract.py`, acumulados entre páginas. | Acota indexación y gasto de embeddings. |
| Fragmentos | 512 en `rag/documents.py`; ventanas de 1 000 caracteres con solape de 150 por página. | Acota vectores, escritura y tiempo del worker. |
| Extracción | 20 s en `pdf_extract.py`, proceso aislado. | Evita PDFs que bloqueen el servidor o worker. |
| Ingesta | 75 s en `ingestion.py`; lease de 120 s y hasta 3 intentos en `202612090002_document_operations.sql`. Embeddings: lotes de 64 con 15 s por petición (`rag/embeddings.py`). | El timeout de 75 s protege el lease, pero 8 lotes de 15 s ya pueden excederlo. |
| Subidas paralelas | 2 en `web/static/app.js` (solo navegador). | Reduce presión de red; no es una cuota global. |
| Biblioteca y llamada | 20 documentos por propietario en `local_document_store.py` y `202612090002_document_operations.sql`; 1–20 seleccionados por llamada en `models.py`. | Acota almacenamiento por cuenta y alcance de búsqueda. |
| Retención | 30 días desde completar subida, local y Supabase. | Limita acumulación. |
| Llamadas | Supabase: 12/h por cuenta privada, 3/h por origen del ejemplo y 30/día globales del ejemplo (`202612090002_document_operations.sql`). Local no aplica estas cuotas. | Control de consumo de voz. |

Local guarda el PDF como BLOB en SQLite y busca con BM25L; no genera embeddings ni usa el timeout total de 75 s. Producción usa Storage privado, PostgreSQL/pgvector y `text-embedding-3-small` de 1536 dimensiones. Los PDFs cifrados, malformados y sin texto seleccionable se rechazan; no hay OCR. El límite agregado por cuenta es **200 MiB nominales** (20 × 10 MiB), sin cuota agregada adicional en el código. Las cuotas del plan de Supabase y del alojamiento web no están configuradas en este repositorio y deben comprobarse en el entorno real.

## Evaluación de ampliación

La propuesta de 50 MiB, 300 páginas, 1 millón de caracteres y 2048 fragmentos multiplica los techos individuales por 5, 5, 6,25 y 4. Permitiría hasta **1000 MiB nominales por cuenta**. Solo los 2048 vectores de 1536 componentes ocupan ~12 MiB sin contar JSON, índices ni overhead de PostgreSQL. Son 32 lotes de embeddings: el timeout de 75 s y el lease de 120 s no bastan en el peor caso; tampoco basta elevar solo el límite del navegador o del bucket.

Recomendación por etapas, **sin aplicar aún**: probar primero 20 MiB, 120 páginas, 320 000 caracteres y 512 fragmentos con PDFs reales; medir p95 de extracción, tokens de embeddings, memoria del worker, tamaño de Storage y ocupación de pgvector. Después ajustar timeout de ingesta y lease en conjunto, con margen para persistir la transacción. Mantener el límite de documentos por cuenta o añadir una cuota agregada antes de 50 MiB. El coste de embeddings crece aproximadamente con el texto extraído más solapes; `text-embedding-3-small` figura a **0,02 USD por millón de tokens** en la [tarifa oficial](https://developers.openai.com/api/docs/models/text-embedding-3-small), sin incluir almacenamiento, transferencia ni voz. A 4 caracteres/token como estimación grosera, 160 000 y 1 000 000 caracteres serían ~0,0008 y ~0,005 USD por documento antes de solapes; el conteo real varía por idioma y contenido.

La migración `202612100001_ingestion_retry_reasons.sql` solo conserva los reintentos para códigos temporales separados; **no cambia límites**. Aplicarla antes de desplegar el worker nuevo en Supabase para conservar los tres intentos automáticos.
