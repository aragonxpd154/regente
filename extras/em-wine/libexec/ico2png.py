#!/usr/bin/env python3
"""Converte o maior icone BMP de um arquivo .ico em PNG (sem dependencias).
Uso: ico2png.py entrada.ico saida.png"""
import struct
import sys
import zlib


def png(path, w, h, rows):
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    raw = b"".join(b"\x00" + bytes(r) for r in rows)
    data = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(data)


def main(src, dst):
    d = open(src, "rb").read()
    _, _, count = struct.unpack("<HHH", d[:6])
    best = None
    for i in range(count):
        w, h, _, _, _, bpp, size, off = struct.unpack("<BBBBHHII", d[6 + 16 * i:22 + 16 * i])
        w = w or 256
        if best is None or w > best[0]:
            best = (w, h or 256, off, size)
    w, h, off, size = best
    if d[off:off + 8] == b"\x89PNG\r\n\x1a\n":
        open(dst, "wb").write(d[off:off + size])
        return
    hdr = struct.unpack("<IiiHHIIiiII", d[off:off + 40])
    bpp = hdr[4]
    ncol = hdr[9] or (1 << bpp if bpp <= 8 else 0)
    p = off + hdr[0]
    pal = [tuple(d[p + 4 * k:p + 4 * k + 3])[::-1] for k in range(ncol)]
    p += 4 * ncol
    stride = ((w * bpp + 31) // 32) * 4
    xor = d[p:p + stride * h]
    p += stride * h
    mstride = ((w + 31) // 32) * 4
    andm = d[p:p + mstride * h]
    rows = []
    for y in range(h - 1, -1, -1):
        r = []
        for x in range(w):
            if bpp == 32:
                b, g, rr, a = xor[y * stride + 4 * x:y * stride + 4 * x + 4]
                r += [rr, g, b, a]
                continue
            if bpp == 24:
                b, g, rr = xor[y * stride + 3 * x:y * stride + 3 * x + 3]
                rgb = (rr, g, b)
            else:
                bit = x * bpp
                byte = xor[y * stride + bit // 8]
                idx = (byte >> (8 - bpp - bit % 8)) & ((1 << bpp) - 1)
                rgb = pal[idx] if idx < len(pal) else (0, 0, 0)
            transp = (andm[y * mstride + x // 8] >> (7 - x % 8)) & 1 if andm else 0
            r += list(rgb) + [0 if transp else 255]
        rows.append(r)
    png(dst, w, h, rows)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
