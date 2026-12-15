# Reparación del cliente Qwen — continuación autorizada «SIGUE» (2026-12-14)

Petición: continuar el cambio de motor después de la revisión global. Se
corrigen sus defectos reproducidos sin promover otro default ni instalar pesos.
Contexto: MEMORY y docs/REVISION_GLOBAL_Y_MOTOR_2026-12-14.md, v5.1568.

Causa: preparación por ejes, polling propio, upload por segundos y receta
especial fuera de configuración; la rama del manager omite callbacks.

- [x] Reproducir fallos con contratos CPU del método real.
- [x] Configurar modelos/recetas/transporte y reutilizar reference_canvas,
      comfy_progress y edit_execution; conectar callbacks del manager.
- [x] Aislar el comparador del JSON compartido; conservar Auto/LongCat.
- [x] Probar contratos/regresiones, render real y cancelación dirigida.
- [x] Reviewer independiente, lint/build/UI, versión y bitácora.

Impacto esperado: geometría original, cancelación de la propia tarea, límites
HTTP y estado real del motor; sin modificar las recetas de Generate/Animate
ni el procesamiento FaceSwap/Enhance. Riesgos: preparación nueva puede cambiar
la imagen generada; guardar muestras reales y no confundir contrato con calidad.
El pipeline Plus de 2511, una refactorización general y la promoción a Auto
no forman parte de esta reparación. La validación visual general sigue abierta.
