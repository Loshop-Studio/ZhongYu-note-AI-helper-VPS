param([string]$Python = 'python')
$ErrorActionPreference = "Stop"
Push-Location (Split-Path $PSScriptRoot)
try {
    $env:PYTHONUTF8 = '1'
    & $Python -m PyInstaller --noconfirm --clean --onefile --windowed --noupx --name ZhongYu-Developer-Request --distpath artifacts/request --workpath artifacts/request/build --specpath artifacts/request --paths app --hidden-import Crypto.PublicKey._edwards --exclude-module vps.admin --exclude-module vps.provider --exclude-module vps.upgrade --exclude-module vps.student_device --exclude-module vps.render --exclude-module numpy --exclude-module matplotlib app/windows_request.py
    if ($LASTEXITCODE) { throw 'Request tool build failed' }
    $binary = (Resolve-Path 'artifacts/request/ZhongYu-Developer-Request.exe').Path
    $check = Start-Process -FilePath $binary -ArgumentList '--check' -WindowStyle Hidden -Wait -PassThru
    if ($check.ExitCode -ne 0) { throw 'Self-test failed' }
    Get-FileHash -Algorithm SHA256 -LiteralPath $binary
} finally {
    Pop-Location
}
