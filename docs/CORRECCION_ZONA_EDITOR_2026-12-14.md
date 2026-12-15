# Corrección de zona medida del Image Editor — v5.1565 (2026-12-14)

> Snapshot de v5.1565 con observaciones posteriores de tono v5.1566. El APPROVE
> y los hashes de abajo acreditan ese snapshot, no el árbol v5.1568 ni Qwen ni
> ComfyUI 0.48.2. Estado actual: [revisión global y motor](REVISION_GLOBAL_Y_MOTOR_2026-12-14.md).

Estado: **APPROVE técnico del reviewer y barrido final del autor en verde**.
**No hay PASS visual del usuario.** Los zapatos se eliminan en las dos fotos
reales, pero la anatomía de los pies todavía no es correcta en una de ellas.

## Qué cambió en el producto

- `roop/img_editor/object_grounding.py`: medición local del objetivo nombrado
  con anclaje por CADA componente. Se conservan todos los componentes fuente
  sustanciales; se rechaza el cambio de instancia, la respuesta saturada y la
  inferencia fallida. Guardas de soporte mínimo y de retención de piel.
- `roop/img_editor/selected_region_edit.py`: máscaras de generación y escritura
  con margen sobre el soporte real, cabezas protegidas en medición, generación,
  escritura y entrega, composición de figura / fondo / exterior y omisión de la
  armonización de fondo cuando la composición lo reconstruye.
- `roop/img_editor/img_editor_manager.py`: aceptación del candidato local, receta
  del objetivo confirmado tomada de `config/model_configs.json` (8 pasos de
  LongCat Turbo, antes 24 fijos) y aviso honesto cuando la medida global
  contradice la zona local (`compliant=False`), sin repetir render.
- `config/editor_selection.json`: bloque `edit.local_target_refinement`.
- Versión v5.1565 en `run.py`, `roop/core.py`, `AGENTS.md`, `spec/00-PRINCIPIOS.md`,
  `README.md`.

## Verificación de este turno (código final)

| Comprobación | Resultado | Registro |
| --- | --- | --- |
| Contratos de objetivo local, contexto y composición | 30/30, exit 0 | `logs/editor_zone_fix_20261214/author_final_tests_20261214.md` |
| Probe histórico de división de componentes | 10/10, exit 0 | `logs/editor_zone_fix_20261214/reviewer_grouping_legacy_final.txt` |
| Probe de estado descubierto (barefoot) | 33/33, exit 0 | `logs/editor_zone_fix_20261214/author_final_barefoot.txt` |
| Probe de presupuesto y entrega de zona | 21/21, exit 0 (v5.1566; 17/17 en v5.1565) | `/tmp/zone6.log`, `logs/editor_zone_fix_20261214/author_final_zone.txt` |
| Ruff de producto y diagnósticos del cambio | PASS | `logs/editor_zone_fix_20261214/author_final_ruff.txt` |
| Reviewer independiente | APPROVE técnico acotado | `logs/editor_zone_fix_20261214/reviewer_final.md` |

Los hashes del snapshot revisado coinciden con los del render real
(`reviewer_snapshot.json` = `code_snapshot` de `verified_final/report.json`),
así que esa inferencia se ejecutó con el snapshot final de v5.1565. No se
afirma coincidencia con los archivos actuales, modificados en versiones posteriores.

## Render real integrado

`diagnostics/out/editor_zone_fix_20261214/verified_final/`, semilla 424242,
prompt «la mujer debe ir sin zapatos», registro completo en
`logs/editor_zone_fix_20261214/real_verified_final.txt`.

| Foto | Tiempo | Píxeles cambiados | Caja del cambio | Cumplimiento |
| --- | --- | --- | --- | --- |
| primera (`mask_controls/first_source.png`) | 61,42 s | 51.437 | `[157,1017,473,1201]` | `compliant=False` (medida global contradice la zona local) |
| última (`editor_zone_real_20261214/v51564/source.png`) | 56,75 s | 25.679 | `[343,859,521,1016]` | `compliant=False` (mismo motivo) |

Lo que se ve, inspeccionado por el agente sobre los recortes (no es PASS del
usuario):

- Foto 1: tacones negros eliminados, dos pies descalzos sobre la alfombra, sin
  óvalo de suelo inventado y sin manchas de tono.
- Foto 2: tacones negros de la mujer del vestido eliminados, dos pies descalzos
  sobre el suelo de piedra.

## Defectos que siguen abiertos

