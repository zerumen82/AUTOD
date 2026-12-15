# Revisión independiente final de reparación Qwen — 2026-12-14

**Veredicto: APPROVE técnico acotado al snapshot actual.** Sin certificación
visual, inferencia real, cancelación real, build o UI por este reviewer.

## Alcance

Cliente Qwen; lector get_qwen_edit_model_config; bloque qwen_edit de
model_configs.json; rama Qwen del manager; contratos CPU; comparador
probe_engine_compare_20261214.py aislado. No se aprueba selección regional
Qwen, Auto, migración2511 aPlus ni otros cambios ajenos del árbol.

## Hallazgos corregidos

1. Acuse perdido en POST/prompt: ahora se recupera exclusivamente por el
   client_id único guardado en la cola del server. Búsqueda acotada por
   stop_timeout_seconds y limpieza mediante prompt_id propio. Aceptación tardía
   se vuelve a consultar; si no se confirma, se expresa incertidumbre y nunca
   se interrumpe trabajo ajeno. Contratos ejercitan esas tres situaciones.
2. Doble gasto Qwen: eliminado solo el gasto de rama específica. El bloque común
   sigue contando una generación exitosa; contrato ejecuta el AST real de rama
   Qwen más gasto común y el método real de presupuesto: éxito1, fallo0.

## Comprobaciones ejecutadas

- **21/21 contratos CPU PASS**, exit0. Registro:
  `logs/reviewer_qwen_client_contracts_final_20261214.txt`.
- Ruff de cliente, lector, manager, contratos y comparador: **PASS**.
- Canvas isotrópico/padding restaurado al tamaño de origen. La inferencia del
  autor debe verificar adicionalmente el escalado propio del nodo Qwen21.
- Upload usa nombre/subfolder del servidor; client_id evita colisiones por reloj;
  códigos HTTP se comprueban y descarga usa params codificados.
- Cancelación antes de publicar no produce HTTP; después de prompt_id o fallo
  de callback limpia solo la tarea propia. Inspeccionado server.py instalado:
  /interrupt con prompt_id no cambia a interrupción global.
- Deadline monotonic y timeouts HTTP positivos y finitos. Semilla0 y pasos40
  de2511 conservados; receta fija Qwen21 sale de configuración.
- allow_model precede upload/generación; record_execution solo tras éxito.
- Manager inicializa _vision_body antes de bifurcación y transmite callbacks.
- Comparador escribe el JSON aislado únicamente en su directorio de salida;
  redirige element_selection._SETTINGS_PATH dentro del proceso y lo restaura.
  Comprueba hashes del JSON compartido antes/después; no lo sobrescribe.

## Límites

Solo transporte simulado en contratos y lectura de código/configuración;
ningún HTTP real, GPU, render, instalación o reinicio por el reviewer.
No se extrapolan los contratos a obediencia visual, latencia ni compatibilidad
real de todas las variantes/nodos. La inferencia y cancelación reales siguen
siendo responsabilidad de la validación final del autor sobre estos hashes.

Hashes: `logs/reviewer_qwen_client_snapshot_20261214.json`. Esta aprobación
sustituye CHANGES_REQUESTED anterior para los dos hallazgos corregidos y no
cubre cambios de código posteriores al snapshot.
