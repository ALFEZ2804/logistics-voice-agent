# Auditoría del MVP de voz documental

**Decisión · 13 de diciembre de 2026. Reconstrucción parcial del turno conversacional y evolución incremental del resto.** Conservar LiveKit, FastAPI, Supabase, el índice híbrido y la web. El primer cambio debe hacer que borrar un PDF invalide también la memoria de las llamadas que lo usaban. El segundo debe dar a la ingesta un único responsable. Ambos se pueden verificar antes de cambiar de modelo o ajustar la voz.

La unidad de producto es una conversación breve sobre una selección de fuentes vigentes. Para cada intervención deben poder contestarse tres preguntas. ¿Qué documentos podía usar el agente? ¿Qué evidencia respaldó cada frase? ¿Qué parte llegó a registrarse antes de una interrupción? Hoy las respuestas están repartidas entre la reserva SQL, el historial del modelo, el estado del agente y una lista de citas en el navegador.

## Alcance y grado de certeza

Revisión estática del árbol de trabajo, incluidos cambios locales y archivos sin seguimiento. [SPEC.md](SPEC.md) define el objetivo. [ARCHITECTURE.md](ARCHITECTURE.md), [AGENTS.md](AGENTS.md) y el runbook describen la implementación y sus restricciones. Las referencias Python y web parten de `src/ops_agent/`. Las referencias SQL usan el prefijo de cada archivo de [migraciones](supabase/migrations/).

**Verificado** significa que la rama, el contrato o la aserción existen en este árbol. Los ejemplos de fallo son deducciones del flujo y se indican sus condiciones. **Pendiente** cubre comportamiento real, frecuencia y rendimiento. No se ejecutaron pruebas, llamadas, consultas remotas ni despliegues. Se desconoce qué versiones, flags, configuración de Auth y procesos están activos en producción.

## Qué impide aceptar el MVP

### 1. La revocación termina en la base de datos · RF-01, RF-06, RNF-04, criterio 6

**Verificado.** La reserva comprueba propietario y selección. El claim es de un solo uso. La búsqueda vuelve a comprobar sala, llamada, vigencia y propietario. El borrado marca la fuente y elimina páginas con cascada a fragmentos. Son controles que merece la pena conservar. Véanse SQL `20261211120000:32–65`, `202612090002:226–245`, `202612100001:14–16` y `202612090001:24–39`.

El agente guarda la última respuesta completa y sus evidencias. Si el usuario pide repetir, devuelve el texto directamente. Simplificar reutiliza fragmentos y continuar añade los anteriores a los nuevos. El generador también recibe hasta ocho mensajes históricos. La prueba de repetición exige una única búsqueda para ambos turnos. Véanse `document_voice_agent.py:438–464,514–534,853–865,995–998` y `tests/test_demo_behavior.py:62–69`.

**Consecuencia reproducible por diseño.** Tras responder con A, borrar A en otra pestaña y clasificar «repítelo» como `repeat`, la respuesta sale de memoria aunque el SQL ya excluya A. Vaciar solo los fragmentos deja texto en el historial y en el contexto del clasificador. Es un fallo de revocación dentro de la llamada, sin evidencia de lectura cruzada entre propietarios.

**Decisión.** Congelar la selección al reservar. Si una fuente deja de estar autorizada, terminar esa llamada y descartar todo su contexto. Validar la selección completa antes de construir el contexto de cada turno, incluso para repetir. Invalidar reservas pendientes al borrar, cancelar generación y audio pendientes y rechazar resultados tardíos. Fijar el fin de llamada como máximo en la primera caducidad de la selección. Ante fallo al validar, suspender la respuesta documental. Medir aparte la carrera con audio ya en tránsito.

