"""Tests voor de code editor (editor/textmode.py), zonder GUI. Draaien: python3 -I test/test_textmode.py

Hoofdeis: heen en weer schakelen verandert niets. Een graph -> tekst -> graph geeft dezelfde uid's, draden en argumenten en
precies hetzelfde MCU-programma; de tekst daarvan is weer dezelfde tekst."""
import json
import random
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "editor"))

from compiler import LOOKUP, TYPES, Device, Graph, GraphError  # noqa: E402
from textmode import TextError, graph_shape, graph_to_text, parse, print_program  # noqa: E402
from textmode import text_to_graph as _text_to_graph  # noqa: E402


def text_to_graph(text, old=None, old_keys=None, boxes=False):
    """De meeste tests hier kijken naar losse boxes; de editor maakt expressieboxen (boxes=True, onderaan getest)."""
    return _text_to_graph(text, old, old_keys, boxes)

failed = 0


def check(name, cond, extra=""):
    global failed
    print(("PASS " if cond else "FAIL ") + name + (f"  {extra}" if extra and not cond else ""))
    failed += 0 if cond else 1


def names(g):
    return {u: TYPES[n["type"]]["name"] for u, n in g.nodes.items()}


def program(g):
    try:
        return Device().compile(g, dry=True).program
    except GraphError as e:
        return f"fout: {e}"


def err(text):
    try:
        text_to_graph(text)
    except TextError as e:
        return e
    return None


def roundtrip(g, label):
    """graph -> tekst -> graph: zelfde boxes, draden, programma; en de tekst is stabiel."""
    t, keys = graph_to_text(g)
    b = text_to_graph(t, g, keys)
    g2 = b.graph
    t2, _ = graph_to_text(g2)
    ok = (sorted(g2.nodes) == sorted(g.nodes) and names(g2) == names(g) and sorted(g2.links) == sorted(g.links)
          and g2.block_delays == g.block_delays and not b.new
          and all(g2.nodes[u]["pos"] == g.nodes[u]["pos"] for u in g.nodes)
          and program(g2) == program(g) and t2 == t)
    if not ok:
        print(t)
        print("---")
        print(t2)
    check(label, ok)
    return t


# ---- lezen ----------------------------------------------------------------------------------------------------------------
b = text_to_graph("osc1 = dsy.osc(440) * 0.5\ndac(0) = osc1\n")
g = b.graph
by = {names(g)[u]: u for u in g.nodes}
check("functies en operatoren worden boxes", sorted(names(g).values()) == ["*", "dac", "dsy.osc"], names(g))
check("getal als argument: geen ingang maar argument", g.nodes[by["dsy.osc"]]["args"] == [440.0] and g.nodes[by["*"]]["args"] == [0.5])
check("dac(0) = x: x gaat naar de ingang, 0 is het kanaal", (by["*"], by["dac"], 0) in g.links and g.nodes[by["dac"]]["args"] == [0.0])
check("de naam staat bij de box", g.nodes[by["*"]].get("name") == "osc1")

g = text_to_graph("low, , band = dsy.svf(adc(0), , 0.7)\ndac(0) = low\ndac(1) = band\n").graph
by = {names(g)[u]: u for u in g.nodes}
outs = sorted(g.outlet_of(l) for l in g.links if l[0] == by["dsy.svf"])
check("meerdere uitgangen op volgorde, lege plek slaat over (low=0, band=2)", outs == [0, 2], outs)
check("open ingang: lege plek (pin), latere argumenten blijven", g.nodes[by["dsy.svf"]]["args"] == [None, 0.7],
      g.nodes[by["dsy.svf"]]["args"])
g = text_to_graph("f = dsy.svf(adc(0), res: 0.9)\ndac(0) = f.band + f.high\n").graph
by = {names(g)[u]: u for u in g.nodes}
check("ingang bij naam en f.band", g.nodes[by["dsy.svf"]]["args"] == [None, 0.9]
      and sorted(g.outlet_of(l) for l in g.links if l[0] == by["dsy.svf"]) == [1, 2])
g = text_to_graph("dac(0) = dsy.svf(adc(0), 300).band * 2\n").graph
check("uitgang van een aanroep: dsy.svf(...).band", [g.outlet_of(l) for l in g.links if names(g)[l[0]] == "dsy.svf"] == [2])

# feedback: een naam zonder versie erboven is de vorige sample
g = text_to_graph("x = x * 0.9 + adc(0)\ndac(0) = x\n").graph
an = g.analyze()
check("x = x * 0.9 + ...: een vertraagde draad terug", len(an.broken) == 1 and names(g)[next(iter(an.broken))[0]] == "+")
g = text_to_graph("x = adc(0)\nx = x * 2\ndac(0) = x\n").graph
check("versie erboven: gewone draad, geen vertraging", not g.analyze().broken and len(g.nodes) == 3)
g = text_to_graph("a = b + 1\nb = adc(0)\ndac(0) = a\n").graph
check("vooruit zonder lus: ook een sample vertraagd", len(g.analyze().broken) == 1, g.analyze().broken)
g = text_to_graph("mix = 0\nmix = mix + adc(0)\nmix = mix + adc(1)\ndac(0) = mix\n").graph
check("optellen met versies: geen feedback", not g.analyze().broken and sorted(names(g).values()).count("+") == 2)
g = text_to_graph("y = blk(x) * 0.5\nx = y + adc(0)\ndac(0) = x\n").graph
check("blk(x): draad met blokvertraging, geen sample vertraging", len(g.block_delays) == 1 and not g.analyze().broken)

