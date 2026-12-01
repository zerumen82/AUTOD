from typing import List
import threading

import sys

# v5.1043: Consolas Windows (cp1252) crashean en print con caracteres Unicode
# (→, —, í...). El error se propagaba hasta matar el swap en silencio
# (log real: UnicodeEncodeError 'charmap' en _select_source_face_by_similarity).
# Reconfigure UTF-8 + errors='replace' para que ningún print pueda romper el pipeline.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
del _stream

from settings import Settings

# Configuración global
CFG = Settings('config.yaml')

# Variables para almacenamiento de facesets y caras de destino
INPUT_FACESETS = []  # Lista de facesets de entrada
TARGET_FACES = []    # Lista de caras de destino

source_path = None
target_path = None
output_path = 'output'
target_folder_path = None

frame_processors: List[str] = []
keep_fps = None
keep_frames = None
autorotate_faces = None
vr_mode = None
skip_audio = None
wait_after_extraction = None
many_faces = None
use_batch = None
source_random = False
target_face_index = 0
face_position = None
video_encoder = None
video_quality = None
max_memory = None
execution_providers: List[str] = ["CUDAExecutionProvider", "CPUExecutionProvider"]  # Default to CUDA with CPU fallback
execution_threads = None
headless = None
log_level = "error"
selected_enhancer = 'GFPGAN'
face_swap_mode = None
flip_faces = None
face_rotation_correction = None
face_rotation_angle = None
blend_ratio = 1.0  # 100% source - MÁXIMA SIMILITUD AL ORIGEN
distance_threshold = 0.20  # MÁS ESTRICTO: solo matches muy cercanos al origen

# Thresholds optimizados para MÁXIMA FIDELIDAD
similarity_threshold_selected = 0.2  # ESTRICTO para máxima semejanza al origen
similarity_threshold_auto = 0.15     # ESTRICTO para matching automático
similarity_threshold_fallback = 0.1 # FALLBACK estricto
min_similarity_threshold = 0.20  # MÍNIMO para hacer swap (skip frame si es menor)
default_det_size = True  # Usar tamaño de detector por defecto - más rápido

# Threshold más estricto para MÁXIMA FIDELIDAD al origen
face_match_embedding_threshold = 0.25  # ESTRICTO - solo usar caras muy similares
face_match_bbox_iou_threshold = 0.50   # Muy estricto para mejor coincidencia
show_face_area = False  # Variable para mostrar área de cara en preview
use_enhancer = True  # GFPGAN activo por defecto: calidad + identidad source
blend_mode = 'seamless'  # Mejor integración visual que Poisson
use_color_correction = True  # REACTIVADO para preservar cara origen (source face)
use_color_matching = True  # REACTIVADO para tono de piel del origen

# CONFIGURACIÓN ÓPTIMA PARA MÁXIMO PARECIDO SIN PERDER CALIDAD
# Balance entre parecido al origen y calidad de imagen

# Factor de blending del enhancer (0-1)
# Fracción conservada del swap: 0.70 = 70% identidad source + 30% GFPGAN.
enhancer_blend_factor = 0.70

# Reinyección de detalle del swap crudo (RAW del inswapper antes de GFPGAN).
# Recupera nitidez natural del origen sin drift de identidad.
# 0.0 = sin reinyección (comportamiento anterior), 0.35 = moderado, 1.0 = detalle completo.
raw_detail_strength = 0.35

# Ajuste de brillo (0-1)
# 0.0 = sin sangrado de brillo del target
brightness_strength = 0.0

# Matching de color (0-1)
# 0.0 = sin sangrado de color del target
color_match_strength = 0.0
# GFPGAN preserva mejor la identidad en face swap
# CodeFormer suaviza demasiado perdiendo rasgos faciales
default_enhancer = 'GFPGAN'  # GFPGAN para mejor preservación de identidad

# BATCH PROCESSING - Procesamiento en paralelo para videos
# Número de frames a procesar simultáneamente
# 1 = Procesamiento secuencial (lento)
# 2-4 = Procesamiento en batch (rápido, recomendado para GPU con 4GB+ VRAM)
# 8-16 = Procesamiento masivo (muy rápido, requiere GPU con 8GB+ VRAM)
batch_processing_size = 4  # Default: 4 frames simultáneos (balance velocidad/memoria)
max_batch_threads = 4  # Máximo número de hilos para procesamiento paralelo

# PRESERVACIÓN DE EXPRESIÓN DE BOCA
# Cuando la cara destino tiene la boca abierta (hablando, comiendo, etc.),
# preserva la zona de la boca original en lugar de imponer la boca cerrada del origen
preserve_mouth_expression = True

# MODO CALIDAD MÁXIMA
CONSERVATIVE_MODE = False  # Desactiva protecciones para contenido adulto
face_rotation_correction = True  # Corrige automáticamente la orientación de las caras

# Comportamiento para modos automáticos: si True, incluirá caras desconocidas en 'all_female'/'all_male'
# (útil si el modelo genderage devuelve None con frecuencia y quieres más inclusividad)
include_unknown_in_gender_auto = True  # Cambiado a True para mayor inclusividad

