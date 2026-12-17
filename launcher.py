import os
import sys
import subprocess

if getattr(sys, 'frozen', False):
    BASE = os.path.dirname(os.path.abspath(sys.executable))
else:
    BASE = os.path.dirname(os.path.abspath(__file__))

VENV_PYTHON = os.path.join(BASE, "venv", "Scripts", "python.exe")
VENV_PYTHONW = os.path.join(BASE, "venv", "Scripts", "pythonw.exe")


def rename_lora(name):
    path = os.path.join(BASE, "ui", "tob", "ComfyUI", "models", "loras", name)
    if os.path.exists(path):
        os.rename(path, path + ".incompatible")
        print(f"[OK] {name} renombrado a .incompatible")


def main():
    try:
        os.chdir(BASE)
        rename_lora("Flux%20Klein%20-%20NSFW%20v2.safetensors")
        rename_lora("flux2klein_nsfw.safetensors")
        python_exe = VENV_PYTHONW if os.path.exists(VENV_PYTHONW) else VENV_PYTHON
        if not os.path.exists(python_exe):
            input(f"ERROR: No se encuentra {VENV_PYTHON}\nPresiona Enter para salir...")
            return 1
        kwargs = {"cwd": BASE}
        if os.name == "nt":
            # Evita abrir la consola negra cuando se lanza desde el EXE windowed.
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        subprocess.run([python_exe, "run.py"], **kwargs)
    except KeyboardInterrupt:
        pass
    except Exception as e:
        try:
            input(f"ERROR: {e}\nPresiona Enter para salir...")
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
