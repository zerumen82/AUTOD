# Mejora de Qwen en Image Editor — investigación 14/12/2026

Fuentes: documentación dejada por Codex en el repo
(`docs/INVESTIGACION_MODELO_EDITOR_2026-12-14.md`, MEMORY v5.1566–v5.1570,
`config/model_configs.json`) y documentación oficial del modelo
(GitHub QwenLM/Qwen-Image-2.1, consultada 14/12). Contexto: al usuario
la identidad le importa poco; mandan cumplimiento y calidad del cambio.

## Hallazgo principal (en nuestro código, no en el modelo)

La ruta global `qwen_edit` recibe prompts distintos que LongCat
(`roop/img_editor/img_editor_manager.py`, cadena de wrappers ~L1994):

- Pose/body por Qwen recibieron el wrapper de preservación
  (`magnitude < 0.62`): «Keep the face, identity, composition,
  background and style unchanged. Only apply the requested
  adjustment.» más el sufijo de edad («around 63 years old. Preserve
  all natural age characteristics… Do not smooth…», L2042–2049; la
  astronauta no tiene 63 años: es el estimador de edad el que falla).
  Resultado medido: sin cambio de postura/encuadre y cara envejecida.
- LongCat recibió el wrapper libre («pose, framing and appearance may
  change… Apply as completely, strongly and obviously as possible»)
  y además la cláusula de enforcement `_change_enforce_clause`, que
  solo se añade `if is_longcat` (L2031). Qwen nunca la recibe por esta
  cadena.
- El orden de la cadena pone `magnitude < 0.62` antes que
  `_free_framing` (pose/ángulo), así que un cambio de postura con
  magnitud medida baja queda atrapado en preservación.

Esto explica los fallos de pose/body de Qwen global sin culpar al
modelo: le pedimos literalmente que no cambie la composición.

## Lo que dice la documentación oficial (Qwen-Image-2.1)

- **Turbo**: 8 pasos con su schedule guardado y CFG 1 por defecto —
  es lo que ya usamos (`fixed_sampling` en config). Subir pasos en
  Turbo no es la receta oficial.
- **Modelo base 2.1**: 40 pasos, resolución nativa 2K (2048²).
  Nosotros trabajamos a 512–1024 px (`reference_canvas.max_side=1024`).
- **Prompt rewriting recomendado**: para mejores resultados, expandir
  el prompt corto a una descripción detallada del resultado deseado
  (modelos PE-I2I de 9B). Nuestros prompts de matriz son de una frase;
  el propio historial del proyecto ya nota que los modelos obedecen
  mejor descripciones de estado que de acción (v5.1096).
- Edición local con máscaras/anotaciones: nuestra ruta regional va en
  esa línea; en `features` ya cumple con exterior a 0.

## Lo que ya dejó Codex documentado

- El pipeline **Plus de 2511 con 40 pasos nunca se probó** aquí: el
  cliente usa `TextEncodeQwenImageEdit`, no el Plus oficial
  (`INVESTIGACION_MODELO_EDITOR`, correcciones 2). Su fallo histórico
  no es atribuible al modelo ni a Q2.
- Sacar la receta a configuración (hecho en v5.1569) y validar
  exterior/local antes de promover (hecho en v5.1570).
- Subir pasos no es universal: LongCat a 20 pasos empeoró el caso de
  pies; se conservan 8.

## Fallos restantes y palanca probable

| Fallo medido | Palanca |
|---|---|
| pose/body Qwen global sin cambio | Wrapper libre para pose/ángulo también en Qwen (orden de la cadena) + enforcement sin exigir longcat |
| Cara envejecida en global | `age_hint` con edad estimada errónea (63); acotar cuándo se añade |
| clothing regional detectado sin ejecutar | «sin señal medida» en la instrucción: calibrar la señal de color/cambio o usar la entrada de zona medida tipo `_vision_zone_pass` |
| remove descrita → Qwen Cámara (2511 Q2) | Precedencia de ruta: objetivo de retirada medido debe ganar a conceptos de cámara |
| Calidad fina a 512–1024 px | A/B de `max_side` 1536/2048 (coste VRAM/tiempo en 8 GB) |
| Techo de calidad del Turbo 8 pasos | A/B posterior, ya con descarga aprobada: base 2.1 (40 pasos) o pipeline Plus 2511 |

## Plan propuesto (sin descargas ni cambios de producto hasta juzgar)

A/B diagnóstico con los prompts de la matriz y settings aislados:
1. Wrapper libre + enforcement para Qwen en pose/body (variante por
   configuración), y `age_hint` desactivado en la variante.
2. Descripción de estado final detallada para pose/body en vez de
   imperativo corto.
