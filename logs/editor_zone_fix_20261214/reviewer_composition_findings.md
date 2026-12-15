# Revisión independiente de composición nueva — 2026-12-14

**Veredicto: CHANGES_REQUESTED.** El APPROVE previo sigue limitado al snapshot
anterior a `compose_local_subject_surface`.

1. **P1: una predicción escasa puede borrar la figura correcta.**
   `object_grounding.py:249` acepta cualquier píxel positivo dentro de la
   escritura. Reproducción CPU con `LocalTargetContracts.composition_fixture`:
   heat120x120 con solo heat[60,60]=0.9. El helper ejecuta LaMa sobre 6.400px,
   devuelve nota vacía y pasa de una figura generada de 1.600px a 0px con su
   color reconocible; la extensión por piel mide solo13px y el alpha los diluye.
   Requiere soporte mínimo/retención del sujeto (configuración), conservando el
   bruto con aviso cuando esa medición no sea suficiente. La guarda de escala
   usa raw_patch y no detecta esta pérdida introducida por composición.
2. **P2: el fallback no captura excepciones reales de ONNX Runtime.**
   El except actual omite `Fail`, `RuntimeException`, `InvalidArgument`.
   Comprobado en runtime instalado: los tres heredan directamente de Exception,
   no de RuntimeError. LaMa llama InferenceSession/sess.run sin envolverlos.
   Un fallo ORT escaparía y abortaría en vez de conservar bruto con aviso.
   Añadir cobertura con una excepción ORT real instanciada, sin inferencia.

Observación de bordes: restaurar patch=original fuera de write_crop antes del
feather hacia fuera deja esa parte del feather sin diferencia que mezclar.
Poisson permanece, pero comprobar frontera en muestra real de producción.

Ejecutado por reviewer: **22/22 contratos existentes y Ruff PASS**, sin GPU,
HTTP, renders ni cambios de producto. Los contratos actuales no incluyen los
casos escaso y ORT anteriores. No se certifica calidad visual.