**Falta el borrado del espacio.** El cliente recupera la sesión anónima y ofrece salir. La API elimina por documento. Salir puede dejar al usuario sin forma de volver a gestionar sus archivos. La retención se fija en 30 días por subida completada. Una firma de lectura puede durar hasta 60 s. El original espera a que venza el margen de subida y se ejecute la limpieza. Véanse `web/static/app.js:254–302,342–356`, `web/server.py:268–277`, `library_store.py:209–220,333–337`, SQL `202612100001:17–22` y `202612090002:25–28,143–161`.

Mantener un espacio por identidad anónima. Añadir una operación idempotente que cierre el espacio a nuevas reservas y subidas, retire sus índices e invalide llamadas en una transacción. Serializarla con altas concurrentes del mismo dueño. Confirmar la revocación antes de soltar la sesión local. Conservar solo los datos necesarios para completar y verificar la purga, incluidos objetos pendientes de subida. Hacer configurable el plazo por documento y mostrarlo junto al límite de recuperación en ese navegador. Distinguir retirada del acceso y fin de purga en la interfaz.

### 2. La web y el worker compiten por el tiempo de la subida · RF-02, RF-09, RF-10

**Verificado.** La petición JSON de finalización tiene 15 s en el navegador. Tras encolar, la API puede esperar otros 50 s si tiene clave de embeddings. El intento dispone internamente de 75 s y el lease dura 120 s. El reintento manual solo encola. La limpieza y la recuperación de leases dependen del consumidor. Véanse `web/static/app.js:91–92,873–900`, `web/server.py:241–265`, `ingestion.py:37–57,89–121` y SQL `202612090002:86–106`.

**Consecuencia.** Una indexación correcta que tarde 20 s puede mostrar primero un error de subida y corregirse al refrescar. Si se cancela el intento tras reclamarlo, puede quedar en procesamiento hasta vencer el lease. Si solo corre la web, falta quien garantice reintentos y purga. La exclusión por lease y la publicación transaccional ya protegen de escrituras tardías (`202612100001:57–93`).

**Decisión.** La API confirma el objeto, encola y devuelve 202. Un único tipo de worker consume la cola SQL y limpia Storage. Conservar subida firmada, reserva idempotente, progreso individual y sondeo acotado. Al perder una respuesta, reconciliar por UUID antes de reenviar. Vigilar edad del trabajo más antiguo, último ciclo de limpieza y objetos pendientes. Si el consumidor está caído, informar de procesamiento demorado y limitar nuevas admisiones.

El aislamiento del PDF también cambia según el error. Un proceso que termina con código no nulo produce `invalid_pdf`, que vuelve a ejecutar el extractor en un hilo del proceso principal. Un fallo de arranque que lance `OSError` sigue otra rama. Distinguir fallo del ejecutor, PDF inválido y tiempo agotado. Mantener un único límite de proceso con cancelación y recursos acotados. Véanse `pdf_extract.py:77–108` e `ingestion.py:48–57,74–82`.

### 3. Una cita válida puede acompañar una comparación incompleta · RF-04 a RF-06

**Verificado.** El clasificador semántico ya evita enumerar saludos. Su salida contiene solo una etiqueta. Las comparaciones siguen la ruta factual. El seguimiento concatena preguntas, y solo el detalle del último documento activa la búsqueda acotada. El ranking global limita a cinco fragmentos y dos por página. Cinco fragmentos de A en tres páginas pueden ocupar todo el resultado de «compara A y B». La cobertura por documento se comprueba en resúmenes sobre la evidencia recibida. Véanse `document_intent.py:55–75`, `document_voice_agent.py:335–338,516–526,604–620` y SQL `202612090002:272–283`.

**Otra discrepancia verificable.** «Último subido» se resuelve por la última actualización, mientras la biblioteca lista por creación. Si A termina de indexarse después de B por un reintento, voz y pantalla pueden elegir distintos documentos. Además, «temas» recita títulos y el catálogo toma hasta tres extractos por PDF. Con nombres como `scan01.pdf` o cláusulas intermedias, esa muestra tiene poco valor descriptivo. Véanse `library_store.py:135–142`, `document_queries.py:42–47`, `document_voice_agent.py:739–752`, SQL `20261209223300:7–27` y `202612090001:89–94`.

