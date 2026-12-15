# Revisión de la sesión Qwen del 15/12 — tres ediciones y el prompt de «a cuatro patas»

Fecha: 2026-12-15 · Versión analizada: v5.1573 · Versión que aplica las
mejoras: **v5.1575**

Fuente: `logs/ui_start_20261215_074930.log` (UI del usuario, ComfyUI 0.48.2
en 8188, RTX 3060 Ti 8 GB) y las imágenes entregadas en `img_editor/`.

## 1. Qué mejoró con Qwen frente a LongCat

La comparación no es controlada: LongCat se probó sobre la foto del sillón
(1333×1853, `edit_1797291621.png`) y Qwen sobre la de la escalera (400×600,
`edit_1797317851.png`, `edit_1797318576.png`, `edit_1797318710.png`). Es
decir, el veredicto del usuario compara motores, no dos pasadas idénticas.
Aun así, las tres pasadas de Qwen miden cosas que LongCat fallaba en su
propia foto:

| Caso | Qwen v5.1573 | LongCat v5.1572 (foto del sillón) |
| --- | --- | --- |
| «sin zapatos» | pies descalzos limpios, sin rectángulo, sin punta negra ni mancha lila; queda una correa fina en el tobillo | rectángulo de suelo, punta negra y mancha lila: FAIL absoluto del usuario |
| «sin ropa» | piel en la zona 73 % → **91 %** entregada, una sola pasada regional, 49,5 s | — |
| «a cuatro patas» | postura nueva en una pasada global, 50,28 s, 50,80 % de píxeles cambiados, identidad mínima 0,84 | pies fantasma y suelo inventado en pose anteriores |

Hechos medidos que explican la diferencia:

1. **El cambio de estado se hace dentro de la zona medida, sin recomponer el
   marco.** `sin ropa` usó la zona «persona medida menos la cabeza»
   (30 808 px), denoise 1,00, 8 pasos y entregó 91 % de piel. LongCat
   necesitaba cubierta LaMa + armonización de fondo y aun así dejaba restos.
2. **La postura se resuelve regenerando el sujeto, no parcheando.** Qwen
   cambió el cuerpo entero con 8 pasos y sin costuras visibles; el
   verificador local (Moondream) dio señal positiva y la identidad medida
   quedó en 0,84.
3. **El resultado crudo llega bien: no hay post-proceso que lo estropee.**
   `QualityFinisher` descartó la limpieza adaptativa (poster 0,79→0,82) y
   CodeFormer se omitió por no ser apto; color OK frente al original. En
   LongCat los artefactos venían del propio parche/cubierta.
4. **Coste**: 49–50 s por edición en caliente (3,3–3,5 s/paso, 8 pasos);
   la primera pasada de la sesión costó 147,5 s por carga de modelos.
   Carga parcial ~4 GB con offload, sin superar los 8 GB.

Límite que sigue abierto: en «sin zapatos» el contador de objetivo midió
50 % y luego 52 % de «shoes» y marcó «cumplimiento visual no verificado».
Visualmente los zapatos no están; lo que queda es una correa fina en el
tobillo y, sobre todo, una máscara de CLIPSeg que cubre el pie entero (1,6 %
de cobertura) y por eso nunca baja. El reintento costó 50 s y se descartó.

## 2. Qué «puso mal» Qwen en la última edición

Instrucción: «LA MUJER ESTA A CUATRO PATAS». Cadena real del log:

```
[Translate:Local] 'LA MUJER ESTA A CUATRO PATAS...' -> 'The woman is on all fours...'
[ImgEditor] Semantic: Magnitude=0.50, Target=subject, Structural=0.00, BodyTransform=0.00
[ImgEditor] Señal semántica CERO (fuera de conceptos): régimen fuerte (mag=0.90, global, sin ancla)
[PromptRewriter] Plan de regiones: ['all fours']
[ImgEditor] Grounding de sujeto: all fours → woman
[ImgEditor] Texto del rewriter descartado: instrucción traducida completa intacta
[ImgEditor] Dynamic Params: Mag=0.90, Denoise=0.83, Steps=8, CFG=4.0
[ImgEditor] Kontext Prompt: Edit this exact image region: The woman is on all fours... selected element...
[ImgEditor] Target: subject (Global: True)
[ImgEditor] Edición global detectada (sin máscara)
[QwenEdit] qwen21: 8 pasos, CFG 1.0
```

