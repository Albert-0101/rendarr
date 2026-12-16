param(
    [string]$OutDir = "",
    [switch]$CleanCache
)

$ErrorActionPreference = "Stop"

$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$DistDir = if ($OutDir) { $OutDir } else { Join-Path $Root "dist" }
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

Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem

$VenvDir = Join-Path $Root ".venv"
$SitePackagesDir = Join-Path $VenvDir "Lib\site-packages"
$ScriptsDir = Join-Path $VenvDir "Scripts"
$FingerprintRaw = "{0}|{1}|{2}|{3}" -f `
    (Get-Item $SitePackagesDir).LastWriteTimeUtc.Ticks, `
    (Get-ChildItem $SitePackagesDir | Measure-Object).Count, `
    (Get-Item $ScriptsDir).LastWriteTimeUtc.Ticks, `
    (Get-ChildItem $ScriptsDir | Measure-Object).Count
$Sha = [System.Security.Cryptography.SHA256]::Create()
$HashBytes = $Sha.ComputeHash([System.Text.Encoding]::UTF8.GetBytes($FingerprintRaw))
$Sha.Dispose()
$VenvHash = -join ($HashBytes[0..7] | ForEach-Object { $_.ToString("x2") })

$CacheDir = Join-Path $env:TEMP "rendarr-build-cache"
if (-not (Test-Path $CacheDir)) {
    New-Item -ItemType Directory -Force -Path $CacheDir | Out-Null
}
$VenvCacheZip = Join-Path $CacheDir ("venv-" + $VenvHash + ".zip")

if ($CleanCache -and (Test-Path $VenvCacheZip)) {
    Remove-Item -Force $VenvCacheZip
}

$BuildId = [Guid]::NewGuid().ToString("N")
$VenvStageDir = Join-Path $env:TEMP ("rentarr-venv-" + $BuildId)
$DesktopExeTemp = Join-Path $env:TEMP ("Rendarr-" + $BuildId + ".exe")
$SetupExeTemp = Join-Path $env:TEMP ("RendarrSetup-" + $BuildId + ".exe")
$PayloadZip = Join-Path $env:TEMP ("rentarr-payload-" + $BuildId + ".zip")
$DesktopExe = Join-Path $DistDir "Rendarr.exe"
$SetupExe = Join-Path $DistDir "RendarrSetup.exe"
$PortableZip = Join-Path $DistDir "Rendarr-Portable-win-x64.zip"

try {
    if (-not (Test-Path $VenvCacheZip)) {
        Write-Host "Caching runtime .venv ($VenvHash)..."
        $VenvTarget = Join-Path $VenvStageDir ".venv"
        New-Item -ItemType Directory -Force -Path $VenvTarget | Out-Null
        & robocopy $VenvDir $VenvTarget /E /MT:16 /R:2 /W:1 `
            /XD __pycache__ _pytest "pytest*" "ruff*" "pip*" "iniconfig*" "pluggy*" `
            /XF *.pyc *.pyo ruff.exe pytest.exe py.test.exe pip.exe pip3.exe | Out-Null
        if ($LASTEXITCODE -ge 8) { throw "robocopy .venv failed with code $LASTEXITCODE" }

        $VenvCacheTemp = "$VenvCacheZip.$BuildId.tmp"
        [System.IO.Compression.ZipFile]::CreateFromDirectory(
            $VenvStageDir,
            $VenvCacheTemp,
            [System.IO.Compression.CompressionLevel]::Optimal,
            $false
        )
        Move-Item -Force $VenvCacheTemp $VenvCacheZip

        Get-ChildItem $CacheDir -Filter "venv-*.zip" | Where-Object { $_.FullName -ne $VenvCacheZip } | Remove-Item -Force -ErrorAction SilentlyContinue
    }
    else {
        Write-Host "Using cached runtime .venv ($VenvHash)..."
    }

    Write-Host "Compiling Rendarr.exe..."
    & $Csc /nologo /optimize+ /target:winexe /win32icon:$IconPath /resource:"$IconPath,rendarr.ico" /out:$DesktopExeTemp `
        /reference:System.dll `
        /reference:System.Drawing.dll `
        /reference:System.Web.Extensions.dll `
        /reference:System.Windows.Forms.dll `
        (Join-Path $PSScriptRoot "RendarrDesktop.cs")
    if ($LASTEXITCODE -ne 0) { throw "Failed to compile Rendarr.exe" }

    Write-Host "Assembling application payload..."
    Copy-Item -Force $VenvCacheZip $PayloadZip
    $SrcRoot = Join-Path $Root "src"
    $Archive = [System.IO.Compression.ZipFile]::Open($PayloadZip, [System.IO.Compression.ZipArchiveMode]::Update)
    try {
        [System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
            $Archive, $DesktopExeTemp, "Rendarr.exe", [System.IO.Compression.CompressionLevel]::Fastest
        ) | Out-Null
        [System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
            $Archive, $IconPath, "rendarr.ico", [System.IO.Compression.CompressionLevel]::Fastest
        ) | Out-Null
        [System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
            $Archive, (Join-Path $Root "pyproject.toml"), "pyproject.toml", [System.IO.Compression.CompressionLevel]::Fastest
        ) | Out-Null

        foreach ($File in (Get-ChildItem -Path $SrcRoot -Recurse -File)) {
            if ($File.Extension -in @(".pyc", ".pyo")) { continue }
            if ($File.DirectoryName -match "\\__pycache__(\\|$)") { continue }
            $Rel = $File.FullName.Substring($Root.Length + 1).Replace('\', '/')
            [System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
                $Archive, $File.FullName, $Rel, [System.IO.Compression.CompressionLevel]::Fastest
            ) | Out-Null
        }
    }
    finally {
        $Archive.Dispose()
    }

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
    Copy-Item -Force $PayloadZip $PortableZip
    $PortableArchive = [System.IO.Compression.ZipFile]::Open($PortableZip, [System.IO.Compression.ZipArchiveMode]::Update)
    try {
        $PortableEntry = $PortableArchive.CreateEntry("portable.txt", [System.IO.Compression.CompressionLevel]::Fastest)
        $Writer = New-Object System.IO.StreamWriter($PortableEntry.Open(), [System.Text.Encoding]::UTF8)
        try {
            $Writer.WriteLine("Portable mode enabled. Data, logs, and webview profile are stored in this directory.")
        }
        finally {
            $Writer.Dispose()
        }
    }
    finally {
        $PortableArchive.Dispose()
    }

    Write-Host "Built:"
    Write-Host " - $DesktopExe"
    Write-Host " - $SetupExe"
    Write-Host " - $PortableZip"
}
finally {
    if (Test-Path $VenvStageDir) { Remove-Item -Recurse -Force $VenvStageDir -ErrorAction SilentlyContinue }
    foreach ($tmp in @($PayloadZip, $DesktopExeTemp, $SetupExeTemp)) {
        if (Test-Path $tmp) { Remove-Item -Force $tmp -ErrorAction SilentlyContinue }
    }
}
