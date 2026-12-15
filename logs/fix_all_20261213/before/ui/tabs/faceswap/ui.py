import gradio as gr
import ui.tabs.faceswap.logic as logic
from roop.faceswap_config import get_faceswap_config

def build_faceswap_ui():
    """Define la estructura visual de la pestaña FaceSwap"""

    # v5.1489 — tamaño de las galerías de caras (origen/destino) desde config.
    _fs_cfg = get_faceswap_config()
    _gallery_columns = int(_fs_cfg.get("ui_gallery_columns", 4))
    _gallery_height = int(_fs_cfg.get("ui_gallery_height", 560))
    gr.HTML("""
        <style>
            .faceswap-container {
                background: #020617;
                padding: 30px;
                border-radius: 20px;
                border: 1px solid #1e293b;
                box-shadow: 0 10px 30px rgba(0,0,0,0.5);
            }
            .faceswap-header { text-align: center; margin-bottom: 25px; }
            .faceswap-header h2 {
                background: linear-gradient(90deg, #3b82f6, #10b981);
                -webkit-background-clip: text;
                -webkit-text-fill-color: transparent;
                font-size: 32px;
                font-weight: 800;
            }
            .btn-faceswap-main {
                background: linear-gradient(135deg, #3b82f6 0%, #10b981 100%) !important;
                color: white !important;
                font-weight: 900 !important;
                height: 64px !important;
                border-radius: 14px !important;
                font-size: 18px !important;
                letter-spacing: 1px;
                text-transform: uppercase;
                border: none !important;
            }
            .origin-gallery { border: 2px solid #3b82f6 !important; border-radius: 12px; background: rgba(59, 130, 246, 0.03); }
            .target-gallery { border: 2px solid #10b981 !important; border-radius: 12px; background: rgba(16, 185, 129, 0.03); }
            .face-counter {
                background: linear-gradient(90deg, #1e293b, #334155);
                color: #3b82f6;
                padding: 10px;
                border-radius: 8px;
                text-align: center;
                font-weight: bold;
                margin-bottom: 10px;
                border: 1px solid #475569;
                font-size: 14px;
                letter-spacing: 1px;
            }
            .dynamic-panel {
                background: linear-gradient(180deg, rgba(59, 130, 246, 0.08) 0%, rgba(139, 92, 246, 0.08) 100%);
                border: 1px solid #8b5cf6;
                padding: 6px !important;
                border-radius: 8px;
                margin-top: 2px;
                margin-bottom: 2px;
                box-shadow: 0 1px 5px rgba(139, 92, 246, 0.1);
            }
            /* Galeria de caras detectadas - mejorada para visualizacion */
            .small-face-gallery { 
                min-height: 220px !important; 
                gap: 6px !important; 
                padding: 6px 4px !important; 
            }
            .small-face-gallery > div { 
                gap: 6px !important; 
                padding: 0 !important; 
            }
            .small-face-gallery .grid-container { 
                margin: 0 !important; 
                padding: 0 !important; 
                gap: 6px !important; 
            }
            .small-face-gallery .grid-wrap { 
                gap: 6px !important; 
                padding: 0 !important; 
                margin: 0 !important; 
            }
            .small-face-gallery button.thumbnail-item { 
                width: 140px !important; 
                height: 140px !important; 
                flex: none !important; 
                margin: 0 !important; 
                padding: 0 !important; 
                border-radius: 8px !important; 
            }
            .small-face-gallery img { 
                width: 140px !important; 
                height: 140px !important; 
                object-fit: cover !important; 
                border-radius: 8px !important; 
            }
            .small-face-gallery .gallery-wrapper { 
                padding: 0 !important; 
                margin: 0 !important; 
            }
            /* Reducir espacio del título y descripción del panel */
            .dynamic-panel h3 { 
                margin: 2px 0 !important; 
                padding: 0 !important; 
                font-size: 14px !important; 
                line-height: 1.2 !important;
            }
            .dynamic-panel p { 
                margin: 2px 0 !important; 
                padding: 0 !important; 
                font-size: 12px !important; 
                line-height: 1.2 !important;
            }
            .frame-btn { min-width: 45px !important; font-weight: bold !important; }
            .native-drop-control { display: none !important; }
            /* Zona de arrastre visible: las fotos se sueltan en la galería o
               en la línea de listado (ya no hay caja de subida). */
            #faceswap_src_file_list, #faceswap_dest_file_list {
                border: 1px dashed #3b82f6 !important;
                border-radius: 8px !important;
                padding: 8px 10px !important;
            }
        </style>
    """)

    with gr.Column(elem_classes=["faceswap-container"]):
        with gr.Group(elem_classes=["faceswap-header"]):
            gr.Markdown("## 🎭 FACESWAP AI")
            gr.Markdown("_Intercambio de rostros de alta fidelidad con preservación de identidad._")

        with gr.Row():
            # COLUMNA IZQUIERDA: Selección de Caras
            with gr.Column(scale=3):
                with gr.Row():
                    # Origen
                    with gr.Column():
                        gr.HTML('<div class="face-counter">👤 CARAS DE ORIGEN</div>')
                        input_faces = gr.Gallery(
                            label="Origen", columns=_gallery_columns, height=_gallery_height,
                            elem_classes=["origin-gallery"], interactive=True,
                            allow_preview=False, preview=False,
                            visible=True, object_fit="cover"
                        )
                        input_page_info = gr.Markdown("📄 Página 1 de 1 (0 caras)", elem_id="faceswap_input_page_info")
                        with gr.Row():
                            bt_input_prev = gr.Button("⬅", size="sm")
                            bt_input_next = gr.Button("➡", size="sm")
                        bt_clear_source = gr.Button("🗑 Vaciar origen", size="sm", variant="stop")

                    # Destino
                    with gr.Column():
                        gr.HTML('<div class="face-counter">🎯 CARAS DE DESTINO SELECCIONADAS</div>')
                        target_faces = gr.Gallery(
                            label="Destino", columns=_gallery_columns, height=_gallery_height,
                            elem_classes=["target-gallery"], interactive=True,
                            allow_preview=False, preview=False,
                            visible=True, object_fit="cover"
                        )
                        target_page_info = gr.Markdown("📄 Página 1 de 1 (0 caras)", elem_id="faceswap_target_page_info")
                        with gr.Row():
                            bt_target_prev = gr.Button("⬅", size="sm")
                            bt_target_next = gr.Button("➡", size="sm")
                        bt_clear_target = gr.Button("🗑 Vaciar destino", size="sm", variant="stop")

                with gr.Row(variant="panel"):
                    with gr.Column():
                        src_file_list = gr.Markdown(
                            "📚 **Archivos de origen:** ninguno cargado\n\n"
                            "_Arrastra las fotos sobre la galería de la izquierda o sobre esta línea._",
                            elem_id="faceswap_src_file_list",
                        )
                        with gr.Row():
                            bt_src_files_prev = gr.Button("⬅ Archivos", size="sm")
                            bt_src_files_next = gr.Button("Archivos ➡", size="sm")
                        source_path_input = gr.Textbox(visible=False, elem_id="source_path_input")
                        bt_add_source_paths = gr.Button(visible=False, elem_id="bt_add_source_paths")
                    with gr.Column():
                        dest_file_list = gr.Markdown(
                            "📚 **Archivos de destino:** ninguno cargado\n\n"
                            "_Arrastra las fotos o el vídeo sobre la galería de la derecha o sobre esta línea._",
                            elem_id="faceswap_dest_file_list",
                        )
                        with gr.Row():
                            bt_dest_files_prev = gr.Button("⬅ Archivos", size="sm")
                            bt_dest_files_next = gr.Button("Archivos ➡", size="sm")
                        bt_browse_path = gr.Button(visible=False, elem_id="bt_browse_path")
                        target_path_input = gr.Textbox(visible=False, elem_id="target_path_input")
                        bt_add_target_path = gr.Button(visible=False, elem_id="bt_add_target_path")

            # COLUMNA DERECHA: Preview y Control
            with gr.Column(scale=3):
                file_indicator = gr.Markdown("📂 **Archivo:** Ninguno seleccionado", elem_classes=["file-indicator"])
                
                with gr.Row(variant="compact"):
                    with gr.Column(scale=2):
                        with gr.Row():
                            bt_jump_back_100 = gr.Button("-100", size="sm", elem_classes=["frame-btn"])
                            bt_jump_back_10 = gr.Button("-10", size="sm", elem_classes=["frame-btn"])
                            bt_prev_frame = gr.Button("◀", size="sm", elem_classes=["frame-btn"])
                            bt_next_frame = gr.Button("▶", size="sm", elem_classes=["frame-btn"])
                            bt_jump_fwd_10 = gr.Button("+10", size="sm", elem_classes=["frame-btn"])
                            bt_jump_fwd_100 = gr.Button("+100", size="sm", elem_classes=["frame-btn"])
                    with gr.Column(scale=3):
                        preview_frame_num = gr.Slider(1, 2, value=1, label="🎬 Timeline del Video", step=1.0)
                
                previewimage = gr.Image(label="Vista Previa", height=480)
                
                with gr.Row():
                    bt_prev_file = gr.Button("📂 Anterior", size="sm")
                    bt_use_face_from_preview = gr.Button("🔍 BUSCAR CARAS EN ESTE FRAME", variant="primary", scale=2)
                    bt_next_file = gr.Button("Siguiente 📂", size="sm")

                # Panel de Selección Dinámica
                with gr.Row(visible=False, variant="panel", elem_classes=["dynamic-panel"]) as dynamic_face_selection:
                    with gr.Column():
                        with gr.Row():
                            face_detection_title = gr.Markdown("### ✨ Caras detectadas en el destino")
                            with gr.Row():
                                gender_filter = gr.Dropdown(["Todos", "Hombres", "Mujeres"], value="Todos", label="Género", scale=1)
                                size_filter = gr.Dropdown(["Todos", "Grandes", "Medianas", "Pequeñas"], value="Todos", label="Tamaño", scale=1)
                        
                        gr.Markdown("👆 Haz clic en una cara para añadirla a Destino o usa 👁️ para probar el enhancer. Puedes añadir **hasta 3 caras por vídeo** (p. ej. frontal + perfil): en cada frame se usa la que mejor matchee — ideal para vídeos con cortes. El contador 🎯 sale junto al nombre del archivo.\n\n🎲 **Con Source Aleatorio activado (solo fotos):** selecciona **2-3 caras de la MISMA imagen** → las 2-3 se swappean en el resultado (cada una con su source aleatorio).")
                        
                        with gr.Row():
                            face_selection = gr.Gallery(
                                label="", columns=4,
                                interactive=True, allow_preview=False, 
                                preview=False, object_fit="contain",
                                elem_classes=["small-face-gallery"],
                                scale=4
                            )
                            with gr.Column(scale=1):
                                bt_enhancer_preview = gr.Button("👁️ PREVIEW\nENHANCER", variant="secondary", size="lg")
                                preview_result = gr.Image(label="Comparativa (Antes | Después)", visible=False)

                        with gr.Row(visible=False): # Ocultamos el slider viejo
                            face_selector_slider = gr.Slider(minimum=1, maximum=2, value=1, step=1, label="Selecciona el número de cara")
                            bt_use_selected_face = gr.Button("✅ AÑADIR")

                with gr.Accordion("⚙️ Ajustes Expertos (Fidelidad)", open=False):
                    gr.Markdown("*Defaults ya optimizados — no hace falta tocar nada para calidad + parecido source.*")
                    with gr.Row():
                        autorotate = gr.Checkbox(label="🔄 Auto-Rotar (Mejora Perfiles/Inclinadas)", value=True)
                        smoothing = gr.Checkbox(label="🛡️ Suavizado Temporal (Anti-Parpadeo)", value=True)
                    with gr.Row():
                        source_random = gr.Checkbox(label="🎲 Source Aleatorio (solo Fotos · multi-destino)", value=False, interactive=False)
                    with gr.Row():
                        face_distance = gr.Slider(0.01, 1.0, value=get_faceswap_config()["matching_distance_default"], step=0.01, label="📏 Umbral de Similitud (Bajo = Más Estricto)")
                        blend_ratio = gr.Slider(0.0, 1.0, value=1.0, step=0.01, label="🎨 Mezcla de Piel (1.0 = máximo parecido source)")
                    with gr.Row():
                        enhancer_blend = gr.Slider(0.0, 1.0, value=0.70, step=0.01, label="👤 Parecido Source (0.70 = 70% swap + 30% GFPGAN)")
                    with gr.Row():
                        enhancer = gr.Dropdown(
                            choices=["None", "CodeFormer", "GFPGAN", "Restoreformer++"],
                            value="GFPGAN", label="✨ Enhancer de Calidad (GFPGAN = Mejor para Face Swap)"
                        )

                with gr.Row():
                    bt_start = gr.Button("🚀 INICIAR PROCESAMIENTO", variant="primary", elem_classes=["btn-faceswap-main"], scale=2)
                    bt_stop = gr.Button("⏹ CANCELAR", variant="stop", interactive=False, scale=1)
                    bt_open_output = gr.Button("📂", variant="secondary")
                    bt_use_result_as_source = gr.Button("🔄 Usar resultado como origen", variant="secondary", size="sm")
                
                metrics_display = gr.HTML(logic.get_metrics_html(0, 0, 0, "00:00", "--:--", "Listo"))



    return {
        "input_faces": input_faces, "target_faces": target_faces,
        "dest_file_list": dest_file_list, "src_file_list": src_file_list,
        "target_path_input": target_path_input, "bt_add_target_path": bt_add_target_path, "bt_browse_path": bt_browse_path,
        "source_path_input": source_path_input, "bt_add_source_paths": bt_add_source_paths,
        "previewimage": previewimage, "preview_frame_num": preview_frame_num, "face_detection_title": face_detection_title, 
        "bt_prev_frame": bt_prev_frame, "bt_next_frame": bt_next_frame,
        "bt_jump_back_10": bt_jump_back_10, "bt_jump_fwd_10": bt_jump_fwd_10,
        "bt_jump_back_100": bt_jump_back_100, "bt_jump_fwd_100": bt_jump_fwd_100,
        "bt_prev_file": bt_prev_file, "bt_next_file": bt_next_file, "bt_use_face_from_preview": bt_use_face_from_preview,
        "dynamic_face_selection": dynamic_face_selection,
        "face_selection": face_selection, "face_selector_slider": face_selector_slider, "bt_use_selected_face": bt_use_selected_face,
        "autorotate": autorotate, "smoothing": smoothing, "source_random": source_random, "face_distance": face_distance, "blend_ratio": blend_ratio, "enhancer_blend": enhancer_blend, "enhancer": enhancer,
        "bt_start": bt_start, "bt_stop": bt_stop, "bt_open_output": bt_open_output, "bt_use_result_as_source": bt_use_result_as_source,
        "metrics_display": metrics_display, "input_page_info": input_page_info, "target_page_info": target_page_info,
        "bt_input_prev": bt_input_prev, "bt_input_next": bt_input_next, "bt_target_prev": bt_target_prev, "bt_target_next": bt_target_next,
        "bt_clear_source": bt_clear_source, "bt_clear_target": bt_clear_target,
        "bt_src_files_prev": bt_src_files_prev, "bt_src_files_next": bt_src_files_next,
        "bt_dest_files_prev": bt_dest_files_prev, "bt_dest_files_next": bt_dest_files_next,
        "file_indicator": file_indicator, "gender_filter": gender_filter, "size_filter": size_filter,
        "bt_enhancer_preview": bt_enhancer_preview, "preview_result": preview_result
    }
