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

if (-not (Test-Path $Csc)) {
    throw "csc.exe not found at $Csc"
}

if (-not (Test-Path $DistDir)) {
    New-Item -ItemType Directory -Force -Path $DistDir | Out-Null
}
New-Item -ItemType Directory -Force -Path $StageDir | Out-Null

$DesktopExeTemp = Join-Path $env:TEMP ("Rentarr-" + [Guid]::NewGuid().ToString("N") + ".exe")
$SetupExeTemp = Join-Path $env:TEMP ("RentarrSetup-" + [Guid]::NewGuid().ToString("N") + ".exe")
$DesktopExe = Join-Path $DistDir "Rentarr.exe"
$SetupExe = Join-Path $DistDir "RentarrSetup.exe"
$PayloadZip = Join-Path $env:TEMP ("rentarr-payload-" + [Guid]::NewGuid().ToString("N") + ".zip")

try {
    Write-Host "Compiling Rentarr.exe..."
    & $Csc /nologo /optimize+ /target:winexe /out:$DesktopExeTemp `
        /reference:System.dll `
        /reference:System.Drawing.dll `
        /reference:System.Windows.Forms.dll `
        (Join-Path $PSScriptRoot "RentarrDesktop.cs")
    if ($LASTEXITCODE -ne 0) { throw "Failed to compile Rentarr.exe" }

    Write-Host "Staging application payload..."
    Copy-Item $DesktopExeTemp (Join-Path $StageDir "Rentarr.exe")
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

    Write-Host "Compiling RentarrSetup.exe..."
    & $Csc /nologo /optimize+ /target:winexe /out:$SetupExeTemp `
        /resource:"$PayloadZip,rentarr-payload.zip" `
        /reference:System.dll `
        /reference:System.Drawing.dll `
        /reference:System.Windows.Forms.dll `
        /reference:$CompressDll `
        /reference:$CompressFsDll `
        (Join-Path $PSScriptRoot "RentarrInstaller.cs")
    if ($LASTEXITCODE -ne 0) { throw "Failed to compile RentarrSetup.exe" }

    Copy-Item -Force $DesktopExeTemp $DesktopExe
    Copy-Item -Force $SetupExeTemp $SetupExe

    Write-Host "Built:"
    Write-Host " - $DesktopExe"
    Write-Host " - $SetupExe"
}
finally {
    if (Test-Path $StageDir) { Remove-Item -Recurse -Force $StageDir -ErrorAction SilentlyContinue }
    foreach ($tmp in @($PayloadZip, $DesktopExeTemp, $SetupExeTemp)) {
        if (Test-Path $tmp) { Remove-Item -Force $tmp -ErrorAction SilentlyContinue }
    }
}
