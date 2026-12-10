#!/usr/bin/env python3
"""Check a WebKit library for degenerate WebCore static-property hash tables.

A WebKit 2.54+ build whose IDL generator ran on a Perl without 64-bit integers
(ivsize 4, e.g. Arch Linux ARM armv7h) emits CompactHashIndex arrays where
nearly every key sits in one chain from slot 0 (see
../patches/0001-bindings-Hasher.pm-32-bit-Perl.patch). This finds the largest table, the 2048-slot
JSDOMWindow index, and prints how many primary slots it uses and its longest
chain.

  healthy  (aarch64 2.54.4-1):  primary-used=583/2048  longest-chain=4
  broken   (armv7h  2.54.4-1):  primary-used=100/2048  longest-chain=578

Usage: webkit-hashtable-scan.py /path/to/libWPEWebKit-2.0.so.1.x [...]
Exit status 1 if any library looks broken.
"""
import array
import sys

N = 2048  # JSDOMWindow table: ceilingToPowerOf2(2 * ~690 keys)


def scan(path):
    data = open(path, "rb").read()
    found = []
    for align in (0, 2):
        n = (len(data) - align) // 4
        a = array.array("h")
        a.frombytes(data[align:align + 4 * n])
        if sys.byteorder != "little":
            a.byteswap()
        val, nxt = a[0::2], a[1::2]
        i = 0
        while i < n:
            j = i
            while j < n and (val[j] == -1 or 0 <= val[j] < 1600) and (nxt[j] == -1 or N <= nxt[j] < 4000):
                j += 1
            length = j - i
            if length >= N:
                used = sum(1 for k in range(i, i + N) if val[k] != -1)
                longest = 0
                for s in range(N):
                    if val[i + s] == -1:
                        continue
                    c, idx, seen = 0, s, set()
                    while idx != -1 and idx not in seen and idx < length:
                        seen.add(idx)
                        c += 1
                        idx = nxt[i + idx]
                    longest = max(longest, c)
                found.append((align + 4 * i, length, used, longest))
            i = j + 1 if j == i else j
    return found


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    bad = False
    for path in sys.argv[1:]:
        tables = sorted(scan(path), key=lambda t: -t[1])
        if not tables:
            print(f"{path}: no 2048-slot CompactHashIndex found")
            continue
        off, length, used, longest = tables[0]
        broken = longest > 32 or used < N // 8
        bad |= broken
        verdict = "BROKEN (32-bit Perl hash collapse)" if broken else "ok"
        print(f"{path}: off=0x{off:x} slots={length} primary-used={used}/{N} longest-chain={longest} -> {verdict}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
