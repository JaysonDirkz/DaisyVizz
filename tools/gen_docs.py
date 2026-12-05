#!/usr/bin/env python3
"""Genereert NODES.md (overzicht van alle nodes) uit shared/nodes.json."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "editor"))
from protocol import load_spec  # noqa: E402


def fmt(v):
    return f"{v:g}" if isinstance(v, float) else str(v)


def main():
    spec = load_spec()
    L = ["# Nodes", "", "Gegenereerd door `tools/gen_docs.py` uit `shared/nodes.json`; niet met de hand bewerken.", "",
         "Typ de naam met eventuele argumenten in een box, bijvoorbeeld `clip 0 1` of `+ 3`. Argumenten staan tussen haakjes met hun",
         "standaardwaarde; een ingang waar een draad op zit negeert zijn argument. Ingangen zonder argument staan op 0.", "",
         "Nodes met *(editor)* bestaan alleen in de editor; de MCU ziet hun inhoud als gewone boxes.", "",
         "| naam | ook | ingangen (argument = standaard) | beschrijving |", "|---|---|---|---|"]
    for n in spec["nodes"]:
        ins = []
        for i in n["inputs"]:
            ins.append(f"{i['name']}" + (f" = {fmt(i['default'])}" if i["arg"] else ""))
        if n["kind"] == "const":
            ins += [f"{a['name']} = {fmt(a['default'])}" for a in n["args"]]
        if n["imm"]:
            ins.append(f"{n['imm']['name']} = {fmt(n['imm']['default'])} (vast nummer)")
        also = ", ".join(f"`{a}`" for a in n["aliases"])
        doc = n["doc"] + (" *(editor)*" if "pc" in n["targets"] else "")
        if n["outs"]:                                   # meerdere uitgangen: van links naar rechts
            doc += ". Uitgangen: " + "; ".join(f"{k + 1} `{o['name']}`: {o['doc']}" for k, o in enumerate(n["outs"]))
        L.append(f"| `{n['name']}` | {also} | {', '.join(ins)} | {doc} |")
    L.append("")
    L.append("Alle waarden zijn float32; de graph draait per sample (samplerate, standaard 48 kHz), dus `z` is een sample vertraging en `phasor`/`lfo`/`sin` "
             "werken in Hz van het audiosignaal. Audio-ingangen `adc` en -uitgangen `dac` zijn -1..1. Waar = 1, onwaar = 0; elke waarde ongelijk aan 0 is waar. MIDI-kanalen zijn 0..15, "
             "`midi.pitch` is een nootnummer (gebruik `mtof` voor Hz), `midi.cc`/`midi.vel` zijn 0..1, `midi.bend` is -1..1.")
    (ROOT / "NODES.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print("geschreven: NODES.md")


if __name__ == "__main__":
    main()