# operatoren, voorrang, constanten vouwen
g = text_to_graph("y = adc(0) > 0.5 ? adc(1) : -adc(2)\ndac(0) = y\n").graph
check("? en unaire min", sorted(names(g).values()) == [">", "?", "adc", "adc", "adc", "dac", "neg"], names(g))
g = text_to_graph("y = adc(0) * (2 + 3) - 1\ndac(0) = y\n").graph
by = {names(g)[u]: u for u in g.nodes}
check("getallen worden vooraf uitgerekend", g.nodes[by["*"]]["args"] == [5.0] and g.nodes[by["-"]]["args"] == [1.0])
g = text_to_graph("y = 0.5 + adc(0)\ndac(0) = y\n").graph
check("getal op een ingang zonder argument: const-box", "const" in names(g).values())
g = text_to_graph("k = 0.25\nvol = knob(0, 2)\nt = toggle()\ndac(0) = adc(0) * k * vol * t\n").graph
check("k = 0.25 is een const-box, bedieningsboxen met grenzen",
      sorted(n for n in names(g).values() if n in ("const", "knob", "toggle")) == ["const", "knob", "toggle"]
      and [n["args"] for n in g.nodes.values() if TYPES[n["type"]]["name"] == "knob"] == [[0.0, 2.0]])
g = text_to_graph('b = buffer("lus", 48000)\nwrite("lus", phasor(1) * 48000) = adc(0)\ndac(0) = read("lus", "wrap", phasor(0.5) * 48000)\n').graph
check("tekstargumenten tussen aanhalingstekens", sorted(n["args"][0] for n in g.nodes.values() if n["args"] and isinstance(n["args"][0], str))
      == ["lus", "lus", "lus"])
g = text_to_graph("a, b = mc.split(mc.adc(0, 1, 2), 2)\nmc.dac(0, 1) = a\ndac(2) = b\n").graph
check("mc-boxes: kanalen als getallen, mc.split met [genummerde] uitgangen",
      sorted(names(g).values()) == ["dac", "mc.adc", "mc.dac", "mc.split"] and len(g.links) == 3, names(g))
g = text_to_graph("dac(0) = mc.combine(adc(0), adc(1))\n").graph
check("mc.combine: het aantal ingangen volgt uit de aanroep",
      [n["args"] for n in g.nodes.values() if TYPES[n["type"]]["name"] == "mc.combine"] == [[2.0]])
g = text_to_graph('v, n = lookup(adc(0), 4, 5, 8, 3)\ndac(0) = v\ndac(1) = n\nbank("seq", 4, adc(1), , 2)\ndac(2) = read("seq", adc(2))\n').graph
check("lookup(idx, waarden) en bank(naam, grootte, ingangen): de grootte staat vooraan, lege plekken achteraan blijven open",
      sorted((TYPES[n["type"]]["name"], tuple(n["args"])) for n in g.nodes.values() if TYPES[n["type"]]["name"] in ("lookup", "bank")) == [("bank", ("seq", 4.0)), ("lookup", (4.0, 5.0, 8.0, 3.0))]
      and sorted(l[2] for l in g.links if TYPES[g.nodes[l[1]]["type"]]["name"] == "bank") == [0, 2], names(g))
g = text_to_graph("param fb = 0.5\ndac(0) = lookup(adc(0), 1, fb * 2)\n").graph
check("lookup: een parameter in de waarden", [n["args"] for n in g.nodes.values() if TYPES[n["type"]]["name"] == "lookup"] == [[1.0, {"expr": "fb*2"}]]
      and not str(program(g)).startswith("fout"), program(g))
for t_, frag in (('dac(0) = lookup(adc(0))\n', "geef de waarden"), ('bank("seq")\n', "grootte"), ('bank("seq", 2, adc(0), adc(1), adc(2))\n', "2 plekken"),
                 ('bank("seq", x)\n', "grootte"), ('bank("seq", 4, a: adc(0))\n', "bij naam")):
    try:
        text_to_graph(t_); msg = ""
    except TextError as e:
        msg = str(e)
    check(f"code editor weigert {t_.strip()}", frag in msg, msg)
g = Graph()
a_ = g.add_node("adc", [0], (0, 0)); lk_ = g.add_node("lookup", [4.0, 5.0], (0, 60)); g.connect(a_, lk_, 0)
g.connect(lk_, g.add_node("dac", [0], (0, 120)), 0); g.connect(lk_, g.add_node("dac", [1], (60, 120)), 0, 1)
bk_ = g.add_node("bank", ["seq", 5.0], (200, 60)); g.connect(g.add_node("adc", [1], (200, 0)), bk_, 1)
g.connect(g.add_node("adc", [2], (260, 0)), bk_, 4)
rd_ = g.add_node("read", ["seq"], (200, 120)); g.connect(a_, rd_, 0); g.connect(rd_, g.add_node("dac", [2], (200, 180)), 0)
roundtrip(g, "lookup en bank: heen en terug")
g = Graph()                                                    # midi.sysexout: tekst, ingangen (ook open) en bytes door elkaar
sx_ = g.add_node("midi.sysexout", ["hi", None, None, 7.0, None], (0, 60)); g.connect(g.add_node("adc", [0], (0, 0)), sx_, 0)
g.connect(g.add_node("adc", [1], (60, 0)), sx_, 2)
g.add_node("buffer", ["seq", 4.0], (200, 0))
g.connect(g.add_node("adc", [2], (200, 60)), g.add_node("midi.sysexoutbuf", ["seq", "steeds"], (200, 120)), 0)
t_ = roundtrip(g, "midi.sysexout en midi.sysexoutbuf: heen en terug")
check("midi.sysexout in de code: lege plekken blijven staan, ook aan het eind", 'midi.sysexout("hi", ' in t_ and ", , 7, " in t_ and t_.count("midi.sysexout(") == 1, t_)
b_ = text_to_graph('midi.sysexout("ab", , 65, )\n').graph
check("code editor: midi.sysexout(\"ab\", , 65, ) heeft twee ingangen", [n["args"] for n in b_.nodes.values()] == [["ab", None, 65.0, None]])
g = text_to_graph("dac(0) = add(adc(0))\ndac(1) = if(adc(1), , 2)\n").graph
check("operatoren als functie met open ingangen", sorted(names(g).values()) == ["+", "?", "adc", "adc", "dac", "dac"])
g = text_to_graph("// commentaar\n\n   dac(0) = dsy.svf(\n  adc(0),\n  300)   // na de regel\n").graph
check("commentaar, lege regels en doorlopen binnen haakjes", len(g.nodes) == 5 and sorted(names(g).values()).count("comment") == 2)
g = text_to_graph("dac(0) = svf(adc(0), 300).low\n").graph
check("oude naam svf werkt ook (wordt dsy.svf)", "dsy.svf" in names(g).values())

