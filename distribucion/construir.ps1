# Windows x64. Ejecutar desde PowerShell 7 después de uv sync --locked --group distribucion.
param(
    [string]$Salida = "dist",
    [string]$Compilador,
    [string]$Version,
    [string]$CodigoAnterior
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$PSNativeCommandUseErrorActionPreference = $true

if (-not $IsWindows -or [Runtime.InteropServices.RuntimeInformation]::OSArchitecture -ne "X64") {
    throw "La distribución se compila en Windows x64."
}

$raiz = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$productos = [IO.Path]::GetFullPath($Salida)
$temporal = Join-Path ([IO.Path]::GetTempPath()) ("horarios-build-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $productos, $temporal -Force | Out-Null

function Obtener-Compilador {
    # Asset inmutable de la publicación oficial is-6_7_4.
    $url = "https://github.com/jrsoftware/issrc/releases/download/is-6_7_4/innosetup-6.7.4.exe"
    $sha = "A549929319F9120716677C685535CA4671E4B937B5FDC87E2585F32D8EB30E8C"
    $archivo = Join-Path $temporal "inno-setup.exe"
    Invoke-WebRequest -Uri $url -OutFile $archivo
    if ((Get-FileHash -LiteralPath $archivo -Algorithm SHA256).Hash -ne $sha) {
        throw "La huella del compilador Inno Setup no coincide."
    }
    $destino = Join-Path $temporal "InnoSetup"
    $proceso = Start-Process -FilePath $archivo -ArgumentList @(
        "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER", ('/DIR="{0}"' -f $destino)
    ) -Wait -PassThru
    if ($proceso.ExitCode -ne 0) {
        throw "No se pudo instalar el compilador. Código $($proceso.ExitCode)."
    }
    return Join-Path $destino "ISCC.exe"
}

Push-Location $raiz
try {
    if (-not $Version) {
        $Version = uv run --offline --locked --group distribucion python -c 'from importlib.metadata import version; print(version("horarios-heladeria"))'
    }
    if ($Version -notmatch '^\d+\.\d+\.\d+$') {
        throw "Se requiere una versión numérica mayor.menor.parche."
    }
    if (-not $Compilador) {
        $Compilador = Obtener-Compilador
    }
    $datos = Join-Path $temporal "payload"
    $comunes = @("--noconfirm", "--clean", "--onedir", "--noupx",
        "--workpath", (Join-Path $temporal "obj"), "--specpath", $temporal,
        "--distpath", $datos, "--copy-metadata", "horarios-heladeria", "--copy-metadata", "tzdata",
        "--collect-data", "tzdata")
    $exe = "HorariosHeladeria"
    $versionExe = Join-Path $temporal "version-aplicacion.txt"
    $generador = Join-Path $PSScriptRoot "version_windows.py"
    uv run --offline --locked --group distribucion python $generador $Version $exe $versionExe
    $fuentes = @()
    if ($CodigoAnterior) {
        $fuentes = @("--paths", (Join-Path (Resolve-Path $CodigoAnterior).Path "src"))
    } else {
        $fuentes = @("--collect-data", "heladeria.optimizador")
    }
    $graficos = @("--name", $exe, "--windowed", "--version-file", $versionExe,
        "--exclude-module", "ortools", (Join-Path $PSScriptRoot "aplicacion.py"))
    uv run --offline --locked --group distribucion pyinstaller @comunes @fuentes @graficos

    if ($CodigoAnterior) {
        $analisis = Join-Path $temporal "obj/$exe/Analysis-00.toc"
        if (-not (Select-String -LiteralPath $analisis -SimpleMatch (Split-Path -Leaf $CodigoAnterior) -Quiet)) {
            throw "El análisis del empaquetador omitió el código B07."
        }
    }
    $payload = Join-Path $datos $exe
    if (-not $CodigoAnterior) {
        $versionMotor = Join-Path $temporal "version-motor.txt"
        $motor = "HorariosHeladeriaWorker"
        uv run --offline --locked --group distribucion python $generador $Version $motor $versionMotor
        $opcionesMotor = @("--name", $motor, "--console", "--version-file", $versionMotor,
            "--exclude-module", "PySide6", "--exclude-module", "shiboken6",
            "--collect-data", "heladeria.optimizador", "--collect-binaries", "ortools",
            "--copy-metadata", "ortools", (Join-Path $PSScriptRoot "motor.py"))
        uv run --offline --locked --group distribucion pyinstaller @comunes @opcionesMotor
        Move-Item -LiteralPath (Join-Path $datos $motor) -Destination (Join-Path $payload "motor")
    }
    Copy-Item -LiteralPath (Join-Path $raiz "docs/INSTALACION.md") -Destination $payload
    # La guía en texto plano se abre en Windows aunque no haya visor Markdown.
    Copy-Item -LiteralPath (Join-Path $raiz "docs/INSTALACION.md") -Destination (Join-Path $payload "Guia.txt")
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot "TERCEROS.md") -Destination $payload
    uv run --offline --locked --group distribucion python (Join-Path $PSScriptRoot "licencias.py") (Join-Path $payload "licencias")

    & $Compilador "/DAppVersion=$Version" "/DPayloadDir=$payload" "/DOutputDir=$productos" (Join-Path $PSScriptRoot "instalador.iss")
    $instalador = "HorariosHeladeria-$Version-Windows-x64.exe"
    $sha = (Get-FileHash -LiteralPath (Join-Path $productos $instalador) -Algorithm SHA256).Hash.ToLowerInvariant()
    Write-Host "SHA-256 $sha  $instalador"
    "$sha  $instalador" | Set-Content -Encoding utf8NoBOM -LiteralPath (Join-Path $productos "$instalador.sha256")
}
finally {
    Pop-Location
    Remove-Item -LiteralPath $temporal -Recurse -Force
}
