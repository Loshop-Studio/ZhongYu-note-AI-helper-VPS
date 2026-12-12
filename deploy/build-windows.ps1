param([string]$Python = 'python',[switch]$Legacy)
$ErrorActionPreference = 'Stop'
Push-Location (Split-Path $PSScriptRoot)
$originalDataDir=$env:ZY_DATA_DIR
try {
    $env:ZY_DATA_DIR=Join-Path (Get-Location) "artifacts/build/selfcheck"
    if ($Legacy) {
        & $Python deploy/legacy_prepare.py
        if ($LASTEXITCODE) { throw 'Win32 Python 3.8 required' }
    }
    & $Python -m PyInstaller --noconfirm --onedir --name ZhongYuAI --distpath artifacts --workpath artifacts/build --specpath . --paths app --hidden-import ziamath.fonts --hidden-import Crypto.PublicKey._edwards --collect-data ziamath --collect-data latex2mathml --collect-data tzdata --exclude-module matplotlib --exclude-module numpy --add-data 'app/admin_static;admin_static' --add-data 'ZhongYuToolBox_Rev/public/example;ZhongYuToolBox_Rev/public/example' app/windows_ai.py
    if ($LASTEXITCODE) { throw 'Build failed' }
    Copy-Item deploy/autostart.ps1 artifacts/ZhongYuAI/
    if ($Legacy) {
        Get-ChildItem "artifacts/ZhongYuAI" -File | Where-Object { $_.Name -like 'api-ms-win-*.dll' -or $_.Name -eq 'ucrtbase.dll' } | Remove-Item
    }
    & .\artifacts\ZhongYuAI\ZhongYuAI.exe --check
    if ($LASTEXITCODE) { throw 'Runtime check failed' }
    if (!$Legacy) { Compress-Archive artifacts/ZhongYuAI artifacts/ZhongYuAI-Windows-x64.zip -Force }
} finally { $env:ZY_DATA_DIR=$originalDataDir; Pop-Location }