**Verificado.** El validador exige referencias existentes y controla algunas cantidades. Una frase que invierta una obligación manteniendo el plazo y la cita puede superarlo. Además, si falla el resumen, el respaldo lee la primera frase del PDF directamente, incluso si contiene una instrucción dirigida al oyente. El prompt trata el contenido como datos, pero esa salida directa evita la validación del modelo. Véanse `document_voice_agent.py:38–63,76–95,142–171,658–661,754–779`.

**Decisión.** Resolver fuentes antes de buscar. Dar al planificador referencias breves del catálogo autorizado, orden común con la pantalla, pregunta actual y referente confirmado. Pedir operación, referencias y consulta autosuficiente. Validar los IDs contra la selección y aclarar títulos ambiguos. En comparación, reservar evidencia por fuente en una consulta SQL, comprobar cobertura contra lo pedido y verbalizar qué lado falta. Para temas, usar contenido y presentar los resúmenes como parciales cuando proceda. Eliminar la lectura automática de texto arbitrario ante fallo. Evaluar respaldo semántico por frase con ejemplos revisados, incluidas negaciones, divisas y condiciones. Añadir un segundo modelo verificador solo si esos resultados justifican su coste.

### 4. La degradación técnica cambia el significado de la respuesta · RF-06, RF-10, RNF-03

**Verificado.** Si falla la clasificación en consulta, incluso un saludo pasa a búsqueda. Si falla el embedding, se registra el error y se devuelve una lista léxica ordinaria. Si queda vacía, el agente dice que no encuentra el dato. Las excepciones de consulta sí tienen mensaje técnico. En detalle del último PDF, la lista de extractos ya está asignada cuando se espera la consulta específica. Si esta lanza `DocumentError`, se marca indisponibilidad pero queda evidencia y se entra en generación. Véanse `rag/hybrid.py:24–31` y `document_voice_agent.py:378–406,513–565,670–687`.

**Decisión.** Representar explícitamente éxito, cobertura parcial, vacío, fallo y revocación. Un error de página debe cortar esa rama antes de generar. Una búsqueda degradada con evidencia suficiente puede responder con citas. Si queda vacía, explicar la limitación y ofrecer reintento. Si falla el planificador, pedir repetir sin lanzar una búsqueda a ciegas. Probar cada transición con fallos simulados.

### 5. El navegador pierde la relación entre voz y fuentes · RF-03, RF-08 a RF-10

**Verificado.** LiveKit gestiona VAD e interrupciones. El agente valida por frase y, ante interrupción, intenta conservar citas de frases completas. El job desactiva la salida textual. El mensaje de citas incluye `turn_id`, pero el navegador sustituye la lista completa al recibirlo. Si el envío se retrasa o falla, la evidencia anterior puede parecer la actual. Véanse `agent.py:125–152`, `document_job.py:114–117,209–217`, `document_voice_agent.py:964–1030` y `web/static/app.js:1006–1012,1277–1297`.

**Decisión.** Usar una transcripción efímera por llamada con ID de turno y orden. Mostrar texto final del usuario, respuesta registrada, estado interrumpido y citas de frases completas. Actualizar por ID incluso si las citas llegan tarde. Al perder un evento, indicar citas pendientes o indisponibles. Conservar la apertura autorizada por página. Medir audio real en cliente, ya que el texto registrado por el servidor solo aproxima lo escuchado.

### 6. El entorno de prueba condiciona lo que se puede afirmar · RF-07, RNF-04 a RNF-07

La demo y la biblioteca comparten agente y recuperación. El lanzador local aísla el dispatch e inserta reservas de ejemplo especiales. Sirve para evaluar conversación, pero omite la reserva normal y las cuotas. La configuración local requiere preparar Auth anónimo. El runbook propone cuentas por evaluador y subidas públicas desactivadas. También describe 3/30 reservas públicas frente a 12/100 en SQL. Véanse `dev.py:98–102,129–169`, `README.md:21–25,50`, `supabase/config.toml:14–16`, `DEPLOY.md:18–20` y SQL `20261211120000:14–53`.

