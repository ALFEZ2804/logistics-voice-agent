# Entrega local del MVP

Rama `codex/mvp-documental`. Árbol inicial con cambios del usuario. Sin commits. Solo entorno local, sin proveedores de pago. Seguir [PLAN.md](PLAN.md).


## B0 · Entorno local operativo

Docker Desktop iniciado. Proyecto desechable separado `ops-mvp-local` en 56321/56322 para conservar los contenedores anteriores. Perfil explícito y prueba de rechazo de destino remoto. Arranque, pgTAP y un navegador comprobados. Dos identidades verificadas vía API. Falta dispatch real. CLI instalada en caché de npm, fuera de PATH.

## B1 · Parcial

Corpus A/B/C generado en memoria en `tests/mvp_cases.py` y guion de 24 intervenciones. Oráculo de hechos en FACTS, ausencia para precio y fallo simulado para la última consulta. Pendientes mediciones reales y comparativa con proveedores, fuera de la autorización actual.

## B2 · Revocación verificada sin audio

Migración de selección, revocación por trigger, comprobación previa a clasificación y vigilancia de llamadas privadas. Base inicial offline 138 superadas y 7 omitidas. Prueba local de una espera más RPC sobre llamada inexistente, cinco veces por intervalo. Máximos de 1,078 s y 2,047 s. Se mantienen 2 s para reducir consultas. Pendiente medir el audio en tránsito.


## B3 · Ingesta y purga locales

Web solo encola. Extracción en proceso aislado, registro de lease descartado y tamaño del lote de purga. Comprobados PDF inválido, confirmación doble, tres respuestas 503 simuladas, reintento manual y caducidad adelantada de dos fixtures. El consumidor registró cola y purga a cero. La prueba HTTP verifica 202 sin llamar al extractor incluso si la web tiene clave. Una caída simulada de Storage dejó dos purgas pendientes. Al reiniciar el consumidor con Storage operativo, ambas se completaron y la métrica volvió a cero.


## B4 · Espacio verificado localmente

Eliminación idempotente y cuotas en SQL, entrada anónima directa, recuperación por UUID. Límites iniciales provisionales de 100 altas y 100 reservas privadas por día. Probada concurrencia de tres reservas para dos plazas, exactamente dos admitidas y reintento idempotente. Restaurado el límite local y purgadas las reservas.


## B5 · Validación offline

Plan estructurado, respuesta social directa acotada, consulta resuelta y fallo explícito de clasificación o búsqueda degradada vacía. Sin selector de estudio. Test de intención inválida actualizado según SPEC.


## B6 · Validación offline

RPC de selección por posición, cobertura de comparación, temas por contenido y retirada de lectura automática de extractos. Probados plazos invertidos, fuente ausente, cobertura insuficiente y fallo técnico. Calidad semántica real pendiente.


## B7 · Validación parcial

Eventos de texto y citas unidos por ID, secuencia y rol. Cliente efímero, ordenación y deduplicación. Prueba en Node con DOM simulado y secuencias 2, 1, 2 verificó orden, deduplicación, interrupción y enlaces de página. Pendiente interfaz durante llamada real.

## B8 · Aceptación final pendiente

En Windows la CLI 3.5/3.6 no pudo descargar PostgREST 17.1. Se inició el proyecto aislado con `supabase start -x postgrest,studio,postgres-meta,realtime,imgproxy,inbucket,edge-runtime,logflare,vector,supavisor --yes` y la imagen local 16.6. Para reproducir ese segundo paso desde cero usar `./scripts/local-rest.ps1`. Con la instancia ya activa basta con `. ./scripts/local.ps1`. Los dos scripts aceptan `-Cli` si la CLI está fuera de PATH. No repetir el arranque sobre un contenedor existente.

Comprobado en la instancia desechable: Auth anónimo, Storage, dos usuarios por API, claim y selección por página, consulta denegada tras cierre. pgTAP 46/46, incluido lease abandonado, publicación tardía y cierre concurrente con extracción. La prueba anterior leía el estado en la misma sentencia que ejecutaba finish_ingestion. Se separó la aserción para leer la nueva instantánea. El cierre ahora bloquea primero documentos para mantener el orden del borrado individual.

Navegador local en 8010: creación directa, subida de tres ejemplos, estados individuales, recarga con 3/3 listos y selección, borrado del espacio. Sin desbordamiento horizontal en la biblioteca a 375, 1024 y 1440 px. Vectores simulados con transporte HTTP local de prueba. Tras el borrado se retiraron los 12 fragmentos. Adelantado el vencimiento de las firmas únicamente en esos fixtures, run_worker retiró tres originales y se verificaron cero filas de documentos, páginas, chunks, trabajos y objetos del bucket.

Revisiones frías: corregidos cobertura por posición, validación de cifras por fuente, interrupción ante fallo temporal del sondeo y reutilización del mismo dispatch mediante -Dispatch. La prueba de voz ES/EN, precisión semántica con proveedores y tiempos de reproducción reales requieren autorización adicional.

### Punto de reanudación

- Suite offline del README con `--tb=short` y exclusiones de pago. **149 superadas, 7 omitidas** del recuperador histórico FastEmbed sin el modelo en caché. Ruff sin errores, mypy correcto en 49 archivos, `node --check src/ops_agent/web/static/app.js` y `git diff --check` correctos. Git avisa de conversión de LF a CRLF en Windows.
- Los 24 turnos ES/EN de `tests/test_mvp_turn.py` recorren el agente con planificador, ranking y generación simulados. Cubren estado, citas, ausencia y fallo. El corpus usa PDF reales generados en memoria. No miden exactitud del LLM, audio ni coste.
- Servidor temporal de 8010 detenido. Docker local conserva `ops-mvp-local` y sus migraciones. Usar el perfil de README con el mismo dispatch en las tres terminales. La CLI utilizada está en `$env:LOCALAPPDATA/npm-cache/_npx/aa8e5c70f9d8d161/node_modules/@supabase/cli-windows-x64/bin/supabase.exe`. No usar el lanzador vinculado para la biblioteca.
- Para completar B8 se requiere permiso específico para las evaluaciones de proveedores y un proyecto LiveKit de desarrollo con credenciales inyectadas. Ejecutar el guion en la demo y biblioteca, una llamada por idioma y origen, medir latencia, recuperación, calidad de citas y gasto. Probar también micrófono denegado, reconexión y fallo de TTS en navegador. No se hizo el experimento alternativo de latencia por falta de mediciones reales. Los presupuestos de admisión siguen provisionales.
- No se ha promocionado la rama, enviado cambios ni alterado bases remotas. La entrega sigue pendiente hasta reunir la evidencia anterior.
