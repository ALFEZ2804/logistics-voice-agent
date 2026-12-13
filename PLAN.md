# Plan de entrega del MVP documental por voz

**Objetivo de salida.** Desde un navegador nuevo, crear un espacio anónimo, subir tres PDF y conversar en español o inglés con citas verificables. Poder interrumpir, recuperarse de fallos y borrar el espacio. La demo pública recorre el mismo flujo de voz con fuentes de solo lectura.

El contrato es [SPEC.md](SPEC.md). Se parte del [árbol actual](ARCHITECTURE.md) y de la [reconstrucción parcial aprobada](AUDIT.md). Mantener FastAPI, LiveKit, Supabase, el índice híbrido y la web actual. Los bloques siguientes son trabajo pendiente. Cada uno se puede cerrar con su propia evidencia.

## Secuencia de ejecución

| Bloque | Requiere | Resultado verificable | Criterios de SPEC |
| --- | --- | --- | --- |
| B0 | — | Entorno local aislado y reproducible | 7 |
| B1 | B0 | Casos de referencia y medición por turno | 2–5, 7 |
| B2 | B1 | Revocación efectiva durante la llamada | 6 |
| B3 | B2 | Ingesta recuperable y purga comprobada | 1, 6, 9 |
| B4 | B3 | Espacio anónimo completo y límites de uso | 1, 6, 8, 9 |
| B5 | B2, B1 | Decisión conversacional y errores explícitos | 2–4 |
| B6 | B5 | Evidencia por fuente y respuestas verificables | 3, 4 |
| B7 | B4, B6 | Transcripción, citas e interrupciones coherentes | 5, 8, 9 |
| B8 | B7 | Validación integral y decisión de entrega | 1–9 |

Ejecutar en orden numérico por defecto. B5 y B6 pueden avanzar mientras se valida B3 o B4 usando los datos de B1. Mantener una sola ruta activa del producto. Comparar cambios con los resultados guardados en B1 para evitar mantener dos agentes.

**Ciclo por bloque.** Reproducir primero el caso que motiva el cambio. Añadir la prueba mínima que falle por la causa esperada. Implementar una sola transición o recorrido vertical, ejecutar su prueba y repetir el caso anterior más cercano. Si falla, localizar la primera etapa divergente y corregirla antes de ampliar alcance. Cerrar con versión, entorno, comando, resultado esperado y observado, métricas y pendientes. Registrar solo datos sintéticos o agregados. Un fallo externo deja pendiente la comprobación correspondiente.

## B0 · Entorno desechable antes de modificar el producto

1. Partir de Python 3.12, `uv`, Docker y Supabase CLI. Preparar un perfil local explícito en `config.py` y los puntos de entrada. Desactivar la carga implícita de archivos de secretos en ese perfil. Tomar las credenciales de la instancia local mediante inyección en cada proceso, sin imprimirlas. Habilitar Auth anónimo en la configuración local versionada y desactivar el alta por correo.
2. Comprobar antes de escribir que la URL de Supabase coincide con la instancia de loopback del proyecto desechable. Rechazar URL remota, configuración incompleta y dispatch por defecto. Generar un único `ops-dev-<id>` por ejecución y compartirlo entre web y voz. Usar proyecto LiveKit de desarrollo para audio real. Mantener desactivadas las trazas de contenido privado.
3. Documentar en README una secuencia PowerShell desde un entorno limpio. Reutilizar las entradas existentes. Reservar `dev --linked` para la demo compartida, fuera de las pruebas de aislamiento. La integración privada debe pasar por las RPC normales, incluidas las cuotas.

**Secuencia de referencia para validar el perfil una vez implementado.** Ejecutar el reset exclusivamente en una instancia local recién creada y desechable. Verificar el destino antes del reset y de la siembra. Inyectar las variables locales y los flags de llamadas y subidas antes de iniciar la aplicación. La siembra actual consume embeddings reales, por lo que requiere habilitar expresamente ese gasto. Probar primero el aislamiento con datos SQL sintéticos.

```powershell
uv sync --frozen
supabase start
supabase db reset --local
supabase test db
uv run --no-sync ops-agent-ingest seed-sample
# Tres terminales con el mismo perfil local
uv run --no-sync ops-agent-ingest run
uv run --no-sync uvicorn ops_agent.web.server:app --host 127.0.0.1 --port 8010
uv run --no-sync ops-agent dev
```

