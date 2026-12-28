#!/usr/bin/env python3
"""Generate gzip test files covering every DEFLATE block type (RFC 1951), plus invalid streams.

Usage:
    python3 tools/gen_test_gzip.py [--outdir testdata]
        Write the whole test suite, and a README.md in the same folder describing each file.

    python3 tools/gen_test_gzip.py --mode {fixed,stored,dynamic} [--text TEXT | --input FILE] -o OUT
        Write one file whose first block uses the given block type.

Every valid file is checked by decompressing it with zlib; every invalid file is checked to be
rejected by zlib. Output is deterministic (MTIME is 0 and sample text uses a fixed seed).
"""

import argparse
import random
import struct
import zlib
from dataclasses import dataclass
from pathlib import Path

BTYPE_NAMES = {0: "stored", 1: "fixed", 2: "dynamic", 3: "reserved"}

SAMPLE_TEXT = (
    b"Hello, Huffman! Hello, Huffman! Hello, Huffman!\n"
    b"The quick brown fox jumps over the lazy dog.\n"
    b"The quick brown fox jumps over the lazy dog.\n"
    b"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\n"
)

WORDS = (
    "the a of and to in is it that block code length distance literal symbol tree bit byte "
    "window match copy stream header final stored fixed dynamic huffman deflate inflate table "
    "count offset canonical prefix extra alphabet repeat zero run decoder encoder buffer output"
).split()


def prose(n_bytes: int, seed: int) -> bytes:
    """Deterministic English-ish text: compressible, but varied enough for dynamic Huffman to win."""
    rng = random.Random(seed)
    lines, line, size = [], [], 0
    while size < n_bytes:
        word = rng.choice(WORDS)
        if not line:
            word = word.capitalize()
        line.append(word)
        size += len(word) + 1
        if rng.random() < 0.08:
            lines.append(" ".join(line) + ".")
            line = []
    lines.append(" ".join(line) + ".")
    return ("\n".join(lines) + "\n").encode()[:n_bytes]


# ---------------------------------------------------------------------------------------------
# DEFLATE helpers


def raw_deflate(data: bytes, *, level=9, strategy=zlib.Z_DEFAULT_STRATEGY, mem_level=8,
                zdict: bytes | None = None, flush=zlib.Z_FINISH) -> bytes:
    """Raw DEFLATE (wbits=-15: no zlib/gzip wrapper)."""
    extra = {} if zdict is None else {"zdict": zdict}
    c = zlib.compressobj(level, zlib.DEFLATED, -15, mem_level, strategy, **extra)
    return c.compress(data) + c.flush(flush)


def deflate_in_blocks(chunks: list[bytes], strategy: int) -> bytes:
    """One stream, ending a block after each chunk. Z_BLOCK does not byte-align, so the next
    block starts part-way through a byte. The compressor keeps its window across blocks, so
    later blocks can refer back into earlier ones."""
    c = zlib.compressobj(9, zlib.DEFLATED, -15, 8, strategy)
    out = b""
    for chunk in chunks[:-1]:
        out += c.compress(chunk) + c.flush(zlib.Z_BLOCK)
    return out + c.compress(chunks[-1]) + c.flush(zlib.Z_FINISH)


def stored_block(data: bytes, final: bool) -> bytes:
    """A stored block. Only valid when the stream so far ends on a byte boundary."""
    assert len(data) <= 0xFFFF
    return bytes([1 if final else 0]) + struct.pack("<HH", len(data), len(data) ^ 0xFFFF) + data


class BitWriter:
    """Packs bits LSB-first into bytes, as DEFLATE does."""

    def __init__(self):
        self.out = bytearray()
        self.acc = 0
        self.n = 0

    def _bit(self, b: int):
        self.acc |= b << self.n
        self.n += 1
        if self.n == 8:
            self.out.append(self.acc)
            self.acc = self.n = 0

    def bits(self, value: int, n: int):
        """Header fields and extra bits: least significant bit first."""
        for i in range(n):
            self._bit((value >> i) & 1)

    def code(self, code: int, n: int):
        """Huffman codes: most significant bit first."""
        for i in reversed(range(n)):
            self._bit((code >> i) & 1)

    def fixed_litlen(self, symbol: int):
        """Write a literal/length symbol using the fixed Huffman code (RFC 1951 §3.2.6)."""
        if symbol < 144:
            self.code(0x30 + symbol, 8)
        elif symbol < 256:
            self.code(0x190 + symbol - 144, 9)
        elif symbol < 280:
            self.code(symbol - 256, 7)
        else:
            self.code(0xC0 + symbol - 280, 8)

    def fixed_distance(self, code: int):
        self.code(code, 5)

    def getvalue(self) -> bytes:
        if self.n:
            self.out.append(self.acc)
            self.acc = self.n = 0
        return bytes(self.out)


def fixed_block_writer(final=True) -> BitWriter:
    w = BitWriter()
    w.bits(1 if final else 0, 1)
    w.bits(1, 2)  # BTYPE=01
    return w


def first_btype(deflate: bytes) -> int:
    return (deflate[0] >> 1) & 3


