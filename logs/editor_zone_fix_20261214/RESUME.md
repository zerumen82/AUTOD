# v5.1565 — progreso 2026-12-14

Autorización: el usuario aprobó el plan explicado con «hazlo». No pedir otra
aprobación por los ajustes rutinarios dentro de máscara/contexto/color/bordes.

Producto actual (no modificar otros cambios previos del árbol):
- selected_region_edit.py, object_grounding.py, img_editor_manager.py;
  config/editor_selection.json local_target_refinement y versión1565 en
  run/core/AGENTS/spec00/README. Backups preturno logs/editor_zone_fix_20261214/before.
- Localización con anclaje por CADA componente local, retención de todos los
  componentes fuente sustanciales; máscaras protegidas de cabezas en medición,
  generación, escritura y entrega. Guard exterior usa write_support real;
  flat-skin sigue zona original. Composición conserva figura y rellena fondo
  con LaMa sobre original/hueco ENTERO, no hueco menos figura. Guardas de
  soporte mínimo/retención de piel impiden destruir figura por heat escaso.
  Fallo ORT conserva bruto con aviso. Grupo de componentes nativos<64 solo
  local confirmado; defaultNone normalizado y probado.
- Contradicción gate global/local conserva candidato sin otro render y con
  compliant=False, no inventa éxito ni falsea presupuesto.

Verificación vigente:
- Reviewer /root/review_local_target APPROVE técnico final de27contratos y
  split histórico10/10; reviewer_final.md y reviewer_snapshot.json vigentes.
- Ruff completo run/roop/ui (sin ui/tob) PASS; build launcher PyInstaller
  v51565 exit0 logs/build_v51565_20261214.txt. Root exe SHA igual al compilado
  FF2C9930CDA8209DE3D37AFD8DB6ED2552FB409654798246AA14E4CE9A3BF547.
- UI HTTP real en puerto privado PASS v51565, Generate catálogo y firmas
  Android10/9/8. UIs de usuario7861(PID5064) y7862(PID24416) intactas; Comfy8188
  PID24476, no reiniciar ni interrumpir renders ajenos.
-17/17 regresiones PASS en regressions/report.json, después6/6 pertinentes en
  composition_regressions; últimas27/27 y split10/10 ejecutados tras agrupación.

Visual real:
- integrated_grouped/ en diagnostics/out/editor_zone_fix_20261214 es último
  manager integrado: primera foto166,27s/2pasadas, última85,83s/1pasada.
  Última mejora clara: dos pies, sin óvalo ni textura de suelo inventada;
  queda textura irregular en tobillos. Primera aún FAIL: agrupar elimina
  deformación extrema pero sigue anatomía/tono extraños. Ambos compliantFalse.
- dog/helmet en integrated_review: eliminaciones completas inspeccionadas,
  mano vecina y resto visibles, no PASS usuario ni categorías cerradas.
- integrated_composition/ es arnés que se lanzó antes de completarse la edición
  parcial de selected_region_edit; NO acredita composición nueva. integrated_final
  sí acredita composición, pero aún dividía pequeños componentes (primera FAIL).
- Directo no_hole=True24pasos: bruto natural pero mueve pies/pose y entrega
  recortada a posiciones previas no sirve. Artefactos fuera producto, descartado.

Ensayo activo:
- logs/editor_zone_fix_20261214/native_steps_masked.py (session25615): primera
  foto, receta8pasos de config/model_configs longcat (antes24hardcoded body),
  máscara normal, contexto1/figura+fondo vigente, misma semilla424242. No es
  producción; decidir tras inspección. Ficha oficial Turbo consultada:
  https://huggingface.co/meituan-longcat/LongCat-Image-Edit-Turbo (8evaluaciones).
  Sin instalaciones ni cambios de motor.

Pendiente: juzgar ensayo8pasos; si se integra, receta SOLO local confirmado
  desde configuración, tests y reviewer del delta, render manager final de
  ambas fotos. Si no mejora, descartar y declarar primera aúnFAIL honestamente.
  Terminar informe docs/CORRECCION_ZONA_EDITOR_2026-12-14.md, MEMORY y registro
  super-brain3-Projects/autoauto analyses/log/index (skillproject-update leída,
  anunciada; ficha/reglas del usuario no tocar). No hay aprobaciones externas
  pendientes. No commits. Dejar UI vigente sin reinicio y explicar que hay que
  cerrar/reabrir cuando quiera cargar nueva versión.

## Cierre del turno (2026-12-14)

Hecho: ensayo8pasos integrado (receta de config para el objetivo confirmado,
24 fijos fuera de esa ruta); render manager final de las dos fotos en
verified_final con los hashes del reviewer; barrido del autor 30/30, 10/10,
33/33, 17/17 y Ruff PASS; informe docs/CORRECCION_ZONA_EDITOR_2026-12-14.md
creado; MEMORY, spec/03 y docs/PENDIENTES actualizados. super-brain vacío, sin
registro posible. Sin commits, build ni reinicio de UIs.
Abierto: anatomía de pies (seis dedos, longitud) en la foto del vestido,
anillo de tono en sus tobillos, pie adelantado sin anatomía en la primera, y
gate global de «shoes» que sigue midiendo la piel nueva. Sin PASS del usuario.

## v5.1566 — tono de piel convergente y tono de borde (2026-12-14)

- Causa medida del anillo del tobillo: la piel entregada quedaba 9,1 L por
  debajo de la referencia y el bucle paraba en el umbral de AVISO (12 L); además
  la referencia de persona no representa la pierna en sombra del borde.
- `selected_region_edit.py`: `harmonization.tone_converge_l` como objetivo del
  bucle (hasta 6 pasadas, corte sin ganancia) y `_match_edge_skin_tone`, que
  interpola la piel exterior de la foto y la lleva a la piel entregada con
  caída de 24 px, tope 14 L y nada tocado fuera de la zona.
- Contratos: 30/30 objetivo local, 21/21 zona (4 nuevos de tono de borde),
  33/33 barefoot, 10/10 split, Ruff PASS. Registros `author_v51566_*.txt`.
- Render real: `logs/editor_zone_fix_20261214/v51566b/` (136,14 s,
  25.276 px, `compliant=False`, `user_visual_acceptance: pending`).
- Medido después del render: residual dentro de 6 L, shift de borde máximo
  11,7 L en 2.731 px, escalón a 12 px dentro de la zona de +18 a +14 L.
- Abierto: el anillo suave sigue visible; seis dedos y pies alargados son del
  bruto del motor. Sin build, sin APK, sin reiniciar la UI v5.1563.

## v5.1566 — aclaración del anillo (2026-12-14, misma tanda)

- `_debug_dump` (env `AUTOAUTO_EDITOR_DUMP_DIR`) guarda `raw_patch` y
  `composed_before_poisson`. Volcado en `v51566c_dump/`.
- El `raw_patch` de LongCat YA trae la banda clara y la cresta del tobillo: el
  anillo no lo dibuja el pegado, así que no se arregla en la costura.
- Experimento de pasos (misma foto y semilla): 8 pasos 78,36 s y forma limpia;
  20 pasos 99,84 s con bordes duros. Config restaurado a 8 pasos.
- Dos renders independientes salieron idénticos píxel a píxel.
- `changed_pixels` del verificador cuenta cualquier diferencia (±1): 762.397 px,
  pero solo 12.771 px con cambio >8 fuera de la franja de pies y 0 en las 700
  filas superiores.