La cuota privada de voz se agrupa por propietario y el límite de 20 documentos cuenta también filas en borrado (`202612090002:17–21`). Una identidad anónima no representa un presupuesto global. Antes de abrir subidas, fijar un techo agregado de admisión para ingesta y voz, medir consumo y explicar cuándo se libera capacidad. Se desconoce qué controles adicionales aplica el entorno alojado.

## Arquitectura objetivo

Un repositorio, tres procesos y un almacén persistente. El tamaño del MVP justifica aislar el trabajo pesado y el audio en tiempo real. Postgres ya aporta coordinación transaccional. Otra cola, otra base vectorial o un agente por biblioteca duplicarían responsabilidades.

| Responsable | Contrato mínimo |
| --- | --- |
| Navegador | Crear o recuperar sesión anónima al entrar, explicar su persistencia, gestionar PDFs y representar la llamada por turnos. Conservar las dos entradas y retirar tutor y examen de la experiencia MVP. |
| FastAPI | Autenticar, limitar uso, firmar objetos, confirmar subidas, reservar llamadas y revocar fuentes o espacio. |
| Supabase | Mantener propiedad, selección, vigencia, cola y evidencias paginadas. Reutilizar el mismo predicado de autorización en catálogo, búsqueda y validación de llamada. |
| Worker de ingesta | Extraer en aislamiento, indexar, publicar bajo lease, recuperar intentos y verificar purgas. |
| Worker LiveKit | Gestionar audio, turnos, cancelación y entrega al participante autorizado. Mantener contexto solo durante la llamada. |

### El turno como unidad de reconstrucción

1. **Autorizar.** Validar la reserva y obtener referencias vigentes antes de enviar contexto al modelo. Mantener la autoridad en servidor. La demo usa el mismo contrato con fuentes públicas inmutables.
2. **Interpretar.** Una decisión estructurada elige conversación, aclaración, catálogo, consulta, síntesis, comparación o repetición. Usar respuestas breves para controles sociales y variar según el contexto. Ninguna búsqueda de contenido para saludar. Conservar la clasificación semántica como punto de partida.
3. **Recuperar.** Ejecutar el alcance resuelto con presupuesto acotado. Separar hechos nuevos de reformulación. Preservar el referente por ID y la última consulta resuelta para evitar acumular preguntas antiguas. Pedir aclaración cuando «el segundo» carezca de referente estable.
4. **Emitir.** Validar cada frase antes de TTS. Para comparaciones, verificar primero la disponibilidad de ambos lados. Conservar streaming en preguntas concretas. Enviar al cliente solo texto y referencias del turno autorizado.
5. **Confirmar o cancelar.** Vincular el resultado al identificador de intervención. Confirmar memoria al recibir el evento correspondiente, descartar tareas superadas y conservar solo frases completas para citas. Una interrupción permite continuar desde el último referente confirmado.

Estos pasos caben en funciones del mismo worker. El adaptador LiveKit conserva el control del ciclo de audio. La lógica de decisión, evidencia y confirmación debe poder probarse sin sala. El contrato de consulta deja de necesitar variables de examen, dos formatos de estudio y ramas específicas de tutor. La consola histórica queda fuera del camino crítico.

### Hipótesis de rendimiento y prueba decisiva

La ruta factual serializa clasificación, embedding, SQL y generación antes de la primera frase válida. Hay límites de 4 s para clasificación, 5 s para embedding dentro de 12 s de recuperación y 25 s para generación. Son techos, no mediciones. La generación anticipada documental está desactivada. Véanse `document_intent.py:91–105`, `rag/hybrid.py:24–31`, `document_voice_agent.py:513,570,588` y `agent.py:149–152`.

