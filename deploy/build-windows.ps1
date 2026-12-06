param([string]$Python = 'python')
$ErrorActionPreference = 'Stop'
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
Push-Location (Split-Path $PSScriptRoot)
try {
    $code = Invoke-Native { & $Python -m PyInstaller --noconfirm --onedir --name ZhongYuAI --distpath artifacts --workpath artifacts/build --specpath . --paths app --hidden-import Crypto.PublicKey._edwards --collect-data ziamath --collect-data latex2mathml --collect-data tzdata --exclude-module matplotlib --exclude-module numpy --add-data 'app/admin_static;admin_static' --add-data 'ZhongYuToolBox_Rev/public/example;ZhongYuToolBox_Rev/public/example' app/windows_ai.py }
    if ($code) { throw 'Build failed' }
    Copy-Item deploy/autostart.ps1 artifacts/ZhongYuAI/
    $code = Invoke-Native { & .\artifacts\ZhongYuAI\ZhongYuAI.exe --check }
    if ($code) { throw 'Runtime check failed' }
    Compress-Archive artifacts/ZhongYuAI artifacts/ZhongYuAI-Windows-x64.zip -Force
} finally { Pop-Location }
