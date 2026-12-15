# Reparaciones y estado medido — v5.1554 (2026-12-13)

La reparación autorizada recupera los callbacks, deja el lint principal limpio,
actualiza los contratos/documentación y mejora varias salidas reales del editor.
**No está todo resuelto:** cuerpo mantiene costuras visibles, ropa conserva bordes
naranja y falta PASS visual del usuario en la matriz de nueve categorías.
La revisión inicial es histórica; este informe recoge el estado posterior.

## Código y configuración

- FaceSwap: import de los capturadores de foto/vídeo en los callbacks; ejecución
  real con fotografía, AVI MJPG decodificado y estado vacío.
- Lint: 87 diagnósticos iniciales a cero en run.py, launcher.py, settings.py,
  roop y ui, excluyendo ui/tob. Conservados exports Face/Frame y los imports
  roop.globals con efectos de inicialización. No se suprimen interrupciones.
- Registro del servidor: comprueba /config y título/versiones de la aplicación;
  admite servidores AutoAuto anteriores que siguen activos. Solo solicita HTTP(S)
  local sin credenciales; descarta JSON inválido, servicio ajeno o puerto muerto.
- Recoloración: evita una segunda expansión que ensanchaba pelo del 3,7 % al
  32,5 % de la foto. Usa conceptos gramaticales completos y mínimo configurable.
  Transfiere crominancia y, si el desplazamiento medido lo exige, luminosidad
  de baja frecuencia; trabajo acotado y aplicación por teselas.
- Eliminación: el motor ya seleccionado recibe la foto original, soporte completo
  medido y protecciones de oclusiones. LaMa sigue seleccionable por configuración.
  Recetas de superficies/fondo/eliminación en edit.measured_sampling.
- Cuerpo: distingue sujeto completo de partes, conserva la semilla al unir las
  siluetas anterior/posterior, protege caras vecinas en los cuatro llamadores y
  limita crecimiento/cobertura. Se conserva la máscara de ruido en uncover.
  Las guardas técnicas no garantizan una composición visual sin costuras.
- Fondo: restaura las personas medidas incluso si el motor devuelve tamaño doble.
- Segmentación de persona: una inferencia con los mismos conceptos sustituye cinco
  inferencias deterministas repetidas. Configuración en segmenter.person_mask.
  A/B neuronal real: máscara idéntica, 17,266 s frente a 2,797 s en esa muestra;
  incluye calentamiento/caché, no es una predicción de latencia universal.
- ComfyUI compartido: reserva configurable en comfy_runtime.reserve_vram_gb=2.0
  (config/model_configs.json). Valida finitud/rango; cero desactiva el argumento.
  El cliente y la ubicación del codificador permanecen como en el baseline.

## Reserva de 2 GB: prueba autorizada y resultado

El usuario autorizó probarla y conservarla solo si mejoraba las mediciones.
Se reinició ComfyUI con cola vacía y UI de escritorio cerrada, conservando los
argumentos previos y añadiendo --reserve-vram 2.0. No se interrumpió trabajo ajeno.

Antes, quitar el casco no superaba el codificador tras más de 570 s y se detuvo
solo ese trabajo diagnóstico. Con la reserva terminó el mismo caso: 425 s de
edición declarada, 478,74 s total; codificador 176 s y muestreo 190 s, incluyendo
cargas. El perro posterior terminó: 87 s declarados, 161,36 s total; servidor
58,942 s, codificador 5 s y muestreo 51 s. Se conserva la reserva porque permitió
completar el caso atascado y continuar. Es una comparación observacional con
estados fríos/calientes distintos: no demuestra causalidad aislada ni mejora
universal en Editor, Generate o Animate. Latencia fría sigue abierta (P3).

La prueba de codificador en CPU se rechazó al llegar al 97,5 % de RAM y se
revirtió íntegramente. La primera tanda con CUDA oculta se descartó porque
entraba en una ruta distinta. Solo se cancelaron trabajos propios tras revisar
la cola. Detalles de ejecución en logs/fix_all_20261213/.

## Imágenes reales revisadas por el agente

Los tiempos totales incluyen análisis y preparación. «OK» en una nota del motor
significa que devolvió imagen; no es aceptación visual. Todas requieren PASS
del usuario; ninguna categoría queda cerrada.

