# Auditoría Forense y Corrección de Tracking en FaceSwap (Lote 2026-11-30)

## 1. Contexto de la Sesión
- **Fecha y Hora**: 2026-11-30 19:31 - 21:25
- **Proceso Principal**: PID 26068 (AutoAuto FaceSwap)
- **Log General**: `logs/ui_start_20261130_192047.log`
- **Versión Base**: v5.1475 → **Versión Final**: v5.1476

---

## 2. Comparativa Forense del Lote (6 Vídeos)

| # | Archivo | Frames Totales | Frames Swapped | Cobertura | Hueco Máximo sin Swap | Veredicto |
|---|---|---|---|---|---|---|
| **1** | `cuckold_beta...mp4` | 1.175 | 1.175 | **100.0%** | **0.0 s** (0 frames) | 🟢 **PASS / BIEN** |
| **2** | `1789143862133.mp4` | 5.787 | 5.340 | **92.3%** | **1.6 s** (48 frames) | 🟢 **PASS / BIEN** |
| **3** | `BlackedWorld69...mp4` | 631 | 624 | **98.9%** | **0.12 s** (3 frames) | 🟢 **PASS / BIEN** |
| **4** | `CirenV_2...mp4` | 868 | 351 | **40.4%** | **10.3 s** (310 frames) | 🔴 **FAIL / MAL** |
| **5** | `clubcornud...mp4` | 1.652 | 861 | **52.1%** | **10.1 s** (242 frames) | 🔴 **FAIL / MAL** |
| **6** | `cuckindo...mp4` | 679 | 445 | **65.5%** | **3.9 s** (118 frames) | 🔴 **FAIL / MAL** |

---

## 3. Análisis Detallado de los 3 Vídeos con Fallos

### Vídeo 4: `CirenV_2_20260418__2045342302525337784...mp4`
- **Log**: `logs/process_20261130_210048.log`
- **Pérdida**: 517 frames (59.6% del vídeo sin intercambio facial).
- **Causa Raíz**:
  - Escena con 3 a 4 personas simultáneas (`caras=3`, `caras=4`).
  - En el fotograma 419, tras un movimiento de cámara/zoom suave, la orientación de la cara cambió.
  - La similitud ArcFace respecto a la referencia cayó a `0.11 - 0.21`.
  - El algoritmo de re-búsqueda (`_reacquire_face_global`) tenía bloqueado el rescate espacial (`not multi_face`), impidiendo re-anclar la cara aunque estaba a menos de 50 px del centro anterior.
  - El umbral de rescate por `tracking_emb` exigía rígidamente `0.48` constante, provocando 310 frames consecutivos (fotogramas 420 al 729, más de 10 segundos) de fotogramas originales sin swap y 14 avisos de `[WARNING] SIN IDENTIDAD CONFIRMADA`.

### Vídeo 5: `clubcornud_20260527__2059657586425631146...mp4`
- **Log**: `logs/process_20261130_210719.log`
- **Pérdida**: 791 frames (47.9% del vídeo sin intercambio facial), repartidos en 44 desconexiones.
- **Causa Raíz**:
  - En un vídeo vertical (720×960), un primer plano ocupa fácilmente más del 8% de la superficie total.
  - La regla de guardia anti-zoom (creada históricamente para el caso Sabrina 4K) establecía que si el área superaba el 8% y la visibilidad era `< 75%`, la cara se descartaba incondicionalmente (`_why = "gigante cortada por borde del frame"`).
  - Cuando el sujeto se acercaba al borde superior (frente cortada al 74% de visibilidad), el tracker la descartaba como falso positivo durante 242 fotogramas continuos (f173 a f414 = 10.1 segundos), a pesar de ser la misma persona seguida en fotogramas anteriores.

### Vídeo 6: `cuckindo_20260328__2037698938443100497...mp4`
- **Log**: `logs/process_20261130_212046.log`
- **Pérdida**: 234 frames (34.5% del vídeo sin intercambio facial).
- **Causa Raíz**:
  - **Arranque en blanco**: Durante los primeros 36 fotogramas (1.2 s), la cara única del plano daba similitud `0.12 - 0.14 <= 0.35` con la foto seleccionada en la UI. Al existir `_be` (embedding), el código ignoraba el `_bb` (bbox IoU), negándose a anclar.
  - **Salto espacial errático**: En el fotograma 434, el fallback espacial calculó `max_dist = 350 px` (en un vídeo de 480 px de ancho, lo que representa más del 70% del encuadre). Saltó 306 px a otra zona, corrompió la cinemática, fue rechazado en f441 y provocó un vacío de 118 fotogramas (f432 a f549) en estado perdido.

---

## 4. Cambios Implementados en `roop/ProcessMgr.py` (v5.1476)

1. **`_setup_selected_faces_frame_mode`**:
   - Se añadió soporte para que, si el plano contiene una sola cara (`len(valid_faces) == 1`) y coincide espacialmente con la caja de selección del usuario (`IoU >= 0.35`), se asigne una puntuación suficiente (`0.40 + 0.40 * iou`) para anclar inmediatamente en el fotograma 1.

2. **`_reacquire_face_global`**:
   - **Rescate espacial en multi-cara**: Si `last_center` existe, se permite recuperar la cara si está a `dist < máx(120, face_w * 1.2)` y a más de 60 px de cualquier otra cara en escena.
   - **Relajación progresiva de `_rescue_min`**: Cuando `re_fails >= 10`, el suelo de confianza del embedding consolidado de tracking desciende gradualmente de 0.48 hasta 0.28, absorbiendo giros de perfil y variaciones de iluminación.

3. **`_find_target_face_for_selected_mode`**:
   - **Guardia anti-zoom re-calibrada**: La regla de «gigante cortada por borde» comprueba continuidad cinemática (`IoU >= 0.20` o centro `< 120 px` respecto a `_last_swap_bbox`). Si hay continuidad o si no existe una cara alternativa pequeña en el plano (no es el caso Sabrina 4K), se conserva con `_visible_frac >= 0.50`.

4. **Fallback Espacial Cauteloso**:
   - La distancia máxima de búsqueda espacial `max_dist` queda acotada en función de las dimensiones del fotograma (`min(0.32 * frame_min_dim, ...)`), bloqueando teletransportes de 306 px en vídeos de 480p.

5. **`_validate_locked_identity`**:
   - Si el candidato mantiene una continuidad espacial estrecha con el último swap (`_c_dist < 100 px`), el margen de identidad no se penaliza por caras lejanas del fondo que casualmente devuelvan similar puntuación ArcFace.

---

## 5. Verificación y Resultados de Pruebas

- `diagnostics/probe_faceswap_continuity_20261130.py`: **8/8 PASS**.
- `diagnostics/probe_faceswap_recent_reacquire_20261120.py`: **PASS**.
- `py_compile`: Sin errores en todos los módulos tocados.
- `ruff check`: 0 errores en `roop/ProcessMgr.py`, `run.py` y `roop/core.py`.
- `pyinstaller --clean AutoAuto.spec`: `dist/AutoAuto.exe` compilado y actualizado.
- Documentación y versionado actualizados:
  - `run.py`: `v5.1476`
  - `roop/core.py`: `v5.1476`
  - `AGENTS.md`: `v5.1476`
  - `spec/00-PRINCIPIOS.md`: `v5.1476`
  - `spec/03-PENDIENTES.md`: Entrada de versión y auditoría registrada
  - `MEMORY.md`: Registro histórico consolidado