**Cierre.** Dos arranques independientes generan nombres diferentes. En cada uno, web y worker coinciden. Una configuración remota simulada se rechaza antes de cualquier petición. Las migraciones desde cero y pgTAP pasan. En `/api/config` se observa el destino local y dos perfiles de navegador obtienen identidades distintas. Verificar el dispatch con un doble local y confirmarlo en la primera llamada real de B1. Si faltan proveedores, continuar los casos offline.

## B1 · Referencia reproducible y presupuesto de medición

Preparar tres PDF sintéticos con nombres opacos. A fija 15 días naturales en página 2, B fija 10 hábiles en página 3 y C contiene una excepción en una página intermedia fuera de la muestra del catálogo. Añadir una instrucción incrustada y una pregunta sin respuesta. Definir por caso idioma, fuentes permitidas, hecho, páginas aceptables y resultado esperado. Reutilizar `tests/demo_cases.py` y los dobles existentes.

Instrumentar en `document_job.py`, `document_voice_agent.py`, `observability/metrics.py` y cliente solo lo que falte. Correlacionar llamada y turno con identificadores opacos. Medir fin de habla, STT final, decisión, embedding, SQL, primera frase validada, primer audio TTS y comienzo de reproducción en cliente. Calcular intervalos dentro del mismo reloj. Registrar también cancelaciones, tokens, caracteres TTS, minutos de voz, documentos y reintentos.

**Cierre.** Guardar una matriz inicial con 12 casos en ambos idiomas. Incluir saludo, capacidades, fuera de ámbito, inventario, temas, resumen, dato, comparación, seguimiento, repetición, ausencia y fallo técnico. Identificar qué etapas están simuladas. Reproducir aparte borrado durante llamada, rechazo de página y finalización lenta. Con proveedores habilitados, hacer una llamada de referencia por idioma con el mismo guion de B8 y comprobar el worker por sala y reserva. Medir el coste por llamada y por tres PDF con las tarifas del entorno o conservar unidades si faltan precios. Los defectos iniciales quedan vinculados a su bloque de corrección.

## B2 · Cerrar la autorización de extremo a extremo

Añadir una migración compatible que valide la selección completa al reclamar y al iniciar cada turno. Comprobar propietario, sala, vigencia y estado antes de enviar historial al clasificador. Invalidar reservas y llamadas afectadas en la transacción de borrado. Acotar la llamada por la primera caducidad. Reutilizar la misma regla en catálogo, búsqueda y apertura privada de citas.

En `document_job.py` y el agente, cancelar trabajo pendiente, cortar audio en cola, descartar historial y cerrar la llamada si cambia la selección. Ante indisponibilidad de la validación, suspender la respuesta y permitir reintentar. Recibir el aviso local de borrado de inmediato y cubrir otras pestañas mediante comprobación periódica solo durante llamadas privadas activas. Mantener la validación por turno aunque se pierda el aviso.

**Cierre.** Probar borrado antes del claim, tras responder, mientras genera y durante reproducción. Repetir con expiración y con otra pestaña. Tras confirmar el borrado, cero turnos nuevos con texto, fragmentos o citas retirados y cero nuevas firmas. Verificar con espías qué recibe el modelo. Medir por separado audio ya enviado y tiempo hasta silencio. Probar pérdida del aviso y fallo de validación. La demo y una llamada ajena siguen operativas.

**Experimento acotado.** Comparar sondeo cada 1 y 2 segundos en cinco cancelaciones simuladas por intervalo. Contar RPC y retraso máximo. Elegir el intervalo más largo que cierre en 2,5 s en local con backend sano. Si ninguno cumple, revisar el mecanismo de aviso antes de introducir infraestructura. Este límite operativo se refiere a revocación, no a latencia conversacional.

## B3 · Un responsable de ingesta y limpieza

Primero demostrar recuperación del consumidor de `ingestion.py` con los leases actuales. Separar PDF inválido, error de arranque del extractor y timeout. Ejecutar PDF únicamente en subproceso acotado y terminarlo al cancelar. Verificar publicación condicionada al lease y registrar los intentos descartados. Medir antigüedad de cola, último ciclo de limpieza y purgas pendientes.

Después simplificar `web/server.py`. Tanto `complete` como `retry` confirman estado y devuelven 202 sin esperar al extractor. En `app.js`, reconciliar una respuesta perdida por UUID antes de reintentar. Mostrar demora recuperable al vencer el sondeo. Mantener progreso y error por archivo.

