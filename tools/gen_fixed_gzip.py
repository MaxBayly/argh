#!/usr/bin/env python3
"""Generate a gzip file whose DEFLATE stream is a single fixed-Huffman block (BTYPE=01).

Usage:
    python3 tools/gen_fixed_gzip.py [OUTPUT] [--text TEXT | --input FILE] [--no-name]

Defaults to writing compressed_file.txt.gz with sample text that contains repeats,
so the stream has both literals and length/distance back-references.
"""

import argparse
import struct
import time
import zlib

DEFAULT_TEXT = (
    "Hello, Huffman! Hello, Huffman! Hello, Huffman!\n"
    "The quick brown fox jumps over the lazy dog.\n"
    "The quick brown fox jumps over the lazy dog.\n"
    "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\n"
)


def deflate_fixed(data: bytes) -> bytes:
    # wbits=-15 -> raw DEFLATE (no zlib/gzip wrapper); Z_FIXED forces fixed Huffman codes.
    c = zlib.compressobj(9, zlib.DEFLATED, -15, 9, zlib.Z_FIXED)
    return c.compress(data) + c.flush(zlib.Z_FINISH)


def build_gzip(data: bytes, name: str | None) -> bytes:
    flags = 0x08 if name else 0x00  # FNAME
    header = struct.pack("<BBBBIBB", 0x1F, 0x8B, 8, flags, int(time.time()), 0, 3)  # OS=3 (Unix)
    if name:
        header += name.encode("latin-1") + b"\x00"
    trailer = struct.pack("<II", zlib.crc32(data) & 0xFFFFFFFF, len(data) & 0xFFFFFFFF)
    return header + deflate_fixed(data) + trailer


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("output", nargs="?", default="compressed_file.txt.gz")
    src = p.add_mutually_exclusive_group()
    src.add_argument("--text", help="text to compress")
    src.add_argument("--input", help="file to compress")
    p.add_argument("--no-name", action="store_true", help="omit the FNAME header field")
    args = p.parse_args()

    if args.input:
        with open(args.input, "rb") as f:
            data = f.read()
    else:
        data = (args.text if args.text is not None else DEFAULT_TEXT).encode()

    name = None if args.no_name else "compressed_file.txt"
    gz = build_gzip(data, name)

    # Sanity checks: round-trips, and the first block is final + fixed Huffman.
    assert zlib.decompress(gz, 31) == data
    hdr_len = 10 + (len(name) + 1 if name else 0)
    first = gz[hdr_len]
    bfinal, btype = first & 1, (first >> 1) & 3
    assert btype == 1, f"expected BTYPE=1, got {btype}"
    assert bfinal == 1, "expected a single (final) block"

    with open(args.output, "wb") as f:
        f.write(gz)
    print(f"wrote {args.output}: {len(data)} bytes -> {len(gz)} bytes "
          f"(deflate starts at offset {hdr_len}, BFINAL={bfinal}, BTYPE={btype})")


if __name__ == "__main__":
    main()