| Caso | Salida conservada | Resultado observado |
| --- | --- | --- |
| Pelo negro | [features.png](../diagnostics/out/editor_repairs_20261213/attempt2/features.png) | Negro en esta muestra, 9.449 píxeles cambiados; cara conservada. 244,98 s. |
| Bosque | [background.png](../diagnostics/out/editor_repairs_20261213/final_geometry/background.png) | Un astronauta, sin duplicado; 147.316 píxeles cambiados, 91,62 s. ROIs de cara y centro del traje: cero diferencias. |
| Ropa azul | [clothing.png](../diagnostics/out/editor_repairs_20261213/final_geometry/clothing.png) | Parcial: siguen tiras naranja y bordes. 85.097 píxeles, 298,33 s. |
| Cuerpo más alto, código final | [body.png](../diagnostics/out/editor_repairs_20261213/final_body_seed_retained/body.png) | FAIL del agente: cabeza conservada, costuras/cortes en bandera y casco. 158.932 píxeles, 125,50 s. No acredita altura correcta. |
| Quitar casco | [remove.png](../diagnostics/out/editor_repairs_20261213/reserve2_removal/remove.png) | Casco ausente y traje reconstruido; desaparece el borrón oscuro anterior. 30.158 píxeles, 478,74 s. |
| Quitar perro | [dog.png](../diagnostics/out/editor_repairs_20261213/reserve2_removal/dog.png) | Animal entero ausente, sofá reconstruido; 44.100 píxeles, 161,36 s. Cara de mujer: cero diferencias en ROI. Mano vecina: 129/3.800 píxeles distintos, máximo 117; no se afirma identidad exacta de la mano. |

Pose, cámara, añadir objetos y añadir personas conservan la evidencia y límites
de [v5.1553](CORRECCION_VERSATILIDAD_2026-12-13.md); no se renderizaron de nuevo
con la reserva. Tampoco se validaron vídeos FaceSwap completos, perfiles,
oclusiones o bancos grandes. Una foto no acredita versatilidad general.

## Verificación técnica ejecutada

Rutas relativas siguientes bajo logs/fix_all_20261213/ salvo indicación.

| Comprobación | Resultado y evidencia |
| --- | --- |
| Ruff de producción | PASS, 87 → 0; ui/tob excluido. |
| Sintaxis/configuración | 139 Python y 25 JSON, sin errores: verification_final.json. Incluye ROIs medidos de perro y fondo. |
| Regresiones | 17 probes con exit 0: regressions_final.json y contracts_final/. Barrido previo a las dos últimas correcciones, cubiertas además por pruebas focales. |
| Correcciones finales | 13 pruebas: measured_repairs_final13.txt. Compuesto/medias después de optimizar segmentación: compound_final_single_person.txt. |
| Configuración VRAM | 3 pruebas: memory_config_final.txt. Reserva real y temporización en comfy_reserve2_start.txt y real_reserve2_removal.txt. |
| Persona, A/B real | Máscaras idénticas: person_mask_real_ab.json. |
| FaceSwap | Callbacks originales, foto y vídeo reales: contracts_final/probe_faceswap_preview_callbacks_20261213.py.txt. Alcance: preview, sin render facial completo nuevo. |
| Servidor activo | Casos HTTP locales reales y URL remota rechazada: active_server_final.txt. |
| Generate | Adherencia: 110 OK / 0 FAIL, generate_adherence.txt. No acredita render nuevo con cada motor. |
| Enhance | 16 recetas, apilado y ejecución CPU sobre foto: enhance_audit.txt. Sin PASS visual global nuevo. |
| Animate | Concatenación real: 193 frames, 7,72 s, audio decodificable: animate_audit.txt. Repite fixture; no es continuación LTX nueva. |
| UI y Android/API | UI servida por HTTP; 189 dependencias, 175 endpoints, /generate_engines real con 13 motores. Firmas Generate 10, edit_options 9, edit 8 argumentos: ui_http_report.json y ui_http_final.txt. No prueba interacción gráfica ni ejecución APK. |
| Build | PyInstaller limpio PASS: build_v51554_final.txt, dist/AutoAuto.exe. Es launcher; fuentes, entorno y modelos externos siguen necesarios. |
| Reviewer | APPROVE técnico tras corregir exports/efectos, copia writable, semilla, límites, vecinos y cuatro llamadores. Reserva condicionada a la medición autorizada, registrada arriba. Dos blancos finales corregidos; Ruff y diff --check verdes. No es aprobación visual. |

## Entrega y trabajo abierto

Versión v5.1554 sincronizada en banner, título, principios, AGENTS, README y
MEMORY. Histórico conservado y separado del estado vigente. Baseline exacto en
before/ y baseline_manifest.json. Archivos nuevos necesarios incorporados al
índice Git para no perder módulos y diagnósticos; delivery_manifest.json guarda
sus hashes. No se creó commit ni se instalaron paquetes, modelos o skills.

Sigue abierto el criterio completo aprobado: PASS visual de las nueve categorías,
corregir costuras de cuerpo y restos de ropa, medir diversidad de fotos/latencia
fría, y validar lotes FaceSwap representativos. El detalle de pendientes sigue en
[spec/03](../spec/03-PENDIENTES.md) y la [matriz vigente](PENDIENTES_2026-11-13.md).
