"""Graph-model, analyse (volgorde + feedback) en compilatie naar het MCU-programma. Geen GUI-afhankelijkheden.

Geheugenmodel van de MCU: een pool van woorden (4 bytes) die de editor indeelt. Het begin is een rij float32-cellen: elke box heeft
een eigen cel (0..out_cells-1); toestand en gedeelde constanten krijgen de hoogste vrije cellen. Daarachter plaatst de editor de
DaisySP-objecten (met de groottes die de MCU in PONG meldt) en de buffers, in het snelle deel (intern RAM) of het grote (SDRAM).
Een ingang is een celadres: een draad wijst naar de uitgangscel van de bron, een losse ingang naar een gedeelde
constante-cel (waarde uit het argument of de standaardwaarde). Toestand van nodes (slide, counter, ...) zit in
cellen aan de bovenkant van de ruimte (eerst out_cells..cells-1, daarna ook ongebruikte boxcellen). Een `Device` houdt bij welke cellen waarvoor in gebruik zijn, zodat een
herhaalde compilatie alleen verschillen hoeft te sturen en de toestand van ongewijzigde nodes blijft bestaan.
"""
import ast
import copy
import heapq
import json
import re
import math
import struct
import zlib
from dataclasses import dataclass, field

import protocol as proto
from protocol import SPEC, msg_mem_write, msg_prog_commit, msg_prog_write, msg_reset

TYPES = {n["id"]: n for n in SPEC["nodes"]}
LOOKUP = {}
for _n in SPEC["nodes"]:
    if _n.get("internal"):                         # alleen voor de compiler (midi.bind), niet te typen
        continue
    for _name in [_n["name"]] + _n["aliases"] + _n["legacy"]:      # legacy: oude namen (bijv. ladder voor dsy.ladder)
        LOOKUP[_name.lower()] = _n
# commentaarbox: bestaat alleen in de editor (niet in nodes.json: dan veranderen de type-id's van de MCU niet)
COMMENT = dict(next(iter(SPEC["nodes"])), id=-1, cname="COMMENT", name="comment", aliases=["//"], legacy=[], kind="comment",
               inputs=[], outs=[], args=[], strs=[{"name": "tekst", "optional": True}], nums=[], imm=None, state=0, immlen=0,
               targets=["pc"], doc="commentaar: tekst op het canvas (// tekst); gaat niet naar de MCU. In de code editor een // regel",
               out="")
for _k in ("widget", "viewer", "dsp", "mc", "hidden_inputs", "internal", "arg"):
    COMMENT.pop(_k, None)
TYPES[COMMENT["id"]] = COMMENT
LOOKUP["comment"] = LOOKUP["//"] = COMMENT
# loop-box: ook alleen in de editor. Binnenin staat een kopie; de compiler rolt hem uit (for i 0 8: i = 0..7)
LOOP = dict(COMMENT, id=-2, cname="LOOP", name="for", aliases=["loop"], kind="loop", strs=[{"name": "var"}],
            nums=[{"name": "van", "default": 0}, {"name": "tot", "default": 4}],
            doc="loop-box: for i 0 8 herhaalt de inhoud voor i = 0..7 (de compiler maakt 8 kopieen). Een argument mag i gebruiken "
                "(dac i+2); een inlet en outlet met dezelfde naam geven hun waarde door aan de volgende kopie (mix = mix + ...)")
TYPES[LOOP["id"]] = LOOP
LOOKUP["for"] = LOOKUP["loop"] = LOOP
# expressiebox: meerdere nodes op een regel in een box, in de notatie van de code editor (wrap(adc(0) + 5, change(), )). Bestaat
# alleen in de editor: het tekstargument is de expressie, `sub` de nodes erin met een inlet per lege plek en een outlet per
# uitgang. De compiler klapt hem open zoals een subpatch; hij deelt niets met andere boxes en je opent hem niet.
EXPR = dict(COMMENT, id=-3, cname="EXPR", name="expr", aliases=[], kind="expr", strs=[{"name": "expressie"}],
            doc="expressiebox: meerdere nodes op een regel, zoals in de code editor: wrap(adc(0) + 5, change(), ). Een lege plek is een pin")
TYPES[EXPR["id"]] = EXPR
LOOKUP["expr"] = EXPR                              # alleen om een opgeslagen patch te laden; typen gaat met haakjes
PARAM = dict(COMMENT, id=-4, cname="PARAM", name="param", aliases=[], kind="param", strs=[{"name": "naam"}],
             nums=[{"name": "waarde", "default": 0}], out="de waarde van de parameter",
             doc="parameter: [fb 0.5] of [n 5 * samplerate]; een vaste waarde (bij het compileren) die je overal met de naam "
                 "gebruikt waar een getal mag ([* fb], wrap(, , fb)), ook in subpatches. Heeft een uitgang, zoals een constante")
TYPES[PARAM["id"]] = PARAM
LOOKUP["param"] = PARAM                            # alleen om een opgeslagen patch te laden; typen gaat met [naam waarde]
# lookup en bank: ook alleen in de editor. De compiler klapt ze open tot gewone nodes (buffer, write, read, const), zie
# macro_sub(); de MCU kent ze niet, dus de type-id's van de MCU blijven gelijk.
LOOKUP_MAX = 128                                   # hoogstens zoveel waarden in een lookup
BANK_MAX = 64                                      # hoogstens zoveel ingangen (plekken) in een bank
LOOKUP_NODE = dict(COMMENT, id=-5, cname="LOOKUP", name="lookup", aliases=[], kind="macro", strs=[], nums=[],
                   inputs=[{"name": "idx", "default": 0, "arg": False,
                            "doc": "plek in de tabel (afgerond naar beneden; buiten de tabel de eerste of laatste waarde)"}],
                   outs=[{"name": "waarde", "doc": "de waarde op plek idx"}, {"name": "grootte", "doc": "het aantal waarden"}],
                   doc="vaste tabel: lookup 4 5 8 3 geeft bij idx 0 de 4, bij idx 1 de 5, enz. De waarden mogen ook parameters en "
                       "rekenen zijn (vast bij het compileren); idx wordt naar beneden afgerond, buiten de tabel de eerste of laatste waarde",
                   out="de waarde op plek idx, en het aantal waarden")
TYPES[LOOKUP_NODE["id"]] = LOOKUP_NODE
LOOKUP["lookup"] = LOOKUP_NODE
BANK = dict(COMMENT, id=-6, cname="BANK", name="bank", aliases=[], kind="macro", inputs=[], outs=[],
            strs=[{"name": "naam"}], nums=[{"name": "grootte", "default": 8}],
            doc="buffer met een ingang per plek: bank naam 8 maakt buffer naam van 8 plekken en schrijft elke sample ingang k op "
                "plek k. Lees hem met read naam (of mc.read, dsy.looper, ...); een aparte buffer met dezelfde naam mag niet",
            out="de grootte van de buffer")
TYPES[BANK["id"]] = BANK
LOOKUP["bank"] = BANK
# midi.note: een box voor de laatst ingedrukte noot, met drie uitgangen. Klapt open tot midi.gate, midi.pitch en midi.vel
# (die de MCU kent); die drie typ je niet meer: een oude patch krijgt bij het laden midi.note met de draad op de goede uitgang.
MIDI_NOTE = dict(COMMENT, id=-7, cname="MIDI_NOTE", name="midi.note", aliases=[], kind="macro", strs=[], nums=[],
                 inputs=[{"name": "ch", "default": 0, "arg": True, "doc": "MIDI-kanaal 0..15"}],
                 outs=[{"name": "gate", "doc": "1 zolang er een noot ingedrukt is, anders 0"},
                       {"name": "pitch", "doc": "nootnummer 0..127 van de laatst ingedrukte noot; blijft staan na loslaten (laat je een "
                                                "noot los terwijl er nog een ingedrukt is, dan die noot)"},
                       {"name": "vel", "doc": "aanslagsterkte 0..1 van de laatste noot-aan"}],
                 doc="noten op MIDI-kanaal ch (0..15): gate, nootnummer en aanslagsterkte van de laatst ingedrukte noot",
                 out="gate, pitch en vel")
TYPES[MIDI_NOTE["id"]] = MIDI_NOTE
LOOKUP["midi.note"] = MIDI_NOTE
OLD_NOTE = {"midi.gate": 0, "midi.pitch": 1, "midi.vel": 2}   # oude losse boxes -> uitgang van midi.note
# midi.sysexout("abc", , 65, ): sysex met vaste tekst/bytes en ingangen (elke lege plek is een ingang, als byte). Klapt open tot
# een eigen buffer met midi.sysexoutbuf (modus verandering): per sample een write per ingang en de sysex-box zelf.
SYSEX_MAX = 254                                    # hoogstens zoveel bytes tussen F0 en F7 (NodeGraph::kSysexMax - 2)
SYSEX_TEXT = dict(COMMENT, id=-8, cname="SYSEX_TEXT", name="midi.sysexout", aliases=[], kind="macro", strs=[], nums=[],
                  inputs=[], outs=[],
                  doc="stuurt sysex F0 ... F7 als een ingang verandert (en bij het laden): midi.sysexout(\"abc\", , 65, ) geeft "
                      "F0 'a' 'b' 'c' <in1> 65 <in2> F7. Tekst (ascii) en getallen staan vast, elke lege plek is een ingang; een "
                      "ingang wordt een byte (afgerond, begrensd op 0..127). Hoogstens 254 bytes",
                  out="")
TYPES[SYSEX_TEXT["id"]] = SYSEX_TEXT
LOOKUP["midi.sysexout"] = SYSEX_TEXT
SYSTEM_CONSTS = {"samplerate": 48000.0, "blocksize": 48.0}   # namen die in een parameter of argument altijd bestaan
MAX_LOOP = 256                                     # hoogstens zoveel kopieen per loop-box
LOOP_MUL = 1000                                    # nummering van de kopieen in de platte graph


# ---- argumenten met een uitdrukking in loopvariabelen: {"expr": "i + 2"} --------------------------------------------------
def is_expr(a) -> bool:
    return isinstance(a, dict) and "expr" in a


_BIN = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b,
        ast.Div: lambda a, b: a / b, ast.Mod: lambda a, b: math.fmod(a, b), ast.FloorDiv: lambda a, b: a // b}


