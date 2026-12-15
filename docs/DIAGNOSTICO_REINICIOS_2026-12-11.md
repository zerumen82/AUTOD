# Reinicios del PC del 10–11/12/2026 — diagnóstico y mitigación

Revisión de registros de Windows (System, Application, WER, Kernel-Power,
nvlddmkm, WHEA, discos) y de los logs de AutoAuto. Continúa el trabajo de
`docs/DIAGNOSTICO_REINICIOS_2026-11-14.md`.

## 1. Qué pasó esta noche (3 reinicios, solo 2 son avería)

| Hora local | Qué fue | Evidencia |
|---|---|---|
| 10/12 20:42:07 | **Corte duro** en pleno render LongCat (`FastEdit_01506` guardada a las 20:41:47) | `Kernel-Power 41`, `BugcheckCode=0`; `6008` «cierre inesperado»; `Kernel-Boot 20` «último apagado correcto = false» |
| 11/12 00:16:03 | **Corte duro** con la app ya cerrada desde las 00:03:10 | Mismas firmas; sin escrituras de AutoAuto/WebView entre 00:03 y el corte |
| 11/12 03:29:20 | **Reinicio limpio y planeado**: Windows Update (UUS) | `User32 1074` «Sistema operativo: service pack (planeado)», `0x80020010`; KB5143579 instalado a las 03:31:23 |

No se debe contar el de las 03:29 como fallo: fue el reinicio normal de la
actualización acumulativa de diciembre.

## 2. Por qué no es un BSOD ni un cuelgue de AutoAuto

- `BugcheckCode=0` y `BugcheckParameter1..4=0x0` en los dos eventos 41.
- `C:\Windows\Minidump` vacío y `C:\WINDOWS\MEMORY.DMP` no existe.
- `CrashDumpEnabled=3` y `AutoReboot=0`: si hubiera habido bugcheck, el PC se
  habría quedado en pantalla azul con volcado. No ocurrió.
- `WHEA-Logger` vacío (nada de CPU/PCIe/DRAM), sin `Display 4101` (ningún TDR)
  y sin eventos térmicos (`Kernel-Processor-Power 37/86/87`).
- Los eventos `LiveKernelEvent 193/1a8` y `BlueScreen 1a` que aparecen en WER
  son informes antiguos en cola que WER reintenta enviar en cada arranque
  (misma firma repetida con builds 26200/26300); no son de esta noche.

Conclusión: el sistema operativo no llegó a reaccionar. Es un **corte de
alimentación o un bloqueo total que solo se sale con reset**.

## 3. Patrón histórico (evento 41, sin bugcheck)

| Fecha | Hora |
|---|---|
| 20/09/2026 | 00:12 |
| 21/09/2026 | 14:18, 14:24, 22:54 |
| 22/09/2026 | 11:32 |
| 23/09/2026 | 19:10 |
| 22/10/2026 | 12:39 |
| 12/11/2026 | 01:14 |
| 14/11/2026 | 20:58, 21:42 |
| 23/11/2026 | 23:35 |
| 10/12/2026 | 20:42 |
| 11/12/2026 | 00:16 |

Frecuencia en aumento (2 en una sola noche). Casi todos coinciden con la GPU
a plena carga (renders de AutoAuto/ComfyUI), pero el de las 00:16 ocurrió con
la app cerrada desde 13 minutos antes.

## 4. Sospechosos

1. **Fuente de alimentación** (primero): la RTX 3060 Ti tiene picos de
   milisegundos muy por encima de sus 200 W de límite; una fuente envejecida
   o genérica salta por OCP sin dejar rastro. Encaja con corte instantáneo,
   sin BSOD y con frecuencia creciente.
2. **GPU / driver**: `nvlddmkm 153` («Error occurred on GPUID: 100») en
   18/11, 24/11 (×2) y 14/11; el driver ya detectó errores de motor. Driver
   actual 32.0.16.2147 (28/11/2026), posterior a varios de los cortes.
3. **VRM/CPU por calor**: un apagón térmico tampoco deja evento; hace falta
   comprobar polvo y ventiladores.
4. **RAM**: menos probable (normalmente da BSOD con bugcheck), pendiente de
   test.
5. **Caja USB de 2 TB (`F:`)**: sigue dando `disk` Id 51 (4 el 11/12 a las
   02:14). No explica todos los cortes (hay días con decenas de errores y sin
   reinicio), pero se mantiene como disco problemático a retirar.

Estado actual: i5-9400 (65 W) + RTX 3060 Ti (200 W) + SSD + 2 HDD, placa
MSI B365M PRO-VH (BIOS 1.60, 2024), 2×16 GB DDR4-2667, Windows 11 build 26300.

## 5. Aplicado hoy (software, reversible)

1. **Tope de GPU a 170 W** (`nvidia-smi -pl 170`, elegido por el usuario
   tras valorar el coste): reduce los picos que
   disparan la protección de la fuente. Se pierde al reiniciar, así que se
   reaplica con la tarea programada `AutoAuto-GPU-PowerLimit` (SYSTEM, al
   iniciar) que ejecuta `diagnostics/gpu_power_limit.ps1`.
2. **Registro de sensores** `diagnostics/system_health_log.ps1`: cada 5 s
   escribe en `logs/system_health/system_health_AAAAMMDD.csv` temperatura,
   potencia y límite de GPU, uso de VRAM, reloj SM, bits de throttling, uso de
   CPU, RAM disponible y nº de procesos. `LAST_SAMPLE.txt` es la última
   muestra. Se lanza al iniciar sesión desde
   `...\Start Menu\Programs\Startup\AutoAuto-SystemHealthLog.lnk` y también
   a mano.
3. `DISKIDLE=0` de la revisión de noviembre sigue aplicado (confirmado).

Si vuelve a cortarse, la última línea del CSV dirá si la GPU iba a 90 °C+
(calor) o si temperatura y potencia eran normales (fuente/placa).

## 6. Lo que queda en manos del usuario (hardware)

- **Test de memoria** (`mdsched.exe`, reinicia y tarda 30–60 min) — elegido
  por el usuario; se lanza cuando no haya trabajo en curso.
- **Desconectar la caja USB de 2 TB (`F:`) unos días** para descartar el
  disco que provoca los Id 51.
- **Limpiar polvo** de disipador de CPU y ventiladores de caja.
- **Probar otra fuente** de 550 W+ (o mantener el tope de 170 W unos días):
  si dejan de producirse los cortes, queda confirmada la fuente.
- Si con 170 W sigue: reinstalación limpia del driver NVIDIA (DDU) y, si
  tampoco, revisar la GPU en otro equipo.

## 7. Cómo revisar si se repite

```powershell
Get-WinEvent -FilterHashtable @{LogName='System'; Id=41,6008} -MaxEvents 10 |
  Select-Object TimeCreated, Id
Get-Content D:\PROJECTS\AUTOAUTO\logs\system_health\LAST_SAMPLE.txt
Get-ChildItem D:\PROJECTS\AUTOAUTO\logs\system_health\*.csv |
  Sort-Object LastWriteTime -Descending | Select-Object -First 1 |
  Get-Content -Tail 40
```
