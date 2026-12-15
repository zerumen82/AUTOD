# Revisión independiente — Qwen regional y UI v5.1570

**Veredicto: APPROVE técnico acotado al snapshot final de esta revisión.**

No certifica calidad visual, obediencia general de Qwen, latencia, build,
interacción gráfica, APK ni el resto del árbol de trabajo. No se ejecutó
inferencia, HTTP real, GPU, instalación ni reinicio por este reviewer.

## Alcance

`selected_region_edit.py`: receta/carga regional, selección detectada Qwen,
máscara pintada real y persona/objetivo medidos; soporte de escritura y
restitución tras acabado. Manager: entradas públicas, presupuesto y retorno
local sin reintento global una vez localizada la petición. Lector/configuración
Qwen: referencia source/crop y acabado native/harmonize, variante qwen21 para
elección explícita, Auto conservado en LongCat. UI: Motor/Tipo de edición en
Avanzado y conservación de Qwen explícito al orientar la categoría.

Diagnósticos revisados: contratos regionales, comparador aislado, prueba UI
HTTP, fixture barefoot/local_target y verificación real por selector público.
Esta última se leyó, no se ejecutó desde revisión.

## Hallazgos corregidos y comprobados

1. El guard del manager que rechazaba Qwen antes de selección fue retirado.
   Los contratos llaman la entrada pública y alcanzan el adaptador elegido.
2. La UI ofrece Qwen mediante nombre/variante de configuración y no lo cambia
   a Auto cuando se usa una categoría. Los defaults siguen en Auto/LongCat.
3. Pintada y detectada consultan presupuesto antes de carga/generación y
   cuentan una generación exitosa; agotado no carga/genera y fallo no gasta.
4. Una persona descrita ambigua con varias caras conserva el original. Una
   petición Qwen localizada no pasa después a un reintento de marco completo.
5. Se conserva el exterior tras un acabado adversario que cambia tamaño y
   todos los píxeles. La pintada usa su máscara real, sin fabricar IDs del
   selector, y no multiplica dos veces el alpha del pincel.
6. Referencia source usa foto completa y restaura tamaño antes de crop(box);
   el contrato de imagen patrón verifica coordenadas y omisión de armonización
   cuando la receta pide native. El soporte de escritura deriva de zona
   medida/márgenes/feather/Poisson y resta las protecciones.
7. **Hallazgo de esta revisión:** Qwen con máscara y «Solo acabado» todavía
   generaba una imagen; con texto vacío omitía el acabado. Repro anterior en
   `logs/reviewer_qwen_only_finish_repro_20261214.py/.txt`. Corregido mediante
   `finish_only` antes de traducción/carga/generación. Verificación independiente
   de seis combinaciones: pintada/detectada × only_finish/solo_mejora/texto
   vacío, incluso con presupuesto agotado; sin gastar pasadas y exterior exacto.

## Verificaciones ejecutadas sobre archivos estables

| Comprobación | Resultado | Log |
| --- | --- | --- |
| Contratos regionales por arnés CPU sin HTTP | 19/19 PASS | reviewer_qwen_regions_contracts_final_20261214.txt |
| Selección histórica | 15/15 PASS | reviewer_qwen_regions_legacy_selection_final_20261214.txt |
| Matriz independiente de acabado regional | 6/6 PASS | reviewer_qwen_regions_finish_matrix_final_20261214.txt |
| Ruff de Python revisado | PASS | reviewer_qwen_regions_ruff_final_20261214.txt |

El script `reviewer_qwen_regions_final_check_20261214.py` verificó igualdad
de hashes antes/después de ejecutar estas comprobaciones. Snapshot de 15
archivos: `logs/reviewer_qwen_regions_20261214.json`. Los dobles de inferencia
y acabado son explícitos y exclusivos de los diagnósticos CPU; no son
evidencia generativa ni visual. El fixture local_target añade engine=longcat
al entorno AST real sin retirar aserciones; el autor registra su 30/30 aparte.

## Límites de la aprobación

El autor debe completar inferencia, cancelación cuando corresponda y comparación
de píxeles exteriores con los hashes aprobados. Las imágenes experimentales
anteriores al snapshot no acreditan el código final. Esta revisión no aprueba
promover Qwen a Auto ni declara cerradas las nueve categorías: la aprobación
visual del usuario y la diversidad siguen pendientes. Tampoco acredita el
exterior de todas las rutas globales Qwen fuera de las tres entradas regionales
revisadas. Cambios posteriores de los archivos del snapshot requieren contraste
o revisión nueva según su alcance.
