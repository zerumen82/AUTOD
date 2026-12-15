import gradio as gr


CSS_STYLE = """
    .img-editor-container {
        background: #020617;
        padding: 30px;
        border-radius: 20px;
        border: 1px solid #1e293b;
        box-shadow: 0 10px 30px rgba(0,0,0,0.5);
    }
    .img-editor-header { text-align: center; margin-bottom: 25px; }
    .img-editor-header h2 {
        background: linear-gradient(90deg, #22d3ee, #a855f7);
        -webkit-background-clip: text;
        -webkit-text-fill-color: transparent;
        font-size: 32px;
        font-weight: 800;
    }
    .btn-transform-main {
        background: linear-gradient(135deg, #06b6d4 0%, #a855f7 100%) !important;
        color: white !important;
        font-weight: 900 !important;
        height: 64px !important;
        border-radius: 14px !important;
        font-size: 18px !important;
        letter-spacing: 1px;
        text-transform: uppercase;
        border: none !important;
    }
    .prompt-box-img {
        background: #0f172a !important;
        border: 2px solid #22d3ee !important;
        border-radius: 12px !important;
    }
"""


def build_img_editor_ui():
    gr.HTML(f"<style>{CSS_STYLE}</style>")

    with gr.Column(elem_classes=["img-editor-container"]):
        with gr.Group(elem_classes=["img-editor-header"]):
            gr.Markdown("## ✨ IMAGE EDITOR AI")
            gr.Markdown(
                "_Edita cualquier cosa con lenguaje natural: color, pose, fondo, "
                "añadir/quitar objetos, ropa, calidad… Sin censura._"
            )

        with gr.Row():
            with gr.Column(scale=1):
                input_img = gr.Image(label="Imagen de Entrada", type="pil", height=480)

                prompt = gr.Textbox(
                    label="¿Qué quieres cambiar?",
                    placeholder=(
                        "Ej: colorea esta foto B/N · hazla de pie · quita la persona del fondo · "
                        "añade un sombrero · vestido rojo · cambia el fondo por una playa · "
                        "más saturado y nítido…"
                    ),
                    lines=3,
                    elem_classes=["prompt-box-img"]
                )

                with gr.Row():
                    gen_btn = gr.Button("✨ TRANSFORMAR", variant="primary", elem_classes=["btn-transform-main"], scale=3)

                with gr.Row():
                    quality_mode = gr.Checkbox(label="🎨 Modo Calidad", value=False,
                                               info="Elimina posterización, artefactos, mejora nitidez, restaura caras y upscale ESRGAN. El contenido no se edita.")

                with gr.Row(visible=True):
                    enhance_tier = gr.Radio(
                        choices=[("HD (1920px)", "hd"), ("4K (3840px)", "4k"), ("8K (7680px)", "8k")],
                        value="hd",
                        label="Resolución de salida (Modo Calidad)",
                        info="HD: salida hasta 1920px (solo amplía si la imagen es menor). 4K/8K: upscale IA adaptativo con detalle real; fallback Lanczos si el modelo no está"
                    )

                with gr.Accordion("⚙️ Opciones", open=False):
                    engine = gr.Dropdown(
                        choices=[
                            ("✨ FLUX.2 Klein 4B (default 8GB: rapido, 4 pasos, ~5GB VRAM)", "klein"),
                            ("🎯 FLUX.1 Kontext Q4_K_M (12B, ~6.5GB total, mejor follow)", "kontext"),
                            ("🧩 Qwen-Image-Edit Q2_K (20B, ~7GB solo UNet — uso puntual)", "qwen_edit"),
                            ("🧩 Qwen Cámara (POV/ángulos, ~1152px en 8 GB)", "qwen_camera"),
                            ("⚠️ FLUX.2 Klein 9B (NO entra en 8GB, usar solo con 12GB+)", "klein_9b"),
                        ],
                        value="kontext", label="Motor"
                    )
                with gr.Row():
                    # Valor de denoise auto-determinado: 0.8 para edits fuertes
                    # en modo HART autoregresivo (rango 0.0-1.0, donde 0.2=sutil, 0.6=medio, 0.9=radical)
                    denoise = gr.Slider(minimum=0.0, maximum=1.0, step=0.05, value=0.8,
                                        label="Fuerza de Edición (0 = Auto)",
                                        info="0.2: Sutil, 0.6: Medio, 0.9: Radical. " +
                                            "Sistema decide el valor óptimo para tu prompt")

                with gr.Accordion("🔄 Modo Autoregresivo", open=False):
                    gr.Markdown("""
                        La **generación autoregresiva** encadena iteraciones:
                        el resultado de cada paso se realimenta como entrada.
                        Útil para cambios complejos: "hazlo más oscuro" → "añade un sombrero" → "cambia el fondo".
                    """)
                    # Calcular iteraciones óptimas automáticamente
                    from roop.img_editor.img_editor_manager import _calculate_autoregressive_iterations
                    auto_iterations_val = _calculate_autoregressive_iterations(
                        {"magnitude": 0.7, "body_transform": False}, engine
                    )
                    autoregressive = gr.Checkbox(
                        label="🔁 Modo Autoregresivo",
                        value=False,
                        info="Cada iteración usa el resultado anterior como nueva entrada"
                    )
                    auto_iterations = gr.Slider(
                        minimum=1, maximum=20, step=1, value=auto_iterations_val,
                        label="Iteraciones",
                        info="Número de veces que el prompt se aplica autoregresivamente. " +
                             "3-5 para cambios moderados, 5-7 para cambios complejos."
                    )

                status = gr.HTML("<div style='text-align:center; color:#64748b; padding:10px;'>Listo</div>")

            with gr.Column(scale=1):
                with gr.Tabs():
                    with gr.TabItem("🖼️ RESULTADO"):
                        output_img = gr.Image(label="Resultado", height=500)
                    with gr.TabItem("🎭 MÁSCARA"):
                        mask_preview = gr.Image(label="Máscara generada", height=400)

                with gr.Row():
                    bt_use_as_input = gr.Button("🔄 USAR COMO ENTRADA", variant="secondary", scale=2)
                    bt_open_folder = gr.Button("📂 ABRIR SALIDA", scale=1)

    return {
        "input_img": input_img,
        "prompt": prompt,
        "gen_btn": gen_btn,
        "output_img": output_img,
        "status": status,
        "mask_preview": mask_preview,
        "engine": engine,
        "denoise": denoise,
        "autoregressive": autoregressive,
        "auto_iterations": auto_iterations,
        "quality_mode": quality_mode,
        "enhance_tier": enhance_tier,
        "bt_use_as_input": bt_use_as_input,
        "bt_open_folder": bt_open_folder,
    }
