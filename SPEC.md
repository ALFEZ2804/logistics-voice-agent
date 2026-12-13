# SPEC — Voice Document Agent (MVP)

## Objetivo

Construir una experiencia inspirada en los cuadernos de NotebookLM, con la voz como interfaz principal. Un CEO de una startup debe poder abrir la aplicación, elegir «Create your own agent», subir varios PDFs y conversar de forma natural sobre ellos, sin configuración técnica. La demo pública de logística muestra el mismo producto con fuentes de ejemplo.

## Requisitos funcionales (RF)

- **RF-01. Espacios de conocimiento:** crear un único espacio documental privado y temporal por sesión anónima, sin registro ni inicio de sesión visible. Recuperar sus documentos al recargar desde el mismo navegador mientras la sesión y la retención sigan vigentes. Permitir eliminar documentos y el espacio completo. Mantener «Create your own agent»; no implica desplegar un worker por espacio.
- **RF-02. Documentos:** subir varios PDFs con texto seleccionable, procesarlos automáticamente, mostrar su estado y permitir consultarlos y eliminarlos.
- **RF-03. Voz:** conversar en español e inglés, con varios turnos, preguntas de seguimiento e interrupciones naturales.
- **RF-04. Inteligencia conversacional:** el agente debe interpretar autónomamente la intención del usuario y decidir cómo responder, sin depender de enumerar manualmente todas las formulaciones posibles. Debe mantener interacciones conversacionales naturales, incluyendo saludos, agradecimientos, aclaraciones, despedidas y preguntas sobre sus capacidades, sin necesidad de consultar los documentos. Las respuestas factuales y los análisis deben fundamentarse en las fuentes disponibles. Ante peticiones ajenas a su ámbito documental, debe explicar amablemente su propósito y reconducir la conversación. Debe utilizar el contexto de la conversación para interpretar preguntas de seguimiento.
- **RF-05. Comprensión documental:** listar fuentes, explicar de qué tratan, responder preguntas concretas, resumir y comparar documentos y resolver referencias a turnos anteriores.
- **RF-06. Fundamentación:** responder sobre los documentos con evidencias y citas a páginas verificables; pedir aclaración o abstenerse cuando falte información. Diferenciar ausencia de evidencia de errores técnicos.
- **RF-07. Demo:** la demo logística debe utilizar el mismo flujo conversacional y documental que los espacios privados, con fuentes públicas de solo lectura.

- **RF-08. Interfaz y navegación:** pantalla inicial con «Logistics demo» y «Create your own agent», acceso al espacio privado de la sesión, si existe, y navegación clara. Dentro del espacio, mostrar las fuentes, su estado, las acciones de gestión y la conversación por voz con transcripción y citas que abran la página original.
- **RF-09. Interacción y feedback:** subida múltiple con procesamiento automático y progreso por documento; estados de llamada (conectando, escuchando, procesando, hablando y finalizada), controles de micrófono y finalización, e indicación visual de actividad de voz.
- **RF-10. Errores y recuperación:** mostrar errores comprensibles y accionables de permisos de micrófono, subida, procesamiento, conexión y servicios. Permitir reintentar cuando proceda sin perder documentos ni el espacio; distinguir errores técnicos de falta de evidencia y evitar estados de carga indefinidos.

## Requisitos no funcionales (RNF)

- **RNF-01. Simplicidad:** minimizar complejidad, duplicaciones y orquestación propia innecesaria. Reutilizar el código y los servicios que aporten valor; no imponer una arquitectura concreta sin evidencia.
- **RNF-02. Naturalidad y latencia:** respuestas fluidas, sin cortes recurrentes ni necesidad habitual de repetir preguntas. Preservar el streaming cuando sea compatible con la fundamentación; medir latencia por etapas antes de fijar umbrales.
- **RNF-03. Fiabilidad:** gestionar errores de proveedores, formatos inesperados, cancelaciones y múltiples turnos sin bloquear la sesión ni inventar respuestas.
- **RNF-04. Seguridad y privacidad:** autorización y aislamiento por usuario y espacio, también en retrieval y citas; secretos solo en backend, protección ante instrucciones maliciosas en documentos, límites de uso, retención temporal configurable y borrado efectivo de archivos y datos derivados al eliminar una fuente, eliminar el espacio o vencer su retención. Evitar datos privados en logs.
- **RNF-05. Desarrollo:** mismo código funcional en local y producción, configuración equivalente y worker de desarrollo aislado. Poder probar cambios localmente sin desplegar ni afectar a usuarios reales.
- **RNF-06. Evaluación y observabilidad:** pruebas offline, evaluaciones opt-in con proveedores reales y pruebas de voz; trazabilidad de intención, retrieval, generación, citas, errores y latencia. Mantener costes razonables.
- **RNF-07. UX/UI:** interfaz profesional, intuitiva, coherente con la estética oscura y naranja existente, adaptable a escritorio y móvil. Estados vacíos, de carga y error claros; controles accesibles y feedback inmediato. Sin configuración de modelos, registro ni inicio de sesión visible para ninguno de los dos modos; informar de los límites de privacidad y persistencia de sesiones anónimas. No imponer una distribución visual concreta.

## Criterios de aceptación del MVP

1. Crear un espacio, subir tres PDFs, comprobar que están listos e iniciar una conversación.
2. Responder naturalmente a «Hola, ¿me escuchas? ¿Estás ahí?», sin tratarlo como búsqueda documental.
3. Contestar qué documentos hay, de qué tratan, una pregunta factual, una comparación y una pregunta de seguimiento, con citas correctas cuando correspondan.
4. Responder correctamente ante falta de evidencia, sin confundirla con errores técnicos.
5. Completar una conversación de al menos cinco turnos, en ES y EN, y recuperarse tras una interrupción; verificar el audio en una llamada real.
6. Demostrar con dos sesiones anónimas independientes que ninguna puede acceder a los documentos privados de la otra; verificar que eliminar una fuente o un espacio impide utilizar sus datos en nuevas respuestas y que la caducidad elimina los archivos y datos derivados.
7. Reproducir el flujo en local con el worker local, sin redesplegar producción; ejecutar las pruebas relevantes antes de promover cambios.

8. Desde la pantalla inicial, crear o recuperar el espacio privado desde el mismo navegador sin instrucciones externas ni registro; subir varios PDFs de una vez y visualizar el estado individual de cada uno. Durante la llamada, distinguir los estados del agente, leer la transcripción y abrir una cita en su página original.
9. Verificar el comportamiento visible ante un PDF no válido, permiso de micrófono denegado y fallo de conexión o proveedor: mostrar un mensaje comprensible y una acción de recuperación cuando corresponda, sin perder las fuentes existentes ni exponer detalles internos.

## Fuera de alcance

Profesor, examen, aprendizaje guiado, generación de materiales educativos, integraciones externas, personalización avanzada, registro y gestión de cuentas, múltiples espacios guardados por usuario, recuperación entre dispositivos y persistencia del historial de conversaciones entre llamadas. No son requisitos del MVP.
