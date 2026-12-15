# Revisión global y cambio de motor — 2026-12-14, v5.1568

> Snapshot de la auditoría v5.1568. La [reparación posterior del cliente Qwen](REPARACION_CLIENTE_QWEN_2026-12-14.md)
> corrige sus contratos técnicos en v5.1569; la integración local y el cierre
> visual continúan abiertos. Los hallazgos de abajo describen el estado auditado.

## Dictamen

AutoAuto tiene avances técnicos comprobables, pero todavía no reúne la
evidencia necesaria para declarar estable el conjunto ni sustituido el motor
del Editor. Las máscaras medidas, las protecciones de personas y la limitación
de pasadas han mejorado casos reales. La integración del nuevo motor está por
detrás de su primera muestra visual: el cliente Qwen conserva defectos de
geometría, cancelación, transporte y configuración.

Qwen 2.1 Turbo es un candidato prometedor: mejora la anatomía en la muestra
de pies y entrega pelo negro y eliminación completa del casco en las nuevas
pruebas del astronauta. El terciopelo y la conservación local siguen sin
demostrarse. Estos casos con una semilla no acreditan ropa, postura, cuerpo,
cámara, fondo, objetos o varias personas en general. Recomiendo continuar su evaluación y corregir el contrato
del cliente antes de promoverlo a Auto. Esto es una recomendación de revisión;
no se ha cambiado el motor predeterminado.

