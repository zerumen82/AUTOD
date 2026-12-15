# Registro de sensores para diagnosticar reinicios/cortes del PC (Kernel-Power 41).
# Muestrea cada 5 s GPU (nvidia-smi) y CPU/RAM, y escribe una linea en CSV.
# Se lanza al iniciar sesion desde la carpeta Inicio; tambien se puede ejecutar a mano.
# Uso: powershell -NoProfile -ExecutionPolicy Bypass -File system_health_log.ps1 [-IntervalSeconds 5]

param(
    [int]$IntervalSeconds = 5,
    [string]$OutputDir = (Join-Path $PSScriptRoot '..\logs\system_health')
)

$ErrorActionPreference = 'SilentlyContinue'

# Evita duplicados: si ya hay otro proceso con este mismo script, salir.
$self = $MyInvocation.MyCommand.Path
$others = Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" |
    Where-Object { $_.CommandLine -and $_.CommandLine -like "*system_health_log.ps1*" -and $_.ProcessId -ne $PID }
if ($others) { return }

$smi = 'C:\Windows\System32\nvidia-smi.exe'
$header = 'timestamp;uptime_h;gpu_temp_c;gpu_mem_temp_c;gpu_power_w;gpu_power_limit_w;gpu_util_pct;gpu_vram_mb;gpu_sm_mhz;gpu_throttle_bits;cpu_pct;ram_avail_mb;comfyui_procs;autoauto_procs'

function Get-Line {
    $now = Get-Date
    $up = [math]::Round(((Get-Date) - (Get-CimInstance Win32_OperatingSystem).LastBootUpTime).TotalHours, 2)
    $g = (& $smi --query-gpu=timestamp,name,temperature.gpu,temperature.memory,power.draw,power.limit,utilization.gpu,memory.used,clocks.sm,clocks_throttle_reasons.active --format=csv,noheader,nounits 2>$null) -join ''
    $t = (& $smi --query-gpu=clocks_throttle_reasons.active --format=csv,noheader 2>$null) -join ''
    $parts = @($g -split ',\s*')
    if ($parts.Count -lt 9) { $parts = @('', '', '', '', '', '', '', '', '') }
    $cpu = (Get-CimInstance Win32_Processor).LoadPercentage
    $ram = [math]::Round((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1024)
    $comfy = @(Get-Process -Name python* -ErrorAction SilentlyContinue).Count
    $auto = @(Get-Process -Name AutoAuto*,pythonw* -ErrorAction SilentlyContinue).Count
    [pscustomobject]@{
        ts        = $now.ToString('yyyy-MM-dd HH:mm:ss')
        up        = $up.ToString('0.00', [System.Globalization.CultureInfo]::InvariantCulture)
        gtemp     = $parts[2]
        gmemtemp  = $parts[3]
        gpower    = $parts[4]
        glimit    = $parts[5]
        gutil     = $parts[6]
        gvram     = $parts[7]
        gclock    = $parts[8]
        gthrottle = $t
        cpu       = $cpu
        ram       = $ram
        comfy     = $comfy
        auto      = $auto
    }
}

while ($true) {
    $day = (Get-Date).ToString('yyyyMMdd')
    $file = Join-Path $OutputDir ("system_health_$day.csv")
    New-Item -ItemType Directory -Path $OutputDir -Force | Out-Null
    if (-not (Test-Path $file)) { Add-Content -Path $file -Value $header -Encoding utf8 }

    $r = Get-Line
    $row = '{0};{1};{2};{3};{4};{5};{6};{7};{8};{9};{10};{11};{12};{13}' -f `
        $r.ts, $r.up, $r.gtemp, $r.gmemtemp, $r.gpower, $r.glimit, $r.gutil, $r.gvram, $r.gclock, $r.gthrottle, $r.cpu, $r.ram, $r.comfy, $r.auto
    Add-Content -Path $file -Value $row -Encoding utf8
    Set-Content -Path (Join-Path $OutputDir 'LAST_SAMPLE.txt') -Value $row -Encoding utf8
    Start-Sleep -Seconds $IntervalSeconds
}