Cinco defectos, en orden de impacto:

1. **La postura no se medía.** El analizador ligero puntuó 0,00 en todos los
   ejes para «a cuatro patas» y para «on all fours» (reproducido en CPU). Al
   no haber señal, el pipeline aplicó el régimen de reserva: mag 0,90,
   global y sin ancla. No es que Qwen entendiera mal: el editor no sabía qué
   se le pedía.
2. **El prompt hablaba de una región que no existía.** La ruta era global
   sin máscara, pero el texto decía «Edit this exact image region … the
   selected element … preserve the surrounding photograph». Es exactamente
   lo que el usuario notó como «prompt mal puesto».
3. **El plan de regiones devolvió una acción.** `affected_regions=['all
   fours']` no es una región segmentable; el grounding la sustituyó por
   `the woman` antes del prompt, así que no llegó al modelo, pero ensucia el
   log y la UI.
4. **El CFG 4.0 del log no llegó al motor.** `[QwenEdit] qwen21: 8 pasos,
   CFG 1.0`: el cliente de Qwen fuerza el nativo de Turbo. La línea
   `Dynamic Params` es genérica y engaña; no fue la causa de nada.
5. **El texto del rewriter se descartó por política.** El modelo recibió la
   instrucción traducida dentro de la plantilla, sin la descripción de
   postura que el rewriter podría haber añadido.

El resultado gustó igualmente porque Qwen 2.1 Turbo regenera bien el cuerpo
completo aunque el texto sean cuatro palabras y una plantilla equivocada.

## 3. Mejoras aplicadas en v5.1574

1. `roop/img_editor/nlp/semantic_analyzer.py` — el concepto `pose` incluye
   ahora el nombre de la postura («on all fours / on hands and knees /
   crawling», «a cuatro patas / gateando / a gatas sobre manos y rodillas»).
   Medido en CPU: el alcance «A CUATRO PATAS» pasa de **0,00 a 0,82** de
   pose; «AÑADE CUATRO PERSONAS» sigue mandando por structural (0,32 > 0,30)
   y «QUITA LAS PATAS DE LA MESA» por structural+attribute, así que no se
   promueven a postura. `LA MUJER ESTA DE RODILLAS` sube a 0,79.
   Consecuencia: el pedido entra por la ruta de postura (mag ≥ 0,85, global)
   y recibe el wrapper libre de v5.1571, no el de preservación.
2. `roop/img_editor/img_editor_manager.py` — `_compose_generation_prompt`
   acepta `global_edit` y, cuando la edición es global sin máscara y no es
   estructural, usa un wrapper de foto entera:
   «Instruction: Edit this exact photo: … Keep the same room, objects,
   lighting and composition …». La plantilla de región queda intacta para
   toda edición con zona medida (calvo, quitar objeto, ropa regional) y el
   wrapper de cuerpo/pose conserva su prioridad.

Verificación: `diagnostics/probe_editor_pose_phrase_signal_20261215.py`
**31/31**, regresiones del editor **14/14 exit 0**
(`logs/regressions_v51574_20261215.txt`), Ruff y `py_compile` PASS.

## 3 bis. El color, revisado antes de la prueba (v5.1575)

Petición expresa del usuario: revisar el color antes de repetir la postura.

**Piel: correcta.** Comparando la piel generada de «sin ropa» con la misma
piel de la foto original (las dos imágenes comparten encuadre; coinciden al
93,9 %): muslo izquierdo 185,148,132 → 183,147,128; muslo derecho
169,126,106 → 166,123,100; antebrazo 184,144,133 → 184,147,132; espinilla
intacta. El pecho se ve más cálido que la cara porque la cara está en sombra,
no por deriva del motor.

