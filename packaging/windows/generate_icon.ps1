param(
    [string]$SourcePng = (Join-Path (Resolve-Path (Join-Path $PSScriptRoot "..\..")) "src\rendarr\web\static\icons\icon-512.png"),
    [string]$OutIco = (Join-Path $PSScriptRoot "rendarr.ico")
)

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Drawing

if (-not (Test-Path $SourcePng)) {
    throw "Source icon PNG not found: $SourcePng"
}

$srcImg = [System.Drawing.Image]::FromFile($SourcePng)
$sizes = @(16, 24, 32, 48, 64, 256)
$entries = New-Object System.Collections.Generic.List[byte[]]

try {
    foreach ($sz in $sizes) {
        $bmp = New-Object System.Drawing.Bitmap($sz, $sz, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
        try {
            $g = [System.Drawing.Graphics]::FromImage($bmp)
            try {
                $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
                $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::HighQuality
                $g.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
                $g.Clear([System.Drawing.Color]::Transparent)
                $g.DrawImage($srcImg, 0, 0, $sz, $sz)
            }
            finally {
                $g.Dispose()
            }

            if ($sz -eq 256) {
                $ms = New-Object System.IO.MemoryStream
                try {
                    $bmp.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png)
                    $entries.Add($ms.ToArray())
                }
                finally {
                    $ms.Dispose()
                }
            }
            else {
                $ms = New-Object System.IO.MemoryStream
                $bw = New-Object System.IO.BinaryWriter($ms)
                try {
                    $bw.Write([int32]40)
                    $bw.Write([int32]$sz)
                    $bw.Write([int32]($sz * 2))
                    $bw.Write([int16]1)
                    $bw.Write([int16]32)
                    $bw.Write([int32]0)
                    $bw.Write([int32]($sz * $sz * 4))
                    $bw.Write([int32]0)
                    $bw.Write([int32]0)
                    $bw.Write([int32]0)
                    $bw.Write([int32]0)

                    for ($y = $sz - 1; $y -ge 0; $y--) {
                        for ($x = 0; $x -lt $sz; $x++) {
                            $c = $bmp.GetPixel($x, $y)
                            $bw.Write([byte]$c.B)
                            $bw.Write([byte]$c.G)
                            $bw.Write([byte]$c.R)
                            $bw.Write([byte]$c.A)
                        }
                    }

                    $andStride = [int](([math]::Ceiling($sz / 32.0)) * 4)
                    $andBytes = New-Object byte[] ($andStride * $sz)
                    $bw.Write($andBytes)
                    $bw.Flush()
                    $entries.Add($ms.ToArray())
                }
                finally {
                    $bw.Dispose()
                    $ms.Dispose()
                }
            }
        }
        finally {
            $bmp.Dispose()
        }
    }
}
finally {
    $srcImg.Dispose()
}

$fs = [System.IO.File]::Create($OutIco)
$out = New-Object System.IO.BinaryWriter($fs)
try {
    $out.Write([int16]0)
    $out.Write([int16]1)
    $out.Write([int16]$sizes.Count)

    $offset = 6 + (16 * $sizes.Count)
    for ($i = 0; $i -lt $sizes.Count; $i++) {
        $sz = $sizes[$i]
        $data = $entries[$i]
        $dim = if ($sz -ge 256) { [byte]0 } else { [byte]$sz }
        $out.Write($dim)
        $out.Write($dim)
        $out.Write([byte]0)
        $out.Write([byte]0)
        $out.Write([int16]1)
        $out.Write([int16]32)
        $out.Write([int32]$data.Length)
        $out.Write([int32]$offset)
        $offset += $data.Length
    }

    foreach ($data in $entries) {
        $out.Write($data)
    }
}
finally {
    $out.Dispose()
    $fs.Dispose()
}

$testIcon = New-Object System.Drawing.Icon($OutIco)
try {
    Write-Host ("Generated " + $OutIco + " (" + (Get-Item $OutIco).Length + " bytes), Icon size: " + $testIcon.Size)
}
finally {
    $testIcon.Dispose()
}
