# Reparaciones del estado revisado — v5.1554 (2026-12-13)

Petición autorizada: «arréglalo todo», tras REVISION_ESTADO_2026-12-13.md.
Registro en curso; las pruebas tienen alcance explícito y no constituyen
aceptación visual global.

## Correcciones aplicadas

- Imports de callbacks FaceSwap; reproducción de foto, vídeo decodificado
  y estado vacío sin alterar los píxeles de la previsualización.
- Limpieza de 87 diagnósticos del lint principal. Se preservan exports
  Face/Frame e imports con efectos de configuración; las interrupciones no
  se tragan como fallos ordinarios.
- Editor: elimina la segunda expansión cromática que llevaba una máscara
  de pelo del 3,7 % al 32,5 % de la foto; mínimo desde segmenter.min_coverage.
  Transfiere luminosidad de baja frecuencia además de color cuando el cambio
  medido lo exige, en un mapa acotado y con pegado por teselas.
- Eliminación: receta del motor elegido sobre la foto original, con
  oclusiones protegidas; LaMa disponible por configuración explícita.
  Fondo con referencia espacial; superficies con receta nativa configurable.
- Cuerpo: soporte semántico antes/después, copia de memoria escribible,
  límites de cobertura/crecimiento y rechazo de componentes que invaden
  caras ajenas.
- README, arquitectura, guía del editor, pendientes y cabecera de MEMORY
  distinguen estado vigente de historial. Versión sincronizada v5.1554.

## Evidencia y límites

Baseline exacto: logs/fix_all_20261213/before/ y baseline_manifest.json.
Lint inicial: lint_before.json, 87 diagnósticos. Lint principal y
git diff --check han pasado después de corregir las observaciones del reviewer.
El reviewer aprueba técnicamente lint/callbacks; revisión final del editor
pendiente.

Los probes nuevos ejercitan callbacks originales con foto y vídeo reales;
transferencia de luminosidad, coordenadas y exterior; rechazo de mapas
corporales saturados, vecinos y matrices de solo lectura.
Barrido CPU: logs/fix_all_20261213/contracts/ y regressions.json.

La primera tanda real se descartó: ocultar CUDA en el diagnóstico hizo que el
detector de VRAM omitiera la ruta medida RTX y entrara en legacy/pulido.
Se identificaron y detuvieron solo sus dos procesos y el prompt propio
25aa4744-8d20-47dd-9e15-1bd802ee1910, previa lectura de cola sin trabajos
pendientes. Esa salida no acredita la ruta de producción.

La segunda tanda usa GPU visible y registra peticiones reales en
diagnostics/out/editor_repairs_20261213/attempt2/report.json y
logs/fix_all_20261213/real_attempt2.txt. Resultados y build se completarán
antes del cierre; no hay PASS visual anticipado.

Sin instalaciones, modelos nuevos, commits ni interrupción de trabajos ajenos.
