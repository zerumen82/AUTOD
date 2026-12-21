import sys
import os
from pathlib import Path
# Reduce third-party console noise (llama.cpp / ggml / transformers) by default.
# Detailed diagnostics remain available via AUTOAUTO_DEBUG=1.
os.environ.setdefault("LLAMA_LOG_LEVEL", "ERROR")
os.environ.setdefault("GGML_LOG_LEVEL", "ERROR")
os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
import shutil
import time
import ctypes
import traceback
import stat
import tempfile
import threading


def _get_cuda_bin_path():
    """Detect CUDA bin path from PyTorch version or latest installed CUDA."""
    # Try to get CUDA version from PyTorch
    try:
        import torch
        if torch.cuda.is_available():
            cuda_version = torch.version.cuda
            if cuda_version:
                major_minor = ".".join(cuda_version.split(".")[:2])
                cuda_bin = rf"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA\v{major_minor}\bin"
                if os.path.exists(cuda_bin):
                    return cuda_bin, f"PyTorch {torch.__version__} (CUDA {cuda_version})"
    except Exception:
        pass
    # Fallback: find latest installed CUDA
    cuda_base = r"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA"
    if os.path.exists(cuda_base):
        versions = [d for d in os.listdir(cuda_base) if os.path.isdir(os.path.join(cuda_base, d)) and d.startswith('v')]
        versions.sort(key=lambda x: [int(v) for v in x[1:].split('.')], reverse=True)
        if versions:
            latest = os.path.join(cuda_base, versions[0], "bin")
            if os.path.exists(latest):
                return latest, f"CUDA {versions[0]}"
    return None, "CUDA no encontrado"


_cuda_bin, _cuda_source = _get_cuda_bin_path()
if _cuda_bin:
    os.environ["PATH"] = _cuda_bin + ";" + os.environ.get("PATH", "")
    print(f"[INFO] {_cuda_source} bin añadido al PATH: {_cuda_bin}")
else:
    print("[WARNING] No se encontró CUDA en el sistema")


def cleanup_old_temps_async():
    """Limpia los temporales antiguos de C: y del proyecto en un hilo separado."""
    cleaned_count = 0
    
    def _safe_remove_old_items(base_dir, min_age_seconds=6 * 3600, patterns=None):
        """Elimina elementos temporales, opcionalmente filtrando por patrones."""
        local_count = 0
        if not os.path.exists(base_dir):
            return local_count
        now = time.time()
        for item in os.listdir(base_dir):
            item_path = os.path.join(base_dir, item)
            # Si hay patrones, solo borrar los que coincidan
            if patterns and not any(item.startswith(p) for p in patterns):
                continue
            try:
                age = now - os.path.getmtime(item_path)
            except Exception:
                continue
            # Evitar borrar artefactos recientes que la app podría estar sirviendo (solo si no hay patrones)
            if min_age_seconds > 0 and age < min_age_seconds and not patterns:
                continue
            try:
                if os.path.isdir(item_path):
                    shutil.rmtree(item_path, ignore_errors=True)
                else:
                    os.remove(item_path)
                local_count += 1
            except Exception:
                pass # Ignorar errores de archivos en uso
        return local_count
    
    # 1. Limpiar temporales de Gradio en C:\Users\...\AppData\Local\Temp\gradio
    try:
        default_temp = tempfile._get_default_tempdir() if hasattr(tempfile, '_get_default_tempdir') else None
        if default_temp and os.path.exists(default_temp):
            gradio_temp = os.path.join(default_temp, "gradio")
            active_temp = os.path.abspath(tempfile.gettempdir())
            # Si Gradio usa este mismo directorio activo, no tocarlo en runtime.
            if os.path.abspath(gradio_temp) == active_temp:
                print(f"[CLEANUP] Omitiendo temp activo de Gradio: {gradio_temp}")
            elif os.path.exists(gradio_temp):
                print(f"[CLEANUP] Limpiando temporales antiguos de Gradio: {gradio_temp}")
                cleaned_count += _safe_remove_old_items(gradio_temp, min_age_seconds=3600)  # 1 hora
    except Exception as e:
        print(f"[CLEANUP] Error limpiando temporales de Gradio: {e}")
    
    # 2. Limpiar temporales de roop en C:\Users\...\AppData\Local\Temp\rooptmp
    try:
        default_temp = tempfile._get_default_tempdir() if hasattr(tempfile, '_get_default_tempdir') else None
        if default_temp and os.path.exists(default_temp):
            roop_temp = os.path.join(default_temp, "rooptmp")
            if os.path.exists(roop_temp):
                print(f"[CLEANUP] Limpiando temporales de roop: {roop_temp}")
                shutil.rmtree(roop_temp, ignore_errors=True)
                cleaned_count += 1
    except Exception as e:
        print(f"[CLEANUP] Error limpiando temporales de roop: {e}")
    
    # 3. Limpiar temporales del proyecto - usar patrones específicos
    try:
        current_root = os.path.dirname(os.path.abspath(__file__))
        project_temp_path = os.path.join(current_root, ".autodeep_temp")
        if os.path.exists(project_temp_path):
            print(f"[CLEANUP] Limpiando temporales del proyecto: {project_temp_path}")
            # Patrones: solo borrar archivos temporales conocidos, no toda la carpeta
            patterns = ("temp_frame_", "faceset_", "faceswap_", "roop_", "gradio_", "tmp", "fast_")
            cleaned_count += _safe_remove_old_items(project_temp_path, min_age_seconds=0, patterns=patterns)
    except Exception as e:
        print(f"[CLEANUP] Error limpiando temporales del proyecto: {e}")
    
    if cleaned_count > 0:
        print(f"[CLEANUP] OK Limpiados {cleaned_count} elementos temporales")
    else:
        print("[CLEANUP] No se encontraron temporales para limpiar")


