<#
.SYNOPSIS
  Registra (o quita) la tarea programada "VIGIA-vigilante" de VIGÍA.

.DESCRIPTION
  La tarea corre cada 5 minutos y ejecuta este mismo script con -Vigilar: lee estado/vigia-latido.txt
  y, si no existe o tiene más de 3 minutos, lanza `python -m vigia --config <ruta>` en el modo guardado
  en la config (no pasa --observar ni --actuar). Si VIGÍA ya corre, el candado estado/vigia.lock evita
  una segunda instancia.

  NO se ejecuta solo: lo instala G a mano.

.EXAMPLE
  .\instalar-tarea.ps1                              # instala con proyectos.json de esta carpeta
  .\instalar-tarea.ps1 -Config D:\ruta\otra.json    # instala con otra config
  .\instalar-tarea.ps1 -Desinstalar                 # quita la tarea
#>
[CmdletBinding()]
param(
    [string]$Config = (Join-Path $PSScriptRoot 'proyectos.json'),
    [string]$Python = '',
    [switch]$Desinstalar,
    [switch]$Vigilar,
    [int]$LatidoMaxS = 180
)

$ErrorActionPreference = 'Stop'
$Nombre = 'VIGIA-vigilante'

function Resolver-Config([string]$ruta) {
    if (-not (Test-Path -LiteralPath $ruta)) { throw "No existe la config: $ruta" }
    return (Resolve-Path -LiteralPath $ruta).Path
}

function Carpeta-Estado([string]$rutaConfig) {
    $cfg = Get-Content -LiteralPath $rutaConfig -Raw -Encoding UTF8 | ConvertFrom-Json
    $carpeta = if ($cfg.carpeta_estado) { [string]$cfg.carpeta_estado } else { 'estado' }
    if (-not [System.IO.Path]::IsPathRooted($carpeta)) { $carpeta = Join-Path (Split-Path -Parent $rutaConfig) $carpeta }
    return $carpeta
}

if ($Vigilar) {
    # Modo de la tarea: ¿late VIGÍA? Si no, arrancarlo.
    $rutaConfig = Resolver-Config $Config
    $latido = Join-Path (Carpeta-Estado $rutaConfig) 'vigia-latido.txt'
    if (Test-Path -LiteralPath $latido) {
        $edad = ((Get-Date) - (Get-Item -LiteralPath $latido).LastWriteTime).TotalSeconds
        if ($edad -le $LatidoMaxS) { return }
    }
    $py = if ($Python) { $Python } else { (Get-Command python -ErrorAction Stop).Source }
    Start-Process -FilePath $py -ArgumentList @('-m', 'vigia', '--config', $rutaConfig) `
        -WorkingDirectory $PSScriptRoot -WindowStyle Hidden
    return
}

if ($Desinstalar) {
    if (Get-ScheduledTask -TaskName $Nombre -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $Nombre -Confirm:$false
        Write-Host "Tarea $Nombre quitada."
    } else {
        Write-Host "La tarea $Nombre no estaba instalada."
    }
    return
}

$rutaConfig = Resolver-Config $Config
$py = if ($Python) { $Python } else { (Get-Command python -ErrorAction Stop).Source }
$argumentos = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$PSCommandPath`" -Vigilar " +
              "-Config `"$rutaConfig`" -Python `"$py`" -LatidoMaxS $LatidoMaxS"
$accion = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $argumentos -WorkingDirectory $PSScriptRoot
$inicio = (Get-Date).AddMinutes(1)
$gatillo = New-ScheduledTaskTrigger -Once -At $inicio -RepetitionInterval (New-TimeSpan -Minutes 5)
$ajustes = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 2) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $Nombre -Action $accion -Trigger $gatillo -Settings $ajustes `
    -Description 'VIGÍA: si estado/vigia-latido.txt tiene más de 3 minutos, relanza python -m vigia.' -Force | Out-Null
Write-Host "Tarea $Nombre instalada: cada 5 min vigila el latido de $rutaConfig (modo = el de la config)."
