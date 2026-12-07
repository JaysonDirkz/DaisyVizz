"""Tests voor de DaisySP-nodes: de echte C++-kern met DaisySP (-DNG_DAISYSP) gestuurd met de echte Python-compiler.
Draaien:  python3 test/test_daisysp.py   (DaisySP: $DAISYSP_DIR, of een clone naast deze repository)
"""
import math
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sim7 import Harness7, daisysp_dir, f32, SR                    # noqa: E402
import protocol as proto                                             # noqa: E402
from compiler import Graph, GraphError, Device, LOOKUP, TYPES        # noqa: E402
from test_daisy import connect, get_dump                             # noqa: E402

PASS = FAIL = 0
DSP = [n for n in proto.SPEC["nodes"] if n.get("dsp")]


def ok(name, cond, info=""):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        print(f"FAIL: {name} {info}")


def load(h, g):
    h.send(proto.msg_reset())
    dev, _ = connect(h)
    c = dev.compile(g)
    h.events.clear()
    h.send_all(dev.frames(c))
    return dev, c


def finite(xs):
    return all(math.isfinite(x) for x in xs)


# ---- zonder DaisySP ------------------------------------------------------------------------------------------
def test_without_daisysp():
    h = Harness7(dsp=False)
    dev, pong = connect(h)
    ok("zonder NG_DAISYSP: PONG meldt geen DaisySP-nodes", not set(pong["supported"]) & {n["id"] for n in DSP})
    g = Graph(); g.add_node("osc")
    try:
        dev.compile(g)
        ok("zonder NG_DAISYSP: editor weigert osc", False)
    except GraphError as e:
        ok("zonder NG_DAISYSP: editor weigert osc", "kent 'osc' niet" in str(e), str(e))
    # een programma met een DaisySP-instructie (zoals een oude of verkeerde editor het zou sturen) wordt geweigerd
    dev.supported = None
    c = dev.compile(g)
    h.events.clear()
    h.send_all(dev.frames(c))
    ok("zonder NG_DAISYSP: firmware weigert het programma (BAD_OP)", any(e[0] == "BAD_OP" for e in h.errors()), str(h.errors()))
    h.close()


# ---- elke node draait ----------------------------------------------------------------------------------------------
EXCITE = {"in": "sig", "a": "sig", "b": "sig", "trig": "pulse", "gate": "gate", "rec": "none", "clear": "none", "sync": "none"}
FAST = {"metro": [50], "smoothrand": [50], "delay": [100], "pitchshift": [7, 256]}   # zodat er binnen 0,064 s iets gebeurt


def test_every_node(h):
    dev, pong = connect(h)
    ok("PONG: alle DaisySP-nodes ondersteund", {n["id"] for n in DSP} <= set(pong["supported"]))
    sig = [f32(0.5 * math.sin(2 * math.pi * 220 * i / SR) + (0.3 if i == 0 else 0.0)) for i in range(64)]
    pulse = [1.0] + [0.0] * 63
    gate = [1.0] * 32 + [0.0] * 32
    silent = {"looper", "granular"}                     # zonder gevulde buffer: stil
    for spec in DSP:
        g = Graph()
        if spec["strs"]:
            g.add_node("buffer", ["b", 4800])
            op = g.add_node(spec["name"], ["b"])
        else:
            op = g.add_node(spec["name"], FAST.get(spec["name"], []))
        for k, inp in enumerate(spec["inputs"]):
            kind = EXCITE.get(inp["name"])
            if kind in ("sig", "pulse", "gate"):
                a = g.add_node("adc", [k])
                g.connect(a, op, k)
        nout = max(1, len(spec["outs"]))
        for o in range(nout):
            g.connect(op, g.add_node("dac", [o]), 0, o)
        try:
            dev, c = load(h, g)
        except GraphError as e:
            ok(f"{spec['name']}: compileert", False, str(e))
            continue
        ok(f"{spec['name']}: geen fout van de MCU", not h.errors(), str(h.errors()))
        for k, inp in enumerate(spec["inputs"]):
            kind = EXCITE.get(inp["name"])
            if kind:
                h.adc(k, {"sig": sig, "pulse": pulse, "gate": gate}.get(kind, [0.0]))
        outs = [[] for _ in range(nout)]
        for _ in range(48):                              # 0,064 s
            r = h.run(64)
            for o in range(nout):
                outs[o] += r[o]
        for k in range(10):
            h.adc(k, [0.0])
        ok(f"{spec['name']}: alle uitgangen eindig en begrensd", all(finite(x) and max(abs(v) for v in x) < 100 for x in outs),
           str([max(abs(v) for v in x) for x in outs]))
        if spec["name"] not in silent:
            ok(f"{spec['name']}: maakt geluid", max(abs(v) for v in outs[0]) > 1e-4, str(max(abs(v) for v in outs[0])))


