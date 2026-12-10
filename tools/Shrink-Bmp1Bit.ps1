# Shrink a 1-bit monochrome BMP using nearest-neighbor downsampling. No external deps.
# Usage: .\tools\Shrink-Bmp1Bit.ps1 -InputPath logo_1bit.bmp -OutputPath logo_1bit.bmp -Width 53 -Height 56 -BackupPath logo_1bit_original.bmp
param(
    [Parameter(Mandatory=$true)][string]$InputPath,
    [Parameter(Mandatory=$true)][string]$OutputPath,
    [Parameter(Mandatory=$true)][int]$Width,
    [Parameter(Mandatory=$true)][int]$Height,
    [string]$BackupPath
)

function Get-RowStride([int]$w) {
    $bytesPerRow = [math]::Floor(($w + 7) / 8)
    return [math]::Floor(($bytesPerRow + 3) / 4) * 4
}

$data = [System.IO.File]::ReadAllBytes($InputPath)
if ($data[0] -ne 0x42 -or $data[1] -ne 0x4D) { throw "Not a BMP" }

$pixelOffset = [System.BitConverter]::ToUInt32($data, 10)
$headerSize = [System.BitConverter]::ToUInt32($data, 14)
if ($headerSize -ne 40) { throw "Unsupported BMP header" }
$srcW = [System.BitConverter]::ToInt32($data, 18)
$srcHRaw = [System.BitConverter]::ToInt32($data, 22)
$bpp = [System.BitConverter]::ToUInt16($data, 28)
if ($bpp -ne 1) { throw "BMP must be 1-bit" }
$bottomUp = $srcHRaw -gt 0
$srcH = [math]::Abs($srcHRaw)
$srcW = [math]::Abs($srcW)
$srcStride = Get-RowStride $srcW

if ($BackupPath -and -not (Test-Path $BackupPath)) {
    [System.IO.File]::WriteAllBytes($BackupPath, $data)
}

function Get-Pixel([byte[]]$pixels, [int]$stride, [int]$h, [bool]$bottomUp, [int]$x, [int]$y) {
    $row = $y
    if ($bottomUp) { $row = $h - 1 - $y }
    $byteIndex = $row * $stride + [math]::Floor($x / 8)
    $bit = 7 - ($x % 8)
    return ($pixels[$byteIndex] -shr $bit) -band 1
}

$outStride = Get-RowStride $Width
$outRowsTopDown = New-Object 'byte[][]' $Height

for ($oy = 0; $oy -lt $Height; $oy++) {
    $row = New-Object byte[] $outStride
    $sy = [math]::Min($srcH - 1, [math]::Floor(($oy * $srcH) / $Height))
    for ($ox = 0; $ox -lt $Width; $ox++) {
        $sx = [math]::Min($srcW - 1, [math]::Floor(($ox * $srcW) / $Width))
        $bitOn = Get-Pixel -pixels $data[$pixelOffset..($data.Length-1)] -stride $srcStride -h $srcH -bottomUp $bottomUp -x $sx -y $sy
        if ($bitOn) {
            $row[[math]::Floor($ox / 8)] = $row[[math]::Floor($ox / 8)] -bor (0x80 -shr ($ox % 8))
        }
    }
    $outRowsTopDown[$oy] = $row
}

$imgSize = $outStride * $Height
$outPixelOffset = 14 + 40 + 8
$fileSize = $outPixelOffset + $imgSize

$ms = New-Object System.IO.MemoryStream
$bw = New-Object System.IO.BinaryWriter($ms)
$bw.Write([byte[]]@(0x42, 0x4D))                          # 'BM'
$bw.Write([uint32]$fileSize)
$bw.Write([uint16]0)
$bw.Write([uint16]0)
$bw.Write([uint32]$outPixelOffset)
$bw.Write([uint32]40)                                     # header size
$bw.Write([int32]$Width)
$bw.Write([int32]$Height)                                 # positive => bottom-up
$bw.Write([uint16]1)                                      # planes
$bw.Write([uint16]1)                                      # bpp
$bw.Write([uint32]0)                                       # compression
$bw.Write([uint32]$imgSize)
$bw.Write([int32]2835)
$bw.Write([int32]2835)
$bw.Write([uint32]2)                                        # colors used
$bw.Write([uint32]0)
$bw.Write([byte[]]@(255,255,255,0))                          # palette index 0 = white
$bw.Write([byte[]]@(0,0,0,0))                                # palette index 1 = black
for ($oy = $Height - 1; $oy -ge 0; $oy--) {
    $bw.Write($outRowsTopDown[$oy])
}
$bw.Flush()

[System.IO.File]::WriteAllBytes($OutputPath, $ms.ToArray())
Write-Host "$srcW x $srcH -> $Width x $Height : wrote $OutputPath"
