# Pendientes — Image Editor y selector «Tipo de edición» (2026-11-13)

## Cierre 2026-12-15 - v5.1583 (estado vigente)

Bloque 13:41–15:50 **cerrado en código y documentación**: v5.1579
(composición por cláusulas), v5.1580 (contrato de cámara), v5.1581
(guarda de costura), v5.1582 (cabeza focal entre caras detectadas) y
v5.1583 (composición general sin hardcode) están implementados,
verificados con probes + gate 14/14 y pusheados (`experiment/klein-9b`,
último `bb51106`). Valoración del usuario (2026-12-15): «por ahora va
todo bien». Torch se queda en cu128 por decisión expresa (el aviso
cu130 de ComfyUI no es un error; cero errores CUDA medidos).

**Abiertos (sin cambio desde el detalle de abajo):**

1. Veredictos visuales por muestra: la sesión 17:27 ya está revisada
   contra las salidas (calvo+piernas ejecutado al 3er intento con un
   tacón residual; cámara a la izquierda OK; «signo de cuernos» FALLÓ
   —sale una «V» de paz— limitación de prompting/modelo; sujetador
   mini OK pese a la errata «SUJETADO»). Ninguna categoría se declara
   resuelta sin PASS visual por muestra; quedan por veredicto del
   usuario las salidas concretas y el prompt de las 15:50 repetido.
2. Residual sin evidencia de piel (pie con media/tight; «pants» sobre
   la sombra entre piernas): pendiente una medida por color de la
   prenda retirada, no por piel.
3. La UI no guarda la imagen de entrada (limita auditorías entrega vs
   original); el contador «shoes» sobre pies descalzos gasta un
   reintento de ~50 s. Respaldo diminuto tras descartar objetivo en
   otra persona cerrado en v5.1590 (conserva sin gastar pasadas).
4. Granulado de FaceSwap: medido en frames debug (global ≈ original;
   en cara f1 +26 % dentro del presupuesto 1,3 del limitador, f3 −35 %).
   Pendiente un render actual del usuario para medir su caso y decidir
   `photo_flat_noise_max_gain` (1,3→~1,15) con la medición delante.

5. Mejorar fotos: batería en verde; franjas con segunda pasada medida
   (v5.1584), normas en config + «Hiperrealista» (v5.1585/v5.1586,
   rejilla en v5.1587) y **nocturnas retuneadas por medición**
   (v5.1588: la curva de luz dura lavaba la piel, retención
   0,50–0,68 → 0,82–0,93 con curva suave). Abierto el PASS visual del
   usuario en «Restauración extrema» (H-ENHANCE-EXTREMO-20261204), en
   «Hiperrealista» sobre fotos reales (y su entrada en Autopilot) y en
   las nocturnas sobre fotos nocturnas reales. Auditoría completa de
   los 17 presets hecha en v5.1589 («Sin bandas» no quitaba bandas:
   activación 80→60 en config, medido 0,898→0,031). Siguiente revisión
   pedida: logs de las últimas ediciones y granulado de FaceSwap.

## 2026-12-29 - v5.1648

v5.1648: Image Editor — revisión de `logs/ui_start_20261229_170609.log`.
(1) «remove/quitar/quitarse/poner» fuera de las anclas de `attribute_body`,
`attribute_uncover` y `body_exposure_local`: «remove the boy», «remove the
boy's shadows», «remove the spoon/car/lamp», «quita al hombre» → body 0 y
structural remove; «sin blusa», «sin zapatos», «sin medias», «quitar la
ropa», «remove her clothes», «desnuda» siguen body>0 uncover. (2) Si CLIPSeg
no mide el objetivo compuesto, `_build_object_removal_mask` prueba las
palabras de contenido en orden inverso y usa esa consulta en refine y
oclusión; «boy's shadows» → «boy» 10.4 %, máscara 12.5 % (antes 0.6 %).
(3) `qwen_edit` entra en la rama «Structural remove → Flux Fill inpaint»:
la retirada se ejecuta en Flux Fill con máscara (`grow_mask_by=48`, prompt
local «Remove the … completely») en vez de Qwen sin máscara (residual 22–23 %).
Probe nuevo `probe_editor_remove_person_qwen_fluxfill_20261229.py` PASS;
skin-color 19/19, global-skin 12/12, target-zone 8/8, shoes 4/4, partial
PASS, remove-skip-focal 5/5, py_compile/Ruff/git diff --check PASS.
Pendiente: PASS visual real reiniciando app y ComfyUI; sin commit/push.

## 2026-12-29 - v5.1647

v5.1647: Image Editor — revisión de `logs/ui_start_20261229_144022.log`.
(1) Reconciliación local por piel: `_local_skin_accepted` nunca se activaba
en la rama de fallo de `_vision_zone_pass`; «sin medias» gastaba un reintento
(~50 s) con piel 32 %→57 % entregada 57 %. Ahora consulta
`_skin_passes_strongly()` (helper puro `_skin_shares_pass_strongly`, umbrales
de config) y no deja `TARGET_RESIDUAL_FAIL`; la global sigue después.
(2) «la piel debe ser de color natural»: «skin»/«piel» estaban en las anclas
de cuerpo/retirada/edad y daban BodyTransform=0.25/uncover; salen de esas
anclas (siguen en `attribute_skin`) y `attribute_recolor` acepta «colour».
Medido: body 0.019/0.000, dir change; zapatos/desnuda/bare/camiseta siguen
uncover. (3) CLIPSeg: caché acotada de 8 máscaras por prompt+imagen (PNG en
memoria); misma foto+consulta = 1 inferencia. Probe nuevo
`probe_editor_skin_color_local_20261229.py` 19/19; global-skin 12/12,
target-zone 8/8, shoes 4/4, partial PASS, focal PASS, optimizaciones 10/10;
mixed-direction 12/16 igual que antes (4 fallos preexistentes). Sin render
real ni PASS visual. Sigue abierto «quita el tatuaje»→body/uncover.

## 2026-12-29 - v5.1646

