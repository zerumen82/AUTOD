# Calidad del editor — v5.1555 (2026-12-13)

Continuación autorizada: «pues dejalo perfecto». Reparación de los bordes de ropa
con modelo local existente y nuevas guardas; cuerpo completo sigue sujeto a la
regla de conservación del fondo. No se declara perfección universal ni PASS
visual del usuario por resultados técnicos.

## Causa y corrección

El bruto LongCat ya coloreaba el traje hasta sus bordes. El pegado de una máscara
más estrecha reponía franjas naranja. La selección clothing elevaba el eje body,
por lo que las reparaciones de superficie de otra ruta no se ejecutaban.

Ahora se mide el contorno fotográfico con SAM2 tiny instalado localmente, guiado
por probabilidad CLIPSeg y la consulta gramatical medida. Ningún punto o caja se
escribe a mano en producción. Se pega el RGB completo generado sobre la unión
medida antes/después, conservando el material, el patrón y los detalles entregados
por el motor. La fuente conserva el exterior y las caras parcialmente tocadas.
La misma reparación se aplica a los pases por sujeto y a sus reintentos.

Configuración: edit.measured_contour en config/editor_selection.json. Carga CPU
con local_files_only, valida pesos y no descarga nada. Núcleo, retención, solape,
crecimiento y cobertura tienen límites configurables. La unión final se coteja
contra la semilla inicial para evitar multiplicar presupuestos entre etapas.

Sin máscara de propiedad por instancia, más de una cara detectada hace que este
NUEVO acabado se abstenga: continúa la ruta múltiple ya existente. Los porcentajes
de solape y las cajas faciales no demuestran propiedad de prendas conectadas.
Uncover, cover, compuestas y cuerpo completo conservan sus rutas. No se añaden
listas de prendas, telas, colores ni tipos de instrucción para enrutar.

## Propuestas descartadas

- Transferencia forzada de color/textura: retirada por el reviewer porque podía
  anular «blue velvet», seda o rayas. El clasificador y los cambios NLP de ese
  experimento se revirtieron. Solo el RGB generado llega al acabado nuevo.
- Anclar únicamente componentes: insuficiente con prendas ajenas conectadas,
  incluso pequeñas. Se añadió abstención de instancia; no se afirma protección
  múltiple general por un ejemplo sintético.
- Cuerpo: máscara latente de persona deforma el cuello; LaMa difumina la bandera;
  registro/Poisson no recuperan el fondo oculto sin costuras. Reconstrucción del
  fondo con el mismo motor añadió un globo no pedido. Ensayos diagnósticos fuera
  de producción; sus imágenes no se presentan como mejoras.

## Evidencia

Resultados reales en diagnostics/out/editor_repairs_20261213/perfect_final/;
logs en logs/perfect_20261213/. La primera prueba perfect_clothing pertenece al
experimento de textura retirado. perfect_surface_clothing verifica el pegado RGB;
perfect_final repite con límites finales, añade material y una segunda fotografía.

Pruebas, tiempos y veredictos visuales se completan al terminar la tanda. Falta
aceptación visual del usuario. La pregunta sobre admitir el bruto completo en
cambios fuertes de cuerpo permanece pendiente: AGENTS.md prohíbe sustituir el
resto de la imagen si no se ha pedido una postura nueva; sin respuesta no se altera
esa regla ni se usa el bruto completo por defecto.
