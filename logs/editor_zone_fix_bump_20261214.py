from pathlib import Path
for name in ['run.py','roop/core.py','AGENTS.md','spec/00-PRINCIPIOS.md','README.md']:
    p=Path(name)
    text=p.read_text(encoding='utf-8-sig')
    assert 'v5.1564' in text,name
    p.write_text(text.replace('v5.1564','v5.1565'),encoding='utf-8')
p=Path('MEMORY.md')
s=p.read_text(encoding='utf-8-sig')
s=s.replace('# AutoAuto — estado vigente v5.1564','# AutoAuto — estado vigente v5.1565',1)
entry='''
## 2026-12-14 — v5.1565 en verificación: plan de zona/contexto aprobado («hazlo»)

Autorización explícita del usuario al plan explicado de medición local del
mismo objetivo, mayor contexto y corrección de bordes/color. Implementación
inicial en object_grounding.localize_target_mask y selected_region_edit:
medición local con anclaje por componentes; conservar máscara original si
faltan componentes sustanciales, cambia la instancia por falta de solape,
se satura la respuesta o falla la inferencia. Parámetros en
edit.local_target_refinement; contexto1,0 y referencia original solo con
medición local confirmada. Una cláusula que ya nombra el objeto no vuelve a
ensancharlo mediante una medición de estado; estados independientes siguen
midiéndose. Presupuesto existente y rutas sin correspondencia conservados.
12 contratos CPU nuevos PASS, Ruff inicial verde; regresiones y renders
integrales de las dos fotos en marcha. Reviewer independiente en curso.
Replay del bruto real previo localiza las marcas ya presentes en el motor;
reproduce píxel a píxel el candidato anterior sin generar otra imagen.
Evidencia: logs/editor_zone_fix_20261214 y
 diagnostics/out/editor_zone_real_20261214/stages_replay/.
No se declara cierre, build ni PASS visual anticipados.
'''
pos=s.index('\n')+1
s=s[:pos]+'\n'+entry+'\n'+s[pos:]
p.write_text(s,encoding='utf-8')
Path('logs/editor_zone_fix_20261214/plan.md').write_text('''# Plan aprobado 2026-12-14

- [x] Diagnóstico, baseline y autorización «hazlo».
- [x] Correspondencia local y política de contexto/referencia incorporadas.
- [x] 12 contratos nuevos y Ruff inicial verdes.
- [ ] Regresiones pertinentes y controles de seguridad.
- [ ] Renders integrales de ambas fotos y controles perro/casco.
- [ ] Corrección/inspección de bordes y tono entregados.
- [ ] Reviewer independiente APPROVE técnico.
- [ ] Lint/build final, evidencia, bitácora y super-brain actualizados.
''',encoding='utf-8')
print('Version v5.1565; progress recorded')
