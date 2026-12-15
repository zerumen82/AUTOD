# spec/01 — Arquitectura

## Estado del backend y evaluación de motor — v5.1569, 2026-12-14

ComfyUI instalado 0.48.2, Torch 2.8.0+cu128; launcher actual sin `--normalvram`
en 8 GB, reserva configurada de 2 GB. Generate, Editor y Animate comparten
este backend: una muestra correcta del Editor no valida los otros workflows.
Las UIs de versiones anteriores pueden conservar código en memoria.

`qwen_edit_comfy_client.py` incorpora la variante `qwen21`: difusión GGUF
Q4_K_M, encoder Qwen3-VL W4A8, VAE propio y `TextEncodeQwenImage21` con ocho
pasos/CFG1. v5.1569 repara geometría, cancelación/progreso, upload, deadlines y
registro de ejecución. Receta/archivos/transporte salen del bloque `qwen_edit`
en `config/model_configs.json`, validado por `get_qwen_edit_model_config`.
`edit.qwen_version=nsfw` y Auto/general/apariencia siguen con LongCat.
Qwen ya usa `reference_canvas` y la espera compartida; la selección regional
visual sigue limitada a Kontext/LongCat. El comparador usa un JSON aislado en
su proceso y no altera el selector de producción. Evidencia y límites:
[reparación Qwen](../docs/REPARACION_CLIENTE_QWEN_2026-12-14.md).

## Procesos

| Proceso | Puerto/ruta | Quién lo usa |
|---|---|---|
| AutoAuto UI (Gradio) | `ui/main.py` | Pestañas: 🚀 Generate, 🎨 Image Editor, Face Swap, Animate, Settings |
| ComfyUI (local) | 8188, fijo (`ui/tabs/comfy_launcher.py:18-21`) | Generate, Image Editor, Animate — **compartido** |
| Android (APK nativa Kotlin) | HTTP contra la API Gradio | `MainActivity.kt` + `GradioClient.kt` en `android_app/autoapp/` |

### Mejorar fotos

`ui/tabs/enhance/ui.py` construye el comparador, la galería de presets con
iconos SVG locales (`assets/enhance_presets/`) y un acordeón cerrado para los
ajustes manuales. `ui/tabs/enhance/events.py` aplica cada receta a la foto
seleccionada y guarda presets personalizados. `ui/tabs/enhance/presets.py` lee
`config/enhance/presets/*.json`; el orden y los límites de controles proceden
de `config/enhance/enhance.json`. `ui/tabs/enhance/logic.py` procesa cada foto
y aplica el gate de calidad por paso. Los iconos son archivos del proyecto, sin
dependencia de red.

## Módulos clave

Selector visual aprobado 2026-10-18: `element_selection.py` propone regiones
medidas mediante detectores/segmentación locales, con parámetros en
`config/editor_selection.json`. Cada análisis contiene huella RGB, tamaño y
regiones (id, etiqueta, máscara, caja, procedencia). `gr.State` de sesión mantiene
análisis/selección; la imagen marcada es solo visualización. Un callback separado
envía al manager la imagen limpia y la selección validada. Los endpoints antiguos
conservan su firma y su flujo sin selección explícita.

La selección múltiple se une en una máscara; el motor elegido procesa su recorte con la receta configurada.
`selected_region_edit.py` se invoca antes de preflight/NLP/cámara/calidad en
`generate_intelligent`: valida huella RGB completa, tamaño, IDs y máscaras;
un rechazo conserva la foto, sin pasar a edición global. Recorta la fuente
limpia y limita el pegado al soporte medido, incluso tras acabado clásico.
La referencia de objetos recibe contexto configurable más amplio por su
procedencia medida; las cabezas conservan contexto local. `reference_canvas.py`
escala sin deformar y añade padding a bloques latentes, que el cliente retira
antes de restituir el tamaño del recorte. Esto no amplía la máscara de escritura
ni cambia la preparación legacy sin selección explícita.
`selection_events.py` mantiene revisión de análisis en `SelectionSession`
deepcopyable y descarta resultados tardíos tras cambiar/reutilizar la foto.
El backbone CLIP local se inyecta por parámetro; no se modifica `clip.load`.

### 🚀 Generate (`ui/tabs/gen/` + `roop/img_editor/flux_gen_comfy_client.py`)
- `ui.py` → formulario (prompt, estilo/luz/encuadre/piel, orientación, motor, ESRGAN, rewriter).
- `events.py` → `on_generate_image` → `get_flux_gen_client().generate_ai(...)`.
- `flux_gen_comfy_client.py` → traducción ES→EN, rewriter LLM, ensamblado de
  prompt (`gen_prompt_modifiers.py`) y workflows para SDXL, FLUX, Chroma y
  Klein; HART se delega a su cliente. `generate()` distingue T2I de imagen de
  referencia y admite de una a cuatro muestras. Sin seed explícita usa tiempo.
