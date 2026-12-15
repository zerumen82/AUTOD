[CONFIG] CONFIGURACION DESDE ARCHIVO CARGADA:
   [OK] Blend ratio: 1.0 (100% cara origen, 0% cara target)
   [OK] Distance threshold: 0.2 (similitud mínima para match facial)
   [OK] Face swap mode: selected_faces
   [OK] Execution providers: ['CUDAExecutionProvider', 'CPUExecutionProvider']
[ImgEditor] Composición de fondo no aplicada: measured ORT failure
.[ImgEditor] Armonización de tono Lab shift=[18.0, 4.0, 5.0]
[ImgEditor] Armonización de fondo Lab shift=[56.0, -8.0, -8.0]
[ImgEditor] Armonización de tono Lab shift=[18.0, 4.0, 5.0]
[ImgEditor] Tono entregado: L=168.0 (referencia L=186.0, residual=+18.0)
[ImgEditor] Armonización iterativa de tono (pasada 1): shift=[18.0, 4.0, 5.0] residual L=+18.0
.[ImgEditor] Composición de fondo no aplicada: measured LaMa failure
.[ImgEditor] Composición de sujeto medido: 1600 px de figura; 4800 px de fondo desde la foto
..[ComfyLauncher] Usando venv de ComfyUI (RECOMENDADO): D:\PROJECTS\AUTOAUTO\ui\tob\ComfyUI\venv\Scripts\python.exe
[NLP] Usando analizador local ligero (conceptos, sin hardcode de usuario).
[NLP] Usando analizador local ligero (conceptos, sin hardcode de usuario).
[ImgEditor] Sufijo de desnudez local: el área medida debe mostrar piel descubierta
[NLP] Usando analizador local ligero (conceptos, sin hardcode de usuario).
[ImgEditor] Objetivo «stockings»: medido a foto completa (9801 px); la zona es el objeto medido
[ImgEditor] Objetivo local «stockings» medido en la persona: 9801 px (11.9 % de ella)
[ImgEditor] Sin selección: «stockings» localizado y medido en la foto → zona local del objetivo (parte baja de la persona)
[NLP] Usando analizador local ligero (conceptos, sin hardcode de usuario).
[NLP] Usando analizador local ligero (conceptos, sin hardcode de usuario).
[NLP] Usando analizador local ligero (conceptos, sin hardcode de usuario).
[ImgEditor] Sin selección: «The woman» localizada (82181 px) → zona medida de «stockings» (9801 px)
[ImgEditor] Sufijo de desnudez local: el área medida debe mostrar piel descubierta
[ImgEditor] Kontext Prompt: Instruction: The woman must go without stockings. Keep the same room, objects, lighting and the exact same framing, composition and camera. The face of the edited person may change. Apply the requested change as completely, strongly and obviously as possible. The measured area shows bare skin with nothing covering it. No garment or covering of any kind may remain there. The requested change must be clearly visible in the result; do not preserve the previous state of what was asked to change. Leave every other person in the photo exactly as they are.
[ImgEditor] Prompt local del objetivo: Remove the stockings completely; nothing of it may remain. Naturally reconstruct the area it occupied: the measured area shows bare skin with nothing covering it, and no translucent, faded or darkened remnant of it. The bare skin of the legs and feet is visible, with nothing covering them. The requested change must be clearly visible in the result; do not preserve the previous state of what was asked to change. Leave every other person in the photo exactly as they are.
[ImgEditor] Sin selección: cambio corporal medido → motor con visión (LongCat), zona=zona medida de «stockings», cuerpo=True, dirección=uncover, motor del desplegable=longcat (el resto de la foto se conserva)
[ImgEditor] Objetivo local confirmado: contexto ampliado y referencia original
[ImgEditor] Sin selección: motor con visión (LongCat) pasos=8, denoise=1.00, guidance=1.0
..[ImgEditor] Objetivo 'unlisted target': correspondencia local confirmada 4800 -> 4800 px
..[ImgEditor] Composición de sujeto medido: 1600 px de figura; 4800 px de fondo desde la foto
.[ImgEditor] Objetivo residual tras ruta descrita (aceptación): se reintenta con la ruta directa
..[ImgEditor] Política local inválida; máscara original conservada: invalid local_target_refinement.min_seed_retention
[ImgEditor] Política local inválida; máscara original conservada: invalid local_target_refinement.generation_context_fraction
[ImgEditor] Política local inválida; máscara original conservada: invalid local_target_refinement.write_margin_fraction
[ImgEditor] Política local inválida; máscara original conservada: invalid local target policy
[ImgEditor] Política local inválida; máscara original conservada: invalid local target policy
.[ImgEditor] Medición local no disponible: measured failure
..[ImgEditor] Objetivo 'unlisted target': correspondencia local confirmada 4000 -> 4000 px
.[ImgEditor] Composición de sujeto medido: 1600 px de figura; 4800 px de fondo desde la foto
...[ImgEditor] Medición local ambigua: se conserva el objetivo original
.[ImgEditor] Objetivo 'unlisted target': correspondencia local confirmada 4800 -> 2000 px
.[ImgEditor] Medición local ambigua: se conserva el objetivo original
..[ImgEditor] Sin selección: motor con visión en el recorte de la zona medida (116, 136) → (656, 768), denoise=1.00
[ImgEditor] Borde del cuerpo armonizado con la foto
[ImgEditor] Piel en la zona (objetivo): parche 0% → 0%; entregada 0%
[ImgEditor] Verificación del objetivo: «unlisted target» reducido a 0 px (0 % de lo medido antes)
..[ImgEditor] Componentes pequeños: se conserva el contexto conjunto
..[ImgEditor] Objetivo 'unlisted target': correspondencia local confirmada 4800 -> 3000 px
.[ImgEditor] Medición local ambigua: se conserva el objetivo original
.[ImgEditor] Medición local ambigua: se conserva el objetivo original
.
----------------------------------------------------------------------
Ran 30 tests in 1.344s

OK