v5.1646: FaceSwap — el render real 16:28–16:40 (`process_20261229_162819.log`)
midió 0,7–0,8 FPS (ETA ~135 min) con GPU 1–10 % (picos 40–56 %), CPU
50–100 %, RAM libre 2–4 GB y VRAM 7,5–7,9 GB de 8 GB. Se añadió medida
por etapa (`[PERF]` cada 100 frames: detección, swap, escritura AVI,
total), cancelación revisada en el bucle con borrado del `.temp.avi` en
`finally`, y aviso de batch honesto (1 worker secuencial). `py_compile`,
Ruff y `probe_batch_cancel_contract.py` PASS. Pendiente: verificar
`[PERF]` y la limpieza en un render real (UI no reiniciada); el salto de
detección cada N frames no se aplicó (riesgo de calidad, esperar medida).
El render se detuvo en el frame 549 y dejó `output/…temp.avi` (247 MB)
sin borrar; no se eliminó desde aquí.

**Revisión de logs del Image Editor (sesión 14:40, `logs/ui_start_20261229_144022.log`):**
1. «el hombre debe ser calvo» (14:48): OK; pelo 32,6 %→0 %, verificación
   medida cumple, VLM positivo, guardado `edit_1798552089.png`.
2. «la mujer debe ir sin zapatos» (14:53): «Medición local ambigua: se
   conserva el objetivo original»; «Máscara VACÍA para 'person'»; luego
   «Verificación del objetivo: «shoes» sigue medido en la foto (persona
   unida a la zona medida); cumplimiento visual no verificado» → reintento.
   El objetivo se unió a toda la silueta (548.639 px) y sigue sin
   confirmación visual.
3. «la mujer debe ir sin medias en las piernas» (15:10): el motor sí quitó
   las medias (piel en la zona 32 %→57 %), pero la nota dice «sigue medido
   en la zona (76 %): el motor no lo quitó», lanza un reintento (+~50 s) y
   luego otro componente; al final guarda porque la reconciliación por piel
   (69 % vs 28 %) lo considera eliminado. Mismo patrón que v5.1644: la nota
   local «el motor no lo quitó» sigue provocando reintentos caros aunque
   la medida de piel ya acepte.
4. «la piel debe ser de color natural» (15:17): se descarta con «Cambio
   corporal sin selección: el marco no se reinterpreta; se conserva la
   foto» y «Sin cambios medidos; no se guarda una copia idéntica». El
   analizador dio BodyTransform=0.25/Appearance=0.00 y la ruta de cuerpo
   sin selección lo bloqueó: petición de color/tinte sin efecto.
5. Velocidad/recursos: CLIPSeg recalcula la misma máscara 5–6 veces por
   intento («cobertura=12.7%» repetido); el modelo se descarga y recarga
   de VRAM entre pasadas («Modelo descargado de VRAM»); cada intento
   residual cuesta ~49 s.
Siguientes arreglos editados (no hechos): unificar la nota local con la
medida final de piel también aquí para no reintentar tras aceptar; no
bloquear «color/tinte de piel» en la rama de cuerpo sin selección;
caché de máscara CLIPSeg por prompt+imagen en el mismo intento.

## 2026-12-29 - v5.1645

v5.1645: cierre de versión y commit/push de v5.1641–v5.1644 (sin cambios
de procesamiento). Sigue pendiente el PASS visual real en UI reiniciada.

## 2026-12-29 - v5.1644

v5.1644: la sesión real `ui_start_20261229_014011.log` («sin zapatos y sin
pantalones», v5.1642) marcó ambas cláusulas «aplicada pero NO confirmada»
aunque la verificación global por piel ya decía «considera el objetivo
eliminado» (72 % y 91 %). El aviso local de residual quedaba en la nota y
el compuesto reintentaba entero; el segundo intento perdió los pantalones
y `edit_1798505866.png` guardó el pantalón puesto (`edit_1798535201.png`
de una corrida posterior sí quita ambos). Además el dueño del objetivo no
se reasignaba: la medida cruda veía un resto sobre el sujeto y la
localizada caía entera sobre la otra persona (373.260 → 0 px). Ahora
`_measure_named_target_zone` comparte la medida final entre confirmación y
reasignación, y el veredicto global `skin_accepted`/`clean` retira el aviso
local superado. Probe nuevo 12/12, target-zone 8/8, shoes 4/4, compuestos
PASS, optimizaciones 10/10, Ruff y py_compile PASS. **Pendiente PASS visual
y render real** (no se reinició UI ni ComfyUI); el dueño se verificó con
CLIPSeg real sobre `edit_1798535201.png` (reasigna a la dueña, 1 cara).

## 2026-12-28 - v5.1641

v5.1641: la zona de un objetivo nombrado puede ser de otra persona y la ruta
antes descartaba el objetivo entero editando al sujeto equivocado. Medido en
la foto de dos mujeres: «shoes» 154.687 px en la persona izquierda (4.349.689
px, cara izquierda) mientras la silueta «The woman» era la derecha (3.416.063
px, 284 px de solape). La ruta caía a la zona de instrucción (674.279 px,
piernas incluidas) y guardaba un resultado que editaba a la derecha y dejaba
los zapatos. Ahora `_confirm_named_target_zone` mide primero el objetivo a
foto completa y `_resolve_named_target_owner` reasigna el sujeto al componente
de «persona» que lo contiene. Medido: sujeto nuevo 4.349.689 px (1 cara),
zona 257.423 px confirmada (solape con el objetivo 146.788 px). Probe nuevo
`probe_editor_named_target_owner_20261228.py` 7/7 (CLIPSeg CPU, sin generar).
Probes rápidos target-zone 8/8 y shoes-residual 4/4; barefoot 30/33 antes y
después (3 fallos preexistentes del stub). Pendiente: render real/PASS visual
(ComfyUI no estaba activo en este turno y no se reinició la UI); no se
declara resuelto visualmente. El reasignamiento exige 2+ personas y objetivo
nombrado.

## Estado vigente 2026-12-15 - v5.1583