# ---- referenties ---------------------------------------------------------------------------------------------------
def test_reference(h):
    g = Graph()
    o = g.add_node("osc", [440])
    g.connect(o, g.add_node("dac", [0]), 0)
    load(h, g)
    y = h.run(64)[0] + h.run(64)[0]
    ref = [math.sin(2 * math.pi * 440 * i / SR) for i in range(128)]
    ok("osc 440 = sinus van 440 Hz vanaf fase 0", all(abs(a - b) < 1e-3 for a, b in zip(y, ref)), str(y[:4]))

    g = Graph()
    a = g.add_node("adc", [0])
    dl = g.add_node("delay", [10])
    g.connect(a, dl, 0)
    g.connect(dl, g.add_node("dac", [0]), 0)
    load(h, g)
    h.adc(0, [1.0]); y = h.run(1)[0]
    h.adc(0, [0.0]); y += h.run(30)[0]
    ok("delay 10: een impuls komt precies 10 samples later", y[10] == 1.0 and sum(abs(v) for v in y) == 1.0, str(y[:14]))
    g = Graph()
    a = g.add_node("adc", [0])
    dl = g.add_node("delay", [5, 0.5])
    g.connect(a, dl, 0)
    g.connect(dl, g.add_node("dac", [0]), 0)
    load(h, g)
    h.adc(0, [1.0]); y = h.run(1)[0]
    h.adc(0, [0.0]); y += h.run(30)[0]
    ok("delay 5 0.5: echo's van 1, 0.5, 0.25 om de 5 samples", (y[5], y[10], y[15]) == (1.0, 0.5, 0.25), str(y[:16]))

    # adsr: gate aan -> stijgt; sustain-niveau; gate uit -> daalt naar 0
    g = Graph()
    a = g.add_node("adc", [0])
    env = g.add_node("adsr", [0.001, 0.001, 0.5, 0.001])
    g.connect(a, env, 0)
    g.connect(env, g.add_node("dac", [0]), 0)
    load(h, g)
    h.adc(0, [1.0]); y = []
    for _ in range(30): y += h.run(64)[0]
    ok("adsr: met gate op het sustainniveau 0.5", abs(y[-1] - 0.5) < 0.01, str(y[-1]))
    h.adc(0, [0.0]); y = []
    for _ in range(30): y += h.run(64)[0]
    ok("adsr: zonder gate terug naar 0", abs(y[-1]) < 0.01, str(y[-1]))

    # svf: vijf uitgangen; laagdoorlaat laat dc door, hoogdoorlaat niet
    g = Graph()
    a = g.add_node("adc", [0])
    f = g.add_node("svf", [500, 0.1])
    g.connect(a, f, 0)
    for o in range(5):
        g.connect(f, g.add_node("dac", [o]), 0, o)
    dev, c = load(h, g)
    ok("svf: vijf aaneengesloten uitgangscellen", c.chan[f] == list(range(c.chan[f][0], c.chan[f][0] + 5)), str(c.chan[f]))
    h.adc(0, [0.5])
    for _ in range(40): r = h.run(64)
    ok("svf: dc 0.5 -> laag ~0.5, hoog ~0", abs(r[0][-1] - 0.5) < 0.02 and abs(r[1][-1]) < 0.02, str((r[0][-1], r[1][-1])))
    h.adc(0, [0.0])

    # metro: 1000 Hz bij 48 kHz = een tik per 48 samples
    g = Graph()
    m = g.add_node("metro", [1000])
    g.connect(m, g.add_node("dac", [0]), 0)
    load(h, g)
    y = h.run(64)[0] + h.run(64)[0] + h.run(64)[0]
    ticks = [i for i, v in enumerate(y) if v == 1.0]
    ok("metro 1000: om de 48 samples een tik", len(ticks) >= 3 and all(b - a == 48 for a, b in zip(ticks, ticks[1:])) and set(y) <= {0.0, 1.0}, str(ticks))


