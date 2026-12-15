# Qwen regional y UI simplificada — v5.1570 (2026-12-14)

Plan: `plans/qwen_regions_ui_20261214.md` (autorizado «HAZLO»).
Revisión independiente: `logs/reviewer_qwen_regions_20261214.md`
(APPROVE técnico acotado al snapshot de 15 archivos
`logs/reviewer_qwen_regions_20261214.json`).
Evidencia: `logs/qwen_regions_v51570_20261214/`; recopilador final
`final_checks.json` (`all_ok=true`, exit 0).

## Qué cambió

- Qwen explícito (`qwen_edit`/`qwen21`) entra en selección visual y en
  persona/objetivo medidos, compartiendo carga/receta regional con
  Kontext/LongCat. Auto sigue en LongCat; `qwen_version="nsfw"` de
  producción intacto no se tocó como default.
- El exterior se conserva tras el acabado: el soporte de escritura deriva
  de zona medida/márgenes/feather/Poisson menos protecciones, y se
  restituye tras un acabado adversario. Una petición Qwen ya localizada
  no cae a reintento de marco completo.
- UI: «Motor» y «Tipo de edición» viven en «⚙️ Avanzado» (cerrado por
  defecto); callbacks/API conservados (9/8/10 parámetros Android).
- Hallazgo del reviewer corregido antes del snapshot: Qwen con máscara y
  «Solo acabado» generaba imagen; ahora `finish_only` precede a
  traducción/carga/generación (matriz 6/6).

## Verificación con los hashes aprobados (sin cambios desde el snapshot)

- Contratos regionales 19/19, selección histórica 15/15, matriz de
  acabado 6/6 (reviewer); regresiones finales 17/17 exit 0
  (`regressions_final/cpu_report.json`, rerun completo tras la
  interrupción que lo dejó en 5/17).
- Ruff de producto PASS; build PyInstaller PASS (`build_final.txt`,
  19:43; el shim del launcher no cambia y PyInstaller reutiliza el EXE:
  `dist/AutoAuto.exe` y raíz coinciden en tamaño/fecha).
- UI temporal real v5.1570 PASS (`ui_http_final.json`): título v5.1570,
  175 endpoints, Generate 13 motores, firmas Android 9/8/10, Motor/Tipo
  en Avanzado cerrado; cerrada al terminar, sin tocar UIs del usuario.
- Inferencia real `explicit_final_resumed/report.json` (astronauta
  512×512, cabeza medida, seed 424242): pintada 162,23 s y detectada
  53,73 s con `qwen-image-2.1-turbo-Q4_K_M.gguf` registrado; análisis
  del selector 59,64 s. Descrita real `described_final/report.json`
  («la mujer debe ir sin zapatos», 880×1168, 113,61 s, entregada).
- Exterior recomputado de forma independiente (recopilador final):
  pintada 39.678 px cambiados, 0 fuera de máscara; detectada 40.085, 0
  fuera; descrita 21.102, 0 fuera de su máscara guardada.
- Cancelación REAL regional (`cancel_real/report.json`, diagnóstico
  nuevo `diagnostics/probe_qwen_regions_cancel_real_20261214.py`):
  prompt `dbd96d1a-74e4-4c0c-922a-2483552e3942` observado en cola,
  cancelado a los 17,23 s con nota «Cancelado», sin modelo registrado,
  sin imagen nueva y sin rastro en cola; ComfyUI propio apagado al
  terminar. Cola comprobada vacía antes.
- Configuración de producción intacta durante los renders
  (`config_unchanged=true`, SHA de `editor_selection.json` idéntico).

## Límites (sin cerrar)

- Sin PASS visual del usuario: las imágenes se inspeccionaron (cabeza
  astronauta convincente; pies descalzos en la descrita), pero ninguna
  categoría de las nueve se declara resuelta y Qwen no se promueve a
  Auto. La aprobación cubre las tres entradas regionales revisadas;
  rutas globales Qwen fuera de ellas no están acreditadas.
- Latencia no constante (162 s en frío con carga vs 53 s en caliente);
  no prometer tiempos.
- El árbol de trabajo sigue sin commitear (decisión del usuario).