v5.1583: composición por cláusulas para cualquier tipo de edición sin
hardcode. La sesión 15:50 no hizo nada dos veces («calvo + sin ropa en
las piernas»): la elegibilidad exigía body en todas las cláusulas y
«calvo» mide apariencia local. Ahora vale toda cláusula con intención
medida (cualquier flag de las facts; pose sola exige evidencia
distintiva del analizador), con firma de objetivo de retirada o de
adición; la cámara mantiene su ruta combinada propia. Honestidad:
cláusula sin cambios no cuenta como aplicada y fuerza compliance
negativo. Cortes 0,08/0,12 de la cabeza focal a config. Probe de
composición y versatilidad actualizados PASS, gate 14/14. Pendiente:
repetir el prompt de las 15:50 en v5.1583 con veredicto visual.

v5.1582: la cabeza focal compite entre todas las caras detectadas. La
sesión 15:03 («el hombre debe ser calvo») editó la cabeza equivocada:
el perfil del hombre (det 0,402) quedaba fuera del suelo de
credibilidad y el respaldo ancló en la mujer creíble. Ahora una
ganadora no creíble manda si su solape es decisivo y su área ≥10 % de
la mayor candidata (config); el bloqueo del respaldo por referente
descartado cubre todos los motores. Probe nuevo PASS, gate 14/14.
Pendiente: repetir «el hombre debe ser calvo» en v5.1582 con veredicto
visual. Torch se queda en cu128 por decisión del usuario.

v5.1581: guarda de costura de pegado en pasadas de zona — el paso a
través del contorno de la zona medida se compara entrega vs original
sobre el mismo contorno; si los ratios mediano/medio ≥2,0 y el delta
mediano ≥8 (config `seam_verification`), el candidato se rechaza como
la destrucción de cuerpo. Medido: costura real 1797339778 ratio 3,50/
+15,0; pegado limpio real 1797341149 ratios ≤0,40. Probe nuevo PASS,
gate 14/14. Pendiente: reiniciar la UI y repetir con veredicto visual.

v5.1580: probe de cámara fuera del gate actualizado al contrato v5.1531
(sin señal → azimut hash no frontal determinista); estaba en rojo desde
el 2026-12-10 por expectativas obsoletas, no por bug. PASS completo
(10 direcciones, 15 genéricos, 96 combinaciones entrenadas, suelo de
medición). Sin cambio de comportamiento. Pendiente: medida de costura
de pegado local (la aceptación por piel no la ve; ver v5.1579).

v5.1579: compuesto corporal por cláusulas (opción C). Sesión 13:41
revisada: juntas fallaban (ropa interior perdida en 9052, bikini de la
mujer pegado por la silueta de la niña en 9778, retiradas múltiples sin
efecto en 0439/0840) y sola cada cláusula sí iba. Ahora cada cláusula con
firma medida distinta (sujeto × objetivo × dirección) se ejecuta sola
por su ruta natural, encadenando la imagen, con su tope de pasadas.
Probe nuevo PASS + gate 14/14. Pendiente: reiniciar la UI (sigue en
v5.1578 en memoria) y repetir los compuestos de la sesión 13:41 con
veredicto visual; sin declarar ninguna categoría resuelta.

v5.1578: la zona de un objetivo local puede ser de otra persona (medido:
«sleeves» 100 % sobre el hombre, 0 % sobre la mujer nombrada) y aun así se
confirmaba. Ahora los componentes mayoritariamente ajenos se descartan
(config, 0,5); lo que cuelga fuera de la silueta se conserva. Y un plan
compuesto sin ninguna cláusula ejecutada ya no devuelve la foto intacta:
sigue la instrucción completa por la ruta normal. Gate 14/14. Pendiente:
reiniciar la UI (sigue en v5.1577 en memoria), repetir «top sin mangas»,
el compuesto de delgadez/top y el añadido de persona; veredictos visuales
sin declarar. «Que la foto parezca actual» mide cero ejes en español:
iría a régimen global sin ancla (regenera todo, con deriva).

v5.1577: revisión de la sesión 11:29. «sin medias» y el perfil, bien; «sin
zapatos» visualmente bien pero con veredicto negativo (pies cubiertos por la
media: la evidencia de piel de v5.1576 no aplica; pendiente medida por color
de la prenda retirada). El añadido de persona fallaba por el splitter
compuesto: «…, de rodillas un hombre calvo» se separaba como subedición y
afeitaba al hombre existente. Corregido: el fragmento sin predicado se
fusiona con la adición anterior cuando a esta le falta su objeto. Probe
11/11, gate 14/14. Pendiente: reiniciar la UI y repetir el añadido y la
prueba de postura «a cuatro patas» (v5.1575) con veredicto visual.

v5.1576: el falso residual de «sin zapatos» (la máscara «shoes» sobre el pie
desnudo medía 68-78 % de piel) ya no fuerza reintento: reconciliación por
piel sobre mascara∩zona (≥55 % y mejora ≥25 pp, en config). Limitación
medida: «pants» sobre piernas desnudas dispara sobre la sombra entre
piernas (1,6 % de piel), pendiente de una medida por color de la prenda
retirada. Revisión CUDA de la sesión 09:34 sin errores (solo avisos:
torch cu128 < cu130 que pide ComfyUI 0.48.2, sin triton/sageattention);
no se subió torch sin aprobación. Gate 14/14. La UI en marcha sigue en
v5.1575 en memoria hasta reiniciar. Sigue pendiente el PASS visual de
«LA MUJER ESTA A CUATRO PATAS» (realineado de color v5.1575).

Color revisado antes de la prueba de postura. La piel de las
ediciones regionales es fiel (coincide con la misma piel del original
dentro de ±3 RGB). Lo que fallaba era la regeneración global: `Color
OK vs original (sat ratio 0.82)` con 10 % menos de saturación real en
el 37,6 % del cuadro que no cambió, y el vigilante no podía disparar
porque exige desvío uniforme por baldosas. Nuevo
`_realign_global_surfaces` (solo ediciones globales sin máscara):
devuelve el color de lo intacto (38,2 → 42,2 frente a 41,6 del
original; b +1,01 → +0,01) sin tocar el sujeto editado; los wrappers
libre y global nombran el color de la escena. Probe 31/31, Ruff PASS.
**Pendiente PASS visual del usuario** al reiniciar la UI:
`docs/assets/color_postura_superficie_20261215.png` es la comparación
sobre la foto ya entregada. Abiertos: el contador de «shoes» mide
50-52 % con los pies ya descalzos y gasta un reintento de 50 s; el
plan de regiones del rewriter puede devolver una acción (`['all
fours']`); la UI no guarda la imagen de entrada, solo las salidas.
Detalle en
[Revisión edición Qwen](REVISION_EDICION_QWEN_2026-12-15.md).