1. **Foto 2, número de dedos.** El pie izquierdo de la entrega muestra seis
   dedos y los pies salen algo alargados. El bruto del motor ya los trae así:
   es límite del modelo a esta resolución de recorte, no un defecto del pegado.
2. **Foto 2, anillo en los tobillos.** Medido con el volcado de etapas de
   v5.1566 (`AUTOAUTO_EDITOR_DUMP_DIR`, `raw_patch.png`): la banda clara del
   tobillo **ya está en el bruto del motor**, con la línea de cresta incluida;
   no la dibuja el pegado. v5.1566 acercó el tono entregado a la referencia
   (residual +9,1 L → dentro de 6 L) y añadió el cierre de tono en el borde
   (shift máximo 11,7 L en 2.731 px de piel): el escalón medido a 12 px dentro
   de la zona baja de +18 a +14 L, así que la costura queda más corta pero la
   banda del motor sigue visible. Abierto hasta cambiar resolución de recorte o
   modelo.
3. **Foto 1, pies sin anatomía de dedos.** El pie adelantado aparece como una
   masa lisa; el tono es más claro que la pierna.
4. **Medida global en contra.** «shoes» sigue midiéndose en la foto entregada
   (62 % y 92 % del soporte anterior) porque la piel del pie ocupa la misma
   región. El producto no falsea el resultado: avisa y conserva el candidato.
5. El presupuesto se agota con una sola pasada por foto; no queda margen para
   reintentar la costura sin cambiar la política.

## Límites

- Solo una semilla y dos fotos. No acredita diversidad de calzado, noches,
  posición sentada ni cuerpo completo.
- Los contratos CPU no miden forma ni color: son guardas de mecanismo.
- No se ejecutaron build, APK ni reinicio de las UIs del usuario en este turno.
- Ninguna categoría de las nueve se declara cerrada.

## Cambios de v5.1566 (mismo día, cierre del anillo)

- `roop/img_editor/selected_region_edit.py`: el bucle de tono converge a
  `harmonization.tone_converge_l` (por defecto la mitad del umbral de aviso) en
  vez de parar en el umbral de 12 L, con hasta 6 pasadas y corte si no hay
  ganancia. Añadido `_match_edge_skin_tone`, que mide el tono de la piel
  exterior de la foto y lo lleva a la piel entregada con caída de 24 px hacia
  el interior de la zona, tope de 14 L y sin tocar píxeles fuera de la zona.
- `config/editor_verification.json`: `tone_converge_l: 5.0`,
  `edge_skin_falloff_px: 24.0`, `edge_skin_max_shift_l: 14.0`.
- `diagnostics/probe_editor_zone_delivery_budget_20261214.py`: cuatro contratos
  nuevos (acercar el borde a la piel exterior, dejar la foto intacta, decaer
  hacia el interior y respetar el tope) y el contrato de tono del parche baja
  de 15 a 7 L de tolerancia.
- Reglas generales: ninguna rama nueva nombra prenda, parte del cuerpo ni foto;
  todo sale de la piel medida y de los parámetros de configuración.
- Render real v5.1566: `logs/editor_zone_fix_20261214/v51566b/` (91,69 s,
  `report.json`); la entrega sigue con `compliant=False` por la misma medida
  global. Dos ejecuciones independientes dieron imágenes idénticas, así que la
  comparación es válida. El `changed_pixels` del verificador cuenta cualquier
  diferencia (±1 incluidas): 762.397 px, pero con umbral >8 solo 12.771 px
  fuera de la franja de los pies y 0 en las 700 filas superiores.
- Contratos: 30/30 objetivo local, 21/21 zona, 33/33 barefoot, 10/10 split,
  Ruff PASS.
- `_debug_dump` en `selected_region_edit.py`: con `AUTOAUTO_EDITOR_DUMP_DIR`
  guarda `raw_patch` y `composed_before_poisson`; sin la variable no escribe
  nada. Sirve para separar un defecto del motor de uno del pegado.
- Experimento de pasos del motor (misma foto y semilla): 8 pasos → 78,36 s y
  forma limpia; 20 pasos → 99,84 s y bordes más duros (dedos con dientes de
  sierra, calle del suelo más marcada). Se conservan los 8 pasos del turbo.

## Evidencia reutilizable

- Brutos del motor: `logs/editor_zone_fix_20261214/raw_01760.png` (foto 1),
  `raw_01761.png` (foto 2).
- Recortes 100 %: `zoom_first_feet.png`, `zoom_latest_feet.png`,
  `zoom_latest_source_feet.png`.
- Comparativa original/entrega: `verified_final_feet.png`.
