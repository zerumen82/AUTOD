from pathlib import Path
import shutil
vault=Path("D:/super-brain")
project=vault/"3-Projects/autoauto"
if project.exists():
    raise SystemExit("Project already exists; preserve its human-owned brief/rules.")
project.mkdir()
for name in ("discovery","decisions","prototypes","analyses"):
    (project/name).mkdir()
brief="""# AutoAuto - Brief

> Ficha y reglas aprobadas por el usuario el 2026-12-13.

## In one sentence

Aplicación local de creación/edición, FaceSwap, animación y mejora de imágenes para uso personal del usuario.

## Context

Proyecto existente en D:/PROJECTS/AUTOAUTO. Se registra tras la auditoría de código/documentación y la autorización «arréglalo todo», para mantener continuidad entre sesiones.

## Who it is for

El propio usuario, programador y orquestador del proyecto.

## What done looks like

Lint/build y reviewer verdes, regresiones de las cinco rutas y PASS visual de las nueve categorías del editor. No se compromete una fecha nueva. Una prueba CPU no acredita cumplimiento visual.

## Constraints

Local-first; configuración sin valores mágicos, sin stubs ni éxitos falsos. Sin instalaciones ni cambios de motor no aprobados. Evidencia en MEMORY.md. Conservar otras rutas y no interrumpir renders ajenos. El usuario decide alcance, diseño y prioridades.

## Open questions

Calidad visual de casos aún fallidos y validación de lotes completos. El resultado actual se consulta en la bitácora y los informes del repositorio.

## Folders

- discovery/ - observaciones y evidencia de requisitos.
- decisions/ - decisiones aprobadas.
- prototypes/ - prototipos autorizados.
- analyses/ - análisis y validaciones.
"""
rules="""# AutoAuto - Rules

> Reglas actuales aprobadas por el usuario el 2026-12-13.

## Hard rules

- Fuente: D:/PROJECTS/AUTOAUTO/AGENTS.md y C:/Users/INdaHouse/.agents/AGENTS.md.
- NO HARDCODE, NO STUB, NO FAKE y LOCAL-FIRST.
- Sin paquetes, modelos o skills nuevos sin aprobación explícita.
- Sin commits, borrados o acciones destructivas sin autorización.
- No declarar una categoría resuelta sin PASS visual real del usuario.

## Working agreements

- El usuario decide alcance, diseño y prioridades.
- Plan aprobado antes de funcionalidad nueva.
- Consultar MEMORY.md y contrastar con código/logs actuales.
- Registrar pruebas, resultados y límites en la bitácora.
- Al cambiar código/procesamiento subir versión en los puntos obligatorios.
- Cierre con lint, build, reviewer independiente y evidencia real.

## Vocabulary

- PASS técnico: evidencia del alcance probado, sin extrapolar a calidad visual.
- PASS visual: aceptación sobre imágenes reales, con las limitaciones anotadas.
"""
headline="2026-12-13 - Registro de AutoAuto aprobado"
log="# AutoAuto - Log\n\nAppend-only. Newest entry at the top.\n\n## "+headline+"\n\n**Type:** scope-change\n**What changed:** Proyecto existente registrado con ficha y reglas aprobadas por el usuario.\n**Why:** La revisión detectó que faltaba el registro de continuidad en super-brain.\n**Next:** Terminar la reparación autorizada y registrar sus pruebas reales sin cerrar calidad visual anticipadamente.\n**Files:** brief.md, rules.md; evidencia principal en D:/PROJECTS/AUTOAUTO/docs/REPARACIONES_2026-12-13.md.\n"
for name,text in (("brief.md",brief),("rules.md",rules),("log.md",log)):
    (project/name).write_text(text,encoding="utf-8")
index=vault/"3-Projects/index.md"
text=index.read_text(encoding="utf-8-sig")
row="| [autoauto](autoauto/) | active | Aplicación local de creación/edición, FaceSwap, animación y mejora de imágenes para uso personal del usuario. | "+headline+" |"
text=text.replace("| _no projects yet_ | | | |",row)
text=text.replace("_Empty. Copy "+chr(96)+"_template/"+chr(96)+" to start your first project._","")
if row not in text:raise RuntimeError("Unexpected project index; no index overwrite performed")
index.write_text(text,encoding="utf-8")
print("REGISTERED",project)