## Estado anterior 2026-12-15 - v5.1574

Sesión Qwen real del usuario sobre la foto de la escalera: «sin
ropa» entregó 91 % de piel en una pasada regional de 49,5 s, «a
cuatro patas» cambió la postura en una pasada global de 50,3 s
(50,80 % de píxeles, identidad 0,84) y «sin zapatos» dejó los pies
limpios. **Pendiente PASS visual con v5.1574**: la postura no se
medía («a cuatro patas» = 0,00 en todos los ejes → señal cero,
mag 0,90, prompt de «región» sobre una foto entera). Ahora el
concepto pose incluye el nombre de la postura (0,82 medido) y el
wrapper global ya no habla de región ni de elemento seleccionado.
Aplica al reiniciar la UI. Sigue abierto: el contador de «shoes»
mide 50-52 % con los pies ya descalzos y gasta un reintento de
50 s; el plan de regiones del rewriter puede devolver una acción
(`['all fours']`). Detalle en
[Revisión edición Qwen](REVISION_EDICION_QWEN_2026-12-15.md).

## Estado anterior 2026-12-15 - v5.1573

**Qwen Image 2.1 Turbo es el motor por defecto del Editor** por
decisión expresa del usuario tras dos FAIL absolutos de LongCat en
su foto; `Auto` (LongCat) sigue disponible en el desplegable y
Generate no cambia. Sin PASS visual de Qwen todavía en esa foto ni
en las nueve categorías: la promoción es decisión del usuario, y
pose/clothing/remove de Qwen conservan sus límites documentados.
Aplica al reiniciar la UI.

## Estado anterior 2026-12-15 — v5.1572

Primer ejemplo real del usuario en Image Editor («debe ir descalza»):
**FAIL visual** (pies fantasma translúcidos, puntas de zapato
residuales) con validación automática en OK. Corregida la causa en
código (prenda medida por componentes cuando el segmentador de ropa
no la ve, cubierta LaMa sobre esa medición, fondo de armonización
acotado a 30 L y verificador de componentes); regresiones 17/17 y
build PASS. **Pendiente re-verificación visual del usuario** tras
reiniciar la UI: la categoría ropa/descalzo sigue sin PASS.

## Estado anterior 2026-12-14 — v5.1571

Prompts de pose/body en `qwen_edit` sin wrapper de preservación ni
sufijo de edad fuera del régimen anclado, y guarda de piel descubierta
por solape+intensidad en config: **body resuelto** en render real sin
parches. Pose en Qwen global sigue abierta (las tres palancas
probadas —descripción detallada vía cámara, canvas 1536 y regional
de persona entera— no dan un arreglo limpio; documentadas en
[Mejora Qwen](MEJORA_QWEN_2026-12-14.md)). Remove regional del casco
sigue sin retirarlo (residual 69 % avisado). Auto sigue LongCat; sin
PASS visual del usuario ni promoción de Qwen.

## Estado anterior 2026-12-14 — v5.1570

Qwen regional conectado (selección visual, persona/objetivo medidos,
pintada/detectada/descrita) con exterior protegido tras el acabado y
cancelación real regional verificada; «Motor»/«Tipo de edición» en
Avanzado. Inferencias con hashes del reviewer: exterior 0 px fuera de
máscara en los tres casos. Auto sigue LongCat. Siguen abiertos
diversidad/nueve categorías, aceptación visual del usuario y promoción
de Qwen (exige esa evaluación). [Pruebas y límites](QWEN_REGIONAL_UI_2026-12-14.md).

## Estado anterior 2026-12-14 — v5.1569

Cliente Qwen reparado técnicamente: canvas reversible, cancelación/progreso,
timeouts, upload, receta en configuración, estado del motor y gasto único de
pasadas. Comparador aislado; Auto sigue LongCat. Siguen abiertos integración
local Qwen, conservación del exterior, diversidad/nueve categorías y aceptación
visual. [Pruebas y límites](REPARACION_CLIENTE_QWEN_2026-12-14.md).

## Estado anterior 2026-12-14 — v5.1568

ComfyUI actualizado a 0.48.2 y Qwen2.1 Turbo instalado/probado; Auto sigue con
LongCat. La nueva muestra de pies mejora visualmente, sin aceptación general.
Siguen abiertos geometría/cancelación/transporte del cliente, preservación del
exterior, matriz de nueve categorías y regresiones reales de las otras rutas.
Revisión transversal y evidencia: [motor y estado global](REVISION_GLOBAL_Y_MOTOR_2026-12-14.md).
El presupuesto vigente es `edit.max_passes=2`, con N−1 adicionales solamente
en zonas divididas en N componentes. Ninguna categoría obtiene PASS visual.

## Estado anterior 2026-12-14 — v5.1566

v5.1566 cierra el tono de la piel contra la referencia medida (`tone_converge_l`)
y contra la piel de la foto en el borde de la zona (`_match_edge_skin_tone`,
tope 14 L, 24 px de caída). El escalón del tobillo baja de +18 a +14 L a 12 px
dentro de la zona: el anillo suave sigue visible. Contratos CPU 30/30, 21/21,
33/33, 10/10 y Ruff PASS; render real en
`logs/editor_zone_fix_20261214/v51566b/`.

La medición local del objetivo nombrado ya entrega un resultado real con los
tacones eliminados en dos fotos (`docs/CORRECCION_ZONA_EDITOR_2026-12-14.md`).
Contratos finales verdes no acreditan calidad visual: siguen abiertos el número
de dedos y la longitud de los pies generados, el anillo de tono en los tobillos
de una entrega y la anatomía del pie adelantado de la otra. El gate global
sigue midiendo el calzado sobre la piel nueva; se entrega con aviso y sin
repetir render. Ninguna categoría obtiene PASS visual del usuario.