# fouten met regelnummer
for text, want, label in [
    ("dac(0) = y\n", 1, "onbekende naam"),
    ("a = 1\nb = foo(2)\n", 2, "onbekende functie"),
    ("a = dsy.svf(adc(0)).bnd\n", 1, "onbekende uitgang"),
    ("a = adc(0) +\n", 1, "half afgemaakte regel"),
    ("x = adc(0) x\n", 1, "twee dingen op een regel"),
    ("a = knob(adc(0), 1)\n", 1, "grenzen van een knob moeten getallen zijn"),
    ("a = 1\n\n\nb = a b\n", 4, "regelnummer na lege regels"),
    ("dac(99) = adc(0)\n", 1, "kanaal buiten bereik"),
    ("a = b\nb = a\ndac(0) = a\n", 3, "naam die naar zichzelf verwijst (gemeld waar hij gebruikt wordt)"),
    ("a = z(a)\ndac(0) = a\n", None, "lus van alleen z"),
]:
    e = err(text)
    check(f"fout: {label}", e is not None and (want is None or e.line == want), f"{e!r} regel {getattr(e, 'line', None)}")
check("foutmelding noemt de regel", str(err("a = 1\nb = foo(2)\n")).startswith("regel 2:"))

# ---- schrijven en heen-en-terug --------------------------------------------------------------------------------------------
t = roundtrip(text_to_graph("vol = slider(0, 1)\nosc1 = dsy.osc(440) * vol\nlow, , band = dsy.svf(adc(0), 440, 0.5)\n"
                            "fb = dsy.delay(adc(1) + fb * 0.6, 4800)\nx = x * 0.9 + adc(2)\n"
                            "dac(0) = osc1 + low\ndac(1) = band * 0.5 + fb\ndac(2) = blk(x)\nm = meter(osc1)\n").graph,
              "heen-en-terug: voorbeeld uit SPEC.md")
check("de tekst gebruikt de namen uit de graph", "vol = slider(0, 1)" in t and "low, , band = dsy.svf" in t, t)

# een graph uit de node-editor: lussen zonder vaste vertraging (de analyse kiest), delay die zelf de lus breekt
g = Graph()
a = g.add_node("adc", [0])
p = g.add_node("+")
m = g.add_node("*", [0.5])
d = g.add_node("dsy.delay", [4800])
o = g.add_node("dac", [0])
g.connect(a, p, 0); g.connect(m, p, 1); g.connect(p, d, 0); g.connect(d, m, 0); g.connect(d, o, 0)
roundtrip(g, "heen-en-terug: delay-lus uit de node-editor (geen extra sample)")
check("... en de draad naar de delay blijft onvertraagd", not text_to_graph(graph_to_text(g)[0]).graph.analyze().broken)
g = Graph()
a = g.add_node("adc", [0]); p = g.add_node("+"); m = g.add_node("*", [0.9]); o = g.add_node("dac", [1])
g.connect(a, p, 0); g.connect(p, m, 0); g.connect(m, p, 1); g.connect(p, o, 0)
t = roundtrip(g, "heen-en-terug: lus zonder delay (de analyse breekt hem)")

# willekeurige graphs
SIMPLE = ["+", "-", "*", "/", "min", "max", "clip", "wrap", "phasor", "sin", "slide", "counter", "?", "<", "neg", "abs", "mtof"]


def random_graph(rng):
    g = Graph()
    srcs = [g.add_node("adc", [rng.randrange(10)]) for _ in range(rng.randint(1, 3))]
    if rng.random() < 0.5:
        srcs.append(g.add_node("knob", [0, rng.choice([1, 10])]))
    if rng.random() < 0.3:
        srcs.append(g.add_node("const", [rng.choice([0.5, -2, 3])]))
    boxes = []
    for _ in range(rng.randint(2, 12)):
        kind = rng.random()
        if kind < 0.1:
            u = g.add_node("dsy.svf", [rng.choice([200, 1000])][: rng.randint(0, 1)])
        elif kind < 0.15:
            u = g.add_node("dsy.delay", [rng.randint(1, 1000)])
        elif kind < 0.2:
            u = g.add_node("z")
        else:
            name = rng.choice(SIMPLE)
            spec = LOOKUP[name]
            nargs = rng.randint(0, len([i for i in spec["inputs"] if i["arg"]]))
            u = g.add_node(name, [rng.choice([0.5, 2, 100, -1]) for _ in range(nargs)])
        boxes.append(u)
    allb = srcs + boxes
    for u in boxes:
        n = g.nodes[u]
        spec = TYPES[n["type"]]
        for slot in range(len(spec["inputs"])):
            if rng.random() < 0.7:
                s = rng.choice(allb)
                ns = TYPES[g.nodes[s]["type"]]
                outlet = rng.randrange(len(ns["outs"])) if ns["outs"] else 0
                g.connect(s, u, slot, outlet)
    for k in range(rng.randint(1, 3)):
        o = g.add_node("dac", [k])
        g.connect(rng.choice(allb), o, 0)
    for l in list(g.links):
        if rng.random() < 0.1 and not g.block_delay_ok(l):
            g.toggle_block_delay(l)
    for u in g.nodes:
        g.nodes[u]["pos"] = (rng.randrange(800), rng.randrange(600))
    for k in range(rng.choice((0, 0, 1, 2))):                # commentaarboxen
        g.add_node("comment", [f"opmerking {k}"], (rng.randrange(800), rng.randrange(600)))
    return g


