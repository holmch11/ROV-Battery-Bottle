#!/usr/bin/env python3
"""
Shrink a 1-bit monochrome BMP using nearest-neighbor downsampling.
Pure Python, no Pillow dependency (safe to run anywhere, including offline).

Usage (run from repo root):
  python tools/shrink_bmp_1bit.py --input logo_1bit.bmp --output logo_1bit.bmp \
    --width 53 --height 56 --backup logo_1bit_original.bmp
"""
from __future__ import annotations
import argparse
from pathlib import Path


def _row_stride_bytes(width: int) -> int:
    bytes_per_row = (width + 7) // 8
    return ((bytes_per_row + 3) // 4) * 4


def read_bmp_1bit(path: Path):
    data = path.read_bytes()
    if data[0:2] != b"BM":
        raise ValueError("Not a BMP")
    pixel_offset = int.from_bytes(data[10:14], "little")
    header_size = int.from_bytes(data[14:18], "little")
    if header_size != 40:
        raise ValueError("Unsupported BMP header (expected BITMAPINFOHEADER)")
    width_raw = int.from_bytes(data[18:22], "little")
    width = width_raw if width_raw < 0x80000000 else width_raw - 0x100000000
    height_raw = int.from_bytes(data[22:26], "little")
    height = height_raw if height_raw < 0x80000000 else height_raw - 0x100000000
    planes = int.from_bytes(data[26:28], "little")
    bpp = int.from_bytes(data[28:30], "little")
    if planes != 1 or bpp != 1:
        raise ValueError("BMP must be 1-bit")
    bottom_up = height > 0
    w, h = abs(width), abs(height)
    stride = _row_stride_bytes(w)
    pixels = data[pixel_offset: pixel_offset + stride * h]
    return w, h, stride, pixels, bottom_up


def get_pixel(pixels: bytes, stride: int, h: int, bottom_up: bool, x: int, y: int) -> int:
    row = (h - 1 - y) if bottom_up else y
    byte_index = row * stride + (x // 8)
    bit = 7 - (x % 8)
    return (pixels[byte_index] >> bit) & 1


def write_bmp_1bit(path: Path, width: int, height: int, pixel_rows_top_down) -> None:
    stride = _row_stride_bytes(width)
    img_size = stride * height
    pixel_offset = 14 + 40 + 8
    file_size = pixel_offset + img_size

    rows_bottom_up = list(reversed(pixel_rows_top_down))

    with open(path, "wb") as f:
        f.write(b"BM")
        f.write(file_size.to_bytes(4, "little"))
        f.write((0).to_bytes(2, "little"))
        f.write((0).to_bytes(2, "little"))
        f.write(pixel_offset.to_bytes(4, "little"))
        f.write((40).to_bytes(4, "little"))
        f.write(width.to_bytes(4, "little"))
        f.write(height.to_bytes(4, "little"))
        f.write((1).to_bytes(2, "little"))
        f.write((1).to_bytes(2, "little"))
        f.write((0).to_bytes(4, "little"))
        f.write(img_size.to_bytes(4, "little"))
        f.write((2835).to_bytes(4, "little"))
        f.write((2835).to_bytes(4, "little"))
        f.write((2).to_bytes(4, "little"))
        f.write((0).to_bytes(4, "little"))
        f.write(bytes([255, 255, 255, 0]))
        f.write(bytes([0, 0, 0, 0]))
        for row in rows_bottom_up:
            f.write(row)


def shrink(input_path: Path, output_path: Path, target_w: int, target_h: int, backup_path: Path | None) -> None:
    src_w, src_h, src_stride, src_pixels, bottom_up = read_bmp_1bit(input_path)

    if backup_path is not None and not backup_path.exists():
        backup_path.write_bytes(input_path.read_bytes())

    out_stride = _row_stride_bytes(target_w)
    rows = []
    for oy in range(target_h):
        row = bytearray(out_stride)
        sy = min(src_h - 1, (oy * src_h) // target_h)
        for ox in range(target_w):
            sx = min(src_w - 1, (ox * src_w) // target_w)
            bit_on = get_pixel(src_pixels, src_stride, src_h, bottom_up, sx, sy)
            if bit_on:
                row[ox // 8] |= (0x80 >> (ox % 8))
        rows.append(bytes(row))

    write_bmp_1bit(output_path, target_w, target_h, rows)
    print(f"{src_w}x{src_h} -> {target_w}x{target_h}: wrote {output_path}")


def main() -> None:
    p = argparse.ArgumentParser(description="Shrink a 1-bit BMP (nearest-neighbor, no Pillow needed)")
    p.add_argument("--input", required=True)
    p.add_argument("--output", required=True)
    p.add_argument("--width", type=int, required=True)
    p.add_argument("--height", type=int, required=True)
    p.add_argument("--backup", default=None, help="Optional path to save an unmodified copy of --input")
    args = p.parse_args()

    shrink(
        Path(args.input),
        Path(args.output),
        args.width,
        args.height,
        Path(args.backup) if args.backup else None,
    )


if __name__ == "__main__":
    main()
