# Matriz visual Qwen2.1 vs Auto(LongCat) — observaciones del agente

Método: `diagnostics/run_visual_matrix_qwen_vs_longcat_20261214.py`,
foto astronauta 512², semilla 424242, prompts de la matriz 20261213,
configuración aislada por proceso (producción intacta, verificado).
18/18 renders entregados. Hojas: `sheet1_*.png`, `sheet2_*.png`,
`sheet3_*.png` (fuente | Auto | Qwen). Tiempos: Auto 118–206 s;
Qwen 198–244 s (salvo camera, ver abajo).

| Categoría | Auto (LongCat) | Qwen2.1 | Inspección del agente (sin PASS del usuario) |
|---|---|---|---|
| pose | Brazo levantado saludando; reencuadra todo (pared, banderas, otra cara) | Sin cambio de postura (verificador False) | Auto cumple con daño colateral; Qwen no cumple el objetivo |
| clothing | Traje azul, cara y fondo conservados | Traje azul, cara y fondo conservados | Empate; ambos correctos |
| body | Más alta en plano completo, natural | Sin cambio de encuadre (verificador False), cara envejecida | Auto cumple; Qwen no |
| features | Pelo negro creíble, resto intacto | Pelo negro creíble, resto intacto | Empate; Qwen algo más brillante |
| background | Bosque luminoso, persona íntegra | Bosque oscuro, persona íntegra, cara envejecida | Ligera ventaja Auto en fidelidad |
| camera | Ruta Qwen Cámara (206 s) | Misma ruta Qwen Cámara (10,45 s) | No compara motores: la ruta de cámara sobrescribe la elección; resultados casi idénticos |
| add | Bandera grande sobre el casco, visible | Bandera pequeña tras el transbordador, sutil | Auto más visible; Qwen más literal en posición |
| remove | Casco en mano eliminado, torso reconstruido | Casco eliminado, torso limpio | Ambos cumplen |
| people | Segundo astronauta de traje blanco | Segunda astronauta de traje naranja integrada | Ambos cumplen; Qwen más integrado (verificador False pese a ello) |

Patrones: Qwen iguala en rutas locales/mediadas y falla en cambios
globales de cuerpo/postura donde Auto reencuadra; en global tiende a
envejecer la cara. Qwen tarda ~1,5–2× más. `compliant` del verificador
coincide con la inspección en pose/body (False) pero no en people.
La decisión de promoción queda para el usuario tras ver las hojas.

## Corrección posterior (revisión pedida por el usuario, 14/12)

La comparación de categorías locales NO siguió el método indicado por
Codex en v5.1570 (entradas regionales medidas con exterior verificado
contra máscara). Evidencia (`review_routes_20261214.py`): en los 9
casos Qwen no hay máscara guardada, la nota es solo «acabado
adaptativo» y cambia el 90–95 % de los píxeles (235k–250k de 262k):
ruta global directa, sin entrar en `selected_region_edit` (0 veces en
los logs). Auto sí usó rutas medidas internas (features: 9.451 px;
remove: 30.140 px). Por tanto, los empates locales y los fallos de
pose/body describen a **Qwen global**, no al Qwen regional de Codex.
Las categorías globales (pose, body, background, camera, add, people)
sí son comparación global válida en ambos lados. Pendiente de
decisión del usuario: repetir el lado Qwen por ruta regional medida
en las categorías locales (features, clothing, remove).

### Rehacer regional (14/12, `regional_qwen/report.json`)

Runner `diagnostics/run_visual_matrix_qwen_regional_20261214.py`:

- **features** (selección detectada `head-0`): Qwen21 OK en 134 s,
  pelo negro correcto y exterior protegido (0 px fuera de máscara,
  40.085 dentro). Cumple, como en global pero sin tocar el resto.
- **clothing** (selección detectada `object-0` «woman spacesuit»):
  entregado en 52 s con aviso «sin señal medida en la instrucción»,
  pero visualmente **no cumple**: solo manchas azules en el cuello;
  el traje sigue naranja (55.121 px cambiados dentro de la región).
  La ruta regional detectada ejecuta peor esta orden que la global.
- **remove** (descrita «el casco debe desaparecer»): **no entró en
  regional**; el manager la enrutó a la pasada Qwen Cámara
  (`qwen-image-edit-2511-Q2_K`, 318 s). El casco desaparece, pero con
  cambio de ángulo no pedido e insignia inventada. Hallazgo de
  enrutado: una retirada descrita puede acabar en ruta de cámara.
