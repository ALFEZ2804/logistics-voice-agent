# Entrega local del MVP

## 17 de diciembre de 2026 · Continuidad tras interrumpir

- En desarrollo se reprodujo el salto al resumen anterior con eventos del SDK de LiveKit y un caso económico ficticio. Antes del cambio fallaban los tres cortes probados, dentro de la primera frase, al terminarla y dentro de la segunda. La memoria solo avanzaba al completar la respuesta. Además, el cierre del generador podía perder el turno pendiente y la generación descartaba todo mensaje interrumpido.
- Al auditar `livekit-agents` 1.6.8 se detectaron dos causas adicionales en la ruta real de interrupción: 1) en `document_job.py`, `RoomOptions(..., text_output=False)` desactivaba `TranscriptSynchronizer` en `RoomIO`, dejando `synchronized_transcript` en `None` y haciendo que al interrumpir `item.text_content` incluyera todas las frases ya encoladas por `llm_node` en lugar de solo el prefijo reproducido; 2) si el usuario interrumpe antes de que se sincronice la primera palabra (`forwarded_text == ""`), el SDK omite `conversation_item_added`, dejando un `PendingTurn` citado sin consumir que `llm_node` descartaba al entrar el turno siguiente sin invalidar la respuesta documental previa.
- En `document_job.py` se adjunta `TranscriptSynchronizer(next_in_chain_audio=audio_output, next_in_chain_text=None)` tras `session.start()` con cierre en `shutdown_callback`: habilita el recorte sincronizado real al interrumpir sin emitir transcripciones por `lk.transcription` ni añadir llamadas a proveedores. En `document_voice_agent.py`, cada frase validada queda registrada antes de enviarla a voz; el texto sincronizado determina qué unidades empezaron a sonar; repetir recupera esas unidades, completa la frase cortada y omite frases posteriores y avisos de cierre; un resumen o comparación con citas conjuntas se reinicia como bloque; los seguimientos pueden usar el fragmento interrumpido verificado; si queda un `PendingTurn` citado sin consumir al empezar un nuevo turno, se invalida la respuesta documental previa para no rescatar un resumen antiguo. Se conservan las evidencias distintas de una misma página y solo se agrupan al publicar las citas. Sin llamadas adicionales a proveedores ni cambios de configuración de voz.
- Consulta autorizada con `lk analytics` (`--user-auth`): las sesiones recientes de la plataforma solo contienen eventos `platform` (`ROOM_ENDED`, `AGENT_JOB_JOIN`, pistas) sin logs de agente (`source=agent` vacío en las últimas 12 h) ni transcripciones ni audio del incidente; la versión activa en LiveKit Cloud (`ops-documents`) figura como `WgxyNPGvUerT` (`{"change":"interruption-continuity"}`, desplegada a las 11:15 UTC). Sin audio del incidente ni evidencia acústica nueva que justifique modificar los parámetros de prosodia/voz de ElevenLabs.
- Verificación final en rama `codex/mvp-documental` (`fea3e3e`): 191 pruebas offline superadas (incluye recorte con `TranscriptSynchronizer` real del SDK, interrupción temprana sin `conversation_item_added`, repetición encadenada, reformulación, continuación, seguimientos, cierre anticipado del generador, citas y revocación), `ruff check --no-cache src tests`, `mypy --no-incremental` (50 archivos), `git diff --check` y revisión en frío (`cold-reviewer`) correctos.
- Verificación en vivo autorizada: Preview de Vercel `dpl_8oa63tGe4aDXW2DYwgzPiCdhJFZj` (`rag-voice-agent-ll8x3ulhl-alfez2804s-projects.vercel.app`) en estado `READY` y despliegue de LiveKit Cloud `Q6sTXT2xM5yu` (`{"change":"interruption-sync-continuity"}`, reversión disponible a `WgxyNPGvUerT`). Llamada WebRTC real en español (logística `sample`, voz ES):
  - Turno 1 (resumen): 5009 ms hasta primer audio; el resumen devolvió `overview_fallback` en esta muestra.
  - Turno 2 (pregunta de incidencias/fotos, interrumpido a 1,8 s del primer audio): 2150 ms; `TranscriptSynchronizer` recortó exactamente en «Hay que hacer dos fotos: una del embalaje completo y otra del producto con» (`interrupted=true`, cero citas prematuras).
  - Turno 3 (interrupción + «Perdona, repite lo que acabas de decir»): 830 ms; completó exactamente la frase cortada con cita en `incidencias-v2.pdf` página 2, sin volver al turno 1 ni filtrar frases no escuchadas.
  - Turno 4 («Continúa con lo que faltaba»): 4910 ms; retomó la foto pendiente con cita en `incidencias-v2.pdf` página 3.
  - Evaluación de audio grabado: corte limpio en `a2_interrupted.wav`, dicción y entonación naturales en `a3_repeat.wav`, y ligero cambio de inflexión entre frase y aviso de cierre en `a4_continue.wav` sin artefactos. Se mantiene la configuración de voz de ElevenLabs sin cambios.