## Estado previo 2026-12-13 — v5.1557

La revisión de [v5.1553](CORRECCION_VERSATILIDAD_2026-12-13.md) y las
[reparaciones](REPARACIONES_2026-12-13.md) y la
[continuación vigente](CONTINUACION_EDITOR_2026-12-13.md) prevalecen sobre los
experimentos históricos conservados debajo. Ninguna categoría obtiene PASS
visual por contratos CPU ni por una máscara vacía.

| Pendiente | Implementación vigente y aceptación pendiente |
| --- | --- |
| P1 | Matriz real por categoría; resultados y límites en el informe actual. PASS del usuario pendiente. |
| P2 | Zapatos: mejora aceptada en una sesión; no acredita toda ropa, medias ni cuerpo completo. |
| P3 | En esta instantánea v5.1557 el presupuesto era edit.max_passes=3; vigente v5.1568: 2, según cabecera. Reserva2GB completa eliminación antes atascada; caché distinta y latencia fría aún abierta. |
| P4 | Residual nombrado edit.residual_failure_fraction=0.05; ropa 0.25. El 40 % histórico no describe el código actual. |
| P5 | Fondo medido y personas restauradas; receta con referencia espacial. Falta aceptación visual representativa. |
| P6/P8 | Añadidos medidos antes/después; una cara extra no acredita un objeto distinto. Falta calibración visual variada. |
| P7 | Pelo negro mejorado; cuerpo fuerte medido permite reencuadre y elimina cortes en muestra real con guantes. Color de ropa aún experimental; Qwen3B omite materiales. Faltan diversidad y PASS del usuario. |
| P9 | Encuadre/landmarks medidos; no sustituyen el PASS visual del ángulo. |
| P10 | Calibración con diversidad de fotos sigue abierta. |
| P11 | La armonización mide tono entregado; falta aceptación sobre fotos variadas. |
| P12 | Precedencia categoría/calidad medida por conceptos; conservar regresiones y validación real. |
| P13 | Contratos históricos reparados; barrido actual en el informe, sin extrapolar a calidad visual. |
| P14 | Ejemplos son ayuda de UI, no lógica de enrutado. |
| P15 | Solo acabado necesita aceptación visual independiente del despacho CPU. |

El perro y el casco se eliminan enteros en las nuevas muestras de producción;
el sofá se reconstruye. Mejora observada por el agente, sin cierre general ni
PASS del usuario. Resultados/imágenes y variación de la mano vecina en el informe.

## Registro histórico: sesiones y experimentos anteriores

Las versiones, porcentajes y frases «pendiente» siguientes pertenecen a cada
sesión citada; no sustituyen la tabla vigente.

## Nota de vigencia 2026-12-13 — sesión v5.1552

El usuario confirma mejora general y señala la eliminación del perro como fallo. La comparación real muestra eliminación de cabeza con cuerpo/patas restantes; CLIPSeg devuelve máscara vacía pese al residuo visible. Eliminación sigue abierta: evidencia y diagnóstico pendiente de cobertura en `docs/REVISION_EDITOR_2026-12-13.md` y `spec/03-PENDIENTES.md`. Los zapatos mejoran en este caso; no equivale a cerrar ropa, versatilidad ni uncover de cuerpo completo.

## Nota de vigencia 2026-12-04 — v5.1495

Esta auditoría conserva los resultados y límites históricos de P1–P15. Para el estado de aceptación actual consultar `spec/02-REQUISITOS.md`, `spec/03-PENDIENTES.md` y las entradas recientes de `MEMORY.md`. Los probes CPU o de despacho de «Mejorar fotos» no sustituyen el PASS visual de las fotos exportadas; el estado de Autopilot, el preset «Restauración extrema» y el riesgo de sesiones simultáneas están documentados en `spec/03`. La receta completa baja las franjas medidas de 0,845 a 0,000 en una foto real y el recorte inspeccionado ya no muestra franjas fuertes, aunque quedan variaciones tenues. v5.1495 protege los bordes verticales reales y conserva Deband 90 al apilar el preset. El falso positivo del medidor (0,000→0,330 en una foto con juntas verticales reales) y el PASS visual del usuario siguen pendientes; la historia permanece abierta.

## Auditoría 2026-11-18 — v5.1396

Se revisaron los estados frente a `spec/02`, `spec/03`, `MEMORY.md` y los logs
actuales. **P1–P12 y P14–P15 permanecen abiertos**; P13 está cerrado solo por
sus probes y evidencia técnica documentada. No se atribuye PASS visual a una
categoría por el render de presets ni por contratos CPU. Las mejoras de
«Mejorar fotos» y el diagnóstico de ComfyUI se registran en `spec/03` para no
confundirlos con el cierre del Image Editor.

## Revisión 2026-11-14 — v5.1355 en curso

El usuario autorizó revisar P1–P15 por prioridad. P1: matriz de nueve
categorías lanzada con una foto real de astronauta; resultados y revisión
visual pendientes en `diagnostics/out/editor_categories_20261114/`. P2 sigue
sin repetición ni PASS visual. P13: cámara corregida y sus probes verdes;
selección corporal 13/13 con «solo lo pedido» aprobado. El probe compuesto
sigue en FAIL por expectativas de generación sin sujeto medido (log
`logs/probe_p13_compound_20261114.log`). P3–P12 y P14–P15 siguen abiertos.
Ningún PASS visual se ha firmado por anticipado.

### Revisión 2026-11-14 (v5.1358) — probes, halo de `background`, reinicios
Revisión visual real de la matriz (`diagnostics/out/editor_categories_20261114/`)
comparada con la fuente `diagnostics/out/editor_camera_neutral_20261110/before.png`:
- **P13 cerrado**: los tres fallos citados ya no existen en el código actual.
  `probe_editor_viewpoint_dispatch` 4 OK, selección corporal 13/13, compuesto
  61 OK / 0 FAIL, selector 31/31, cámara 4/4, `only_finish` 5/5, descalzo 9/9.
  Todos con exit 0 (`PYTHONPATH` de proyecto y `venv/Scripts/python.exe`).