# Threshold de confianza para detección de género en modos automáticos
# Valores entre 0.0 y 1.0. Un valor más bajo permite más caras ambiguas.
# 0.5 = moderado, 0.3 = muy permisivo, 0.7 = muy estricto
gender_confidence_threshold = 0.35  # Más permisivo para mejor detección de género

# NUEVO: Modo de strictness para detección de género en all_female/all_male
# 'permissive' = Acepta más caras (posibles falsos positivos pero no se pierde nadie)
# 'balanced' = Equilibrado (default)
# 'strict' = Solo caras con alta confianza de género
gender_strictness_mode = 'permissive'  # Acepta más caras para evitar falsos negativos

# NUEVO: Umbrales específicos por modo de strictness
# Estos definen la "zona gris" donde el género es incierto
gender_threshold_permissive = (0.30, 0.70)  # Zona gris pequeña: más caras aceptadas
gender_threshold_balanced = (0.40, 0.60)     # Zona gris media
gender_threshold_strict = (0.45, 0.55)       # Zona gris amplia: solo caras muy claras

# Usar una sola fuente para mayor coherencia, especialmente en videos
use_single_source_for_all = True

# Habilitar suavizado temporal para videos (reduce el parpadeo)
temporal_smoothing = True

# Usar MediaPipe como detector principal (más preciso y rápido)
use_mediapipe_detector = True

no_face_action = 0

processing = False


def apply_conservative_defaults():
    """
    Aplica configuración optimizada por defecto para MÁXIMA FIDELIDAD AL ORIGEN + VELOCIDAD
    """
    global blend_ratio, distance_threshold, face_swap_mode, execution_providers
    global CONSERVATIVE_MODE

    # Verificar si CFG está disponible y usar valores del config.yaml
    if CFG is not None:
        try:
            blend_ratio = getattr(CFG, 'face_swap_blend_ratio', 1.0)
            distance_threshold = getattr(CFG, 'face_swap_distance_threshold', 0.20)
            face_swap_mode = getattr(CFG, 'face_swap_mode', 'selected_faces')
            CONSERVATIVE_MODE = getattr(CFG, 'conservative_mode', False)

            if CFG.force_cpu or CFG.provider.lower() == 'cpu':
                execution_providers = ["CPUExecutionProvider"]
            else:
                execution_providers = ["CUDAExecutionProvider", "CPUExecutionProvider"]

            print("[CONFIG] CONFIGURACION DESDE ARCHIVO CARGADA:")
            print(f"   [OK] Blend ratio: {blend_ratio} ({blend_ratio*100:.0f}% cara origen, {(1-blend_ratio)*100:.0f}% cara target)")
            print(f"   [OK] Distance threshold: {distance_threshold} (similitud mínima para match facial)")
            print(f"   [OK] Face swap mode: {face_swap_mode}")
            print(f"   [OK] Execution providers: {execution_providers}")
        except:
            blend_ratio = 1.0
            distance_threshold = 0.20
            face_swap_mode = "selected_faces"
            execution_providers = ["CUDAExecutionProvider", "CPUExecutionProvider"]
            print("[CONFIG] CONFIGURACION OPTIMIZADA POR DEFECTO:")
            print(f"   [OK] Blend ratio: {blend_ratio} ({blend_ratio*100:.0f}% cara origen, {(1-blend_ratio)*100:.0f}% cara target)")
            print(f"   [OK] Distance threshold: {distance_threshold} (similitud mínima para match facial)")
            print(f"   [OK] Face swap mode: {face_swap_mode}")
            print(f"   [OK] Execution providers: {execution_providers}")
    else:
        blend_ratio = 1.0
        distance_threshold = 0.20
        face_swap_mode = "selected_faces"
        execution_providers = ["CUDAExecutionProvider", "CPUExecutionProvider"]

        print("[CONFIG] CONFIGURACION OPTIMIZADA ACTIVADA:")
        print(f"   [OK] Blend ratio: {blend_ratio} ({blend_ratio*100:.0f}% cara origen, {(1-blend_ratio)*100:.0f}% cara target)")
        print(f"   [OK] Distance threshold: {distance_threshold} (similitud mínima para match facial)")
        print(f"   [OK] Face swap mode: {face_swap_mode}")
        print(f"   [OK] Execution providers: {execution_providers}")


def apply_config_from_file():
    """
    Aplica configuración desde config.yaml después de que se haya cargado
    """
    global blend_ratio, distance_threshold, face_swap_mode

    if CFG is not None:
        try:
            blend_ratio = getattr(CFG, 'face_swap_blend_ratio', 1.0)
            distance_threshold = getattr(CFG, 'face_swap_distance_threshold', 0.20)
            face_swap_mode = getattr(CFG, 'face_swap_mode', 'selected_faces')
            
            # Optimización de Hardware (VRAM)
            low_vram = getattr(CFG, 'low_vram', True)
            enable_fp16 = getattr(CFG, 'enable_fp16', True)
            batch_processing_size = getattr(CFG, 'batch_processing_size', 4)
            max_batch_threads = getattr(CFG, 'max_batch_threads', 4)
            cuda_malloc_async = getattr(CFG, 'cuda_malloc_async', True)

            print("CONFIGURACION DESDE config.yaml APLICADA:")
            print(f"   - Blend ratio: {blend_ratio} ({(1-blend_ratio)*100:.0f}% cara original, {blend_ratio*100:.0f}% cara target)")
            print(f"   - Distance threshold: {distance_threshold} (similitud mínima para match facial)")
            print(f"   - Face swap mode: {face_swap_mode} (desde config.yaml)")
        except Exception as e:
            print(f"Error aplicando config.yaml: {e}")

