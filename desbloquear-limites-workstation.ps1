#Requires -RunAsAdministrator
<#
.SYNOPSIS
    Desbloquea los límites de fábrica de Windows 10/11 para Workstation de 128 GB RAM
    (MSI MEG Z490 GODLIKE · Intel Core i9-10900KF 20T · 128 GB RAM).
.DESCRIPTION
    Amplía 3 cuellos de botella de kernel/red que estrangulan cargas intensivas multi-agente:
    1. Rango de puertos efímeros TCP/UDP IPv4 e IPv6: de 16.384 (49152-65535) a 55.000 (10000-64999)
       + reducción de TIME_WAIT de 120 s a 30 s (elimina eventos Tcpip 4231 y 4266).
    2. Desktop Heap No-Interactivo (SharedSection): de 768 KB a 4096 KB (4 MB) para soportar
       decenas de consolas headless, tareas programadas y servidores MCP sin bloqueo de creación de procesos.
    3. Pagefile (C:\pagefile.sys): de 8 GB automáticos a 32 GB iniciales / 64 GB máximos en NVMe C:,
       elevando el límite de Commit Virtual a 160-192 GB sin pausas de redimensionamiento en vivo.
#>

$ErrorActionPreference = 'Stop'

Write-Host "=== 1. AMPLIANDO PUERTOS EFIMEROS TCP/UDP (16.384 -> 55.000) Y RECICLAJE TIME_WAIT (30s) ===" -ForegroundColor Cyan
netsh int ipv4 set dynamicport tcp start=10000 num=55000 | Out-Null
netsh int ipv4 set dynamicport udp start=10000 num=55000 | Out-Null
netsh int ipv6 set dynamicport tcp start=10000 num=55000 | Out-Null
netsh int ipv6 set dynamicport udp start=10000 num=55000 | Out-Null

$tcpParams = "HKLM:\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters"
Set-ItemProperty -Path $tcpParams -Name "MaxUserPort" -Value 65534 -Type DWord
Set-ItemProperty -Path $tcpParams -Name "TcpTimedWaitDelay" -Value 30 -Type DWord
Set-ItemProperty -Path $tcpParams -Name "TcpNumConnections" -Value 16777214 -Type DWord

Write-Host "Puertos dinamicos IPv4 TCP activos:" -ForegroundColor Green
netsh int ipv4 show dynamicport tcp

Write-Host "`n=== 2. AMPLIANDO DESKTOP HEAP NO-INTERACTIVO (768 KB -> 4096 KB) ===" -ForegroundColor Cyan
$subSysPath = "HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\SubSystems"
$winVal = (Get-ItemProperty -Path $subSysPath -Name "Windows").Windows
if ($winVal -match "SharedSection=\d+,\d+,\d+") {
    $nuevoWinVal = $winVal -replace "SharedSection=(\d+),(\d+),(\d+)", 'SharedSection=$1,$2,4096'
    Set-ItemProperty -Path $subSysPath -Name "Windows" -Value $nuevoWinVal
    Write-Host "SharedSection actualizado a: $($nuevoWinVal -replace '.*(SharedSection=[^\s]+).*','$1')" -ForegroundColor Green
} else {
    Write-Warning "No se encontro el patron SharedSection esperado en $subSysPath"
}

Write-Host "`n=== 3. CONFIGURANDO PAGEFILE DEDICADO EN C: (32 GB INICIAL / 64 GB MAXIMO) ===" -ForegroundColor Cyan
$compSys = Get-CimInstance -ClassName Win32_ComputerSystem
if ($compSys.AutomaticManagedPagefile) {
    Set-CimInstance -InputObject $compSys -Property @{ AutomaticManagedPagefile = $false }
    Write-Host "AutomaticManagedPagefile desactivado." -ForegroundColor Yellow
}

$pfSetting = Get-CimInstance -ClassName Win32_PageFileSetting | Where-Object { $_.Name -eq "C:\pagefile.sys" }
if ($pfSetting) {
    Set-CimInstance -InputObject $pfSetting -Property @{ InitialSize = 32768; MaximumSize = 65536 }
} else {
    New-CimInstance -ClassName Win32_PageFileSetting -Property @{
        Name        = "C:\pagefile.sys"
        InitialSize = 32768
        MaximumSize = 65536
    } | Out-Null
}
Write-Host "Pagefile en C:\pagefile.sys configurado a 32768 MB iniciales / 65536 MB maximos." -ForegroundColor Green

Write-Host "`n=== COMPLETADO ===" -ForegroundColor Cyan
Write-Host "- El nuevo rango de 55.000 puertos TCP/UDP ya esta ACTIVO en caliente." -ForegroundColor Green
Write-Host "- El nuevo Desktop Heap (4 MB) y el Pagefile (32-64 GB) tomaran efecto permanente en el proximo reinicio programado." -ForegroundColor Yellow