- `clothing` → **corregido**: el traje sale azul en torso y brazos con cara y
  fondo conservados; quedan restos naranjas en hombro/brazo derecho. Log
  `logs/p1_clothing_remove_20261114.log`: máscara `astronaut suit` 31,4 %,
  `changed_fraction` 0,19. El dato «solo cambia el 2,86 %» de la sección
  anterior es de la corrida ANTERIOR al fix: ya no describe el código actual.
- `body` → **FAIL, se retira el PASS anterior**: el astronauta sí es más alto,
  pero con estiramientos y fantasmas (brazos duplicados, bandera deformada).
  Subir la altura se cumple; la fidelidad del resto no.
- `background` → causa del halo medida y arreglada (ver más abajo); el PASS
  visual queda pendiente de un render con GPU libre.
- `remove` → **FAIL (mejorado)**: el invento desaparece con LaMa (v5.1360);
  queda un resto del visor en la esquina inferior derecha (objeto real, no
  invención). Ver «`remove`: LaMa (v5.1360)» más abajo.

**`remove`: qué se midió y por qué sigue en FAIL (v5.1359).**
Petición «Remove the black helmet from the photo». Medido con la fuente y el
resultado (`before.png` vs `remove.png`, 512²):
- La medición es correcta: máscara `black helmet` 11,9 %, bbox (283, 301, 508,
  512), área cambiada 8,7 % y **nada cambia fuera de la zona** (0 píxeles en la
  mitad izquierda). El casco desaparece por completo.
- Lo inventado está **entero dentro de la zona** y cambia de forma en cada
  semilla: manga nueva con parche de bandera y insignia redonda, o parche de
  bandera + insignia + conector, o franja de rayas. Es relleno del modelo, no
  un error de máscara ni de despacho.
- El pase local corre a `denoise=1.00` con `cfg=1.0` y `keep_source_pixels`:
  dentro de la máscara el muestreador arranca de ruido y pinta una escena
  nueva. Con `cfg=1.0` el prompt negativo se ignora, así que la única palanca
textual es la frase positiva.
Mecanismos probados y **rechazados con evidencia visual** (todos medidos, no
supuestos):
1. Frase positiva «no copiar emblemas, insignias, logos, texto ni herrajes» en
   `removal_reconstruction_prompt` (config): dos renders con la frase y el
   defecto sigue (cambia la forma, no desaparece). Cláusula se mantiene porque
   expresa el requisito, pero **no se declara eficaz**.
2. Relleno del hueco desde el borde (`_continue_measured_surface`, NS) antes
   de muestrear: el casco queda como masa oscura (`/tmp/remove_ns_fill.png`).
   Es el mismo límite que ya documenta el comentario de
   `SURFACE_CONTINUATION_DENOISE` («refining an inpaint left the previous
   surface as a shadow»).
3. Segunda pasada de armonización (vaciar desde el borde + muestrear a fuerza
   0,60, la receta de las caras insertadas): deja una mancha difusa sobre el
traje y restos del casco (`logs/p1_remove_harmonized_20261114.log`). Más
   extraño que el invento. Revertido.
4. Reparación determinista por paleta del anillo (quitar píxeles fuera de la
   paleta del borde e inpintar): borra la bandera y el aro de la insignia, pero
   deja un borrón azul que se nota (`/tmp/remove_palette_zoom.png`).
5. Detección de la copia por NCC de plantillas: **no discrimina**. En
   `remove.png` el máximo es 0,749 mientras que la edición correcta de
   `clothing` da 0,997, así que un umbral razonable marca la buena y no la mala.
Conclusión: no hay arreglo limpio dentro de la ruta actual (prompt + máscara +
muestreo). Las opciones que quedan son otra cosa, no un retoque:
- un modelo de inpaint dedicado solo para `structural_remove` (relleno de hueco
  sin texto, p. ej. LaMa ONNX, que corre en CPU), medido contra estas dos
  regresiones antes de integrarlo;
- o aceptar el relleno generativo como coste de «quitar» un objeto que tapa a
  la persona y firmar el PASS con esa observación.
Ninguna de las dos se hizo: la primera es un modelo nuevo y la segunda es una
decisión del usuario.

**`remove`: LaMa (v5.1360).**
Se integró un modelo de inpaint dedicado: LaMa big-lama en ONNX
(`models/lama_fp32.onnx`, 199 MB, entrada fija 512², CPU), módulo
`roop/img_editor/lama_inpaint.py`. La rama local del pase se sustituye por
LaMa cuando `structural_remove` + máscara medida. El muestreo difuso a
fuerza 1,00 (que arrancaba de ruido dentro de la máscara) deja de usarse
para esta categoría; el tiempo del pase baja de 85–180 s a ~30 s.
Resultado visual: el casco desaparece **sin** inventar insignias, banderas ni
conectores; el relleno continúa traje y fondo. Medido: changed_bbox
(283, 301, 508, 512), 14,9 % cambiado, 0 píxeles fuera de la zona.
Límite residual documentado: un resto del visor (objeto real, no invención)
en la esquina inferior derecha, porque la máscara CLIPSeg («black helmet»)
no cubre el cristal reflectante. Se probó dilatar la máscara 4–16 px para
incluirla: LaMa rellena peor y deja un parche moteado; se eligió no dilatar
(menos daño). Opciones abiertas: refinar la máscara para incluir el visor
(color/region grow) o un segundo pase LaMa solo sobre ese fragmento.

**Halo de `background` (arreglado en código, PASS visual pendiente).**
Defecto: franja de fondo viejo pegada al pelo, 3–5 px visibles. Causa doble,
medida con `diagnostics/diag_background_halo_band_20261114.py` (CPU):
1. `_background_mask_from_people` dilataba la silueta 7 px, así que la zona
   repintada empezaba 2,27 px fuera de la persona y esa banda conservaba el
   fondo de estudio. Ahora acepta `gap` y la ruta de escenario pasa 1 px →
   franja **0,00 px** (escenario pintado 59,4 %, antes 57,3 %).
2. La silueta medida sobrecubre ~1 px de fondo en la mitad de su contorno
   (45 % de los píxeles de borde ya son fondo claro), y `_restore_measured_people`
   la devolvía tal cual: ese filo volvía como halo gris. Ahora se entrega 1 px
   por dentro, con el mismo desvanecido de 2 px.
