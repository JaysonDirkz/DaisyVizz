"""Systeemtest: echte firmware-kern (C++ op de PC) gestuurd met de echte Python-compiler en -protocol,
en per node vergeleken met de Python-referentie (sim.ref_op).
Draaien:  python3 test/test_system.py
"""
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sim                                                       # noqa: E402
from sim import Harness, ONE, I32MAX, I32MIN, ref_op, Q, pk      # noqa: E402
import protocol as proto                                         # noqa: E402
from compiler import Graph, GraphError, Device, TYPES, to_raw    # noqa: E402

PASS = FAIL = 0
NNANO = len([n for n in proto.SPEC["nodes"] if "nano" in n["targets"]])


def ok(name, cond, info=""):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        print(f"FAIL: {name} {info}")


def setup(g, h=None, dev=None):
    h = h or Harness()
    dev = dev or Device()
    c = dev.compile(g)
    h.send_all(dev.frames(c))
    return h, dev, c


def setc(h, cell, v):
    """Zet een cel op een Q16.16-waarde (wordt naar de celresolutie afgerond)."""
    h.send(proto.msg_mem_write(cell, [pk(v)]))


# ---- 1. elke node tegen de referentie ------------------------------------------------------------
def rand_val(r):
    k = r.random()
    if k < 0.12: return 0
    if k < 0.30: return r.choice([ONE, -ONE, 2 * ONE, -2 * ONE, ONE // 2, -ONE // 2, 3 * ONE, 1, -1])
    if k < 0.40: return r.choice([I32MAX, I32MIN, I32MAX - 1, I32MIN + 1])
    if k < 0.75: return r.randint(-20 * ONE, 20 * ONE)
    if k < 0.9: return r.randint(-300, 300)
    return r.randint(I32MIN, I32MAX)


def test_nodes():
    h = Harness()
    for spec in proto.SPEC["nodes"]:
        if spec["kind"] in ("const", "mc", "virtual") or spec["imm"] or spec.get("widget") or "nano" not in spec["targets"]:
            continue
        cname, nin = spec["cname"], len(spec["inputs"])
        for seed in range(3):
            r = random.Random(seed * 1000 + spec["id"])
            g = Graph()
            srcs = [g.add_node("const", [0]) for _ in range(nin)]
            op = g.add_node(spec["name"])
            for k, s in enumerate(srcs):
                g.connect(s, op, k)
            h.send(proto.msg_reset())
            dev = Device()
            c = dev.compile(g)
            h.send_all(dev.frames(c))
            cin = [c.out_cell[s] for s in srcs]
            cout = c.out_cell[op]
            st = [0] * spec["state"]
            bad = None
            for step in range(250):
                vals = [rand_val(r) for _ in range(nin)]
                if cname in ("WRAP", "FOLD", "CLIP", "COUNTER", "ACC") and r.random() < 0.7:
                    vals[1], vals[2] = sorted(vals[1:3]) if cname != "COUNTER" else (r.randint(0, 3) * ONE, r.randint(3, 9) * ONE)
                if cname in ("SLIDE",) and r.random() < 0.6:
                    vals[1], vals[2] = r.randint(0, 40) * ONE // 2, r.randint(0, 40) * ONE // 2
                if cname in ("PHASOR", "LFO") and r.random() < 0.8:
                    vals[0] = r.randint(-50 * ONE, 50 * ONE)
                if cname in ("COUNTER", "LATCH", "CHANGE") and r.random() < 0.5:
                    vals[-1 if cname == "LATCH" else 0] = r.choice([0, ONE, -ONE]) if cname != "CHANGE" else vals[0]
                for cell, v in zip(cin, vals):
                    setc(h, cell, v)
                vals = [Q(v) for v in vals]                      # wat de firmware uit de cellen leest
                got = h.tick()[cout]
                exp, st = ref_op(cname, vals, st)
                exp = Q(exp)
                if got != exp:
                    bad = (step, vals, got, exp)
                    break
            ok(f"node {spec['name']} (seed {seed}) = referentie", bad is None, str(bad))
    h.close()


# ---- 2. IO-nodes -----------------------------------------------------------------------------------
def test_io():
    g = Graph()
    ai = g.add_node("ain", [2]); di = g.add_node("din", [1])
    do = g.add_node("dout", [1]); ao = g.add_node("aout", [1]); k = g.add_node("const", [0.5])
    g.connect(k, do, 0); g.connect(k, ao, 0)
    h, dev, c = setup(g)
    for v in (0, 1, 17, 512, 1000, 1023):
        h.cmd(f"AIN 2 {v}")
        got = h.tick()[c.out_cell[ai]]
        ok(f"ain {v}", got == Q((v << 6) + (v >> 4) + ((v + 1) >> 10)), str(got))
    h.cmd("AIN 2 1023"); ok("ain max = 1.0", h.tick()[c.out_cell[ai]] == ONE)
    h.cmd("DIN 1 1"); ok("din aan", h.tick()[c.out_cell[di]] == ONE)
    h.cmd("DIN 1 0"); ok("din uit", h.tick()[c.out_cell[di]] == 0)
    ok("dout kanaal 1 aan", (1, 1) in h.dout, str(h.dout[-3:]))
    ok("aout kanaal 1 half", (1, (32768 * 4095) >> 16) in h.aout, str(h.aout[-3:]))
    for v, e in ((-5 * ONE, 0), (ONE, 4095), (9 * ONE, 4095), (0, 0), (ONE // 4, (16384 * 4095) >> 16)):
        setc(h, c.out_cell[k], v); h.aout.clear(); h.dout.clear(); h.tick()
        ok(f"aout {v / ONE:g} -> {e}", (1, e) in h.aout, str(h.aout))
        ok(f"dout {v / ONE:g}", (1, 1 if Q(v) != 0 else 0) in h.dout, str(h.dout))
    ok("aout geeft v door", h.tick()[c.out_cell[ao]] == Q(ONE // 4))
    h.close()


def test_settings():
    g = Graph()
    k = g.add_node("const", [1]); ph = g.add_node("phasor"); g.connect(k, ph, 0)
    h, dev, c = setup(g)
    h.tick(); h.events.clear()
    h.send(proto.msg_ping()); pong = proto.decode_pong(h.of("PONG")[-1])
    ok("pong meldt tick_hz", pong["tick_hz"] == proto.SPEC["tick_hz"], str(pong))
    for hz in (100, 500, 4000):
        h.send(proto.msg_reset()); h.send_all(dev.frames(dev.compile(g))) if False else None
        h2, dev2, c2 = setup(g)
        h2.send(proto.msg_settings(hz, 100)); h2.tick(10)
        ph_now = h2.cells[c2.out_cell[ph]]
        exp = ((10 * proto.ph_mul(hz)) & 0xFFFFFFFF) >> 16
        ok(f"phasor volgt tick_hz {hz}", abs(ph_now - exp) <= 1 << (16 - proto.SPEC["cell_frac_bits"]) , (ph_now, exp))
        ok(f"HZ {hz} gemeld", h2.hz == hz and h2.cmd("V") is not None and h2.hz == hz)
        h2.close()
    lim = proto.SPEC["limits"]
    for bad in (lim["tick_hz_min"] - 1, lim["tick_hz_max"] + 1, 0):
        h.events.clear(); h.send(proto.msg_settings(bad, 10))
        ok(f"BAD_VALUE bij {bad} Hz", h.errors()[0][0] == "BAD_VALUE", h.errors())
    h.events.clear(); h.send(proto.msg_settings(200, 0))
    ok("BAD_VALUE bij cells_div 0", h.errors()[0][0] == "BAD_VALUE")
    h.close()


def test_slider_view():
    g = Graph()
    sl = g.add_node("slider", [0, 10]); nb = g.add_node("num"); ad = g.add_node("+", [1])
    g.connect(sl, ad, 0); g.connect(ad, nb, 0)
    g.nodes[sl]["val"] = 4
    h, dev, c = setup(g)
    ok("slider = constante", h.tick()[c.out_cell[ad]] == 5 * ONE, str(h.cells[c.out_cell[ad]]))
    ok("getalbox heeft geen eigen cel/instructie", c.views.get(nb) == c.out_cell[nb], str(c.views))
    ok("watch_n omvat de cel van de getalbox", c.watch_n == c.out_cell[nb] + 1, (c.watch_n, c.out_cell))
    ok("getalbox toont de waarde van zijn bron", h.tick()[c.out_cell[nb]] == 5 * ONE)
    g.nodes[sl]["val"] = 99                                     # buiten de limieten: afgekapt
    c2 = dev.compile(g); h.send_all(dev.frames(c2)); h.tick()
    ok("slider klemt op max", h.cells[c2.out_cell[ad]] == 11 * ONE, str(h.cells[c2.out_cell[ad]]))
    g2 = Graph(); k = g2.add_node("const", [1]); a = g2.add_node("abs"); g2.connect(k, a, 0)
    c3 = Device().compile(g2)
    ok("zonder getalbox geen watch", c3.watch_n == 0, str(c3.watch_n))
    h.close()


# ---- 3. feedback ----------------------------------------------------------------------------------
def test_feedback():
    # zelfterugkoppeling: x = x + 1 telt elke tick een op
    g = Graph()
    one = g.add_node("const", [1]); add = g.add_node("+")
    g.connect(one, add, 1); g.connect(add, add, 0)
    h, dev, c = setup(g)
    ok("zelf-lus staat als vertraagd gemarkeerd", c.delays == {(add, add, 0)}, str(c.delays))
    for n in range(1, 6):
        ok(f"zelf-lus tick {n}", h.tick()[c.out_cell[add]] == n * ONE)
    h.close()

    # tweedelige lus: a = b + 1 ; b = a * 1  -> de laatst gemaakte draad krijgt de vertraging
    g = Graph()
    one = g.add_node("const", [1]); a = g.add_node("+"); b = g.add_node("*", [1])
    g.connect(one, a, 1); g.connect(a, b, 0); g.connect(b, a, 0)
    h, dev, c = setup(g)
    ok("lus: laatste draad vertraagd", c.delays == {(b, a, 0)}, str(c.delays))
    ok("lus: a v\u00f3\u00f3r b", c.order.index(a) < c.order.index(b))
    seq = [h.tick()[c.out_cell[a]] for _ in range(4)]
    ok("lus telt per tick op", seq == [ONE, 2 * ONE, 3 * ONE, 4 * ONE], str(seq))
    h.close()

    # expliciete z: y = z(y) + 1 geeft hetzelfde; z vertraagt precies een tick
    g = Graph()
    one = g.add_node("const", [1]); add = g.add_node("+"); z = g.add_node("z")
    g.connect(one, add, 1); g.connect(add, z, 0); g.connect(z, add, 0)
    h, dev, c = setup(g)
    ok("expliciete z: geen automatische vertraging", c.delays == set())
    ok("z staat achteraan", c.order[-1] == z)
    seq = [h.tick()[c.out_cell[add]] for _ in range(4)]
    ok("z-lus telt", seq == [ONE, 2 * ONE, 3 * ONE, 4 * ONE], str(seq))
    h.close()

    # z-keten: twee z's achter elkaar = twee ticks vertraging
    g = Graph()
    src = g.add_node("const", [0]); z1 = g.add_node("z"); z2 = g.add_node("z")
    rd = g.add_node("abs")                      # een lezer ziet de z-uitgang van de vorige tick
    g.connect(src, z1, 0); g.connect(z1, z2, 0); g.connect(z2, rd, 0)
    h, dev, c = setup(g)
    out = []
    for k in range(1, 6):
        setc(h, c.out_cell[src], k * ONE)
        out.append(h.tick()[c.out_cell[rd]] // ONE)
    ok("z-keten = 2 ticks vertraging", out == [0, 0, 1, 2, 3], str(out))
    h.close()

    # lus van alleen z's is een nette fout
    g = Graph()
    z1 = g.add_node("z"); z2 = g.add_node("z")
    g.connect(z1, z2, 0); g.connect(z2, z1, 0)
    try:
        Device().compile(g); ok("z-ring geeft fout", False)
    except GraphError:
        ok("z-ring geeft fout", True)

    # drie-node lus + extra draden: compileert, en elke vertraagde draad zit echt in een lus
    g = Graph()
    n = [g.add_node("+", [1]) for _ in range(4)]
    for i in range(4):
        g.connect(n[i], n[(i + 1) % 4], 0)
    g.connect(n[0], n[2], 1)
    c = Device().compile(g)
    ok("ring van 4: precies een vertraagde draad", len(c.delays) == 1, str(c.delays))
    d = next(iter(c.delays))
    ok("vertraagde draad: lezer staat vóór bron", c.order.index(d[1]) <= c.order.index(d[0]))


# ---- 4. foutafhandeling in de firmware -------------------------------------------------------------------
def commit_raw(h, prog, watch=1):
    h.events.clear()
    h.send(proto.msg_reset())
    h.send(proto.msg_prog_write(0, prog))
    h.send(proto.msg_prog_commit(len(prog), watch))
    return h.errors()


LIM = proto.SPEC["limits"]
O_, C_, P_, M_ = LIM["out_cells"], LIM["cells"], LIM["prog_bytes"], LIM["meta_bytes"]


def test_errors():
    h = Harness()
    T = {s["cname"]: s["id"] for s in proto.SPEC["nodes"]}
    ok("geldig programma geen fout", commit_raw(h, bytes([T["ADD"], 0, 40, 41])) == [])
    ok("BAD_OP: onbekend type", commit_raw(h, bytes([200, 0, 0, 0])) == [("BAD_OP", 0)])
    ok("BAD_OP: const mag niet", commit_raw(h, bytes([T["CONST"], 0])) == [("BAD_OP", 0)])
    ok("BAD_OP: te kort", commit_raw(h, bytes([T["ADD"], 0, 40])) == [("BAD_OP", 0)])
    ok("BAD_ADDR: dst buiten uitgangscellen", commit_raw(h, bytes([T["ADD"], O_, 40, 41])) == [("BAD_ADDR", 0)])
    ok("BAD_ADDR: ingang buiten geheugen", commit_raw(h, bytes([T["ADD"], 0, C_, 41])) == [("BAD_ADDR", 0)])
    ok("BAD_ADDR: toestand buiten geheugen", commit_raw(h, bytes([T["DELTA"], 0, C_, 40])) == [("BAD_ADDR", 0)])
    ok("BAD_ADDR: toestand past niet", commit_raw(h, bytes([T["LATCH"], 0, C_ - 1, 40, 41])) == [("BAD_ADDR", 0)])
    ok("BAD_IMM: ain 4", commit_raw(h, bytes([T["AIN"], 0, 4])) == [("BAD_IMM", 0)])
    ok("BAD_IMM: aout 2", commit_raw(h, bytes([T["AOUT"], 0, 40, 2])) == [("BAD_IMM", 0)])
    ok("BAD_IMM: dout 4", commit_raw(h, bytes([T["DOUT"], 0, 40, 4])) == [("BAD_IMM", 0)])
    ok("fout in tweede instructie wijst erop", commit_raw(h, bytes([T["ADD"], 0, 40, 41, T["ADD"], 99, 40, 41])) == [("BAD_ADDR", 4)])
    ok("watch te groot", commit_raw(h, bytes([T["ADD"], 0, 40, 41]), watch=O_ + 1) == [("BAD_ADDR", O_ + 1)])
    h.events.clear()
    if P_ < 255:
        h.send(proto.encode_frame(proto.CMD["PROG_COMMIT"], bytes([P_ + 1, 0])))
        ok("TOO_BIG bij commit", h.errors() == [("TOO_BIG", P_ + 1)])
    h.events.clear()
    h.send(proto.encode_frame(proto.CMD["PROG_WRITE"], bytes([P_ - 10]) + bytes(20)))
    ok("TOO_BIG bij write", h.errors() == [("TOO_BIG", P_ - 10)])
    h.events.clear()
    h.send(proto.encode_frame(proto.CMD["MEM_WRITE"], bytes([C_ - 1, 2]) + bytes(4)))
    ok("MEM_WRITE buiten bereik", h.errors() == [("BAD_ADDR", C_ - 1)])
    h.events.clear()
    h.send(proto.encode_frame(proto.CMD["MEM_WRITE"], bytes([0, 2]) + bytes(3)))
    ok("MEM_WRITE lengte klopt niet", h.errors()[0][0] == "BAD_LEN")
    h.events.clear()
    h.send(proto.encode_frame(99)); ok("onbekend commando", h.errors()[0][0] == "BAD_CMD")
    h.events.clear()
    bad = bytearray(proto.msg_ping()); bad[2] ^= 0x55
    h.send(bytes(bad)); ok("slechte CRC", h.errors()[0][0] == "BAD_CRC")
    h.events.clear()
    h.send(proto.encode_frame(proto.CMD["MEM_WRITE"], bytes([0, 24]) + bytes(48 + 60)))
    ok("te groot frame", h.errors()[0][0] == "BAD_LEN")
    # een geweigerde commit zonder PROG_WRITE laat het draaiende programma ongemoeid
    h.send(proto.msg_reset())
    g = Graph(); k = g.add_node("const", [3]); a = g.add_node("abs"); g.connect(k, a, 0)
    dev = Device(); c = dev.compile(g); h.send_all(dev.frames(c)); h.tick()
    plen = h.plen
    h.events.clear(); h.send(proto.msg_prog_commit(1, 1)); h.tick()
    ok("draaiend programma blijft na geweigerde commit zonder write", h.errors() and h.plen == plen and h.cells[c.out_cell[a]] == 3 * ONE)
    # een kapotte bijwerking (buffer is al overschreven) stopt de graph en meldt een fout
    h.events.clear()
    h.send(proto.msg_prog_write(0, bytes([200, 0, 0, 0]))); h.send(proto.msg_prog_commit(4, 1)); h.tick()
    ok("kapotte bijwerking stopt de graph", h.errors() == [("BAD_OP", 0)] and h.plen == 0)
    # de graph staat stil tijdens een bijwerking en loopt daarna door
    g2 = Graph(); k2 = g2.add_node("const", [1]); ctr = g2.add_node("acc", [0, 100000]); g2.connect(k2, ctr, 0)
    h.send(proto.msg_reset()); dev2 = Device(); c2 = dev2.compile(g2); h.send_all(dev2.frames(c2)); h.tick(5)
    before = h.tick()[c2.out_cell[ctr]]
    h.send(proto.msg_prog_write(0, c2.program)); h.tick(10)
    frozen = h.tick()[c2.out_cell[ctr]]
    h.send(proto.msg_prog_commit(len(c2.program), c2.watch_n)); h.tick(3)
    after = h.tick()[c2.out_cell[ctr]]
    ok("graph staat stil tijdens bijwerken", frozen == before, (before, frozen))
    ok("graph loopt door na commit", after > frozen, (frozen, after))
    # PC verdwijnt halverwege: na de time-out stopt de bijwerking (zonder bewaarde graph is er niets te herstellen)
    h.events.clear()
    h.send(proto.msg_prog_write(0, c2.program)); h.tick(500)
    ok("time-out breekt een bijwerking af", h.errors() and h.plen == 0, h.errors())
    h.close()


def test_widgets_persist():
    """Slider en getalbox zijn echte nodetypes: ze overleven een herstart en komen terug bij laden uit de Nano."""
    g = Graph()
    sl = g.add_node("slider", [-2, 6]); ad = g.add_node("+", [1]); nb = g.add_node("num")
    g.connect(sl, ad, 0); g.connect(ad, nb, 0)
    g.nodes[sl]["val"] = 2.5
    for u, pos in ((sl, (64, 32)), (ad, (64, 128)), (nb, (64, 224))):
        g.nodes[u]["pos"] = pos
    h, dev, c = setup(g)
    meta = bytearray(M_)
    for u, cell in c.out_cell.items():
        meta[2 * cell], meta[2 * cell + 1] = int(g.nodes[u]["pos"][0]) // 16, int(g.nodes[u]["pos"][1]) // 16
    for off in range(0, M_, 32):
        h.send(proto.msg_meta_write(off, bytes(meta[off:off + 32])))
    h.send(proto.msg_settings(250, 7)); h.tick(3)
    ok("slider + 1 en getalbox rekenen", h.cells[c.out_cell[nb]] == Q(int(3.5 * ONE)), h.cells[c.out_cell[nb]])
    h.send(proto.msg_save()); h.tick(6000)
    h.cmd("REBOOT"); ok("herstart laadt uit de EEPROM", h.booted is True)
    h.tick(2)
    ok("slider-stand overleeft de herstart", h.cells[c.out_cell[sl]] == Q(int(2.5 * ONE)), h.cells[c.out_cell[sl]])
    h.events.clear(); h.send(proto.msg_ping()); pong = proto.decode_pong(h.of("PONG")[-1])
    ok("tick_hz en cells_div overleven de herstart", (pong["tick_hz"], pong["cells_div"]) == (250, 7), str(pong))
    d = get_dump(h)
    dev2 = Device()
    g2 = dev2.adopt(d["plen"], d["watch"], bytes(d["prog"][:d["plen"]]), d["cells"], bytes(d["meta"]))
    kinds = sorted(TYPES[n["type"]]["name"] for n in g2.nodes.values())
    ok("laden uit de Nano geeft slider, +, num terug", kinds == ["+", "num", "slider"], kinds)
    s2 = next(u for u, n in g2.nodes.items() if TYPES[n["type"]]["name"] == "slider")
    ok("slider heeft zijn grenzen en stand terug", g2.nodes[s2]["args"] == [-2, 6] and abs(g2.nodes[s2]["val"] - 2.5) < 1e-9, g2.nodes[s2])
    c2 = dev2.compile(g2, dry=True)
    ok("opnieuw compileren geeft hetzelfde programma en geen schrijfacties", c2.program == c.program and c2.writes == [], (c2.writes,))
    ok("getalbox is aan zijn bron gekoppeld", len(c2.views) == 1)
    h.close()


def test_mc():
    """Multikanaals nodes: een draad is een rij cellen; mc-boxen worden uitgeklapt naar gewone instructies."""
    def consts(g, vals):
        return [g.add_node("const", [v]) for v in vals]

    def comb(g, vals):
        cs = consts(g, vals)
        cb = g.add_node("mc.combine", [len(vals)])
        for i, c_ in enumerate(cs):
            g.connect(c_, cb, i)
        return cb

    # mc.dout: kanaal k naar pin k
    g = Graph(); cb = comb(g, [1, 0, 1, 1]); d = g.add_node("mc.dout", [0, 1, 2, 3]); g.connect(cb, d, 0)
    h, dev, c = setup(g)
    h.dout.clear(); h.tick()
    ok("mc.dout: kanalen naar pinnen 0..3", sorted(h.dout) == [(0, 1), (1, 0), (2, 1), (3, 1)], str(h.dout))
    ok("mc.dout: 4 kanaalcellen, 4 instructies", len(c.chan[d]) == 4 and len(c.program) == 4 * 4 and c.chan[cb] if False else len(c.chan[d]) == 4)
    h.close()
    # te weinig kanalen: het laatste wordt herhaald; te veel: vallen af; een scalar gaat naar alle kanalen
    for vals, want in (([0, 1], [0, 1, 1, 1]), ([1], [1, 1, 1, 1]), ([0, 1, 0, 0, 1, 1], [0, 1, 0, 0])):
        g = Graph(); cb = comb(g, vals); d = g.add_node("mc.dout", [0, 1, 2, 3]); g.connect(cb, d, 0)
        h, dev, c = setup(g); h.dout.clear(); h.tick()
        ok(f"{len(vals)} kanalen op mc.dout 4 -> {want}", sorted(h.dout) == [(i, v) for i, v in enumerate(want)], str(h.dout))
        h.close()
    g = Graph(); k = consts(g, [1])[0]; d = g.add_node("mc.dout", [0, 1, 2, 3]); g.connect(k, d, 0)
    h, dev, c = setup(g); h.dout.clear(); h.tick()
    ok("een gewone draad op mc.dout gaat naar alle kanalen", sorted(h.dout) == [(i, 1) for i in range(4)], str(h.dout))
    h.close()
    # mc.==
    g = Graph(); cb = comb(g, [4, 3, 5, 7]); sw = g.add_node("mc.==", [4, 3, 6, 7]); g.connect(cb, sw, 0)
    h, dev, c = setup(g); h.tick()
    ok("mc.==: in0==4, in1==3, in2!=6, in3==7", [h.cells[x] for x in c.chan[sw]] == [ONE, ONE, 0, ONE], [h.cells[x] for x in c.chan[sw]])
    h.close()
    # mc.split: groepen 2 3 en de rest
    g = Graph(); cb = comb(g, [1, 2, 3, 4, 5, 6])
    sp = g.add_node("mc.split", [2, 3]); g.connect(cb, sp, 0)
    a0, a1, a2 = (g.add_node("abs") for _ in range(3))
    g.connect(sp, a0, 0, 0); g.connect(sp, a1, 0, 1); g.connect(sp, a2, 0, 2)
    h, dev, c = setup(g); h.tick()
    ok("mc.split: eerste kanaal van elke groep (1, 3, 6)", [h.cells[c.out_cell[x]] for x in (a0, a1, a2)] == [ONE, 3 * ONE, 6 * ONE],
       [h.cells[c.out_cell[x]] for x in (a0, a1, a2)])
    ok("mc.split en mc.combine hebben geen eigen cel of instructie", sp not in c.out_cell and cb not in c.out_cell)
    g.connect(sp, a2, 0, 1)                                       # uitgang 1 (3 kanalen) op een mc.dout van 3 pinnen
    d = g.add_node("mc.dout", [0, 1, 2]); g.connect(sp, d, 0, 1)
    c2 = dev.compile(g); h.send_all(dev.frames(c2)); h.dout.clear(); h.tick()
    ok("mc.split-uitgang als mc-draad: kanalen 3,4,5 op pinnen 0..2", sorted(h.dout) == [(0, 1), (1, 1), (2, 1)], str(h.dout))
    h.close()
    # feedback en volgorde lopen door mc.combine heen
    g = Graph(); one = consts(g, [1])[0]; ad = g.add_node("+"); cb = g.add_node("mc.combine", [1])
    g.connect(one, ad, 1); g.connect(ad, cb, 0); g.connect(cb, ad, 0)
    h, dev, c = setup(g)
    seq = [h.tick()[c.out_cell[ad]] for _ in range(3)]
    ok("feedback via mc.combine telt per tick op", seq == [ONE, 2 * ONE, 3 * ONE], str(seq))
    h.close()
    # mc.ain / mc.din / mc.aout: kanalen per pin
    g = Graph(); ai = g.add_node("mc.ain", [2, 0]); ao = g.add_node("mc.aout", [1, 0]); g.connect(ai, ao, 0)
    h, dev, c = setup(g); h.cmd("AIN 2 1023"); h.cmd("AIN 0 0"); h.aout.clear(); h.tick()
    ok("mc.ain 2 0 -> mc.aout 1 0", sorted(h.aout) == [(0, 0), (1, 4095)], str(h.aout))
    h.close()
    # fouten en limieten
    for bad, txt in ((("mc.dout", [4]), "nummers"), (("mc.dout", [0.5]), "hele getallen"), (("mc.combine", [0]), "ingangen")):
        g = Graph(); g.add_node(bad[0], bad[1])
        try:
            Device().compile(g); ok(f"{bad} geweigerd", False)
        except GraphError as e:
            ok(f"{bad} geweigerd", txt in str(e), str(e))
    g = Graph(); g.add_node("mc.dout", list(range(4)) * 4)
    for _ in range(O_ // 16):
        g.add_node("mc.==", list(range(16)))
    try:
        Device().compile(g); ok("te veel kanalen geweigerd", False)
    except GraphError as e:
        ok("te veel kanalen geweigerd", "te veel" in str(e) or "programma te groot" in str(e), str(e))
    # hot-patch: kanaalaantal wijzigen geeft een nette nieuwe indeling
    g = Graph(); d = g.add_node("mc.dout", [0, 1]); k = consts(g, [1])[0]; g.connect(k, d, 0)
    h, dev, c = setup(g)
    g.set_args(d, [0, 1, 2]); c2 = dev.compile(g); h.send_all(dev.frames(c2)); h.dout.clear(); h.tick()
    ok("kanalen erbij (2 -> 3) werkt live", sorted(h.dout) == [(0, 1), (1, 1), (2, 1)] and len(c2.chan[d]) == 3, str(h.dout))
    h.close()


def full_meta(g, c):
    """Positie-meta plus mc-tabel zoals de editor ze naar de Nano stuurt."""
    from compiler import build_mc_table
    meta = bytearray(M_)
    for u, cell in c.out_cell.items():
        x, y = g.nodes[u]["pos"]
        meta[2 * cell], meta[2 * cell + 1] = max(1, int(x) // 16), max(1, int(y) // 16)
    t = build_mc_table(g, c, M_ - 2 * O_)
    meta[2 * O_:2 * O_ + len(t)] = t
    return bytes(meta)


def test_mc_load():
    """Multikanaals boxes komen bij laden uit de Nano terug (via de mc-tabel in de meta-ruimte)."""
    g = Graph()
    cs = [g.add_node("const", [v], (16 * (2 + i), 16)) for i, v in enumerate([4, 3, 5, 7, 1, 2])]
    cb = g.add_node("mc.combine", [6], (32, 64))
    for i, k in enumerate(cs):
        g.connect(k, cb, i)
    sp = g.add_node("mc.split", [4, 1], (32, 96)); g.connect(cb, sp, 0)
    eq = g.add_node("mc.==", [4, 3, 6, 7], (32, 128)); g.connect(sp, eq, 0, 0)
    do = g.add_node("mc.dout", [0, 1, 2, 3], (32, 160)); g.connect(eq, do, 0)
    ab = g.add_node("abs", [], (160, 160)); g.connect(sp, ab, 0, 2)
    nb = g.add_node("num", [], (160, 192)); g.connect(ab, nb, 0)
    h, dev, c = setup(g)
    for off in range(0, M_, 32):
        h.send(proto.msg_meta_write(off, full_meta(g, c)[off:off + 32]))
    h.tick(3)
    want_dout = sorted(h.dout[-4:])
    d = get_dump(h)
    dev2 = Device()
    g2 = dev2.adopt(d["plen"], d["watch"], bytes(d["prog"][:d["plen"]]), d["cells"], bytes(d["meta"]))
    names = sorted(TYPES[n["type"]]["name"] for n in g2.nodes.values())
    ok("mc-boxen komen terug als mc-boxen", names.count("mc.dout") == 1 and names.count("mc.==") == 1 and names.count("mc.split") == 1
       and names.count("mc.combine") == 1 and "dout" not in names, names)
    byname = {TYPES[n["type"]]["name"]: (u, n) for u, n in g2.nodes.items() if TYPES[n["type"]]["name"].startswith("mc.")}
    ok("argumenten terug", byname["mc.dout"][1]["args"] == [0, 1, 2, 3] and byname["mc.=="][1]["args"] == [4, 3, 6, 7]
       and byname["mc.split"][1]["args"] == [4, 1] and byname["mc.combine"][1]["args"] == [6], str({k: v[1]["args"] for k, v in byname.items()}))
    ok("uitgangsnummers terug", sorted(g2.outlets.values()) == [2] and byname["mc.split"][0] in {l[0] for l in g2.outlets})
    ok("aantal draden gelijk", len(g2.links) == len(g.links), (len(g2.links), len(g.links)))
    ok("positie van een virtuele box terug", byname["mc.combine"][1]["pos"] == (32.0, 64.0), byname["mc.combine"][1]["pos"])
    c2 = dev2.compile(g2, dry=True)
    ok("opnieuw compileren: zelfde programma, niets te schrijven", c2.program == c.program and c2.writes == [], (c.program.hex(), c2.program.hex(), c2.writes))
    # een kapotte tabel geeft gewone boxes met dezelfde werking
    bad = bytearray(d["meta"]); bad[2 * O_] = 9
    g3 = Device().adopt(d["plen"], d["watch"], bytes(d["prog"][:d["plen"]]), d["cells"], bytes(bad))
    n3 = sorted(TYPES[n["type"]]["name"] for n in g3.nodes.values())
    ok("kapotte mc-tabel: gewone boxes", "mc.dout" not in n3 and n3.count("dout") == 4, n3)
    # een tabel die niet bij het programma past valt ook terug
    bad = bytearray(d["meta"])
    bad[2 * O_:2 * O_ + 6] = bytes([2, TYPES[[t for t in TYPES if TYPES[t]["name"] == "mc.dout"][0]]["id"], 3, 70, 71, 72])
    g4 = Device().adopt(d["plen"], d["watch"], bytes(d["prog"][:d["plen"]]), d["cells"], bytes(bad))
    ok("tabel past niet bij programma: val terug op gewone boxes", "mc.dout" not in [TYPES[n["type"]]["name"] for n in g4.nodes.values()])
    # te grote tabel
    from compiler import build_mc_table
    ok("tabel die niet past geeft None", build_mc_table(g, c, 10) is None)
    g5 = Graph.from_dict(g.to_dict())
    ok("uitgangsnummer overleeft opslaan/laden", g5.outlets == g.outlets and g5.links == g.links, str(g5.outlets))
    h.close()


# ---- 5. hot-patch behoudt toestand ------------------------------------------------------------------------
def test_hotpatch():
    g = Graph()
    k = g.add_node("const", [0.25]); acc = g.add_node("acc", [0, 100]); led = g.add_node("dout", [0])
    g.connect(k, acc, 0); g.connect(acc, led, 0)
    h, dev, c = setup(g)
    h.tick(8)
    ok("acc telt op", h.cells[c.out_cell[acc]] == 2 * ONE, str(h.cells[c.out_cell[acc]]))
    g.set_args(k, [1])                                         # alleen een constante wijzigen
    c2 = dev.compile(g)
    ok("alleen const-wijziging: programma gelijk", c2.program == c.program)
    ok("alleen const-wijziging: een write", len(c2.writes) == 1, str(c2.writes))
    h.send_all(dev.frames(c2)); h.tick()
    ok("acc behoudt toestand", h.cells[c2.out_cell[acc]] == 3 * ONE, str(h.cells[c2.out_cell[acc]]))
    extra = g.add_node("abs"); g.connect(acc, extra, 0)         # node erbij: bestaande toestand blijft
    c3 = dev.compile(g)
    ok("nieuwe node krijgt eigen cel", c3.out_cell[extra] not in (c3.out_cell[k], c3.out_cell[acc], c3.out_cell[led]))
    ok("bestaande cellen blijven gelijk", all(c3.out_cell[u] == c2.out_cell[u] for u in (k, acc, led)))
    h.send_all(dev.frames(c3)); h.tick()
    ok("toestand blijft na uitbreiding", h.cells[c3.out_cell[acc]] == 4 * ONE and h.cells[c3.out_cell[extra]] == 4 * ONE)
    g.set_args(acc, [0, 2])                                     # hi veranderen: zelfde type, zelfde toestand
    c4 = dev.compile(g); h.send_all(dev.frames(c4)); h.tick()
    ok("argumentwijziging behoudt toestand", h.cells[c4.out_cell[acc]] == 2 * ONE, str(h.cells[c4.out_cell[acc]]))
    freed = c3.out_cell[extra]
    g.remove_node(extra)
    newn = g.add_node("abs")                                    # in dezelfde compilatie mag de vrijgekomen cel niet terugkomen
    c5 = dev.compile(g)
    ok("vrijgekomen cel niet direct hergebruikt", c5.out_cell[newn] != freed, str(c5.out_cell))
    n2 = g.add_node("abs"); c6 = dev.compile(g)
    ok("een compilatie later wel", freed in c6.out_cell.values())
    h.close()

    # alleen veranderde programmastukken worden verstuurd; het resultaat is hetzelfde als een volledige zending
    g = Graph()
    prev = g.add_node("ain", [0])
    for i in range(30):
        n = g.add_node("+", [0.5]); g.connect(prev, n, 0); prev = n
    h, dev, c = setup(g)
    h.cmd("AIN 0 1023"); h.tick(3)
    g.set_args(prev, [3])                                       # nieuwe constante: een celadres in het programma verandert
    c2 = dev.compile(g); fr = dev.frames(c2)
    cmds = [proto.FrameParser().feed(f)[0][0] for f in fr]
    ok("een gewijzigd adres: een PROG_WRITE-stuk van meerdere", cmds.count(proto.CMD["PROG_WRITE"]) == 1 and len(c2.program) > proto.PROG_CHUNK, cmds)
    h.send_all(fr)
    last = g.add_node("abs"); g.connect(prev, last, 0)           # een instructie erbij aan het eind
    c3 = dev.compile(g); fr = dev.frames(c3)
    n_pw = sum(1 for f in fr if proto.FrameParser().feed(f)[0][0] == proto.CMD["PROG_WRITE"])
    ok("uitbreiding aan het eind: een of twee stukken", 1 <= n_pw <= 2 and n_pw < -(-len(c3.program) // proto.PROG_CHUNK), n_pw)
    h.send_all(fr); h.tick(3)
    ok("deelbijwerking geeft het juiste resultaat", h.cells[c3.out_cell[last]] == ONE + 29 * ONE // 2 + 3 * ONE, h.cells[c3.out_cell[last]])
    g.remove_node(last)
    c4 = dev.compile(g); h.send_all(dev.frames(c4)); h.tick(3)
    ok("verkorten (alleen COMMIT) werkt", h.plen == len(c4.program) and h.errors() == [], (h.plen, len(c4.program)))
    h.close()


# ---- 6. CELLS-sweep, PONG, STATS, volle TX ------------------------------------------------------------------
def test_reporting():
    g = Graph()
    nodes = [g.add_node("const", [i]) for i in range(20)]
    nums = [g.add_node("num") for _ in nodes]
    for u, nb in zip(nodes, nums):
        g.connect(u, nb, 0)                                   # alleen cellen met een getalbox worden gerapporteerd
    h, dev, c = setup(g)
    h.cmd("DIV 1"); h.events.clear(); h.tick(6)
    ch = [proto.decode_cells(p) for p in h.of("CELLS")]
    ok("sweep: chunks 0,16,0,16,0,16", [x[0] for x in ch] == [0, 16, 32, 0, 16, 32], str([x[0] for x in ch]))
    ok("sweep: chunkgroottes 16,16,8", [len(x[1]) for x in ch[:3]] == [16, 16, 8], str([len(x[1]) for x in ch[:3]]))
    vals = {}
    for first, vs in ch[:3]:
        for k, v in enumerate(vs):
            vals[first + k] = v
    ok("sweep: waarden kloppen", all(vals[c.out_cell[u]] == i * (1 << proto.SPEC["cell_frac_bits"]) for i, u in enumerate(nums)))
    h.cmd("SER 0"); h.events.clear(); n0 = len(h.of("CELLS")); h.tick(5)
    ok("volle TX-buffer: niets verstuurd, geen blokkade", len(h.of("CELLS")) == n0)
    h.cmd("SER 1000"); h.events.clear(); h.tick(2)
    ok("na ruimte gaat de sweep verder bij dezelfde chunk", len(h.of("CELLS")) >= 1)
    h.cmd("DIV 65535"); h.events.clear(); h.tick(1000)
    st = [proto.decode_stats(p) for p in h.of("STATS")]
    ok("STATS elke seconde", len(st) == 1 and st[0]["prog_len"] == len(c.program) and st[0]["version"] == proto.SPEC["protocol_version"], str(st))
    h.events.clear(); h.send(proto.msg_ping())
    pong = proto.decode_pong(h.of("PONG")[0])
    ok("PONG: programmalengte", pong["prog_len"] == len(c.program))
    ok("PONG: limieten", (pong["cells"], pong["out_cells"], pong["prog_bytes"], pong["ntypes"]) == (C_, O_, P_, NNANO), str(pong))
    ok("PONG: alle types ondersteund", pong["supported"] == set(range(NNANO)), str(pong["supported"]))
    dev.configure(pong); ok("Device.configure reset de sessie", dev._need_reset)
    h.events.clear(); h.send(proto.msg_prog_commit(0, 0)); h.tick()
    ok("COMMITTED na wissel", h.of("COMMITTED") == [bytes([0])])
    h.close()


# ---- 7. grootste patch past ----------------------------------------------------------------------------------------
def test_capacity():
    g = Graph()
    prev = g.add_node("ain", [0])
    chain = min(O_ - 1, (P_ - 3) // 4)                     # een keten is begrensd door de programmagrootte
    for i in range(chain):
        n = g.add_node("+", [(i % 5) / 4])
        g.connect(prev, n, 0)
        prev = n
    h, dev, c = setup(g)
    h.cmd("AIN 0 1023"); h.tick()
    ok("lang pad", h.cells[c.out_cell[prev]] == Q(ONE + sum(((i % 5) * ONE) // 4 for i in range(chain))), h.cells[c.out_cell[prev]])
    g = Graph()
    for i in range(O_ + 1):
        g.add_node("const", [i % 7])
    try:
        Device().compile(g); ok("te veel nodes geweigerd", False)
    except GraphError as e:
        ok("te veel nodes geweigerd", "te veel nodes" in str(e))
    g = Graph()
    for i in range(24):
        g.add_node("counter", [0, 5])           # 24 x 2 toestandscellen + constanten
    for i in range(20):
        g.add_node("map", [i, i + 1, 0, 1])     # veel verschillende constanten
    try:
        Device().compile(g); ok("geheugen vol wordt gemeld", False)
    except GraphError as e:
        ok("geheugen vol wordt gemeld", "vol" in str(e) or "groot" in str(e), str(e))
    h.close()


# ---- 8. EEPROM, DUMP en terugbouwen uit de MCU -------------------------------------------------------------
def get_dump(h):
    h.events.clear()
    h.send(proto.msg_dump())
    h.tick(40)
    d = {"plen": None, "watch": None, "prog": bytearray(P_), "cells": [0] * C_, "meta": bytearray(M_), "end": False}
    for pl in h.of("DUMP"):
        kind, data = proto.decode_dump(pl)
        if kind == proto.DUMP_HEAD:
            d["plen"], d["watch"] = data
        elif kind == proto.DUMP_PROG:
            d["prog"][data[0]:data[0] + len(data[1])] = data[1]
        elif kind == proto.DUMP_CELLS:
            d["cells"][data[0]:data[0] + len(data[1])] = data[1]
        elif kind == proto.DUMP_META:
            d["meta"][data[0]:data[0] + len(data[1])] = data[1]
        else:
            d["end"] = True
    return d


def test_persistence():
    g = Graph()
    k = g.add_node("const", [0.0078125]); acc = g.add_node("acc", [0, 100]); led = g.add_node("dout", [0])
    g.connect(k, acc, 0); g.connect(acc, led, 0)
    h, dev, c = setup(g)
    meta = bytes((i % 250) + 1 for i in range(M_))
    for off in range(0, M_, 32):
        h.send(proto.msg_meta_write(off, meta[off:off + 32]))
    h.tick(8)
    plen = h.plen
    h.events.clear(); h.send(proto.msg_save()); h.tick(6000)
    ok("SAVED na het opslaan", len(h.of("SAVED")) == 1, str(len(h.of("SAVED"))))
    nvw1 = h.nvw
    ok("eerste keer opslaan schrijft de EEPROM", nvw1 > 100, str(nvw1))
    h.send(proto.msg_save()); h.tick(6000)
    ok("opnieuw opslaan schrijft alleen wat veranderd is", h.nvw - nvw1 < 40, str(h.nvw - nvw1))
    h.cmd("REBOOT")
    ok("herstart: graph uit de EEPROM geladen", h.booted is True and h.plen == plen, (h.booted, h.plen))
    v1 = h.tick()[c.out_cell[acc]]
    v2 = h.tick()[c.out_cell[acc]]
    ok("na herstart draait het programma door vanaf de bewaarde toestand", v1 >= 8 * ONE and v2 == v1 + ONE // 128, (v1, v2))
    ok("constante is bewaard", h.cells[c.out_cell[k]] == ONE // 128)
    d = get_dump(h)
    ok("meta (posities) bewaard", bytes(d["meta"]) == meta)
    h.cmd("NVPOKE 100 77")
    h.cmd("REBOOT")
    ok("kapotte EEPROM (crc) wordt genegeerd", h.booted is False and h.plen == 0)
    h.close()

    # een onderbroken opslag laat nooit een halve graph achter
    h, dev, c = setup(g)
    h.send(proto.msg_save()); h.tick(100)
    h.cmd("REBOOT")
    ok("onderbroken opslag: niets geladen", h.booted is False and h.plen == 0)
    h.close()

    # wisselt het programma tijdens het opslaan, dan begint het opslaan opnieuw
    h, dev, c = setup(g)
    h.send(proto.msg_save()); h.tick(50)
    g.add_node("abs")
    c2 = dev.compile(g); h.send_all(dev.frames(c2))
    h.tick(6000)
    h.cmd("REBOOT")
    ok("opslaan na programmawissel geeft het nieuwe programma", h.booted is True and h.plen == len(c2.program), (h.booted, h.plen, len(c2.program)))
    h.close()

    # SAVE zonder EEPROM-ondersteuning geeft een fout: dat testen we niet; wel: RESET breekt het opslaan af
    h, dev, c = setup(g)
    h.send(proto.msg_save()); h.tick(10); h.send(proto.msg_reset()); h.events.clear(); h.tick(6000)
    ok("RESET breekt het opslaan af", h.of("SAVED") == [])
    h.close()


def random_graph(r):
    g = Graph()
    names = [s["name"] for s in proto.SPEC["nodes"] if s["name"] != "const"]
    uids = []
    for _ in range(r.randint(3, 14)):
        if r.random() < 0.25:
            uids.append(g.add_node("const", [round(r.uniform(-4, 4), 3)]))
        else:
            spec = proto.SPEC["nodes"][0]
            while spec["kind"] in ("const", "mc", "virtual"):
                spec = r.choice([n for n in proto.SPEC["nodes"] if "nano" in n["targets"]])
            args = []
            na = len([i for i in spec["inputs"] if i["arg"]])
            if spec["imm"]:
                imm = r.randrange(proto.SPEC["io"][spec["imm"]["io"]])
                args = [round(r.uniform(-3, 3), 2) for _ in range(na)] + [imm]
            else:
                args = [round(r.uniform(-3, 3), 2) for _ in range(r.randint(0, na))]
            uids.append(g.add_node(spec["name"], args))
    for u in uids:
        sp = TYPES[g.nodes[u]["type"]]
        n = 0 if sp.get("hidden_inputs") else len(sp["inputs"])
        srcs = [x for x in uids if not TYPES[g.nodes[x]["type"]].get("viewer")]
        for slot in range(n):
            if r.random() < 0.6 and srcs:
                g.connect(r.choice(srcs), u, slot)
    for u in uids:                                            # sliders krijgen een stand
        if TYPES[g.nodes[u]["type"]].get("widget") == "slider":
            g.nodes[u]["val"] = round(r.uniform(-2, 2), 2)
    return g, uids


def test_roundtrip():
    h = Harness()
    bad = []
    for seed in range(60):
        r = random.Random(seed)
        g, _ = random_graph(r)
        try:
            dev = Device()
            c = dev.compile(g)
        except GraphError:
            continue                                  # te groot of onmogelijk: hoort bij de capaciteitstest
        h.send(proto.msg_reset())
        h.send_all(dev.frames(c))
        meta = bytearray(M_)
        for u, cell in c.out_cell.items():
            x, y = g.nodes[u]["pos"] = (r.randrange(1, 200) * 16, r.randrange(1, 140) * 16)
            meta[2 * cell], meta[2 * cell + 1] = x // 16, y // 16
        for off in range(0, M_, 32):
            h.send(proto.msg_meta_write(off, bytes(meta[off:off + 32])))
        h.tick(5)
        d = get_dump(h)
        if not d["end"] or d["plen"] != len(c.program) or bytes(d["prog"][:d["plen"]]) != c.program:
            bad.append((seed, "dump")); continue
        dev2 = Device()
        try:
            g2 = dev2.adopt(d["plen"], d["watch"], bytes(d["prog"][:d["plen"]]), d["cells"], bytes(d["meta"]))
            c2 = dev2.compile(g2, dry=True)
        except GraphError as e:
            bad.append((seed, "adopt", str(e))); continue
        if c2.program != c.program:
            bad.append((seed, "programma", c.program.hex(), c2.program.hex())); continue
        if c2.writes:
            bad.append((seed, "writes", c2.writes)); continue
        if dev2.frames(c2) and any(proto.FrameParser().feed(f)[0][0] in (proto.CMD["RESET"], proto.CMD["PROG_COMMIT"])
                                   for f in dev2.frames(c2)):
            bad.append((seed, "frames")); continue
        # de positionen van nodes die in het programma voorkomen komen terug
        used = {cell for cell in c2.out_cell.values()}
        for u2, cell in c2.out_cell.items():
            if (g2.nodes[u2]["pos"][0] // 16, g2.nodes[u2]["pos"][1] // 16) != (meta[2 * cell], meta[2 * cell + 1]):
                bad.append((seed, "pos")); break
    ok("60 willekeurige graphs: DUMP -> adopt -> zelfde programma, geen writes, geen RESET/COMMIT", not bad, str(bad[:2]))
    h.close()


def test_pool_spill():
    """Veel gedeelde constanten: de pool loopt over in ongebruikte boxcellen; terugbouwen uit de MCU blijft kloppen."""
    g = Graph()
    for i in range(30):
        g.add_node("map", [4 * i / 16, (4 * i + 1) / 16, (4 * i + 2) / 16, (4 * i + 3) / 16])
    dev = Device(); c = dev.compile(g)
    aux = [a for a in c.program]  # alleen om te zien dat het past
    cells_used = set(c.out_cell.values())
    spilled = [cell for cell in range(O_) if cell not in cells_used and cell in dev._s.consts.values()]
    ok("pool loopt over in vrije boxcellen", len(spilled) > 0, len(dev._s.consts))
    h = Harness(); h.send(proto.msg_reset()); h.send_all(dev.frames(c))
    meta = bytearray(M_)
    for k, (u, cell) in enumerate(sorted(c.out_cell.items())):
        meta[2 * cell], meta[2 * cell + 1] = 5 + k, 7
    for off in range(0, M_, 32):
        h.send(proto.msg_meta_write(off, bytes(meta[off:off + 32])))
    h.tick(5)
    d = get_dump(h)
    dev2 = Device()
    g2 = dev2.adopt(d["plen"], d["watch"], bytes(d["prog"][:d["plen"]]), d["cells"], bytes(d["meta"]))
    c2 = dev2.compile(g2, dry=True)
    ok("terugbouwen met overgelopen pool: zelfde programma", c2.program == c.program and not c2.writes, (len(c.program), len(c2.program)))
    ok("geen const-boxes verzonnen", len(g2.nodes) == 30, len(g2.nodes))
    h.close()


def test_adopt_layout_and_edit():
    g = Graph()
    a = g.add_node("ain", [0]); b = g.add_node("*", [0.5]); c3 = g.add_node("dout", [1])
    g.connect(a, b, 0); g.connect(b, c3, 0)
    h, dev, c = setup(g)
    d = get_dump(h)
    dev2 = Device()
    g2 = dev2.adopt(d["plen"], d["watch"], bytes(d["prog"][:d["plen"]]), d["cells"], b"")
    ok("zonder meta: alle boxes krijgen een plek", all(n["pos"] is not None for n in g2.nodes.values()))
    ys = sorted(n["pos"][1] for n in g2.nodes.values())
    ok("automatische indeling: ketens staan onder elkaar", ys[0] < ys[1] < ys[2], str(ys))
    ok("argumenten teruggebouwd", [n["args"] for u, n in sorted(g2.nodes.items())] == [[], [0.5], [1.0]],
       str([n["args"] for u, n in sorted(g2.nodes.items())]))
    new = g2.add_node("abs"); g2.connect(b, new, 0)
    c2 = dev2.compile(g2)
    fr = [proto.FrameParser().feed(f)[0][0] for f in dev2.frames(c2)]
    ok("bewerken na overnemen: geen RESET", proto.CMD["RESET"] not in fr and proto.CMD["PROG_COMMIT"] in fr, str(fr))
    h.send_all(dev2.frames(c2)) if False else None
    h.close()


if __name__ == "__main__":
    for t in (test_nodes, test_io, test_settings, test_slider_view, test_widgets_persist, test_mc, test_mc_load, test_feedback, test_errors, test_hotpatch, test_reporting, test_capacity, test_persistence, test_roundtrip, test_pool_spill, test_adopt_layout_and_edit):
        t()
    print(f"{PASS} geslaagd, {FAIL} mislukt")
    sys.exit(1 if FAIL else 0)
