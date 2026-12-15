# Corrección general de versatilidad — 2026-12-13

Petición autorizada: solucionar el fallo de eliminación y los pendientes del
Editor de forma versátil, sin hardcoding de objetos, personas o prendas.

- [x] Leer reglas, memoria, pendientes y evidencia real.
- [x] Reproducir la máscara incompleta y los ocho fallos del probe global.
- [x] Completar el soporte visual del objetivo con modelos locales existentes;
      conservar personas y contexto no pedidos. Parámetros en configuración.
      (El perro sale entero en diagnóstico; el relleno de producción aún
      deja borrón: deuda abierta, ver CORRECCION_VERSATILIDAD.)
- [x] Comprobar la integridad de instrucciones compuestas y la verificación.
- [x] Validar imágenes reales y rutas de las categorías del editor.
      (Matriz completa inspeccionada; PASS del usuario pendiente por
      categoría, con FAIL/parciales registrados.)
- [x] Lint, build, revisión de cambios y documentación/versionado.

Contexto: CLIPSeg concentra su respuesta en la cabeza del perro; cambiar
solo el idioma no basta. SAM2 ya está instalado y autorizado en el proyecto;
se compara antes de integrarlo. No se instalan dependencias ni se cambia el
motor elegido por el usuario. Ningún fallo de segmentación autoriza editar
todo el encuadre. Las reglas se basan en geometría y probabilidades medidas.

Riesgos: completar una máscara puede invadir personas/fondo; hay que medir
el soporte final y revisar el compuesto real, sin confundir confianza del
modelo con calidad. La política de compuestos parciales de v5.1515 sigue
vigente: lo no aplicado debe constar como incumplimiento, nunca como éxito.

Verificación: perro del usuario, objetos/personas de control, probes de
versatilidad y vecinos (selector, ropa, cámara, fondo, calidad y compuestos),
Ruff, compilación Python, build PyInstaller y salidas visuales conservadas.