- Diagnóstico y corrección de audio entrecortado: en llamadas largas contra `Q6sTXT2xM5yu` se observó recorte de sílaba final (*«este plaz-»*) y saltos de timbre/pausas entre frases por los valores por defecto del plugin de ElevenLabs (`encoding="mp3_22050_32"` y `auto_mode=True` con `flush=True` por frase), además de posibles falsas pausas por eco/ruido en navegador con `interruption={"mode": "vad"}` (`min_words=0` y `resume_false_interruption=True`). Prueba A/B previa validó soporte de `pcm_24000` y mejora de continuidad.
- Cambios aplicados: `agent.py` pasa a `encoding="pcm_24000"`, `auto_mode=False`, `chunk_length_schedule=[50, 120, 180, 240]` e `interruption={"mode": "vad", "min_words": 1}`; `app.js` solicita explícitamente `echoCancellation`, `noiseSuppression` y `autoGainControl` en `getUserMedia`. Desplegado worker `CDMTDV74fiq3` en LiveKit Cloud (`change=audio-pcm24-smooth-interruption`, reversión disponible a `Q6sTXT2xM5yu`). Verificación en vivo en español (3 turnos largos, 2700/3078/2569 ms, cero frames a cero, citas en `incidencias-v2.pdf` 2-3, `entregas-v2.pdf` 2 y `devoluciones-v2.pdf` 2): audio escuchado limpio, sin recortes de sílaba final ni saltos bruscos entre frases. Pendiente commit/push para publicar el ajuste de `app.js` en la Preview de Vercel.

## 17 de diciembre de 2026 · Latencia en Preview

La llamada de logística en la Preview recibió voz 4797 ms después de terminar el WAV. En dos turnos de los registros del agente se observaron 1764 y 201 ms de embeddings, 204 y 147 ms de SQL y 3960 y 2238 ms hasta la primera frase validada. No se pudo confirmar la correspondencia por hora con cada llamada. El pico de embeddings es una hipótesis, no una atribución concluyente.

Cambio en HybridRetriever. Si la petición sigue pendiente tras 650 ms, se admite una segunda petición idéntica, como máximo una extra facturable por llamada. Se usa el primer vector válido con el plazo conjunto de cinco segundos. Sin cambios en selección de modelo, búsqueda SQL, citas ni ingesta. Con esperas simuladas de 1764 y 201 ms la etapa tardó 865 ms. Si ambas peticiones tardan 1764 ms, no hay ahorro. Pasan 178 pruebas offline, Ruff, mypy y git diff --check.

Despliegue autorizado de LiveKit `ifK2JipCZYzd` activo tras las pruebas. Reversión disponible a `9rYvXPzzHDC9`. La imagen se construyó con los archivos de ejecución de `fe161d7` y la mejora de `hybrid.py` que se incorpora en este cambio. Dos llamadas desde Edge al alias de desarrollo de Vercel, despliegue `rag-voice-agent-93mjjd4yu`, con el mismo WAV en inglés y voz ES.