rng = random.Random(7)
bad = 0
for i in range(300):
    g = random_graph(rng)
    try:
        g.analyze()
    except GraphError:
        continue                                           # (lus van alleen z): geen geldige graph
    try:
        t, keys = graph_to_text(g)
        b = text_to_graph(t, g, keys)
        g2 = b.graph
        same = (sorted(g2.nodes) == sorted(g.nodes) and sorted(g2.links) == sorted(g.links) and not b.new
                and program(g2) == program(g) and graph_to_text(g2)[0] == t)
    except (TextError, GraphError) as e:
        same, t = False, f"{t if 't' in dir() else ''}\n{e!r}"
    if not same:
        bad += 1
        if bad <= 2:
            print(f"--- graph {i}:\n{t}")
check("heen-en-terug: 300 willekeurige graphs, ook met commentaar (zelfde uid's, draden en MCU-programma)", bad == 0, f"{bad} anders")

# tekst bewerken: boxes houden hun uid, plek en stand; een nieuwe box krijgt een plek bij zijn buren
g = text_to_graph("vol = knob(0, 1)\nf = dsy.svf(adc(0), 300)\ndac(0) = f.low * vol\n").graph
for u in g.nodes:
    g.nodes[u]["pos"] = (100 + 10 * u, 50 * u)
knob = next(u for u in g.nodes if names(g)[u] == "knob")
g.nodes[knob]["val"] = 0.7
t, keys = graph_to_text(g)
b = text_to_graph(t.replace("300", "500").replace(" * vol", " * vol * 0.5"), g, keys)
g2 = b.graph
svf = next(u for u in g.nodes if names(g)[u] == "dsy.svf")
check("argument aanpassen: zelfde box (toestand op de MCU blijft)", svf in g2.nodes and g2.nodes[svf]["args"] == [500.0])
check("stand en plek blijven", g2.nodes[knob].get("val") == 0.7 and g2.nodes[knob]["pos"] == g.nodes[knob]["pos"])
check("nieuwe box: nieuwe uid, bij zijn buren gezet", len(b.new) == 1 and b.new[0] not in g.nodes
      and g2.nodes[b.new[0]]["pos"] != (0, 0))

# printen en weer lezen geeft dezelfde boom
src = "a, , c = dsy.svf(x - -0.5, , 2)\ny = (a + c) * -(b ? 1 : 2)\nz = 1e-05 * add(, 3)\n"
check("printen is stabiel", print_program(parse(print_program(parse(src)))) == print_program(parse(src)), print_program(parse(src)))

# ---- subpatches ------------------------------------------------------------------------------------------------------------
from compiler import def_key, flatten, walk_patchers  # noqa: E402

SUBTXT = """sub verb(time, mix) {
    d = dsy.delay(in(2), time)
    return d * mix, d
}

l, r = verb(adc(0), 0.3, 0.5)
dac(0) = l
dac(1) = r
x = verb(adc(1), 0.2)
dac(2) = x[1]
"""
b = text_to_graph(SUBTXT)
pat = [n for _p, _g, n in walk_patchers(b.graph)]
check("sub: twee subpatch-boxes met de naam en dezelfde inhoud", len(pat) == 2 and all(n["args"] == ["verb"] for n in pat)
      and def_key(pat[0]["sub"]) == def_key(pat[1]["sub"]))
sub0 = pat[0]["sub"]
check("sub: parameters + in(2) = 3 inlets, return = 2 outlets",
      sorted(names(sub0).values()).count("inlet") == 3 and sorted(names(sub0).values()).count("outlet") == 2)
check("sub: inlets heten naar de parameters", [sub0.nodes[u].get("name") for u in sorted(sub0.nodes)
                                              if names(sub0)[u] == "inlet"][:2] == ["time", "mix"])
check("sub: compileert", not isinstance(program(b.graph), str), program(b.graph))
t = roundtrip(b.graph, "sub: heen-en-terug")
check("sub: de tekst heeft een sub-blok", t.startswith("sub verb(") and "return" in t, t)
b2 = text_to_graph(SUBTXT.replace("d * mix", "d * mix * 2"), b.graph, b.keys)
pat2 = [n for _p, _g, n in walk_patchers(b2.graph)]
check("sub bewerken: alle subpatch-boxes veranderen mee, uid's blijven",
      def_key(pat2[0]["sub"]) == def_key(pat2[1]["sub"]) and set(b2.graph.nodes) == set(b.graph.nodes)
      and set(pat[0]["sub"].nodes) <= set(pat2[0]["sub"].nodes))
b3 = text_to_graph("sub leeg(a) {\n    return a\n}\ndac(0) = adc(0)\n")
check("sub die nergens gebruikt wordt: gemeld", b3.unused == ["leeg"])
check("geneste aanroep: sub in sub",
      not isinstance(program(text_to_graph("sub a(x) {\n    return x * 2\n}\nsub b(x) {\n    return a(x) + 1\n}\ndac(0) = b(adc(0))\n").graph), str))
check("out(n) = x in een sub", not isinstance(program(text_to_graph(
    "sub s(x) {\n    out(1) = x * 2\n    out(0) = x\n}\nu, v = s(adc(0))\ndac(0) = v\n").graph), str))
for txt, frag, ln in [
        ("sub a(x) {\n    return a(x)\n}\ndac(0) = a(1)\n", "zichzelf", 2),
        ("sub a(x) {\n    return x\n", "ontbreekt", 1),
        ("return 1\n", "alleen in een sub", 1),
        ("x = in(0)\n", "alleen in een sub", 1),
        ("sub a(x) {\n    return x\n}\ndac(0) = a(1, 2)\n", "1 ingang", 4),
        ("sub a(x) {\n    return x\n}\nsub a(y) {\n    return y\n}\n", "twee keer", 4),
        ("sub a(x) {\n    out(0) = x\n    out(0) = x\n}\ndac(0) = a(1)\n", "twee keer", 3),
        ("sub a(x, x) {\n    return x\n}\n", "twee keer", 1),
        ("sub dac(x) {\n    return x\n}\n", "geen naam", 1),
        ("}\n", "zonder sub", 1)]:
    e = err(txt)
    check(f"sub-fout: {frag}", e is not None and frag in str(e) and e.line == ln, (e, getattr(e, "line", None)))

