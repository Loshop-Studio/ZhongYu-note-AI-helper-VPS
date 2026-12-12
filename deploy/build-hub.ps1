param([string]$Python='python',[string]$Compiler='iscc.exe',[switch]$Legacy)
$ErrorActionPreference='Stop'
$target=if($Legacy){'Win7-x86'}else{'x64'}
$env:PYTHONUTF8='1'
Push-Location (Split-Path $PSScriptRoot)
$originalDataDir=$env:ZY_DATA_DIR
try {
    $env:ZY_DATA_DIR=Join-Path (Get-Location) "artifacts/$target/selfcheck"
    if ($Legacy) {
        & $Python deploy/legacy_prepare.py
        if ($LASTEXITCODE) { throw 'Win32 Python 3.8 required' }
    }
    & $Python -m PyInstaller --noconfirm --onedir --name ZhongYuHub --distpath artifacts/$target --workpath artifacts/$target/build --specpath . --paths app --hidden-import ziamath.fonts --hidden-import Crypto.PublicKey._edwards --collect-data ziamath --collect-data latex2mathml --collect-data tzdata --exclude-module matplotlib --exclude-module numpy --add-data 'app/admin_static;admin_static' --add-data 'ZhongYuToolBox_Rev/public/example;ZhongYuToolBox_Rev/public/example' app/windows_hub.py
    if ($LASTEXITCODE) { throw 'Build failed' }
    if($Legacy){
        # Require the host UCRT instead of shipping system libraries copied from the build machine.
        Get-ChildItem "artifacts/Win7-x86/ZhongYuHub" -File | Where-Object { $_.Name -like 'api-ms-win-*.dll' -or $_.Name -eq 'ucrtbase.dll' } | Remove-Item
    }
    & "artifacts/$target/ZhongYuHub/ZhongYuHub.exe" --check
    if ($LASTEXITCODE) { throw 'Self-test failed' }
    if($Legacy){ & $Compiler /DLegacy deploy/hub.iss }
    else { & $Compiler deploy/hub.iss }
    if ($LASTEXITCODE) { throw 'Setup failed' }
} finally {$env:ZY_DATA_DIR=$originalDataDir; Pop-Location}