- `on_generate_image` conserva los diez primeros argumentos para la APK;
  el evento de escritorio añade controles, referencia y elección de ruta.
- Salida: `generate/gen_<ts>.png` y muestras adicionales con sufijo numérico
  (`roop/output_paths.py` y `ui/tabs/gen/events.py`).

### 🎨 Image Editor (`ui/tabs/img_editor/` + `roop/img_editor/img_editor_manager.py`)

- H-EDIT-REFERENCE (24/25-10): `_instruction_clauses` mantiene relativa y
  continuación del predicado juntas antes de extraer alcance/sujeto/hechos.
  En grounding focal de cabeza Kontext, CLIPSeg usa una plantilla fotográfica
  configurada que contiene el sujeto íntegro una sola vez; head/hair y prompts
  generativos siguen sus contratos. Bboxes y cobertura de todos los candidatos
  quedan en log; configuración inválida se rechaza sin elegir otra cabeza.
- H-EDIT-ENGINE-STATUS (24/10): el callback captura un informe por contexto de
  ejecución. Kontext elegido fija el archivo configurado como modelo requerido;
  la ruta medida con visión puede declarar expresamente otro modelo mediante
  `permit_vision_model` / `allow_vision_engine=True` (autorización posterior del
  25–28/10, registrada en MEMORY.md). Los clientes comprueban la política antes de sus efectos
  externos y registran solamente ejecuciones que devuelven imagen. El informe
  alimenta el estado visible; no altera prompts, máscaras ni muestreo. Un rechazo
  permanece durante la petición para impedir reintentos/fallbacks encubiertos.
- `generate_intelligent()` es la puerta de entrada: NLP
  (`nlp/semantic_analyzer.py`), elección de motor (`_route_edit_engine`),
  medición de máscaras, ventana local (`_appearance_work_region`), integración
  (`_integrate_local_generation`) y verificación VLM (`instruction_verifier`).
- En apariencia local, la silueta del sujeto medido determina la ventana de
  trabajo y el contexto. LongCat Turbo edita esa ventana con su receta nativa
  de 8 pasos y referencia visual `index`, sin máscara de ruido latente; en la
  prueba neutra la máscara de ruido devolvía el pelo intacto. La integración
  escribe la región pedida, medida en la foto. Para una cabeza, el soporte de
  pegado se amplía proporcionalmente a su tamaño y suaviza el borde exterior:
  así entran tanto el contorno nuevo del modelo como el material anterior que
  desapareció. El soporte excluye las demás cabezas detectadas, incluso las de
  menor confianza. Esta ampliación se limita a apariencia local de cabeza;
  fuera de ella sigue la integración de cada categoría.
- Cuando una región amplia cubre una superficie existente,
  `_refine_measured_silhouette` usa píxeles medidos del primer plano como semilla
  de GrabCut local y excluye fondo dentro de esa región. La utilidad no conoce
  palabras ni clases de objeto. `_head_with_its_hair` la alimenta con el rostro
  seleccionado y pelo medido; si no hay pelo, usa la cara o el sujeto medido.
  `_refine_measured_surface` aplica el mismo cálculo a apariencia local de
  sujetos y regiones locales de objetos, con resolución y borde configurados.
  Postura, cuerpo, añadir y quitar conservan sus regiones estructurales, que
  pueden necesitar píxeles nuevos fuera de la silueta previa. La selección
  de región por el segmentador y la calidad de generación siguen requiriendo
  PASS visual independiente por categoría.
- La recoloración perfila el soporte semántico con GrabCut y evita una segunda
  expansión cromática del pelo. Transfiere Lab a/b conservando textura y añade
  el desplazamiento de L de baja frecuencia si supera el umbral configurado
  (edit.recolor_texture_min_luminance_shift); calcula a resolución acotada y
  aplica por teselas. No introduce listas de colores ni prendas para enrutar.
- Cuerpo completo une la semilla original y las siluetas anterior/posterior,
  con límites configurados de crecimiento, cobertura y caras vecinas. El caso
  final real sigue mostrando costuras: geometría medida no significa PASS visual.
- La persona genérica se mide en una inferencia con segmenter.person_mask;
  sustituye cinco inferencias idénticas variando umbral. El A/B real conserva
  todos los píxeles. Eliminación/fondo/superficie leen edit.measured_sampling.
- El launcher compartido valida comfy_runtime.reserve_vram_gb de
  config/model_configs.json y añade el argumento nativo --reserve-vram.
  Valor vigente2GB aprobado por el usuario, conservado tras completar eliminación
  antes atascada; no garantiza latencia de todos los motores. Cero lo desactiva.