# een feedbackdraad door een subpatch heen blijft een sample vertraagd (ook in de platte graph)
fb = text_to_graph("sub f(x) {\n    return x * 0.5\n}\ny = f(y + adc(0))\ndac(0) = y\n")
flat = flatten(fb.graph)[0]
check("feedback door een sub: compileert en is een sample vertraagd", not isinstance(program(fb.graph), str)
      and len(flat.analyze().broken) == 1, flat.analyze().broken)
roundtrip(fb.graph, "feedback door een sub: heen-en-terug")

# een naam die een functie is (metro) blijft de naam van het subpatch, ook al heet hij in de tekst metro1
g = text_to_graph("sub m(x) {\n    return x + 1\n}\ndac(0) = m(adc(0))\n").graph
for _p, _g, n in walk_patchers(g):
    n["args"] = ["metro"]
t, keys = graph_to_text(g)
g2 = text_to_graph(t, g, keys).graph
check("subnaam die een functie is: metro1 in de tekst, metro in de nodes",
      "sub metro1(" in t and [n["args"] for _p, _g, n in walk_patchers(g2)] == [["metro"]] and program(g2) == program(g), t)

# ---- commentaar ------------------------------------------------------------------------------------------------------------
CTXT = "// ingang\nx = adc(0) * 0.5 // half\n\n// naar buiten\ndac(0) = x\nsub a(v) { // verdubbel\n    return v * 2\n}\ndac(1) = a(adc(1))\n// slot\n"
cb = text_to_graph(CTXT)
coms = {n["args"][0]: u for u, n in cb.graph.nodes.items() if names(cb.graph)[u] == "comment"}
check("commentaar: // wordt een commentaarbox (ook achter een regel)", sorted(coms) == ["half", "ingang", "naar buiten", "slot"], coms)
check("commentaar: gaat niet naar de MCU", program(cb.graph) == program(text_to_graph(
    "x = adc(0) * 0.5\ndac(0) = x\nsub a(v) {\n    return v * 2\n}\ndac(1) = a(adc(1))\n").graph))
ct, ck = graph_to_text(cb.graph)
check("commentaar: terug boven de regel eronder", ct.index("// half") < ct.index("x = adc1 * 0.5") < ct.index("// naar buiten")
      < ct.index("dac(0) = x") and ct.rstrip().endswith("// slot") and "    // verdubbel" in ct, ct)
roundtrip(cb.graph, "commentaar: heen-en-terug")
cb2 = text_to_graph(ct.replace("dac(0) = x", "dac(0) = x * 2"), cb.graph, ck)
check("commentaar: bewerken houdt de commentaarboxen (uid en plek)",
      all(cb2.graph.nodes[u]["pos"] == cb.graph.nodes[u]["pos"] for u in coms.values()))
# een commentaarbox uit de node-editor: boven de box die er het dichtst onder staat
g = text_to_graph("a = adc(0)\ndac(0) = a\nb = adc(1)\ndac(1) = b\n").graph
pb = next(n["pos"] for u, n in g.nodes.items() if names(g)[u] == "adc" and n["args"] == [1.0])
g.add_node("comment", ["tweede"], (pb[0] + 10, pb[1] - 25))
g.add_node("comment", ["onderaan"], (0, 10000))
t = graph_to_text(g)[0]
check("commentaar uit de nodes: boven de regel van de box eronder", t.index("// tweede") < t.index("b = adc(1)")
      and t.index("// tweede") > t.index("dac(0) = a") and t.rstrip().endswith("// onderaan"), t)
check("commentaar: leeg mag", "//" in graph_to_text(text_to_graph("//\ndac(0) = 1\n").graph)[0])

# ---- for-loops: een loop-box, de compiler rolt hem uit -------------------------------------------------------------------
LTXT = "mix = 0\nfor i in 0..4 {\n    // kanaal\n    dac(i + 2) = dsy.svf(adc(i + 2), 200 * (i + 1), 0.5)\n    mix = mix + adc(i) * i\n}\ndac(0) = mix\n"
lb = text_to_graph(LTXT)
loops = [n for n in lb.graph.nodes.values() if names(lb.graph).get(next(u for u, m in lb.graph.nodes.items() if m is n)) == "for"]
check("for: een loop-box met for i 0 4", len(loops) == 1 and loops[0]["args"] == ["i", 0.0, 4.0], [n["args"] for n in loops])
lbody = loops[0]["sub"]
check("for: binnenin een kopie, i in de argumenten", sorted(n["args"][0]["expr"] for n in lbody.nodes.values()
                                                            if names(lbody)[next(u for u, m in lbody.nodes.items() if m is n)] in ("adc", "dac")
                                                            and n["args"] and isinstance(n["args"][0], dict)) == ["i", "i+2", "i+2"])
check("for: mix gaat erin en eruit (doorgeven)", [lbody.nodes[u]["args"] for u in sorted(lbody.nodes) if names(lbody)[u] in ("inlet", "outlet")]
      == [["mix", 0.0], ["mix", 0.0]])
lflat = flatten(lb.graph)[0]
check("for: uitgerold tot 4 kopieen", sorted(names(lflat).values()).count("dsy.svf") == 4
      and sorted(n["args"][0] for n in lflat.nodes.values() if TYPES[n["type"]]["name"] == "dac") == [0.0, 2.0, 3.0, 4.0, 5.0])
check("for: het doorgeven is een keten van + (geen lus)", len(lflat.analyze().broken) == 0)
check("for: compileert", not isinstance(program(lb.graph), str), program(lb.graph))
lt = roundtrip(lb.graph, "for: heen-en-terug")
check("for: de tekst heeft de loop terug", "for i in 0..4 {" in lt and "    mix = mix + mul1" in lt and lt.index("// kanaal") < lt.index("dac(i + 2)"), lt)
lb2 = text_to_graph(LTXT.replace("0..4", "0..6"), lb.graph, lb.keys)
check("for: een ander aantal houdt de boxes binnenin", set(lb2.graph.nodes) == set(lb.graph.nodes)
      and set(next(n for n in lb2.graph.nodes.values() if n.get("sub"))["sub"].nodes) == set(lbody.nodes)
      and sorted(names(flatten(lb2.graph)[0]).values()).count("dsy.svf") == 6)