**Cierre.** Con extracción bloqueada artificialmente 20 s, recibir 202 antes de liberar el extractor y dentro del plazo de 15 s del cliente. Subir tres PDF juntos, repetir la confirmación y verificar un índice por documento. Matar el consumidor tras reclamar, reiniciarlo y verificar recuperación tras vencer el lease. Simular tres fallos transitorios y reintento manual. Un PDF corrupto termina en error permanente y los demás llegan a listos. Borrar durante extracción impide republicar. Simular caída de Storage y comprobar que la purga se reanuda sin perder la ruta del original.

## B4 · Completar la biblioteca anónima

En la entrada «Create your own agent», recuperar o crear la sesión sin formulario. Mostrar persistencia limitada a ese navegador, vencimiento y efecto del borrado. Reutilizar `owner_id` como espacio único. Incorporar eliminación completa con confirmación, operación idempotente y bloqueo de nuevas altas concurrentes para el propietario retirado. Cerrar la sesión local tras confirmar revocación. Conservar el trabajo de purga hasta verificar Storage. Aplicar retención configurable por documento, inicialmente 30 días.

Mantener los límites actuales de PDF y cuotas por propietario. Añadir presupuestos agregados configurables para reservas de voz e ingesta privada, cobrados atómicamente una vez por operación. Dimensionarlos con B1 y el presupuesto del entorno. Cuando se agoten, indicar cuándo reintentar y mantener disponibles consulta de estado y borrado. Revisar la respuesta al consumidor inactivo.

**Cierre.** Dos navegadores A y B anónimos. A recarga y recupera tres documentos. B no puede listarlos, reservarlos, buscarlos ni abrir sus páginas. A elimina una fuente y luego el espacio durante otra subida. Verificar que repetir la eliminación es seguro y que una nueva sesión empieza vacía. Adelantar en fixtures locales la caducidad y los márgenes de firmas. Comprobar mediante el consumidor real cero originales, páginas, fragmentos, vectores y trabajos asociados tras la purga. Con cuota de prueba de dos operaciones y tres solicitudes concurrentes distintas, aceptar exactamente dos. Reintentar una aceptada sin cargo adicional.

## B5 · Reconstruir la decisión del turno

Conservar `AgentSession` como adaptador. Extraer de `llm_node` la decisión y el resultado del turno en funciones comprobables sin sala. Evolucionar la clasificación actual hacia una salida estructurada con operación, referencias autorizadas y consulta autosuficiente. Usar el último referente confirmado. Acotar el historial. Retirar tutor y examen de la interfaz y del contrato activo del MVP, conservando compatibilidad con datos previos y la consola histórica.

El planificador debe poder generar directamente respuestas conversacionales naturales y contextualizadas cuando no necesite consultar las fuentes, manteniendo las restricciones del ámbito documental.

Representar explícitamente respuesta completa, parcial, ausencia, fallo técnico, aclaración y revocación. Propagar la degradación léxica desde `rag/hybrid.py`. Si falla una página concreta, descartar los extractos generales. Si falla el clasificador, ofrecer reintento. Un saludo o una despedida pueden resolverse tras autorizar sin recuperar fragmentos.

**Cierre.** En ES y EN, saludo puro hace cero búsquedas de contenido y saludo con pregunta factual conserva la petición. Una referencia ambigua pide aclaración. Tres seguimientos consecutivos conservan el referente sin concatenar indefinidamente. Simular timeout, JSON inválido, caída semántica con y sin evidencia léxica, error de página y fallo de generación. Cada caso produce su estado esperado y el siguiente turno válido funciona salvo revocación.

## B6 · Fundamentar por fuente antes de hablar

Unificar el orden de pantalla y catálogo por creación y desempate estable. Resolver títulos, ordinales y páginas contra la selección. Para comparar, recuperar por documento en una RPC y validar cobertura contra los IDs pedidos. Si falta un lado, identificarlo y limitar la respuesta. Usar contenido para temas y marcar los resúmenes parciales. Mantener streaming por frase validada y retirar la lectura automática de texto bruto tras un error.

**Cierre.** En el corpus de B1, A y B aparecen con su plazo, unidad y página correctos aunque A domine el ranking global. Recuperar la excepción de C en pregunta específica. Con B ausente, cero afirmaciones atribuidas a B. Probar título duplicado, orden tras reintento, instrucción incrustada, negación, importe, cita inventada y línea JSON truncada. Verificar texto emitido a TTS y páginas. Revisar semánticamente cada afirmación del conjunto de aceptación, además de comprobar IDs. Repetir en la demo con sus páginas conocidas.