# Ejecutar limpieza en un hilo separado para no bloquear el arranque
cleanup_thread = threading.Thread(target=cleanup_old_temps_async, daemon=True)
cleanup_thread.start()


# --- CONFIGURACION DE CARPETAS TEMPORALES ---
# Preferir una carpeta temporal local en la misma unidad que el proyecto para mayor velocidad y portabilidad
project_root = os.path.dirname(os.path.abspath(__file__))
project_temp = os.path.join(project_root, ".autodeep_temp")

try:
    os.makedirs(project_temp, exist_ok=True)
    
    # Inyectar en variables de entorno
    os.environ["TEMP"] = project_temp
    os.environ["TMP"] = project_temp
    os.environ["GRADIO_TEMP_DIR"] = project_temp
    
    # Forzar en el modulo tempfile de Python (Gradio lo usa)
    tempfile.tempdir = project_temp
    tempfile.gettempdir = lambda: project_temp
    
    print(f" (TEMP) Configurado en: {project_temp}")
except Exception as e:
    print(f" (ERROR) Error configurando carpetas temporales: {e}")

# --- PARCHES GLOBALES CONTRA [WinError 32] ---
original_move = shutil.move
original_remove = os.remove

def resilient_move(src, dst, copy_function=shutil.copy2):
    """Parche ultra-insistente para mover archivos en Windows"""
    import gc
    for i in range(50): # 10 segundos de paciencia
        try:
            if i % 5 == 0:
                gc.collect()
            
            if os.path.exists(src):
                try:
                    os.chmod(src, stat.S_IWRITE)
                    os.chmod(src, 0o777)
                except Exception:
                    pass
                
                # Intentar reemplazo rapido si estan en la misma unidad
                if os.path.exists(dst): 
                    try: 
                        os.chmod(dst, stat.S_IWRITE)
                        original_remove(dst)
                    except Exception:
                        pass
                
                try:
                    os.rename(src, dst)
                    return dst
                except Exception:
                    pass
            
            return original_move(src, dst, copy_function)
            
        except (PermissionError, OSError):
            # Si el archivo ya llego al destino, ignoramos el fallo de borrado del origen
            if os.path.exists(dst) and os.path.getsize(dst) > 0:
                return dst
                
            if i == 0:
                print(f"\n (BLOQUEO) Recuperando archivo: {os.path.basename(src)}...")
            if i == 49:
                raise
            time.sleep(0.2)
    return original_move(src, dst, copy_function)

