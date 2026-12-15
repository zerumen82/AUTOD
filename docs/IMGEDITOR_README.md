# Image Editor — guía vigente v5.1569

El editor recibe una foto y una instrucción. Mide los conceptos de la petición
y sus regiones antes de elegir una ruta; no usa catálogos de especies, prendas
o géneros para decidir qué editar.

## Entorno y arranque

Backend instalado: ComfyUI 0.48.2 con Torch 2.8.0+cu128. En 8 GB el launcher
actual omite `--normalvram`; las UIs abiertas con versiones anteriores pueden
conservar el arranque antiguo. Verificar versión y actividad antes de reabrirlas.

Usa el entorno virtual y los modelos ya instalados del proyecto. El escritorio,
Generate y Animate comparten ComfyUI local en 8188. El equipo de referencia tiene
una RTX 3060 Ti de 8 GB. Clonar el repositorio no instala modelos ni prepara el
entorno; ninguna instalación o descarga se realiza sin autorización.

Desde la raíz, el arranque existente es:

    & .\venv\Scripts\python.exe run.py

## Motores y regiones

El escritorio muestra Auto por defecto. La ruta general y la apariencia
automática usan LongCat, según config/generation_prompt.json. Una elección
explícita de motor se conserva; los clientes y alias legacy tienen sus contratos
propios. Android mantiene el contrato legacy documentado en su
[guía](../android_app/README_APK.md), independiente del default del escritorio.

Qwen Image 2.1 Turbo está instalado como candidato `qwen21`, pero no sustituye
Auto. La selección Qwen sigue en `edit.qwen_version=nsfw`; una prueba directa
del cliente 2.1 no representa el enrutado general. v5.1569 repara geometría,
cancelación/progreso, transporte y registro, con receta en model_configs.json.
Su integración local completa y la aceptación visual siguen pendientes;
selección visual regional admite Kontext/LongCat. Evidencia:
[reparación Qwen](REPARACION_CLIENTE_QWEN_2026-12-14.md).

El selector «Tipo de edición» eleva el eje elegido; imagen y conceptos medidos
determinan el soporte. La selección visual permite una o varias regiones, valida
imagen/IDs/máscaras y conserva el exterior. Una máscara ausente no autoriza
regenerar toda la foto. Postura y cámara tienen sus rutas estructurales.

La eliminación procesa el original con soporte completo y oclusiones protegidas.
edit.removal_fill_mode=lama permite elegir el relleno LaMa anterior.
edit.measured_sampling conserva recetas configurables para superficies,
eliminación y fondo. La composición corporal mide soporte antes/después, con
límites de crecimiento y protección de caras ajenas. Las superficies conservan
textura y admiten la luminosidad medida de la edición.

## Uso desde Python

La API vigente del manager devuelve imagen, mensaje y máscara opcional:

    from PIL import Image
    from roop.img_editor.img_editor_manager import get_img_editor_manager

    manager = get_img_editor_manager()
    source = Image.open("mi_imagen.png").convert("RGB")
    result, message, mask = manager.generate_intelligent(
        source,
        "Change the background to a forest",
        engine="auto",
        scope_hint="background",
        use_rewriter=False,
        enhance_faces=False,
        auto_upscale=False,
        quality_mode=False,
    )
    if result is not None:
        result.save("resultado.png")
    print(message)

Los ejemplos no equivalen a una garantía de cumplimiento. Consultar la firma
de generate_intelligent y su implementación para opciones avanzadas.
La selección visual usa análisis e IDs emitidos por el selector; no se fabrican
máscaras ni identificadores para simular una selección válida.

## Configuración y validación

- config/generation_prompt.json: defaults y políticas de rutas de la UI.
- config/model_configs.json: pesos, pasos y recetas de cada motor instalado;
  comfy_runtime.reserve_vram_gb=2.0 es la reserva compartida aprobada (0 la
  desactiva). No se cambia ni se reinicia durante trabajos en cola.
- config/editor_selection.json: segmentación, soporte, pasadas, oclusiones,
  pegado y recetas de edición medida; segmenter.person_mask configura la
  inferencia única de persona.
- config/editor_verification.json: cámara, añadidos, localidad y armonización.
- [Revisión actual](REVISION_GLOBAL_Y_MOTOR_2026-12-14.md),
  [Arquitectura](../spec/01-ARQUITECTURA.md),
  [pendientes visuales](PENDIENTES_2026-11-13.md) y
  [reparaciones históricas v5.1554](REPARACIONES_2026-12-13.md).

Lint, sintaxis, contratos CPU y build tienen alcances distintos. Una imagen
guardada o una máscara posterior vacía no prueban cumplimiento visual.
Las categorías siguen abiertas hasta sus muestras reales y PASS del usuario.
