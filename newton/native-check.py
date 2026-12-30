#!/usr/bin/env python3
"""Stop if the machine code in a native.ns has what the Einstein emulator runs wrongly.

Usage: native-check.py NATIVE.ns      (newton/native-build.sh runs it)

Einstein runs a signed or 16-bit load or store (LDRSB, LDRSH, LDRH, STRH) on the wrong
registers when its offset is a register: its table of them is indexed without the
registers (TJITGeneric_HalfwordAndSignedDataTransferReg.cpp). With a number for the
offset it is right, and a Newton's processor is right with both. The compiler makes one
out of bytes indexed in a loop, p[2 * n]; walking a pointer through them, p += 2, cures it.
"""
import re
import sys

text = open(sys.argv[1]).read()
for name, code in re.findall(r"// (\w+) as machine code.*?MakeBinaryFromHex\((.*?), 'binary\)", text, re.S):
    code = bytes.fromhex("".join(re.findall(r'"([0-9A-F]+)"', code)))
    for at in range(0, len(code), 4):
        word = int.from_bytes(code[at:at + 4], "big")
        # 000P U0WL Rn Rd 0000 1SH1 Rm, with S and H not both 0 (that is a multiply).
        if word & 0x0E400F90 == 0x00000090 and word & 0x60:
            sys.exit("native-check: %s has a signed or 16-bit load with a register for its offset, at byte %d:"
                     " the Einstein emulator does not run it" % (name, at))
