# Revisión del Image Editor — 2026-12-13

Sesión revisada: v5.1552, `logs/ui_start_20261212_210812.log`.
El usuario confirma mejora general y precisa: «lo del perro es lo que no ha sido bueno».
Revisión documental/visual; sin cambios de código, configuración o procesamiento.

## Perro: FAIL visual confirmado

Antes: `img_editor/edit_1797112390.png`. Después: `img_editor/edit_1797116025.png`.
Inspección de ambas imágenes: desaparece la cabeza; permanecen cuerpo, patas y restos sobre el sofá.
Comparación real con Pillow/NumPy: imágenes 880×1168, 15.547 píxeles diferentes (1,5126 %), bbox `[255,615,387,776)` con límites superiores exclusivos. Fuera de esa caja los píxeles son idénticos: partes visibles del animal nunca se modificaron.

El log extrae `al perro`, mide cobertura 1,2 %, amplía 360 px y ejecuta LaMa sobre la región. No hay generación LongCat para esta petición; se omite el refino focal. Después CLIPSeg devuelve máscara vacía para `al perro` pese a los restos visibles. Se guarda con «cumplimiento visual no verificado», sin PASS visual.

Diagnóstico: soporte efectivo de eliminación incompleto. La caja del cambio demuestra que partes del animal quedaron intactas. Sin la máscara intermedia no se puede atribuir cada píxel inmóvil al segmentador frente a las protecciones posteriores. El prompt `Remove the al perro completely` muestra una anomalía bilingüe; no se ha probado por A/B que sea la causa.

Siguiente trabajo recomendado, pendiente de alcance aprobado: reproducir esta pareja, guardar máscara inicial y final de escritura, revisar cobertura del animal completo y extracción bilingüe. Corregir de forma general para objetos, animales y personas, sin listas de especies ni dilatación arbitraria; comprobar desaparición completa, reconstrucción del sofá y conservación de las personas. No cambiar el motor antes de aclarar la cobertura. Máscara vacía posterior no equivale a eliminación visual completa.

## Zapatos: mejora aceptada en este caso

Los pies aparecen mayoritariamente descalzos. La aclaración del usuario identifica al perro como el resultado malo; no se extiende esa aceptación a toda la categoría ropa.

- Dos componentes, cubierta LaMa y 24 pasos por componente; generaciones de 183,953 s y 61,328 s.
- Piel: primer componente 8 %→84 % en parche y 21 % entregada; segundo 49 %→95 % y 81 % entregada. `_skin_passes_strongly` admite un aumento de 10 puntos aunque no alcance 55 %, por eso acepta el 21 %.
- El gate global vuelve a medir `shoes` y activa una tercera pasada directa de 12 pasos (56,234 s). Discrepancia ya advertida en MEMORY v5.1551. Sin comparar el candidato compuesto anterior con la entrega no se demuestra que esa pasada sea inútil.
- La ruta directa incluye pelo (+58.615 px) en la zona calculada: posible extensión improcedente para una petición de pies. No demuestra cambio final del pelo; falta la entrada original para medirlo.
- Tiempos de cliente sumados: 301,515 s. HTTP máximo 0,328 s, callback máximo 0,000 s; este registro no apunta a bloqueo de red/callback.

## Documentación y límites

MEMORY v5.1552 trata uncover sin objetivo nombrado. Esta sesión pide zapatos y perro; no verifica ese cambio de cuerpo completo.
`docs/PENDIENTES_2026-11-13.md` ya mantenía eliminación abierta por restos de visor fuera de máscara en el astronauta. El perro aporta otro caso de soporte incompleto, sin demostrar idéntica causa interna.
`logs/probe_versatility_20261212.txt`: 23 tests, 8 fallos. Las ocho identidades coinciden con `logs/probe_versatility_baseline.txt` (seis de adiciones/compuestas y dos contratos de eliminación). No se repitió la suite ni se declara que todas las expectativas históricas sigan vigentes. La suite global no está verde.
Código contrastado: `img_editor_manager.py` (`_measured_removal_left`, aceptación descrita y ruta LaMa), `selected_region_edit.py` (`_compute_skin_shares`, `_skin_passes_strongly`) y `lama_inpaint.py`.
No se generaron imágenes nuevas ni se ejecutaron lint/build de producto; sin reviewer independiente nuevo. Ninguna categoría cerrada. La sesión registra cierre de ventana y cola 0/0 antes de detener ComfyUI; esta revisión no reinició ni interrumpió servicios.
