# Print an ASCII-art preview of a 1-bit BMP for visual inspection in a terminal.
param(
    [Parameter(Mandatory=$true)][string]$InputPath,
    [int]$MaxCols = 148
)

function Get-RowStride([int]$w) {
    $bytesPerRow = [math]::Floor(($w + 7) / 8)
    return [math]::Floor(($bytesPerRow + 3) / 4) * 4
}

$data = [System.IO.File]::ReadAllBytes($InputPath)
$pixelOffset = [System.BitConverter]::ToUInt32($data, 10)
$srcW = [math]::Abs([System.BitConverter]::ToInt32($data, 18))
$srcHRaw = [System.BitConverter]::ToInt32($data, 22)
$bottomUp = $srcHRaw -gt 0
$srcH = [math]::Abs($srcHRaw)
$stride = Get-RowStride $srcW
$pixels = $data[$pixelOffset..($data.Length-1)]

function Get-Pixel([int]$x, [int]$y) {
    $row = $y
    if ($bottomUp) { $row = $srcH - 1 - $y }
    $byteIndex = $row * $stride + [math]::Floor($x / 8)
    $bit = 7 - ($x % 8)
    return ($pixels[$byteIndex] -shr $bit) -band 1
}

$cols = [math]::Min($MaxCols, $srcW)
$rows = [math]::Floor($srcH * $cols / $srcW / 2)  # /2 to compensate character aspect ratio

Write-Host "Size: $srcW x $srcH, preview $cols x $rows"
for ($oy = 0; $oy -lt $rows; $oy++) {
    $sy = [math]::Min($srcH - 1, [math]::Floor($oy * $srcH / $rows))
    $line = New-Object System.Text.StringBuilder
    for ($ox = 0; $ox -lt $cols; $ox++) {
        $sx = [math]::Min($srcW - 1, [math]::Floor($ox * $srcW / $cols))
        if (Get-Pixel $sx $sy) { [void]$line.Append('#') } else { [void]$line.Append(' ') }
    }
    Write-Host $line.ToString()
}