**Escena global: sí perdía color.** El log de la postura dice `Color OK vs
original (sat ratio 0.82, color equilibrado)`. Sobre el 37,6 % del cuadro sin
cambios (paredes, alfombra, suelo, medido con máscara de píxeles intactos):

| Medida | Original | Entregada v5.1573 |
| --- | --- | --- |
| saturación (superficies intactas) | 42,1 | **38,2** (−10 %) |
| L (LAB) | — | **−2,4** |
| b (LAB) | — | **+1,0** (paredes y alfombra a gris-verde) |
| hue | 76,8 | 72,4 |

El vigilante no podía corregirlo: exige desvío >35 % (0,845 pasa) **y** que
sea uniforme por baldosas (dispersión ≤0,18). Un cambio de postura mueve el
cuerpo de baldosa y la dispersión medida fue 0,53–1,20, así que toda edición
global se queda sin corrección de color.

**Arreglo:** `_realign_global_surfaces` mide únicamente la superficie
intacta (diferencia por píxel <10, erosión 5×5, peso difuminado σ=9) y
devuelve L, b y saturación con límites estrechos (±6 L, ±4 b, saturación
0,80–1,25, fuerza 0,8). El sujeto editado no se toca: la zona cambiada queda
fuera por construcción. En la foto medida: saturación de lo intacto 38,2 →
**42,2** (original 41,6), tinte b +1,01 → **+0,01**, L −2,43 → −1,75, sin
costura visible (`docs/assets/color_postura_superficie_20261215.png`). Se
omite con menos de 15 % de superficie intacta, tamaños distintos, resultado
casi monocromo o color ya fiel; solo corre en ediciones globales sin máscara
(la ruta se marca donde se decide, `_global_no_mask`, no al final: varios ramos
regionales reasignan `final_mask` después de generar). Aplicado contra las
regionales reales («sin ropa», «sin zapatos») responde «omitido: color ya
fiel» y no cambia ni un píxel (diferencia media 0,000). Además los dos
wrappers que regeneran el marco nombran el color: «Keep the colours of the
room, walls and floor exactly as they are.»

**Hueco encontrado:** la UI no guarda la imagen de entrada, solo las salidas,
así que auditar color obliga a usar una salida regional como referencia.

## 4. Pendiente de PASS visual del usuario

La UI en marcha conserva v5.1573 en memoria. Para ver el cambio hay que
reiniciar AutoAuto y repetir **la misma foto y la misma instrucción**. En el
nuevo log deben aparecer:

- `[ImgEditor] Cambio de postura medido (pose=0.8x …) → regeneración sin ancla`
- `[ImgEditor] POSE: mag≥0.85 + global forzado (postura nueva)`
- `[ImgEditor] Prompt final: Instruction: Edit this exact photo: The woman is
  on all fours. Keep the same room, objects and lighting. Keep the colours of
  the room, walls and floor exactly as they are. The pose, framing and
  appearance may change …`
- `[ImgEditor] Color de superficies: aplicado dL=… dB=… sat=…` (o
  `omitido: …` si no había superficie intacta suficiente)

Comparar con `img_editor/edit_1797318710.png` (v5.1573). Sin ese PASS la
categoría postura sigue abierta, y `pose` en Qwen sigue siendo la palanca
documentada en `docs/MEJORA_QWEN_2026-12-14.md`.

## 5. Siguientes mejoras candidatas (no aplicadas)

1. **Verificador de «shoes»**: medir el residuo por color/textura de la
   prenda retirada en vez de por la máscara de CLIPSeg completa, que cubre
   el pie y nunca baja del 50 %. Evitaría el reintento inútil de 50 s.
2. **Plan de regiones del rewriter**: descartar propuestas que no sean una
   región visual (medirlas con CLIPSeg o no usarlas si la ruta es global).
3. **Línea `Dynamic Params`**: mostrar el CFG real del motor ejecutado
   (Qwen 1.0) para no confundir diagnósticos.
