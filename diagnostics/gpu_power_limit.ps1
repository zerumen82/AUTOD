# Reaplica el tope de potencia de la GPU tras cada arranque (se pierde al reiniciar).
# Lo programa la tarea "AutoAuto-GPU-PowerLimit" (SYSTEM, al iniciar).
param([int]$Watts = 170, [int]$Intentos = 40, [int]$EsperaSegundos = 5)

$ErrorActionPreference = 'SilentlyContinue'
$smi = 'C:\Windows\System32\nvidia-smi.exe'
$log = Join-Path $PSScriptRoot '..\logs\system_health\gpu_power_limit.log'
New-Item -ItemType Directory -Path (Split-Path $log) -Force | Out-Null

for ($i = 0; $i -lt $Intentos; $i++) {
    & $smi -pl $Watts *> $null
    if ($LASTEXITCODE -eq 0) {
        $lim = (& $smi --query-gpu=power.limit --format=csv,noheader,nounits 2>$null) -join ''
        Add-Content -Path $log -Value ("{0} tope aplicado: {1} W" -f (Get-Date -Format 's'), $lim.Trim()) -Encoding utf8
        return
    }
    Start-Sleep -Seconds $EsperaSegundos
}
Add-Content -Path $log -Value ("{0} ERROR: no se pudo aplicar el tope de {1} W tras {2} intentos" -f (Get-Date -Format 's'), $Watts, $Intentos) -Encoding utf8