- Clientes: `flux_edit_comfy_client.py` (Kontext/Klein y compatibilidad de
  alias antiguos), `qwen_camera_comfy_client.py` (POV), `qwen_edit`, `boogu`,
  `hart`, `icedit`, `omnigen2`. La presencia de un cliente no autoriza usarlo
  cuando el contexto exige el modelo Kontext configurado sin excepción explícita.
- El cliente de edición puede conservar el modelo residente para reutilizarlo;
  no hay descarga obligatoria tras cada render. La liberación explícita usa
  `POST /autoauto/unload`; Generate aplica su propia descarga al finalizar.
  El nodo está en `ui/tob/ComfyUI/custom_nodes/autoauto_unload.py`.

### Acabado de superficies v5.1555

measured_contour.py mide en CPU el contorno con SAM2 local y evidencia CLIPSeg.
_body_surface_finish integra RGB de la generación; no conserva por fuerza la
textura antigua. Límites en edit.measured_contour; unión final medida contra
semilla original. Con varias caras y sin máscara de propiedad se abstiene este
acabado, manteniendo el procesamiento múltiple anterior. Cuerpo completo,
uncover/cover y compuestas no se convierten en transferencias de color.

### Contratos compartidos

- H-EDIT-WAIT-FINISH (05/11): `comfy_progress.py` mide espera/fases/pasos con
  reloj monotónico. El progreso WS disponible precede al sondeo HTTP; los
  latidos conservan pasos reales y muestran edad del evento/latencias, sin
  acreditar salud del proceso. El historial aporta duración del servidor
  por separado. Cadencias en `generation_prompt.json/comfy_progress`.
  En la rama corporal sin selección de `edit_described_subject`, el candidato
  se valida antes de TOP; el caller conserva rechazo/reintento y validación
  final tras el acabado. No cambia la receta ni la selección de motor.
- `roop/img_editor/prompt_translator.py` (ES→EN), `prompt_rewriter.py`, `comfy_progress.py`, `job_cancel.py` (scopes `SCOPE_GENERATION` / `SCOPE_IMG_EDITOR`).
- `roop/comfy_workflows.get_comfyui_url()` — compatibilidad de URL ComfyUI local.
- Calidad: `image_quality_pipeline.py` (ESRGAN/tiers), `hyperreal_polish.py`, `top_tier_finish.py`.

### Config
- `config/model_configs.json` → modelo, steps/cfg/sampler por motor, leído por
  los clientes de generación y edición.
- El escritorio lee editor_ui.default_engine=auto y
  editor_ui.automatic_appearance_engine=longcat de generation_prompt.json;
  route_editor.default_engine=longcat configura la ruta general.
  model_configs.json/longcat proporciona el peso y la receta LongCat.
  Kontext explícito y los alias legacy conservan su compatibilidad mediante
  el bloque kontext; Android mantiene el contrato legacy documentado en su guía.
  Recortes y pegado protegen el exterior y las personas ajenas.
- editor_selection.json/edit contiene removal_fill_mode y measured_sampling:
  eliminación con el motor elegido sobre el original, fondo con referencia
  espacial y superficies con edición nativa y soporte semántico de pegado.
  removal_fill_mode=lama conserva el relleno LaMa explícito. Los límites de
  geometría corporal y transferencia de luminosidad también están configurados
  allí; no se usan nombres de objetos para enrutar.
- `config/generation_prompt.json` → prefijos, `lora_catalog`.
- `config/generation_prompt.json/editor_ui` → default del Editor independiente
  de Generate y de los defaults compatibles de la API antigua.
- `config/camera_pose.json` → señal de medición y discriminación de candidatos
  de cámara; las 96 frases entrenadas siguen siendo el contrato del LoRA.
- Chroma usa T5 único con loader `type=chroma`, opciones del tokenizador y CFG
  real de `model_configs.json`; FLUX mantiene su workflow dual y FluxGuidance.

## Reglas de integración Generate ↔ Editor

1. El puente Gen→Edit ya existe: con imagen de referencia, `_route_is_editor`
   en `ui/tabs/gen/events.py` respeta `editor`/`img2img`; en `auto` consulta
   `route_prefers_editor`. La rama de edición importa el manager de forma
   diferida. Sin imagen no se usa el puente; `img2img` es el default actual.
2. Cualquier parámetro nuevo de Generate usa el mismo patrón que el editor: aceptado por `generate(...)`, con default tomado de `config/`.
3. El servidor 8188 no se reinicia entre pestañas; toda prueba real debe comprobar antes si hay un render activo.
