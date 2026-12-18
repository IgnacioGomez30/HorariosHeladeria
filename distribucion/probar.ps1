# Ejecutar en un entorno de ensayo de Windows con administración del firewall.
param(
    [Parameter(Mandatory)][string]$Instalador,
    [Parameter(Mandatory)][string]$Anterior,
    [Parameter(Mandatory)][string]$CodigoAnterior
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$PSNativeCommandUseErrorActionPreference = $true

$instalador = (Resolve-Path $Instalador).Path
$anterior = (Resolve-Path $Anterior).Path
$codigoAnterior = (Resolve-Path $CodigoAnterior).Path
$grupo = "Horarios ensayo " + [guid]::NewGuid().ToString()
$temporal = Join-Path ([IO.Path]::GetTempPath()) $grupo
$destino = Join-Path $temporal "Aplicación instalada"
$datos = Join-Path $temporal "Datos de práctica"
$aplicacion = Join-Path $destino "HorariosHeladeria.exe"
$motor = Join-Path $destino "motor/HorariosHeladeriaWorker.exe"
$desinstalador = Join-Path $destino "unins000.exe"
$perfilesDeshabilitados = @(Get-NetFirewallProfile | Where-Object { $_.Enabled -eq "False" } | Select-Object -ExpandProperty Name)
$pyPathPrevio = $env:PYTHONPATH

function Abrir-Instalador([string]$Archivo) {
    $huella = (Get-Content -LiteralPath "$Archivo.sha256" -Raw).Split(" ")[0]
    if ((Get-FileHash -LiteralPath $Archivo -Algorithm SHA256).Hash -ne $huella) {
        throw "La huella SHA-256 del instalador difiere."
    }
    $salida = Start-Process -FilePath $Archivo -ArgumentList @(
        "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER", ('/DIR="{0}"' -f $destino)
    ) -Wait -PassThru
    if ($salida.ExitCode -ne 0) {
        throw "Falló la instalación. Código $($salida.ExitCode)."
    }
}

try {
    New-Item -ItemType Directory -Path $temporal | Out-Null
    $env:PYTHONPATH = Join-Path $codigoAnterior "src"
    $preparar = Join-Path $PSScriptRoot "datos_anteriores.py"
    $revision = uv run --offline --locked --group distribucion python $preparar $datos $codigoAnterior
    $env:PYTHONPATH = $pyPathPrevio
    if (-not $revision) { throw "La versión previa no produjo la revisión sintética." }
    $base = Join-Path $datos "demo/schedule.sqlite"
    if (-not (Test-Path -LiteralPath $base)) { throw "Falta la base sintética B07." }

    foreach ($perfil in $perfilesDeshabilitados) {
        Set-NetFirewallProfile -Name $perfil -Enabled True
    }
    foreach ($programa in @($instalador, $anterior, $aplicacion, $motor, $desinstalador)) {
        $ruta = [IO.Path]::GetFullPath($programa)
        New-NetFirewallRule -DisplayName "Horarios offline $ruta" -Group $grupo -Direction Outbound -Program $ruta -Action Block -Profile Any | Out-Null
        New-NetFirewallRule -DisplayName "Horarios offline $ruta" -Group $grupo -Direction Inbound -Program $ruta -Action Block -Profile Any | Out-Null
    }
    if (@(Get-NetFirewallRule -PolicyStore ActiveStore -Group $grupo -Action Block -Enabled True).Count -ne 10) {
        throw "No están activas las diez reglas de aislamiento de los ejecutables."
    }
    Write-Host "Firewall activo, salida y entrada bloqueadas para instaladores, app, motor y desinstalador."
    $prueba = Join-Path $PSScriptRoot "probar_instalado.py"
    Abrir-Instalador $anterior
    $versionAnterior = (Get-Item -LiteralPath $aplicacion).VersionInfo.ProductVersion
    if ($versionAnterior -ne "0.1.0") { throw "El primer instalador debe contener B07 versión 0.1.0." }
    uv run --offline --locked --group distribucion python $prueba $destino $datos $revision
    Abrir-Instalador $instalador
    $versionActual = (Get-Item -LiteralPath $aplicacion).VersionInfo.ProductVersion
    if ([version]$versionActual -le [version]$versionAnterior) { throw "No se actualizó la versión del ejecutable." }
    if (-not (Test-Path -LiteralPath (Join-Path $destino "INSTALACION.md"))) {
        throw "Falta la guía local de instalación y recuperación."
    }
    $programas = [Environment]::GetFolderPath([Environment+SpecialFolder]::Programs)
    $acceso = Join-Path $programas "Horarios de la heladería/Horarios de la heladería.lnk"
    if (-not (Test-Path -LiteralPath $acceso)) { throw "No se creó el acceso directo del menú Inicio." }
    uv run --offline --locked --group distribucion python $prueba $destino $datos $revision --actual
    $huella = (Get-FileHash -LiteralPath $base -Algorithm SHA256).Hash
    $salida = Start-Process -FilePath $desinstalador -ArgumentList "/VERYSILENT","/SUPPRESSMSGBOXES","/NORESTART" -Wait -PassThru
    if ($salida.ExitCode -ne 0 -or (Test-Path -LiteralPath $aplicacion)) {
        throw "El desinstalador no retiró el ejecutable."
    }
    if (Test-Path -LiteralPath $acceso) { throw "La desinstalación dejó un acceso directo roto." }
    if ((Get-FileHash -LiteralPath $base -Algorithm SHA256).Hash -ne $huella) {
        throw "La desinstalación cambió la base sintética."
    }
    Write-Host "Actualización $versionAnterior → $versionActual conservó la revisión sintética"
    Write-Host "La desinstalación retiró el programa y dejó la base con la misma huella."
}
finally {
    $env:PYTHONPATH = $pyPathPrevio
    Remove-NetFirewallRule -Group $grupo -ErrorAction SilentlyContinue
    foreach ($perfil in $perfilesDeshabilitados) {
        Set-NetFirewallProfile -Name $perfil -Enabled False
    }
    if (Test-Path -LiteralPath $temporal) {
        Remove-Item -LiteralPath $temporal -Recurse -Force
    }
}