**Hipótesis.** En intervenciones cortas puede dominar la clasificación. En consultas largas puede dominar el tiempo hasta cerrar la primera frase válida. Probar el mismo corpus ES/EN con el plan estructurado y una variante donde el modelo responde socialmente o solicita una herramienta documental. Comparar acierto de ruta, cobertura, citas correctas, coste y p50/p95 hasta primer audio. Adoptar la variante solo si mejora la espera sin degradar las otras medidas. Evitar búsquedas especulativas para todos los saludos.

Correlacionar por turno fin de habla, STT final, decisión, embedding, SQL, primera frase validada, primer audio TTS y comienzo de reproducción en cliente. Registrar cancelaciones, tiempo hasta silencio, respuestas parciales y errores por etapa sin texto privado. Usar las métricas existentes de `observability/metrics.py:142–153,201–203`. El tiempo total de generación de `document_voice_agent.py:568–603` incluye la iteración del stream y no identifica el primer audio. Fijar umbrales después de obtener la línea base.

## Estrategia de entrega

| Alternativa | Evaluación |
| --- | --- |
| Evolución íntegramente incremental | Adecuada para API, SQL, ingesta y cliente. En voz obligaría a seguir sincronizando historial, intención, modos, evidencias y un único turno pendiente en cada rama. |
| **Reconstrucción parcial** | Permite sustituir el contrato de turno detrás del adaptador actual y comparar ambos con los mismos casos. Conserva autorización, proveedores, datos, streaming y pruebas útiles. Menor superficie de regresión para resolver los defectos transversales. |
| Reescritura completa | Exigiría volver a demostrar aislamiento, firma, recuperación de leases, audio e interrupciones. Los fallos observados se concentran en contratos entre componentes. No hay evidencia de un límite estructural de LiveKit o Postgres que compense ese coste. |

**Orden y condiciones para avanzar**

1. **Establecer referencia en entorno desechable.** Reproducir tres PDFs con títulos opacos, datos contradictorios y una página intermedia relevante. Guardar resultados esperados por página. Añadir casos de fallo de consulta específica, embedding caído, reintento lento y borrado en llamada. Registrar comportamiento actual antes de sustituir el turno.
2. **Cerrar el ciclo de datos.** Activar y comprobar consumidor y limpieza antes de retirar la ingesta HTTP. Probar caída tras claim, reanudación, PDF inválido y borrado durante ingesta. Con dos navegadores anónimos verificar recarga, denegación cruzada en listado, reserva, búsqueda y firma, eliminación total, expiración y ausencia final de originales e índices. Bloquear promoción si «repite» recupera texto retirado. Cubre criterios 1, 6, 7 y 9.
3. **Sustituir el turno por etapas.** Comparar offline la ruta actual y la candidata con las mismas entradas y fallos. Pasar después a evaluaciones opt-in. Exigir saludo sin búsqueda, inventario, temas reales, comparación con evidencia de A y B, seguimiento, aclaración y abstención diferenciada. Incluir una fuente ausente y una instrucción incrustada. Cubre criterios 2–4.
4. **Validar la experiencia completa.** En escritorio y móvil verificar entrada anónima, tres subidas, errores recuperables, micrófono denegado, reconexión, estados, transcripción y apertura de página. Realizar una llamada de al menos cinco turnos en cada idioma, interrumpir a mitad de frase y comprobar audio, referente y citas. Cubre criterios 5, 8 y 9.

Las pruebas SQL existentes comprueban claim, alcance y expiración (`supabase/tests/documents.test.sql:81–121`). Las pruebas conversacionales inyectan intenciones y `tests/live_demo.py:34–90,106–119` evalúa texto e intención con proveedores. Quedan pendientes el recorrido anónimo completo, la escucha real y las métricas de campo. La primera decisión de inversión puede tomarse ya. El cambio de modelo, el ajuste del endpointing y cualquier infraestructura adicional dependen de esas mediciones.