- Primera pregunta sobre fotos en dos sesiones nuevas, 4203 y 2890 ms hasta señal audible. La búsqueda semántica tardó 1312 y 218 ms. En la primera ganó la petición original. En la segunda no hubo petición adicional. Los dos tiempos mejoran el anterior, pero no demuestran ahorro atribuible al cambio. En la primera transcripción apareció «partial» en lugar de «parcel», sin afectar a la respuesta.
- Seguimiento sobre la foto pendiente en 3234 ms. Dos fotos correctas y plazo de dos horas desde el registro sin reinicio, con citas de Incidencias v2 en páginas 2 y 3. Audio escuchado por fragmentos, cero paquetes perdidos de 2992. Sin regresión observada, se mantiene el despliegue. Credencial temporal de Vercel revocada.

## 17 de diciembre de 2026 · Preview de desarrollo

La Preview anterior tenía voz y biblioteca desactivadas por falta de configuración. Vercel tiene ahora `DOCUMENT_LINKED_PREVIEW=1` para las nuevas Previews de `codex/mvp-documental`. La interfaz usa la API pública de producción y avisa del consumo de cuota y almacenamiento reales. La sesión privada depende del dominio. Conviene conservar el enlace estable de la rama y usar PDF ficticios. El servidor de producción puede agrupar varias reservas bajo la IP de salida de la Preview.

Verificación previa al push con 173 pruebas offline, Ruff, mypy y sintaxis JS correctos. En Edge a 375 y 1366 px, con servicios simulados como desactivados, ambos espacios muestran el panel de error sin controles de llamada ni desbordamiento horizontal. Logística conserva los enlaces a las guías disponibles.

Rama `codex/mvp-documental`. Seguir [PLAN.md](PLAN.md). Las notas de los bloques iniciales describen las condiciones de aquella ejecución.

## 17 de diciembre de 2026 · Producción

