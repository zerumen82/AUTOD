# Image Editor v5.1553 — corrección general y evidencia

Trabajo autorizado por el usuario el 13/12: solucionar el editor y los
pendientes de versatilidad, sin hardcoding de especies, prendas o sujetos.
Este registro se completa con las pruebas en curso; no acredita cierre visual.

## Cambios implementados

- Extracción gramatical de complementos: artículos contraídos y flexiones
  verbales de la traducción, sin catálogo de objetos.
- Medición del mismo objetivo a varias escalas locales. Solo se incorporan
  componentes unidos a la evidencia original; límites en configuración.
- Una cara que solo roza una región ya no descarta otras partes del objetivo.
  Un objeto sin cara humana conserva sus componentes medidos.
- Protección semántica y de borde de personas que ocluyen el objetivo,
  aplicada después del margen de eliminación, por cláusula en compuestos y
  en la ruta legacy. Una persona solicitada puede eliminarse; su cara no
  desprotege a un vecino que la toque fuera del soporte del objetivo.
- Márgenes de eliminación en configuración, sin constantes nuevas dispersas.
- Los compuestos parciales de la política v5.1515 marcan incumplimiento y
  no añaden aprobación visual. El cambio de píxeles se describe como tal.
- Una cara adicional no prueba que exista el objeto pedido. Una edición
  local sin zona medible no devuelve un éxito vacío. Objetivos añadidos se
  verifican primero con su traducción inglesa.
- El mínimo de región usa `segmenter.min_coverage` (0,5 %), en vez del
  antiguo 4 % que rechazaba una máscara real de pelo del 3,7 %.
- Verificación facial tardía con `get_face_analyser_cpu`, conforme a su
  contrato previo. Las llamadas Comfy del manager liberan recursos GPU
  locales inmediatamente antes de generar, también en reintentos; HART
  mantiene su ejecución local.

No se han instalado paquetes ni modelos. SAM2 ya instalado se ha evaluado
en diagnóstico, pero no se ha integrado una política de selección sin prueba.

## Evidencia del perro

Fuente real: `img_editor/edit_1797112390.png`. La salida antigua
`img_editor/edit_1797116025.png` solo cambiaba 15.547 px, bbox
`[255,615,387,776)`; permanecían cuerpo y patas.

CLIPSeg a foto completa concentra el objetivo en la cabeza, tanto ES como EN.
Cambiar el idioma no basta. La medición local recupera el resto del animal.

Ensayos conservados en `diagnostics/out/removal_20261213/`:

- `multiscale_edit`: elimina el animal pero daña dedos ajenos; rechazado.
- `protected`, `refined_protection`, `final_grounding`: mejoran la conservación
  de la mano y eliminan el animal; queda reconstrucción oscura/borrosa. No PASS
  de naturalidad.
- `reconstruction/raw.png`: refino a 0,60 reproduce blur; el intento falló
  después al invocar un nombre de compositor inexistente en el diagnóstico.
  La imagen raw es real; no se repitió la inferencia para corregir ese nombre.
- `reconstruction_strong`: mejora el patrón del sofá, pero inventa un brazo
  y una mano; rechazado, no integrado.
- `original_vision`: ensayo con foto original y soporte completo,
  inspeccionado después (foto completa y recorte ampliado): el perro
  desaparece entero, la mano del vecino queda intacta y el patrón del
  sofá se reconstruye sin costuras visibles. Es un diagnóstico con el
  soporte ya completo, no la salida de producción: en producción los
  ensayos `protected`/`refined_protection`/`final_grounding` eliminan
  el animal pero dejan reconstrucción oscura/borrosa (sin PASS de
  naturalidad). La calidad del relleno en producción sigue abierta.

La revisión independiente identificó los daños de la mano y la exención de
personas conectadas; ambos originaron correcciones y controles específicos.
APPROVE técnico acotado de medición/protecciones/verificación y del helper de
liberación, con 16/16 controles ejecutados independientemente. Ese veredicto
no aprueba los rellenos ni certifica versatilidad universal.

## Contratos y matriz real

- `logs/versatility_checked_final_20261213.txt`: 23/23, después de actualizar
  seis expectativas incompatibles con la política parcial v5.1515 y aislar
  difusión frente a LaMa/margen en dos contratos de pegado. El núcleo conserva
  cambios sutiles; se comprueba exterior idéntico y transición de borde.
- `probe_editor_object_grounding_20261213.py`: controles de crecimiento,
  vecinos, oclusiones, compuestos, legacy, verificación y recursos.
- `logs/editor_regressions_20261213.json`: resultados por probe del barrido.
  Cada salida completa vive en `logs/regression_20261213_*.txt`.
