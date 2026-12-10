"""Tests voor de tekstmodus (editor/textmode.py), zonder GUI. Draaien: python3 -I test/test_textmode.py

Hoofdeis: heen en weer schakelen verandert niets. Een graph -> tekst -> graph geeft dezelfde uid's, draden en argumenten en
precies hetzelfde MCU-programma; de tekst daarvan is weer dezelfde tekst."""
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "editor"))

from compiler import LOOKUP, TYPES, Device, Graph, GraphError  # noqa: E402
from textmode import TextError, graph_to_text, parse, print_program, text_to_graph  # noqa: E402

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
check("open ingang: standaardwaarde, latere argumenten blijven", g.nodes[by["dsy.svf"]]["args"] == [1000.0, 0.7],
      g.nodes[by["dsy.svf"]]["args"])
g = text_to_graph("f = dsy.svf(adc(0), res: 0.9)\ndac(0) = f.band + f.high\n").graph
by = {names(g)[u]: u for u in g.nodes}
check("ingang bij naam en f.band", g.nodes[by["dsy.svf"]]["args"] == [1000.0, 0.9]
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
check("?: en unaire min", sorted(names(g).values()) == [">", "?:", "adc", "adc", "adc", "dac", "neg"], names(g))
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
g = text_to_graph("dac(0) = add(adc(0))\ndac(1) = sel(adc(1), , 2)\n").graph
check("operatoren als functie met open ingangen", sorted(names(g).values()) == ["+", "?:", "adc", "adc", "dac", "dac"])
g = text_to_graph("// commentaar\n\n   dac(0) = dsy.svf(\n  adc(0),\n  300)   // na de regel\n").graph
check("commentaar, lege regels en doorlopen binnen haakjes", len(g.nodes) == 3)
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
SIMPLE = ["+", "-", "*", "/", "min", "max", "clip", "wrap", "phasor", "sin", "slide", "counter", "?:", "<", "neg", "abs", "mtof"]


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
check("heen-en-terug: 300 willekeurige graphs (zelfde uid's, draden en MCU-programma)", bad == 0, f"{bad} anders")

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

# patches van de gebruiker (als ze naast deze repository staan): heen-en-terug zonder subpatches
for f in sorted((ROOT.parent / "projects").glob("*/*.json")):
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
        if data.get("version") != 2 or "patcher" in json.dumps(data):
            continue
        g = Graph.from_dict(data)
    except Exception:
        continue
    roundtrip(g, f"heen-en-terug: {f.parent.name}/{f.name}")

print("\n" + ("ALLES OK" if failed == 0 else f"{failed} TEST(S) GEFAALD"))
sys.exit(1 if failed else 0)