Despliegue autorizado desde `codex/mvp-documental` sin commit ni push. [Dominio público](https://logistics-voice-agent.vercel.app/). LiveKit `ops-documents` versión `EsEeAZFBxuUM`, web `rag-voice-agent-ighd2k5jz`. Referencias anteriores para reversión coordinada: `49DD6XVMD2tP` y `dpl_5gMPYx1e6hDqAwTYdbssLzFZfRdx`. Conservar la base y los PDF v1.

- Supabase tenía pendiente la serie 202612130001–005. Se aplicó tras simular y se comprobaron permisos de alcance y búsqueda. Tres guías v2 listas con cinco páginas cada una. La configuración local no coincidía con el proyecto. El control de destino bloqueó la escritura y se usó la CLI autenticada del proyecto vinculado.
- Edge, micrófono sintético y proveedores reales. Logística ES conectó en 4,03 s. Desde el final de cada pregunta hasta señal recibida transcurrieron 3,09 y 2,73 s. Cubrió los dos intentos y la consecuencia del segundo fallo, y el plazo de devolución. Ambas citas correctas en página 2. Cero paquetes perdidos en 1383 recibidos. Se oyó una pequeña repetición en la primera respuesta. La muestra no permite descartar cortes intermitentes.
- Sin consumidor privado verificable en Railway. La limpieza autorizada retiró cinco originales pendientes desde el 11 de diciembre. Se activó ingesta en Vercel mediante tareas por documento, reintentos durante el sondeo y cron autenticado diario a las 04:15 UTC. El primer PDF quedó en cola por fallo del extractor. Se propagaron las rutas de módulos al subproceso sin pasarle claves y la repetición llegó a listo. La limpieza procesa hasta tres lotes de cien y el cron recupera una tarea pendiente. Aún no se ha observado una ejecución programada completa.
- Biblioteca EN desde una sesión nueva, PDF sintético de incidencias. 11,98 s desde la entrada en biblioteca hasta la disponibilidad, conexión en 4,56 s, respuesta en 2,97 s. Se escucharon las dos fotos correctas y se citó la página 2, con cero pérdidas en 1104 paquetes. Al colgar, pista desconectada y transcripción vacía. Ambos espacios de ensayo se cerraron y se verificaron cero páginas privadas restantes. Los dos originales quedan pendientes de la ventana de seguridad y de la siguiente limpieza.

### Verificación del despliegue final

Vercel `dpl_CibkcLGfna9dz8YwkQJtutdvyC7Z`. Coinciden los hashes de JavaScript, CSS y los tres PDF con los del árbol local. Se verificaron la definición activa de la tarea diaria y el rechazo HTTP 401 de una solicitud sin credenciales. La versión v2 quedó configurada para futuros despliegues de producción.

En logística EN, el primer turno se rechazó por un `ValidationError` al interpretar la respuesta del planificador. El siguiente cubrió el plazo de dos horas y la foto pendiente, con cita de Incidencias, página 3. Cero paquetes perdidos en 1337. Se desplegó el worker `f4yRGZiodFDf`, con un reintento de validación dentro de los cuatro segundos originales. La prueba controlada con salida inválida seguida de una válida pasó. Suite offline final de 172 pruebas superadas, Ruff y mypy correctos. Las evaluaciones generales de pago quedaron excluidas.

La repetición con `f4yRGZiodFDf` respondió ambas preguntas de logística EN en 3500 y 2547 ms. Los enlaces apuntaron a las páginas 2 y 3 de Incidencias v2. Cero pérdidas en 2232 paquetes. El primer turno atribuyó a las fotos datos que deben constar en el expediente. Se reforzó la conservación de sujeto, objeto y condiciones al responder. El tiempo desde abrir la demo hasta habilitar el botón varió entre 1,19 y 7,23 s. Las consultas HTTP posteriores tardaron 214–268 ms en configuración y 640–701 ms en catálogo. No se aisló la causa del arranque más lento.

Versión final de LiveKit `9rYvXPzzHDC9` en estado Running. Última llamada EN de logística en Edge con micrófono sintético. Demo disponible en 1,73 s, conexión en 3,27 s, primera señal de respuesta en 3328 ms. Describió correctamente las dos fotos sin exigir que el código figurase en la imagen. Se verificó el enlace `/examples/incidencias-v2.pdf#page=2`, sin pérdidas en 948 paquetes. No se repitió toda la matriz ES y privada tras este ajuste de instrucciones.

## 16 de diciembre de 2026 · Evaluación de la demo

Rama `codex/mvp-documental` sobre `9ec108f`. Se conservaron los cambios previos. Sin commit, push ni escrituras en producción.

### Entornos

- La Preview anterior enviaba la reserva de logística al servicio público de producción. No se usó ese camino para llamar. La biblioteca privada carecía de Supabase en Preview.
- [Preview aislada](https://rag-voice-agent-92f2kbcg0-alfez2804s-projects.vercel.app/) desplegada con `DOCUMENT_PUBLIC_DEMO_PREVIEW=0` y `DOCUMENT_SAMPLE_VERSION=v2`. Verificados READY, HTML, JS, CSS, configuración, manifiesto y HTTP 200 con cabecera PDF de las tres guías. El acceso está protegido por Vercel. Sin backend remoto de desarrollo no hay voz ni biblioteca privada allí.
- [Web local](http://127.0.0.1:8010/) con Supabase desechable en 56321, LiveKit local en 7880 y worker de voz en 8087. Ingesta de tres PDF ficticios de cinco páginas y verificación de disponibilidad. El perfil local selecciona v2 y mantiene las claves v1 para el entorno compartido. Los procesos y utilidades temporales de esta sesión no forman parte del despliegue.

### Evidencia de voz

- Llamadas WebRTC desde cliente Python local con entradas sintéticas y proveedores reales. Latencia desde el final del WAV hasta señal de audio recibida. Incluye detección del fin de turno. Muestra pequeña, sin extrapolar a Vercel.
- Biblioteca ES, cinco turnos. 2054, 3330, 3409, 2351 y 2490 ms. Ocho referencias coherentes con páginas sintéticas. Se oyó variación de timbre entre frases y una hora en punto leída con dos ceros. Una confusión fonética de STT provocó una aclaración. Dos síntesis del mismo texto con ajustes distintos no justificaron cambiar la voz. Se conserva la configuración de prosodia y se solicita a ElevenLabs desactivar el registro documental. La verbalización de horas exactas en español se aplica tras validar la evidencia. No se ha revalidado acústicamente en español.
- Logística EN inicial, cinco turnos sin citas útiles. En tres consultas aisladas el planificador produjo solo inglés y restringió archivos por afinidad. La búsqueda por archivo usa coincidencias léxicas sobre páginas en español. La búsqueda híbrida tampoco devolvió resultados para el plazo. Se añadieron términos bilingües y se limitó la aclaración a una pregunta de ámbito documental para evitar pedir identificadores.
- Repetición EN tras introducir consultas bilingües. 3110, 3810, 4231, 3320 y 3011 ms, mediana 3320 ms. Las cinco respuestas citaron las páginas pertinentes de Entregas (2), Incidencias (2 y 3) y Devoluciones (2 y 5). Se cubrieron ambos apartados de la pregunta sobre intentos. El audio recibido de esa respuesta fue continuo pero demasiado largo. El turno de las fotos descartó una frase y omitió la imagen del embalaje. Se ajustó después la concisión y la agrupación de enumeraciones. La versión final del planificador conserva el JSON de entrada y produjo términos bilingües en las tres sondas. Aún puede inferir posiciones por tema. No se repitió la batería completa con el último ajuste.
- No se ha demostrado una causa única de los cortes intermitentes. No hay medición de red entre Vercel y un worker remoto aislado. Una cita pertinente tampoco garantiza cobertura de todos los detalles.

### Verificación adicional desde Edge

Edge bloqueó el acceso a loopback al simular el origen remoto. Con la web local y micrófono sintético llegó a publicar una pista sin que se asignase trabajo al agente. Se reinició el supervisor temporal con capacidad para una llamada local y se observó un trabajo asignado y dos participantes. No se aisló el efecto del reinicio frente al cambio de capacidad. El límite es exclusivo del ensayo.

La llamada local desde Edge con el planificador final sí completó el caso de las fotos. En la pista recibida se escuchan ambas imágenes requeridas, sin corte audible en esa muestra. Cita correcta en Incidencias, página 2. La respuesta aún añade instrucciones no solicitadas. Tiempos de ese turno en ms, no sumables entre sí: detección de fin 1713, planificación 965, embedding 1245, SQL 79, primera frase validada 3247 desde el inicio del procesamiento y primer byte de síntesis 428. Al colgar, resumen de 43 segundos, cero elementos de transcripción y pista de reproducción desconectada. Falta comparar la misma prueba con servicios remotos de desarrollo antes de atribuir cortes a la red o al proveedor.

### Interfaz y privacidad

La demo abre mientras comprueba configuración y catálogo en paralelo, precarga el SDK cuando hay voz y descarta respuestas tardías de la biblioteca. Incluye enlaces a las guías, estado de fin de llamada y confirmación de borrado. Se redujo la frecuencia de dibujo del medidor. El aviso previo a la subida explica el almacenamiento, el procesamiento externo y el acceso desde el mismo perfil. El borrado revoca acceso y programa limpieza, sin garantía de purga instantánea ni de retención cero por terceros.

Edge sin desbordamiento horizontal en 375 y 1400 px. Subida sintética local, estado listo, cancelación con Escape y eliminación del espacio de ensayo verificadas. Suite offline de 162 pruebas superadas y 7 omitidas. En perfil v2, 26 pruebas de demo e ingesta superadas. Ruff, mypy (49 archivos), sintaxis JavaScript y diff sin errores.

Después de la llamada se ajustó el desplazamiento al colgar. Con transporte simulado en Edge se comprobó que la tarjeta de cierre queda visible en ventanas de 375, 1024 y 1400 px de ancho.

## 13 de diciembre de 2026 · Evaluación posterior al MVP

Sobre `9ec108f`, cambios locales sin commit. Dos intentos de llamada autorizados, worker con nombre único y Supabase desechable `ops-mvp-local`. Solo se enviaron datos sintéticos a los proveedores en las pruebas nuevas. Sin cambios en producción. La web manual de 8010 y su worker previo no se reiniciaron para esta evaluación.

### Diagnóstico y cambios

- **RF-04 a RF-06.** El registro local de dos llamadas contiene 11 turnos, cinco consultas con primera frase validada, una de ellas parcial con 12 líneas rechazadas, y dos resúmenes con error JSON y respuesta alternativa. Sin texto ni audio de esas llamadas. No se puede identificar la pregunta original ni el JSON exacto.
- Reproducción con el modelo real y extractos sintéticos. El modelo separó dos respuestas en bloques Markdown. El lector descartaba todo tras el primero. También procesaba cada línea indentada como un objeto independiente y silenciaba la falta de evidencia tras una frase válida. Ahora acepta bloques sucesivos y objetos multilínea acotados, valida cada frase antes de emitirla y distingue falta de respaldo de fallo de verificación. El planificador conserva las facetas en una búsqueda. Se pide un solo objeto compacto en resúmenes. El origen de los dos fallos históricos de resumen sigue sin confirmarse.
- **RF-06.** Antes se aceptaba un importe diferente del citado y se podía interpretar la fracción de una duración como un entero. Se contrastan decimales de una o dos cifras, signos y miles ES/EN con las páginas citadas. La comprobación sigue siendo parcial. No prueba equivalencia semántica, cantidades escritas con palabras ni todas las unidades.
- **RNF-02.** Con normalización desactivada, ElevenLabs omitió el separador en un importe sintético. Con normalización activa y alineación original en español documental se escuchó el importe correcto y se conservó el texto para las citas. Se piden frases completas sin coletillas y se añade punto a frases sin cierre que acaban en letra o número. Sin filtros de palabras ni llamadas adicionales por turno.

### Verificación y límites

- **RF-02, RF-03, RF-08.** Se subieron tres PDF sintéticos por espacio mediante la API local y se esperó a que estuvieran listos. El primer cliente agotó la espera de un evento de chat para un saludo excluido del historial. Se cerró el proceso temporal bloqueado tras solicitar la limpieza. El segundo cliente esperó al audio y completó cinco turnos ES por LiveKit con micrófono sintético. No se utilizó el navegador. Se registró un error de negociación al cerrar la sala una vez recibidos los cinco turnos.
- Se escucharon las cinco respuestas. Comprobación manual de las nueve referencias documento/página recibidas, incluidas repeticiones. Saludo sin citas, resumen con las cinco páginas, cuota y penalización en Club 1 y 2, salida en Viajes 1 con abstención sobre precio, cierre en Taller 2. El STT separó la pregunta compuesta en dos mensajes y el agente respondió a ambas partes. Ninguna referencia incorrecta en la muestra. Falta comprobar apertura visual y exactitud con corpus más amplios.
- Tiempo aproximado desde fin de envío del WAV hasta primera señal audible por turno, en ms, 1820, 3121, 3419, 2862 y 2740. Mediana 2862. Primera frase validada de las tres consultas en 1618, 1301 y 1693 ms desde inicio de enrutamiento. Sin comparación controlada de latencia ni medición de coste facturado.
- Proveedor de texto con evidencia fija, cinco turnos EN y tres ES. Se comprobó cobertura de ambas partes, citas y abstención. En inglés se recuperaron dos bloques separados. Sin audio EN. El ajuste final de puntuación y el refuerzo de unidades se verificaron fuera de la llamada, sin una tercera conexión.
- **RF-01 y RNF-04.** Ambos borrados de espacio devolvieron 202. Consulta agregada local posterior, siete documentos en borrado incluido uno previo, cero páginas asociadas y cero documentos con plazo de purga vencido. El borrado físico espera a la caducidad de la URL de subida más cinco minutos. No se verificó la purga final.
- **RNF-03 y RNF-06.** Suite offline del README, 157 superadas y siete omitidas por FastEmbed sin modelo local. Ruff check y mypy (49 archivos) correctos. Revisión fría y de coherencia realizadas. Queda una diferencia de formato preexistente en el condicional de desarrollo de `agent.py`.
- **Pendiente.** Se oyen cambios de tono entre frases y una lectura poco natural de la hora en punto. La comparación directa de segmentación automática frente a continua no justificó cambiar el modo. No se reprodujo la coletilla observada. Falta validar en audio inglés, interrupción y recuperación tras estos cambios, errores visibles y apertura de citas. No se declara cerrado B8.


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
