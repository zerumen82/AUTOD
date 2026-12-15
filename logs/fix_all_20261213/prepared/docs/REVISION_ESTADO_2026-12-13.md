# Revisión del código y documentación — 2026-12-13

> Instantánea anterior a las reparaciones autorizadas. Consultar el [estado posterior](REPARACIONES_2026-12-13.md); este informe se conserva como baseline.

Revisión del árbol local v5.1553 solicitada por el usuario. Sin cambios de
código, configuración o procesamiento. Se registra únicamente este informe
y una entrada en MEMORY.md. No se cierran historias.

## Estado comprobado

- Rama `experiment/klein-9b`; HEAD `fd1b81c`, 2026-12-11, v5.1548.
- Versión local v5.1553, coincidente en run.py:456, roop/core.py:97,
  AGENTS.md y spec/00-PRINCIPIOS.md.
- Antes de registrar esta revisión: 17 archivos versionados modificados,
  895 inserciones y 189 eliminaciones respecto a HEAD; 26 archivos nuevos
  sin seguimiento en docs/diagnostics/roop/config/spec.
- Entre los nuevos está `roop/img_editor/object_grounding.py`, importado
  por producción. HEAD y un parche limitado a archivos versionados no
  bastan para reconstruir el estado local. También faltan por incorporar
  probes y `docs/CORRECCION_VERSATILIDAD_2026-12-13.md`.
- `logs/active_server.json` conserva v5.1552/PID 11256. Ese PID no aparece
  al consultar procesos y 127.0.0.1:7861 no acepta conexión. ComfyUI sí
  responde en 8188: GET `/queue` devuelve 0 activos/0 pendientes y GET
  `/system_stats` identifica la RTX 3060 Ti. Es una instantánea; no se
  iniciaron ni detuvieron servicios.

## Defecto funcional reproducido: previsualización FaceSwap

`ui/tabs/faceswap/events.py:1240` y `:1256` usan `get_image_frame` dentro de
`jump_frame` y `on_frame_change`, pero sus imports locales solo traen
`get_video_frame`; tampoco existe un import global que resuelva el nombre.
Con un destino fotográfico ambos callbacks alcanzan un NameError.

Evidencia ejecutada:

```text
ruff check --no-cache --select F821,F811 run.py launcher.py settings.py roop ui --exclude ui/tob
F821 ui/tabs/faceswap/events.py:1240 get_image_frame
F821 ui/tabs/faceswap/events.py:1256 get_image_frame
F811 roop/processors/Mask_Clip2Seg.py:7 np importado dos veces

ISOLATED_CALLBACK jump_frame NameError name 'get_image_frame' is not defined
ISOLATED_CALLBACK on_frame_change NameError name 'get_image_frame' is not defined
```

Se compilaron los cuerpos originales de los callbacks extraídos mediante
AST, con Gradio y utilidades reales y un estado mínimo que señala la foto
existente `testdata/test_person.jpg`. Es reproducción aislada de la rama
fotográfica; no se montó la UI ni se hizo FaceSwap. El archivo es idéntico
a HEAD tras normalizar saltos de línea, y Ruff sobre el contenido obtenido
con `git show HEAD:ui/tabs/faceswap/events.py` reproduce ambos F821.
Defecto previo a los cambios locales, sin corregir en esta revisión.

## Verificaciones nuevas

| Comprobación | Alcance | Resultado |
| --- | --- | --- |
| Sintaxis con ast.parse | 139 archivos: run.py, launcher.py, settings.py, roop/ y ui/, sin ui/tob ni cachés | 0 errores |
| JSON con json.loads | 25 archivos bajo config/ | 0 errores |
| Ruff sin caché, reglas por defecto | run.py, roop/core.py, manager, selected_region_edit, object_grounding | 0 incidencias, exit 0 |
| Ruff sin caché, reglas por defecto | run.py, launcher.py, settings.py, roop/ y ui/, sin ui/tob | 87 incidencias, exit 1 |
| probe_editor_object_grounding_20261213.py | Contratos CPU de medición/protecciones/recursos | 17 tests OK, exit 0 |
| probe_editor_component_split_20261212.py | Componentes | 10/10, exit 0 |
| probe_editor_uncover_cover_20261212.py | Cubierta de ropa medida | 10/10, exit 0 |
| probe_editor_versatility_integrity_20261105.py | Integridad de versatilidad | 23 tests OK, exit 0 |
| git diff --check | Árbol versionado | limpio, exit 0 |
| Enlaces Markdown locales | README.md y android_app/README_APK.md | ninguno roto |

Los cuatro probes se ejecutaron con el Python del venv mediante:

```powershell
& .\venv\Scripts\python.exe -B -u diagnostics/run_editor_contract_cpu.py diagnostics/<probe>.py
```