# ---------------------------------------------------------------------------------------------
# gzip wrapper (RFC 1952)


def gzip_wrap(deflate: bytes, data: bytes, name: str, trailer=True) -> bytes:
    # FLG=FNAME, MTIME=0 (not available), XFL=0, OS=3 (Unix)
    header = struct.pack("<BBBBIBB", 0x1F, 0x8B, 8, 0x08, 0, 0, 3) + name.encode() + b"\x00"
    tail = struct.pack("<II", zlib.crc32(data), len(data) & 0xFFFFFFFF) if trailer else b""
    return header + deflate + tail


# ---------------------------------------------------------------------------------------------
# Test cases


@dataclass
class Case:
    name: str
    stage: str
    tests: str
    data: bytes  # the decompressed content (for invalid cases: what the trailer claims)
    deflate: bytes
    error: str | None = None  # for invalid cases: what the decoder should reject
    trailer: bool = True


def valid_cases() -> list[Case]:
    cases = []

    def add(name, stage, tests, data, deflate):
        cases.append(Case(name, stage, tests, data, deflate))

    def fixed(data):
        return raw_deflate(data, strategy=zlib.Z_FIXED)

    # Stage 0: single fixed Huffman block
    s = "0: fixed Huffman"
    data = b"abcdefghijklmnopqrstuvwxyz\n"
    add("fixed_literals", s, "Literals only (8-bit codes), no back-references.", data, fixed(data))
    add("fixed", s, "Literals plus length/distance back-references, including overlapping copies.",
        SAMPLE_TEXT, fixed(SAMPLE_TEXT))
    # Hand-encoded: zlib would store this incompressible input instead, even with Z_FIXED.
    data = bytes(range(256))
    w = fixed_block_writer()
    for byte in data:
        w.fixed_litlen(byte)
    w.fixed_litlen(256)
    add("fixed_all_bytes", s, "Every byte value 0-255 once, as literals. Literals 144-255 use 9-bit "
        "codes. Output is binary, not UTF-8.", data, w.getvalue())
    data = b"a" * 1000 + b"\n"
    add("fixed_long_matches", s, "Long run: length 258 (symbol 285) at distance 1.", data, fixed(data))
    rng = random.Random(1951)
    marker = bytes(rng.choice(b"0123456789ABCDEF") for _ in range(64))
    data = marker + b"." * 32000 + marker
    add("fixed_far_distance", s, "A match ~32 KiB back: distance code 29 with 13 extra bits.",
        data, fixed(data))
    add("empty", s, "Empty input: one fixed block holding only end-of-block (256).", b"", fixed(b""))

    # Stage 1-2: multiple blocks and stored blocks
    s = "1-2: multiple blocks, stored"
    data = b"Stored blocks are copied byte for byte.\n"
    add("stored", s, "A single stored block.", data, raw_deflate(data, level=0))
    data = prose(100_000, seed=2)
    add("stored_multi", s, "100,000 bytes stored. A stored block holds at most 65,535 bytes, so this "
        "needs several.", data, raw_deflate(data, level=0))
    chunks = [b"First block: hello, world!\n", b"Second block: hello, world! hello!\n",
              b"Third block: world, hello! First block.\n"]
    add("multi_fixed", s, "Three fixed blocks. Blocks 2 and 3 copy from earlier blocks, and blocks "
        "after the first start part-way through a byte.", b"".join(chunks),
        deflate_in_blocks(chunks, zlib.Z_FIXED))
    a = b"Part one is fixed Huffman. Part one is fixed Huffman.\n"
    b = b"Part two is a stored block.\n"
    c = b"Part three is fixed Huffman again, after part two is a stored block.\n"
    # A sync flush ends the fixed block(s) and appends an empty stored block, leaving the stream
    # byte-aligned. Part three is compressed with parts one and two as its preset dictionary,
    # which is exactly the history the decoder will have, so it can refer back to them.
    deflate = (raw_deflate(a, strategy=zlib.Z_FIXED, flush=zlib.Z_SYNC_FLUSH)
               + stored_block(b, final=False)
               + raw_deflate(c, strategy=zlib.Z_FIXED, zdict=a + b))
    add("mixed", s, "Fixed block, empty stored block, stored block, fixed block. The last block "
        "copies from both earlier parts.", a + b + c, deflate)

    # Stage 3: dynamic Huffman
    s = "3: dynamic Huffman"
    data = prose(2_000, seed=3)
    add("dynamic", s, "A single dynamic Huffman block.", data, raw_deflate(data))
    data = prose(300_000, seed=4)
    # memLevel 6 makes zlib end a block every 4,096 symbols instead of every 16,384.
    add("dynamic_multi", s, "300,000 bytes in many dynamic blocks, with matches that reach back "
        "into earlier blocks.", data, raw_deflate(data, mem_level=6))

    return cases


