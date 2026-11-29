# Construit l'exécutable (PyInstaller) puis l'installateur (Inno Setup) : dist\Local3D-Setup-<version>.exe
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$version = (Select-String -Path "app\core\version.py" -Pattern 'APP_VERSION = "([^"]+)"').Matches[0].Groups[1].Value
# dossier séparé : on peut construire pendant que l'application tourne (fichiers de dist\ verrouillés)
$out = "build\installer_dist"
uv run pyinstaller packaging\Local3DAssetForge.spec --noconfirm --distpath $out
if ($LASTEXITCODE -ne 0) { throw "PyInstaller a échoué" }
$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe") |
    Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup 6 introuvable : winget install -e --id JRSoftware.InnoSetup" }
& $iscc "/DAppVersion=$version" "/DSourceDir=..\$out\Local3DAssetForge" packaging\installer.iss
if ($LASTEXITCODE -ne 0) { throw "ISCC a échoué" }
Write-Host "Installateur : dist\Local3D-Setup-$version.exe"
