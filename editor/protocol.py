"""Framing en berichten tussen PC en MCU (protocol versie 6 = Arduino Nano, 7 = Daisy Seed).

Frame op de draad:  COBS( cmd | payload | crc8 ) + 0x00
CRC-8: polynoom 0x07, startwaarde 0, over cmd+payload. Alle getallen little-endian.
v6: celwaarden zijn int16 in vaste komma (Q8.8), offsets/lengtes een byte. v7: celwaarden zijn float32, offsets/lengtes u16
(zie `Fmt`); de PC kiest het formaat met set_version() zodra PONG binnenkomt. Daisy kent ook LEARN (MIDI-learn) en LEARNED.

PC -> MCU:  PING, RESET, SETTINGS(tick_hz, cells_div), MEM_WRITE(addr, n, n x int16), PROG_WRITE(offset, bytes), PROG_COMMIT(len, watch_n),
            SAVE (naar EEPROM), META_WRITE(offset, bytes) (ondoorzichtige PC-gegevens, o.a. posities), DUMP
MCU -> PC:  PONG, ERROR(code, detail), STATS, CELLS(first, n, n x int16), COMMITTED(len), SAVED, DUMP(kind, ...)
"""
import json
import struct
import sys
from pathlib import Path

# in de .exe (PyInstaller) staat nodes.json in de uitgepakte bundel, anders in ../shared
_ROOT = Path(sys._MEIPASS) if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
SPEC_PATH = _ROOT / "shared" / "nodes.json"


def load_spec(path=SPEC_PATH):
    """Leest nodes.json en vult standaardwaarden in, zodat de rest van de code ze niet hoeft te controleren."""
    spec = json.loads(Path(path).read_text(encoding="utf-8"))
    for n in spec["nodes"]:
        n.setdefault("aliases", [])
        n.setdefault("targets", ["nano", "daisy"])   # op welke MCU-firmware de node bestaat
        n.setdefault("kind", "op")          # "op", "const" (geen instructie, waarde in een cel), "delay" (instructie aan het eind van de tick)
        n.setdefault("args", [n["arg"]] if "arg" in n else [])   # argumenten van een const-achtige box
        n.setdefault("imm", None)
        n.setdefault("state", 0)
        n.setdefault("strs", [])            # leidende tekstargumenten (bijv. buffernaam, modus)
        n.setdefault("nums", [])            # extra getalargumenten die de compiler zelf verwerkt (geen ingang)
        n.setdefault("immlen", 0)           # extra ruwe bytes achter de instructie
        n.setdefault("outs", [])            # meerdere uitgangen (midi.in): elk een eigen cel, dst, dst+1, ...
        for i in n["inputs"]:
            i.setdefault("arg", False)
    return spec


SPEC = load_spec()
CMD = SPEC["commands"]
EVT = SPEC["events"]
ERR = SPEC["errors"]
ERR_NAMES = {v: k for k, v in ERR.items()}


def crc8(data: bytes) -> int:
    crc = 0
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = ((crc << 1) ^ 0x07) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


def cobs_encode(data: bytes) -> bytes:
    out = bytearray([0])
    code_idx, code = 0, 1
    for b in data:
        if b == 0:
            out[code_idx] = code
            code_idx, code = len(out), 1
            out.append(0)
        else:
            out.append(b)
            code += 1
            if code == 0xFF:
                out[code_idx] = code
                code_idx, code = len(out), 1
                out.append(0)
    out[code_idx] = code
    return bytes(out)


def cobs_decode(data: bytes) -> bytes:
    out = bytearray()
    r, n = 0, len(data)
    if n == 0:
        raise ValueError("leeg COBS-frame")
    while r < n:
        code = data[r]
        r += 1
        if code == 0:
            raise ValueError("nul in COBS-frame")
        k = code - 1
        if r + k > n:
            raise ValueError("COBS-frame te kort")
        out += data[r:r + k]
        r += k
        if code != 0xFF and r < n:
            out.append(0)
    return bytes(out)


def encode_frame(cmd: int, payload: bytes = b"") -> bytes:
    body = bytes([cmd]) + payload
    body += bytes([crc8(body)])
    return cobs_encode(body) + b"\x00"


class FrameParser:
    """Voer ruwe bytes in; krijg (cmd, payload)-tuples terug. Slechte frames worden geteld."""

    def __init__(self):
        self.buf = bytearray()
        self.bad_frames = 0

    def feed(self, data: bytes):
        frames = []
        for b in data:
            if b != 0:
                self.buf.append(b)
                continue
            if not self.buf:
                continue
            raw, self.buf = bytes(self.buf), bytearray()
            try:
                body = cobs_decode(raw)
            except ValueError:
                self.bad_frames += 1
                continue
            if len(body) < 2 or crc8(body[:-1]) != body[-1]:
                self.bad_frames += 1
                continue
            frames.append((body[0], body[1:-1]))
        return frames


