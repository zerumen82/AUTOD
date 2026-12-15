"""Persist restart recovery, explicit user decision, and executed evidence."""
from pathlib import Path
root=Path.cwd();p=root/'MEMORY.md';s=p.read_text(encoding='utf-8');s=s.replace('# AutoAuto — estado vigente v5.1555 (2026-12-13)','# AutoAuto — estado vigente v5.1556 (2026-12-13)',1)
marker='## 2026-12-13 — v5.1556: recuperación del reinicio y política corporal autorizada'
entry='''## 2026-12-13 — v5.1556: recuperación del reinicio y política corporal autorizada

El usuario pide seguir tras reinicio y elige expresamente «Permitir que cambie
 también el fondo en cambios fuertes de cuerpo». AGENTS actualizado con esa
excepción; no extiende el permiso a ropa/partes ni a otras personas. Implementada
body_frame_policy en config/editor_selection.json: cuerpo completo medido,
una cara contenida y >=90% de la persona medida; eje body fuerte medido o hint
body aplicado. Otros hints aplicados vetan la ruta global. El resultado completo
no se pega sobre el original y debe contener una sola cara tras NMS. El mínimo
facial ya existente de 20px evita contar un parche real de 15x18px como persona.

Recuperación v5.1555: 13 probes anteriores +5 pendientes completados, 18/18
exit0 (logs/perfect_20261213/regressions_complete.json). Tres fotos sobrevivieron:
traje azul y terciopelo mejoran; uniforme burdeos mantiene costura cuello/hombro.
Nuevo barrido v5.1556: 19/19 exit0 (body_policy_regressions/regressions.json).
Contratos body14/14 y reviewer APPROVE técnico tras corregir ghost y fallback
clothing; falta retest específico del mínimo facial añadido posteriormente.
Ruff de producción y diff-check verdes; build_v51556.txt termina PASS (posterior
al gate/hints, anterior al ajuste posterior de texto/config y mínimo facial).
Auditoría verification_v51556.json: 140 Python/8 JSON principales sin errores;
no abarca todos los JSON anidados. No declarar build final aún.

Render corporal real body_frame_v51556: 446,86s total /374s declarados (frío),
sin cortes de bandera/casco, pero quita un guante no pedido: NO PASS completo.
Texto reforzado body_frame_preserve_v51556 también pierde guante; primer guard
rechazó por falso parche facial y devolvió original (0px), NO éxito visual.
Ensayo de denoise0,85: conserva más la fuente pero no cumple altura; RECHAZADO,
no cambia receta de producción (denoise1). Ensayo de texto corto: sin costuras
pero sigue quitando guante; RECHAZADO como solución general. Replay del prompt
histórico que conservaba guante aún en curso: body_prior_prompt_v51556.txt.

Uniforme: ensayo de contexto completo y transición facial (.05/.10/.15) mejora
la línea del cuello parcialmente pero conserva borde doble del hombro. No se
integra ni el monkeypatch de contexto ni la transición: siguen diagnósticos.
Se ha pedido aprobación para probar Qwen local ya instalado que distinga solo
color frente a material/forma; pendiente de respuesta, sin cambios a esa ruta.

ComfyUI restaurado tras comprobar UI cerrada y cola0/0. Primer lanzamiento en
sandbox falló upload500/lock DB; relanzado fuera de sandbox con mismos argumentos
y reserva2GB, servicio8188 operativo. No se interrumpió render ajeno. Reinicio
inesperado Windows41/6008; última muestra previa 46,59C,21,75W y170W de límite:
no demuestra causa. Ninguna instalación ni commit. Evidencia y punto de retoma:
logs/perfect_20261213/RESUME_2026-12-13.md. Trabajo visual y cierre v5.1556 siguen
en curso; ninguna categoría tiene PASS del usuario por este registro.

'''
if marker not in s:
 first,rest=s.split('\n',1);s=first+'\n\n'+entry+rest.lstrip('\n')
p.write_text(s,encoding='utf-8')
print('Checkpoint v5.1556 registrado en MEMORY.md')
