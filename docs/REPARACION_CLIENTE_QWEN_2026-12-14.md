# Reparación del cliente Qwen — v5.1569 (2026-12-14)

Continuación autorizada por «SIGUE» después de la revisión global v5.1568.
Se corrigen contratos del adaptador; Auto conserva LongCat y la selección
Qwen de producción sigue en `nsfw`. La prueba de `qwen21` usa configuración
aislada. No se instala ningún paquete, modelo ni nodo y no se reinician UIs.

## Comportamiento corregido

- **Geometría:** `reference_canvas` escala con la misma proporción y añade
  padding; después de la resolución propia del nodo Qwen se retira el padding
  y se devuelve el tamaño original. La entrada 101×77 ya no se transforma en
  una entrega 64×64. No se amplía por ello la región permitida de escritura.
- **Transporte:** nombres de entrada únicos por petición; el workflow utiliza
  el nombre/subcarpeta retornados por ComfyUI. Descarga con parámetros HTTP
  codificados, timeouts finitos y presupuesto de generación monotónico.
- **Cancelación/progreso:** usa `wait_for_comfy_image`, su WebSocket y limpieza
  dirigida mediante `prompt_id`. El manager transmite ambos callbacks. Si
  falla un callback, tampoco se deja ejecutando la tarea propia.
- **Acuse perdido:** si el POST fue aceptado pero se pierde su respuesta, se
  busca exclusivamente su `client_id` en cola durante el presupuesto de
  limpieza configurado. Se contempla aceptación tardía; si no se puede
  confirmar, el mensaje expresa incertidumbre. No se interrumpe trabajo ajeno.
- **Configuración:** modelos, canvas, sampler, pasos, CFG, resolución y tiempos
  viven en `config/model_configs.json/qwen_edit`, con validación. Qwen2.1
  conserva su receta de ocho pasos/CFG1; 2511 puede recibir 40 pasos y seed0.
  Su pipeline legacy no se convierte aquí al pipeline Plus.
- **Estado y pasadas:** se comprueba la política antes del upload y se registra
  modelo/variante solo tras entregar una imagen válida. Se elimina el doble
  gasto de la rama Qwen: éxito cuenta una pasada; fallo, cero.
- **Comparador:** escribe una copia del selector bajo su salida y redirige
  `_SETTINGS_PATH` solo en ese proceso. No escribe ni restaura encima del JSON
  de producción; registra sus hashes antes y después.

## Verificación y alcance

Evidencia principal: `logs/qwen_client_repair_v51569_20261214/`.

| Comprobación | Resultado |
| --- | --- |
| Reproducción antes del cambio | 14 fallos de 15 contratos, `contracts_before.txt` |
| Contratos finales del adaptador y rama real AST del manager | 21/21 PASS; transporte simulado explícito, sin inferencia |
| Regresiones CPU | Diez probes: Qwen, zona/objetivo, FaceSwap, Enhance, Generate, Animate/audio y memoria; `cpu_report.json` |
| Ruff de producto | PASS, `ruff.txt` |
| Build PyInstaller | PASS, `build.txt`; es un launcher que usa Python externo, no empaqueta editor/pesos |
| Reviewer independiente | APPROVE técnico del snapshot final; `logs/reviewer_qwen_client_20261214.md` y JSON de hashes |
| Cancelación real | PASS en 23,42 s: prompt `9cab073e-1022-4b48-ba02-091867d71820` observado en cola y ausente al terminar, sin imagen ni ejecución exitosa registrada; `cancel_real/report.json` |
| Inferencia integrada del snapshot final | PASS técnico: 880×1168, 174,67 s totales/114,6 s motor, 111 eventos de progreso y modelo registrado; `integrated_final/report.json` |
| UI HTTP real v5.1569 | PASS: 175 endpoints, Generate descubre 13 motores y firmas Android 9/8/10; `ui_http.json`. UI temporal cerrada al terminar. |
| Comprobación final | Hashes de review/render/cancelación coinciden, 140 Python sin errores de sintaxis, 25 JSON válidos y 11 MD sin enlaces locales rotos; `final_checks.json` |

La primera inferencia integrada con el cambio de canvas entregó 880×1168 en
139,34 s, motor 53,5 s, 53 eventos de progreso y modelo Qwen2.1 registrado.
El JSON compartido conservó su hash. Esa ejecución precede a las dos correcciones
del reviewer y es evidencia intermedia; la inferencia del snapshot final se
registra por separado en `integrated_final/`.

En la salida final inspeccionada por el autor, los tacones desaparecen y hay
dos pies descalzos; se conserva el tamaño de la foto. El verificador devuelve
`compliant=True`, señal automática que no cierra calidad. Sigue habiendo
variación fuera de los pies: no se afirma conservación exacta del exterior.
Los hashes de los cuatro archivos del render final coinciden con el snapshot
del reviewer; la cancelación real también usa el hash final del cliente.

Con la misma semilla de pies dilatada 20 px usada en la auditoría anterior,
la entrega final cambia 132.561 píxeles exteriores con diferencia máxima RGB>8
(45.662 en las primeras 700 filas). Con umbral>16 son 20.933 y 8.148. Estos
contadores no califican daño visual, pero confirman que el exterior no es
idéntico; no se atribuye al arreglo de geometría una conservación local que
todavía no implementa. La prioridad técnica siguiente es integrar regiones.

La validación del autor es PASS técnico acotado a estos contratos e inferencia,
sin PASS visual del usuario. `git diff --check` conserva 82 avisos de espacios
finales ajenos a esta reparación, registrados sin limpiar otros archivos de
producto. Ruff está verde; no se confunden ambos chequeos.

[Ver la salida real final](../logs/qwen_client_repair_v51569_20261214/integrated_final/latest.png).

Las UIs del usuario en 7861/7862 siguen con su código anterior; no se han
reiniciado. La comprobación de v5.1569 se hizo en una UI temporal independiente.
Para usar las correcciones en una sesión existente hay que reabrirla cuando
no esté trabajando; modificar el disco no actualiza el código en memoria.

## Límites que siguen abiertos

Esta reparación no convierte Qwen en sustituto general del Editor. La selección
visual regional todavía admite Kontext/LongCat y omite Qwen con un mensaje;
la integración local completa de Qwen y la conservación del exterior siguen
pendientes. La imagen global puede cambiar detalles fuera del objetivo.

No hay PASS visual del usuario ni cierre de las nueve categorías por una foto.
Las pruebas CPU no acreditan calidad y una señal automática `compliant=True`
tampoco. Generate/Animate requieren sus renders con el backend actualizado,
Android una prueba de APK real y FaceSwap/Enhance su validación representativa.
El APPROVE es técnico y acotado: no aprueba los cambios ajenos del workspace.

Contexto y opinión transversal: [revisión global v5.1568](REVISION_GLOBAL_Y_MOTOR_2026-12-14.md).