# ---- waardeformaat per doel -------------------------------------------------------
class Fmt:
    """Hoe celwaarden en lengtes over de draad gaan. v6 (Nano): int16 Q8.8, bytes als offset. v7 (Daisy): float32, u16 offsets."""

    def __init__(self, version):
        self.version = version
        self.float = version >= 7
        self.off = 2 if self.float else 1                  # bytes per programma-/meta-offset en -lengte
        self.csize = 4 if self.float else 2                # bytes per celwaarde
        self.cfmt = "f" if self.float else "h"
        self.frac = SPEC["cell_frac_bits"]
        if self.float:
            self.mem_write_max, self.cells_chunk, self.prog_chunk, self.meta_chunk = 16, 16, 64, 64
        else:
            self.mem_write_max, self.cells_chunk, self.prog_chunk, self.meta_chunk = 24, 16, 48, 32

    def to_raw(self, value):
        """Gebruikerswaarde -> celwaarde (v6: verzadigende int16 met frac bits; v7: float32)."""
        if self.float:
            return struct.unpack("<f", struct.pack("<f", max(-3.4e38, min(3.4e38, float(value)))))[0]
        return max(-(1 << 15), min((1 << 15) - 1, int(round(float(value) * (1 << self.frac)))))

    def from_raw(self, raw):
        return float(raw) if self.float else raw / (1 << self.frac)

    def off_bytes(self, v):
        return int(v).to_bytes(self.off, "little")

    def off_at(self, b, i=0):
        return int.from_bytes(bytes(b[i:i + self.off]), "little")


FMT6, FMT7 = Fmt(6), Fmt(7)
FMT = FMT6                                                 # het formaat van de verbonden MCU (de PC praat met een tegelijk)


def set_version(version):
    """Kies het protocol van de verbonden MCU (uit PONG); v6 = Nano, v7 = Daisy."""
    global FMT, MEM_WRITE_MAX, PROG_CHUNK, CELLS_CHUNK, META_CHUNK
    FMT = FMT7 if version >= 7 else FMT6
    MEM_WRITE_MAX, PROG_CHUNK, CELLS_CHUNK, META_CHUNK = FMT.mem_write_max, FMT.prog_chunk, FMT.cells_chunk, FMT.meta_chunk
    return FMT


MEM_WRITE_MAX = FMT.mem_write_max   # cellen per MEM_WRITE-frame
PROG_CHUNK = FMT.prog_chunk         # bytes per PROG_WRITE-frame
CELLS_CHUNK = FMT.cells_chunk       # cellen per CELLS-bericht
META_CHUNK = FMT.meta_chunk


# ---- PC -> MCU ----------------------------------------------------------------
def msg_mem_write(addr: int, values) -> bytes:
    values = list(values)
    assert 1 <= len(values) <= MEM_WRITE_MAX
    return encode_frame(CMD["MEM_WRITE"], struct.pack(f"<BB{len(values)}{FMT.cfmt}", addr, len(values), *values))


def msg_prog_write(offset: int, data: bytes) -> bytes:
    assert 1 <= len(data) <= PROG_CHUNK
    return encode_frame(CMD["PROG_WRITE"], FMT.off_bytes(offset) + bytes(data))


def msg_prog_commit(length: int, watch_n: int) -> bytes:
    return encode_frame(CMD["PROG_COMMIT"], FMT.off_bytes(length) + bytes([watch_n]))


def msg_save() -> bytes:
    return encode_frame(CMD["SAVE"])


def msg_meta_write(offset: int, data: bytes) -> bytes:
    assert 1 <= len(data) <= META_CHUNK
    return encode_frame(CMD["META_WRITE"], FMT.off_bytes(offset) + bytes(data))


def msg_learn(on: bool, nrpn: bool = False) -> bytes:
    """Zet MIDI-learn aan: het eerstvolgende MIDI-bericht komt terug als LEARNED (alleen Daisy).
    nrpn: wacht alleen op een NRPN (CC 99/98 met daarna CC 6 of 38); losse CC's, noten en bends tellen dan niet."""
    return encode_frame(CMD["LEARN"], bytes([(2 if nrpn else 1) if on else 0]))