Entorno: HF_HUB_OFFLINE=1, TRANSFORMERS_OFFLINE=1, CUDA_VISIBLE_DEVICES=-1,
OMP_NUM_THREADS=4, PYTHONDONTWRITEBYTECODE=1 y PYTHONPATH del proyecto.
El arnés bloquea HTTP. Son contratos CPU con dobles de prueba; no acreditan
inferencias generativas reales ni calidad visual.

Lint general: F401=29, F841=17, F541=20, E402=7, E722=9, F811=1, E703=1,
E741=1, F821=2. Archivos con más incidencias: roop/comfy_workflows.py (16),
roop/globals.py (11), roop/processors/Enhance_DMDNet.py (8), roop/analyser.py
(6) y roop/batch_processor.py (5). Los 87 diagnósticos corresponden solo al
alcance indicado. Solo los dos F821 se han contrastado con HEAD para
establecer su antigüedad; no se atribuye origen previo a los otros 85.

## Evidencia anterior y límites

Se leyeron `logs/editor_regressions_20261213.json` (14 probes, exit 0) y
`logs/build_v51553_final_20261213.txt` (PyInstaller, Build complete!). No se
repitió todo ese barrido ni se hizo un build nuevo. `AutoAuto.spec` analiza
launcher.py, que ejecuta `venv/Scripts/python.exe run.py`: el build del
lanzador no empaqueta por sí solo el editor, los modelos ni su entorno.
El informe anterior registra APPROVE técnico acotado; no hay reviewer
independiente nuevo en esta revisión.

Según el informe visual v5.1553, la última entrada de MEMORY y spec/03:

- La eliminación del perro ya tiene soporte completo y protecciones, pero
  el relleno de producción sigue oscuro/borroso. El diagnóstico
  `original_vision` no acredita esa ruta de producción.
- Astronauta: ropa parcial; cuerpo con mancha sobre la boca; pelo gris
  moteado en vez de negro; fondo sin entrega porque la guarda devuelve
  el original; casco retirado con borrón residual. Pose/cámara/añadidos
  tienen cumplimiento con observaciones y artefactos.
- PASS visual del usuario pendiente. Los 23/23 contratos no cierran
  versatilidad ni las categorías visuales.
- FaceSwap mantiene abiertos seguimiento/continuidad del lote completo,
  perfiles/oclusiones, parecido, nitidez y grano. Enhance conserva
  aceptación visual pendiente de Autopilot y extremo. Generate, Animate
  y Android no se probaron de extremo a extremo en esta revisión.

No se inspeccionaron imágenes nuevas ni se lanzaron renders. El estado
visual anterior se comunica como evidencia documentada, sin revalidarlo.

## Desajustes documentales

1. README.md anuncia v5.1497 en líneas 11 y 146; producto y principios
   declaran v5.1553.
2. docs/PENDIENTES_2026-11-13.md abre con v5.1552 y conserva decisiones
   históricas superadas. P3 aún plantea decidir el presupuesto, mientras
   edit.max_passes ya vale 3; el informe v5.1553 documenta también la
   actualización del residual histórico y verificaciones de P6–P11.
   Las advertencias de vigencia ayudan, pero falta consolidar el estado
   actual en el documento que AGENTS señala como referencia de cierre.
3. spec/01-ARQUITECTURA.md:132 presenta kontext.model_file/steps/cfg como
   fuente del Editor y describe apariencia focal con Kontext. La config
   actual fija UI Auto, ruta general LongCat y apariencia automática
   LongCat en config/generation_prompt.json. Otras secciones de la misma
   arquitectura sí describen LongCat Turbo.
4. docs/IMGEDITOR_README.md:3 se presenta como vigente v5.1354 y explica
   FLUX Fill Pipeline; debe distinguirse del flujo actual.
5. MEMORY mezcla orden descendente al principio con entradas posteriores
   al final: v5.1553 estaba en la línea 897 y la primera entrada revisaba
   v5.1552. Leer solo su cabecera omite la implementación posterior y el
   paso de 8 fallos a 23/23 contratos.
6. El README Android coincide con el cliente Kotlin al describir Kontext
   en el contrato legacy. No debe sustituirse su default por Auto/LongCat
   del escritorio sin contrastar esa ruta por separado.
7. D:/super-brain/3-Projects/index.md sigue sin proyectos; no hay ficha
   registrada de AutoAuto en ese índice. No se escribió fuera del repo.

## Decisiones pendientes

Se identifican el arreglo acotado de los dos callbacks, la coherencia
documental, la incorporación de archivos nuevos al preparar una entrega
y la calidad visual abierta. No se decide aquí el orden de trabajo ni se
realizan instalaciones, cambios de motor, rediseños o commits. No se
declara el workspace listo: el lint general falla y faltan verificaciones
visuales y de integración exigidas por el proyecto.