# ---- patchen houdt de toestand vast; nieuwe instanties beginnen opnieuw ------------------------------------------
def test_state_and_slots(h):
    g = Graph()
    o = g.add_node("osc", [440])
    d = g.add_node("dac", [0])
    g.connect(o, d, 0)
    dev, c = load(h, g)
    y = h.run(64)[0]
    # een andere box erbij (en een argument van de osc veranderen) mag de osc niet herstarten
    k = g.add_node("const", [1.0])
    g.connect(k, g.add_node("dac", [5]), 0)
    g.nodes[o]["args"] = [440, 0.5]
    c2 = dev.compile(g)
    h.send_all(dev.frames(c2))
    ok("patchen: geen fout", not h.errors(), str(h.errors()))
    y2 = h.run(64)[0]
    ref = [0.5 * math.sin(2 * math.pi * 440 * i / SR) for i in range(64, 128)]
    ok("patchen: de osc loopt door (fase behouden), nieuwe amplitude geldt meteen", all(abs(a - b) < 1e-3 for a, b in zip(y2, ref)), str(y2[:3]))
    # box weg en een nieuwe osc: die krijgt een ander adres (het oude is in gebruik tot de wissel) en begint bij fase 0
    old_at = dev._s.dsp[o][1]
    del g.nodes[o]
    g.links = [l for l in g.links if o not in l[:2]]
    o2 = g.add_node("osc", [440])
    g.connect(o2, d, 0)
    c3 = dev.compile(g)
    h.send_all(dev.frames(c3))
    y3 = h.run(4)[0]
    ok("nieuwe osc begint opnieuw (fase 0)", abs(y3[0]) < 1e-6 and abs(y3[1] - math.sin(2 * math.pi * 440 / SR)) < 1e-4, str(y3))
    ok("nieuwe osc: ander adres dan de verwijderde", dev._s.dsp[o2][1] != old_at, str(dev._s.dsp))
    ok("adressen: na de cellen, even (8-byte uitgelijnd), osc in het snelle deel",
       dev.cells <= old_at < dev.pool_fast // 4 and old_at % 2 == 0 and dev._s.dsp[o2][1] % 2 == 0, str((old_at, dev._s.dsp)))
    # nog een compilatie: het adres van de verwijderde osc is weer vrij
    o3 = g.add_node("osc", [220])
    dev.compile(g)
    ok("vrijgekomen geheugen is een compilatie later weer bruikbaar", dev._s.dsp[o3][1] == old_at, str((old_at, dev._s.dsp)))

    # veel objecten van een type: alleen het geheugen begrenst
    g = Graph()
    for _ in range(40):
        g.add_node("osc")
    dev, c = load(h, g)
    ok("40 osc's (geen vast aantal per type meer)", not h.errors() and len(dev._s.dsp) == 40, str(h.errors()))


def test_pool():
    """Een kleine pool: de editor deelt hem in en weigert wat niet past (het draaiende programma blijft); geheugen komt terug na verwijderen."""
    big = 3 * 384024 + 1024                              # drie delays (DelayLine<float, 96000> + wrapper) en wat ruimte
    fast = 4 * proto.SPEC["limits"]["cells"] + 1024      # de cellen en 1 kB voor kleine objecten
    h = Harness7(dsp=True, defs=(f"NG_POOL_FAST_BYTES={fast}u", f"NG_POOL_BIG_BYTES={big}u"))
    g = Graph()
    a = g.add_node("adc", [0])
    dl = []
    for k in range(3):
        d = g.add_node("delay", [3 + k]); g.connect(a, d, 0)
        g.connect(d, g.add_node("dac", [k]), 0)
        dl.append(d)
    dev, c = load(h, g)
    ok("pool: PONG meldt de pool", (dev.pool_fast, dev.pool_big) == (fast, big), str((dev.pool_fast, dev.pool_big)))
    ok("pool: drie delays passen", not h.errors(), str(h.errors()))
    d4 = g.add_node("delay", [9]); g.connect(a, d4, 0)
    try:
        dev.compile(g); err = None
    except GraphError as e:
        err = e
    ok("pool: de vierde delay past niet: de editor meldt het bij die box", err is not None and err.uid == d4 and "past niet" in str(err), repr(err))
    h.adc(0, [1.0]); y = h.run(1)[0]; h.adc(0, [0.0]); y += h.run(8)[0]
    ok("pool: het oude programma draait door (delay 3)", y[3] == 1.0, str(y))
    # twee delays houden; de eerste steeds vervangen: dat kost tijdelijk ruimte voor oud en nieuw, en mag niet lekken
    g.remove_node(d4); g.remove_node(dl[2])
    c3 = dev.compile(g); h.events.clear(); h.send_all(dev.frames(c3))   # eerst weghalen: dat geheugen is pas na deze wissel vrij
    d1 = dl[0]
    fails = 0
    for k in range(30):
        g.remove_node(d1)
        d1 = g.add_node("delay", [3]); g.connect(a, d1, 0)
        g.connect(d1, g.add_node("dac", [0]), 0)
        try:
            c4 = dev.compile(g)
        except GraphError:
            fails += 1
            continue
        h.events.clear(); h.send_all(dev.frames(c4)); h.run(1)
        fails += bool(h.errors())
    ok("pool: 30 keer een delay vervangen zonder 'past niet' (geheugen komt terug)", fails == 0, str(fails))
    h.adc(0, [1.0]); y = h.run(1)[0]; h.adc(0, [0.0]); y += h.run(8)[0]
    ok("pool: de vervangen delay werkt", y[3] == 1.0, str(y))
    # kleine objecten: het snelle deel (1 kB na de cellen) loopt vol, dan gaan ze naar het grote
    g = Graph()
    for _ in range(20):
        g.add_node("svf")
    dev, c = load(h, g)
    at = sorted(v[1] for v in dev._s.dsp.values())
    ok("pool: kleine objecten gaan naar het grote deel als het snelle vol is",
       not h.errors() and at[0] < fast // 4 <= at[-1], str((h.errors(), at)))
    used, cap = dev.mem_usage()
    ok("pool: de editor weet hoeveel er bezet is", cap == fast + big and used >= 4 * dev.cells + 20 * dev.dsp_size[LOOKUP["svf"]["id"]], str((used, cap)))
    h.close()


def test_validation(h):
    """De MCU deelt niets meer uit, maar controleert de indeling van de editor: binnen de pool, uitgelijnd, niets overlapt."""
    dev, _ = connect(h)
    osc, adsr = LOOKUP["osc"], LOOKUP["adsr"]
    f = dev.pool_fast // 4
    w = dev.dsp_words(osc["id"])

    def ins(spec, dst, at):
        return bytes([spec["id"]]) + dst.to_bytes(2, "little") + bytes([0x7F]) + bytes([200, 0] * len(spec["inputs"])) + at.to_bytes(3, "big")

    def commit(p, reset=True):
        if reset:
            h.send(proto.msg_reset())
        h.events.clear()
        h.send(proto.msg_prog_write(0, p))
        h.send(proto.msg_prog_commit(len(p), 0))
        return [e[0] for e in h.errors()]
    lo = (dev.cells + 1) & ~1
    for name, p, want in (("object in de cellen", ins(osc, 0, 100), "BAD_ADDR"),
                          ("oneven adres", ins(osc, 0, lo + 1), "BAD_ADDR"),
                          ("buiten de pool", ins(osc, 0, (dev.pool_fast + dev.pool_big) // 4), "BAD_ADDR"),
                          ("over de grens snel/groot", ins(osc, 0, f - 2), "BAD_ADDR"),
                          ("twee objecten overlappen", ins(osc, 0, lo) + ins(osc, 1, lo + w - 2), "BAD_ADDR"),
                          ("osc en adsr op een adres", ins(osc, 0, lo) + ins(adsr, 1, lo), "BAD_ADDR"),
                          ("twee objecten naast elkaar", ins(osc, 0, lo) + ins(osc, 1, lo + w), None),
                          ("in het grote deel", ins(osc, 0, f), None)):
        errs = commit(p)
        ok(f"MCU: {name}", (want in errs) if want else not errs, str(errs))
    # een nieuw object over een object dat nog draait: geweigerd (de MCU zou het starten terwijl het oude nog loopt)
    commit(ins(osc, 0, lo))
    errs = commit(ins(adsr, 0, lo), reset=False)
    ok("MCU: nieuw object over een draaiend object -> BAD_ADDR", "BAD_ADDR" in errs, str(errs))
    ok("MCU: het draaiende programma blijft", h.plen == len(ins(osc, 0, lo)), str(h.plen))
    errs = commit(ins(osc, 0, lo) + ins(adsr, 1, lo + w), reset=False)
    ok("MCU: hetzelfde object houden en ernaast een nieuw: goed", not errs, str(errs))


# ---- buffers: looper en granular ---------------------------------------------------------------------------------
def test_buffers(h):
    g = Graph()
    g.add_node("buffer", ["lp", 4800])
    a = g.add_node("adc", [0])
    r = g.add_node("adc", [1])
    lp = g.add_node("looper", ["lp"])
    g.connect(a, lp, 0); g.connect(r, lp, 1)
    g.connect(lp, g.add_node("dac", [0]), 0)
    dev, c = load(h, g)
    ok("looper: geen fout", not h.errors(), str(h.errors()))
    sig = [f32(0.5 * math.sin(2 * math.pi * 1000 * i / SR)) for i in range(48)]
    h.adc(0, sig)
    h.adc(1, [1.0, 0.0]); h.run(2); h.adc(1, [0.0])            # opname aan
    for _ in range(20): h.run(48)
    h.adc(1, [1.0, 0.0]); h.run(2); h.adc(1, [0.0])            # opname uit: de lus speelt
    h.adc(0, [0.0])
    y = []
    for _ in range(20): y += h.run(48)[0]
    ok("looper: speelt de opgenomen lus af (zonder ingang)", max(abs(v) for v in y) > 0.2, str(max(abs(v) for v in y)))
    ok("looper: gebonden aan de buffer, die in het grote deel van de pool staat",
       dev._s.dsp[lp][2] == dev._s.bufs["lp"] and dev._s.bufs["lp"][0] >= dev.pool_fast // 4, str((dev._s.dsp[lp], dev._s.bufs)))

    # granular op een buffer die met write gevuld wordt
    g = Graph()
    g.add_node("buffer", ["smp", 4800])
    cnt = g.add_node("counter", [0, 4800])
    o = g.add_node("osc", [300])
    w = g.add_node("write", ["smp"])
    g.connect(cnt, w, 0); g.connect(o, w, 1)
    gr = g.add_node("granular", ["smp", 1, 0, 50])
    g.connect(gr, g.add_node("dac", [0]), 0)
    dev, c = load(h, g)
    y = []
    for _ in range(150): y += h.run(64)[0]
    ok("granular: speelt de buffer", not h.errors() and max(abs(v) for v in y[-2000:]) > 0.1, str((h.errors(), max(abs(v) for v in y))))
    g2 = Graph()
    g2.add_node("granular", ["nope"])
    try:
        dev.compile(g2)
        ok("granular zonder buffer wordt geweigerd", False)
    except GraphError as e:
        ok("granular zonder buffer wordt geweigerd", "bestaat niet" in str(e), str(e))


# ---- bewaren, herstarten en terughalen uit de MCU ---------------------------------------------------------------
def test_save_adopt(h):
    g = Graph()
    g.add_node("buffer", ["lp", 1000], (16, 16))
    o = g.add_node("osc", [220, 0.5, 2], (16, 64))
    f = g.add_node("svf", [800, 0.3], (16, 112))
    lp = g.add_node("looper", ["lp", 0, 1], (160, 64))
    g.connect(o, f, 0)
    g.connect(f, lp, 0)
    d0, d1 = g.add_node("dac", [0], (16, 160)), g.add_node("dac", [1], (100, 160))
    g.connect(f, d0, 0)
    g.connect(f, d1, 0, 2)                                     # band-uitgang
    dev, c = load(h, g)
    y = h.run(64)
    ok("opslaan-test: band-uitgang klinkt", max(abs(v) for v in y[1]) > 0, str(y[1][:4]))
    d = get_dump(h)
    dev2, _ = connect(h)
    g2 = dev2.adopt(d["plen"], d["watch"], bytes(d["prog"][:d["plen"]]), d["cells"], bytes(d["meta"]), d.get("ctrl", 0))
    by = {}
    for n in g2.nodes.values():
        by.setdefault(TYPES[n["type"]]["name"], []).append(n["args"])
    ok("adopt: osc/svf/looper komen terug met argumenten", by.get("osc") == [[220.0, 0.5, 2.0]] and by.get("svf") == [[800.0, f32(0.3)]] and by.get("looper") == [["b0", 0.0, 1.0]], str(by))
    ok("adopt: slots en buffer overgenomen", sorted(map(repr, dev2._s.dsp.values())) == sorted(map(repr, dev._s.dsp.values())), str((dev2._s.dsp, dev._s.dsp)))
    c2 = dev2.compile(g2)
    ok("adopt + hercompileren: hetzelfde programma", c2.program == c.program, (c.program.hex(), c2.program.hex()))
    ok("adopt + hercompileren: geen programmawissel nodig", not any(proto.cobs_decode(f[:-1])[0] in (proto.CMD["PROG_WRITE"], proto.CMD["PROG_COMMIT"]) for f in dev2.frames(c2)))

    h.events.clear()
    h.send(proto.msg_save())
    h.poll(5000)
    h.cmd("REBOOT")
    ok("REBOOT met DaisySP-nodes: beeld geladen", h.booted is True)
    y = []
    for _ in range(4): y += h.run(64)[1]
    ok("REBOOT: de DaisySP-instanties zijn gestart en klinken", finite(y) and max(abs(v) for v in y) > 0.01, str(max(abs(v) for v in y)))


def test_recall(h):
    """Complete patch in de meta (subpatch met een osc, looper op een benoemde buffer): terughalen geeft hetzelfde programma en dezelfde slots."""
    from compiler import pack_patch, unpack_patch, PATCH_OFF
    from test_daisy import full_meta_flat, send_meta
    g = Graph()
    g.add_node("buffer", ["loop", 2000], (10, 10))
    p_ = g.add_node("patcher", ["voice"], (10, 60)); sg = g.nodes[p_]["sub"]
    o_ = sg.add_node("osc", [330], (0, 0)); out_ = sg.add_node("outlet", pos=(0, 60))
    sg.connect(o_, out_, 0)
    lp = g.add_node("looper", ["loop"], (10, 120)); g.connect(p_, lp, 0)
    g.connect(lp, g.add_node("dac", [0], (10, 200)), 0)
    dev, c = load(h, g)
    meta = bytearray(full_meta_flat(c, dev))
    pk = pack_patch(g, c, dev._s.bufs)
    meta[PATCH_OFF:PATCH_OFF + len(pk)] = pk
    send_meta(h, bytes(meta))
    d = get_dump(h)
    rec = unpack_patch(bytes(d["meta"]))
    dev2, _ = connect(h)
    dev2.adopt(d["plen"], d["watch"], bytes(d["prog"][:d["plen"]]), d["cells"], bytes(d["meta"]), d.get("ctrl", 0))
    g2 = dev2.recall(rec, bytes(d["prog"][:d["plen"]]), d["cells"])
    c2 = dev2.compile(g2)
    ok("recall: zelfde programma met osc in een subpatch en looper op 'loop'", c2.program == c.program, (c.program.hex(), c2.program.hex()))
    ok("recall: niets opnieuw te sturen", not any(proto.cobs_decode(f[:-1])[0] in (proto.CMD["PROG_WRITE"], proto.CMD["PROG_COMMIT"]) for f in dev2.frames(c2)))
    o2 = g2.add_node("osc", [100], (200, 10))
    c3 = dev2.compile(g2)
    slots = [v[1] for v in dev2._s.dsp.values() if v[0] == LOOKUP["osc"]["id"]]
    ok("recall: een nieuwe osc krijgt een eigen adres", len(slots) == 2 and len(set(slots)) == 2, str(dev2._s.dsp))
    h.send_all(dev2.frames(c3))
    ok("recall: nieuwe osc geaccepteerd door de MCU", not h.errors(), str(h.errors()))


def test_memory_budget():
    """Past alles op een Daisy Seed? Gemeten met arm-none-eabi-g++ als die er is (anders overgeslagen)."""
    import shutil
    import subprocess
    import tempfile
    if not shutil.which("arm-none-eabi-g++"):
        print("(geheugentest overgeslagen: geen arm-none-eabi-g++)")
        return
    root = Path(__file__).resolve().parent.parent
    o = Path(tempfile.mkdtemp()) / "dsp.o"
    subprocess.run(["arm-none-eabi-g++", "-std=gnu++14", "-O2", "-mcpu=cortex-m7", "-mthumb", "-mfpu=fpv5-d16", "-mfloat-abi=hard", "-fno-exceptions", "-fno-rtti",
                    "-DNG_DAISYSP", "-DNG_POOL_SDRAM", "-I", str(root / "core"), "-isystem", str(daisysp_dir() / "Source"), "-c", str(root / "core" / "NodeGraph.cpp"), "-o", str(o)], check=True)
    sec = {}
    for line in subprocess.run(["arm-none-eabi-size", "-A", str(o)], capture_output=True, text=True).stdout.splitlines():
        p = line.split()
        if len(p) >= 2 and p[1].isdigit():
            sec[p[0]] = int(p[1])
    # sizeof(ng::NodeGraph) (het object maak je zelf aan, dus het staat niet in .bss van NodeGraph.o)
    src = o.parent / "sz.cpp"
    src.write_text('#include "NodeGraph.h"\nextern "C" const unsigned ng_sz = sizeof(ng::NodeGraph);\n')
    asm = subprocess.run(["arm-none-eabi-g++", "-std=gnu++14", "-O2", "-mcpu=cortex-m7", "-mthumb", "-I", str(root / "core"), "-S", str(src), "-o", "-"],
                         capture_output=True, text=True, check=True).stdout
    sz = int(asm.split("ng_sz:")[1].split()[1])
    print(f"(Cortex-M7, met NG_POOL_SDRAM: {sec.get('.bss', 0)} B pool + {sz} B NodeGraph intern RAM, {sec.get('.sdram_bss', 0)} B SDRAM)")
    ok("Seed: snel deel van de pool + NodeGraph < 128 kB intern RAM", sec.get(".bss", 0) + sz < 128 * 1024, str((sec, sz)))
    ok("Seed: het grote deel vult de SDRAM tot op 4 MB na", 64 * 2**20 - 4 * 2**20 - 64 <= sec.get(".sdram_bss", 0) <= 64 * 2**20 - 4 * 2**20, str(sec))


def main():
    if daisysp_dir() is None:
        print("DaisySP niet gevonden ($DAISYSP_DIR of ../DaisySP): alleen de test zonder DaisySP")
        test_without_daisysp()
    else:
        test_without_daisysp()
        h = Harness7(dsp=True)
        for t in (test_every_node, test_reference, test_state_and_slots, test_validation, test_buffers, test_save_adopt, test_recall):
            try:
                t(h)
            except Exception as e:                       # noqa: BLE001
                import traceback
                traceback.print_exc()
                ok(f"{t.__name__} zonder uitzondering", False, repr(e))
        h.close()
        test_pool()
        test_memory_budget()
    print(f"{PASS} geslaagd, {FAIL} mislukt")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
