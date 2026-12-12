param([string]$Python = 'python')
$ErrorActionPreference = 'Stop'
Push-Location (Split-Path $PSScriptRoot)
$originalDataDir=$env:ZY_DATA_DIR
try {
    $env:ZY_DATA_DIR=Join-Path (Get-Location) "artifacts/build/selfcheck"
    & $Python -m PyInstaller --noconfirm --onedir --name ZhongYuAI --distpath artifacts --workpath artifacts/build --specpath . --paths app --hidden-import Crypto.PublicKey._edwards --collect-data ziamath --collect-data latex2mathml --collect-data tzdata --exclude-module matplotlib --exclude-module numpy --add-data 'app/admin_static;admin_static' --add-data 'ZhongYuToolBox_Rev/public/example;ZhongYuToolBox_Rev/public/example' app/windows_ai.py
    if ($LASTEXITCODE) { throw 'Build failed' }
    Copy-Item deploy/autostart.ps1 artifacts/ZhongYuAI/
    & .\artifacts\ZhongYuAI\ZhongYuAI.exe --check
    if ($LASTEXITCODE) { throw 'Runtime check failed' }
    Compress-Archive artifacts/ZhongYuAI artifacts/ZhongYuAI-Windows-x64.zip -Force
} finally { $env:ZY_DATA_DIR=$originalDataDir; Pop-Location }