for label, txt in [
        ("genest", "s = 0\nfor i in 0..3 {\n    for j in 0..i + 1 {\n        s = s + adc(j) * (i + 1)\n    }\n}\ndac(0) = s\n"),
        ("loop in een sub", "sub filterbank(x) {\n    acc = 0\n    for k in 0..3 {\n        acc = acc + dsy.svf(x, 100 * (k + 1))\n    }\n    return acc\n}\ndac(0) = filterbank(adc(0))\n"),
        ("sub in een loop", "sub half(x) {\n    return x * 0.5\n}\nfor i in 0..4 {\n    dac(i) = half(adc(i))\n}\n"),
        ("0 keer: de waarde gaat er ongewijzigd door", "m = adc(0)\nfor i in 0..0 {\n    m = m * 2\n}\ndac(0) = m\n"),
        ("alleen lezen van buiten", "g = adc(9)\nfor i in 2..6 {\n    dac(i) = adc(i) * g\n}\n")]:
    gl = text_to_graph(txt).graph
    check(f"for {label}: compileert", not isinstance(program(gl), str), program(gl))
    roundtrip(gl, f"for {label}: heen-en-terug")
gs = text_to_graph("s = 0\nfor i in 0..3 {\n    for j in 0..i + 1 {\n        s = s + adc(j)\n    }\n}\ndac(0) = s\n").graph
check("geneste loop: 1 + 2 + 3 kopieen", sorted(names(flatten(gs)[0]).values()).count("adc") == 6)
for txt, frag, ln in [
        ("for i in 0..4 {\n    dac(i) = adc(i)\n", "ontbreekt", 1),
        ("x = adc(0)\nfor i in 0..x {\n    dac(i) = 1\n}\n", "vaste getallen", 2),
        ("for i in 0..4 {\n    for i in 0..2 {\n        dac(i) = 1\n    }\n}\n", "al gebruikt", 2),
        ("for i in 0..1000 {\n    dac(0) = 1\n}\n", "hoogstens", 1),
        ("for i in 0..4 {\n    sub a(x) {\n    }\n}\n", "sub in een loop", 2),
        ("for 3 in 0..4 {\n}\n", "loopvariabele", 1)]:
    e = err(txt)
    check(f"for-fout: {frag}", e is not None and frag in str(e) and e.line == ln, (e, getattr(e, "line", None)))
# een loop-box uit de node-editor: inlet en outlet met dezelfde naam geven door
g = Graph()
c0 = g.add_node("const", [0.0], (0, 0))
L = g.add_node("for", ["i", 0.0, 4.0], (0, 50))
lb_ = g.nodes[L]["sub"]
im = lb_.add_node("inlet", ["mix"], (0, 0)); la = lb_.add_node("adc", [{"expr": "i+2"}], (100, 0))
ls = lb_.add_node("dsy.svf", [], (100, 40)); lp = lb_.add_node("+", [], (0, 80)); lo = lb_.add_node("outlet", ["mix"], (0, 120))
ld = lb_.add_node("dac", [{"expr": "i+2"}], (200, 120))
lb_.connect(la, ls, 0); lb_.connect(im, lp, 0); lb_.connect(ls, lp, 1); lb_.connect(lp, lo, 0); lb_.connect(ls, ld, 0)
g.connect(c0, L, 0)
g.connect(L, g.add_node("dac", [0.0], (0, 200)), 0)
t = roundtrip(g, "loop-box uit de nodes: heen-en-terug")
check("loop-box uit de nodes: mix = 0 ... mix = mix + ...", t.startswith("mix = 0") and "mix = mix + " in t, t)

# patches van de gebruiker (als ze naast deze repository staan): heen-en-terug
for f in sorted((ROOT.parent / "projects").glob("*/*.json")):
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
        if data.get("version") != 2:
            continue
        g = Graph.from_dict(data)
    except Exception:
        continue
    roundtrip(g, f"heen-en-terug: {f.parent.name}/{f.name}")

# ---- tekst -> nodes: een expressiebox per expressie (zoals de editor het doet) -------------------------------------------
def kinds(g):
    return sorted(("[" + n["args"][0] + "]") if TYPES[n["type"]]["kind"] == "expr" else TYPES[n["type"]]["name"]
                  for n in g.nodes.values())


def shape(g):
    return graph_shape(g), len(program(g))


def boxed_roundtrip(text, label):
    """tekst -> expressieboxen -> tekst -> ...: zelfde vorm als met losse boxes, en daarna stabiel: zelfde tekst, uid's en
    plekken. (De tekst verschilt van die van losse boxes: elke losse box is daar een eigen regel.)"""
    loose = text_to_graph(text).graph
    g = text_to_graph(text, boxes=True).graph
    t, keys = graph_to_text(g)
    tl, _ = graph_to_text(loose)
    g2 = text_to_graph(t, g, keys, boxes=True).graph
    t2, keys2 = graph_to_text(g2)
    g3 = text_to_graph(t2, g2, keys2, boxes=True).graph
    t3, _ = graph_to_text(g3)
    ok = (shape(g) == shape(loose) and t2 == t and t3 == t
          and sorted(g3.nodes) == sorted(g2.nodes) and all(g3.nodes[u]["pos"] == g2.nodes[u]["pos"] for u in g2.nodes)
          and shape(g2) == shape(g))
    if not ok:
        print(t)
        print("---")
        print(tl)
    check(label, ok)
    return g


