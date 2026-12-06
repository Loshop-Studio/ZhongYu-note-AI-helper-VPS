param([string]$Python='python',[string]$Compiler='iscc.exe',[switch]$Legacy)
$ErrorActionPreference='Stop'
function Invoke-Native($Action) {
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & $Action | Out-Host
        return $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previous
    }
}
$target=if($Legacy){'Win7-x86'}else{'x64'}
$env:PYTHONUTF8='1'
Push-Location (Split-Path $PSScriptRoot)
try {
    if ($Legacy) {
        $code = Invoke-Native { & $Python deploy/legacy_prepare.py }
        if ($code) { throw 'Win32 Python 3.8 required' }
    }
    $code = Invoke-Native { & $Python -m PyInstaller --noconfirm --onedir --name ZhongYuHub --distpath artifacts/$target --workpath artifacts/$target/build --specpath . --paths app --hidden-import ziamath.fonts --hidden-import Crypto.PublicKey._edwards --collect-data ziamath --collect-data latex2mathml --collect-data tzdata --exclude-module matplotlib --exclude-module numpy --add-data 'app/admin_static;admin_static' --add-data 'ZhongYuToolBox_Rev/public/example;ZhongYuToolBox_Rev/public/example' app/windows_hub.py }
    if ($code) { throw 'Build failed' }
    if($Legacy){
        # Require the host UCRT instead of shipping system libraries copied from the build machine.
        Get-ChildItem "artifacts/Win7-x86/ZhongYuHub" -File | Where-Object { $_.Name -like 'api-ms-win-*.dll' -or $_.Name -eq 'ucrtbase.dll' } | Remove-Item
    }
    $code = Invoke-Native { & "artifacts/$target/ZhongYuHub/ZhongYuHub.exe" --check }
    if ($code) { throw 'Self-test failed' }
    if($Legacy){ $code = Invoke-Native { & $Compiler /DLegacy deploy/hub.iss } }
    else { $code = Invoke-Native { & $Compiler deploy/hub.iss } }
    if ($code) { throw 'Setup failed' }
} finally {Pop-Location}
