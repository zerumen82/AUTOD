# Qwen regional y UI simplificada — autorizado «HAZLO», 2026-12-14

Objetivo: conectar Qwen con selección/recorte/composición medidos y conservar
el exterior, evitando que un fallo local termine regenerando el marco entero.
El usuario aprueba además ambos desplegables en Avanzado mediante respuesta
explícita. Base: v5.1569, MEMORY y reparación del cliente Qwen.

- [x] Reproducir rechazo de selección Qwen y falta de ruta descrita.
- [x] Compartir carga/receta regional manteniendo Kontext/LongCat; incorporar
      Qwen explícito a selección y persona/objetivo medidos.
- [x] Mantener máscara efectiva, protecciones y exterior después del acabado;
      impedir fallback global de una petición Qwen ya localizada.
- [x] Reunir Motor/Tipo de edición en Avanzado, conservando callbacks/API.
- [x] Contratos, regresiones, imágenes reales, reviewer, lint/build/UI.
- [x] Versión y continuidad actualizadas con evidencia y límites.
      Cierre: docs/QWEN_REGIONAL_UI_2026-12-14.md (v5.1570).

Verificación: inferencia adversaria que intenta cambiar todo el recorte,
acabado destructivo, máscaras inválidas, otras personas, cancelación y ausencia
de fallback; muestras reales con diferencia exterior cero respecto de máscara
medida antes de generación. No listas de palabras ni instalaciones. Auto sigue
LongCat hasta evaluar la calidad; un contrato verde no es PASS visual general.
