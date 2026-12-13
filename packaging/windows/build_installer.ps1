param(
    [string]$OutDir = ""
)

$ErrorActionPreference = "Stop"

$Root = Resolve-Path (Join-Path $PSScriptRoot "..\..")
$DistDir = if ($OutDir) { $OutDir } else { Join-Path $Root "dist" }
$StageDir = Join-Path $env:TEMP ("rentarr-stage-" + [Guid]::NewGuid().ToString("N"))
$Csc = "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
$CompressDll = "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\System.IO.Compression.dll"
$CompressFsDll = "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\System.IO.Compression.FileSystem.dll"
$IconPath = Join-Path $PSScriptRoot "rendarr.ico"

if (-not (Test-Path $Csc)) {
    throw "csc.exe not found at $Csc"
}

if (-not (Test-Path $IconPath)) {
    & (Join-Path $PSScriptRoot "generate_icon.ps1") -OutIco $IconPath
}

if (-not (Test-Path $DistDir)) {
    New-Item -ItemType Directory -Force -Path $DistDir | Out-Null
}
New-Item -ItemType Directory -Force -Path $StageDir | Out-Null

$DesktopExeTemp = Join-Path $env:TEMP ("Rendarr-" + [Guid]::NewGuid().ToString("N") + ".exe")
$SetupExeTemp = Join-Path $env:TEMP ("RendarrSetup-" + [Guid]::NewGuid().ToString("N") + ".exe")
$DesktopExe = Join-Path $DistDir "Rendarr.exe"
$SetupExe = Join-Path $DistDir "RendarrSetup.exe"
$PortableZip = Join-Path $DistDir "Rendarr-Portable-win-x64.zip"
$PayloadZip = Join-Path $env:TEMP ("rentarr-payload-" + [Guid]::NewGuid().ToString("N") + ".zip")

try {
    Write-Host "Compiling Rendarr.exe..."
    & $Csc /nologo /optimize+ /target:winexe /win32icon:$IconPath /resource:"$IconPath,rendarr.ico" /out:$DesktopExeTemp `
        /reference:System.dll `
        /reference:System.Drawing.dll `
        /reference:System.Web.Extensions.dll `
        /reference:System.Windows.Forms.dll `
        (Join-Path $PSScriptRoot "RendarrDesktop.cs")
    if ($LASTEXITCODE -ne 0) { throw "Failed to compile Rendarr.exe" }

    Write-Host "Staging application payload..."
    Copy-Item $DesktopExeTemp (Join-Path $StageDir "Rendarr.exe")
    Copy-Item $IconPath (Join-Path $StageDir "rendarr.ico")
    Copy-Item (Join-Path $Root "pyproject.toml") (Join-Path $StageDir "pyproject.toml")

    & robocopy (Join-Path $Root "src") (Join-Path $StageDir "src") /E /R:2 /W:1 /XD __pycache__ /XF *.pyc | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "robocopy src failed with code $LASTEXITCODE" }

    & robocopy (Join-Path $Root ".venv") (Join-Path $StageDir ".venv") /E /R:2 /W:1 /XD __pycache__ /XF *.pyc | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "robocopy .venv failed with code $LASTEXITCODE" }

    if (Test-Path $PayloadZip) {
        Remove-Item -Force $PayloadZip
    }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [System.IO.Compression.ZipFile]::CreateFromDirectory(
        $StageDir,
        $PayloadZip,
        [System.IO.Compression.CompressionLevel]::Fastest,
        $false
    )

    Write-Host "Compiling RendarrSetup.exe..."
    & $Csc /nologo /optimize+ /target:winexe /win32icon:$IconPath /out:$SetupExeTemp `
        /resource:"$PayloadZip,rentarr-payload.zip" `
        /reference:System.dll `
        /reference:System.Drawing.dll `
        /reference:System.Windows.Forms.dll `
        /reference:$CompressDll `
        /reference:$CompressFsDll `
        (Join-Path $PSScriptRoot "RendarrInstaller.cs")
    if ($LASTEXITCODE -ne 0) { throw "Failed to compile RendarrSetup.exe" }

    Copy-Item -Force $DesktopExeTemp $DesktopExe
    Copy-Item -Force $SetupExeTemp $SetupExe

    Write-Host "Creating portable archive..."
    Set-Content -Path (Join-Path $StageDir "portable.txt") -Value "Portable mode enabled. Data, logs, and webview profile are stored in this directory." -Encoding UTF8
    if (Test-Path $PortableZip) {
        Remove-Item -Force $PortableZip
    }
    [System.IO.Compression.ZipFile]::CreateFromDirectory(
        $StageDir,
        $PortableZip,
        [System.IO.Compression.CompressionLevel]::Optimal,
        $false
    )

    Write-Host "Built:"
    Write-Host " - $DesktopExe"
    Write-Host " - $SetupExe"
    Write-Host " - $PortableZip"
}
finally {
    if (Test-Path $StageDir) { Remove-Item -Recurse -Force $StageDir -ErrorAction SilentlyContinue }
    foreach ($tmp in @($PayloadZip, $DesktopExeTemp, $SetupExeTemp)) {
        if (Test-Path $tmp) { Remove-Item -Force $tmp -ErrorAction SilentlyContinue }
    }
}