Las otras rutas mantienen `gap=7` (no cambian). Probes vecinos verdes tras el
cambio: escena 11/11, guards de halo/cara PASS, selector 31/31. Siguen en FAIL
`probe_scene_head_preserve` y `probe_editor_structural_zone_close`, y **fallan
igual con el cambio revertido** (verificado hoy), así que no son regresión.

**Reinicios del PC**: dos `Event 41 Kernel-Power` (20:34:46 y 21:38:27) sin
BSOD ni WHEA, con 17 errores `disk` Id 51 en el disco USB de 2 TB (unidad `E:`)
antes del segundo. Mitigación aplicada: `DISKIDLE=0` (los discos ya no se
apagan). Detalle y pasos de hardware en `docs/DIAGNOSTICO_REINICIOS_2026-11-14.md`.

Estado al cierre de v5.1354. **Este documento manda para no declarar resuelto
nada sin PASS visual real** (AGENTS.md). Diseño y contratos:
`docs/IMG_EDITOR_SELECTOR_CATEGORIAS_2026-11-13.md`.

## P1. PASS visual por categoría (bloqueante de cierre)
Ninguna de las 9 categorías tiene PASS visual de una foto real. Los probes son
de despacho y de píxel; no sustituyen la validación visual.
- Categorías: `pose`, `clothing`, `body`, `features`, `background`, `camera`,
  `add`, `remove`, `people`.
- Mínimo por categoría: una foto real, log de la petición y resultado revisado a
  ojo. Registrar PASS/FAIL en este documento con fecha y archivo de salida.

### Resultados visuales 2026-11-14 (matriz real, foto de astronauta, v5.1355)
Fuente `diagnostics/out/editor_camera_neutral_20261110/before.png`; salidas en
`diagnostics/out/editor_categories_20261114/`; log `logs/editor_categories_20261114.log`.
- `pose` → **PASS con observación**: brazo derecho levantado visible; identidad y
  escenario cambiados (la geometría sale del modelo por diseño de la categoría).
- `clothing` → **PASS visual (v5.1361)**: traje azul visible en torso y brazos,
  cara y fondo conservados; changed 19,16 % (bbox 31,198,355,505). La
  medición de persona ya no falla y el modelo aplica el color.
- `body` → **FAIL (parcial)**: el astronauta sí es más alto (bbox 0,43,389,512),
  pero con estiramientos y artefactos en la cara (composición recortada).
  Subir la altura se cumple; la fidelidad del resto no.
- `features` → **PASS**: pelo negro visible y resto conservado (Moondream local dijo
  FAIL y el pipeline conservó el candidato; el ojo ve el cambio).
- `background` → **FAIL por fidelidad**: el bosque sí sale, pero duplica a la persona
  en dos astronautas y cambia ambas caras.
- `camera` → **PASS**: ángulo alto visible, identidad conservada.
- `add` → **PASS con observación**: bandera pequeña añadida y visible, pegada al
  casco en vez de «al lado» del astronauta.
- `remove` → **FAIL**: el casco negro desaparece por recorte de cuadro, no por
  eliminación; además aparece un parche azul nuevo en el pecho.
- `people` → **PASS**: segundo astronauta añadido y la primera persona conservada.
Conclusión: 5 PASS (2 con observación) y 4 FAIL. P1 sigue abierto: clothing/body
exigen arreglar la medición de persona; background y remove exigen arreglar la ruta.

### Resultados visuales 2026-11-14 (tras fix de medición, v5.1356)
Causa raíz confirmada por reproducción: `_visual_subject_description` devolvía
`[]` de queries para imperativos en inglés («Change the astronaut suit to blue»,
«Make the astronaut taller») porque `_PREDICATE_RE` no casa «change»/«make» y
`_determiner_phrases` solo funciona si el texto empieza con determinante.
Dos cambios mínimos en `roop/img_editor/img_editor_manager.py`:
1. `_visual_subject_description` (≈6348): fallback a `_leading_visual_subject`
   cuando no hay predicado ni sintagma determinante inicial. «Change the astronaut
   suit to blue» → queries `['astronaut suit']` (antes `[]`).
2. `_measured_subject_passes` (≈5889): si ningún query mide cobertura y hay
   exactamente UNA cara, mide con `_build_clipseg_person_mask` (segmentador
   genérico ya usado en `_background_mask_from_people` y protección de add). El
   sujeto sigue siendo el del prompt; solo cambia el medio de segmentación.
- `body` → **PASS visual**: «Make the astronaut taller» sale con el astronauta
  claramente más alto (proporción estirada), cara y fondo conservados.
  Log: «cuerpo medido, el resto de la foto se conserva», changed_bbox
  (0, 77, 364, 512). Salida `diagnostics/out/editor_categories_20261114/body.png`.
- `clothing` → **PASS visual (v5.1361)**: ya no se abstiene y el modelo pinta
  el traje de azul (19,16 % cambiado, bbox 31,198,355,505); cara y fondo
  conservados. Salida `diagnostics/out/editor_categories_20261114/clothing.png`.
- Regresiones verdes: selector 31/31, cámara 4/4 (FAIL=0), body regime 13/13,
  subject descriptors OK, ruff sin errores nuevos (E501/W293 preexistentes).
  `probe_editor_compound_fast_dispatch` sigue en FAIL, pero es preexistente
  (falla igual con el fix revertido; ver MEMORY.md).
- P1 sigue abierto: clothing (calidad de color), background y remove.

## P2. «la mujer debe ir descalza y sin medias» (caso del usuario)
La lógica quedó corregida en v5.1354 (zona unida objetivo+estado, verificación
por piel sobre el parche del motor), pero **no hay PASS visual**.
- Log esperado tras reiniciar:
  `objetivo medido + estado «…» → zona unida (N px)` y una sola pasada, o como
  mucho un reintento; `Verificación del estado: … piel X% → Y%` con `Y ≥ 55 %`
  o `Y ≥ X + 10`.
