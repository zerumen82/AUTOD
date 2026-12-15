# Revisión independiente final — objetivo local y composición (2026-12-14)

**Veredicto: APPROVE técnico acotado al snapshot actual.** No acredita calidad
visual, publicación ni modificaciones posteriores al snapshot.

## Alcance

Comparación contra `logs/editor_zone_fix_20261214/before`, no contra HEAD:
`object_grounding.py`, `selected_region_edit.py`, bloque de aceptación de ruta
descrita en `img_editor_manager.py`, configuración `local_target_refinement`
y los dos diagnósticos nuevos de esta corrección. Hashes del estado revisado en
`logs/editor_zone_fix_20261214/reviewer_snapshot.json`.

## Hallazgos corregidos y comprobados

1. El anclaje se evalúa por cada componente local. Un componente correcto ya
   no legitima un vecino de676px que toca solo1px de la semilla. La retención
   de cada componente fuente sustancial se comprueba después del filtro.
2. Las cabezas protegidas se excluyen antes de localizar, tras ampliar máscara
   de generación y escritura, y se restauran exactamente tras feather/Poisson.
   Se corrigió la reintroducción de1.600px protegidos de la primera revisión.
3. El límite exterior usa el soporte de escritura autorizado con su margen;
   la guarda de piel conserva zona original y umbrales anteriores. Escritura
   remota fuera de ese soporte continúa rechazada.
4. La contradicción global/local se entrega con `compliant=False` y aviso.
   El gate global se ejecuta y no se modifica el presupuesto.
5. La composición toma la figura medida del bruto real y LaMa recibe la foto
   original con el hueco completo enmascarado, también debajo de la figura
   nueva. La restauración del exterior y protecciones del caller se mantienen.
6. Una predicción de un solo píxel ya no autoriza rellenar todo el hueco.
   Las guardas configurables exigen soporte semántico mínimo y retención de
   piel generada antes de llamar LaMa; si falla, conservan el bruto con aviso.
   Corregida también la pérdida de media figura con una predicción parcial.
7. Componentes nativos pequeños se agrupan solo bajo política local confirmada,
   usando minimum_reference_side existente. Las partes grandes siguen separadas;
   agrupación conserva exactamente la zona y no aumenta presupuesto. Se corrigió
   la regresión del argumento settings=None y se verifica el call histórico.
8. La armonización de fondo se omite solo cuando el fondo se reconstruirá en
   composición; el parámetro nuevo conserva defaultTrue para los otros callers.
   La regresión de piel clara convertida en gris por el shift de fondo queda
   cubierta por un contrato CPU que comprueba tono y detección de piel.
9. La receta de objetivo local confirmado usa pasos/cfg del modelo configurado;
   las otras rutas mantienen su receta. Contrato ejecutado del dispatcher
   comprueba receta, composición y vista original sin cubierta.
10. Medición del sujeto intenta primero su descriptor original y después la
   consulta genérica ya configurada; máximo dos consultas, deduplicadas. Ambas
   usan las mismas guardas de soporte, finitud, separación y retención de piel.
   Si ninguna sirve se conserva bruto con aviso. Un contrato ejecutado comprueba
   orden exacto y recuperación de figura cuando la primera predicción es cero.
11. El fallback de esa etapa captura Exception, incluidas las excepciones reales
   de ORT que no heredan de RuntimeError; no captura BaseException. El contrato
   usa Fail de ONNX Runtime realmente instanciado, sin inferencia.

## Evidencia ejecutada por el reviewer

- Contratos nuevos: **30/30**, exit0. Incluyen vecinos, protección, validación de
  configuración, límites de escritura, aceptación real del manager mediante
  AST, composición figura/fondo/exterior, borrado del hueco entero, predicción
  escasa/parcial/no finita/saturada y fallo ORT.
  Registro: `logs/editor_zone_fix_20261214/reviewer_subject_fallback_contracts_final.txt`.
- Probe histórico de división de componentes: **10/10**, exit0. Registro:
  `logs/editor_zone_fix_20261214/reviewer_grouping_legacy_final.txt`.
- Ruff de tres módulos de producto y dos diagnósticos nuevos: **PASS**.
- Probes históricos reejecutados sobre este estado: entrega de zona17/17
  (`reviewer_native_zone_delivery.txt`) y barefoot33/33
  (`reviewer_native_barefoot.txt`), ambos exit0.
- Primera revisión: barefoot33/33. Segunda revisión:18/18 antes de composición.
  El barrido final del autor sobre el código definitivo sigue siendo necesario.

La revisión detectó y bloqueó inicialmente: anclaje agregado entre componentes,
reintroducción de protección, desacuerdo del margen con la guarda externa,
predicción escasa que borraba la figura y excepción ORT sin fallback. Las
correcciones anteriores sustituyen los veredictos CHANGES_REQUESTED previos.

## Límites

Solo CPU y lectura de código/configuración; ningún HTTP, GPU, render, instalación
ni reinicio ejecutado por el reviewer. Los fixtures no acreditan forma/color en
fotos reales. Los umbrales de segmentación/color son guardas medidas, no prueba
de calidad general ni garantía semántica de identidad en toda foto.

La composición restaura patch=original fuera de write antes del feather hacia
fuera, por lo que esa parte del feather no mezcla diferencias; Poisson aún
actúa. Confirmar visualmente bordes y resultado final con inferencia real.

La evidencia de un proceso iniciado antes de terminar la inserción de composición
no acredita esta etapa nueva. El autor debe usar render con hashes posteriores
a la implementación final. Build, incremento de versión, UI real y aceptación
visual del usuario están fuera de este APPROVE técnico. Ninguna categoría se
cierra por esta revisión.