def resilient_remove(path, *args, **kwargs):
    """Parche para os.remove - solo acepta un argumento posicional.
    Hardened contra llamadas internas de HF/sentence-transformers que pueden pasar objetos raros.
    """
    # Defensa contra path inválido (ej: _NormalAccessor u otros internos de pathlib/os)
    if path is None:
        return
    if not isinstance(path, (str, bytes, os.PathLike)):
        try:
            path = str(path)
        except Exception:
            # No es un path válido, delegamos silenciosamente a original (o ignoramos)
            try:
                return original_remove(path, *args, **kwargs)
            except Exception:
                return
    for i in range(20):
        try:
            try:
                os.chmod(path, stat.S_IWRITE)
            except Exception:
                pass
            # os.remove solo acepta el path, ignoramos args/kwargs extra
            return original_remove(path)
        except (PermissionError, OSError):
            if i == 19:
                raise
            time.sleep(0.1)

def resilient_unlink(self, missing_ok=False):
    """Parche para Path.unlink - usa self como path."""
    for i in range(20):
        try:
            try:
                os.chmod(str(self), stat.S_IWRITE)
            except Exception:
                pass
            # Llamar al método original de Path
            return Path._original_unlink(self, missing_ok=missing_ok)
        except (PermissionError, OSError):
            if i == 19:
                raise
            time.sleep(0.1)

# Aplicar a los modulos cargados
shutil.move = resilient_move
os.remove = resilient_remove
if hasattr(os, 'unlink'):
    os.unlink = resilient_remove

# Parchear Path.unlink específicamente
Path._original_unlink = Path.unlink
Path.unlink = resilient_unlink

class _NullStream:
    def write(self, data):
        return len(data)

    def flush(self):
        pass

    def isatty(self):
        return False


class _SessionTee:
    """Duplica un stream (stdout/stderr) a un archivo de sesión de la UI.

    La consola conserva todo lo suyo; el archivo es la única pista cuando
    la consola se cierra antes que el proceso (incidente 2026-10-13: la
    stderr de la sesión no se capturó y el lote murió sin rastro). Si el
    proceso muere por fuera (TerminateProcess / cerrar la consola en
    Windows), atexit no corre y el archivo queda SIN la marca de fin: su
    ausencia diagnostica muerte externa y el PID de la cabecera permite
    correlacionarla con eventos de Windows o con el log del lote activo.
    """

    def __init__(self, stream, log_file, verbose_console=True):
        self._stream = stream if stream is not None else _NullStream()
        self._log_file = log_file
        self._verbose_console = verbose_console

    def write(self, data):
        try:
            self._log_file.write(data)
            self._log_file.flush()
        except Exception:
            pass
        if self._verbose_console:
            try:
                result = self._stream.write(data)
            except Exception:
                result = len(data)
            try:
                self._stream.flush()
            except Exception:
                pass
            return result
        return len(data)

    def flush(self):
        try:
            self._log_file.flush()
        except Exception:
            pass
        try:
            self._stream.flush()
        except Exception:
            pass

    def __getattr__(self, name):
        return getattr(self._stream, name)


def _open_ui_session_log():
    """Abre logs/ui_start_<ts>.log y voltea stdout+stderr ahí.

    Mantiene solo los últimos 10 archivos de sesión (misma política que
    logs/process_*.log). Devuelve None si el log no pudo abrirse: la UI
    nunca debe caer por esta salvaguarda.
    """
    import atexit
    try:
        log_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
        os.makedirs(log_dir, exist_ok=True)
        log_path = os.path.join(log_dir, f"ui_start_{time.strftime('%Y%m%d_%H%M%S')}.log")
        log_file = open(log_path, "w", encoding="utf-8", errors="replace")
        log_file.write(f"=== AUTO-AUTO UI — sesión {time.strftime('%Y-%m-%d %H:%M:%S')} ===\n")
        log_file.write(f"PID: {os.getpid()}\n")
        log_file.write(f"CommandLine: {sys.argv}\n")
        log_file.write(f"CWD: {os.getcwd()}\n\n")
        log_file.flush()
        # Ruta accesible para la pestaña "Consola" de la UI (lectura de cola).
        os.environ["AUTOAUTO_UI_LOG_PATH"] = log_path
        try:
            import roop.globals as _rg
            setattr(_rg, "ui_session_log_path", log_path)
        except Exception:
            pass
        sys.stdout = _SessionTee(sys.stdout, log_file, verbose_console=True)
        sys.stderr = _SessionTee(sys.stderr, log_file, verbose_console=True)

        def _close_ui_session_log():
            try:
                log_file.write(f"\n=== UI EXIT (PID {os.getpid()}) ===\n")
                log_file.close()
            except Exception:
                pass

        atexit.register(_close_ui_session_log)
        # Limpieza: conservar solo los últimos 10 ui_start_*.log
        try:
            logs = sorted(
                (os.path.join(log_dir, f) for f in os.listdir(log_dir)
                 if f.startswith("ui_start_") and f.endswith(".log")),
                key=os.path.getmtime,
            )
            while len(logs) > 10:
                os.remove(logs.pop(0))
        except Exception:
            pass
        print(f"[INFO] Sesión de UI volcada a: {log_path} (PID {os.getpid()})")
        return log_path
    except Exception as e:
        try:
            print(f"[WARNING] No se pudo abrir el log de sesión de la UI: {e}")
        except Exception:
            pass
        return None


