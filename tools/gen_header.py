#!/usr/bin/env python3
"""Genereert core/ng_types.h uit shared/nodes.json."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "editor"))
from protocol import load_spec  # noqa: E402

def instr_layout(n):
    """Instructie: [op][dst][state-basis?][ingangen...][imm?]. Geeft (lengte, nstate, nin, imm-limiet)."""
    if n["kind"] in ("const", "mc", "virtual", "sub", "port"):
        return 0, 0, 0, 0
    nin = len(n["inputs"])
    imm = n["imm"]
    return 2 + (1 if n["state"] else 0) + nin + (1 if imm else 0) + n["immlen"], n["state"], nin, (0 if not imm else 1)

DAISY_IO = {"adc": "NG_NADC", "dac": "NG_NDAC"}

def main_daisy():
    """Genereert core/ng_types.h: alle nodetypes (id's als in nodes.json); wat niet voor de Daisy is krijgt lengte 0."""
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
    out = ROOT / "core" / "ng_types.h"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(L) + "\n", encoding="utf-8")
    print("geschreven:", out, f"({len(nodes)} nodetypes, {sum(on)} voor de Daisy)")

def main():
    main_daisy()

if __name__ == "__main__":
    main()