def ph_mul(tick_hz: int) -> int:
    """Fase-increment per tick voor 1 Hz: 2^32 / tick_hz, afgerond (de firmware rekent hetzelfde uit)."""
    return (2 ** 32 + tick_hz // 2) // tick_hz


def msg_settings(tick_hz: int, cells_div: int) -> bytes:
    return encode_frame(CMD["SETTINGS"], struct.pack("<HH", tick_hz, cells_div))


def msg_dump() -> bytes:
    return encode_frame(CMD["DUMP"])


def msg_reset() -> bytes:
    return encode_frame(CMD["RESET"])


def msg_ping() -> bytes:
    return encode_frame(CMD["PING"])


# ---- MCU -> PC ----------------------------------------------------------------
def decode_cells(payload: bytes, fmt=None):
    fmt = fmt or FMT
    first, n = payload[0], payload[1]
    return first, list(struct.unpack_from(f"<{n}{fmt.cfmt}", payload, 2))


def decode_error(payload: bytes):
    return ERR_NAMES.get(payload[0], f"CODE_{payload[0]}"), payload[1]


def decode_stats(payload: bytes):
    blocksize = 0
    if payload[0] >= 7:
        ver, overruns, max_load_us, prog_len = struct.unpack("<BHHH", payload[:7])
        if len(payload) >= 9:
            blocksize = struct.unpack("<H", payload[7:9])[0]
    else:
        ver, overruns, max_load_us, prog_len = struct.unpack("<BHHB", payload[:6])
    return {"version": ver, "overruns": overruns, "max_load_us": max_load_us, "prog_len": prog_len, "blocksize": blocksize}


def decode_activity(payload: bytes):
    """ACTIVITY (Daisy): piek (0..255) van 10 ingangen en 10 uitgangen, het aantal MIDI-berichten in/uit sinds het vorige bericht,
    en (nieuwere firmware) het laatst ontvangen MIDI-bericht (status, d1, d2) met een volgnummer dat bij elk bericht ophoogt."""
    if len(payload) < 22:
        raise ValueError("ACTIVITY te kort")
    a = {"in": list(payload[:10]), "out": list(payload[10:20]), "midi_in": payload[20], "midi_out": payload[21]}
    if len(payload) >= 26:
        a["last"], a["last_seq"] = tuple(payload[22:25]), payload[25]
    return a


def decode_pong(payload: bytes):
    ver = payload[0]
    if ver >= 7:
        # ver, cells, out_cells, ntypes | prog_bytes u16, meta_bytes u16 | bitmap | prog_len u16, report_hz u16, cells_div u16, sample_rate u32, flags
        cells, out_cells, ntypes, prog_bytes, meta_bytes = struct.unpack_from("<BBBHH", payload, 1)
        nb = (ntypes + 7) // 8
        caps = {i for i in range(ntypes) if payload[8 + i // 8] >> (i % 8) & 1}
        prog_len, hz, div, sr, flags = struct.unpack_from("<HHHIB", payload, 8 + nb)
        return {"version": ver, "cells": cells, "out_cells": out_cells, "prog_bytes": prog_bytes, "meta_bytes": meta_bytes,
                "ntypes": ntypes, "supported": caps, "prog_len": prog_len, "tick_hz": hz, "cells_div": div,
                "sample_rate": sr, "flags": flags}
    ver, cells, out_cells, prog_bytes, ntypes = payload[:5]
    nb = (ntypes + 7) // 8
    caps = {i for i in range(ntypes) if payload[5 + i // 8] >> (i % 8) & 1}
    return {"version": ver, "cells": cells, "out_cells": out_cells, "prog_bytes": prog_bytes, "meta_bytes": SPEC["limits"]["meta_bytes"],
            "ntypes": ntypes, "supported": caps, "prog_len": payload[5 + nb],
            "tick_hz": struct.unpack_from("<H", payload, 6 + nb)[0],
            "cells_div": struct.unpack_from("<H", payload, 8 + nb)[0]}


def decode_learned(payload: bytes):
    """-> (soort, kanaal, nummer): soort 0 = controller, 1 = noot, 2 = pitch bend, 3 = NRPN; nummer = cc/nootnummer
    (0 bij bend), bij NRPN 0..16383 uit twee bytes (MSB, LSB: het bericht is dan 4 bytes lang)."""
    if payload[0] == 3 and len(payload) >= 4:
        return 3, payload[1], (payload[2] << 7) | payload[3]
    return payload[0], payload[1], payload[2]


def decode_committed(payload: bytes, fmt=None):
    fmt = fmt or FMT
    return fmt.off_at(payload) if payload else 0


DUMP_HEAD, DUMP_PROG, DUMP_CELLS, DUMP_META, DUMP_END = range(5)


def decode_dump(payload: bytes, fmt=None):
    """-> (soort, gegevens). HEAD: (plen, watch); PROG/META: (offset, bytes); CELLS: (eerste, [waarden]); END: None."""
    fmt = fmt or FMT
    kind, o = payload[0], fmt.off
    if kind == DUMP_HEAD:
        return kind, (fmt.off_at(payload, 1), payload[1 + o])
    if kind in (DUMP_PROG, DUMP_META):
        return kind, (fmt.off_at(payload, 1), bytes(payload[1 + o:]))
    if kind == DUMP_CELLS:
        n = payload[2]
        return kind, (payload[1], list(struct.unpack_from(f"<{n}{fmt.cfmt}", payload, 3)))
    return kind, None