g = text_to_graph("dac(0) = wrap(adc(0) + 5, change(adc(1)), 1)\n", boxes=True).graph
check("expressie met meerdere nodes: een expressiebox (adc erin)", kinds(g) == ["[wrap(adc(0) + 5, change(adc(1)), 1)]", "dac"], kinds(g))
g = text_to_graph("x = adc(1)\ndac(0) = x * 0.5 + adc(0)\n", boxes=True).graph
check("naam van een andere regel: een draad op een pin", kinds(g) == ["[mul(, 0.5) + adc(0)]", "adc", "dac"], kinds(g))
by = {TYPES[n["type"]]["name"]: u for u, n in g.nodes.items()}
check("... de draad gaat naar pin 0", (by["adc"], by["expr"], 0) in g.links, g.links)
g = text_to_graph("x = adc(0)\ndac(0) = x * 0.5\n", boxes=True).graph
check("een node per expressie: een gewone box", kinds(g) == ["*", "adc", "dac"], kinds(g))
g = text_to_graph("k = knob(0, 1)\ndac(0) = adc(0) * k * 2\n", boxes=True).graph
check("bedieningsbox blijft een eigen box met een draad", kinds(g) == ["[mul(adc(0), ) * 2]", "dac", "knob"], kinds(g))
g = text_to_graph("dac(0) = adc(0) * 2 + blk(adc(1))\n", boxes=True).graph
check("blk(...) op een ingang: die node blijft los", kinds(g) == ["+", "[adc(0) * 2]", "adc", "dac"], kinds(g))
g = text_to_graph("f = dsy.svf(adc(0) * 2)\ndac(0) = f.band + f.high\n", boxes=True).graph
e = next(n for n in g.nodes.values() if TYPES[n["type"]]["kind"] == "expr")
check("box met meerdere uitgangen: draden vanaf band en high", sorted(g.outlet_of(l) for l in g.links if g.nodes[l[0]] is e) == [1, 2])
g = text_to_graph("for i in 0..2 {\n    dac(i) = adc(i) * (i + 1) + 0.1\n}\n", boxes=True).graph
body = next(n["sub"] for n in g.nodes.values() if n.get("sub") is not None)
check("in een loop: expressiebox met de loopvariabele", kinds(body) == ["[adc(i) * (i + 1) + 0.1]", "dac"], kinds(body))
for src, label in [
        ("dac(0) = wrap(adc(0) + 5, change(adc(1)), 1)\n", "een box"),
        ("x = adc(1)\ndac(0) = x * 0.5 + adc(0)\n", "draad naar een pin"),
        ("x = x * 0.9 + adc(0)\ndac(0) = x\n", "feedback door de box zelf"),
        ("low, , band = dsy.svf(adc(0) * 2, 440, 0.5)\ndac(0) = low\ndac(1) = band\n", "meerdere uitgangen"),
        ("k = knob(0, 1)\ndac(0) = adc(0) * k * 2\n", "bedieningsbox"),
        ("for i in 0..2 {\n    dac(i) = adc(i) * (i + 1) + 0.1\n}\n", "loop"),
        ("sub v(a) {\n    return a * 0.5 + 1\n}\n\ndac(0) = v(adc(0) + adc(1))\n", "sub")]:
    boxed_roundtrip(src, f"expressieboxen heen-en-terug: {label}")
for f in sorted((ROOT.parent / "projects").glob("*/*.json")):
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
        if data.get("version") != 2:
            continue
        txt, _ = graph_to_text(Graph.from_dict(data))
    except Exception:
        continue
    boxed_roundtrip(txt, f"expressieboxen heen-en-terug: {f.parent.name}/{f.name}")

# ---- parameters: param fb = 0.5; echo(x, time_ms: 6) ---------------------------------------------------------------------
from compiler import flatten as _flat  # noqa: E402
PSRC = ("param fb = 0.5\nparam n = fb * 4 + samplerate / 48000\n\nsub echo(in1) {\n    return wrap(in1, , time_ms) * fb\n}\n\n"
        "dac(0) = adc(0) * n\ndac(1) = echo(adc(1), time_ms: n * 2)\ndac(2) = echo(adc(2), time_ms: 3)\n")
pg = text_to_graph(PSRC).graph
pn = {u: n for u, n in pg.nodes.items()}
check("param: een parameterbox met naam en waarde", sorted(n["args"][0] for n in pn.values() if names(pg)[next(k for k, m in pg.nodes.items() if m is n)] == "param") == ["fb", "n"])
check("param met rekenen: een uitdrukking", any(n["args"] == ["n", {"expr": "fb*4+samplerate/48000"}] for n in pn.values()))
check("een parameter in een expressie: een argument (zoals een loopvariabele)", any(n["args"] == [{"expr": "n"}] for n in pn.values()))
check("echo(x, time_ms: 6): de waarde hoort bij die subpatch-box", sorted(str(n.get("params")) for n in pn.values() if n.get("params"))
      == ["{'time_ms': 3.0}", "{'time_ms': {'expr': 'n*2'}}"])
pf, _ = _flat(pg)
vals = sorted(n["args"][1] for n in pf.nodes.values() if names(pf).get(next(k for k, m in pf.nodes.items() if m is n)) == "wrap")
check("bij het compileren uitgerekend: time_ms = n * 2 = 6 en 3", vals == [3.0, 6.0], vals)
pt, pk = graph_to_text(pg)
check("naar tekst: param-regels en echo(..., time_ms: ...)", "param fb = 0.5" in pt and "param n = fb * 4 + samplerate / 48000" in pt
      and "echo(adc2, time_ms: n * 2)" in pt, pt)
check("param-regels in de volgorde waarin ze gemaakt zijn", pt.index("param fb") < pt.index("param n"), pt)
roundtrip(pg, "parameters: heen-en-terug")
boxed_roundtrip(PSRC, "parameters met expressieboxen: heen-en-terug")
for txt, frag in [("param fb = adc(0)\n", "vaste waarde"), ("param fb = 1\nparam fb = 2\n", "twee keer"),
                  ("param fb = 1\nfb = adc(0)\n", "parameter"), ("param clip = 1\n", "geen naam"),
                  ("sub e(a) {\n    return a * k\n}\ndac(0) = e(adc(0), k: adc(1))\n", "vaste waarde")]:
    e = err(txt)
    check(f"param-fout: {frag}", e is not None and frag in str(e), e)
me = str(err("sub e(a) {\n    return a * k\n}\ndac(0) = e(adc(0))\n"))
check("sub gebruikt k, de box geeft hem niet: fout bij het compileren", me is not None and "e: 'k' heeft hier geen waarde" in me, me)