3. `remove` descrita con precedencia corregida en la variante.
4. `max_side` 1536 en global.
Renders reales comparados contra la matriz actual; solo se integra lo
que mejore a ojo del usuario. Descarga de modelos (base 2.1 / Plus)
queda como fase separada con aprobación explícita.

## Resultados A/B (14/12, `logs/qwen_ab_v51570_20261214/`)

Runners: `diagnostics/run_qwen_ab_variants_20261214.py` y
`run_qwen_ab_pose_detailed_20261214.py` (parche explícito y exclusivo
del diagnóstico; producto intacto, `config_unchanged=true`).

- **pose** (wrapper libre + sin age_hint, prompt corto): sin cambio.
  El wrapper solo no basta a 512 px en global.
- **body** (misma variante): **resuelto** — plano completo, más alta,
  cara joven sin envejecer (verificador sigue False, la imagen cumple).
- **pose detallada** (descripción de estado final): brazo levantado
  saludando en plano completo, pero por la ruta **Qwen Cámara**
  (2511 Q2), con escenario recreado (suelo de estudio, trípode).
  Cumple el objetivo con daño colateral de escena.
- **remove** estilo barefoot: la zona medida sí se activa
  («black helmet in her hand»), el exterior se conserva y el motor
  **no retira** el casco (residual 69 % medido, aviso honesto). Además
  el prompt local añadió una cláusula de piel desnuda de piernas/pies
  inapropiada para un objeto: bug de composición a corregir.
- **background** con `max_side=1536`: bosque correcto y compliant;
  sin ganancia de calidad clara frente a 1024 y con la cara aún
  envejecida por el age_hint. Se mantiene 1024.

Integración propuesta (pendiente de aprobación): paridad de wrapper
libre para pose/ángulo en qwen_edit sin depender de la magnitud,
age_hint solo en rutas de apariencia anclada, y guarda para que la
cláusula de piel descubierta no se añada a objetivos que no son
cuerpo. La pose por descripción detallada entra por cámara hoy; su
equivalente de producto sería permitir bypass de cuerpo/postura en
Qwen cuando la medición lo exige, a evaluar aparte.

## Integración v5.1571 (aprobada y verificada)

Cambios en producto: (1) el wrapper libre de pose/ángulo gana a la
preservación por magnitud baja y la ruta semántica principal recibe
los ejes pose/body medidos/elevados por la categoría
(`_prompt_authority_facts`) también para qwen_edit, con enforcement
incluido; (2) `age_hint` solo en el régimen anclado de preservación
(< 0.62); (3) guarda de piel descubierta en el prompt local: solape
zona/persona ≥ 0.5 **e** intensidad corporal medida ≥
`edit.local_target_skin_min_intensity` (0.3, nuevo en config).

Verificación: contratos 17/17 + mixtas 16/16 + medición 17/17 verdes;
`probe_editor_kontext_people_protection` queda 11/20 igual que el
baseline sin estos cambios (deriva preexistente). Ruff PASS, build
PASS, UI temporal v5.1571 PASS (175 endpoints).

Renders reales finales (`v1571_verify/`, sin parches, semántico
activado como en la UI): **body resuelto** — plano completo, más
alta, sin envejecer. **Pose**: el prompt ya es el libre y sin
sufijo de edad, pero el brazo sigue sin levantarse a 512 px en
global (el A/B con descripción detallada sí lo logra vía cámara:
queda como siguiente palanca). **Remove**: la guarda no muerde en
el casco (intensidad pipeline 0,45 ≥ 0,3; solape 0,72) y el motor
sigue sin retirar el casco en regional (residual 69 % avisado);
subir el umbral sin más muestras rompería «medias» (0,37 en probe),
así que queda documentado y ajustable por config.

## Palancas de pose probadas tras v5.1571 (14/12, sin integrar)

Runner `diagnostics/run_pose_levers_20261214.py`, evidencia en
`logs/pose_levers_v51571_20261214/report.json` (config intacta):

- **Descripción detallada sin palabras de cámara**: el gesto aparece
  (brazo en alto saludando), pero el enrutador lo manda a la pasada
  de cámara (Qwen Cámara 2511 Q2, 232 s) y reconstruye el escenario
  (suelo de estudio, trípode visible): cumple con daño colateral.
- **Canvas 1536**: reutilizó la salida anterior (6 s, mismos píxeles
  e idéntico tamaño de archivo); no es evidencia de mejora.
- **Regional sobre la persona entera** (`object-0` spacesuit): el
  marco se reinterpreta con cambio de postura, pero el brazo no se
  levanta de forma limpia.

Conclusión: no integrado. El usuario pidió volver al plan de Codex
(`docs/REVISION_GLOBAL_Y_MOTOR_2026-12-14.md`): diversidad de la
matriz, recorrido Editor→Generate→Animate en UI actual y PASS visual
antes de cualquier promoción de Qwen. La pose en Qwen global sigue
abierta y documentada, no resuelta.