- Última ejecución real (v5.1353, 23:18–23:27): zona «without stockings» 38 %
  de la persona (sin pies), dos pasadas LongCat y fallback; no cumplió.
- Pendiente: repetir con v5.1354 y anotar aquí el resultado y el PNG.

## P3. Lentitud percibida («muy lento»)
Medido en el log de 23:11: arranque ComfyUI 72,8 s; carga de modelo 25 s;
`TextEncodeQwenImageEditPlus` 52 s (frío) / 5 s (caliente); LongCat 60–215 s por
pasada; cada reintento residual añade ~60 s y el fallback a ruta directa otra
pasada. Total 4–7 min cuando las comprobaciones fallan.
- Pendiente: decidir y medir un tope de reintentos por petición, y si el
  fallback directo debe ejecutarse cuando ya hubo dos pasadas. No se cambió
  nada para no aceptar resultados falsos.
- **v5.1444 (2026-11-24), avance parcial sin cerrar:** los pasos de apariencia
  local (20→28) y el tope del lado largo de la imagen de trabajo (1536 px)
  salieron a `config/editor_selection.json`. El tope evita que el codificador
  Qwen VL se quede minutos con recortes de 3480×2901 (medido en el último
  calvo). Sigue pendiente el PASS visual con las fotos reales y la decisión
  sobre reintentos/fallback; P3 **no se declara resuelto**.

## P4. Umbral de residuo de objetos nombrados (no puestos)
El umbral `TARGET_RESIDUAL_FAIL` de la política v5.1311 sigue en 40 %. La prenda
puesta ya usa la verificación por piel (más estricta), pero un objeto no puesto
(«quita el coche») acepta hasta 40 % de residuo.
- Pendiente: medir con fotos reales si 40 % es aceptable o bajarlo; documentar
  el número elegido y por qué.

## P5. `background` no tiene zona local — RESUELTO en v5.1357 (falta PASS visual)
Decisión vigente hasta v5.1356: «un pedido de escenario NO es una región local:
manda la regeneración completa, sin ancla». Esa regeneración completa era justo
lo que duplicaba a la persona y cambiaba las caras. Desde v5.1357 la ruta mide
el escenario con las personas restadas (`_measured_background_zone`) y devuelve
encima los píxeles de la persona (`_restore_measured_people`). v5.1358 corrigió
el halo de esa costura (ver «Revisión 2026-11-14 (v5.1358)»). Queda el PASS
visual, bloqueado por la GPU ocupada por otro ComfyUI.

## P6. Categoría `people`
Sin `structural_add/remove` medido cae a `scenario` (edición de marco). No hay
medición de la segunda persona ni verificación de que el número de personas
cambió. Pendiente: medir segundo sujeto y comprobar el cambio (o dejar
documentado que `people` es marco).

## P7. Categoría `features`
Usa la zona medida de cara/pelo existente, pero la verificación sigue siendo
«cambió algo» (`_validate_visual_edit`). No hay comprobación medida de pelo,
edad o piel. Pendiente: definir una comprobación medida por concepto (sin
listas de palabras) y calibrarla con fotos.

## P8. Categoría `add`
No hay verificación posterior de que el objeto añadido exista. Pendiente:
medir la consulta del objeto en la zona antes/después y marcar fallo si no
aparece.

## P9. Categoría `camera`
El POV se fuerza y el mensaje avisa de que el cumplimiento no está verificado.
Pendiente: medir el cambio de punto de vista (pose/ángulo) sobre el resultado y
decidir si se puede verificar automáticamente.

## P10. Calibración de umbrales nuevos con fotos reales
`_target_on_body ≥ 0.80`, `check_state_skin` (`≥ 0.55` o `+0.10`) y unión de
estado `≤ 0.60` de la persona se validaron con un probe sintético (9/9) y un
log real. Pendiente: calibrar con fotos reales variadas (piel oscura, ropa
clara, poses sentadas) y anotar los números.

## P11. Armonización frente a la verificación
La verificación por piel mide el parche del motor **antes** de armonizar
(v5.1353), pero la imagen entregada lleva armonización (shift medido −29 L en
un caso). Pendiente: comprobar que el tono entregado no se aleja del esperado y,
si ocurre, limitar el shift de la zona de piel.

## P12. Prompt genérico + categoría con Modo Calidad
El hint eleva un eje, así que `_prompt_measures_any_axis` devuelve True y no se
aplica la red de acabado. Con «hazlo bonito» + `clothing` el pipeline intenta
un cambio de cuerpo/ropa. Pendiente: decidir la precedencia entre categoría y
red de acabado con una medición (no se tocó).

## P13. Probes con fallo previo (ya en HEAD) — CERRADO 2026-11-14
Comprobado con el manager de HEAD:
- `probe_editor_viewpoint_dispatch.py`: el token suelto `view` cuenta como
  cámara (`is_camera_view_request('view') == True`).
- `probe_editor_selection_body_regime_20261021.py`: 2 comprobaciones en FAIL.
- `probe_editor_compound_fast_dispatch.py`: una aserción de fallo de cliente.
Pendiente: decidir si se corrige la medición o se actualiza la expectativa.

**Cerrado 2026-11-14 (v5.1358):** los tres casos están verdes en el código
actual (4 OK, 13/13 y 61 OK / 0 FAIL). No hizo falta tocar ninguna expectativa.
Aparecen dos fallos NUEVOS no listados arriba, `probe_scene_head_preserve`
(«personas no localizables en el fondo generado») y
`probe_editor_structural_zone_close` («la persona quedó dentro de la máscara
cerrada»); se comprobó revirtiendo el cambio de hoy que fallan igual antes, así
que son previos y quedan como pendiente propio de esa ruta.

## P14. Ejemplos de ayuda del desplegable
`CATEGORY_EXAMPLES` son textos de ayuda escritos a mano. No intervienen en la
lógica (el prompt se mide). Pendiente solo si se quieren mover a configuración.

## P15. Verificación visual de `only_finish`
El checkbox «🧼 Solo acabado» aplica el acabado TOP, que en los logs de 19:09
bajó la nitidez medida (115,5 → 111,6). Pendiente: PASS visual y, si no
convence, ajustar el plan del acabado en otra entrada.
