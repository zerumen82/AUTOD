# Reinicios del PC — actualización 14/12/2026 (tras el diagnóstico del 11/12)

Continúa `docs/DIAGNOSTICO_REINICIOS_2026-12-11.md`. Datos nuevos:
eventos del sistema y `logs/system_health/system_health_*.csv`
(45.629 muestras del 11 al 14/12).

## Cortes duros nuevos (Kernel-Power 41, BugcheckCode=0 en los tres)

| Corte | Última muestra del logger | Estado en ese momento |
|---|---|---|
| 13/12 01:14 | 01:14:05 | Render: GPU 76–96 %, 120–131 W, 67 °C, VRAM subiendo 4,6→7,4 GB, CPU 100 % |
| 13/12 15:57 | 15:57:26 | **GPU en reposo**: 7 %, 22 W, 47 °C; CPU 27–60 % |
| 14/12 19:47 | 19:47:28 | Render Qwen a 99 %, 167 W (tope 170 activo, bit de power-cap), 64 °C |

El de las 19:47 cortó la sesión de Codex/AGY en pleno render del Image
Editor (por eso quedó interrumpida). Sin WHEA, sin `nvlddmkm` y sin
TDR 4101 desde el 11/12: el SO no se entera; es pérdida de alimentación
o bloqueo total instantáneo.

## Qué se confirma y qué cae

- **El tope de 170 W no evita los cortes** (3 en dos días con el tope
  aplicado en cada arranque): la potencia sostenida no es la única
  palanca; quedan los picos de milisegundos (el tope no los recorta) o
  la degradación de la fuente a cualquier carga (hubo un corte en
  reposo).
- **La caja USB F: ya no existe en el sistema** y nada se ha hecho aún
  de las comprobaciones del 11/12 (confirmado por el usuario): F:
  desapareció sola. El 13/12 hubo 356 errores `disk` Id 51 en
  `Harddisk2`, concentrados tras el arranque de las 01:14 — síntoma de
  periferia muriendo, pero el corte del 14/12 ocurrió sin F: conectada.
- Temperatura descartada como causa directa: ningún corte llegó a
  74 °C de GPU en las muestras previas (máximo del periodo: 73,97 °C).

## Decisión del usuario (14/12)

- **Quitar el tope de GPU.** No aplicado todavía: esta sesión no es
  administradora (`nvidia-smi -pl` → «Insufficient Permissions») y la
  tarea `AutoAuto-GPU-PowerLimit` no aparece sin elevar, aunque el log
  `gpu_power_limit.log` muestra reaplicación ~20 s tras cada arranque.
  Pendiente con elevación: localizar la tarea, deshabilitarla y volver
  a 200 W. Ojo: sin tope vuelve el riesgo de cortes en renders largos.
- Fuente: el usuario no conoce el modelo.

## Siguientes pasos (hardware, en orden)

1. Leer la etiqueta de la fuente (modelo, vatios, antigüedad) — foto.
2. `mdsched.exe` (test de memoria) y limpieza de polvo: siguen
   pendientes desde el 11/12.
3. Probar otra fuente de 650 W+ de calidad unos días: si cesan los
   cortes, causa confirmada. Es la prueba decisiva que falta.
4. Si con otra fuente sigue: GPU en otro equipo / driver con DDU.
