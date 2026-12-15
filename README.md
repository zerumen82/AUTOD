<div align="center">

# AutoAuto

### Tu espacio local para crear, editar, animar y mejorar imágenes.

**Una interfaz · varios flujos creativos · tus modelos y tus archivos en tu PC**

<br>

![Versión](https://img.shields.io/badge/versi%C3%B3n-v5.1573-2563eb?style=for-the-badge)
![Procesamiento](https://img.shields.io/badge/procesamiento-local-16a34a?style=for-the-badge)
![Plataforma](https://img.shields.io/badge/plataforma-Windows-64748b?style=for-the-badge)

</div>

<br>

> **AutoAuto** reúne herramientas de generación, edición con IA, Face Swap,
> animación y mejora fotográfica. La interfaz se ejecuta en el PC; Android
> puede conectarse a ese servidor por la red local.

## ✨ Un vistazo

| 🚀 Generate | 🎨 Image Editor | 🔁 Face Swap |
|:---:|:---:|:---:|
| Crea imágenes desde texto o una referencia. | Cambia una imagen con instrucciones en lenguaje natural. | Sustituye caras en fotos y vídeos. |
| Estilos, encuadre, iluminación y motores instalados. | Selección visual de regiones y edición focal. | Selección de origen/destino, seguimiento y máscaras. |

| 🎞️ Animate Image | 🪄 Mejorar fotos | 📱 Android |
|:---:|:---:|:---:|
| Convierte una imagen en vídeo con los motores disponibles. | Compara antes/después, aplica presets y procesa lotes. | Usa Editar y Generate desde el teléfono, procesando en el PC. |
| LTX-2, FramePack y Wan, según configuración y recursos. | Presets por imagen o Autopilot individual para cada foto. | Cliente Kotlin conectado a la API local. |

## 🧭 Cómo encaja todo

```mermaid
flowchart TB
    U["Tú"] --> UI["AutoAuto · interfaz de escritorio"]
    AND["App Android"] -->|"Red local · API HTTP"| UI
    UI --> GEN["Generate"]
    UI --> EDIT["Image Editor"]
    UI --> FS["Face Swap"]
    UI --> AN["Animate Image"]
    UI --> EN["Mejorar fotos"]
    GEN --> COMFY["ComfyUI local · puerto 8188"]
    EDIT --> COMFY
    AN --> COMFY
    FS --> MODELS["Modelos locales · GPU/CPU"]
    EN --> MODELS
    COMFY --> MODELS
    MODELS --> OUT["Resultados en tu equipo"]
    FS --> OUT
    EN --> OUT
```

Generate, Image Editor y Animate comparten ComfyUI; Face Swap y Mejorar fotos
usan sus propios pipelines locales. Los modelos y motores disponibles dependen
de lo instalado y de la configuración de cada equipo.

El backend instalado es ComfyUI 0.48.2. Qwen Image 2.1 Turbo está en evaluación:
Auto sigue configurado con LongCat. La [reparación del cliente Qwen](docs/REPARACION_CLIENTE_QWEN_2026-12-14.md)
recoge los contratos corregidos y su verificación. La integración local y el
cierre visual general siguen pendientes; la [revisión global](docs/REVISION_GLOBAL_Y_MOTOR_2026-12-14.md)
conserva el diagnóstico anterior.

## 🪄 Mejorar fotos: manual o Autopilot

Elige fotos y recorre la cola con el comparador **ANTES / DESPUÉS**. Puedes
combinar presets, afinar los controles manuales y exportar el lote.

| Modo | Qué hace |
| --- | --- |
| **Autopilot desactivado** | Mantiene los ajustes y presets que elijas para cada foto. Si no hay intervención manual y los controles siguen en valores por defecto, aplica automáticamente la recomendación de esa foto en vista previa y lote. Cambiar un control o elegir un preset preserva tu selección manual. |
| **Autopilot activado** | Analiza cada imagen por separado y aplica a esa foto el preset del catálogo que mejor encaja con sus mediciones. El resumen del lote indica el preset aplicado a cada archivo. |

Las recetas están en `config/enhance/presets/`; los pesos que usa la recomendación
están en `config/enhance/enhance.json`. La salida se puede configurar para PNG o
JPG. La validación técnica no sustituye la revisión visual de tus propias fotos.

«Restauración extrema» se recomienda cuando la medición encuentra posterización
severa o franjas verticales persistentes. Se puede combinar con otros presets;
la corrección protege bordes verticales medidos.

## 🖥️ Arranque

Este repositorio es el código de la aplicación, no un paquete autónomo de
modelos. Para iniciar AutoAuto necesitas el entorno virtual del proyecto, sus
dependencias, los modelos que quieras usar y, para los flujos que lo requieren,
ComfyUI instalado y configurado.

Con el entorno ya preparado, abre PowerShell en la raíz:

```powershell
& .\venv\Scripts\python.exe run.py
```

La interfaz suele abrirse en `http://127.0.0.1:7861`; ComfyUI usa el puerto
`8188`. La dirección y el acceso desde otros dispositivos dependen de
`config.yaml`. Para conectar Android, inicia AutoAuto en el PC y configura en la
app la URL del servidor accesible desde el teléfono.

> **Importante:** clonar el repositorio no descarga pesos de modelos ni instala
> ComfyUI. Algunos motores necesitan bastante VRAM y otros pueden apoyarse en
> CPU. Revisa las instrucciones específicas de instalación antes de preparar
> un equipo nuevo.

## 🗂️ Mapa del repositorio

```text
ui/                  Interfaz Gradio y eventos de cada pestaña
roop/                Pipelines, clientes de modelos e integración de medios
config/              Ajustes, límites, prompts y recetas de presets
assets/              Iconos y recursos gráficos locales
models/              Modelos locales (no incluidos en Git)
android_app/         Aplicación Android y cliente del servidor
diagnostics/         Probes, reproducciones y herramientas de validación
spec/                Arquitectura, principios, requisitos y pendientes
docs/                Guías e historial del proyecto
```

## 🧩 Componentes principales

- **Generate:** genera desde texto o imagen de referencia; admite motores
  instalados, estilos, LoRAs compatibles y varias muestras.
- **Image Editor:** edita con instrucciones en lenguaje natural. Puede medir y
  seleccionar regiones para enfocar los cambios, y ofrece motores y rutas de
  edición según la configuración.
- **Face Swap:** trabaja con fotos o vídeos, referencias elegidas por el
  usuario, seguimiento de caras y controles de máscara y acabado.
- **Animate Image:** crea vídeo a partir de una imagen con los motores
  disponibles en la instalación.
- **Mejorar fotos:** ofrece catálogo de presets, controles manuales, sugerencia
  por imagen y Autopilot por foto.
- **Android:** ofrece Editar y Generate conectándose al PC; no es una copia
  completa de la interfaz de escritorio.

## 📚 Documentación

| Documento | Contenido |
| --- | --- |
| [Principios y definición de listo](spec/00-PRINCIPIOS.md) | Criterios de calidad, validación y cierre. |
| [Arquitectura](spec/01-ARQUITECTURA.md) | Procesos, módulos y contratos entre componentes. |
| [Requisitos](spec/02-REQUISITOS.md) | Comportamientos acordados y criterios de aceptación. |
| [Pendientes del proyecto](spec/03-PENDIENTES.md) | Deudas, límites y verificaciones abiertas. |
| [Pendientes visuales](docs/PENDIENTES_2026-11-13.md) | Categorías que aún requieren evaluación visual. |
| [App Android](android_app/README_APK.md) | Conexión, contratos y compilación local del APK. |
| [Qwen regional y UI v5.1570](docs/QWEN_REGIONAL_UI_2026-12-14.md) | Qwen en selección/zona medida con exterior protegido, UI en Avanzado y verificación final. |
| [Reparación actual v5.1569](docs/REPARACION_CLIENTE_QWEN_2026-12-14.md) | Contratos Qwen corregidos, pruebas y límites de integración. |
| [Revisión global v5.1568](docs/REVISION_GLOBAL_Y_MOTOR_2026-12-14.md) | Diagnóstico del motor y estado de todas las funciones. |
| [Continuación histórica v5.1557](docs/CONTINUACION_EDITOR_2026-12-13.md) | Cuerpo verificado; distinción automática color/material aún experimental. |
| [Reparaciones v5.1554](docs/REPARACIONES_2026-12-13.md) | Auditoría, pruebas reales y fallos visuales de esa versión. |
| [Bitácora](MEMORY.md) | Decisiones, cambios y resultados de pruebas. |

## ✅ Calidad y estado

**Versión actual: v5.1573.** AutoAuto está en desarrollo activo. Los probes
técnicos comprueban contratos, ejecución y regresiones; no prueban por sí solos
que una edición o mejora sea visualmente correcta. Las funciones de imagen se
consideran validadas visualmente solo después de revisar resultados reales y
registrar la evidencia correspondiente.

El flujo es local-first: no hace falta enviar fotos a un servicio remoto para
usar los pipelines instalados. Si expones el servidor a tu red, limita el acceso
a dispositivos de confianza y configura la red de acuerdo con tu entorno.
