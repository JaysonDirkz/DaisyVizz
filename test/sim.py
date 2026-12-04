"""Hulpmiddelen voor tests: C++-kern als subproces + referentie-implementatie in Python."""
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pc"))

import protocol as proto  # noqa: E402


class Harness:
    def __init__(self):
        exe = Path(tempfile.mkdtemp()) / "harness"
        fw = ROOT / "firmware" / "nodegraph_nano"
        subprocess.run(["g++", "-std=c++11", "-O1", "-Wall", "-I", str(fw), "-o", str(exe),
                        str(ROOT / "test" / "harness.cpp"), str(fw / "ngcore.cpp")], check=True)
        self.p = subprocess.Popen([str(exe)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        self.parser = proto.FrameParser()
        self.events, self.dout, self.aout = [], [], []
        self.cells, self.plen = [0] * proto.SPEC["limits"]["cells"], 0
        self.nvw, self.booted, self.hz = 0, None, 1000

    def cmd(self, line):
        """Stuur een commando plus een V; verwerk uitvoer tot en met PLEN. Geeft alle cellen terug."""
        self.p.stdin.write(line + "\nV\n")
        self.p.stdin.flush()
        while True:
            out = self.p.stdout.readline().strip()
            if out.startswith("VAL"):
                self.cells = [int(x) * (1 << CS) for x in out.split()[1:]]    # ruwe int16-cellen als Q16.16-waarde
            elif out.startswith("NVW"):
                self.nvw = int(out.split()[1])
            elif out.startswith("BOOT"):
                self.booted = bool(int(out.split()[1]))
            elif out.startswith("PLEN"):
                self.plen = int(out.split()[1])
                return self.cells
            elif out.startswith("TX "):
                for c, pl in self.parser.feed(bytes.fromhex(out[3:])):
                    self.events.append((c, pl))
            elif out.startswith("DOUT"):
                self.dout.append(tuple(int(x) for x in out.split()[1:]))
            elif out.startswith("AOUT"):
                self.aout.append(tuple(int(x) for x in out.split()[1:]))
            elif out.startswith("HZ"):
                self.hz = int(out.split()[1])
            elif out == "":
                raise RuntimeError("harnas gestopt")

    def send(self, frame):
        return self.cmd("F " + frame.hex())

    def send_all(self, frames):
        for f in frames:
            self.send(f)
        return self.cells

    def tick(self, n=1):
        return self.cmd(f"T {n}")

    def errors(self):
        return [proto.decode_error(pl) for c, pl in self.events if c == proto.EVT["ERROR"]]

    def of(self, evt):
        return [pl for c, pl in self.events if c == proto.EVT[evt]]

    def close(self):
        self.p.stdin.close()
        self.p.wait(timeout=5)


# ---- referentie-implementatie (spiegelt ngcore.cpp met Python-ints) -----------------------------
ONE = 1 << 16
CS = 16 - proto.SPEC["cell_frac_bits"]
I32MIN, I32MAX = -(1 << 31), (1 << 31) - 1
SIN = [int(round(32767 * __import__("math").sin(2 * __import__("math").pi * i / 256))) for i in range(256)]
SIN.append(SIN[0])
PH_MUL = proto.ph_mul(proto.SPEC["tick_hz"])


def sat(v):
    return max(I32MIN, min(I32MAX, v))


def pk(v):
    """Q16.16-waarde -> ruwe int16-cel (afgerond, verzadigend), zoals pk16 in de firmware."""
    r = (v >> CS) + ((v >> (CS - 1)) & 1)
    return max(-32768, min(32767, r))


def Q(v):
    """Wat een cel van een waarde maakt: afronden op de celresolutie, verzadigend, terug naar Q16.16."""
    return pk(v) * (1 << CS)


def s32(v):
    v &= 0xFFFFFFFF
    return v - (1 << 32) if v & 0x80000000 else v


def cdiv(a, b):
    q = abs(a) // abs(b)
    return q if (a < 0) == (b < 0) else -q


def crem(a, b):
    return a - b * cdiv(a, b)


def clipv(x, lo, hi):
    if x < lo:
        x = lo
    if x > hi:
        x = hi
    return x


def f(b):
    return ONE if b else 0


def ref_op(cname, i, st, env=None):
    """Een tick van een node. i = ingangswaarden, st = lijst toestandscellen. Geeft (uit, st)."""
    st = list(st)
    a = i[0] if len(i) > 0 else 0
    b = i[1] if len(i) > 1 else 0
    if cname == "ADD": return sat(a + b), st
    if cname == "SUB": return sat(a - b), st
    if cname == "MUL": return sat((a * b) >> 16), st
    if cname == "DIV": return (0 if b == 0 else sat(cdiv(a * ONE, b))), st
    if cname == "MOD": return (0 if b in (0, -1) else crem(a, b)), st
    if cname == "NEG": return sat(-a), st
    if cname == "ABS": return sat(abs(a)), st
    if cname == "EQ": return f(a == b), st
    if cname == "NE": return f(a != b), st
    if cname == "LT": return f(a < b), st
    if cname == "GT": return f(a > b), st
    if cname == "LE": return f(a <= b), st
    if cname == "GE": return f(a >= b), st
    if cname == "LAND": return f(a != 0 and b != 0), st
    if cname == "LOR": return f(a != 0 or b != 0), st
    if cname == "LNOT": return f(a == 0), st
    if cname == "BAND": return s32(((a >> 16) & (b >> 16)) * ONE), st
    if cname == "BOR": return s32(((a >> 16) | (b >> 16)) * ONE), st
    if cname == "BXOR": return s32(((a >> 16) ^ (b >> 16)) * ONE), st
    if cname == "BNOT": return s32((~(a >> 16)) * ONE), st
    if cname == "SHL": return sat((a >> 16) * (1 << clipv(b >> 16, 0, 15)) * ONE), st
    if cname == "SHR": return s32(((a >> 16) >> clipv(b >> 16, 0, 15)) * ONE), st
    if cname == "SEL": return (i[1] if a != 0 else i[2]), st
    if cname == "MIN": return min(a, b), st
    if cname == "MAX": return max(a, b), st
    if cname == "CLIP": return clipv(a, i[1], i[2]), st
    if cname == "WRAP":
        r = i[2] - i[1]
        if r <= 0: return i[1], st
        return i[1] + (a - i[1]) % r, st            # Python-% is al "floored"; in C is dit omgebouwd naar hetzelfde
    if cname == "FOLD":
        r = i[2] - i[1]
        if r <= 0: return i[1], st
        t = (a - i[1]) % (2 * r)
        if t > r: t = 2 * r - t
        return i[1] + t, st
    if cname == "MAP":
        din = sat(i[2] - i[1])
        if din == 0: return i[3], st
        dx, dout = sat(a - i[1]), sat(i[4] - i[3])
        return sat(i[3] + cdiv(dx * dout, din)), st
    if cname == "SLIDE":
        y = st[0]
        sl = i[1] if a > y else i[2]
        if sl <= ONE or a == y:
            y = a
        else:
            n = abs(a - y)
            q = n * ONE // sl
            q = max(q, 1 << CS)
            q = min(q, n)
            y = y + q if a > y else y - q
        return Q(y), [Q(y)]
    if cname == "Z": return a, st
    if cname == "DELTA": return sat(a - st[0]), [Q(a)]
    if cname == "CHANGE": return (ONE if a > st[0] else (-ONE if a < st[0] else 0)), [Q(a)]
    if cname == "COUNTER":
        c, r = st[0], i[2] - i[1]
        if r <= 0: c = i[1]
        elif c < i[1] or c >= i[2]: c = i[1] + (c - i[1]) % r
        return c, [Q(sat(c + a))]
    if cname == "ACC":
        v = Q(clipv(sat(st[0] + a), i[1], i[2]))
        return v, [v]
    if cname in ("NUM", "SLIDER"):
        return a, st
    if cname == "LATCH":
        cur = b > 0
        h = Q(a) if (cur and st[1] == 0) else st[0]
        return h, [h, 1 if cur else 0]
    if cname in ("PHASOR", "LFO"):
        ph = (st[0] + s32((a * PH_MUL) >> 16)) & 0xFFFFFFFF
        q = ph >> 16
        out = q if cname == "PHASOR" else (q * 2 if q < 32768 else (65535 - q) * 2)
        return out, [s32(ph)]
    if cname == "SIN":
        p = a & 0xFFFF
        idx, fr = p >> 8, p & 255
        v = SIN[idx] + (((SIN[idx + 1] - SIN[idx]) * fr) >> 8)
        return v * 2, st
    raise KeyError(cname)