def eval_expr(text, env=None):
    """Rekent een uitdrukking met loopvariabelen uit (+ - * / % en haakjes). env None: onbekende namen tellen als 0 (om te
    controleren zonder loop eromheen)."""
    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in _BIN:
            return _BIN[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
            v = ev(n.operand)
            return -v if isinstance(n.op, ast.USub) else v
        if isinstance(n, ast.Name):
            if env is None:
                return 0
            if n.id not in env:
                raise GraphError(f"'{n.id}' heeft hier geen waarde (geen parameter of loopvariabele met die naam)")
            return env[n.id]
        raise GraphError(f"'{text}': alleen getallen, parameters, loopvariabelen, + - * / % en haakjes")
    try:
        return float(ev(ast.parse(text, mode="eval")))
    except (SyntaxError, ZeroDivisionError, ValueError, TypeError):
        raise GraphError(f"'{text}' is geen geldige uitdrukking")


def subst_expr(a, values):
    """Argument a met de namen uit `values` (naam -> getal of {"expr": ...}) ingevuld; blijft er geen naam over, dan een getal."""
    if not is_expr(a) or not values:
        return a
    def rep(m):
        v = values.get(m.group(0))
        if v is None:
            return m.group(0)
        return f"({v['expr']})" if is_expr(v) else repr(float(v))
    t = re.sub(r"(?<![\w.])[A-Za-z_]\w*(?![\w(])", rep, a["expr"])
    try:
        return eval_expr(t, {})
    except GraphError:
        return {"expr": t}


def arg_value(a, env=None):
    return eval_expr(a["expr"], env) if is_expr(a) else a


def port_name(g, u):
    """De naam van een inlet/outlet (tekstargument, of de naam uit de code editor)."""
    n = g.nodes[u]
    return next((a for a in n["args"] if isinstance(a, str)), None) or n.get("name")
BIND = next(n for n in SPEC["nodes"] if n["name"] == "midi.bind")
TMP_GET = next(n for n in SPEC["nodes"] if n["name"] == "tmp.get")     # blokuitvoering: buffer -> cel in een eiland
TMP_PUT = next(n for n in SPEC["nodes"] if n["name"] == "tmp.put")     # cel -> buffer in een eiland
ZS = next(n for n in SPEC["nodes"] if n["name"] == "z.blk")            # z buiten een lus (met toestand)
DELAY_RD = next(n for n in SPEC["nodes"] if n["name"] == "dsy.delay.rd")   # delay in een lus: lezen (vooraan) ...
DELAY_WR = next(n for n in SPEC["nodes"] if n["name"] == "delay.wr")   # ... en schrijven (na de bron van in/feedback)
DELAY_ID = LOOKUP["dsy.delay"]["id"]
ZB_RD = next(n for n in SPEC["nodes"] if n["name"] == "zb.rd")         # draad met blokvertraging: lezen (vooraan) ...
ZB_WR = next(n for n in SPEC["nodes"] if n["name"] == "zb.wr")         # ... en de bron schrijven (na de bron)
ZB_WORDS = 2 + SPEC["limits"]["block_max"]          # pool-woorden per blokdraad (schrijfplek, vooruit gelezen, ring)
ZB_IDS = 10 ** 9                                   # nummers van de lees/schrijfdelen van blokdraden in de compiler (negatief)
DELAY_LATE = (0, 2)                                # ingangen van delay die pas bij het schrijven nodig zijn (in, feedback)


def delay_late(g, link) -> bool:
    """Een draad naar in/feedback van een delay: die bepaalt de volgorde niet (de delay leest eerst, schrijft later) en is
    nooit een vertraagde draad; zo breekt een delay zelf een lus, zonder extra sample."""
    return g.nodes[link[1]]["type"] == DELAY_ID and link[2] in DELAY_LATE
LIM = SPEC["limits"]
IO = SPEC["io"]


class GraphError(Exception):
    def __init__(self, msg, uid=None):
        super().__init__(msg)
        self.uid = uid


def lookup(name: str):
    return LOOKUP.get(name.lower())


def to_raw(value):
    """Gebruikerswaarde (bijv. 0.5) -> celwaarde van de MCU (float32)."""
    return proto.to_raw(value)


def from_raw(raw) -> float:
    return float(raw)


VALUE_WIDGETS = ("slider", "knob", "toggle", "numbox")      # bedieningsboxen met een stand (`val`) in hun eigen cel


def const_value(node, spec) -> float:
    """Waarde van een const-box (het argument) of van een bedieningsbox (de ingestelde stand, binnen zijn grenzen)."""
    args = node["args"]
    widget = spec.get("widget")
    if widget == "toggle":
        return 1.0 if node.get("val") else 0.0
    if widget in VALUE_WIDGETS:
        lims = widget_limits(node, spec)
        v = node.get("val")
        if lims is None:                                   # numbox zonder grenzen
            return 0.0 if v is None else float(v)
        lo, hi = lims
        return lo if v is None else max(min(lo, hi), min(max(lo, hi), v))
    return args[0] if args else spec["args"][0]["default"]


# MIDI-learn op bedieningsboxen: de soort uit `learn` -> bron van midi.bind. Een noot is bij toggle/trigger 'ingedrukt'
# (bron 3), bij slider/knob/numbox de velocity van die noot (bron 4).
LEARN_WIDGETS = ("slider", "knob", "numbox", "toggle", "trigger")
BIND_SRC = {"cc": 0, "bend": 1, "nrpn": 2, "note": 4, "at": 5, "pat": 6, "prog": 7}
LEARN_KINDS_OF = {"toggle": ("note",), "trigger": ("note",)}            # de rest: alles uit BIND_SRC
NO_NUM = ("bend", "at", "prog")                    # berichten zonder nummer


def midi_bind(node, spec):
    """(kanaal, nummer, modus, lo, hi) van midi.bind voor een bedieningsbox met MIDI-learn, of None.
    modus = bron + 8 x actie (0 schalen naar lo..hi, 1 toggle omzetten, 2 trigger-teller, 3 ruwe waarde)."""
    widget, lr = spec.get("widget"), node.get("learn")
    if widget not in LEARN_WIDGETS or not isinstance(lr, dict):
        return None
    kind = lr.get("kind")
    if kind not in LEARN_KINDS_OF.get(widget, tuple(BIND_SRC)):
        return None
    ch, num = int(lr.get("ch", 0)) & 15, 0 if kind in NO_NUM else int(lr.get("num", 0))
    if widget in ("toggle", "trigger"):
        return ch, num, 3 + 8 * (1 if widget == "toggle" else 2), 0.0, 1.0
    lims = widget_limits(node, spec)
    if lims is None or lims[1] == float("inf"):
        return ch, num, BIND_SRC[kind] + 8 * 3, 0.0, 1.0
    return ch, num, BIND_SRC[kind], float(lims[0]), float(lims[1])


def slider_limits(node, spec):
    args = node["args"]
    return (args[0] if len(args) > 0 and args[0] is not None else spec["inputs"][0]["default"],
            args[1] if len(args) > 1 and args[1] is not None else spec["inputs"][1]["default"])


def widget_limits(node, spec):
    """(min, max) van een slider, knob of numbox; None voor een numbox zonder grenzen (of een box zonder grenzen)."""
    widget = spec.get("widget")
    if widget in ("slider", "knob"):
        return slider_limits(node, spec)
    if widget == "numbox":
        args = node["args"]
        if not args or args[0] is None:
            return None
        return (args[0], args[1]) if len(args) > 1 and args[1] is not None else (args[0], float("inf"))
    return None


def is_dsp(spec) -> bool:
    """DaisySP-node: een object op de MCU, met zijn adres in de pool in de instructie (de editor kiest het)."""
    return bool(spec.get("dsp"))


# ---- blokdeel: wat maar een keer per blok hoeft -------------------------------------------------------------------------
# Bronnen die binnen een blok niet veranderen (bedieningsboxen, MIDI-waarden: die komen tussen de blokken binnen) en
# bewerkingen zonder toestand of bijwerking. Een box met alleen zulke ingangen draait in het blokdeel (eerst, een keer per blok).
CTRL_SOURCES = {"slider", "knob", "toggle", "numbox", "samplerate", "blocksize",
                "midi.cc", "midi.pitch", "midi.vel", "midi.gate", "midi.bend", "midi.nrpn"}
CTRL_PURE = {"+", "-", "*", "/", "%", "neg", "abs", "==", "!=", "<", ">", "<=", ">=", "&&", "||", "!", "&", "|", "^", "~",
             "<<", ">>", "?", "min", "max", "clip", "wrap", "fold", "map", "sin", "mtof",
             "s2ms", "ms2s", "ms2hz", "hz2ms", "s2hz", "hz2s", "num", "buffer"}


def base_name(spec):
    """Naam van het type dat de MCU uitvoert (bij een multikanaals box: het basistype per kanaal)."""
    return spec["mc"]["base"] if mc_role(spec) == "chan" else spec["name"]


def control_rate(g, an, nodes, spec_of) -> set:
    """De boxen die in het blokdeel kunnen: een bron of een pure bewerking waarvan alle ingangen uit het blokdeel komen (via
    een gewone, niet vertraagde draad: een lus blijft per sample). `read`/`write` alleen op een buffer die uitsluitend vanuit
    het blokdeel beschreven wordt (geen `write` per sample, geen looper/granular): schrijven met steeds dezelfde waarde op
    dezelfde plek is per blok hetzelfde als per sample."""
    pos = {u: k for k, u in enumerate(an.order)}
    ins = {}
    for l in g.links:
        ins.setdefault(l[1], []).append(l)

    def buf(u):
        return split_args(nodes[u]["args"])[0][0]
    names = {u: base_name(spec_of[u]) for u in an.order}
    writes = {}
    for u in an.order:
        if names[u] == "write":
            writes.setdefault(buf(u), []).append(u)
    safe = set(writes) | {buf(u) for u in an.order if names[u] == "read"}
    dspbufs = {buf(u) for u in an.order if is_dsp(spec_of[u]) and spec_of[u]["strs"]}
    safe -= dspbufs

    # Een write op een vaste plek (constante index) mag ook in het blokdeel als andere writes in die buffer per sample draaien,
    # zolang elke write in die buffer een vaste plek binnen de buffer heeft en geen andere op dezelfde plek schrijft (zoals de
    # vaste bytes van midi.sysexout naast zijn ingangen). Een DaisySP-object op de buffer kan overal schrijven: dan niet.
    sizes = {}
    for u in an.order:
        if names[u] == "buffer":
            nums = split_args(nodes[u]["args"])[1]
            sizes[buf(u)] = nums[0] if nums and isinstance(nums[0], (int, float)) else None

    def const_index(u):
        link = next((l for l in ins.get(u, ()) if l[2] == 0), None)
        if link is None:
            return 0
        a = nodes[link[0]]["args"] if spec_of[link[0]]["kind"] == "const" else None
        return math.floor(a[0]) if a and isinstance(a[0], (int, float)) else None
    fixed = set()
    for b, ws in writes.items():
        idx = [const_index(w) for w in ws]
        n = sizes.get(b)
        if b in dspbufs or n is None or any(i is None or not 0 <= i < n for i in idx):
            continue
        fixed |= {w for w, i in zip(ws, idx) if idx.count(i) == 1}
    while True:
        ctrl = set()
        for u in an.order:
            name = names[u]
            if not all((spec_of[l[0]]["kind"] == "const" or (l[0] in ctrl and pos[l[0]] < pos[u] and l not in an.broken))
                       and l not in g.block_delays for l in ins.get(u, ())):
                continue
            if name in CTRL_SOURCES or name in CTRL_PURE or (name in ("read", "write") and buf(u) in safe) or u in fixed:
                ctrl.add(u)
        still = {b for b in safe if all(w in ctrl for w in writes.get(b, ()))}
        if still == safe:
            return ctrl
        safe = still


def holds_value(spec) -> bool:
    """Boxen waarvan de waarde in hun eigen cel staat en door de PC geschreven wordt (const, slider, knob, toggle, numbox)."""
    return spec["kind"] == "const" or spec.get("widget") in VALUE_WIDGETS


BUF_MAX = (1 << 24) - 1                             # grootste buffer (samples): het veld in de instructie is 24 bit
NBUF = LIM["buffers"]
FAST_OBJ = 4096                                     # DaisySP-objecten tot zo groot (bytes) gaan bij voorkeur in het snelle deel van de pool
MAXCH = 16                                          # maximaal aantal kanalen van een multikanaals draad


def mc_role(spec):
    """None, 'chan' (een instructie per kanaal), 'combine' of 'split' (alleen draadwerk, geen instructies)."""
    return (spec.get("mc") or {}).get("role")


def split_args(args):
    """Leidende tekstargumenten (buffernaam, modus) en de getallen erachter (een uitdrukking in een loopvariabele telt als 0)."""
    args = [arg_value(a) for a in args]
    k = 0
    while k < len(args) and isinstance(args[k], str):
        k += 1
    return list(args[:k]), list(args[k:])


def strs_error(spec, strs):
    """Melding als de tekstargumenten van een box (buffer/read/write) niet kloppen, anders None."""
    defs = spec["strs"]
    if not defs:
        return f"{spec['name']} heeft geen tekstargumenten" if strs else None
    if len(strs) > len(defs):
        return f"{spec['name']}: te veel woorden (verwacht {' '.join(d['name'] for d in defs)})"
    if not strs:
        return None if defs[0].get("optional") else f"{spec['name']}: geef een {defs[0]['name']}"
    for v, d in zip(strs, defs):
        if "choices" in d and v not in d["choices"]:
            return f"{spec['name']}: {d['name']} moet {', '.join(d['choices'])} zijn"
    return None


def buf_mode(spec, strs) -> int:
    d = spec["strs"][1]
    return d["choices"].index(strs[1] if len(strs) > 1 else d["default"])


def mc_channels(node, spec) -> list:
    """Argumenten per kanaal van een 'chan'-box; zonder argumenten een kanaal met 0."""
    strs, nums = split_args(node["args"])
    if spec["mc"].get("param") == "buf":                 # het aantal kanalen is een argument
        return [0] * int(nums[0] if nums else spec["nums"][0]["default"])
    return nums or [0]


def macro_error(spec, args, partial=False):
    """Melding als de argumenten van een lookup- of bank-box niet kloppen, anders None. Een uitdrukking (parameter) mag bij de
    waarden van lookup; partial: de box wordt nog getypt (een ontbrekende naam meldt de compiler later)."""
    strs = [a for a in args if isinstance(a, str)]
    nums = [a for a in args if not isinstance(a, str)]
    if spec is LOOKUP_NODE:
        if strs:
            return "lookup: alleen getallen (of parameters), bijv. lookup 4 5 8 3"
        if not nums and not partial:
            return "lookup: geef de waarden, bijv. lookup 4 5 8 3"
        if len(nums) > LOOKUP_MAX:
            return f"lookup: hoogstens {LOOKUP_MAX} waarden"
        if any(a is None for a in nums):
            return "lookup: geen lege plekken in de waarden"
        return None
    if spec is SYSEX_TEXT:
        if not args:
            return "midi.sysexout: geef tekst, bytes en/of lege plekken (ingangen), bijv. midi.sysexout(\"abc\", )"
        bad = next((s for s in strs if any(ord(ch) > 127 for ch in s)), None)
        if bad is not None:
            return f"midi.sysexout: alleen ascii-tekens (0..127) in \"{bad}\""
        if any(a is not None and not is_expr(a) and (a != int(a) or not 0 <= a <= 127) for a in nums):
            return "midi.sysexout: een vaste byte is een heel getal 0 t/m 127"
        if sum(len(s) for s in strs) + len(nums) > SYSEX_MAX:
            return f"midi.sysexout: hoogstens {SYSEX_MAX} bytes"
        return None
    if spec is MIDI_NOTE:
        if strs or len(nums) > 1:
            return "midi.note: alleen het kanaal, bijv. midi.note 0"
        v = nums[0] if nums else None
        if v is not None and not is_expr(v) and (v != int(v) or not 0 <= v <= 15):
            return "midi.note: kanaal 0 t/m 15"
        return None
    if spec is BANK:
        if args and not isinstance(args[0], str):
            return "bank: eerst de naam, bijv. bank seq 8"
        err = strs_error(spec, strs) if (strs or not partial) else None
        if err:
            return err
        if len(nums) > 1:
            return "bank: naam en grootte, bijv. bank seq 8"
        if nums and (is_expr(nums[0]) or nums[0] is None or nums[0] != int(nums[0]) or not 1 <= nums[0] <= BANK_MAX):
            return f"bank: grootte 1 t/m {BANK_MAX} (een heel getal)"
    return None


def bank_size(node) -> int:
    nums = [a for a in node["args"] if not isinstance(a, str)]
    try:
        v = int(nums[0]) if nums else int(BANK["nums"][0]["default"])
    except (TypeError, ValueError):
        v = int(BANK["nums"][0]["default"])
    return max(1, min(BANK_MAX, v))


def macro_sub(node, fid=0, used=None):
    """De nodes waar een lookup- of bank-box uit bestaat, als subpatch (inlets/outlets op nummer). De waarden van lookup moeten al
    uitgerekend zijn (flatten); in walk_fids telt alleen het aantal nodes. used: de uitgangen met een draad (flatten); bij
    midi.note vallen de andere nodes weg (de nummers van de rest blijven gelijk), zodat een oude midi.pitch hetzelfde programma geeft. lookup gebruikt een eigen buffer (lookup.<fid>):
    een write per waarde (vaste plek en waarde: die draaien een keer per blok) en een read met clip."""
    spec = TYPES[node["type"]]
    g = Graph()
    if spec is LOOKUP_NODE:
        vals = [a if isinstance(a, (int, float)) else 0.0 for a in node["args"] if not isinstance(a, str)] or [0.0]
        name = f"lookup.{fid}"
        inl, o0, o1 = g.add_node("inlet", [0.0]), g.add_node("outlet", [0.0]), g.add_node("outlet", [1.0])
        b = g.add_node("buffer", [name, float(len(vals))])
        g.connect(b, o1, 0)
        for k, v in enumerate(vals):
            w = g.add_node("write", [name])
            g.connect(g.add_node("const", [float(k)]), w, 0)
            g.connect(g.add_node("const", [float(v)]), w, 1)
        r = g.add_node("read", [name])
        g.connect(inl, r, 0)
        g.connect(r, o0, 0)
    elif spec is SYSEX_TEXT:                           # eigen buffer sysex.<fid> van 2n: het bericht, en de kopie die de MCU bijhoudt
        name = f"sysex.{fid}"
        items = []
        for a in node["args"]:
            if isinstance(a, str):
                items += [float(ord(ch)) for ch in a]
            else:
                items.append(a if a is None else (float(a) if isinstance(a, (int, float)) else 0.0))
        items = items[:SYSEX_MAX] or [None]
        g.add_node("buffer", [name, float(2 * len(items))])
        so = g.add_node("midi.sysexoutbuf", [name, "verandering"])   # verstuurt als een byte verandert (en de eerste keer)
        g.connect(g.add_node("const", [1.0]), so, 0)
        k = 0
        for p, v in enumerate(items):                  # vaste bytes: een keer per blok; ingangen: elke sample (afronden doet de MCU)
            w = g.add_node("write", [name])
            g.connect(g.add_node("const", [float(p)]), w, 0)
            if v is None:
                g.connect(g.add_node("inlet", [float(k)]), w, 1)
                k += 1
            else:
                g.connect(g.add_node("const", [v]), w, 1)
    elif spec is MIDI_NOTE:                            # midi.gate, midi.pitch, midi.vel op hetzelfde kanaal
        ch = next((a for a in node["args"] if a is not None), None)
        inl = g.add_node("inlet", [0.0])
        for k, name in enumerate(("midi.gate", "midi.pitch", "midi.vel")):
            u = g.add_node(name, [ch] if ch is not None else [])
            g.connect(u, g.add_node("outlet", [float(k)]), 0)
            if ch is None:                             # kanaal via een draad (of de standaard 0)
                g.connect(inl, u, 0)
            if used is not None and k not in used:
                g.remove_node(u)
    else:                                              # bank naam n: buffer naam n, ingang k schrijft op plek k
        name = next((a for a in node["args"] if isinstance(a, str)), "")
        n = bank_size(node)
        o = g.add_node("outlet", [0.0])
        g.connect(g.add_node("buffer", [name, float(n)]), o, 0)
        for k in range(n):
            inl = g.add_node("inlet", [float(k)])
            w = g.add_node("write", [name])
            g.connect(g.add_node("const", [float(k)]), w, 0)
            g.connect(inl, w, 1)
    return g


def convert_old_notes(g, deep=False) -> int:
    """Oude losse midi.gate/midi.pitch/midi.vel-boxes worden midi.note; hun draden komen op uitgang gate, pitch of vel.
    deep: ook in subpatches (from_dict doet die zelf). Geeft het aantal omgezette boxes."""
    k = sum(convert_old_notes(n["sub"], True) for n in g.nodes.values() if n.get("sub") is not None) if deep else 0
    for u, n in g.nodes.items():
        out = OLD_NOTE.get(TYPES[n["type"]]["name"])
        if out is None:
            continue
        n["type"] = MIDI_NOTE["id"]
        for l in g.links:
            if l[0] == u:
                if out:
                    g.outlets[l] = out
                else:
                    g.outlets.pop(l, None)
        k += 1
    return k


def port_nr(node):
    """Het nummer van een inlet/outlet ([in 0 naam]: het eerste getal in de args), of None (oude patch, nog niet genummerd)."""
    v = next((a for a in node["args"] if isinstance(a, (int, float)) and not isinstance(a, bool)), None)
    return None if v is None else int(v)


def ports_of(sub, kind):
    """De inlet- of outlet-boxen van een subpatch op nummer ([in 0], [in 1], ...): de volgorde bepaalt de in-/uitgang van de
    box. Boxen zonder nummer (nog niet genummerd) komen erachter, van links naar rechts."""
    uids = [u for u, n in sub.nodes.items() if TYPES[n["type"]]["name"] == kind]
    return sorted(uids, key=lambda u: (port_nr(sub.nodes[u]) is None, port_nr(sub.nodes[u]) or 0, sub.nodes[u]["pos"][0], u))


def number_ports(g, deep=True):
    """Geeft inlets/outlets zonder nummer er een: na de genummerde, van links naar rechts (zo hadden oude patches hun
    volgorde). deep: ook in subpatches, loop-boxen en expressieboxen."""
    for kind in ("inlet", "outlet"):
        uids = ports_of(g, kind)
        used = {port_nr(g.nodes[u]) for u in uids} - {None}
        k = 0
        for u in uids:
            if port_nr(g.nodes[u]) is None:
                while k in used:
                    k += 1
                g.nodes[u]["args"] = [a for a in g.nodes[u]["args"] if isinstance(a, str)] + [float(k)]
                used.add(k)
    if deep:
        for n in g.nodes.values():
            if n.get("sub") is not None:
                number_ports(n["sub"])


def port_problem(sub):
    """Een melding als de nummers van de inlets/outlets niet 0, 1, 2, ... zijn (een gat of twee keer hetzelfde), of None."""
    for kind, word in (("inlet", "in"), ("outlet", "out")):
        nrs = [port_nr(sub.nodes[u]) for u in ports_of(sub, kind)]
        nrs = [k for k in nrs if k is not None]
        dup = next((k for k in nrs if nrs.count(k) > 1), None)
        if dup is not None:
            return f"twee keer [{word} {dup}]"
        gap = next((k for k in range(len(nrs)) if k not in nrs), None)
        if gap is not None:
            return f"[{word} {gap}] ontbreekt"
    return None


def n_inputs_of(node, spec) -> int:
    if spec.get("hidden_inputs"):
        return 0
    if spec["kind"] in ("sub", "loop", "expr"):
        return len(ports_of(node["sub"], "inlet"))
    if mc_role(spec) == "combine":
        return int(node["args"][0]) if node["args"] else int(spec["args"][0]["default"])
    if spec is BANK:
        return bank_size(node)
    if spec is SYSEX_TEXT:
        return sum(1 for a in node["args"] if a is None)
    return len(spec["inputs"])


def filled_inputs(node, spec) -> set:
    """De ingangen met een getal in de box (een argument): die hebben geen pin. Een lege plek (None) is een pin."""
    if spec["kind"] in ("sub", "loop", "expr", "comment", "port") or mc_role(spec) or spec.get("hidden_inputs"):
        return set()
    nums = [a for a in node["args"] if not isinstance(a, str)]
    return {i for k, i in enumerate(arg_slots(spec)) if k < len(nums) and nums[k] is not None}


def visible_inputs(node, spec) -> list:
    """De ingangen die een pin hebben, van links naar rechts (de nummers blijven die van alle ingangen)."""
    filled = filled_inputs(node, spec)
    return [i for i in range(n_inputs_of(node, spec)) if i not in filled]


def clear_arg(node, slot) -> None:
    """Een draad op ingang `slot`: een getal in de box voor die ingang wordt een lege plek (de draad wint)."""
    spec = TYPES[node["type"]]
    if slot not in filled_inputs(node, spec):
        return
    k = arg_slots(spec).index(slot)
    j = [i for i, a in enumerate(node["args"]) if not isinstance(a, str)][k]
    node["args"][j] = None
    if not spec["imm"] and not spec["nums"]:
        while node["args"] and node["args"][-1] is None:   # lege plekken aan het einde hoeven niet
            node["args"].pop()


def drop_wired_args(g) -> None:
    """Oude patch: een draad op een ingang met een getal. De draad won al; het getal wordt een lege plek."""
    for _s, d, slot in g.links:
        clear_arg(g.nodes[d], slot)
    for n in g.nodes.values():
        if n.get("sub") is not None:
            drop_wired_args(n["sub"])


def n_outlets_of(node, spec) -> int:
    if spec.get("viewer") or spec["name"] == "outlet" or spec["kind"] == "comment":
        return 0
    if spec["kind"] in ("sub", "loop", "expr"):
        return len(ports_of(node["sub"], "outlet"))
    if mc_role(spec) == "split":
        return len(node["args"]) + 1                 # een uitgang per groep plus een voor de rest
    if spec["outs"]:
        return len(spec["outs"])                     # midi.in: status, d1, d2, nieuw
    return 1


def n_outs(spec) -> int:
    """Aantal uitgangscellen van een gewone node: 1, of meer bij een node met meerdere uitgangen (achter elkaar: dst, dst+1, ...)."""
    return max(1, len(spec["outs"]))


def mc_args_error(spec, args, partial=False):
    """Melding als de argumenten van een multikanaals box niet kloppen, anders None."""
    role = mc_role(spec)
    if role is None:
        return None
    strs, args = split_args(args)
    if spec["strs"] and (strs or not partial):
        err = strs_error(spec, strs)
        if err:
            return err
    if spec["mc"].get("param") == "buf":
        if len(args) > len(spec["nums"]) or any(v != int(v) or not 1 <= v <= MAXCH for v in args):
            return f"{spec['name']}: kies 1 t/m {MAXCH} kanalen"
        return None
    if any(v != int(v) for v in args):
        if role != "chan" or spec["mc"]["param"] == "imm":
            return f"{spec['name']}: alleen hele getallen"
    if role == "combine":
        if len(args) > 1 or (args and not 1 <= args[0] <= MAXCH):
            return f"{spec['name']}: kies 1 t/m {MAXCH} ingangen"
    elif role == "split":
        if len(args) > MAXCH or any(v < 0 for v in args):
            return f"{spec['name']}: maximaal {MAXCH} groepen van 0 of meer kanalen"
    else:
        if len(args) > MAXCH:
            return f"{spec['name']}: maximaal {MAXCH} kanalen"
        if spec["mc"]["param"] == "imm":
            base = LOOKUP[spec["mc"]["base"]]
            lim = IO[base["imm"]["io"]]
            if any(not 0 <= v < lim for v in args):
                return f"{spec['name']}: nummers 0 t/m {lim - 1}"
    return None


def arg_slots(spec) -> list:
    """Indexen van de ingangen die een argument in de box kunnen krijgen, in volgorde."""
    return [i for i, inp in enumerate(spec["inputs"]) if inp["arg"]]


def max_args(spec) -> int:
    if spec is LOOKUP_NODE:
        return LOOKUP_MAX
    if spec is SYSEX_TEXT:
        return SYSEX_MAX
    role = mc_role(spec)
    if role == "combine":
        return 1
    if role:
        return MAXCH if spec["mc"].get("param") != "buf" else len(spec["strs"]) + len(spec["nums"])
    if spec["kind"] == "const":
        return len(spec["args"])
    return len(arg_slots(spec)) + (1 if spec["imm"] else 0) + len(spec["strs"]) + len(spec["nums"])


def arg_names(spec) -> list:
    if spec is LOOKUP_NODE:
        return ["w0", "w1", "..."]
    if spec is SYSEX_TEXT:
        return ["\"tekst\"", "byte", "(leeg: ingang)", "..."]
    role = mc_role(spec)
    if role == "combine":
        return [spec["args"][0]["name"]]
    if role and spec["mc"].get("param") != "buf":
        return ["n1", "n2", "..."]
    if spec["kind"] == "const":
        return [a["name"] for a in spec["args"]]
    names = [d["name"] for d in spec["strs"]]
    if role:
        return names + [d["name"] for d in spec["nums"]]
    names += [spec["inputs"][i]["name"] for i in arg_slots(spec)]
    if spec["imm"]:
        names.append(spec["imm"]["name"])
    return names + [d["name"] for d in spec["nums"]]


def default_args(spec) -> list:
    return []


# ---------------------------------------------------------------------------------------------
@dataclass
class Analysis:
    order: list                              # uid's van instructies in uitvoervolgorde (z-nodes laatst)
    broken: set = field(default_factory=set)  # links (src, dst, slot) die automatisch een sample vertraging kregen


def _tarjan(nodes, edges):
    succ = {u: [] for u in nodes}
    for s, d, _ in edges:
        succ[s].append(d)
    index, low, on, stack, out = {}, {}, set(), [], []
    counter = [0]

    def visit(v):
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on.add(v)
        for w in succ[v]:
            if w not in index:
                visit(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = []
            while True:
                w = stack.pop()
                on.discard(w)
                comp.append(w)
                if w == v:
                    break
            out.append(comp)

    for v in sorted(nodes):
        if v not in index:
            visit(v)
    return out


MIDI_OUTS = {"midi.ccout", "midi.nrpnout", "midi.noteout", "midi.sysexoutbuf"}   # hun berichten moeten in de volgorde van de samples blijven


def plan_blocks(sample, edges, together, pos, zset=frozenset()):
    """Verdeelt het sampledeel in blokken en eilanden. sample: uid's in de volgorde van de analyse; edges: (bron, doel) tussen
    die boxen (alle draden, ook vertraagde en die uit een z); together: groepen die samen per sample moeten (vertraagde draden,
    gebruikers van een buffer die per sample beschreven wordt, MIDI-uit); pos: uid -> plaats in de analyse; zset: de z-boxen.
    Een lus (sterk samenhangend) wordt een eiland; groepen die elkaar via een pad buiten de groep raken worden samengevoegd tot
    de samengetrokken graph geen lus meer heeft (een eiland moet in een keer kunnen draaien). Geeft [(eiland, [uid, ...])] in
    uitvoervolgorde; binnen een eiland de volgorde van de analyse (dus dezelfde vertragingen als bij uitvoering per sample)."""
    parent = {u: u for u in sample}

    def find(u):
        while parent[u] != u:
            parent[u] = parent[parent[u]]
            u = parent[u]
        return u

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            lo, hi = sorted((ra, rb), key=pos.get)
            parent[hi] = lo
    marked = set()
    eset = set(edges)
    for comp in _tarjan(sample, [(a, b, 0) for a, b in eset]):
        if len(comp) > 1 or (comp[0], comp[0]) in eset:
            marked.update(comp)
            for x in comp[1:]:
                union(comp[0], x)
    for grp in together:
        grp = [u for u in grp if u in parent]
        marked.update(grp)
        for x in grp[1:]:
            union(grp[0], x)
    while True:
        cedges = {(find(a), find(b)) for a, b in eset if find(a) != find(b)}
        units = sorted({find(u) for u in sample}, key=pos.get)
        merged = False
        # een z in een eiland die door een ander eiland gelezen wordt: samen. Het andere eiland zou zijn cel met tmp.get
        # overschrijven met de vertraagde waarde, en dan mist de z zijn laatste ingang voor het volgende blok.
        for a, b in sorted(eset, key=lambda e: (pos[e[0]], pos[e[1]])):
            if a in zset and a in marked and b in marked and find(a) != find(b):
                union(a, b)
                merged = True
        if merged:
            continue
        for comp in _tarjan(units, [(a, b, 0) for a, b in cedges]):
            if len(comp) > 1:
                marked.update(u for u in sample if find(u) in comp)
                for x in comp[1:]:
                    union(comp[0], x)
                merged = True
        if not merged:
            break
    members = {}
    for u in sorted(sample, key=pos.get):
        members.setdefault(find(u), []).append(u)
    indeg = {r: 0 for r in members}
    succ = {r: [] for r in members}
    for a, b in cedges:
        succ[a].append(b)
        indeg[b] += 1
    heap = [(pos[members[r][0]], r) for r, k in indeg.items() if k == 0]
    heapq.heapify(heap)
    out = []
    while heap:
        _k, r = heapq.heappop(heap)
        out.append((r in {find(u) for u in marked}, members[r]))
        for d in succ[r]:
            indeg[d] -= 1
            if indeg[d] == 0:
                heapq.heappush(heap, (pos[members[d][0]], d))
    return out


class Graph:
    def __init__(self):
        self.nodes = {}     # uid -> {"type": int, "args": [float, ...], "pos": (x, y)}
        self.links = []     # (src_uid, dst_uid, slot), in volgorde van aanmaken
        self.fixed_delays = set()   # draden die vast een sample vertraging hebben (bij het laden uit de MCU)
        self.block_delays = set()   # draden met een blokvertraging (zelf gekozen): de lezer krijgt de bron van een blok eerder
        self.outlets = {}   # draad -> uitgangsnummer van de bron, alleen als dat niet 0 is (mc.split heeft er meer dan een)
        self._next_uid = 1

    # ---- bewerken ---------------------------------------------------------
    def add_node(self, type_name: str, args=None, pos=(0, 0), uid=None) -> int:
        spec = lookup(type_name)
        if spec is None:
            raise GraphError(f"onbekende node '{type_name}'")
        if uid is None:
            uid = self._next_uid
        self._next_uid = max(self._next_uid, uid + 1)
        self.nodes[uid] = {"type": spec["id"], "args": list(args or []), "pos": tuple(pos)}
        if spec["kind"] in ("sub", "loop", "expr"):
            self.nodes[uid]["sub"] = Graph()
        return uid

    def remove_node(self, uid: int):
        self.nodes.pop(uid, None)
        self.links = [l for l in self.links if uid not in (l[0], l[1])]
        self.fixed_delays = {l for l in self.fixed_delays if uid not in (l[0], l[1])}
        self.block_delays = {l for l in self.block_delays if uid not in (l[0], l[1])}
        self._sync_outlets()

    def set_args(self, uid: int, args):
        self.nodes[uid]["args"] = list(args)

    def _sync_outlets(self):
        keep = set(self.links)
        self.outlets = {l: o for l, o in self.outlets.items() if l in keep}

    def outlet_of(self, link) -> int:
        return self.outlets.get(tuple(link), 0)

    def connect(self, src: int, dst: int, slot: int, outlet: int = 0):
        if src not in self.nodes or dst not in self.nodes:
            raise GraphError("onbekende node")
        if TYPES[self.nodes[src]["type"]]["kind"] == "comment":
            raise GraphError("commentaar heeft geen uitgang", src)
        if slot >= n_inputs_of(self.nodes[dst], TYPES[self.nodes[dst]["type"]]):
            raise GraphError("deze node heeft die ingang niet", dst)
        if outlet >= max(1, n_outlets_of(self.nodes[src], TYPES[self.nodes[src]["type"]])):
            raise GraphError("deze node heeft die uitgang niet", src)
        self.fixed_delays = {l for l in self.fixed_delays if not (l[1] == dst and l[2] == slot)}
        self.block_delays = {l for l in self.block_delays if not (l[1] == dst and l[2] == slot)}
        self.links = [l for l in self.links if not (l[1] == dst and l[2] == slot)]  # een draad per ingang
        self.links.append((src, dst, slot))
        clear_arg(self.nodes[dst], slot)                     # een ingang met een draad heeft geen getal in de box
        self._sync_outlets()
        if outlet:
            self.outlets[(src, dst, slot)] = outlet

    def disconnect(self, src: int, dst: int, slot: int):
        self.links = [l for l in self.links if l != (src, dst, slot)]
        self.fixed_delays.discard((src, dst, slot))
        self.block_delays.discard((src, dst, slot))
        self._sync_outlets()

    def prune_links(self) -> bool:
        """Draden naar ingangen of van uitgangen die (na een andere argumentenlijst) niet meer bestaan vervallen; een ingang
        met een getal in de box heeft geen pin, dus ook geen draad."""
        keep = [l for l in self.links
                if l[2] in visible_inputs(self.nodes[l[1]], TYPES[self.nodes[l[1]]["type"]])
                and self.outlet_of(l) < n_outlets_of(self.nodes[l[0]], TYPES[self.nodes[l[0]]["type"]])]
        changed = len(keep) != len(self.links)
        self.links = keep
        self.fixed_delays = {l for l in self.fixed_delays if l in set(keep)}
        self.block_delays = {l for l in self.block_delays if l in set(keep)}
        self._sync_outlets()
        return changed

    def block_delay_ok(self, link) -> str:
        """Waarom deze draad geen blokvertraging kan krijgen ('' = kan wel): alleen tussen twee gewone boxen met een kanaal."""
        src, dst, _slot = link
        for u in (src, dst):
            sp = TYPES[self.nodes[u]["type"]]
            if sp["kind"] in ("sub", "port", "virtual", "expr") or mc_role(sp) == "chan" or n_outs(sp) > 1:
                return "blokvertraging kan alleen op een draad tussen twee gewone boxen (geen subpatch, expressiebox, mc of box met meer uitgangen)"
        return ""

    def toggle_block_delay(self, link) -> str:
        """Blokvertraging op een draad aan/uit. Geeft een melding."""
        link = tuple(link)
        if link not in self.links:
            return ""
        if link in self.block_delays:
            self.block_delays.discard(link)
            return "blokvertraging uit"
        why = self.block_delay_ok(link)
        if why:
            return why
        self.block_delays.add(link)
        self.fixed_delays.discard(link)
        return "blokvertraging aan: de draad levert de bron van een blok eerder (een lus erdoor rekent per blok)"

    # ---- analyse ----------------------------------------------------------
    def analyze(self) -> Analysis:
        """Uitvoervolgorde en feedback. Alleen draden tussen gewone nodes bepalen de volgorde; een draad uit een
        z-node leest per definitie de vorige sample. Lussen tussen gewone nodes worden automatisch doorbroken
        op de laatst gemaakte draad van de lus (die draad leest dan ook de vorige sample)."""
        ops = [u for u, n in self.nodes.items() if TYPES[n["type"]]["kind"] in ("op", "mc")]
        zs = [u for u, n in self.nodes.items() if TYPES[n["type"]]["kind"] == "delay"]
        opset = set(ops)
        # een draad met blokvertraging telt niet voor de volgorde (de lezer krijgt de bron van een blok eerder) en is nooit vertraagd
        indexed = [(i, l) for i, l in enumerate(self.links) if l[0] in opset and l[1] in opset and l not in self.block_delays]
        broken = {l for _, l in indexed if l in self.fixed_delays and not delay_late(self, l)}
        cut = set()                                      # draden naar in/feedback van een delay die een lus breken
        while True:
            active = [(i, l) for i, l in indexed if l not in broken and l not in cut]
            comps = _tarjan(ops, [l for _, l in active])
            bad = [set(c) for c in comps if len(c) > 1 or any(l[0] == l[1] == c[0] for _, l in active)]
            if not bad:
                break
            for comp in bad:
                cand = [(i, l) for i, l in active if l[0] in comp and l[1] in comp]
                dl = [x for x in cand if delay_late(self, x[1])]
                if dl:
                    cut.add(max(dl)[1])                  # een delay in de lus: die breekt hem (geen extra sample)
                else:
                    broken.add(max(cand)[1])
        active = [l for _, l in indexed if l not in broken and l not in cut]
        # een vaste vertraging (uit de MCU of uit de code editor) blijft vertraagd, ook als hij geen lus breekt: de lezer moet
        # dan voor de bron komen. Lukt dat niet (twee vaste draden die elkaar tegenspreken), dan alleen de gewone volgorde.
        rev = [(l[1], l[0], l[2]) for _, l in indexed
               if l in broken and l in self.fixed_delays and l[0] != l[1] and not delay_late(self, l)]
        # midi.sysexoutbuf leest zijn buffer zonder draad van de writes: die moeten eerst (anders een sample te laat, en bij
        # midi.sysexout een eerste bericht met nullen). Alleen een volgorde, geen draad; geeft het een lus, dan zonder.
        def bufname(u):
            return next((a for a in self.nodes[u]["args"] if isinstance(a, str)), None)
        sx = [u for u in ops if TYPES[self.nodes[u]["type"]]["name"] == "midi.sysexoutbuf"]
        after = [(w, u, -1) for u in sx for w in ops
                 if TYPES[self.nodes[w]["type"]]["name"] == "write" and bufname(w) == bufname(u)] if sx else []
        order = None
        for edges in ((active + rev + after), (active + rev), active):
            try:
                order = self._kahn(ops, edges)
                break
            except GraphError:
                continue
        if order is None:
            order = self._kahn(ops, active)
        # Een draad leest de vorige sample precies als zijn bron later in de volgorde staat dan de lezer (of dezelfde node is);
        # behalve een draad naar in/feedback van een delay: die delay schrijft pas na zijn bron (delay.rd ... delay.wr).
        pos = {u: k for k, u in enumerate(order)}
        broken = {l for _, l in indexed if pos[l[0]] >= pos[l[1]] and not delay_late(self, l)}
        # z-nodes: een z die uit een andere z leest moet eerst, anders ziet hij al de nieuwe waarde
        zset = set(zs)
        zedges = [(l[1], l[0], l[2]) for l in self.links if l[0] in zset and l[1] in zset]   # lezer vóór bron
        try:
            zorder = self._kahn(zs, zedges)
        except GraphError:
            stuck = min(zs)
            raise GraphError("een lus van alleen z-nodes kan niet; zet er een andere node tussen", stuck)
        return Analysis(order + zorder, broken)

    @staticmethod
    def _kahn(nodes, edges):
        indeg = {u: 0 for u in nodes}
        out = {u: [] for u in nodes}
        for s, d, _ in edges:
            indeg[d] += 1
            out[s].append(d)
        heap = [u for u, k in indeg.items() if k == 0]
        heapq.heapify(heap)               # kleinste uid eerst: stabiele volgorde
        order = []
        while heap:
            u = heapq.heappop(heap)
            order.append(u)
            for d in out[u]:
                indeg[d] -= 1
                if indeg[d] == 0:
                    heapq.heappush(heap, d)
        if len(order) != len(nodes):
            raise GraphError("lus in de graph")
        return order

    def resolve_args(self, uid: int):
        """Geeft (ingangswaarden-raw per slot, imm of None) voor ongekoppelde ingangen; controleert aantal en bereik."""
        n = self.nodes[uid]
        spec = TYPES[n["type"]]
        args = n["args"]
        if mc_role(spec):
            err = mc_args_error(spec, args)
            if err:
                raise GraphError(err, uid)
            return [to_raw(inp["default"]) for inp in spec["inputs"]], None
        if spec["kind"] == "macro":
            err = macro_error(spec, args)
            if err:
                raise GraphError(err, uid)
            return [to_raw(inp["default"]) for inp in spec["inputs"]], None
        if len(args) > max_args(spec):
            raise GraphError(f"'{spec['name']}' heeft maar {max_args(spec)} argument(en)", uid)
        strs, args = split_args(args)
        if spec["strs"]:
            err = strs_error(spec, strs)
            if err:
                raise GraphError(err, uid)
        raws = [to_raw(inp["default"]) for inp in spec["inputs"]]
        k = 0
        for i in arg_slots(spec):
            if k < len(args) and args[k] is not None:          # None: een lege plek (open ingang, standaardwaarde)
                raws[i] = to_raw(args[k])
            k += 1
        imm = None
        if spec["imm"]:
            v = args[k] if k < len(args) else spec["imm"]["default"]
            lim = IO[spec["imm"]["io"]]
            if v != int(v) or not 0 <= int(v) < lim:
                raise GraphError(f"{spec['name']} {spec['imm']['name']}: kies 0..{lim - 1}", uid)
            imm = int(v)
            k += 1
        for j, d in enumerate(spec["nums"]):
            v = args[k + j] if k + j < len(args) else d["default"]
            if spec["name"] == "buffer" and (v != int(v) or not 1 <= v <= BUF_MAX):
                raise GraphError(f"buffer: grootte 1 t/m {BUF_MAX}", uid)
        return raws, imm

    # ---- opslaan / laden --------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "version": 2,
            "nodes": [dict({"uid": u, "type": TYPES[n["type"]]["name"], "args": list(n["args"]), "pos": list(n["pos"])},
                           **({"val": n["val"]} if n.get("val") is not None else {}),
                           **{k: n[k] for k in ("w", "h") if n.get(k) is not None},
                           **({"learn": dict(n["learn"])} if n.get("learn") else {}),
                           **({"name": n["name"]} if n.get("name") else {}),        # naam in de code editor
                           **({"params": dict(n["params"])} if n.get("params") else {}),   # [echo time_ms=6]
                           **({"synced": n["synced"]} if n.get("synced") else {}),  # versie die hij met zijn bestand deelt
                           **({"sub": n["sub"].to_dict()} if n.get("sub") is not None else {}))
                      for u, n in sorted(self.nodes.items())],
            "links": [list(l) for l in self.links],
            "outlets": [list(l) + [o] for l, o in sorted(self.outlets.items())],
            "fixed_delays": sorted(list(l) for l in self.fixed_delays),
            **({"block_delays": sorted(list(l) for l in self.block_delays)} if self.block_delays else {}),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Graph":
        g = cls()
        for n in data["nodes"]:
            args = n.get("args")
            if args is None:                       # patchbestand uit versie 1: een enkele waarde
                args = [] if n.get("value") is None else [n["value"]]
            uid = g.add_node(n["type"], args, n.get("pos", (0, 0)), uid=n["uid"])
            if n.get("val") is not None:
                g.nodes[uid]["val"] = float(n["val"])
            for k in ("w", "h"):
                if n.get(k) is not None:
                    g.nodes[uid][k] = float(n[k])
            if isinstance(n.get("learn"), dict):              # MIDI-learn: aan welk bericht de box gekoppeld is
                g.nodes[uid]["learn"] = dict(n["learn"])
            if isinstance(n.get("name"), str) and n["name"]:  # naam in de code editor
                g.nodes[uid]["name"] = n["name"]
            if isinstance(n.get("params"), dict) and n["params"]:   # parameters van een subpatch-box
                g.nodes[uid]["params"] = dict(n["params"])
            if isinstance(n.get("synced"), str) and n["synced"]:     # subpatch-bestand: de laatst gedeelde versie
                g.nodes[uid]["synced"] = n["synced"]
            if n.get("sub") is not None:
                g.nodes[uid]["sub"] = Graph.from_dict(n["sub"])
        outs = {tuple(o[:3]): o[3] for o in data.get("outlets", [])}
        for s, d, slot in data["links"]:
            g.connect(s, d, slot, outs.get((s, d, slot), 0))
        g.fixed_delays = {tuple(l) for l in data.get("fixed_delays", []) if tuple(l) in set(g.links)}
        g.block_delays = {tuple(l) for l in data.get("block_delays", []) if tuple(l) in set(g.links)}
        drop_wired_args(g)
        number_ports(g, deep=False)                # oude patch: in- en uitgangen krijgen hun nummer (van links naar rechts)
        convert_old_notes(g)                       # oude patch: midi.gate/pitch/vel -> midi.note
        return g


FLAT_BASE = 100000


def flatten(root: "Graph", prov=None):
    """Klapt subpatches (patcher/inlet/outlet) open tot een gewone graph. Een box in een subpatch krijgt het nummer
    (patcher-nummer + 1) * 100000 + eigen nummer; boxes op het hoogste niveau houden hun nummer.
    Geeft (platte graph, {nummer van een box in een subpatch: nummer van de patcher-box op het hoogste niveau}).
    Een draad met een vaste vertraging blijft vertraagd, ook als hij via een inlet of outlet loopt.
    prov (een dict): vult platte draad -> [(id(graph), draad), ...]: de draden in de (sub)graphs waar hij uit bestaat."""
    if not any(TYPES[n["type"]]["kind"] in ("sub", "comment", "loop", "expr", "param", "macro") or any(is_expr(a) for a in n["args"])
               for n in root.nodes.values()):
        if prov is not None:
            for l in root.links:
                prov[l] = [(id(root), l)]
        return root, {}

    class Ctx:
        def __init__(self, g, base, parent, puid, top, env=None, copies=None):
            self.g, self.base, self.parent, self.puid, self.top, self.children = g, base, parent, puid, top, {}
            self.env = env or {}                           # loopvariabelen
            self.copies = copies                           # in een loop: alle kopieen (deze is copies[k])
            self.k = len(copies) if copies is not None else 0
            self.direct = set()                            # midi.note met een uitgang: is zelf die ene node (zie build)

    def carried(g, u):
        """Een inlet van een loop met een outlet met dezelfde naam: de waarde komt uit de vorige kopie."""
        nm = port_name(g, u)
        return nm and next((o for o in ports_of(g, "outlet") if port_name(g, o) == nm), None)

    def fid(ctx, u):
        return u if ctx.base is None else (ctx.base + 1) * FLAT_BASE + u

    flat, owner = Graph(), {}

    def params(ctx):
        """De parameterboxen in deze graph erbij in de env (ze mogen elkaar gebruiken, in elke volgorde)."""
        todo = {}
        for u, n in ctx.g.nodes.items():
            if TYPES[n["type"]]["kind"] == "param":
                name = sub_name(n)
                if name in todo:
                    raise GraphError(f"twee parameters heten '{name}'", fid(ctx, u))
                todo[name] = u
        env = dict(ctx.env)
        while todo:
            done = {}
            for name, u in todo.items():
                v = ctx.g.nodes[u]["args"][1] if len(ctx.g.nodes[u]["args"]) > 1 else 0.0
                try:
                    done[name] = float(arg_value(v, env))
                except GraphError:
                    pass
            if not done:                                       # niets meer uit te rekenen: de eerste melding
                name, u = next(iter(todo.items()))
                try:
                    arg_value(ctx.g.nodes[u]["args"][1], dict(env, **{k: 0.0 for k in todo if k != name}))
                    msg = f"parameter '{name}' gebruikt zichzelf (via andere parameters)"
                except GraphError as e:
                    msg = f"parameter '{name}': {e}"
                raise GraphError(msg, fid(ctx, u))
            env.update(done)
            for name in done:
                del todo[name]
        ctx.env = env

    def build(ctx):
        params(ctx)
        for u, n in ctx.g.nodes.items():
            kind = TYPES[n["type"]]["kind"]
            top = ctx.top if ctx.top is not None else u
            if kind in ("sub", "expr", "loop") and port_problem(n["sub"]):
                name = sub_name(n) if kind == "sub" else kind
                raise GraphError(f"{name}: {port_problem(n['sub'])}", fid(ctx, u))
            if kind in ("sub", "expr"):                        # een expressiebox klapt open als een subpatch
                env = dict(ctx.env)
                for k, v in (n.get("params") or {}).items():   # [echo time_ms=6]: geldt binnen deze subpatch
                    try:
                        env[k] = float(arg_value(v, ctx.env))
                    except GraphError as e:
                        raise GraphError(f"{sub_name(n)}: {k}: {e}", fid(ctx, u))
                ctx.children[u] = Ctx(n["sub"], fid(ctx, u), ctx, u, top, env)
                try:
                    build(ctx.children[u])
                except GraphError as e:                        # een ontbrekende waarde: zeg in welke subpatch
                    if kind == "sub" and "geen waarde" in str(e) and not str(e).startswith(f"{sub_name(n)}:"):
                        raise GraphError(f"{sub_name(n)}: {e}", e.uid if e.uid is not None else fid(ctx, u))
                    raise
            elif kind == "loop":                               # uitrollen: een kopie per waarde van de loopvariabele
                try:
                    var = next((a for a in n["args"] if isinstance(a, str)), None)
                    lo, hi = int(arg_value(n["args"][1], ctx.env)), int(arg_value(n["args"][2], ctx.env))
                except (GraphError, IndexError) as e:
                    raise GraphError(f"loop: {e}" if isinstance(e, GraphError) else "loop: geef for naam van tot", fid(ctx, u))
                if not var:
                    raise GraphError("loop: geef de naam van de loopvariabele (for i 0 8)", fid(ctx, u))
                if hi - lo > MAX_LOOP:
                    raise GraphError(f"loop: hoogstens {MAX_LOOP} keer", fid(ctx, u))
                copies = []
                for k in range(lo, max(lo, hi)):
                    c = Ctx(n["sub"], fid(ctx, u) * LOOP_MUL + (k - lo), ctx, u, top, dict(ctx.env, **{var: k}), copies)
                    copies.append(c)
                    build(c)
                ctx.children[u] = copies
            elif kind == "macro":                              # lookup/bank: klapt open tot buffer, write, read en constanten
                f = fid(ctx, u)
                try:
                    args = [arg_value(a, ctx.env) if is_expr(a) else a for a in n["args"]]
                except GraphError as e:
                    raise GraphError(f"{TYPES[n['type']]['name']}: {e}", f)
                err = macro_error(TYPES[n["type"]], args)
                if err:
                    raise GraphError(err, f)
                used = {ctx.g.outlet_of(l) for l in ctx.g.links if l[0] == u}
                if TYPES[n["type"]] is MIDI_NOTE and len(used) <= 1:   # een uitgang (of geen: gate): die node, met het nummer van de box
                    name = ("midi.gate", "midi.pitch", "midi.vel")[next(iter(used), 0)]
                    flat.nodes[f] = dict({k: v for k, v in n.items() if k != "args"}, type=LOOKUP[name]["id"], args=list(args))
                    ctx.direct.add(u)                      # (een oude midi.pitch geeft zo precies hetzelfde programma)
                    if ctx.top is not None:
                        owner[f] = ctx.top
                    continue
                ctx.children[u] = Ctx(macro_sub(dict(n, args=args), f, used), f, ctx, u, top, ctx.env)
                build(ctx.children[u])
            elif kind == "param":                              # een parameter: een constante met zijn waarde (met een draad)
                if not any(l[0] == u for l in ctx.g.links):
                    continue
                f = fid(ctx, u)
                flat.nodes[f] = {"type": LOOKUP["const"]["id"], "args": [ctx.env[sub_name(n)]], "pos": n["pos"]}
                if ctx.top is not None:
                    owner[f] = ctx.top
            elif kind not in ("port", "comment"):              # commentaar gaat niet naar de MCU
                f = fid(ctx, u)
                flat.nodes[f] = {k: (list(v) if k == "args" else v) for k, v in n.items()}
                if any(is_expr(a) for a in n["args"]):
                    try:
                        flat.nodes[f]["args"] = [arg_value(a, ctx.env) for a in n["args"]]
                    except GraphError as e:
                        raise GraphError(str(e), f)
                if ctx.top is not None:
                    owner[f] = ctx.top

    def resolve(ctx, u, out, seen):
        """De echte box (en uitgang) die uiteindelijk de waarde levert, door inlets en patcher-uitgangen heen, en de draden
        waar dat langs ging: (box, uitgang, [(ctx, draad), ...])."""
        sp = TYPES[ctx.g.nodes[u]["type"]]
        if u in ctx.direct:
            return (fid(ctx, u), 0, [])
        if sp["kind"] not in ("sub", "port", "loop", "expr", "macro"):
            return (fid(ctx, u), out, [])
        if (id(ctx), u, out) in seen:
            return None
        seen.add((id(ctx), u, out))
        if sp["name"] == "inlet" and ctx.copies is not None and ctx.k > 0 and carried(ctx.g, u) is not None:
            prev, o = ctx.copies[ctx.k - 1], carried(ctx.g, u)          # doorgeven: de outlet van de vorige kopie
            link = next((l for l in prev.g.links if l[1] == o and l[2] == 0), None)
            r = resolve(prev, link[0], prev.g.outlet_of(link), seen) if link else None
            return r and (r[0], r[1], r[2] + [(prev, link)])
        if sp["name"] == "inlet" and ctx.parent is not None:
            k = ports_of(ctx.g, "inlet").index(u)
            link = next((l for l in ctx.parent.g.links if l[1] == ctx.puid and l[2] == k), None)
            r = resolve(ctx.parent, link[0], ctx.parent.g.outlet_of(link), seen) if link else None
            return r and (r[0], r[1], r[2] + [(ctx.parent, link)])
        if sp["kind"] in ("sub", "expr", "macro"):
            child, outs = ctx.children[u], ports_of(ctx.children[u].g, "outlet")
            if out >= len(outs):
                return None
            link = next((l for l in child.g.links if l[1] == outs[out] and l[2] == 0), None)
            r = resolve(child, link[0], child.g.outlet_of(link), seen) if link else None
            return r and (r[0], r[1], r[2] + [(child, link)])
        if sp["kind"] == "loop":
            body, copies = ctx.g.nodes[u]["sub"], ctx.children[u]
            outs = ports_of(body, "outlet")
            if out >= len(outs):
                return None
            if not copies:                                    # 0 keer: een doorgegeven waarde komt er ongewijzigd uit
                nm = port_name(body, outs[out])
                ins = ports_of(body, "inlet")
                k = next((j for j, i in enumerate(ins) if nm and port_name(body, i) == nm), None)
                link = next((l for l in ctx.g.links if l[1] == u and l[2] == k), None) if k is not None else None
                r = resolve(ctx, link[0], ctx.g.outlet_of(link), seen) if link else None
                return r and (r[0], r[1], r[2] + [(ctx, link)])
            last = copies[-1]
            link = next((l for l in last.g.links if l[1] == outs[out] and l[2] == 0), None)
            r = resolve(last, link[0], last.g.outlet_of(link), seen) if link else None
            return r and (r[0], r[1], r[2] + [(last, link)])
        return None

    def wire(ctx):
        for link in ctx.g.links:
            s, d, slot = link
            if TYPES[ctx.g.nodes[d]["type"]]["kind"] in ("sub", "port", "loop", "expr", "macro") and d not in ctx.direct:
                continue
            src = resolve(ctx, s, ctx.g.outlet_of(link), set())
            if src is None:
                continue
            fl = (src[0], fid(ctx, d), slot)
            flat.links.append(fl)
            if src[1]:
                flat.outlets[fl] = src[1]
            path = src[2] + [(ctx, link)]
            if any(l in c.g.fixed_delays for c, l in path):
                flat.fixed_delays.add(fl)
            if link in ctx.g.block_delays and src[0] == fid(ctx, s):
                flat.block_delays.add(fl)
            if prov is not None:
                prov[fl] = [(id(c.g), l) for c, l in path]
        for child in ctx.children.values():
            for c in (child if isinstance(child, list) else [child]):
                wire(c)

    top = Ctx(root, None, None, None, None, dict(SYSTEM_CONSTS))
    build(top)
    wire(top)
    return flat, owner


# ---- subpatches met dezelfde naam delen hun inhoud ---------------------------------------------------------------------------
INSTANCE_KEYS = ("val", "learn")                     # per subpatch-box eigen: stand en MIDI-learn van bedieningsboxen erin


def sub_name(node):
    """De naam van een patcher-box (het eerste tekstargument), of None."""
    return next((a for a in node["args"] if isinstance(a, str)), None)


def rename_name(g, old, new, keep=frozenset()):
    """Hernoemt een parameternaam overal waar hij in graph g gebruikt wordt: in uitdrukkingen ({"expr": ...}), waarden van
    parameterboxen en subpatch-boxen, de tekst van expressieboxen, en dieper in subpatches, loops en expressieboxen. Waar de
    naam iets anders betekent stopt het: een subpatch-box die zelf een waarde voor `old` geeft, een loop met `old` als
    variabele, of een graph met een eigen parameterbox `old`. In subpatches met een naam uit `keep` (een andere box van
    dezelfde subpatch geeft zelf een waarde voor `old`, dus de gedeelde inhoud moet blijven) krijgt de box `old=new`.
    Geeft het aantal gewijzigde plekken."""
    pat = re.compile(rf"(?<![\w.]){re.escape(old)}(?![\w(])")
    count = 0

    def ex(a):
        nonlocal count
        if is_expr(a) and pat.search(a["expr"]):
            count += 1
            return {"expr": pat.sub(new, a["expr"])}
        return a

    for n in g.nodes.values():
        kind = TYPES[n["type"]]["kind"]
        if kind == "param":
            n["args"] = n["args"][:1] + [ex(a) for a in n["args"][1:]]
        elif kind == "expr" and n["args"] and isinstance(n["args"][0], str):
            t = pat.sub(new, n["args"][0])
            if t != n["args"][0]:
                count += 1
                n["args"] = [t] + n["args"][1:]
        else:
            n["args"] = [ex(a) for a in n["args"]]
        if n.get("params"):
            n["params"] = {k: ex(v) for k, v in n["params"].items()}
        sub = n.get("sub")
        if kind == "sub" and sub_name(n) in keep and old not in (n.get("params") or {}):
            n["params"] = {**(n.get("params") or {}), old: {"expr": new}}
            count += 1
            continue
        if sub is None or old in (n.get("params") or {}) or kind == "loop" and n["args"][:1] == [old] \
                or any(TYPES[m["type"]]["kind"] == "param" and m["args"][:1] == [old] for m in sub.nodes.values()):
            continue
        count += rename_name(sub, old, new, keep)
    return count


def walk_patchers(g, path=()):
    """Alle patcher-boxes, ook geneste, diepte eerst: [(pad (uids), graph waar hij in staat, node)]."""
    out = []
    for u in sorted(g.nodes):
        n = g.nodes[u]
        if TYPES[n["type"]]["kind"] == "sub":
            out.append((path + (u,), g, n))
            out += walk_patchers(n["sub"], path + (u,))
        elif TYPES[n["type"]]["kind"] == "loop":           # een loop-box deelt niets, maar subpatches erin wel
            out += walk_patchers(n["sub"], path + (u,))
    return out


def def_key(sub) -> str:
    """De inhoud van een subpatch zonder wat per box eigen is (standen, MIDI-learn): gelijk = dezelfde definitie."""
    def strip(d):
        return dict(d, nodes=[{k: (strip(v) if k == "sub" else v) for k, v in n.items() if k not in INSTANCE_KEYS}
                              for n in d["nodes"]])
    return json.dumps(strip(sub.to_dict()), sort_keys=True)


def copy_def(src_sub, node):
    """Geeft patcher-box `node` de inhoud van `src_sub`; standen en MIDI-learn van boxes die er al in zaten blijven."""
    new = Graph.from_dict(src_sub.to_dict())

    def keep(old, new):
        for u, m in new.nodes.items():
            o = old.nodes.get(u)
            if o is None or o["type"] != m["type"]:
                for k in INSTANCE_KEYS:
                    m.pop(k, None)
                if m.get("sub") is not None:
                    keep(Graph(), m["sub"])
                continue
            for k in INSTANCE_KEYS:
                if o.get(k) is not None:
                    m[k] = o[k]
                else:
                    m.pop(k, None)
            if m.get("sub") is not None and o.get("sub") is not None:
                keep(o["sub"], m["sub"])
    keep(node["sub"], new)
    node["sub"] = new


def share_subpatches(root, edited=(), renamed=()) -> list:
    """Houdt subpatches met dezelfde naam gelijk. edited: paden (uids) van subpatches waarin net iets veranderd is (van
    binnen naar buiten): hun inhoud gaat naar alle andere met die naam. renamed: paden van subpatches die net een andere
    naam kregen: bestaat die naam al, dan nemen ze die inhoud over. Daarna krijgen subpatches met dezelfde naam maar een
    andere inhoud (geplakt, oude patch) een eigen naam (naam_2). Geeft meldingen."""
    msgs = []

    def at(path):
        g = root
        for u in path[:-1]:
            g = g.nodes[u]["sub"]
        return g.nodes.get(path[-1])

    for path in edited:
        n = at(path)
        name = n and sub_name(n)
        if not name:
            continue
        for p, _g, m in walk_patchers(root):
            if m is not n and sub_name(m) == name and p[:len(path)] != path:     # niet in zichzelf
                if def_key(m["sub"]) != def_key(n["sub"]):
                    copy_def(n["sub"], m)
    renamed_nodes = [at(p) for p in renamed]
    for n in renamed_nodes:
        name = n and sub_name(n)
        src = next((m for _p, _g, m in walk_patchers(root) if m is not n and m not in renamed_nodes and sub_name(m) == name), None)
        if src is not None and def_key(src["sub"]) != def_key(n["sub"]):
            copy_def(src["sub"], n)
            msgs.append(f"'{name}' bestond al: dit subpatch heeft nu die inhoud (Ctrl+Z zet het terug)")
    first, used = {}, {sub_name(m) for _p, _g, m in walk_patchers(root)}
    for _p, _g, m in walk_patchers(root):
        name = sub_name(m)
        if not name:
            continue
        if name not in first:
            first[name] = def_key(m["sub"])
            continue
        if def_key(m["sub"]) != first[name]:
            k = 2
            while f"{name}_{k}" in used:
                k += 1
            new = f"{name}_{k}"
            used.add(new)
            m["args"] = [new if a == name else a for a in m["args"]]
            first[new] = def_key(m["sub"])
            msgs.append(f"twee subpatches heetten '{name}' met een andere inhoud: de tweede heet nu '{new}'")
    return msgs


# ---------------------------------------------------------------------------------------------
@dataclass
class Compiled:
    program: bytes
    order: list              # uid's in uitvoervolgorde
    out_cell: dict           # uid -> uitgangscel
    watch_n: int             # aantal uitgangscellen dat de MCU rapporteert
    delays: set              # automatisch vertraagde links
    writes: list             # [(adres, raw)] te schrijven voor de nieuwe programmawissel
    fresh: set               # cellen die voor het eerst in gebruik zijn
    offsets: dict = field(default_factory=dict)   # byte-offset van een instructie -> uid (voor foutmeldingen)
    views: dict = field(default_factory=dict)     # uid van een getalbox -> cel die hij toont
    chan: dict = field(default_factory=dict)      # uid -> cellen van alle kanalen van de box (een cel voor gewone boxes)
    ctrl_len: int = 0                             # bytes aan het begin van het programma die een keer per blok draaien
    ctrl: set = field(default_factory=set)        # de boxen in dat blokdeel

    owner: dict = field(default_factory=dict)     # box in een subpatch -> patcher-box op het hoogste niveau
    delay_wires: dict = field(default_factory=dict)   # id(graph) -> draden in die (sub)graph die bij een vertraagde draad horen
    boxes_used: int = 0                           # bezette uitgangscellen (boxes) na dit programma
    cells_used: int = 0                           # bezette cellen in totaal

    def uid_of_cell(self) -> dict:
        return {c: u for u, c in self.out_cell.items()}


class _State:
    def __init__(self, out_cells, cells):
        self.out = {}            # uid -> (eerste uitgangscel, type)
        self.chs = {}            # uid -> alle uitgangscellen (kanalen) van de box
        self.blocks = {}         # uid -> (basis, n)  toestandscellen
        self.consts = {}         # raw -> cel in de pool
        self.free = set(range(cells))     # een cellenruimte: boxes nemen de laagste cel (< out_cells), toestand en constanten de hoogste
        self.pend = set()
        self.shadow = {}         # cel -> raw voor cellen die de PC zelf beheert (constanten)
        self.bufs = {}           # buffernaam -> (adres, grootte) in woorden in de pool; blijft staan zolang de grootte gelijk is
        self.dsp = {}            # uid -> (type, adres, buffer) van een DaisySP-box: het object op de MCU (buffer = (adres, grootte) of None)
        self.binds = {}          # uid van een bedieningsbox -> (cel van zijn midi.bind, (ch, num, modus, lo, hi als raw, doelcel))
        self.bw = {}             # draad met blokvertraging -> (cel van zb.rd, adres van de ring in de pool): blijft zolang de draad blijft


class Device:
    """Beheert de celindeling en de bijbehorende berichten voor een MCU."""

    def __init__(self):
        self.out_cells = LIM["out_cells"]
        self.cells = LIM["cells"]
        self.prog_bytes = LIM["prog_bytes"]
        self.meta_bytes = LIM["meta_bytes"]
        self.supported = None            # None = alles; anders set van type-id's (uit PONG)
        self.pool_fast = LIM["pool_fast_bytes"]   # de pool van de MCU (bytes): snel deel (begint met de cellen) en groot deel
        self.pool_big = LIM["pool_big_bytes"]
        self.dsp_size = {n["id"]: n["dsp"]["size"] for n in SPEC["nodes"] if n.get("dsp")}   # bytes per DaisySP-object (PONG)
        self._s = _State(self.out_cells, self.cells)
        self._need_reset = True
        self._sent = None

    def configure(self, pong: dict):
        """Pas limieten en ondersteunde nodetypes aan op wat de MCU in PONG meldt."""
        self.out_cells, self.cells, self.prog_bytes = pong["out_cells"], pong["cells"], pong["prog_bytes"]
        self.meta_bytes = pong.get("meta_bytes", LIM["meta_bytes"])
        self.supported = set(pong["supported"])
        self.pool_fast, self.pool_big = pong.get("pool_fast", self.pool_fast), pong.get("pool_big", self.pool_big)
        if "dsp_size" in pong:
            self.dsp_size = dict(pong["dsp_size"])
        self.reset()

    def reset(self):
        """Vergeet alles wat de MCU zou hebben (nieuwe sessie): het volgende frames() begint met RESET."""
        self._s = _State(self.out_cells, self.cells)
        self._need_reset = True
        self._sent = None                # (programma, watch_n) dat de MCU nu heeft

    # ---- compileren -------------------------------------------------------
    def compile(self, graph: Graph, dry=False) -> Compiled:
        s = copy.deepcopy(self._s)
        prov = {}
        flat, owner = flatten(graph, prov)            # subpatches opengeklapt: de MCU ziet alleen gewone boxes
        try:
            c = self._compile(flat, s)
        except GraphError as e:
            if e.uid in owner:                        # een fout in een box binnen een subpatch: meld hem op de patcher-box
                e.inner_uid, e.uid = e.uid, owner[e.uid]
            raise
        c.owner = owner
        for fl in c.delays:                           # de vertraagde draden terug naar de (sub)graphs: ook daar oranje
            for gid, l in prov.get(fl, ()):
                c.delay_wires.setdefault(gid, set()).add(l)
        unused = s.free | s.pend                      # pend: net vrijgekomen, dit programma gebruikt ze niet meer
        c.cells_used = self.cells - len(unused)
        c.boxes_used = self.out_cells - sum(1 for x in unused if x < self.out_cells)
        if not dry:
            self._s = s
        return c

    # ---- de pool --------------------------------------------------------------------
    def dsp_words(self, type_id) -> int:
        """Woorden (4 bytes, even aantal) die een DaisySP-object van dit type op de MCU inneemt."""
        return (self.dsp_size.get(type_id, 0) + 7) // 8 * 2

    def regions(self, s=None):
        """[(adres, woorden)] van alles wat de indeling `s` (standaard de huidige) in de pool zet, na de cellen."""
        s = s or self._s
        return [tuple(v) for v in s.bufs.values()] + [(a, self.dsp_words(t)) for (t, a, _b) in s.dsp.values()] + \
            [(a, ZB_WORDS) for (_c, a) in s.bw.values()]

    def mem_usage(self):
        """(bytes in gebruik, bytes in de pool): cellen, objecten en buffers."""
        return 4 * (self.cells + sum(n for _a, n in self.regions())), self.pool_fast + self.pool_big

    def _place(self, busy: list, n: int, fast_first: bool):
        """Laagste vrije, even adres voor n woorden in het snelle of grote deel (voorkeur eerst), buiten de cellen en buiten `busy`
        [(begin, eind)]; None als het nergens past."""
        f = self.pool_fast // 4
        parts = [((self.cells + 1) & ~1, f), (f, f + self.pool_big // 4)]
        for lo, hi in (parts if fast_first else parts[::-1]):
            at = lo
            for a, e in sorted(busy):
                if e <= at:
                    continue
                if a >= at + n:
                    break
                at = (e + 1) & ~1
            if at + n <= hi:
                return at
        return None

    def _alloc(self, busy, n, fast_first, what, uid):
        at = self._place(busy, n, fast_first)
        if at is None:
            used, cap = self.mem_usage()
            raise GraphError(f"het geheugen van de MCU is vol: {what} ({_size_txt(4 * n)}) past niet "
                             f"({_size_txt(used)} van {_size_txt(cap)} in gebruik)", uid)
        busy.append((at, at + n))
        return at

    def _buffers(self, g, real, spec_of, s, busy):
        """Plaatst de buffers in de pool: (naam -> id, naam -> (adres, grootte)). Een buffer houdt zijn plek en inhoud
        zolang zijn grootte gelijk blijft."""
        decl = {}
        for u in real:
            if spec_of[u]["name"] != "buffer":
                continue
            name = g.nodes[u]["args"][0]
            if name in decl:
                raise GraphError(f"buffer '{name}' is al gedeclareerd", u)
            nums = split_args(g.nodes[u]["args"])[1]
            decl[name] = (u, int(nums[0]) if nums else int(spec_of[u]["nums"][0]["default"]))
        if len(decl) > NBUF:
            raise GraphError(f"maximaal {NBUF} buffers")
        layout = {}
        for name, (u, size) in decl.items():
            prev = s.bufs.get(name)
            if prev and prev[1] == size:
                layout[name] = prev
        for name, (u, size) in sorted(decl.items()):
            if name not in layout:
                layout[name] = (self._alloc(busy, size, False, f"buffer '{name}'", u), size)
        s.bufs = layout
        return {n: i for i, n in enumerate(sorted(decl))}, layout

    @staticmethod
    def _lowest(pool: set, n=1, below=None):
        for base in sorted(pool):
            if below is not None and base >= below:
                return None
            if all(base + k in pool for k in range(n)):
                return base
        return None

    @staticmethod
    def _highest(pool: set, n=1):
        for base in sorted(pool, reverse=True):
            if all(base + k in pool for k in range(n)):
                return base
        return None

    def _compile(self, g: Graph, s: _State) -> Compiled:
        nodes = g.nodes
        spec_of = {u: TYPES[n["type"]] for u, n in nodes.items()}
        for uid, n in nodes.items():
            sp = spec_of[uid]
            tid = LOOKUP[sp["mc"]["base"]]["id"] if sp["kind"] == "mc" else n["type"]
            if self.supported is not None and sp["kind"] != "virtual" and tid not in self.supported:
                raise GraphError(f"de MCU-firmware kent '{spec_of[uid]['name']}' niet", uid)
            err = mc_args_error(spec_of[uid], n["args"])
            if err:
                raise GraphError(err, uid)
        for src, dst, slot in g.links:
            if spec_of[src].get("viewer"):
                raise GraphError("een getalbox heeft geen uitgang", src)
        virtual = {u for u, sp in spec_of.items() if sp["kind"] == "virtual"}
        real = sorted(u for u in nodes if u not in virtual)
        nch = {u: (len(mc_channels(nodes[u], spec_of[u])) if mc_role(spec_of[u]) == "chan" else n_outs(spec_of[u])) for u in real}
        if sum(nch.values()) + len(g.block_delays) > self.out_cells:   # een draad met blokvertraging telt als een box (een uitgangscel)
            raise GraphError(f"te veel nodes: {sum(nch.values()) + len(g.block_delays)} (max {self.out_cells})")
        resolved = {uid: g.resolve_args(uid) for uid in real}
        # De pool: wat het draaiende programma gebruikt blijft bezet tot de wissel (de MCU start nieuwe objecten en wist nieuwe
        # buffers voordat het oude programma stopt), dus geheugen dat nu vrijkomt wordt pas bij een volgende compilatie weer uitgedeeld.
        busy = [(a, a + n) for a, n in self.regions(s)]
        bufid, bufs = self._buffers(g, real, spec_of, s, busy)

        def dsp_buffer(uid):
            """(begin, grootte) van de buffer van een DaisySP-box (looper, granular), of None."""
            if not spec_of[uid]["strs"]:
                return None
            name = split_args(nodes[uid]["args"])[0][0]
            if name not in bufid:
                raise GraphError(f"buffer '{name}' bestaat niet: maak hem met 'buffer {name} grootte'", uid)
            return tuple(bufs[name])

        # DaisySP-objecten: een box houdt zijn adres (en dus zijn toestand op de MCU) zolang type en buffer gelijk blijven; de MCU
        # start een object opnieuw als het niet met hetzelfde type op hetzelfde adres in het draaiende programma zat.
        for uid in list(s.dsp):
            t, _a, b = s.dsp[uid]
            if uid not in nodes or uid in virtual or nodes[uid]["type"] != t or dsp_buffer(uid) != b:
                del s.dsp[uid]
        for uid in real:
            sp = spec_of[uid]
            if not is_dsp(sp) or uid in s.dsp:
                continue
            n = self.dsp_words(sp["id"])
            at = self._alloc(busy, n, 4 * n <= FAST_OBJ, f"'{sp['name']}'", uid)
            s.dsp[uid] = (sp["id"], at, dsp_buffer(uid))

        def bufbytes(uid):
            """Ruwe bytes achter een buffer/read/write-instructie: id (en adres+grootte, of modus); bij DaisySP: adres (en buffer-id)."""
            n, sp = nodes[uid], spec_of[uid]
            strs, nums = split_args(n["args"])
            if is_dsp(sp):
                return list(s.dsp[uid][1].to_bytes(3, "big")) + ([bufid[strs[0]]] if sp["strs"] else [])
            name = strs[0]
            if sp["name"] == "buffer":
                off, size = bufs[name]
                return [bufid[name]] + list(off.to_bytes(3, "big")) + list(size.to_bytes(3, "big"))
            if name not in bufid:
                raise GraphError(f"buffer '{name}' bestaat niet: maak hem met 'buffer {name} grootte'", uid)
            return [bufid[name], buf_mode(sp, strs)]
        by_dst = {(d, slot): (src, g.outlet_of((src, d, slot))) for src, d, slot in g.links}

        # volgorde en feedback op de echte boxes: een draad via mc.combine/mc.split telt als draad van de echte bron
        def real_sources(u, seen):
            if u not in virtual:
                return {u}
            if u in seen:
                return set()
            seen.add(u)
            out = set()
            for (d, _), (src, _o) in by_dst.items():
                if d == u:
                    out |= real_sources(src, seen)
            return out
        eg = Graph()
        eg.nodes = {u: nodes[u] for u in real}
        seen_links = set()
        for src, dst, slot in g.links:
            if dst in virtual:
                continue
            for rs in sorted(real_sources(src, set())):
                if (rs, dst, slot) not in seen_links:
                    seen_links.add((rs, dst, slot))
                    eg.links.append((rs, dst, slot))
        eg.fixed_delays = {l for l in g.fixed_delays if l in seen_links}
        for l in g.block_delays:
            why = g.block_delay_ok(l)
            if why:
                raise GraphError(why, l[1])
        eg.block_delays = {l for l in g.block_delays if l in seen_links}
        if eg.block_delays and self.supported is not None and not {ZB_RD["id"], ZB_WR["id"]} <= self.supported:
            raise GraphError("de MCU-firmware kent blokvertraging op een draad niet (firmware bijwerken)", min(eg.block_delays)[1])
        an = eg.analyze()

        # cellen die vorige keer vrijkwamen zijn nu pas herbruikbaar
        s.free |= s.pend
        s.pend = set()

        def release_node(uid):
            cell, _ = s.out.pop(uid)
            for c in s.chs.pop(uid, [cell]):
                s.pend.add(c)
                s.shadow.pop(c, None)
            if uid in s.blocks:
                base, n = s.blocks.pop(uid)
                s.pend.update(range(base, base + n))

        for uid in list(s.out):
            if uid not in nodes or uid in virtual or s.out[uid][1] != nodes[uid]["type"] \
                    or len(s.chs.get(uid, [0])) != nch[uid]:
                release_node(uid)

        fresh, writes = set(), {}
        for uid in real:
            spec = spec_of[uid]
            if uid not in s.out:
                cells = []
                if spec["outs"]:                          # meerdere uitgangen: aaneengesloten cellen (de MCU schrijft dst, dst+1, ...)
                    base = self._lowest(s.free, nch[uid], below=self.out_cells - nch[uid] + 1)
                    if base is None:
                        raise GraphError("geen vrije cellen voor een box", uid)
                    cells = list(range(base, base + nch[uid]))
                    for cell in cells:
                        s.free.discard(cell)
                        fresh.add(cell)
                        writes[cell] = 0
                for _ in range(0 if spec["outs"] else nch[uid]):
                    cell = self._lowest(s.free, below=self.out_cells)
                    if cell is None:
                        raise GraphError("geen vrije cel voor een box", uid)
                    s.free.discard(cell)
                    cells.append(cell)
                    fresh.add(cell)
                    if spec["kind"] != "const":
                        writes[cell] = 0
                s.out[uid] = (cells[0], nodes[uid]["type"])
                s.chs[uid] = cells
                if spec["state"]:
                    base = self._highest(s.free, spec["state"])
                    if base is None:
                        raise GraphError("geheugen voor toestand is vol", uid)
                    for k in range(spec["state"]):
                        s.free.discard(base + k)
                        writes[base + k] = 0
                        fresh.add(base + k)
                    s.blocks[uid] = (base, spec["state"])

        # draden met blokvertraging: een uitgangscel voor zb.rd (telt als een box) en een ring in de pool (gedeeld met zb.wr; de MCU
        # wist hem als hij nieuw is); beide blijven zolang de draad blijft
        for l in list(s.bw):
            if l not in eg.block_delays:
                s.pend.add(s.bw.pop(l)[0])               # de ring komt vrij met de volgende compilatie (busy is al gemaakt)
        for l in sorted(eg.block_delays):
            if l in s.bw:
                continue
            c = self._lowest(s.free, below=self.out_cells)
            if c is None:
                raise GraphError("geen vrije cel voor een draad met blokvertraging", l[1])
            s.free.discard(c)
            writes[c] = 0
            fresh.add(c)
            s.bw[l] = (c, self._alloc(busy, ZB_WORDS, True, "blokvertraging", l[1]))
        bw_id = {}                                       # draad -> (nummer zb.rd, nummer zb.wr) in deze compilatie (negatief)
        bw_of = {}                                       # nummer -> (draad, 'rd'/'wr')
        for k, l in enumerate(sorted(eg.block_delays)):
            bw_id[l] = (-(ZB_IDS + 2 * k), -(ZB_IDS + 2 * k + 1))
            bw_of[bw_id[l][0]], bw_of[bw_id[l][1]] = (l, "rd"), (l, "wr")
        bw_in = {(l[1], l[2]): s.bw[l][0] for l in eg.block_delays}   # (lezer, ingang) -> cel van zb.rd

        # MIDI-learn op bedieningsboxen: per box een midi.bind-instructie met een eigen cel (de laatst geziene MIDI-waarde + 1).
        # Een nieuwe of gewijzigde koppeling krijgt een nieuwe cel (0), zodat de box pas bij het volgende bericht meegaat.
        binds = {}
        for uid in real:
            b = midi_bind(nodes[uid], spec_of[uid])
            if b is None:
                continue
            if self.supported is not None and BIND["id"] not in self.supported:
                raise GraphError("de MCU-firmware kent MIDI-learn op bedieningsboxen niet (firmware bijwerken)", uid)
            target = s.blocks[uid][0] if spec_of[uid]["widget"] == "trigger" else s.out[uid][0]
            binds[uid] = tuple(to_raw(x) for x in b) + (target,)
        for uid in list(s.binds):
            if binds.get(uid) != s.binds[uid][1]:
                s.pend.add(s.binds.pop(uid)[0])
        for uid in sorted(binds):
            if uid not in s.binds:
                cell = self._lowest(s.free, below=self.out_cells)
                if cell is None:
                    raise GraphError("geen vrije cel voor MIDI-learn", uid)
                s.free.discard(cell)
                fresh.add(cell)
                writes[cell] = 0
                s.binds[uid] = (cell, binds[uid])

        def cells_of(u):
            return s.chs.get(u) or [s.out[u][0]]

        # kanaallijsten: per box (uitgang) de cellen van zijn kanalen; ("c", raw) is een gedeelde constante
        memo = {}

        def chan(u, outlet=0, stack=()):
            key = (u, outlet)
            if key in memo:
                return memo[key]
            if u not in virtual:
                r = list(cells_of(u))
                if spec_of[u]["outs"]:                   # node met meerdere uitgangen: elke uitgang is een eigen cel
                    r = r[outlet:outlet + 1]
            elif key in stack:
                r = []                                   # een lus die alleen uit draadwerk bestaat levert niets
            elif mc_role(spec_of[u]) == "combine":
                r = []
                for slot in range(n_inputs_of(nodes[u], spec_of[u])):
                    w = by_dst.get((u, slot))
                    r += chan(w[0], w[1], stack + (key,)) if w else [("c", 0)]
            else:                                        # split
                w = by_dst.get((u, 0))
                full = chan(w[0], w[1], stack + (key,)) if w else []
                sizes = [int(a) for a in nodes[u]["args"]]
                if outlet < len(sizes):
                    start = sum(sizes[:outlet])
                    r = full[start:start + sizes[outlet]]
                else:
                    r = full[sum(sizes):]
            memo[key] = r
            return r

        def inlist(u, slot, n, default_raw):
            """De n kanalen voor een ingang: te veel kanalen vallen af, te weinig: het laatste wordt herhaald."""
            if (u, slot) in bw_in:                       # draad met blokvertraging: de cel van zb.rd
                return [bw_in[(u, slot)]] * n
            w = by_dst.get((u, slot))
            full = chan(w[0], w[1]) if w else []
            if not full:
                return [("c", default_raw)] * n
            return [full[k] if k < len(full) else full[-1] for k in range(n)]

        # programma als lijst instructies met symbolische constanten: eerst MIDI-learn en het blokdeel (een keer per blok), dan het
        # sampledeel in blokken (een box rekent een heel stuk achter elkaar, via tijdelijke buffers) en eilanden (lussen e.d., per sample)
        def emit(uid, zs=False):
            """De instructie(s) van een box (een per kanaal bij een multikanaals box); zs: een z die buiten een lus per blok draait.
            -uid (negatief): het schrijfdeel van een gesplitste delay; bw_of: lees/schrijfdeel van een draad met blokvertraging."""
            if uid in bw_of:
                l, part = bw_of[uid]
                c, at = s.bw[l]
                adr = list(at.to_bytes(3, "big"))
                if part == "rd":
                    return [[ZB_RD["id"], ("a", c), OB] + adr]
                w = by_dst[(l[1], l[2])]
                return [[ZB_WR["id"], ("a", c), OB, _addr(chan(w[0], w[1])[0])] + adr]
            if uid < 0 or uid in split:
                d = -uid if uid < 0 else uid
                raws_d = resolved[d][0]
                cell = cells_of(d)[0]

                def inp(slot):
                    return _addr(inlist(d, slot, 1, raws_d[slot])[0]) if (d, slot) in by_dst else ("c", raws_d[slot])
                if uid < 0:               # delay.wr: in, feedback, y (de cel van de delay)
                    return [[DELAY_WR["id"], ("a", cell), OB, inp(0), inp(2), ("a", cell)] + bufbytes(d)]
                return [[DELAY_RD["id"], ("a", cell), OB, inp(1)] + bufbytes(d)]
            n, spec = nodes[uid], spec_of[uid]
            raws, imm = resolved[uid]
            cells = cells_of(uid)
            if mc_role(spec) == "chan":
                base = LOOKUP[spec["mc"]["base"]]
                param, args = spec["mc"]["param"], mc_channels(n, spec)
                ins_all = inlist(uid, 0, len(cells), to_raw(spec["inputs"][0]["default"])) if spec["inputs"] else None
                out = []
                for k, cell in enumerate(cells):
                    ins = []
                    for i in range(len(base["inputs"])):
                        ins.append(("c", to_raw(args[k])) if param == i else _addr(ins_all[k]))
                    out.append([base["id"], ("a", cell), OB] + ins + ([int(args[k])] if param == "imm" else (bufbytes(uid) if param == "buf" else [])))
                return out
            if zs:
                if uid not in s.blocks:                  # een z krijgt pas toestand als hij per blok draait
                    st = self._highest(s.free)
                    if st is None:
                        raise GraphError("geheugen voor toestand is vol", uid)
                    s.free.discard(st)
                    writes[st] = 0
                    fresh.add(st)
                    s.blocks[uid] = (st, 1)
                return [[ZS["id"], ("a", cells[0]), OB, ("a", s.blocks[uid][0]), _addr(inlist(uid, 0, 1, raws[0])[0]) if (uid, 0) in by_dst else ("c", raws[0])]]
            ins_bytes = [spec["id"], ("a", cells[0]), OB]
            if spec["state"]:
                ins_bytes.append(("a", s.blocks[uid][0]))
            for i, raw in enumerate(raws):
                ins_bytes.append(_addr(inlist(uid, i, 1, raw)[0]) if (uid, i) in by_dst else ("c", raw))
            if spec["imm"]:
                ins_bytes.append(imm)
            if spec["immlen"]:
                ins_bytes += bufbytes(uid)
            return [ins_bytes]

        ctrl = control_rate(eg, an, nodes, spec_of)
        sample = [u for u in an.order if u not in ctrl]
        apos = {u: k for k, u in enumerate(an.order)}
        sset = set(sample)
        # Een delay waarvan in/feedback uit een box komt die later rekent (een lus door de delay): delay.rd op zijn plek (leest
        # eerst) en delay.wr (-uid) na de laatste bron van in/feedback. Anders gewoon delay (lezen en schrijven samen).
        # Ook een lus via een z (de bron rekent eerder, maar hangt via de z van de delay af): gesplitst kan die lus per blok.
        split = {}
        comp_of = {}
        if any(spec_of[u]["id"] == DELAY_ID for u in sample):
            for k, comp in enumerate(_tarjan(sample, [l for l in eg.links if l[0] in sset and l[1] in sset and l not in eg.block_delays])):
                for x in comp:
                    comp_of[x] = k
        for u in sample:
            if spec_of[u]["id"] != DELAY_ID:
                continue
            late = [l[0] for l in eg.links if l[1] == u and l[2] in DELAY_LATE and l[0] in sset and l not in eg.block_delays]
            # een z telt niet voor de plek: die rekent per sample als laatste, zijn cel is tot dan de vorige sample
            late_nz = [x for x in late if spec_of[x]["kind"] != "delay"]
            if not any(apos[x] >= apos[u] for x in late_nz) and not any(comp_of[x] == comp_of[u] for x in late):
                continue
            if self.supported is not None and not {DELAY_RD["id"], DELAY_WR["id"]} <= self.supported:
                raise GraphError("de MCU-firmware kent een delay in een lus niet (firmware bijwerken)", u)
            split[u] = max(late_nz + [u], key=apos.get)  # delay.wr komt direct na deze box (voor de z's)
        # het sampledeel met de schrijfdelen erbij; blokdraden: zb.rd vooraan (voor alles, dus ook voor zijn zb.wr), zb.wr na de bron
        sample_x = []
        for k, l in enumerate(sorted(eg.block_delays)):
            sample_x.append(bw_id[l][0])
            apos[bw_id[l][0]] = -1.0 - (len(eg.block_delays) - k) * 1e-3
        for u in sample:
            sample_x.append(u)
            for d, after in sorted(split.items(), key=lambda kv: apos[kv[0]]):
                if after == u:
                    sample_x.append(-d)
                    apos[-d] = apos[u] + 0.5
        for k, l in enumerate(sorted(eg.block_delays)):
            wid = bw_id[l][1]
            if l[0] in sset:                             # na de bron (en voor de z's)
                at = sample_x.index(l[0]) + 1
                apos[wid] = apos[l[0]] + 0.25
            else:                                        # bron uit het blokdeel of een constante: direct na de zb.rd's
                at = len(eg.block_delays)
                apos[wid] = -0.5 + k * 1e-3
            sample_x.insert(at, wid)
        blocks_ok = self.supported is None or {TMP_GET["id"], TMP_PUT["id"], ZS["id"]} <= self.supported
        segs = [(True, sample_x)]                        # zonder blokuitvoering (oude firmware): alles per sample, als vroeger
        if blocks_ok and sample:
            edges = set()
            for l in eg.links:
                if l in eg.block_delays:                 # blokdraad: bron -> zb.wr, zb.rd -> lezer, zb.rd voor zb.wr
                    rd_, wr_ = bw_id[l]
                    edges |= {(rd_, l[1] if l[1] not in split or l[2] not in DELAY_LATE else -l[1]), (rd_, wr_)}
                    if l[0] in sset:
                        edges.add((l[0], wr_))
                elif l[0] in sset and l[1] in sset:
                    edges.add((l[0], -l[1] if l[1] in split and l[2] in DELAY_LATE else l[1]))
            edges |= {(d, -d) for d in split}
            together = [{l[0], l[1]} for l in an.broken if l[0] in sset and l[1] in sset]
            # een delay.rd per blok leest een heel stuk vooruit: dat kan alleen met een vaste vertraging (blokdeel of constante);
            # wordt time per sample berekend, dan lezen en schrijven samen per sample (een eiland)
            together += [{d, -d} for d in split if any(l[1] == d and l[2] == 1 and l[0] in sset for l in eg.links)]

            def unit_spec(u):
                return LOOKUP[spec_of[u]["mc"]["base"]] if mc_role(spec_of[u]) == "chan" else spec_of[u]
            # midi.sysexoutbuf in modus verandering kijkt alleen naar het eind van het blok: zijn buffer en hijzelf hoeven niet
            # per sample (geen eiland); de writes in die buffer komen in blokken voor hem
            def sx_change(u):
                return unit_spec(u)["name"] == "midi.sysexoutbuf" and split_args(nodes[u]["args"])[0][1:2] == ["verandering"]
            lazy = {split_args(nodes[u]["args"])[0][0] for u in sample if sx_change(u)}
            for u in sample:
                if unit_spec(u)["name"] == "write" and split_args(nodes[u]["args"])[0][0] in lazy:
                    edges |= {(u, x) for x in sample if sx_change(x) and split_args(nodes[x]["args"])[0][0] == split_args(nodes[u]["args"])[0][0]}
            users, written, readers = {}, set(), set()
            for u in sample:
                bs = unit_spec(u)
                if bs["name"] in ("read", "write", "midi.sysexoutbuf") or (is_dsp(bs) and bs["strs"]):
                    strs = split_args(nodes[u]["args"])[0]
                    if strs:
                        users.setdefault(strs[0], []).append(u)
                        if bs["name"] not in ("read", "midi.sysexoutbuf"):
                            written.add(strs[0])
                        if bs["name"] != "write":
                            readers.add(strs[0])
            # alleen writes op een buffer (bijv. een bank die alleen buiten dit sampledeel gelezen wordt): geen eiland nodig, als
            # de volgorde tussen de writes niet uitmaakt (een write, of elke write op een eigen vaste plek)
            def fixed_place(u):
                l = next((l for l in eg.links if l[1] == u and l[2] == 0), None)
                return l is not None and spec_of[l[0]]["kind"] == "const" and nodes[l[0]]["args"][:1]
            def order_free(v):
                if len(v) == 1:
                    return True
                if not all(fixed_place(u) for u in v):
                    return False
                at = [nodes[next(l for l in eg.links if l[1] == u and l[2] == 0)[0]]["args"][0] for u in v]
                return len(set(at)) == len(at)
            together += [set(v) for k, v in users.items()
                         if k in written and len(v) > 1 and k not in lazy and (k in readers or not order_free(v))]
            midi = {u for u in sample if unit_spec(u)["name"] in MIDI_OUTS and not sx_change(u)}
            if len(midi) > 1:
                together.append(midi)
            segs = plan_blocks(sample_x, edges, together, apos, {u for u in sample if spec_of[u]["kind"] == "delay"})

        def layout(segs):
            """Instructies met hun soort ('ctrl', 'blk', 'isl'), tmp.get/tmp.put en tijdelijke buffers; None als er meer
            buffers tegelijk nodig zijn dan de MCU heeft."""
            L = []
            for uid in sorted(s.binds, key=lambda u: s.binds[u][0]):   # eerst MIDI-learn (op celvolgorde: adopt geeft hetzelfde programma)
                cell, key = s.binds[uid]
                L.append({"b": [BIND["id"], ("a", cell), OB] + [("c", r) for r in key[:5]] + [("a", key[5])], "uid": uid, "mode": "ctrl"})
            for uid in an.order:
                if uid in ctrl:
                    L += [{"b": b, "uid": uid, "mode": "ctrl"} for b in emit(uid)]
            for k, (isl, us) in enumerate(segs):
                for uid in us:
                    zs = not isl and uid > 0 and spec_of[uid]["kind"] == "delay"
                    box = (bw_of[uid][0][1] if bw_of[uid][1] == "rd" else bw_of[uid][0][0]) if uid in bw_of else (-uid if uid < 0 else uid)
                    L += [{"b": b, "uid": box, "mode": "isl" if isl else "blk", "seg": k} for b in emit(uid, zs)]
            ncs = len([x for x in L if x["mode"] == "ctrl"])

            def outs(x):
                if x["b"][0] in (DELAY_WR["id"], ZB_WR["id"]):
                    return []                            # schrijft alleen y terug in de cel van de delay (delay.rd maakt hem)
                return [x["b"][1][1] + k for k in range(max(1, len(TYPES[x["b"][0]]["outs"])))]

            def inpos(x):
                sp = TYPES[x["b"][0]]
                first = 3 + (1 if sp["state"] else 0)
                return range(first, first + len(sp["inputs"]))
            prod = {}
            for i, x in enumerate(L):
                if x["mode"] != "ctrl":
                    for c in outs(x):
                        prod[c] = i
            gets, puts = {}, {}                          # eiland -> [(sleutel, cel)];  instructie -> [cel]
            for i, x in enumerate(L):
                if x["mode"] == "ctrl":
                    continue
                for k in inpos(x):
                    a = x["b"][k]
                    if not (isinstance(a, tuple) and a[0] == "a" and a[1] in prod):
                        continue
                    p, c = prod[a[1]], a[1]
                    P = L[p]
                    if P["mode"] == "isl" and x["mode"] == "isl" and P["seg"] == x["seg"]:
                        continue                         # in hetzelfde eiland: gewoon de cel
                    if P["mode"] == "blk":
                        P["ob"] = True
                        key = ("ob", p)
                    else:
                        puts.setdefault(p, [])
                        if c not in puts[p]:
                            puts[p].append(c)
                        key = ("put", p, c)
                    if x["mode"] == "blk":
                        x["b"][k] = ("t", key, c)
                    else:
                        gl = gets.setdefault(x["seg"], [])
                        if (key, c) not in gl:
                            gl.append((key, c))
            F, done = L[:ncs], set()
            for i, x in enumerate(L[ncs:], ncs):
                if x["mode"] == "isl" and x["seg"] not in done:
                    done.add(x["seg"])
                    for key, c in gets.get(x["seg"], []):
                        F.append({"b": [TMP_GET["id"], ("a", c), OB, ("t", key, c)], "uid": L[key[1]]["uid"], "mode": "isl"})
                pl = [{"b": [TMP_PUT["id"], ("a", c), OB, ("a", c)], "uid": x["uid"], "mode": "isl", "make": ("put", i, c), "base": c, "n": 1}
                      for c in puts.get(i, [])]
                if x["b"][0] == LOOKUP["z"]["id"]:
                    F += pl                              # z in een lus: de cel is nog de vorige sample (z draait na zijn lezers)
                if x.get("ob"):
                    x["make"], x["base"], x["n"] = ("ob", i), x["b"][1][1], len(outs(x))
                F.append(x)
                if x["b"][0] != LOOKUP["z"]["id"]:
                    F += pl
            # tijdelijke buffers: van de maker tot de laatste lezer; daarna weer vrij (pas voor een latere maker)
            last = {}
            for j, x in enumerate(F):
                for a in x["b"]:
                    if isinstance(a, tuple) and a[0] == "t":
                        last[a[1]] = j
            free, ids, base = [True] * NTMP, {}, {}
            for j, x in enumerate(F):
                if "make" in x and x["make"] in last:
                    n = x["n"]
                    at = next((k for k in range(NTMP - n + 1) if all(free[k:k + n])), None)
                    if at is None:
                        return None
                    for k in range(at, at + n):
                        free[k] = False
                    ids[x["make"]], base[x["make"]] = at, x["base"]
                    x["obid"] = at
                for key, lj in last.items():
                    if lj == j and key in ids:
                        for k in range(ids[key], ids[key] + (len(outs(L[key[1]])) if key[0] == "ob" else 1)):
                            free[k] = True
            for x in F:                                  # ("t", sleutel, cel) -> ("t", adres van de buffer van die cel)
                x["b"] = [("t", TMP_ADDR + ids[a[1]] + a[2] - base[a[1]]) if isinstance(a, tuple) and a[0] == "t" else a for a in x["b"]]
            return F
        F = layout(segs)
        if F is None:                                    # te veel tijdelijke buffers tegelijk: alles per sample (werkt altijd)
            segs = [(True, sample_x)]
            F = layout(segs)
        seq = [u for u in an.order if u in ctrl] + [u for _i, us in segs for u in us if u > 0]
        plan, offsets, pos, ctrl_len = [], {}, 0, None
        for x in F:
            if x["mode"] != "ctrl" and ctrl_len is None:
                ctrl_len = pos
            offsets[pos] = x["uid"]
            plan.append(x)
            pos += _enc_len(x["b"])
        if ctrl_len is None:
            ctrl_len = pos
        if pos > self.prog_bytes:
            raise GraphError(f"programma te groot: {pos} bytes (max {self.prog_bytes})")

        # constante-cellen voor losse ingangen (gedeeld per waarde)
        needed = []
        for x in plan:
            for b in x["b"]:
                if isinstance(b, tuple) and b[0] == "c" and b[1] not in needed:
                    needed.append(b[1])
        for raw in list(s.consts):
            if raw not in needed:
                cell = s.consts.pop(raw)
                s.pend.add(cell)
                s.shadow.pop(cell, None)
        for raw in needed:
            if raw not in s.consts:
                cell = self._highest(s.free)
                if cell is None:
                    raise GraphError("geheugen voor constanten is vol")
                s.free.discard(cell)
                s.consts[raw] = cell
                fresh.add(cell)
        for raw, cell in s.consts.items():
            if s.shadow.get(cell) != raw:
                writes[cell] = raw
                s.shadow[cell] = raw

        # const-nodes en sliders: waarde in de eigen uitgangscel
        for uid in real:
            n, spec = nodes[uid], spec_of[uid]
            if holds_value(spec):
                cell = s.out[uid][0]
                if spec["kind"] == "const" and len(n["args"]) > len(spec["args"]):
                    raise GraphError(f"'{spec['name']}' heeft maar {len(spec['args'])} argument(en)", uid)
                raw = to_raw(const_value(n, spec))
                if s.shadow.get(cell) != raw:
                    writes[cell] = raw
                    s.shadow[cell] = raw
            else:
                for c in cells_of(uid):
                    s.shadow.pop(c, None)
            if spec.get("widget") == "trigger" and n.get("hits") is not None:
                # trigger: de klikteller in toestandscel 0; de MCU geeft een sample lang 1 als hij verandert. Een nieuwe box
                # krijgt de teller in beide cellen (toestandscel 1 = wat de MCU al gezien heeft), dan komt er geen puls bij het maken.
                base = s.blocks[uid][0]
                raw = to_raw(float(n["hits"]))
                for c in ((base, base + 1) if base in fresh else (base,)):
                    if s.shadow.get(c) != raw:
                        writes[c] = raw
                        s.shadow[c] = raw

        prog = bytearray()
        for ins in plan:                                 # celadressen (een box-cel of een gedeelde constante) als u16, de rest als byte
            ob = ins.get("obid", OB_NONE)                # ob: bit 7 = eiland, bit 0..6 = tijdelijke uitgangsbuffer (0x7F = geen)
            for k, x in enumerate(ins["b"]):
                if k == 2:
                    prog.append(ob | (OB_ISLAND if ins["mode"] == "isl" else 0))
                elif isinstance(x, tuple):
                    prog += (s.consts[x[1]] if x[0] == "c" else x[1]).to_bytes(2, "little")
                else:
                    prog.append(x)
        out_cell = {u: s.out[u][0] for u in real}
        views = {u: out_cell[u] for u in real if spec_of[u].get("viewer")}   # een getalbox kopieert zijn ingang naar zijn eigen cel
        for u in s.binds:                                # MIDI-learn: de editor leest de stand terug die de MCU zet
            if spec_of[u].get("widget") in VALUE_WIDGETS:
                views[u] = out_cell[u]
        watch_n = max(views.values()) + 1 if views else 0
        return Compiled(bytes(prog), seq, out_cell, watch_n, set(an.broken), sorted(writes.items()), fresh, offsets, views,
                        {u: list(cells_of(u)) for u in real}, ctrl_len, ctrl)

    # ---- overnemen van wat er al op de MCU staat ------------------------------------
    def _parse_mc_table(self, meta):
        """Leest de mc-tabel achter de posities in `meta`: ([(type, args, x, y)], [(type, cellen)], [(bron, uitgang, doel, ingang)])
        of None als er niets of iets onbegrijpelijks staat."""
        t = bytes(meta[2 * self.out_cells:patch_offset(len(meta)) or len(meta)])   # (daarna staat eventueel de patch zelf)
        vb, ch, ed, i = [], [], [], 0
        try:
            while i < len(t) and t[i]:
                kind = t[i]
                if kind == 1:
                    ty, n = t[i + 1], t[i + 2]
                    vb.append((ty, list(t[i + 3:i + 3 + n]), t[i + 3 + n], t[i + 4 + n]))
                    i += 5 + n
                elif kind == 2:
                    ty, k = t[i + 1], t[i + 2]
                    if i + 3 + 2 * k > len(t):
                        return None
                    ch.append((ty, list(struct.unpack_from(f"<{k}H", t, i + 3))))
                    i += 3 + 2 * k
                elif kind == 3:
                    src, out, dst, slot = struct.unpack_from("<HBHB", t, i + 1)
                    ed.append((src, out, dst, slot))
                    i += 7
                else:
                    return None
        except (IndexError, struct.error):
            return None
        return (vb, ch, ed) if (vb or ch or ed) else None

    def adopt(self, plen: int, watch: int, prog: bytes, cells: list, meta: bytes = b"", ctrl: int = 0) -> Graph:
        """Bouwt een Graph uit het programma en de cellen van de MCU en neemt diens celindeling over, zodat de
        volgende compilatie alleen verschillen stuurt (zonder RESET). Posities komen uit `meta`
        (per uitgangscel x/16 en y/16), anders worden de boxes automatisch gerangschikt. Een mc-tabel in `meta` brengt
        de multikanaals boxes en hun draden terug; klopt die niet met het programma, dan worden het gewone boxes."""
        try:
            g = self._adopt(plen, watch, prog, cells, meta, self._parse_mc_table(meta) if len(meta) > 2 * self.out_cells else None, ctrl)
        except (GraphError, KeyError, IndexError, ValueError, TypeError):
            g = self._adopt(plen, watch, prog, cells, meta, None, ctrl)
        convert_old_notes(g, deep=True)                    # midi.gate/pitch/vel van de MCU: midi.note (zelfde programma)
        return g

    def _adopt(self, plen, watch, prog, cells, meta, table, ctrl=0):
        prog = bytes(prog[:plen])
        instrs, pc = [], 0
        tmp_cell = {}                                 # tijdelijke buffer -> de cel die hij per sample draagt (blokuitvoering)
        rd_at = {}                                    # delay in een lus: objectadres -> de delay (delay.rd), delay.wr vult in/feedback
        zb_rd, zb_wr = {}, {}                         # blokdraad: adres van de ring -> cel van zb.rd / bronscel van zb.wr
        while pc < len(prog):
            spec = TYPES.get(prog[pc])
            if spec is None or spec["kind"] in ("const", "mc", "virtual"):
                raise GraphError("onbekend nodetype in het programma op de MCU")
            nin = len(spec["inputs"])
            ib = 4 + (2 if spec["state"] else 0)
            ia = ib + 2 * nin                         # na de celadressen (u16)
            il = ia + (1 if spec["imm"] else 0) + spec["immlen"]
            if pc + il > len(prog):
                raise GraphError("programma op de MCU is afgebroken")
            u = lambda i: prog[i] | (prog[i + 1] << 8)  # noqa: E731
            ins = [u(pc + ib + 2 * k) for k in range(nin)]
            if any(a >= TMP_ADDR and a - TMP_ADDR not in tmp_cell for a in ins):
                raise GraphError("tijdelijke buffer zonder bron in het programma op de MCU")
            ins = [tmp_cell[a - TMP_ADDR] if a >= TMP_ADDR else a for a in ins]
            obuf = prog[pc + 3] & OB_NONE
            if spec is TMP_GET or spec is TMP_PUT:    # alleen vervoer tussen blokken en eilanden, geen box
                if spec is TMP_PUT:
                    tmp_cell[obuf] = ins[0]
                pc += il
                continue
            if spec is ZB_RD or spec is ZB_WR:        # draad met blokvertraging: wordt weer een draad (met die markering)
                at = int.from_bytes(bytes(prog[pc + ia:pc + ia + 3]), "big")
                if spec is ZB_RD:
                    zb_rd[at] = u(pc + 1)
                    if obuf != OB_NONE:                   # zb.rd vult ook een tijdelijke buffer voor een blok erna
                        tmp_cell[obuf] = u(pc + 1)
                else:
                    zb_wr[at] = ins[0]
                pc += il
                continue
            if spec is DELAY_WR:                      # schrijfdeel van een delay in een lus: in en feedback horen bij de delay
                r = rd_at.get(bytes(prog[pc + ia:pc + ia + 3]))
                if r is None:
                    raise GraphError("delay.wr zonder delay.rd in het programma op de MCU")
                r["ins"][0], r["ins"][2] = ins[0], ins[1]
                pc += il
                continue
            if obuf != OB_NONE:
                for k in range(max(1, len(spec["outs"]))):
                    tmp_cell[obuf + k] = u(pc + 1) + k
            if spec is DELAY_RD:                      # leesdeel: de delay zelf (time); in en feedback komen van delay.wr
                ins = [None, ins[0], None]
            instrs.append({"spec": LOOKUP["z"] if spec is ZS else (LOOKUP["delay"] if spec is DELAY_RD else spec), "dst": u(pc + 1),
                           "st": u(pc + 4) if spec["state"] else None,
                           "nst": spec["state"], "ins": ins, "imm": prog[pc + ia] if spec["imm"] else None,
                           "raw": list(prog[pc + ia:pc + il]) if spec["immlen"] else None})
            if spec is DELAY_RD:
                rd_at[bytes(prog[pc + ia:pc + ia + 3])] = instrs[-1]
            pc += il
        if any(c is None for i in instrs for c in i["ins"]):
            raise GraphError("dsy.delay.rd zonder delay.wr in het programma op de MCU")
        if set(zb_rd) != set(zb_wr):
            raise GraphError("zb.rd zonder zb.wr (of omgekeerd) in het programma op de MCU")
        zb_src = {zb_rd[b]: (zb_wr[b], b) for b in zb_rd}   # cel van zb.rd -> (bronscel, adres van de ring)
        zb_links = {}                                 # (bron, lezer, ingang) -> (cel van zb.rd, adres van de ring)
        bind_ins = [i for i in instrs if i["spec"] is BIND]          # MIDI-learn: horen bij een bedieningsbox, zijn geen eigen box
        instrs = [i for i in instrs if i["spec"] is not BIND]
        # multikanaals boxes: de instructies van hun kanalen weer samenvoegen
        vboxes, edges = [], []
        if table:
            vboxes, chans, edges = table
            by_dst_i = {ins["dst"]: ins for ins in instrs}
            for ty, ccells in chans:
                mspec = TYPES[ty]
                base = LOOKUP[mspec["mc"]["base"]]
                members = [by_dst_i.get(c) for c in ccells]
                if mspec["kind"] != "mc" or not ccells or any(m is None or m["spec"] is not base for m in members):
                    raise GraphError("mc-tabel klopt niet met het programma")
                first = min(instrs.index(m) for m in members)
                merged = {"spec": mspec, "mc_cells": ccells, "members": members, "dst": ccells[0], "st": None, "ins": [], "imm": None}
                ids = {id(m) for m in members}
                instrs = [x for x in instrs if id(x) not in ids]
                instrs.insert(first, merged)
        g = Graph()
        by_cell, index, first_cell = {}, {}, {}
        for k, ins in enumerate(instrs):
            ccells = ins.get("mc_cells", [ins["dst"]])
            if "mc_cells" not in ins and ins["spec"]["outs"]:
                ccells = list(range(ins["dst"], ins["dst"] + n_outs(ins["spec"])))
            if any(c in by_cell for c in ccells):
                raise GraphError("twee nodes op de MCU delen een uitgangscel")
            uid = g.add_node(ins["spec"]["name"])
            ins["uid"] = uid
            for c in ccells:
                by_cell[c] = uid
            first_cell[uid] = ccells[0]
            index[uid] = k
        vref = {}
        for vi, (ty, args, x, y) in enumerate(vboxes):
            if TYPES[ty]["kind"] != "virtual":
                raise GraphError("mc-tabel klopt niet met het programma")
            uid = g.add_node(TYPES[ty]["name"], args, (x * 16.0, y * 16.0))
            vref[VREF + vi] = uid
            index[uid] = -1
        consts = {}                                   # pool-cel -> raw waarde
        # Een cel onder out_cells kan een const-box zijn of (als de pool overliep) een gedeelde constante. De posities
        # in `meta` zijn alleen voor boxes; ontbreken ze helemaal, dan gaan we uit van een const-box.
        have_meta = len(meta) >= 2 * self.out_cells and any(meta[:2 * self.out_cells])

        def is_box(c):
            return c < self.out_cells and (not have_meta or bool(meta[2 * c] or meta[2 * c + 1]))

        def box_at(c):
            """Box met uitgangscel c; een uitgangscel zonder instructie is een const-box."""
            if c >= self.cells:
                raise GraphError("adres buiten het geheugen")
            if c not in by_cell:
                if not is_box(c):
                    raise GraphError("verwijzing naar een onbekende box")
                uid = g.add_node("const", [from_raw(cells[c])])
                by_cell[c] = uid
                first_cell[uid] = c
                index[uid] = -1
            return by_cell[c]

        def ref_uid(r):
            return vref[r] if r >= VREF else box_at(r)

        edge_in = {(d, slot): (src, out) for src, out, d, slot in edges}
        for ins in instrs:
            spec = ins["spec"]
            if "members" in ins:                      # multikanaals box: draden uit de tabel, argumenten uit de kanalen
                mc = spec["mc"]
                base = LOOKUP[mc["base"]]
                members = ins["members"]
                if mc["param"] == "imm":
                    args = [float(m["imm"]) for m in members]
                else:
                    p = mc["param"]
                    args = []
                    for m in members:
                        consts[m["ins"][p]] = cells[m["ins"][p]]
                        args.append(from_raw(cells[m["ins"][p]]))
                if spec["inputs"]:
                    w = edge_in.get((ins["dst"], 0))
                    if w is not None:
                        g.connect(ref_uid(w[0]), ins["uid"], 0, w[1])
                        for m in members:             # constante-cellen die via draadwerk (combine/split) in gebruik zijn
                            c0 = m["ins"][0]
                            if c0 not in by_cell and not is_box(c0):
                                consts.setdefault(c0, cells[c0])
                    else:
                        for m in members:             # ongekoppeld: de ingang staat op de gedeelde constante
                            consts[m["ins"][0]] = cells[m["ins"][0]]
                g.nodes[ins["uid"]]["args"] = args
                continue
            vals, links = [], []
            for slot, c in enumerate(ins["ins"]):
                if c in zb_src:                       # leest een blokdraad: de draad komt van de bron van zb.wr
                    c_rd, (c, b) = c, zb_src[c]
                    if c >= self.cells or not (by_cell.get(c) is not None or is_box(c)):
                        raise GraphError("blokdraad zonder bronbox in het programma op de MCU")
                    src = box_at(c)
                    links.append((src, ins["uid"], slot, c - first_cell[src] if TYPES[g.nodes[src]["type"]]["outs"] else 0))
                    vals.append(None)
                    zb_links[(src, ins["uid"], slot)] = (c_rd, b)
                    continue
                if c >= self.cells:
                    raise GraphError("adres buiten het geheugen")
                w = edge_in.get((ins["dst"], slot))
                if w is not None:
                    links.append((ref_uid(w[0]), ins["uid"], slot, w[1]))
                    vals.append(None)
                    if c not in by_cell and not is_box(c):
                        consts.setdefault(c, cells[c])
                elif c in by_cell or is_box(c):
                    src = box_at(c)                   # bij een node met meerdere uitgangen bepaalt de cel de uitgang
                    links.append((src, ins["uid"], slot, c - first_cell[src] if TYPES[g.nodes[src]["type"]]["outs"] else 0))
                    vals.append(None)
                else:
                    consts[c] = cells[c]
                    vals.append(cells[c])
            for l in links:
                g.connect(*l)
            args = []
            for slot in arg_slots(spec):
                args.append(vals[slot])
            if spec["imm"]:
                args.append(ins["imm"])
            defaults = [to_raw(spec["inputs"][i]["default"]) for i in arg_slots(spec)] + ([spec["imm"]["default"]] if spec["imm"] else [])
            while args and (args[-1] is None or args[-1] == defaults[len(args) - 1]):
                args.pop()
            out = []
            for k, a in enumerate(args):              # een ingang met de standaardwaarde wordt een lege plek (een pin)
                if k < len(arg_slots(spec)):
                    out.append(None if a is None or a == defaults[k] else from_raw(a))
                else:
                    out.append(defaults[k] if a is None else a)
            if is_dsp(spec):                         # DaisySP: [adres u24][buffer-id?]; de buffernaam wordt b<id>
                out = ([f"b{ins['raw'][3]}"] if spec["strs"] else []) + out
            elif spec["immlen"]:                     # buffers: de namen zijn niet op de MCU bewaard, b<id> neemt hun plaats in
                raw = ins["raw"]
                out = [f"b{raw[0]}"]
                if spec["name"] == "buffer":
                    out.append(float(int.from_bytes(bytes(raw[4:7]), "big")))
                elif len(raw) > 1 and raw[1]:
                    out.append(spec["strs"][1]["choices"][raw[1]])
            g.nodes[ins["uid"]]["args"] = out
        for src, out, d, slot in edges:               # draden naar mc.combine / mc.split
            if d >= VREF:
                g.connect(ref_uid(src), vref[d], slot, out)
        g.block_delays = set(zb_links)
        for l in g.links:                             # achterwaartse draden tussen gewone nodes waren vertraagd
            if l in g.block_delays:
                continue
            sk, dk = index[l[0]], index[l[1]]
            if sk >= 0 and dk >= 0 and TYPES[g.nodes[l[0]]["type"]]["kind"] in ("op", "mc") \
                    and TYPES[g.nodes[l[1]]["type"]]["kind"] in ("op", "mc") and sk >= dk and not delay_late(g, l):
                g.fixed_delays.add(l)

        # celindeling overnemen
        s = _State(self.out_cells, self.cells)
        for uid, n in g.nodes.items():
            if uid in vref.values():
                continue
            c = first_cell[uid]
            s.out[uid] = (c, n["type"])
            s.free.discard(c)
            ins_ = next((i for i in instrs if i["uid"] == uid), None)
            if ins_ is not None and "mc_cells" in ins_:
                s.chs[uid] = list(ins_["mc_cells"])
                s.free -= set(ins_["mc_cells"])
            elif ins_ is not None and ins_["spec"]["outs"]:
                s.chs[uid] = list(range(c, c + n_outs(ins_["spec"])))
                s.free -= set(s.chs[uid])
            if holds_value(TYPES[n["type"]]):
                s.shadow[c] = cells[c]
                if TYPES[n["type"]].get("widget") in VALUE_WIDGETS:
                    n["val"] = from_raw(cells[c])
        bufdef = {i["raw"][0]: (int.from_bytes(bytes(i["raw"][1:4]), "big"), int.from_bytes(bytes(i["raw"][4:7]), "big"))
                  for i in instrs if i["spec"]["name"] == "buffer"}
        s.bufs = {f"b{k}": v for k, v in bufdef.items()}   # de buffers houden hun plek (en inhoud) bij de volgende compilatie
        for ins in instrs:
            sp = ins["spec"]
            if is_dsp(sp):                            # de DaisySP-instanties die op de MCU draaien
                s.dsp[ins["uid"]] = (sp["id"], int.from_bytes(bytes(ins["raw"][0:3]), "big"), bufdef.get(ins["raw"][3]) if sp["strs"] else None)
        for ins in instrs:
            if ins["st"] is not None:
                n = ins["nst"]                        # z.blk: een z met een toestandscel
                if ins["st"] + n > self.cells:
                    raise GraphError("toestandscellen buiten het geheugen")
                s.blocks[ins["uid"]] = (ins["st"], n)
                s.free -= set(range(ins["st"], ins["st"] + n))
        for l, (c, at) in zb_links.items():          # blokdraden houden hun cel en hun ring (en de inhoud daarvan)
            s.bw[l] = (c, at)
            s.free.discard(c)
        src_kind = {v: k for k, v in BIND_SRC.items()}
        src_kind[3] = "note"
        for ins in bind_ins:
            cl = ins["ins"]
            if ins["dst"] >= self.out_cells or any(c >= self.cells for c in cl):
                raise GraphError("adres buiten het geheugen")
            t = cl[5]
            uid = by_cell.get(t)
            if uid is None:                                           # trigger: het doel is zijn eerste toestandscel
                uid = next((u for u, (b, _n) in s.blocks.items() if b == t), None)
            if uid is None or TYPES[g.nodes[uid]["type"]].get("widget") not in LEARN_WIDGETS:
                raise GraphError("MIDI-learn zonder bedieningsbox in het programma op de MCU")
            raw = [cells[c] for c in cl[:5]]
            kind = src_kind.get(int(raw[2]) & 7)
            if kind is None:
                raise GraphError("onbekende MIDI-learn in het programma op de MCU")
            g.nodes[uid]["learn"] = {"kind": kind, "ch": int(raw[0]), "num": int(raw[1])}
            if TYPES[g.nodes[uid]["type"]].get("widget") == "numbox" and int(raw[2]) >> 3 == 0:
                g.nodes[uid]["args"] = [from_raw(raw[3]), from_raw(raw[4])]   # de grenzen staan alleen hier in het programma
            s.binds[uid] = (ins["dst"], tuple(raw) + (t,))
            s.free.discard(ins["dst"])
            for c in cl[:5]:
                consts[c] = cells[c]
        for c, raw in consts.items():
            s.free.discard(c)
            if raw in s.consts:
                s.pend.add(c)
            else:
                s.consts[raw] = c
                s.shadow[c] = raw
        self._s = s
        self._need_reset = False
        self._sent = (prog, watch, ctrl)

        # posities
        have = len(meta) >= 2 * self.out_cells
        real = [u for u in g.nodes if u not in vref.values()]
        for uid in real:
            c = first_cell[uid]
            if have and (meta[2 * c] or meta[2 * c + 1]):
                g.nodes[uid]["pos"] = (meta[2 * c] * 16.0, meta[2 * c + 1] * 16.0)
            else:
                g.nodes[uid]["pos"] = None
        if any(g.nodes[u]["pos"] is None for u in real):
            self._layout(g, index)
        return g

    def recall(self, rec: dict, prog: bytes, cells: list) -> Graph:
        """Na adopt(): de complete patch uit de meta-ruimte (unpack_patch) terugzetten, met subpatches, namen en boxformaten.
        De celindeling van adopt() wordt overgezet op de nummers van de patch, zodat er niets opnieuw gestuurd hoeft te worden
        en de toestand op de MCU blijft. Klopt de patch niet met het programma dat draait (bijv. gewijzigd en nog niet
        bewaard), dan GraphError en blijft de indeling van adopt() staan."""
        a = self._s
        try:
            g = Graph.from_dict(rec["patch"])
            flat, _ = flatten(g)
            cell2au = {c: u for u, (c, _t) in a.out.items()}
            s = _State(self.out_cells, self.cells)
            s.consts, s.shadow, s.free, s.pend = dict(a.consts), dict(a.shadow), set(a.free), set(a.pend)
            s.bufs = {str(k): (int(v[0]), int(v[1])) for k, v in rec.get("bufs", {}).items()}
            used, au2f = set(), {}
            rec_cells = {int(x) for cl in rec["cells"].values() for x in cl}    # cellen die bij een box horen
            for key, cl in rec["cells"].items():
                f, cl = int(key), [int(x) for x in cl]
                n = flat.nodes.get(f)
                if n is None or not cl:
                    raise GraphError("opgeslagen patch klopt niet met zichzelf")
                au = cell2au.get(cl[0])
                if au is not None:                          # deze box staat in het programma (of is een gebruikte constante)
                    if a.out[au][1] != n["type"] or list(a.chs.get(au, [cl[0]])) != cl:
                        raise GraphError("opgeslagen patch klopt niet met het programma op de MCU")
                    if au in a.blocks:
                        s.blocks[f] = a.blocks[au]
                    if au in a.dsp:
                        s.dsp[f] = a.dsp[au]
                    if au in a.binds:
                        s.binds[f] = a.binds[au]
                    used.add(au)
                    au2f[au] = f
                else:                                       # een const-box (heeft geen instructie): niet aangesloten, of het programma
                    # leest zijn cel als ingang. adopt() zag die cel dan als anonieme constante (in consts, of in pend als
                    # die waarde al een cel had). Hij hoort bij de box: een andere waarde in de box mag geen andere ingang raken.
                    owned = {v: k for k, v in s.consts.items()}
                    if any(c not in s.free and c not in s.pend and c not in owned for c in cl) or not holds_value(TYPES[n["type"]]):
                        raise GraphError("opgeslagen patch klopt niet met het programma op de MCU")
                    for c in cl:
                        if c in owned:                      # een andere cel met dezelfde waarde (uit pend) wordt de anonieme constante
                            raw = owned[c]
                            del s.consts[raw]
                            alt = sorted(x for x in s.pend if x not in cl and cells[x] == raw and x not in rec_cells)
                            if alt:
                                s.consts[raw] = alt[0]
                                s.pend.discard(alt[0])
                                s.shadow[alt[0]] = raw
                    s.free -= set(cl)
                    s.pend -= set(cl)
                    s.shadow[cl[0]] = cells[cl[0]]
                s.out[f], s.chs[f] = (cl[0], n["type"]), cl
            if set(a.out) - used:
                raise GraphError("op de MCU staan boxes die niet in de opgeslagen patch zitten")
            s.bw = {(au2f[src], au2f[dst], slot): v for (src, dst, slot), v in a.bw.items()}   # blokdraden: zelfde cel en ring
            for f, n in walk_fids(g):                       # bedieningsboxen: de stand op de MCU telt
                if TYPES[n["type"]].get("widget") in VALUE_WIDGETS and f in s.out:
                    n["val"] = from_raw(cells[s.out[f][0]])
            self._s = s
            c = self.compile(g, dry=True)
            if c.program != bytes(prog):
                raise GraphError("opgeslagen patch is ouder dan het programma op de MCU (niet bewaard na de laatste wijziging)")
            return g
        except (KeyError, ValueError, TypeError, IndexError, AttributeError) as e:
            self._s = a
            raise GraphError(f"opgeslagen patch onleesbaar: {e}") from e
        except GraphError:
            self._s = a
            raise

    @staticmethod
    def _layout(g, index):
        depth = {}
        for uid in sorted(g.nodes, key=lambda u: index[u]):
            ds = [depth[l[0]] + 1 for l in g.links if l[1] == uid and l[0] in depth and index[l[0]] < index[uid]]
            depth[uid] = max(ds, default=0)
        rows = {}
        for uid in sorted(g.nodes, key=lambda u: index[u]):
            if g.nodes[uid]["pos"] is None:
                col = rows.get(depth[uid], 0)
                rows[depth[uid]] = col + 1
                g.nodes[uid]["pos"] = (30.0 + 130 * col, 30.0 + 70 * depth[uid])

    # ---- berichten --------------------------------------------------------
    def frames(self, c: Compiled) -> list:
        """Bytes om te versturen, in volgorde. Roep dit direct na compile() aan, en alleen als de verbinding er is."""
        out = []
        if self._need_reset:
            out.append(msg_reset())
            self._need_reset = False
        # cellen die de editor beheert (constanten, standen van knoppen/sliders/numboxen, triggers: shadow) bewaart de MCU bij SAVE;
        # de rest zet hij alleen op een beginwaarde (uitgangen en toestand van nieuwe boxes): keep=False
        keep = self._s.shadow
        run = []
        for addr, raw in c.writes:
            k = addr in keep
            if run and (addr != run[-1][0] + 1 or len(run) >= proto.MEM_WRITE_MAX or k != run[-1][2]):
                out.append(msg_mem_write(run[0][0], [r for _, r, _k in run], run[0][2]))
                run = []
            run.append((addr, raw, k))
        if run:
            out.append(msg_mem_write(run[0][0], [r for _, r, _k in run], run[0][2]))
        if self._sent != (c.program, c.watch_n, c.ctrl_len):          # alleen een programmawissel als er echt iets veranderd is
            # De MCU heeft een enkele programmabuffer en staat stil tussen de eerste PROG_WRITE en de COMMIT:
            # stuur dus alleen de stukken die veranderd zijn.
            old = self._sent[0] if self._sent else b""
            for off in range(0, len(c.program), proto.PROG_CHUNK):
                new = c.program[off:off + proto.PROG_CHUNK]
                if old[off:off + proto.PROG_CHUNK] != new:
                    out.append(msg_prog_write(off, new))
            out.append(msg_prog_commit(len(c.program), c.watch_n, c.ctrl_len))
            self._sent = (c.program, c.watch_n, c.ctrl_len)
        return out


def _addr(x):
    """Een ingang uit de kanaallijsten: een cel (int) wordt ("a", cel); een gedeelde constante ("c", raw) blijft."""
    return ("a", x) if isinstance(x, int) else x


OB, OB_NONE, OB_ISLAND = 0x7F, 0x7F, 0x80     # ob-byte na dst: bit 7 = per sample (eiland), bit 0..6 = tijdelijke uitgangsbuffer
TMP_ADDR = 0xFF00                                # een ingang vanaf hier is tijdelijke buffer (adres - TMP_ADDR)
NTMP = LIM["tmp_bufs"]


def _enc_len(ins) -> int:
    """Lengte van een instructie in bytes: celadressen ("a"/"c") zijn u16, de rest een byte."""
    return sum(2 if isinstance(x, tuple) else 1 for x in ins)


def _size_txt(b: int) -> str:
    return f"{b / 1048576:.1f} MB" if b >= 1048576 else (f"{b / 1024:.1f} kB" if b >= 1024 else f"{b} B")


# ---- de complete patch in de meta-ruimte ------------------------------------------------------------
# Meta: [posities 2 x out_cells][mc-tabel ... tot PATCH_OFF][NGP1][lengte u32][zlib(JSON)]. Alleen als de meta-ruimte groot
# genoeg is (16 kB); anders alleen posities en de mc-tabel. Verwijzingen in de mc-tabel zijn u16: een cel, of VREF + i voor de i-de virtuele box.
PATCH_MAGIC = b"NGP1"
PATCH_OFF = 4096
VREF = 0x8000


def patch_offset(meta_bytes: int):
    """Waar de patch in de meta-ruimte begint, of None als er geen ruimte voor is."""
    return PATCH_OFF if meta_bytes >= PATCH_OFF + 256 else None


def walk_fids(g: Graph, base=None, env=None):
    """(nummer in de platte graph, node) voor alle boxes, ook die in subpatches (zelfde nummering als flatten). Een box in
    een loop-box komt een keer per kopie."""
    env = dict(SYSTEM_CONSTS) if env is None else dict(env)
    todo = {sub_name(n): n["args"][1] for n in g.nodes.values() if TYPES[n["type"]]["kind"] == "param" and len(n["args"]) > 1}
    while todo:                                            # de parameterboxen hier (zoals flatten; fouten tellen niet)
        done = {}
        for k, v in todo.items():
            try:
                done[k] = float(arg_value(v, env))
            except GraphError:
                pass
        if not done:
            break
        env.update(done)
        todo = {k: v for k, v in todo.items() if k not in done}
    for u, n in g.nodes.items():
        f = u if base is None else (base + 1) * FLAT_BASE + u
        yield f, n
        if TYPES[n["type"]]["kind"] == "macro":              # lookup/bank: de nodes waar hij uit bestaat (zelfde nummers als flatten)
            yield from walk_fids(macro_sub(n, f), f, env)
            continue
        if n.get("sub") is None:
            continue
        if TYPES[n["type"]]["kind"] != "loop":
            sub_env = dict(env)
            for k, v in (n.get("params") or {}).items():
                try:
                    sub_env[k] = float(arg_value(v, env))
                except GraphError:
                    pass
            yield from walk_fids(n["sub"], f, sub_env)
            continue
        try:
            var, lo, hi = n["args"][0], int(arg_value(n["args"][1], env)), int(arg_value(n["args"][2], env))
        except (GraphError, IndexError, TypeError):
            continue
        for k in range(lo, min(hi, lo + MAX_LOOP)):
            yield from walk_fids(n["sub"], f * LOOP_MUL + (k - lo), dict(env, **{var: k}))


def pack_patch(root: Graph, c: Compiled, bufs: dict, extra=None) -> bytes:
    """De complete patch (subpatches, namen, formaten, MIDI-learn) plus de celindeling, gecomprimeerd, voor in de meta-ruimte."""
    data = {"v": 1, "patch": root.to_dict(), "cells": {str(f): list(cl) for f, cl in sorted(c.chan.items())},
            "bufs": {k: list(v) for k, v in sorted(bufs.items())}}
    data.update(extra or {})
    z = zlib.compress(json.dumps(data, separators=(",", ":")).encode("utf-8"), 9)
    return PATCH_MAGIC + struct.pack("<I", len(z)) + z


def unpack_patch(meta):
    """Omgekeerde van pack_patch, uit de hele meta-ruimte; None als er geen (geldige) patch in staat."""
    off = patch_offset(len(meta))
    if off is None:
        return None
    t = bytes(meta[off:])
    if t[:4] != PATCH_MAGIC or len(t) < 8:
        return None
    n = struct.unpack_from("<I", t, 4)[0]
    if 8 + n > len(t):
        return None
    try:
        data = json.loads(zlib.decompress(t[8:8 + n]).decode("utf-8"))
    except (zlib.error, ValueError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) and data.get("v") == 1 and "patch" in data and "cells" in data else None


def build_mc_table(g: Graph, c: Compiled, cap: int):
    """Bytes voor de mc-tabel in de meta-ruimte van de MCU (zodat multikanaals boxes bij laden uit de MCU terugkomen, ook als de complete patch er niet in past),
    b"" als er geen mc-boxen zijn, of None als het niet in `cap` bytes past."""
    spec_of = {u: TYPES[n["type"]] for u, n in g.nodes.items()}
    virtual = sorted(u for u, sp in spec_of.items() if sp["kind"] == "virtual")
    chan = sorted(u for u, sp in spec_of.items() if mc_role(sp) == "chan" and sp["mc"].get("param") != "buf")
    if not virtual and not chan:
        return b""
    vidx = {u: VREF + i for i, u in enumerate(virtual)}

    def ref(u):
        return vidx[u] if u in vidx else c.chan[u][0]
    out = bytearray()
    for u in virtual:
        x, y = g.nodes[u]["pos"]
        args = [max(0, min(255, int(a))) for a in g.nodes[u]["args"]]
        out += bytes([1, spec_of[u]["id"], len(args)] + args + [max(1, min(255, round(x / 16))), max(1, min(255, round(y / 16)))])
    for u in chan:
        out += bytes([2, spec_of[u]["id"], len(c.chan[u])]) + struct.pack(f"<{len(c.chan[u])}H", *c.chan[u])
    special = set(virtual) | set(chan)
    for src, dst, slot in g.links:
        if src in special or dst in special:
            out += bytes([3]) + struct.pack("<HBHB", ref(src), g.outlet_of((src, dst, slot)), ref(dst), slot)
    return bytes(out) if len(out) <= cap else None