def setup_runtime():
    print("\n[STEP 1] Preparando entorno NVIDIA/CUDA...")
    
    # Configurar PyTorch para evitar fragmentación de memoria - solo para el proceso principal
    # NO establecer PYTORCH_CUDA_ALLOC_CONF aqui porque ComfyUI usa su propio entorno
    # os.environ["PYTORCH_CUDA_ALLOC_CONF"] = "max_split_size_mb:512"
    
    base_dir = os.getcwd()
    # Forzar uso de venv que es donde está torch instalado
    scripts_dir = os.path.join(base_dir, "venv", "Scripts")
    torch_lib = os.path.join(base_dir, "venv", "Lib", "site-packages", "torch", "lib")
    cuda_bin = _get_cuda_bin_path()[0] or r"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA\v12.4\bin"
    
    # Asegurar DLLs
    target_zlib = os.path.join(scripts_dir, "zlibwapi.dll")
    if not os.path.exists(target_zlib):
        src_zlib = os.path.join(torch_lib, "zlibwapi.dll")
        if os.path.exists(src_zlib):
            try:
                shutil.copy2(src_zlib, target_zlib)
            except Exception:
                pass

    # Rutas para cargador de DLLs
    if hasattr(os, 'add_dll_directory'):
        for p in [cuda_bin, scripts_dir, torch_lib]:
            if os.path.exists(p):
                try:
                    os.add_dll_directory(p)
                except Exception:
                    pass
    
    # Añadir directorio de llama_cpp para que el verificador de instrucciones
    # pueda cargar ggml.dll y sus dependencias (ggml-cuda.dll necesita CUDA runtime)
    llama_cpp_lib = os.path.join(base_dir, "venv", "Lib", "site-packages", "llama_cpp", "lib")
    if os.path.exists(llama_cpp_lib):
        if hasattr(os, 'add_dll_directory'):
            try:
                os.add_dll_directory(llama_cpp_lib)
            except Exception:
                pass
        os.environ["PATH"] = llama_cpp_lib + os.pathsep + os.environ.get("PATH", "")
        # Precargar runtime de CUDA para que ggml-cuda.dll encuentre sus dependencias
        for _cuda_runtime_dll in ("cudart64_12.dll", "cublas64_12.dll", "cublasLt64_12.dll"):
            _cuda_runtime_path = os.path.join(cuda_bin, _cuda_runtime_dll)
            if os.path.exists(_cuda_runtime_path):
                try:
                    ctypes.WinDLL(_cuda_runtime_path)
                except Exception:
                    pass
    
    if cuda_bin and os.path.exists(cuda_bin):
        os.environ["PATH"] = cuda_bin + os.pathsep + os.environ["PATH"]

    # Precarga de cuDNN - Usar la versión que PyTorch instala
    if os.path.exists(torch_lib):
        os.add_dll_directory(torch_lib)
        os.environ["PATH"] = torch_lib + os.pathsep + os.environ["PATH"]
        dlls = ["cudnn64_9.dll", "cudnn_adv64_9.dll", "cudnn_cnn64_9.dll", "cudnn_ops64_9.dll"]
        for dll in dlls:
            dll_path = os.path.join(torch_lib, dll)
            if os.path.exists(dll_path):
                try:
                    ctypes.WinDLL(dll_path)
                    print(f"CuDNN DLL cargada (PyTorch): {dll}")
                except Exception as e:
                    print(f"Error cargando {dll}: {e}")