ps = "sub e(x) {\n    param q = 2\n    return x * q * k\n}\n\ndac(0) = e(adc(0), k: 1)\n"
check("param in een sub: bruikbaar in die sub", err(ps) is None, err(ps))
roundtrip(text_to_graph(ps).graph, "param in een sub: heen-en-terug")
check("param a = b, param b = 1: volgorde maakt niet uit", err("param a = b\nparam b = 1\ndac(0) = adc(0) * a\n") is None)
check("param a = a: fout", err("param a = a\n") is not None)

# @(x, y): de plek van de box van een regel
from textmode import line_boxes  # noqa: E402
ct = "// uitleg\nparam t = 3\nosc1 = dsy.osc(440) * 0.5\nsub e(x) {\n    return x * 0.5\n}\nq = e(osc1)\nfor i in 0..2 {\n    dac(i) = q\n}\n"
cb = text_to_graph(ct)
cx, ck = graph_to_text(cb.graph, places=True)
cl = cx.split("\n")
check("@(x, y) vooraan elke regel met een box (ook commentaar, param, for en in een sub)",
      all(l.startswith("@(") for l in cl if l.strip() and not l.strip().startswith(("sub ", "return", "}"))), cx)
code_col = {len(l) - len(l.split(")", 1)[1].lstrip()) if l.startswith("@(") else len(l) - len(l.lstrip()) for l in cl
            if l.strip() and not l.strip().startswith(("return", "}"))}
check("@(x, y) in een kolom van vaste breedte: de code begint overal op dezelfde plek (of ingesprongen)",
      len({c for c in code_col}) <= 2 and min(code_col) >= len("@(000, 000)") + 2, cx)
check("zonder places: geen @", "@" not in graph_to_text(cb.graph)[0])
moved = "\n".join(re.sub(r"@\([^)]*\)", "@(500, 300)", l) if "osc1 =" in l else l for l in cl)
mb = text_to_graph(moved, cb.graph, ck)
mu = ck[next(k for k in ck if isinstance(k, tuple) and k and isinstance(k[0], tuple) and k[0][1] == "osc1")]
check("@(x, y) aanpassen verplaatst de box", tuple(mb.graph.nodes[mu]["pos"]) == (500, 300), mb.graph.nodes[mu]["pos"])
oline = {u for _sc, u in line_boxes(cx, ck).get(cl.index(next(l for l in cl if "osc1 =" in l)) + 1, ())}
check("de andere boxes van de regel schuiven mee, de rest blijft staan",
      all(tuple(mb.graph.nodes[u]["pos"]) == tuple(cb.graph.nodes[u]["pos"]) for u in cb.graph.nodes if u not in oline)
      and all(mb.graph.nodes[u]["pos"] != cb.graph.nodes[u]["pos"] for u in oline), oline)
lp = text_to_graph("a = adc(0) * 2  @(10, 20)\ndac(0) = a  @(10, 90)  // uit\n", boxes=False).graph
ps_ = sorted(tuple(n["pos"]) for n in lp.nodes.values() if TYPES[n["type"]]["name"] in ("*", "mul", "dac"))
check("een regel met twee boxes: de laatste komt op @, de andere schuift mee", (10, 20) in ps_ and (10, 90) in ps_, ps_)
cm = text_to_graph("// hallo  @(70, 80)\ndac(0) = adc(0)\n").graph
check("@ achter commentaar: plek van de commentaarbox, niet in de tekst", any(n["args"] == ["hallo"] and tuple(n["pos"]) == (70, 80)
                                                                            for n in cm.nodes.values()))
fg = text_to_graph("for i in 0..2 {  @(33, 44)\n    dac(i) = adc(i)\n}\n").graph
check("@ achter for: plek van de loop-box", any(tuple(n["pos"]) == (33, 44) for n in fg.nodes.values()))
lp2 = text_to_graph("@(10, 20)   a = adc(0) * 2\n            // los\n@(10, 90)   dac(0) = a  // uit\n@(5, 5)\n", boxes=False).graph
ps2 = sorted(tuple(n["pos"]) for n in lp2.nodes.values() if TYPES[n["type"]]["name"] in ("*", "mul", "dac"))
check("@ vooraan een regel: zelfde betekenis als achteraan (een lege regel met @ telt niet)",
      (10, 20) in ps2 and (10, 90) in ps2, ps2)
cm2 = text_to_graph("@(70, 80)  // hallo\ndac(0) = adc(0)\n").graph
check("@ vooraan commentaar: plek van de commentaarbox", any(n["args"] == ["hallo"] and tuple(n["pos"]) == (70, 80)
                                                            for n in cm2.nodes.values()))
fg2 = text_to_graph("@(33, 44)  for i in 0..2 {\n               dac(i) = adc(i)\n           }\n").graph
check("@ vooraan for: plek van de loop-box", any(tuple(n["pos"]) == (33, 44) for n in fg2.nodes.values()))
rt = graph_to_text(text_to_graph(cx, cb.graph, ck).graph, places=True)[0]
check("@ vooraan: heen en terug dezelfde tekst", rt == cx, rt)
for txt, frag in [("dac(0) = @(1, 2) adc(0)\n", "einde van de regel"), ("dac(0) = adc(0)  @(1, 2) + 1\n", "einde van de regel"),
                  ("@(1, 2) @(3, 4) dac(0) = adc(0)\n", "vooraan of aan het einde")]:
    e = err(txt)
    check(f"@-fout: {frag}", e is not None and frag in str(e), e)
lb = line_boxes(cx, ck)
check("line_boxes: de regel van osc1 heeft zijn box", any(u == mu for _sc, u in lb.get(cl.index(next(l for l in cl if "osc1 =" in l)) + 1, ())), lb)
check("line_boxes: een regel in de sub hoort bij de sub", any(sc == ("sub", "e") for us in lb.values() for sc, _u in us), lb)

print("\n" + ("ALLES OK" if failed == 0 else f"{failed} TEST(S) GEFAALD"))
sys.exit(1 if failed else 0)