- El fixture antiguo de Cámara usaba `make it pretty`, que mide apariencia
  desde v5.1509. El fixture neutro se cambia a `Apply the selected edit` y se
  añade control explícito de que apariencia sigue ganando a Cámara: 5/5.
- Un probe antiguo «Solo acabado» podía alcanzar generación real pese a
  describirse como CPU. Se aisló con bloqueos explícitos de HTTP y generación.
  Solo se canceló su render sintético propio tras identificar su prompt en
  la cola; ninguna petición ajena fue interrumpida.
- La matriz inicial ejecutó pose, ropa, cuerpo y rasgos. Pelo quedó sin editar
  por el suelo 4 %, corregido después. Ropa cambió parcialmente de color pero
  conserva bordes originales. Son límites reales, no PASS general.
- En el segundo intento de fondo, el proceso antiguo recargó el analizador
  CUDA y pasó más de 300 s en el codificador. Se inspeccionó cola sin trabajos
  ajenos, se detuvo solo ese diagnóstico y se relanzan categorías restantes
  con el código nuevo. Evidencia original en
  `logs/editor_categories_old_process_20261213.txt`; no acredita la corrección
  de recursos. La nueva corrida usa `logs/editor_categories_remaining_20261213.txt`.
- Categorías restantes con el código nuevo (inspección visual del agente;
  el PASS del usuario sigue pendiente en todas):
  - `features` (pelo al suelo `min_coverage`): genera y conserva el resto,
    pero el pelo sale gris moteado con restos rubios, no negro. PARCIAL.
  - `background` (bosque): no aplicado. El segundo intento añadió una
    persona y la guarda conservó la foto original (0 px cambiados,
    verificado por comparación exacta). Abstenerse es honesto, pero la
    categoría no entrega.
  - `camera` (ángulo alto): cumple, encuadre cenital con identidad
    conservada; artefacto de guante morado en la mano baja.
  - `add` (bandera): bandera visible junto al astronauta, pegada al
    casco en vez de «al lado». Cumple con observación.
  - `remove` (casco negro): LaMa elimina el casco pero deja un borrón
    oscuro semitransparente residual. FAIL parcial de reconstrucción.
  - `people` (otro astronauta): segundo astronauta junto al primero,
    con reencuadre y el mismo artefacto de guante morado.
  Salidas en `diagnostics/out/editor_categories_20261213/rerun_*/` y
  logs `editor_categories_remaining2/3_20261213.txt`. La matriz inicial
  conserva además `body` FAIL (mancha negra sobre la boca) y `clothing`
  parcial (bordes naranja), sin cambios en esta corrida.
- Correcciones de fixtures/expectativas de probes (sin tocar producto):
  `probe_editor_remove_skip_focal` devuelve ahora la receta LongCat real
  de `config/model_configs.json` (con `steps`/`cfg`); sin ella el probe
  moría con `KeyError: 'steps'`. En `probe_editor_compound_fast_dispatch`
  se midieron en HEAD (v5.1548) y en el árbol actual los mismos valores
  (fracción local/cuerpo 0,6215; pasada nativa local sin máscara de
  ruido, `keep_source_pixels=False`, pasos de la receta Turbo): son
  expectativas anteriores a la elipse de cabeza de v5.1446 y a la
  pasada nativa, no regresiones de v5.1553. Se sustituyeron por el
  contrato medido manteniendo los controles de localidad por píxel
  (persona vecina, fondo y cuerpo fuera del soporte intactos).

- Barrido final de regresiones: `logs/editor_regressions_20261213.json`
  con 14/14 probes en exit 0 (incluidos el compuesto y el de salto de
  refino corregidos arriba; log completo en
  `logs/editor_regressions_final3_20261213.txt`). Ruff sobre el código
  nuevo/tocado, `py_compile` y `git diff --check` en verde. Build del
  launcher recompilado sobre el código final:
  `logs/build_v51553_final_20261213.txt` (exit 0; el build anterior de
  las 00:39 era anterior a la última edición del manager).

## Documentación histórica

P3 ya tiene presupuesto global configurable de tres pasadas. P4 usa residual
configurado 0,05, no el 0,40 del texto histórico. P6/P8 ya miden añadidos y P7
localización del cambio; P9 ya mide encuadre/yaw; P11 ya mide el tono entregado.
Siguen necesitando muestras variadas y verificación visual, además de las
correcciones de falsos positivos realizadas aquí. No se convierte una prueba
de despacho o una opinión del modelo en PASS visual.

Referencia consultada, sin descarga: la ficha oficial de
[LongCat-Image-Edit-Turbo](https://huggingface.co/meituan-longcat/LongCat-Image-Edit-Turbo)
describe su inferencia destilada. No se cambian automáticamente todos los
pasos basándose solo en esa ficha; hace falta contraste con el modelo GGUF
instalado y las imágenes reales.