def invalid_cases() -> list[Case]:
    cases = []

    w = BitWriter()
    w.bits(1, 1)
    w.bits(3, 2)
    cases.append(Case("err_bad_btype", "4: errors", "BTYPE=11, which is reserved.", b"",
                      w.getvalue(), "invalid block type"))

    data = b"hello"
    deflate = bytes([1]) + struct.pack("<HH", len(data), len(data)) + data
    cases.append(Case("err_stored_nlen", "4: errors", "Stored block whose NLEN is not the one's "
                      "complement of LEN.", data, deflate, "invalid stored block lengths"))

    w = fixed_block_writer()
    w.fixed_litlen(ord("A"))
    w.fixed_litlen(286)
    w.fixed_litlen(256)
    cases.append(Case("err_length_symbol", "4: errors", "Literal/length symbol 286, which the "
                      "fixed code defines but data must never use.", b"A", w.getvalue(),
                      "invalid literal/length code"))

    w = fixed_block_writer()
    for ch in b"ABC":
        w.fixed_litlen(ch)
    w.fixed_litlen(257)
    w.fixed_distance(30)
    w.fixed_litlen(256)
    cases.append(Case("err_distance_code", "4: errors", "Distance code 30, which the fixed code "
                      "defines but data must never use.", b"ABC", w.getvalue(),
                      "invalid distance code"))

    w = fixed_block_writer()
    w.fixed_litlen(ord("A"))
    w.fixed_litlen(257)  # length 3
    w.fixed_distance(1)  # distance 2, but only 1 byte has been output
    w.fixed_litlen(256)
    cases.append(Case("err_distance_too_far", "4: errors", "Back-reference at distance 2 when "
                      "only 1 byte has been output.", b"AAAA", w.getvalue(),
                      "invalid distance too far back"))

    deflate = raw_deflate(SAMPLE_TEXT, strategy=zlib.Z_FIXED)
    cases.append(Case("err_truncated", "4: errors", "The fixed.gz stream cut in half, with no "
                      "trailer. The input runs out before end-of-block.", SAMPLE_TEXT,
                      deflate[: len(deflate) // 2], "incomplete or truncated stream",
                      trailer=False))

    return cases


def build(case: Case) -> bytes:
    gz = gzip_wrap(case.deflate, case.data, case.name, trailer=case.trailer)
    if case.error is None:
        assert zlib.decompress(gz, 31) == case.data, case.name
    else:
        try:
            zlib.decompress(gz, 31)
        except zlib.error as e:
            assert case.error in str(e), f"{case.name}: zlib said {e!r}"
        else:
            raise AssertionError(f"{case.name}: zlib accepted an invalid stream")
    return gz


def write_suite(outdir: Path):
    outdir.mkdir(parents=True, exist_ok=True)
    cases = valid_cases() + invalid_cases()

    rows = []
    for case in cases:
        gz = build(case)
        (outdir / f"{case.name}.gz").write_bytes(gz)
        if case.error is None:
            expect = f"{len(case.data)} bytes, CRC-32 `{zlib.crc32(case.data):08x}`"
        else:
            expect = f"error: {case.error}"
        rows.append(f"| {case.stage} | `{case.name}.gz` | {case.tests} | {expect} |")
        print(f"{case.name + '.gz':26} {len(gz):7} bytes   {expect}")

    readme = [
        "# DEFLATE test files",
        "",
        "Generated by `python3 tools/gen_test_gzip.py`; regenerate rather than editing by hand.",
        "Every file has the FNAME header field set and MTIME 0. Decompress a valid file with",
        "`gunzip -c testdata/NAME.gz` to see the expected output.",
        "",
        "| Stage | File | What it tests | Expected |",
        "|---|---|---|---|",
        *rows,
        "",
    ]
    (outdir / "README.md").write_text("\n".join(readme))


def write_single(mode: str, data: bytes, out: Path):
    if mode == "fixed":
        deflate = raw_deflate(data, strategy=zlib.Z_FIXED)
    elif mode == "stored":
        deflate = raw_deflate(data, level=0)
    else:
        deflate = raw_deflate(data)
    name = out.name.removesuffix(".gz")
    gz = build(Case(name, "", "", data, deflate))
    got = BTYPE_NAMES[first_btype(deflate)]
    if got != mode:
        raise SystemExit(f"zlib chose a {got} block for this input, not {mode}; "
                         f"try a longer or more varied input")
    out.write_bytes(gz)
    print(f"wrote {out}: {len(data)} bytes -> {len(gz)} bytes (first block: {got})")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--outdir", default="testdata", help="where to write the suite (default: testdata)")
    p.add_argument("--mode", choices=["fixed", "stored", "dynamic"], help="write one file instead")
    p.add_argument("-o", "--output", help="output file for --mode")
    src = p.add_mutually_exclusive_group()
    src.add_argument("--text", help="text to compress (with --mode)")
    src.add_argument("--input", help="file to compress (with --mode)")
    args = p.parse_args()

    if args.mode:
        if not args.output:
            p.error("--mode needs -o OUTPUT")
        if args.input:
            data = Path(args.input).read_bytes()
        else:
            data = args.text.encode() if args.text is not None else SAMPLE_TEXT
        write_single(args.mode, data, Path(args.output))
    else:
        write_suite(Path(args.outdir))


if __name__ == "__main__":
    main()