Tampoco considero probado que el fallo de Qwen 2511 se deba a la cuantización
Q2 o a los 8 GB. El cliente limita todas las variantes a ocho pasos y usa el
encoder de edición anterior. Esa prueba mide esa receta concreta, no el techo
del modelo. El ejemplo oficial de 2511 usa `QwenImageEditPlusPipeline` y 40
pasos: [ficha oficial](https://huggingface.co/Qwen/Qwen-Image-Edit-2511).

## Alcance y fuentes

Revisión de AGENTS global/proyecto, MEMORY reciente e histórico pertinente,
README, spec/00–05, pendientes del Editor, investigaciones y reparaciones del
13–14 de diciembre, guía Android, código de las rutas afectadas y logs.
Se contrasta documentación con configuración, procesos, pruebas CPU y muestras
reales; no es una revisión línea por línea de todos los archivos del repositorio.

Base actual: rama `experiment/klein-9b`, HEAD `fd1b81c` (v5.1548), árbol local
v5.1568 con numerosos cambios sin consolidar. La revisión no hace commits ni
resets y conserva los avances de v5.1566–1568. El informe del reviewer de
v5.1565 acredita únicamente su snapshot; no aprueba los cambios de Qwen ni la
actualización posterior de ComfyUI.

## Qué está realmente instalado y seleccionado

| Elemento | Estado contrastado |
| --- | --- |
| Equipo | RTX 3060 Ti, 8 GB, 32 GB RAM |
| ComfyUI en disco | 0.48.2; el 0.19.0 de la investigación anterior quedó superado |
| Python de Comfy | Torch 2.8.0+cu128; no confundir con el CUDA 12.4 histórico del equipo |
| Candidato nuevo | Qwen Image 2.1 Turbo Q4_K_M, encoder Qwen3-VL W4A8 y VAE propio ya instalados |
| Escritorio | `editor_ui.default_engine=auto`; general/apariencia siguen configurados con LongCat |
| Selección Qwen | `edit.qwen_version=nsfw`; montar `qwen21` no lo convierte en default |
| Pasadas | `edit.max_passes=2`; la ruta dividida añade N−1 para atender N componentes |
| Reserva compartida | 2 GB; en 8 GB el launcher nuevo omite `--normalvram` |
| UIs encontradas | 7861/PID5064 y 7862/PID24416; registro activo de esta última declara v5.1563 |

Al iniciar la revisión 8188 no respondía. Se inició el ComfyUI ya instalado,
con los flags actuales y sin reiniciar las dos UIs, para ampliar las muestras.
Los procesos Gradio anteriores pueden conservar código anterior a v5.1568:
el disco actualizado no acredita que estén usando el launcher ni el cliente
nuevos. El launcher antiguo pasaba `--normalvram`, incompatible con el backend
nuevo. Abrir una sesión actual y verificar su versión forma parte de la
integración pendiente, respetando cualquier trabajo activo.

## Balance por función

| Función | Avance sustentado | Lo que sigue abierto |
| --- | --- | --- |
| Image Editor | Soporte por componentes, protección de personas, mejor pegado/tono y presupuesto de pasadas. Eliminación real de tacones en dos fotos. | Anatomía y anillo de tobillo en LongCat; validador global confunde piel nueva con calzado; versatilidad y nueve PASS visuales pendientes. |
| Cambio a Qwen | 2.1 entrega una muestra de pies mucho más natural; `_vision_body` inicializado evita perder la entrega de motores alternativos. | Contratos del cliente, exterior local, varias fotos/semillas/categorías y una sesión UI actual. No está promovido a Auto. |
| FaceSwap | Callbacks fotográficos reparados; contratos de preview y guarda de grano verdes. Historial de mejoras de EMA, perfiles y máscaras. | Banco representativo, vídeo completo, oclusiones/perfiles, continuidad, halo, parecido y nitidez. No se repitió el lote de 850 frames/hasta 655 facesets. |
| Generate | Contrato del default verde; evidencia HTTP anterior mantiene API de diez argumentos. | Render real con Comfy 0.48.2 y alternancia Editor→Generate. Tener 13 motores en el formulario no prueba los 13. |
| Animate | Contratos de auditoría y audio LTX verdes. | Vídeo nuevo con el backend actualizado, continuidad y alternancia con Editor/Generate; un fixture repetido no lo acredita. |
| Mejorar fotos | Auditoría CPU verde y mejoras previas de Autopilot/recuperación facial documentadas. | Diversidad de lotes, falsos positivos del medidor, preset extremo y aceptación visual actual. |
| Android | Cliente Kotlin y firmas legacy 9/8/10 documentados; el procesamiento reside en el PC. | APK instalada y edición/generación reales desde teléfono con el servidor actual. Firma HTTP correcta no equivale a prueba del móvil. |

La preferencia del Editor por cumplir instrucciones compuestas aunque cambien
caras no se extiende a FaceSwap: allí identidad y parecido siguen siendo
requisitos independientes.

## Opinión sobre la implementación

El proyecto ya dispone de piezas útiles para medir, limitar y componer regiones;
conviene integrar el candidato con ellas. Incorporar un grafo que genera una
buena imagen es un primer paso, pero no sustituye los contratos del Editor.
El manager concentra miles de líneas y muchas ramas con contratos diferentes:
el fallo `_vision_body`, la cancelación omitida y las recetas especiales son
señales concretas del coste de mantener esa coordinación. Recomiendo un contrato
común de cliente para configuración, canvas, cancelación, tiempos y registro
de ejecución, aplicado al candidato antes de ampliar excepciones en el manager.
No se ejecuta una refactorización general durante esta auditoría.

La abundancia de pruebas CPU es valiosa para evitar regresiones de despacho,
pero faltan pruebas reales que unan las piezas tras cambiar dependencias.
Los documentos deben distinguir instalación, funcionamiento técnico,
cumplimiento de la instrucción y aceptación visual. Son cuatro estados
diferentes; mezclarlos ha hecho que avances parciales parezcan cierres.

## Hallazgos que impiden promover el nuevo cliente

### A. Geometría incorrecta en recortes no alineados

`qwen_edit_comfy_client.py:134–144` reduce ancho y alto por separado a múltiplos
de 64. La entrada 101×77 pasa a 64×64: cambia la proporción. En 2.1 el retorno
se restaura al tamaño de esa variable ya modificada, no al tamaño original.
Reproducción CPU sobre el método real: devuelve 64×64 para una entrada 101×77.
Debe conservarse geometría con preparación/restitución coherentes, como las
utilidades de canvas ya existentes; otro resize posterior no recupera lo perdido.

### B. Cancelación y esperas sin contrato común

El cliente acepta `**kwargs` pero no consume `cancel_check` ni el progreso.
Además, la rama Qwen del manager no los pasa en su `gen_params`. El contrato
reproducido recibe una cancelación ya solicitada y aun así publica el trabajo;
el callback no se consulta. Upload, envío de workflow y descarga no tienen
timeout HTTP; el supuesto límite de 30 minutos cuenta iteraciones, no tiempo
monotónico. Esto puede ocupar la GPU compartida mucho más de lo anunciado.

### C. Upload y aislamiento de pruebas

El nombre de entrada usa segundos del reloj y el workflow ignora el nombre y
subcarpeta que devuelve `/upload/image`. Una colisión/renombrado puede hacer
que se procese otra entrada. Reproducción CPU: el servidor devuelve
`isolated_review/renamed_by_server.png` y el workflow conserva el nombre pedido.

`probe_engine_compare_20261214.py` cambia temporalmente el JSON de producción
y lo restaura en `finally`. Una UI concurrente puede leer la variante de prueba;
un cierre abrupto la deja cambiada y una restauración puede pisar otra edición.
No debe reutilizarse como banco concurrente sin aislar configuración. Las nuevas
muestras directas de esta revisión no escriben ese JSON y registran sus hashes.

### D. Comparación de recetas y semilla

Solicitar 40 pasos a 2511 produce ocho. La variante usa
`TextEncodeQwenImageEdit`, mientras el backend también dispone del nodo Plus.
La semilla cero se convierte en una semilla de reloj en variantes anteriores
por `seed or ...`; 2.1 sí conserva cero. Modelo, receta y pipeline deben quedar
registrados juntos para una comparación válida. No recomiendo descargar otra
cuantización a partir del fallo actual.

### E. Configuración y preservación del exterior

Archivos de pesos, URL, resolución y receta 2.1 están dentro del cliente. Ese
prototipo debe entrar en la configuración existente antes de convertirse en
motor principal, respetando NO HARDCODE y sin nuevas listas de palabras.

En la entrega completa 2.1 ya existente, frente al mismo original, se cuentan
80.279 píxeles fuera de la semilla de pies dilatada 20 px con diferencia máxima
RGB >8; 26.603 están en las primeras 700 filas. Con umbral >16 son 12.846 y
8.350, respectivamente. Son diferencias de píxel, no un diagnóstico automático
de daño visual; sí impiden afirmar que únicamente cambiaron los pies.
La rama Qwen global no acredita el contrato de integración local de LongCat.

### F. Estado del motor sin ejecución registrada

Qwen no participa en `allow_model`/`record_execution`, usados por el cliente
Flux y el estado de la UI. Al ejecutar su método dentro de `begin_execution`,
la reproducción devuelve imagen pero el registro conserva cero modelos y el
formateador dice «Motor ejecutado: sin ejecución registrada». La integración
debe registrar modelo y variante reales y respetar la política antes del upload.
No se ha verificado un rechazo de política real en la UI; la carencia de
instrumentación sí está reproducida en el contrato CPU.

## Evidencia ejecutada en esta revisión

Carpeta: `logs/revision_global_v51568_20261214/`.

| Verificación | Resultado y límite |
| --- | --- |
| Ruff de producto completo, excluyendo Comfy vendorizado | PASS; `ruff.txt` |
| AST de 140 Python y carga de 25 JSON | Sin errores; `static_report.json` |
| `git diff --check` del árbol actual | Exit 2, 82 avisos de espacios finales en código existente; `git_diff_check.txt`. No se hace limpieza cosmética de producto en esta revisión. |
| Nueve probes de Editor, FaceSwap, Enhance, Generate, Animate/audio y memoria | Todos exit 0; `cpu_report.json`. Arnés CPU sin HTTP: no es regresión real del backend nuevo. |
| Contratos defectuosos del cliente Qwen | Reproducidos; `qwen_client_contract_findings.json` y script/log. HTTP simulado explícito: prueba defectos de contrato, no inferencia. |
| Inspección real LongCat/Qwen2511/Qwen2.1 ya generados | Qwen2.1 mejora el caso de pies; 2511 añade tacones y estropea el suelo. Mismo caso/semilla, recetas distintas. |
| Diferencias del exterior | `qwen_existing_evidence_metrics.json` y contact sheet PNG |
| Muestras adicionales nuevas de Qwen2.1 | Resultados e inspección en el apartado siguiente y `qwen21_additional_real/report.json`; cliente directo, sin integración del manager. |
| UI HTTP real de v5.1568 en puerto temporal | PASS: título correcto, 175 endpoints, descubrimiento Generate con 13 motores y firmas Android 9/8/10. `ui_http.json`/`.txt`; servidor propio cerrado al terminar. No es interacción gráfica ni generación. |
| Enlaces Markdown de nueve documentos actualizados | Sin enlaces locales rotos; `markdown_links.json` |

La prueba completa existente de Qwen2.1 tardó 159,09 s (motor 57,8 s); 2511,
253,81 s (motor 127,9 s). Ambas registran `compliant=False`: el estado de ese
verificador no es ni PASS visual ni demostración suficiente de fallo visible.
No se comparan tiempos del motor con tiempos de todo el pipeline como si
midieran lo mismo, ni se promete mayor rapidez global por la primera muestra.

El build verde conservado de v5.1565 es el lanzador PyInstaller, que ejecuta
Python externo. No empaqueta ni valida pesos, nodos y editor. No hay build ni
reviewer nuevos de todo v5.1568 y esta auditoría no firma el cierre del producto.

## Continuación del cambio de motor

Se amplió el banco con la foto del astronauta y las instrucciones históricas
de pelo negro, traje de terciopelo azul y eliminación del casco. Se usa el
cliente real, ocho pasos y semilla 424242, sin alterar el default/configuración;
se comprueba cola vacía antes de cada envío y se guardan entrada, salida,
tiempo, hash de código, ruta de pesos y estadísticas del backend. La inspección
del agente, sin PASS visual del usuario, da estos resultados:

| Instrucción | Tiempo del cliente | Observación visual |
| --- | --- | --- |
| Pelo negro | 198,08 s, primera carga | Pelo negro convincente, sin el moteado gris documentado en el caso anterior. Cambian detalles de cara; no demuestra preservación local exacta. |
| Traje de terciopelo azul | 53,05 s | Azul aplicado al traje. La textura de terciopelo no queda demostrada con claridad: cumplimiento parcial de la instrucción compuesta. |
| Eliminar el casco negro | 52,39 s | Casco completo eliminado; se reconstruyen brazo/traje y fondo en la zona que tapaba. No se aprecia el borrón oscuro documentado en la entrega anterior. |

Las comparaciones con entregas anteriores son observacionales, no un A/B con
pipeline, dependencias y tiempos de carga controlados. Las tres nuevas salidas
son 512×512, sobre una misma foto y semilla, y no validan por sí solas la
integración del manager, los nueve tipos ni otras fotos. El hash del JSON
compartido antes/después coincide (`config_unchanged=true`). No hay scripts
de prueba nuevos que alteren el default ni el archivo de selección.

![Original y tres salidas reales de Qwen2.1](../logs/revision_global_v51568_20261214/qwen21_additional_comparison.png)

La secuencia que recomiendo para una promoción revisable es reparar los
contratos anteriores, comparar integración local y edición estructural con
varias fotos y semillas, y completar la matriz vigente de nueve categorías.
Después, probar en una UI actual el recorrido Editor→Generate→Animate y los
endpoints Android; FaceSwap/Enhance requieren su aceptación propia. La decisión
de cambiar Auto debe apoyarse en esos resultados y en el PASS visual del
usuario, con la configuración anterior disponible para volver atrás.

## Documentación y continuidad

Se sincronizan README, principios, arquitectura, guía del Editor y pendientes
con v5.1568; la investigación de modelos se actualiza al estado instalado.
Los informes de v5.1553–1566 se conservan como snapshots y no como aprobaciones
del código actual. La investigación anterior contenía inferencias causales y
cifras sobre rechazos que no se midieron localmente: no acreditan el requisito
«sin censura». No se instala ningún encoder alternativo durante esta revisión.

La memoria de continuidad correcta está en `D:/super-brain`, con AutoAuto
registrado desde el 13/12. Las notas históricas que lo daban por vacío no
describen su estado actual. Se añade análisis, entrada nueva e índice, sin
modificar brief/reglas ni entradas previas del log. Esta revisión cambia
documentación y produce evidencia diagnóstica; conserva la versión v5.1568.
