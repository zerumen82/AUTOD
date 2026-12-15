# Diagnóstico real de la zona local — 2026-12-14, v5.1564

Petición de continuidad: «sigue». Se retoma el fallo de forma/color del Image
Editor registrado en MEMORY. No se modifica código ni configuración de producto.

## Reproducción de producción

Se recuperó la foto original de la última sesión en `.autodeep_temp` y se
conservó una copia PNG en el directorio de evidencia para que sobreviva a la
limpieza de temporales. Original JPEG SHA256:
`b815735a5d18c074a70948d4f87ac6fdba6d909b7e14d0d120b2b31f21a0db98`.

Se ejecutó `ImgEditorManager.generate_intelligent` real, con la foto 880×1168,
«la mujer debe ir sin zapatos», engine auto, categoría clothing, semilla 424242,
sin acabado, rewriter ni upscale. Usó ComfyUI local y dos pasadas LongCat.
247,48 s; imagen entregada, 21.727 píxeles cambiados, bbox [355,867,521,1009).
Cumplimiento **false**, residual declarado 84 %, sin presupuesto para ruta
directa. Segundo candidato rechazado por la guarda de piel plana.

El tono usa referencia de persona L=141,6, frente al anillo L≈102 de v5.1563;
la primera pasada informa L=134 antes del pegado Poisson. Esto acredita la
referencia corregida; no acredita el tono final de cada píxel. **FAIL visual**
del agente: óvalo de suelo distinto y cortes en tobillos. El bruto del motor
ya contiene ambos problemas. La entrada rellenada con LaMa borra parte de las
piernas y deja puntas oscuras del calzado fuera del soporte.

- [Salida real](../diagnostics/out/editor_zone_real_20261214/v51564/result.png).
- [Original / v5.1563 / v5.1564](../diagnostics/out/editor_zone_real_20261214/v51564/comparison.png).
- [Entrada / máscara / bruto de esta ejecución](../diagnostics/out/editor_zone_real_20261214/v51564/engine_comparison.png).
- [Informe ejecutado](../diagnostics/out/editor_zone_real_20261214/v51564/report.json).
- Log: `logs/editor_zone_real_v51564_20261214.txt`.

La comparación con v5.1563 es orientativa: tiene otra semilla. El diagnóstico
de la cadena de esta ejecución compara sus propios artefactos.

## Medición local y controles

Mismo CLIPSeg instalado, misma consulta y umbral 0,4; sin instalar nada.
Medir dentro del recorte de contexto da contornos diferentes:

| Foto / consulta | Píxeles globales | Píxeles locales | Retención de la máscara global |
| --- | ---: | ---: | ---: |
| Última foto / shoes | 12.236 | 7.551 | 58,4 % |
| Primera foto, tacón transparente / shoes | 15.108 | 7.835 | 42,9 % |
| Perro / dog | 12.816 | 21.516 | 96,2 % |
| Astronauta / black helmet | 31.252 | 5.709 | 0 % |

[Contornos de la última foto](../diagnostics/out/editor_zone_real_20261214/local_mask/comparison.png).
[Datos de controles](../diagnostics/out/editor_zone_real_20261214/local_mask_controls/report.json).
El casco es un contraejemplo: el recorte hace que el modelo elija el otro casco,
puesto en la cabeza, y abandone el solicitado. La máscara local **no puede
sustituir globalmente** a la anterior sin comprobar correspondencia/instancias.

## Ensayos fuera de producción

Pases reales de `_vision_zone_pass`, con la máscara local medida explícitamente,
semilla 424242, prompt y receta del primer render de producción: 24 pasos,
denoise 1 y el mismo motor. No son pruebas integrales de despacho automático.

1. Máscara local + LaMa: 82,31 s. Residual 87 %. Reduce el óvalo pero inventa
   estructura detrás de las piernas y deforma un pie. **RECHAZADO**.
2. Misma máscara local + foto original (`auto_cover=False`): 66,22 s. Residual
   84 %. Mantiene estructura inventada y deformación. **RECHAZADO**. Quitar
   LaMa por sí solo no resuelve este caso.
3. Máscara local + entrada original + contexto 1,0 (primer factor ya configurado
   de `edit.removal_grounding.context_fractions`): 67,16 s. Dos pies reconocibles
   y mucho menos suelo regenerado; persisten marcas alrededor de los tobillos.
   La verificación por piel lo acepta, pero eso **no acredita calidad visual**.
4. Control: máscara global + estado y cubierta LaMa actuales, solo contexto
   ampliado a 1,0: 83,31 s / residual61 %. Conserva óvalo y cortes; **RECHAZADO**.
   La medición global de este arnés es CPU; difiere un píxel de la máscara
   inicial CUDA de producción. Es control de pase real, no rerun integral.

[Comparación de las dos entradas](../diagnostics/out/editor_zone_real_20261214/comparison_inputs.png).
Logs y scripts reproducibles en `logs/{verify,measure,render}_editor_zone*20261214*`.
El primer arnés directo falló por no llamar `client.load`; se corrigió en otro
archivo conservando el error original. Ese intento no produjo un render.

## Validación y límites

Probe vigente `probe_editor_zone_delivery_budget_20261214`: **17/17**, exit 0,
registrado en `logs/probe_zone_v51564_20261214.txt`, con entorno offline. No
sustituye a la validación visual. No hay un cambio de producto nuevo que
compilar ni reviewer nuevo; no se atribuye APPROVE a estos ensayos.

Las UIs de los puertos 7861 y 7862 siguen abiertas. Se comprobó cola ComfyUI
vacía antes de cada envío y no se reiniciaron UIs ni servicios. Ningún PASS
del usuario ni categoría cerrada. La versión de producto sigue v5.1564.

## Plan propuesto para aprobación del usuario

Problema: completar la instrucción respetando forma/color; ninguna corrección
por listas de prendas, partes corporales ni clases de objetos. La mejor muestra
es un experimento, aún con defectos; no se propone publicarla como solución.

1. En `selected_region_edit.py`, estudiar la medición local como candidata por
   componente conectado al objetivo original, sin sustituir el objeto por otra
   instancia. Conservar máscara original cuando la evidencia no permita resolver
   correspondencia; el casco debe seguir siendo el casco del suelo.
2. Evaluar contexto y vista original/LaMa con los ajustes de configuración ya
   existentes; cualquier parámetro nuevo iría a `editor_selection.json`. Mantener
   presupuesto por petición y no añadir pasadas para compensar errores ciegamente.
3. Corregir el borde de la mejor muestra antes de integrar. Conservar solo zonas
   medidas; no extender el permiso de reencuadre corporal a ropa o partes locales.
4. Verificación integral sobre ambas fotos reales de zapatos y controles perro,
   casco, edición local y varios sujetos; inspección visual de bruto y entrega,
   regresiones de las otras rutas, lint/build y reviewer independiente antes de
   cerrar. Cualquier implementación requiere el incremento de versión habitual.

Riesgo demostrado: la segmentación local puede escoger otra instancia o perder
partes. Otra máscara más pequeña no es por sí sola mejor. Si los controles fallan,
se rechaza el cambio. Sin modelos/dependencias nuevos ni cambios de motor.

[Mejor experimento frente a producción](../diagnostics/out/editor_zone_real_20261214/comparison_context.png).
[Control que amplía solo contexto](../diagnostics/out/editor_zone_real_20261214/comparison_context_control.png).
La decisión solicitada es aprobar esta investigación/corrección de la política
de máscara y contexto; no aceptar visualmente el caso ni cerrar una categoría.