def set_console_icon():
    """Icono de AutoAuto en la ventana de consola (título y barra de tareas).

    La consola de Python muestra el icono de python.exe por defecto; con
    WM_SETICON sobre la ventana de consola se comparte el icono del
    proyecto (assets/icon.ico), el mismo que usa la ventana pywebview.
    """
    try:
        kernel32 = ctypes.windll.kernel32
        user32 = ctypes.windll.user32
        kernel32.GetConsoleWindow.restype = ctypes.c_void_p
        hwnd = kernel32.GetConsoleWindow()
        if not hwnd:
            return False
        icon_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "assets", "icon.ico",
        )
        if not os.path.exists(icon_path):
            return False
        user32.LoadImageW.restype = ctypes.c_void_p
        hicon = user32.LoadImageW(None, icon_path, 1, 0, 0, 0x10)  # IMAGE_ICON, LR_LOADFROMFILE
        if not hicon:
            return False
        WM_SETICON = 0x0080
        user32.SendMessageW(hwnd, WM_SETICON, 1, hicon)  # ICON_BIG (título)
        user32.SendMessageW(hwnd, WM_SETICON, 0, hicon)  # ICON_SMALL (barra de tareas)
        return True
    except Exception:
        return False


def main():
    """Punto de entrada compartido: `python run.py` y launcher del exe."""
    _open_ui_session_log()
    print("\n" + "="*70)
    print("  AutoAuto v5.1622 (2026-12-21)")
    print("="*70 + "\n")
    if set_console_icon():
        print("[INFO] Icono de AutoAuto aplicado a la ventana de consola")
    setup_runtime()
    
    # Preparar rutas de Python
    root_dir = os.getcwd()
    if root_dir not in sys.path:
        sys.path.insert(0, root_dir)
    
    def _diagnostics_background():
        # Diagnóstico en segundo plano para no retrasar la apertura de la UI.
        print("\n[STEP 2] Cargando motores de Inteligencia Artificial (background)...")
        try:
            import importlib
            import onnxruntime
            importlib.reload(onnxruntime)
            providers = onnxruntime.get_available_providers()
            has_cuda = 'CUDAExecutionProvider' in providers
            has_tensorrt = 'TensorrtExecutionProvider' in providers
            provider_status = 'TensorRT+CUDA+CPU' if has_tensorrt else ('CUDA+CPU' if has_cuda else 'CPU only')
            print(f"  - ONNX Runtime: {provider_status} ({providers})")
        except Exception as e:
            print(f"  - [WARNING] Error verificando ONNX Runtime: {e}")
        try:
            import torch
            print(f"  - PyTorch version: {torch.__version__}")
            cuda_ok = torch.cuda.is_available()
            print(f"  - PyTorch CUDA: {'OK' if cuda_ok else 'FALLO'}")
            if cuda_ok:
                print(f"  - GPU: {torch.cuda.get_device_name(0)} ({torch.cuda.get_device_properties(0).total_memory / 1024**3:.1f} GB)")
        except Exception as e:
            print(f"  - PyTorch: NO DISPONIBLE ({e})")

    threading.Thread(target=_diagnostics_background, daemon=True, name="StartupDiagnostics").start()

    print("\n[STEP 3] Lanzando interfaz Gradio...")
    try:
        # Importamos roop.core al final para que vea todos los parches anteriores
        import roop.core
        reused_server = roop.core.run()
        if reused_server:
            print("[EXIT] Ventana secundaria cerrada; servidor principal conservado")
            sys.exit(0)
    except Exception:
        print("\n" + "!"*60)
        print(" [ERROR CRITICO EN EL MOTOR]")
        print("!"*60)
        traceback.print_exc()

    print("\n[EXIT] AutoAuto finalizado.")
    # Salida dura: evita procesos huérfanos si algún hilo no-daemon queda vivo.
    os._exit(0)


if __name__ == "__main__":
    main()