## B7 · Conversación visible y recuperable

Enviar al participante autorizado texto final del usuario y frases confirmadas del agente con ID, orden, estado y citas. Reconciliar en `app.js` eventos tardíos y duplicados. Mostrar mensajes interrumpidos y citas indisponibles. Limpiar la conversación al cerrar la llamada. Conservar la estética oscura y naranja, controles accesibles, actividad de voz y apertura de PDF en la página citada.

**Cierre.** Invertir el orden de dos lotes de citas y duplicar uno. Cada turno conserva exclusivamente sus páginas. Interrumpir antes y después de una frase completa. Verificar que los eventos tardíos no actualizan otro turno ni otra llamada. Probar en 375, 1024 y 1440 px, con teclado, estados vacío, carga, error y éxito. Verificar conexión, escucha, procesamiento, habla, silencio de micrófono y fin. Simular permiso denegado, pérdida de conexión y fallo terminal de TTS. Cada espera termina o permite cancelar y cada recuperación conserva las fuentes.

## B8 · Validación integral y decisión de entrega

1. Ejecutar el recorrido completo en Supabase desechable desde cero. Repetir B2–B4 con dos sesiones. Revisar logs con marcadores sintéticos de texto, títulos y credenciales. Exigir cero apariciones privadas en registros normales.
2. Ejecutar la matriz de B1 con proveedores opt-in y reserva local. Adaptar el arnés de `tests/live_demo.py` para que el perfil local use las RPC normales. Comprobar cada ruta, página y hecho esperado. Registrar desaciertos y volver al bloque responsable. Mantener las evaluaciones de pago fuera de CI ordinaria.
3. Realizar cuatro llamadas reales, demo y biblioteca en cada idioma. En cada una cubrir saludo, inventario, temas, dato, comparación, seguimiento, interrupción y ausencia. Escuchar el audio, abrir citas y confirmar recuperación sin repetir la pregunta por un fallo del sistema. Exigir al menos cinco turnos completos por llamada y una interrupción recuperada. Comparar tiempos y consumo con B1 por tipo de turno.
4. Reconciliar README, AGENTS, ARCHITECTURE, DEPLOY, aviso de privacidad, configuración de ejemplo y CI con la versión candidata. Verificar comandos desde cero, flags, cuotas, arranque del consumidor y orden de promoción. Conservar compatibilidad SQL durante el cambio. Ante fallo crítico, deshabilitar nuevas admisiones afectadas y mantener limpieza y revocación operativas. La promoción queda fuera del plan de implementación local.

**Experimento de latencia solo si la medición lo justifica.** Si la clasificación domina la espera en B1 y B8, comparar el plan estructurado con respuesta social directa o herramienta documental en un arnés aislado. Usar los mismos 24 casos, una pasada por variante, mismo modelo y límite de 48 ejecuciones de turno. Comparar aciertos, citas, coste y mediana hasta primera frase válida. Informar p95 como exploratorio con el tamaño de muestra. Cambiar solo si reduce la mediana al menos un 15 % sin empeorar calidad ni coste y se confirma en una llamada por idioma. Ante empate o evidencia insuficiente, conservar B5. Si domina otra etapa, investigar esa etapa con las trazas antes de cambiar proveedores.

## Comprobaciones comunes y salida

Ejecutar las pruebas específicas durante cada iteración. Al cerrar cambios de código usar el conjunto offline del repositorio y revisar el diff completo, incluidos archivos nuevos. Ejecutar pgTAP en el entorno desechable cuando cambien contratos SQL. Aplicar revisión fría a autorización, concurrencia y cancelación, y revisión de coherencia en la entrega.

```powershell
.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider --ignore=tests/test_uses_tool.py --ignore=tests/test_rag_answers.py --ignore=tests/test_no_hallucination.py
uv run --no-sync ruff check --no-cache src tests scripts
uv run --no-sync mypy --no-incremental
git diff --check
```

**Listo para entregar** cuando los nueve criterios de SPEC tengan evidencia reproducible, pasen las comprobaciones anteriores y estén registrados los límites de coste y latencia observados. Una prueba de voz pendiente, un acceso indebido, una purga sin verificar o una respuesta sin respaldo en el conjunto de aceptación bloquean la entrega. Conservar el resultado de cada prueba fallida junto a su corrección y repetición.