# ============================================================================
# DETECTOR DE CARAS (MediaPipe vs InsightFace)
# ============================================================================
# Si True, usa MediaPipe como detector principal (más moderno/estable)
# Si False, usa InsightFace (original) con MediaPipe como fallback
use_mediapipe_detector = False  # Cambiar a True para usar MediaPipe por defecto

# Face similarity threshold (para matching de caras) - MÁXIMA FIDELIDAD
face_similarity_threshold = 0.2  # Más estricto para mejor matching
use_gender_filter = False

# Aplicar configuración conservadora automáticamente
apply_conservative_defaults()


# Drop nativo (pywebview): rutas completas entregadas por el navegador nativo,
# sin subir File objects por el renderer de WebView2. Una cola por zona de drop
# para que cada pestaña consuma solo lo que se soltó sobre ella.
#
# Problema 2026-11-26 (v5.1456): la ventana pywebview puede ser SECUNDARIA y
# reutilizar un servidor Gradio primario ya vivo (dos procesos distintos). El
# handler del drop corre en el proceso secundario y encolaba en SU memoria; el
# gr.Timer que consume la cola corre en el proceso primario, con otra memoria.
# Las rutas nunca cruzaban y el arrastre no cargaba nada. Solución: cola
# respaldada por ficheros en una carpeta compartida. El productor (secundario)
# escribe un JSON por lote con nombre único; el consumidor (primario) lee y
# borra los pendientes de su zona. Se conserva la cola en memoria para el caso
# de un único proceso (y para los probes que la manipulan directamente).
import json as _json
import os as _os
import time as time
import uuid as _uuid

NATIVE_DROP_LOCK = threading.Lock()
NATIVE_DROP_QUEUES = {
    "enhance": [],
    "faceswap_src": [],
    "faceswap_dest": [],
}


def _native_drop_dir():
    try:
        base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    except Exception:
        base = _os.getcwd()
    return _os.path.join(base, "logs", "native_drop")


def native_drop_push(queue_name, paths):
    """Encola rutas para que las consuma el proceso servidor Gradio.

    Escribe en memoria (mismo proceso) y además un fichero JSON con nombre
    único (cross-proceso). El productor puede ser la ventana secundaria.
    """
    paths = [str(p) for p in (paths or []) if p]
    if not paths:
        return
    with NATIVE_DROP_LOCK:
        NATIVE_DROP_QUEUES.setdefault(queue_name, []).extend(paths)
    try:
        directory = _native_drop_dir()
        _os.makedirs(directory, exist_ok=True)
        fname = f"{queue_name}.{_os.getpid()}.{int(time.time() * 1000)}.{_uuid.uuid4().hex}.json"
        final = _os.path.join(directory, fname)
        tmp = final + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            _json.dump({"queue": queue_name, "paths": paths}, handle)
        _os.replace(tmp, final)
    except Exception as exc:
        print(f"[NATIVE-DROP] no se pudo persistir la cola ({queue_name}): {exc}")


def native_drop_pop(queue_name):
    """Devuelve y vacía las rutas pendientes de una zona (memoria + ficheros)."""
    paths = []
    with NATIVE_DROP_LOCK:
        paths.extend(NATIVE_DROP_QUEUES.get(queue_name, []))
        NATIVE_DROP_QUEUES[queue_name] = []
    try:
        directory = _native_drop_dir()
        if _os.path.isdir(directory):
            prefix = queue_name + "."
            for name in _os.listdir(directory):
                if not name.startswith(prefix) or not name.endswith(".json"):
                    continue
                full = _os.path.join(directory, name)
                try:
                    with open(full, "r", encoding="utf-8") as handle:
                        data = _json.load(handle)
                    paths.extend(str(p) for p in data.get("paths", []) if p)
                except Exception:
                    # Fichero a medio escribir de otro proceso: se deja para el
                    # siguiente tick en vez de perder las rutas.
                    continue
                try:
                    _os.remove(full)
                except Exception:
                    pass
    except Exception as exc:
        print(f"[NATIVE-DROP] no se pudo leer la cola ({queue_name}): {exc}")
    # El mismo proceso escribe el lote en memoria y en JSON. Al consumir ambas
    # copias, cada archivo debe aparecer una sola vez, igual que si el drop
    # viniera de una ventana secundaria y solo se viera el JSON.
    unique = []
    seen = set()
    for path in paths:
        key = _os.path.normcase(_os.path.abspath(path))
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique
