#!/usr/bin/env python3
"""Genereert firmware/nodegraph_nano/nodetypes.h uit shared/nodes.json."""
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pc"))
from protocol import load_spec  # noqa: E402

IO_MACROS = {"din": "NG_NDIN", "dout": "NG_NDOUT", "ain": "NG_NAIN", "aout": "NG_NAOUT"}


def instr_layout(n):
    """Instructie: [op][dst][state-basis?][ingangen...][imm?]. Geeft (lengte, nstate, nin, imm-limiet)."""
    if n["kind"] in ("const", "mc", "virtual", "sub", "port"):
        return 0, 0, 0, 0
    nin = len(n["inputs"])
    imm = n["imm"]
    return 2 + (1 if n["state"] else 0) + nin + (1 if imm else 0) + n["immlen"], n["state"], nin, (0 if not imm else 1)


def main_nano():
    spec = load_spec()
    nodes = [n for n in spec["nodes"] if "nano" in n["targets"]]
    assert [n["id"] for n in nodes] == list(range(len(nodes))), "nano-nodes moeten de eerste id's 0..N-1 zijn"
    assert all(n["cname"].isidentifier() for n in nodes), "cname moet een C-naam zijn"
    names = set()
    for n in nodes:
        for nm in [n["name"]] + n["aliases"]:
            assert nm.lower() not in names, f"dubbele naam {nm}"
            names.add(nm.lower())
    lim = spec["limits"]
    assert 1 <= spec["cell_frac_bits"] <= 15
    assert lim["cells"] <= 255 and lim["prog_bytes"] <= 255 and lim["out_cells"] <= lim["cells"]
    assert lim["meta_bytes"] >= 2 * lim["out_cells"], "meta moet 2 bytes (x, y) per box bevatten"
    image = 9 + lim["prog_bytes"] + 2 * lim["cells"] + lim["meta_bytes"] + 1
    assert image <= lim["nv_bytes"], f"EEPROM-beeld ({image} bytes) past niet in nv_bytes ({lim['nv_bytes']})"
    ram = 2 * lim["cells"] + lim["prog_bytes"] + lim["meta_bytes"] + 64 + 48
    print(f"geschat RAM van de kern: {ram} bytes (+ ca. 180 voor Serial en Arduino); EEPROM-beeld {image} bytes")

    L = [
        "// GENERATED door tools/gen_header.py uit shared/nodes.json - niet met de hand bewerken",
        "#pragma once",
        '#include "ngcompat.h"',
        "",
        f"#define NG_PROTOCOL_VERSION {spec['protocol_version']}",
        f"#define NG_BAUD {spec['baud']}UL",
        f"#define NG_TICK_HZ {spec['tick_hz']}",
        f"#define NG_SHIFT {spec['fixed_shift']}",
        f"#define NG_CELL_FRAC {spec['cell_frac_bits']}      // een cel is een int16 met zoveel bits achter de komma",
        f"#define NG_CS (NG_SHIFT - NG_CELL_FRAC)   // cel <-> Q16.16: schuif zoveel bits",
        f"#define NG_TICK_HZ_MIN {lim['tick_hz_min']}",
        f"#define NG_TICK_HZ_MAX {lim['tick_hz_max']}",
        f"#define NG_MAX_CELLS {lim['cells']}",
        f"#define NG_OUT_CELLS {lim['out_cells']}",
        f"#define NG_MAX_PROG {lim['prog_bytes']}",
        f"#define NG_META_BYTES {lim['meta_bytes']}",
        f"#define NG_NV_BYTES {lim['nv_bytes']}",
    ]
    for key, macro in IO_MACROS.items():
        L.append(f"#define {macro} {spec['io'][key]}")
    L.append("")
    for group, prefix in (("commands", "NG_CMD_"), ("events", "NG_EVT_"), ("errors", "NG_ERR_")):
        for name, val in spec[group].items():
            L.append(f"#define {prefix}{name} {val}")
    L.append("")
    L.append("enum NgNodeType {")
    for n in nodes:
        L.append(f"  NG_{n['cname']} = {n['id']},")
    L.append("};")
    L.append(f"#define NG_NTYPES {len(nodes)}")
    L.append("")

    lay = [instr_layout(n) for n in nodes]
    L.append("// instructielengte in bytes; 0 = geen instructie (const), mag niet in een programma voorkomen")
    L.append("static const uint8_t NG_ILEN[NG_NTYPES] PROGMEM = {" + ", ".join(str(x[0]) for x in lay) + "};")
    L.append("// aantal toestandscellen")
    L.append("static const uint8_t NG_NSTATE[NG_NTYPES] PROGMEM = {" + ", ".join(str(x[1]) for x in lay) + "};")
    L.append("// aantal ingangsoperanden (celadressen)")
    L.append("static const uint8_t NG_NIN[NG_NTYPES] PROGMEM = {" + ", ".join(str(x[2]) for x in lay) + "};")
    lims = []
    for n in nodes:
        imm = n["imm"]
        lims.append(IO_MACROS[imm["io"]] if imm else "0")
    L.append("// grens voor de directe byte aan het eind van de instructie (0 = geen)")
    L.append("static const uint8_t NG_IMMLIM[NG_NTYPES] PROGMEM = {" + ", ".join(lims) + "};")
    L.append("")
    crc = []
    for i in range(256):
        c = i
        for _ in range(8):
            c = ((c << 1) ^ 0x07) & 0xFF if c & 0x80 else (c << 1) & 0xFF
        crc.append(c)
    L.append("// CRC-8 (poly 0x07) per byte: een tabel is veel sneller dan bit voor bit op een AVR")
    L.append("static const uint8_t NG_CRC8[256] PROGMEM = {" + ", ".join(str(v) for v in crc) + "};")
    L.append("")
    L.append("// sinustabel, een periode in 256 stappen plus een om te interpoleren (Q15)")
    sin = [int(round(32767 * math.sin(2 * math.pi * i / 256))) for i in range(256)]
    sin.append(sin[0])
    L.append("static const int16_t NG_SINTAB[257] PROGMEM = {" + ", ".join(str(v) for v in sin) + "};")
    L.append("")

    out = ROOT / "firmware" / "nodegraph_nano" / "nodetypes.h"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(L) + "\n", encoding="utf-8")
    print("geschreven:", out, f"({len(nodes)} nodetypes)")


DAISY_IO = {"adc": "NG_NADC", "dac": "NG_NDAC"}


def main_daisy():
    """Genereert daisy/NodeGraph/ng_types.h: alle nodetypes (id's als in nodes.json); wat niet voor de Daisy is krijgt lengte 0."""
    spec = load_spec()
    nodes = spec["nodes"]
    d = spec["daisy"]
    lim = d["limits"]
    assert [n["id"] for n in nodes] == list(range(len(nodes)))
    assert lim["cells"] <= 255 and lim["out_cells"] <= 127 and lim["out_cells"] <= lim["cells"], "mc-verwijzingen >= 128 zijn voor virtuele boxes"
    assert lim["meta_bytes"] >= 2 * lim["out_cells"] and lim["prog_bytes"] <= 65535 and lim["meta_bytes"] <= 65535   # u16 offsets in het protocol
    L = [
        "// GENERATED door tools/gen_header.py uit shared/nodes.json - niet met de hand bewerken",
        "#pragma once",
        "#include <stdint.h>",
        "",
        f"#define NG_PROTOCOL_VERSION {d['protocol_version']}",
        f"#define NG_DEFAULT_SAMPLE_RATE {d['sample_rate']}",
        f"#define NG_REPORT_HZ {d['report_hz']}",
        f"#define NG_MAX_CELLS {lim['cells']}",
        f"#define NG_OUT_CELLS {lim['out_cells']}",
        f"#define NG_MAX_PROG {lim['prog_bytes']}",
        f"#define NG_META_BYTES {lim['meta_bytes']}",
        f"#define NG_POOL_FLOATS {lim['pool_floats']}",
        f"#define NG_NBUF {lim['buffers']}",
        f"#define NG_NADC {spec['io']['adc']}",
        f"#define NG_NDAC {spec['io']['dac']}",
    ]
    for group, prefix in (("commands", "NG_CMD_"), ("events", "NG_EVT_"), ("errors", "NG_ERR_")):
        for name, val in spec[group].items():
            L.append(f"#define {prefix}{name} {val}")
    L += ["", "enum NgNodeType {"] + [f"  NG_{n['cname']} = {n['id']}," for n in nodes] + ["};", f"#define NG_NTYPES {len(nodes)}", ""]
    on = [("daisy" in n["targets"]) for n in nodes]
    lay = [instr_layout(n) if on[i] else (0, 0, 0, 0) for i, n in enumerate(nodes)]
    L.append("static const uint8_t NG_ILEN[NG_NTYPES] = {" + ", ".join(str(x[0]) for x in lay) + "};")
    L.append("static const uint8_t NG_NSTATE[NG_NTYPES] = {" + ", ".join(str(x[1]) for x in lay) + "};")
    L.append("static const uint8_t NG_NIN[NG_NTYPES] = {" + ", ".join(str(x[2]) for x in lay) + "};")
    L.append("static const uint8_t NG_IMMLIM[NG_NTYPES] = {" + ", ".join(DAISY_IO[n["imm"]["io"]] if (n["imm"] and on[i]) else "0" for i, n in enumerate(nodes)) + "};")
    L.append("// aantal uitgangscellen (dst, dst+1, ...): 1, of meer bij een node met meerdere uitgangen (midi.in)")
    L.append("static const uint8_t NG_NOUT[NG_NTYPES] = {" + ", ".join(str(max(1, len(n["outs"]))) for n in nodes) + "};")
    nb = (len(nodes) + 7) // 8
    bm = [sum(1 << k for k in range(8) if 8 * b + k < len(nodes) and on[8 * b + k]) for b in range(nb)]
    L.append("// PONG: welke nodetypes deze firmware kent (bitmap, bit i = type i)")
    L.append(f"#define NG_BITMAP_BYTES {nb}")
    L.append("static const uint8_t NG_SUPPORTED[NG_BITMAP_BYTES] = {" + ", ".join(str(b) for b in bm) + "};")
    out = ROOT / "daisy" / "NodeGraph" / "ng_types.h"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(L) + "\n", encoding="utf-8")
    print("geschreven:", out, f"({len(nodes)} nodetypes, {sum(on)} voor de Daisy)")


def main():
    main_nano()
    main_daisy()


if __name__ == "__main__":
    main()
