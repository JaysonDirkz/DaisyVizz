"""Pure Data-achtige canvas-logica, zonder GUI-afhankelijkheden (dus testbaar).

Een "box" is een node met alleen zijn tekst, bijvoorbeeld "const 0.5". Ingangen zitten bovenaan,
de uitgang onderaan; draden lopen met rechte hoeken om de boxes heen (router.py) en boxes overlappen nooit. Alle coordinaten zijn canvas-pixels (y omlaag).
De GUI roept mouse_down/move/up en de bewerk-functies aan en tekent de toestand.
"""
import difflib
import itertools
import json
import math
import random
import ast
import re
import time
from dataclasses import dataclass
from typing import Optional

from compiler import LEARN_WIDGETS, is_expr, midi_bind, number_ports, port_nr, share_subpatches, sub_name
from textmode import TextError, box_from_text, box_to_text, code_subpatch, expr_graph
import subfiles
from compiler import PARAM, SYSTEM_CONSTS, copy_def, rename_name, subst_expr, walk_patchers
from compiler import GraphError, eval_expr, macro_error, OLD_NOTE, SYSEX_TEXT
from compiler import Graph, TYPES, LOOKUP, arg_names, arg_slots, max_args, mc_args_error, mc_role, n_inputs_of, n_outlets_of, ports_of, visible_inputs
from protocol import SPEC
import router

MAX_NODES = SPEC["limits"]["out_cells"]
CHAR_W = 7        # breedte van een teken in het standaardlettertype van Dear PyGui (13 px)
TEXT_PAD = 5
BOX_H = 20
LINE_H = 14                            # extra hoogte per regel van een box met meerdere regels (expressiebox)
MIN_W = 36
SLIDER_W, SLIDER_H, SLIDER_HEAD = 52, 110, 16     # verticale schuif: breedte, hoogte, hoogte van de kop (waarde, daar sleep je de box)
NUM_W = 76                                        # getalbox
KNOB_HEAD = 16                                    # knob: hoogte van de kop (waarde, daar sleep je de box)
NUMBOX_TRI = 14                                   # numbox: breedte van het driehoekje links (daar sleep je de box)
# standaard- en minimumgrootte van de bedieningsboxen (breedte, hoogte); een box die hier niet staat is een gewone tekstbox
WIDGET_SIZE = {"slider": ((52, 110), (24, 50)), "knob": ((52, 70), (36, 50)), "toggle": ((24, 24), (16, 16)),
               "trigger": ((24, 24), (16, 16)), "meter": ((18, 100), (10, 30))}
TAG_H = 17        # geleerde bedieningsbox: hoogte van de strook onderin met kanaal en nummer (bijv. 'CC74 k3')
TAG_CHAR_W = CHAR_W   # die tekst heeft hetzelfde lettertype als de naam van een box (13 px)
VALUE_DRAG_PX = 150                               # knob/numbox: zoveel pixels slepen = het hele bereik (Shift: tien keer zo fijn)
NUMBOX_STEP = 0.01                                # numbox zonder grenzen: verandering per pixel
IO_W = 9          # breedte van een in-/uitgang
IO_H = 3
IO_GAP = 3        # minimale ruimte tussen twee ingangen
HIT = 4           # extra raakzone in pixels (draden)
IO_PAD_X = 6      # extra raakzone links/rechts van een in- of uitgang
IO_R = 4.0        # straal van het rondje van een in-/uitgang (zweeft boven of onder de box)
IO_GAP_Y = 2      # ruimte tussen de box en het rondje
IO_PAD_Y = 8 + IO_GAP_Y + 2 * IO_R   # extra raakzone buiten de box bij in- en uitgangen (het rondje en wat ruimte)
BOX_ROUND = 4     # afronding van de hoeken van een box
WIRE_R = 8        # straal van de bochten in een draad (kleiner als de stukken ernaast kort zijn)
HOP_R = 5         # straal van het boogje waarmee een horizontaal stuk over een verticale draad springt
RESIZE_ZONE = 5   # raakzone langs de rechter (en bij schuif/getalbox onder-) rand om een box te schalen
SLIDER_MIN_W, SLIDER_MIN_H = 24, 50
SNAP_D = 6        # bij het slepen van een box: uitlijnen op andere boxes binnen zoveel pixels
SNAP_PIN = 10     # bij het slepen van een box: een ingang recht onder de uitgang waar zijn draad vandaan komt (en andersom)
GRAB = 9          # een geselecteerde draad bij zijn uiteinde pakken: raakzone in pixels
SNAP = 18         # bij loslaten van een draad: dichtstbijzijnde ingang binnen zoveel pixels wordt gekozen
GAP = 8           # ruimte tussen twee boxes die je neerzet (ze overlappen nooit); minstens 2 * router.MARGIN
FREE_RADII = (200, 800, 3200, 12800)   # zoeken naar de dichtstbijzijnde vrije plek: steeds grotere straal (pixels)

# klikteller van de triggers: elke klik een nieuwe stand (de MCU geeft een puls als de stand verandert). Een willekeurig
# begin, zodat een klik na het herstarten van de editor niet toevallig dezelfde stand geeft als wat de MCU nog kent.
_HITS = itertools.count(random.randint(1, 1000000))

EXPR_ID = LOOKUP["expr"]["id"]
NAMES = LOOKUP    # getypte naam (kleine letters, incl. aliassen) -> node-spec

# In- en uitgangen van de MCU: deze boxes krijgen een eigen kleur in de editor
AUDIO_IO = {"adc", "dac", "mc.adc", "mc.dac"}
# MIDI-boxes: wat er geleerd/gekoppeld kan worden. 'cc' = kanaal + controllernummer, 'note'/'bend' = alleen het kanaal
MIDI_BIND = {"midi.cc": "cc", "midi.ccout": "cc", "midi.note": "note", "midi.pitch": "note", "midi.vel": "note", "midi.gate": "note",
             "midi.noteout": "note", "midi.bend": "bend", "midi.in": "raw",
             "midi.nrpn": "nrpn", "midi.nrpnout": "nrpn"}
MIDI_OUT = {"midi.ccout", "midi.noteout", "midi.nrpnout"}


class BoxTextError(ValueError):
    pass


def display_name(spec):
    return spec["name"]


def fmt_arg(v):
    if is_expr(v):                                   # uitdrukking in een loopvariabele (i+2)
        return v["expr"].replace(" ", "")
    return v if isinstance(v, str) else f"{float(v):g}"


EXPR_TOKEN = re.compile(r"[A-Za-z_0-9.+*/%()-]+")


def box_text(spec, args):
    if spec["kind"] == "expr":                        # expressiebox: de expressie zelf
        return args[0] if args else ""
    if spec["kind"] == "comment":                     # commentaar: // tekst
        return ("// " + args[0]) if args and args[0] else "//"
    if spec["name"] == "const":                       # een constante is gewoon het getal
        return fmt_arg(args[0] if args else spec["args"][0]["default"])
    if spec["kind"] == "param":                       # parameter: [fb 0.5], [n 5*samplerate]
        return " ".join([args[0] if args else "?"] + [fmt_arg(a) for a in args[1:2]])
    if spec["kind"] == "sub":                         # een subpatch: alleen zijn naam
        return next((a for a in args if isinstance(a, str)), None) or "sub"
    if spec["kind"] == "port":                        # [in 0], [out 1 mix]: nummer, en een naam als die er is
        nr = port_nr({"args": args})
        name = next((a for a in args if isinstance(a, str)), None)
        return " ".join(["in" if spec["name"] == "inlet" else "out"] + ([str(nr)] if nr is not None else []) + ([name] if name else []))
    if any(a is None for a in args) or spec is SYSEX_TEXT:   # een lege plek (uit de code editor) en tekst kan alleen in de tekstnotatie
        return box_to_text(spec, args)
    return " ".join([display_name(spec)] + [fmt_arg(v) for v in args])


def box_width(text, n_inputs=0):
    need = n_inputs * IO_W + max(0, n_inputs - 1) * IO_GAP
    return max(MIN_W, max(len(t) for t in text.split("\n")) * CHAR_W + 2 * TEXT_PAD, need)


def box_height(text):
    """Hoogte van een box met deze tekst: een regel is BOX_H, elke regel meer LINE_H."""
    return BOX_H + text.count("\n") * LINE_H


def parse_box_text(text, loopvars=()):
    """'clip 0 0.5' -> (node-spec, [0.0, 0.5]). Met haakjes is het de notatie van de code editor (clip(, 0, 0.5), zie
    textmode.box_from_text), bedoeld voor boxes met meerdere nodes op een regel. Gooit BoxTextError met een leesbare
    melding. loopvars: de loopvariabelen op deze plek (in een loop-box): dan mag een getal ook een uitdrukking zijn (dac i+2)."""
    st = text.strip()
    words = st.replace(",", ".").split()
    if len(words) == 2 and words[0].lower() == "sub" and words[1].isidentifier():   # [sub naam]: een nieuwe lege subpatch
        return LOOKUP["patcher"], [words[1]]                           # (sub of sub 3 blijft aftrekken)
    if words and words[0].lower() in PORT_WORDS and "(" not in st:      # [in 0], [in 0 naam], [out 1]
        nrs = [w for w in words[1:] if _is_number(w)]
        names = [w for w in words[1:] if not _is_number(w)]
        if len(nrs) > 1 or len(names) > 1 or any(float(w) != int(float(w)) or float(w) < 0 for w in nrs):
            raise BoxTextError(f"{words[0]}: een nummer (0, 1, ...) en eventueel een naam, bijv. {words[0]} 0 mix")
        return LOOKUP[PORT_WORDS[words[0].lower()]], names + [float(int(float(w))) for w in nrs]
    if ("(" in st or "\n" in st) and not st.startswith("//") and st.lower().split(" ")[0] not in ("comment", "for", "loop"):
        try:
            return box_from_text(st, loopvars)
        except TextError as e:
            raise BoxTextError(e.args[0])
    spec, args = _parse_own(text, loopvars)
    if spec["kind"] == "expr":                         # alleen om te laden; een expressiebox typ je met haakjes
        raise BoxTextError("typ een expressie met haakjes, bijv. wrap(adc(0) + 5)")
    return spec, args


MIDI_NOTE_OUTS = ("gate", "pitch", "vel")
FREE_NOT = {"in", "out", "blk", "sub", "for", "return", "if", "param", "loop", "comment"}   # nooit een parameternaam
PORT_WORDS = {"in": "inlet", "inlet": "inlet", "out": "outlet", "outlet": "outlet"}


def _is_number(w):
    try:
        float(w)
        return True
    except ValueError:
        return False


def _parse_own(text, loopvars=()):
    """De gewone boxnotatie: naam en argumenten met spaties ('clip 0 0.5', 'p verb', 'for i 0 8', '0.5')."""
    st = text.strip()
    if st.startswith("//") or st.lower().split(" ")[0] == "comment":      # commentaar: de rest is de tekst (met spaties)
        rest = st[2:] if st.startswith("//") else st[len("comment"):]
        rest = " ".join(rest.split())
        return LOOKUP["comment"], ([rest] if rest else [])
    tokens = text.replace(",", ".").split()          # decimale komma mag ook
    if not tokens:
        raise BoxTextError("lege tekst")
    num = _number(tokens[0])
    if num is not None:                              # een los getal is een constante
        if len(tokens) > 1:
            raise BoxTextError(f"na het getal {tokens[0]} mag niets meer staan")
        return NAMES["const"], [num]
    spec = NAMES.get(tokens[0].lower())
    if spec is None:
        close = difflib.get_close_matches(tokens[0].lower(), list(NAMES), n=3, cutoff=0.5)
        hint = f" - bedoel je: {', '.join(close)}?" if close else ""
        raise BoxTextError(f"onbekende node '{tokens[0]}'{hint}")
    if spec is SYSEX_TEXT:                           # tekst en lege plekken: alleen met haakjes
        raise BoxTextError('midi.sysexout: met haakjes, bijv. midi.sysexout("abc", , 65) (een lege plek is een ingang)')
    if spec["name"] in OLD_NOTE:                     # midi.gate/pitch/vel: nu een uitgang van midi.note
        raise BoxTextError(f"{spec['name']} is nu midi.note ch, uitgang {OLD_NOTE[spec['name']] + 1} "
                           f"({MIDI_NOTE_OUTS[OLD_NOTE[spec['name']]]})")
    name, args = display_name(spec), []
    rest = tokens[1:]
    if spec["strs"]:                                  # leidende woorden: buffernaam, modus
        k = 0
        while k < len(rest) and k < len(spec["strs"]) and _number(rest[k]) is None:
            args.append(rest[k])
            k += 1
        rest = rest[k:]
    for t in rest:
        try:
            v = float(t)
        except ValueError:
            v = float("nan")
        if not math.isfinite(v):
            names = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", t))
            if loopvars and names and names <= set(loopvars) and EXPR_TOKEN.fullmatch(t):
                try:
                    eval_expr(t, {k: 0 for k in loopvars})
                except GraphError as e:
                    raise BoxTextError(str(e))
                args.append({"expr": t})
                continue
            if names and loopvars:
                raise BoxTextError(f"'{t}' is geen getal (namen hier: {', '.join(loopvars)})")
            raise BoxTextError(f"'{t}' is geen getal")
        args.append(v)
    m = max_args(spec)
    if spec["strs"]:
        from compiler import split_args, strs_error
        given = split_args(args)[0]
        err = strs_error(spec, given) if given else None     # een ontbrekende naam meldt de compiler op de box zelf
        if err:
            raise BoxTextError(err)
        if len(split_args(args)[1]) > m - len(spec["strs"]):
            raise BoxTextError(f"{name}: te veel getallen")
    if mc_role(spec):
        err = mc_args_error(spec, args, partial=True)
        if err:
            raise BoxTextError(err)
    if spec["kind"] == "macro":                      # lookup, bank
        err = macro_error(spec, args, partial=True)
        if err:
            raise BoxTextError(err)
    if len(args) > m:
        raise BoxTextError(f"{name} heeft geen argumenten" if m == 0 else f"{name} heeft maar {m} argument(en)")
    if spec["imm"] and len(args) > len(arg_slots(spec)) and not is_expr(args[len(arg_slots(spec))]):
        v, count = args[len(arg_slots(spec))], SPEC["io"][spec["imm"]["io"]]
        if v != int(v) or not (0 <= v < count):
            raise BoxTextError(f"{name}: nummer moet 0 t/m {count - 1} zijn")
    return spec, args


def _number(tok):
    try:
        v = float(tok)
    except ValueError:
        return None
    return v if math.isfinite(v) and tok.lower() not in ("inf", "nan", "infinity") else None


def legacy_only(word):
    """Is `word` alleen een oude naam van een node (zoals metro voor dsy.metro)? Die verliest van een subpatch met die naam."""
    spec = LOOKUP.get(word.lower())
    return spec is not None and word.lower() in {o.lower() for o in spec["legacy"]} \
        and word.lower() != spec["name"].lower() and word.lower() not in {a.lower() for a in spec.get("aliases", [])}


def suggestions(text, limit=8, subs=()):
    """Keuzelijst bij het typen van de naam: [(naam, argumenten, uitleg)]. Alleen zolang je nog de naam typt. `subs`: namen
    van subpatches in het project (bestanden in subpatchers/); die komen eerst als ze passen."""
    t = text.strip().lower()
    if not t or " " in text.lstrip() or _number(t.replace(",", ".")) is not None:
        return []
    own = [(s, "", "subpatch") for s in subs if s.lower().startswith(t)
           and (LOOKUP.get(s.lower()) is None or legacy_only(s))]
    if own:
        return (own + [x for x in suggestions(text, limit) if x[0] not in {o[0] for o in own}])[:limit]
    shown = [k for k in NAMES if k not in {o.lower() for o in NAMES[k]["legacy"]} and NAMES[k]["kind"] != "expr"
             and NAMES[k]["name"] not in OLD_NOTE]   # oude namen (ladder) niet tonen
    keys = [k for k in shown if k.startswith(t)] or [k for k in shown if t in k] \
        or difflib.get_close_matches(t, shown, n=limit, cutoff=0.6)
    best = {}
    for k in keys:
        spec = NAMES[k]
        cur = best.get(spec["id"])
        if cur is None or (k == spec["name"].lower()) or (cur != spec["name"].lower() and len(k) < len(cur)):
            best[spec["id"]] = k
    items = sorted(best.values(), key=lambda k: (k != t, len(k), k))[:limit]
    return [(k, " ".join(arg_names(NAMES[k])), NAMES[k]["doc"]) for k in items]


def _seg_dist(px, py, x1, y1, x2, y2):
    dx, dy = x2 - x1, y2 - y1
    l2 = dx * dx + dy * dy
    if l2 == 0:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / l2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def _seg_in_rect(p, q, rect):
    """Raakt het lijnstuk p-q de rechthoek (x, y, w, h)? (Liang-Barsky)"""
    x, y, w, h = rect
    (x1, y1), (x2, y2) = p, q
    t0, t1 = 0.0, 1.0
    dx, dy = x2 - x1, y2 - y1
    for pp, qq in ((-dx, x1 - x), (dx, x + w - x1), (-dy, y1 - y), (dy, y + h - y1)):
        if pp == 0:
            if qq < 0:
                return False
            continue
        t = qq / pp
        if pp < 0:
            t0 = max(t0, t)
        else:
            t1 = min(t1, t)
        if t0 > t1:
            return False
    return True


def _overlap(a, b, gap=GAP):
    """Liggen de rechthoeken (x, y, w, h) dichter dan `gap` bij elkaar (of over elkaar)?"""
    return a[0] < b[0] + b[2] + gap and b[0] < a[0] + a[2] + gap and a[1] < b[1] + b[3] + gap and b[1] < a[1] + a[3] + gap


def free_offset(rects, others):
    """Kleinste verschuiving (dx, dy) waarmee de groep `rects` geen van `others` raakt (minstens GAP ertussen) en niet
    links of boven 0 komt; (0, 0) als hij al vrij ligt. De dichtstbijzijnde vrije plek ligt altijd tegen randen van andere
    boxes aan, dus alleen die plekken worden geprobeerd: eerst in de buurt, dan steeds verder weg."""
    if not rects:
        return (0, 0)
    gx, gy = min(r[0] for r in rects), min(r[1] for r in rects)
    gr, gb = max(r[0] + r[2] for r in rects), max(r[1] + r[3] for r in rects)
    gw, gh = gr - gx, gb - gy

    C = 64                                              # vakjes van C pixels: per plek alleen de boxes in die vakjes

    def cells(x0, y0, x1, y1):
        return ((i, j) for i in range(int(x0 // C), int(x1 // C) + 1) for j in range(int(y0 // C), int(y1 // C) + 1))

    def free(dx, dy, grid):
        bx, by, br, bb = gx + dx - GAP, gy + dy - GAP, gr + dx + GAP, gb + dy + GAP
        cand = {o for c in cells(bx, by, br, bb) for o in grid.get(c, ())}
        return not cand or not any(_overlap((r[0] + dx, r[1] + dy, r[2], r[3]), o) for r in rects for o in cand)

    for R in FREE_RADII:
        near = [o for o in others if o[0] < gr + R + GAP and o[0] + o[2] > gx - R - GAP
                and o[1] < gb + R + GAP and o[1] + o[3] > gy - R - GAP]
        grid = {}
        for o in near:
            for c in cells(o[0], o[1], o[0] + o[2], o[1] + o[3]):
                grid.setdefault(c, []).append(o)
        xs = {0.0, -gx} | {v for o in near for v in (o[0] + o[2] + GAP - gx, o[0] - GAP - gw - gx)}
        ys = {0.0, -gy} | {v for o in near for v in (o[1] + o[3] + GAP - gy, o[1] - GAP - gh - gy)}
        xs = sorted(v for v in xs if -R <= v <= R and gx + v >= 0)
        ys = sorted(v for v in ys if -R <= v <= R and gy + v >= 0)
        for dx, dy in sorted(((dx, dy) for dx in xs for dy in ys), key=lambda o: (o[0] * o[0] + o[1] * o[1], o[1], o[0])):
            if free(dx, dy, grid):
                return (dx, dy)
    return None


def wire_hops(routes, nets=None):
    """{draad: {stuk: [x, ...]}}: waar een horizontaal stuk een verticaal stuk van een andere draad kruist (zoals in een
    elektrisch schema springt het horizontale stuk eroverheen). Draden uit dezelfde uitgang (zelfde `nets`-waarde) zijn
    hetzelfde signaal: daar geen boogje. Een kruising vlak bij een bocht of een uiteinde telt niet."""
    nets = nets or {}
    vert = []
    for l, pts in routes.items():
        for p, q in zip(pts, pts[1:]):
            if p[0] == q[0] and p[1] != q[1]:
                vert.append((l, p[0], min(p[1], q[1]), max(p[1], q[1])))
    out = {}
    room = HOP_R + 1
    for l, pts in routes.items():
        for k, (p, q) in enumerate(zip(pts, pts[1:])):
            if p[1] != q[1] or p[0] == q[0]:
                continue
            x0, x1, y = min(p[0], q[0]), max(p[0], q[0]), p[1]
            xs = sorted(x for m, x, a, b in vert if m != l and (nets.get(m, m) != nets.get(l, l))
                        and x0 + room + (WIRE_R if k > 0 else 0) <= x <= x1 - room - (WIRE_R if k < len(pts) - 2 else 0)
                        and a + 1 < y < b - 1)
            if xs:
                out.setdefault(l, {})[k] = sorted(set(xs))
    return out


def wire_shape(pts, hops=None, r=WIRE_R, hop=HOP_R, steps=6):
    """De punten van een draad om te tekenen: bochten afgerond (straal r, hooguit de halve lengte van de stukken ernaast;
    van het eerste en laatste stuk mag de hele lengte, daar zit geen andere bocht)
    en een halfrond boogje (straal hop, naar boven) op elke x in hops[stuk]. Kruisingen die dicht bij elkaar liggen krijgen
    een gezamenlijk, breder boogje."""
    hops = hops or {}
    n = len(pts)
    if n < 2:
        return list(pts)
    cut = [0.0] * n                                             # per hoekpunt: zoveel gaat er van de stukken ernaast af
    for i in range(1, n - 1):
        a, b, c = pts[i - 1], pts[i], pts[i + 1]
        la, lc = math.hypot(b[0] - a[0], b[1] - a[1]), math.hypot(c[0] - b[0], c[1] - b[1])
        cut[i] = min(r, la if i == 1 else la / 2, lc if i == n - 2 else lc / 2) if la and lc else 0.0

    def along(p, q, d):
        L = math.hypot(q[0] - p[0], q[1] - p[1])
        return p if not L else (p[0] + (q[0] - p[0]) * d / L, p[1] + (q[1] - p[1]) * d / L)

    out = [pts[0]]
    for k in range(n - 1):
        p, q = pts[k], pts[k + 1]
        L = math.hypot(q[0] - p[0], q[1] - p[1])
        s, e = along(p, q, cut[k]), along(p, q, L - cut[k + 1])
        if k > 0 and cut[k]:                                    # de bocht bij p: kwadratische bezier met p als hoekpunt
            a = along(pts[k - 1], p, math.hypot(p[0] - pts[k - 1][0], p[1] - pts[k - 1][1]) - cut[k])
            for j in range(1, steps):
                t = j / steps
                out.append(((1 - t) ** 2 * a[0] + 2 * (1 - t) * t * p[0] + t * t * s[0],
                            (1 - t) ** 2 * a[1] + 2 * (1 - t) * t * p[1] + t * t * s[1]))
        out.append(s)
        xs = hops.get(k)
        if xs and p[1] == q[1]:
            groups = []                                         # kruisingen die elkaars boogje raken: een boogje
            for x in xs:
                if groups and x - groups[-1][1] <= 2 * hop + 2:
                    groups[-1][1] = x
                else:
                    groups.append([x, x])
            right = q[0] > p[0]
            if not right:
                groups = [[b_, a_] for a_, b_ in reversed(groups)]
            y = p[1]
            for g0, g1 in groups:
                cx, half = (g0 + g1) / 2, abs(g1 - g0) / 2 + hop
                for j in range(steps * 2 + 1):                  # halve ellips, hoogte hop, in de looprichting
                    th = math.pi * j / (steps * 2)
                    ang = math.pi - th if right else th
                    out.append((cx + half * math.cos(ang), y - hop * math.sin(ang)))
        out.append(e)
    out.append(pts[-1])
    clean = [out[0]]
    for pt in out[1:]:
        if pt != clean[-1]:
            clean.append(pt)
    return clean


def _midpoint(pts):
    """Het punt halverwege de lengte van een draad."""
    segs = [(p, q, math.hypot(q[0] - p[0], q[1] - p[1])) for p, q in zip(pts, pts[1:])]
    rest = sum(s[2] for s in segs) / 2
    for p, q, n in segs:
        if rest <= n and n:
            return (p[0] + (q[0] - p[0]) * rest / n, p[1] + (q[1] - p[1]) * rest / n)
        rest -= n
    return pts[0]


# uitlijnen en verdelen: (modus van Canvas.align, menutekst, sneltoets); verdelen kan pas vanaf drie boxes
ALIGN_MENU = [("links", "Align Left", "Alt+Left"), ("rechts", "Align Right", "Alt+Right"),
              ("boven", "Align Top", "Alt+Up"), ("onder", "Align Bottom", "Alt+Down"),
              ("midden horizontaal", "Center Horizontally", "Alt+H"), ("midden verticaal", "Center Vertically", "Alt+V"),
              ("verdeel horizontaal", "Distribute Horizontally", "Alt+Shift+H"),
              ("verdeel verticaal", "Distribute Vertically", "Alt+Shift+V")]


def _action(fn):
    """Een bewerking die als een geheel ongedaan gemaakt kan worden (Ctrl+Z)."""
    def wrapper(self, *a, **kw):
        self._begin()
        try:
            return fn(self, *a, **kw)
        finally:
            self._end()
    wrapper.__name__, wrapper.__doc__ = fn.__name__, fn.__doc__
    return wrapper


def snapshot_to_json(snap) -> str:
    """Een selectie als JSON-tekst (voor het systeemklembord); nodes met hun typenaam, dus ook leesbaar in een andere editor."""
    return json.dumps({
        "nodegui": 1,
        "nodes": [dict({"type": name, "args": args, "pos": [x, y]}, **({"val": snap["vals"][i]} if i in snap.get("vals", {}) else {}),
                       **snap.get("sizes", {}).get(i, {}), **({"sub": snap["subs"][i]} if i in snap.get("subs", {}) else {}),
                       **({"learn": snap["learns"][i]} if i in snap.get("learns", {}) else {}))
                  for i, (name, args, (x, y)) in enumerate(snap["nodes"])],
        "links": [list(l) for l in snap["links"]],
    })


def patch_to_snapshot(data):
    """Een compleet patchbestand (zoals Opslaan het schrijft: version/nodes met uid/links) als selectie, om te plakken.
    None als het geen geldige patch is."""
    try:
        if not isinstance(data, dict) or "nodegui" in data or not data.get("nodes") or "uid" not in data["nodes"][0]:
            return None
        g = Graph.from_dict(data)                         # controleert de patch en zet de outlets bij de links
    except Exception:                                      # noqa: BLE001
        return None
    order = sorted(g.nodes)
    idx = {u: i for i, u in enumerate(order)}
    ns = [g.nodes[u] for u in order]
    return {"nodes": [(TYPES[n["type"]]["name"], list(n["args"]), tuple(n["pos"])) for n in ns],
            "links": [(idx[s], idx[d], slot, g.outlet_of((s, d, slot))) for s, d, slot in g.links],
            "vals": {i: n["val"] for i, n in enumerate(ns) if n.get("val") is not None},
            "sizes": {i: {k: n[k] for k in ("w", "h") if n.get(k) is not None} for i, n in enumerate(ns) if n.get("w") or n.get("h")},
            "subs": {i: n["sub"].to_dict() for i, n in enumerate(ns) if n.get("sub") is not None},
            "learns": {i: dict(n["learn"]) for i, n in enumerate(ns) if n.get("learn")}}


def is_patch_json(text):
    """Is de tekst een compleet patchbestand (en geen selectie uit Ctrl+C)?"""
    try:
        data = json.loads(text)
        return isinstance(data, dict) and "nodegui" not in data and bool(data.get("nodes")) and "uid" in data["nodes"][0]
    except Exception:                                      # noqa: BLE001  geen JSON of een andere vorm
        return False


def snapshot_from_json(text):
    """Omgekeerde van snapshot_to_json; None bij alles wat geen geldige selectie is.
    Een compleet patchbestand (de inhoud van patch.json) wordt ook geaccepteerd."""
    try:
        data = json.loads(text)
        if isinstance(data, dict) and "nodegui" not in data:
            return patch_to_snapshot(data)
        if not isinstance(data, dict) or data.get("nodegui") != 1 or not data["nodes"]:
            return None
        nodes, vals, sizes, subs, learns = [], {}, {}, {}, {}
        for i, n in enumerate(data["nodes"]):
            if n.get("sub") is not None:
                Graph.from_dict(n["sub"])                 # moet een geldige graph zijn
                subs[i] = n["sub"]
            if n["type"].lower() not in LOOKUP:
                return None
            args = [a if isinstance(a, str) else float(a) for a in n.get("args", [])]
            nodes.append((n["type"], args, (float(n["pos"][0]), float(n["pos"][1]))))
            if n.get("val") is not None:
                vals[i] = float(n["val"])
            sz = {k: float(n[k]) for k in ("w", "h") if n.get(k) is not None}
            if sz:
                sizes[i] = sz
            if isinstance(n.get("learn"), dict):
                learns[i] = dict(n["learn"])
        links = [(int(a), int(b), int(c), int(o)) for a, b, c, o in data["links"] if 0 <= a < len(nodes) and 0 <= b < len(nodes)]
        return {"nodes": nodes, "links": links, "vals": vals, "sizes": sizes, "subs": subs, "learns": learns}
    except Exception:                                      # noqa: BLE001  alles wat geen geldige selectie is
        return None


@dataclass
class Edit:
    uid: Optional[int]      # None = nieuwe box die nog niet in de graph zit
    x: float
    y: float
    text: str
    insert: Optional[tuple] = None   # draad (src, dst, slot) waar de nieuwe box in geplaatst wordt


class Canvas:
    def __init__(self, graph=None):
        self.root = graph or Graph()
        self.path = []            # uids van de patchers waar je in zit (leeg = hoofdpatch)
        self.sel = set()
        self.sel_links = set()    # geselecteerde draden: (src, dst, slot)
        self.edit = None
        self.undo_stack, self.redo_stack = [], []
        self._pre = None          # toestand aan het begin van de lopende bewerking
        self.drag = None
        self.typing = None        # een getal typen in een numbox (zoals Max/Pd): {"uid", "text"}; Enter zet de waarde, Esc annuleert
        self.msg = ""
        self.events = []          # ("structure",) of ("param", uid); de GUI leest ze met pop_events()
        self.delays = set()       # links die een sample vertraging hebben (de GUI zet dit na elke compilatie)
        self.delay_wires = {}     # id(graph) -> zulke draden per (sub)graph, ook in subpatches (idem)
        self.clipboard_json = ""
        self.clipboard = None     # blijft bewaard bij laden van een andere patch
        self._paste_n = 0
        self._routes = (None, {})  # (sleutel van de indeling, {draad: punten}): alle routes van de zichtbare graph
        self._route_cache = {}    # (graph, draad) -> (p, q, boxes in het zoekgebied, gebied, punten)
        self._shapes = (None, {})  # (de routes waar ze bij horen, {draad: punten om te tekenen})
        self.sub_folder = None     # de subpatchers-map van het project (None: geen project, geen bestanden)
        self._rect_memo = {}      # (graph, uid) -> (sleutel, rechthoek)
        self._renamed = []        # paden van subpatches die in de lopende bewerking een andere naam kregen

    @property
    def sel_link(self):
        """De geselecteerde draad als er precies een is (anders None)."""
        return next(iter(self.sel_links)) if len(self.sel_links) == 1 else None

    @sel_link.setter
    def sel_link(self, link):
        self.sel_links = {link} if link is not None else set()

    @property
    def graph(self):
        """De graph die je nu ziet: het hoofdpatch of een subpatch daarin."""
        g = self.root
        for u in self.path:
            g = g.nodes[u]["sub"]
        return g

    @graph.setter
    def graph(self, g):
        self.root, self.path = g, []

    def fid(self, uid):
        """Het nummer van een box van de zichtbare graph in de platte (gecompileerde) graph."""
        from compiler import FLAT_BASE
        base = None
        g = self.root
        for u in self.path:
            base = u if base is None else (base + 1) * FLAT_BASE + u
            g = g.nodes[u]["sub"]
        return uid if base is None else (base + 1) * FLAT_BASE + uid

    def enter(self, uid):
        """Opent een subpatch."""
        n = self.graph.nodes.get(uid)
        if n is None or TYPES[n["type"]]["kind"] not in ("sub", "loop"):
            return False
        self.path.append(uid)
        self.sel, self.sel_links, self.edit, self.drag, self.msg = set(), set(), None, None, ""
        return True

    def param_names(self):
        """Alle parameternamen in de patch: parameterboxen ([fb 0.5]) en waarden van subpatch-boxen ([echo time_ms=6])."""
        out = set()

        def walk(g):
            for n in g.nodes.values():
                if TYPES[n["type"]]["kind"] == "param" and n["args"]:
                    out.add(n["args"][0])
                out.update((n.get("params") or {}).keys())
                if n.get("sub") is not None:
                    walk(n["sub"])
        walk(self.root)
        return out

    def names(self, text="", free=False):
        """Namen die hier als getal mogen: loopvariabelen, parameters en samplerate/blocksize. In een subpatch (of in de code
        van [naam code], free) mag elke andere naam in `text` die geen node is ook: een parameter die de subpatch-box geeft
        (ontbreekt de waarde, dan meldt de compiler dat)."""
        lv = self.loop_vars()
        known = self.param_names() | set(SYSTEM_CONSTS)
        g = self.root
        for u in self.path:
            free = free or TYPES[g.nodes[u]["type"]]["kind"] == "sub"
            g = g.nodes[u]["sub"]
        if free and text:
            body = re.sub(r'"[^"]*"', "", text)                         # tekst tussen aanhalingstekens telt niet
            assigned = set(re.findall(r"(?<![\w.])([A-Za-z_]\w*)\s*=(?!=)", body))
            for w in re.findall(r"(?<![\w.])([A-Za-z_]\w*)(?![\w.(])", body):
                if w not in assigned and LOOKUP.get(w.lower()) is None and w not in FREE_NOT:
                    known.add(w)
        return lv + sorted(known - set(lv))

    def text_of(self, uid):
        n = self.graph.nodes[uid]
        t = box_text(TYPES[n["type"]], n["args"])
        if n.get("params"):                                # [echo time_ms=6 fb=0.5]
            t += "".join(f" {k}={fmt_arg(v)}" for k, v in n["params"].items())
        return t

    def loop_vars(self):
        """De loopvariabelen van de loop-boxen waar het geopende subpatch in zit."""
        out, g = [], self.root
        for u in self.path:
            n = g.nodes[u]
            if TYPES[n["type"]]["kind"] == "loop":
                out += [a for a in n["args"][:1] if isinstance(a, str)]
            g = n["sub"]
        return out

    def leave(self):
        if not self.path:
            return False
        left = self.path.pop()
        self.sel, self.sel_links, self.edit, self.drag, self.msg = {left}, set(), None, None, ""
        return True

    def breadcrumb(self):
        names, g = ["hoofdpatch"], self.root
        for u in self.path:
            n = g.nodes[u]
            names.append(box_text(TYPES[n["type"]], n["args"]))
            g = n["sub"]
        return " > ".join(names)

    def set_graph(self, graph):
        self.graph = graph
        self.sel, self.sel_links, self.edit, self.drag, self.msg = set(), set(), None, None, ""
        self.undo_stack, self.redo_stack, self._pre = [], [], None
        msgs = share_subpatches(graph)                     # oude patch: zelfde naam met een andere inhoud -> eigen naam
        if msgs:
            self.msg = msgs[-1]

    # ---- ongedaan maken ---------------------------------------------------------------------
    UNDO_MAX = 100

    def _key(self, d):
        def strip(d):
            d = dict(d)
            d["nodes"] = [{k: (strip(v) if k == "sub" else v) for k, v in n.items() if k != "val"} for n in d["nodes"]]   # een schuifstand telt niet als bewerking
            return d
        return json.dumps(strip(d), sort_keys=True)

    def _begin(self):
        if self._pre is None:
            self._pre = self.root.to_dict()

    def _end(self):
        pre, self._pre = self._pre, None
        renamed, self._renamed = self._renamed, []
        if pre is not None and self._key(pre) != self._key(self.root.to_dict()):
            self._share(renamed)
            self.undo_stack.append(pre)
            del self.undo_stack[:-self.UNDO_MAX]
            self.redo_stack.clear()

    def _share(self, renamed):
        """Subpatches met dezelfde naam zijn een definitie: wat in het geopende subpatch (en de subpatches eromheen)
        veranderde, gaat naar alle andere met die naam (in dezelfde ongedaan-maakstap)."""
        edited = [tuple(self.path[:k]) for k in range(len(self.path), 0, -1)]
        if not edited and not renamed and not any(n.get("sub") is not None for n in self.root.nodes.values()):
            return
        before = self._key(self.root.to_dict())
        try:
            msgs = share_subpatches(self.root, edited, renamed)
        except (KeyError, IndexError):
            return
        if msgs:
            self.msg = msgs[-1]
        if self._key(self.root.to_dict()) != before:
            self.events.append(("structure",))

    def _restore(self, data):
        def keep_vals(old, new):                           # schuifstanden blijven zoals ze nu zijn (ook in subpatches)
            for u, n in old.nodes.items():
                m = new.nodes.get(u)
                if m is None:
                    continue
                if n.get("val") is not None:
                    m["val"] = n["val"]
                if n.get("sub") is not None and m.get("sub") is not None:
                    keep_vals(n["sub"], m["sub"])
        g = Graph.from_dict(data)
        keep_vals(self.root, g)
        root = self.root
        keep = root._next_uid
        root.nodes, root.links, root.outlets = g.nodes, g.links, g.outlets
        root.fixed_delays = g.fixed_delays
        root.block_delays = g.block_delays
        root._next_uid = max(keep, g._next_uid)
        while self.path:                                   # de subpatch waar je in zat bestaat misschien niet meer
            try:
                self.graph
                break
            except KeyError:
                self.path.pop()
        g = self.graph
        self.sel = {u for u in self.sel if u in g.nodes}
        self.sel_links = {l for l in self.sel_links if l in set(g.links)}
        self.edit, self.drag = None, None
        self.events.append(("structure",))

    def undo(self):
        if not self.undo_stack:
            self.msg = "niets om ongedaan te maken"
            return False
        self.redo_stack.append(self.root.to_dict())
        self._restore(self.undo_stack.pop())
        self.msg = "ongedaan gemaakt"
        return True

    def redo(self):
        if not self.redo_stack:
            self.msg = "niets om opnieuw te doen"
            return False
        self.undo_stack.append(self.root.to_dict())
        self._restore(self.redo_stack.pop())
        self.msg = "opnieuw gedaan"
        return True

    def pop_events(self):
        ev, self.events = self.events, []
        return ev

    # ---- geometrie ----------------------------------------------------------

    def n_inputs(self, uid):
        n = self.graph.nodes[uid]
        return n_inputs_of(n, TYPES[n["type"]])        # (de grenzen van een slider zijn alleen argumenten; mc.combine heeft er n)

    def pins(self, uid):
        """De ingangen met een pin (zonder getal in de box), van links naar rechts; de nummers zijn die van alle ingangen."""
        n = self.graph.nodes[uid]
        return visible_inputs(n, TYPES[n["type"]])

    def n_outlets(self, uid):
        n = self.graph.nodes[uid]
        return n_outlets_of(n, TYPES[n["type"]])

    def kind_of(self, uid):
        return TYPES[self.graph.nodes[uid]["type"]]

    def is_slider(self, uid):
        return self.kind_of(uid).get("widget") == "slider"

    def widget(self, uid):
        """'slider', 'knob', 'toggle', 'trigger', 'numbox', 'meter' of None (een gewone box)."""
        return self.kind_of(uid).get("widget")

    # ---- in-/uitgangen en MIDI-koppeling (voor de kleuren en het label naast een midi-box) -------------------
    def io_kind(self, uid):
        """'audio' (adc/dac/...), 'learned' (midi-box die via MIDI-learn aan een bericht gekoppeld is), 'midi' of None."""
        name = self.kind_of(uid)["name"]
        if name in AUDIO_IO:
            return "audio"
        if name.startswith("midi."):
            return "learned" if self.is_learned(uid) else "midi"
        if self.widget(uid) in LEARN_WIDGETS and self.is_learned(uid):
            return "learned"
        return None

    def _input_value(self, uid, slot):
        """Waarde van ingang `slot` uit het argument of de standaardwaarde; None als er een draad aan hangt."""
        if any(l[1] == uid and l[2] == slot for l in self.graph.links):
            return None
        n, spec = self.graph.nodes[uid], self.kind_of(uid)
        slots = arg_slots(spec)
        k = slots.index(slot) if slot in slots else None
        nums = [a for a in n["args"] if not isinstance(a, str)]
        return nums[k] if k is not None and k < len(nums) else spec["inputs"][slot]["default"]

    def midi_binding(self, uid):
        """(soort, kanaal 0..15 of None, nummer of None) van een midi-box: aan welk MIDI-bericht hij gekoppeld is (None bij een draad)."""
        spec = self.kind_of(uid)
        kind = MIDI_BIND.get(spec["name"])
        if kind is None or kind == "raw":
            return (kind, None, None)
        names = [i["name"] for i in spec["inputs"]]
        ch = self._input_value(uid, names.index("ch"))
        num = self._input_value(uid, names.index("cc" if kind == "cc" else "num")) if kind in ("cc", "nrpn") else None
        return (kind, None if ch is None else int(ch), None if num is None else int(num))

    def midi_label(self, uid):
        """Leesbaar label voor naast een midi-box, bijv. '<- CC 74, kanaal 1' (MIDI-kanalen 1..16; het argument is 0..15)."""
        if self.widget(uid) in LEARN_WIDGETS:
            return self.widget_midi_label(uid)
        kind, ch, num = self.midi_binding(uid)
        if kind is None:
            return ""
        if kind == "raw":
            return "<- alle MIDI (ruw)"
        chs = "kanaal via draad" if ch is None else f"kanaal {ch + 1}"
        what = {"cc": f"CC {'?' if num is None else num}", "nrpn": f"NRPN {'?' if num is None else num}",
                "note": "noten", "bend": "pitch bend"}[kind]
        if kind in ("cc", "nrpn") and num is None:
            what = f"{kind.upper()} via draad"
        arrow = "->" if self.kind_of(uid)["name"] in MIDI_OUT else "<-"
        return f"{arrow} {what}, {chs}"

    def learn_tag(self, uid):
        """Kort label in een geleerde bedieningsbox: kanaal en nummer, bijv. 'CC74 k3', 'N60 k1' (noot), 'PB k2'
        (pitch bend), 'AT k1' (aftertouch), 'PC k1' (program change); k = MIDI-kanaal 1..16. Leeg zonder koppeling."""
        n = self.graph.nodes[uid]
        if self.widget(uid) not in LEARN_WIDGETS or midi_bind(n, self.kind_of(uid)) is None:
            return ""
        lr = n["learn"]
        num = int(lr.get("num", 0))
        what = {"cc": f"CC{num}", "nrpn": f"NRPN{num}", "note": f"N{num}", "bend": "PB", "at": "AT", "pat": f"AT N{num}",
                "prog": "PC"}[lr["kind"]]
        return f"{what} k{int(lr.get('ch', 0)) + 1}"

    def tag_rect(self, uid):
        """(inhoud, strook) van een geleerde bedieningsbox: de rechthoek waarin de bediening getekend wordt en de strook met het
        label (None zonder label). Een numbox heeft het label rechts in dezelfde regel."""
        x, y, w, h = self.rect(uid)
        tag = self.learn_tag(uid)
        if not tag:
            return (x, y, w, h), None
        if self.widget(uid) == "numbox":
            tw = len(tag) * TAG_CHAR_W + 6
            return (x, y, w - tw, h), (x + w - tw, y, tw, h)
        return (x, y, w, h - TAG_H), (x, y + h - TAG_H, w, TAG_H)

    def widget_midi_label(self, uid):
        """Label van een bedieningsbox met MIDI-learn, bijv. '<- CC 74, kanaal 1'; leeg zonder koppeling."""
        n = self.graph.nodes[uid]
        if midi_bind(n, self.kind_of(uid)) is None:
            return ""
        lr = n["learn"]
        num = int(lr.get("num", 0))
        note = "noot" if self.widget(uid) in ("toggle", "trigger") else "velocity noot"
        what = {"cc": f"CC {num}", "nrpn": f"NRPN {num}", "note": f"{note} {num}", "bend": "pitch bend",
                "at": "aftertouch", "pat": f"aftertouch noot {num}", "prog": "program change"}[lr["kind"]]
        return f"<- {what}, kanaal {int(lr.get('ch', 0)) + 1}"

    def is_learned(self, uid):
        """True als de box via MIDI-learn gekoppeld is en de argumenten nog bij dat bericht horen."""
        lr = self.graph.nodes[uid].get("learn")
        if not lr:
            return False
        if self.widget(uid) in LEARN_WIDGETS:          # bedieningsbox: de koppeling staat los van de argumenten
            return midi_bind(self.graph.nodes[uid], self.kind_of(uid)) is not None
        kind, ch, num = self.midi_binding(uid)
        return ch is not None and ch == lr.get("ch") and (kind not in ("cc", "nrpn") or num == lr.get("num"))

    def has_outlet(self, uid):
        return self.n_outlets(uid) > 0

    def resizable_h(self, uid):
        """De bedieningsboxen (behalve numbox) en de getalbox zijn los van breedte in hoogte te schalen."""
        return self.widget(uid) in WIDGET_SIZE or bool(self.kind_of(uid).get("viewer"))

    def min_size(self, uid):
        tag = self.learn_tag(uid)
        tw = len(tag) * TAG_CHAR_W + 6 if tag else 0
        if self.widget(uid) in WIDGET_SIZE:
            mw, mh = WIDGET_SIZE[self.widget(uid)][1]
            return (max(mw, tw), mh + (TAG_H if tag else 0))
        w = box_width(self.text_of(uid), max(len(self.pins(uid)), self.n_outlets(uid)))
        if self.widget(uid) == "numbox":
            return (max(NUM_W, w) + tw, BOX_H)
        return (max(NUM_W, w) if self.kind_of(uid).get("viewer") else w, box_height(self.text_of(uid)))

    def rect(self, uid):
        """(x, y, breedte, hoogte) van een box. Onthouden zolang type, argumenten, plek en maat gelijk blijven."""
        n = self.graph.nodes[uid]
        if n.get("sub") is not None:                       # een patcher: zijn in- en uitgangen hangen van het subpatch af
            return self._rect(uid)
        try:
            key = (n["type"], tuple(n["args"]), n["pos"], n.get("w"), n.get("h"), self.learn_tag(uid))
            hash(key)
        except TypeError:
            return self._rect(uid)
        hit = self._rect_memo.get((id(self.graph), uid))
        if hit and hit[0] == key:
            return hit[1]
        r = self._rect(uid)
        self._rect_memo[(id(self.graph), uid)] = (key, r)
        return r

    def _rect(self, uid):
        n = self.graph.nodes[uid]
        x, y = n["pos"]
        mw, mh = self.min_size(uid)
        if self.widget(uid) in WIDGET_SIZE:
            dw, dh = WIDGET_SIZE[self.widget(uid)][0]
            if self.learn_tag(uid):
                dh += TAG_H                                   # strook met kanaal en nummer onderin
            return (x, y, max(mw, n.get("w") or dw), max(mh, n.get("h") or dh))
        return (x, y, max(mw, n.get("w") or 0), max(mh, n.get("h") or 0) if self.resizable_h(uid) else mh)

    def extent(self):
        """Rechteronderhoek van alle boxes (voor de grootte van het tekengebied)."""
        xs = [r[0] + r[2] for r in map(self.rect, self.graph.nodes)]
        ys = [r[1] + r[3] for r in map(self.rect, self.graph.nodes)]
        return (max(xs, default=0.0), max(ys, default=0.0))

    def slider_track(self, uid):
        """(x, boven, onder) van de schuifbaan van een slider."""
        x, y, w, h = self.tag_rect(uid)[0]
        return (x + w / 2, y + SLIDER_HEAD + 10, y + h - 10)

    def slider_value(self, uid):
        from compiler import const_value
        n = self.graph.nodes[uid]
        return const_value(n, TYPES[n["type"]])

    def slider_limits(self, uid):
        from compiler import slider_limits
        n = self.graph.nodes[uid]
        return slider_limits(n, TYPES[n["type"]])

    def widget_value(self, uid):
        """De stand van een slider, knob, toggle of numbox (binnen zijn grenzen)."""
        return self.slider_value(uid)

    def widget_limits(self, uid):
        """(min, max) van een slider, knob of numbox; None bij een numbox zonder grenzen."""
        from compiler import widget_limits
        n = self.graph.nodes[uid]
        return widget_limits(n, TYPES[n["type"]])

    def set_value(self, uid, v):
        """Nieuwe stand van een bedieningsbox: alleen die cel gaat naar de MCU."""
        if self.graph.nodes[uid].get("val") != v:
            self.graph.nodes[uid]["val"] = v
            self.events.append(("param", uid))

    def drag_value(self, d, py, shift):
        """knob/numbox: verticaal slepen verandert de stand (omhoog = meer); Shift maakt het tien keer zo fijn.
        Een wissel van Shift tijdens het slepen begint opnieuw vanaf de huidige stand, zodat de waarde niet springt."""
        if shift != d.get("fine"):
            d["fine"], d["y0"], d["v0"] = shift, py, self.widget_value(d["uid"])
        lims = self.widget_limits(d["uid"])
        fine = 0.1 if shift else 1.0
        if lims is None or not math.isfinite(lims[1] - lims[0]):
            v = d["v0"] + (d["y0"] - py) * NUMBOX_STEP * fine
            if lims is not None:
                v = max(lims[0], v)
        else:
            lo, hi = lims
            v = d["v0"] + (d["y0"] - py) * (hi - lo) / VALUE_DRAG_PX * fine
            v = max(min(lo, hi), min(max(lo, hi), v))
        self.set_value(d["uid"], v)

    # ---- een getal typen in een numbox (zoals Max/Pd) --------------------------------------
    def type_numbox(self, ch) -> bool:
        """Een cijfer, '.' of '-' bij precies een geselecteerde numbox: begint met typen of typt verder. False als het niet
        voor een numbox is (dan doet de toets wat hij anders doet)."""
        if self.typing is None:
            if self.edit is not None or self.drag or len(self.sel) != 1 or self.sel_links:
                return False
            uid = next(iter(self.sel))
            if uid not in self.graph.nodes or self.widget(uid) != "numbox":
                return False
            self.typing = {"uid": uid, "text": ""}
        t = self.typing["text"]
        if (ch == "-" and t) or (ch == "." and "." in t) or len(t) >= 16:
            return True                                  # '-' alleen vooraan, een punt, niet eindeloos
        self.typing["text"] = t + ch
        return True

    def type_numbox_back(self):
        if self.typing is not None:
            self.typing["text"] = self.typing["text"][:-1]

    def type_numbox_done(self, apply=True):
        """Enter (apply): het getypte getal wordt de stand, begrensd op de grenzen van de box; Esc: annuleren."""
        t, self.typing = self.typing, None
        if not apply or t is None or t["uid"] not in self.graph.nodes or self.sel != {t["uid"]}:
            return                                       # (ook als je intussen iets anders koos of een subpatch in ging)
        try:
            v = float(t["text"])
        except ValueError:
            return                                       # leeg, '-' of '.': niets
        if not math.isfinite(v):
            return
        lims = self.widget_limits(t["uid"])
        if lims is not None:
            lo, hi = min(lims), max(lims)
            v = max(lo, min(hi, v))
        self.set_value(t["uid"], v)                      # zoals slepen: een stand telt niet als bewerking (geen undo-stap)

    def click_widget(self, uid):
        """Een klik (zonder slepen) op een toggle zet hem om; op een trigger geeft hij een puls."""
        w = self.widget(uid)
        if w == "toggle":
            self.set_value(uid, 0.0 if self.widget_value(uid) else 1.0)
        elif w == "trigger":
            n = self.graph.nodes[uid]
            n["hits"] = next(_HITS)                 # niet bewaard: elke klik een nieuwe stand van de teller
            n["flash"] = time.time()                # de editor laat de knop even oplichten
            self.events.append(("param", uid))

    def set_slider_from_y(self, uid, py):
        _, top, bot = self.slider_track(uid)
        lo, hi = self.slider_limits(uid)
        t = 1.0 - max(0.0, min(1.0, (py - top) / (bot - top)))
        v = lo + (hi - lo) * t
        if self.graph.nodes[uid].get("val") != v:
            self.graph.nodes[uid]["val"] = v
            self.events.append(("param", uid))

    def inlet_x(self, uid, slot):
        x, _, w, _ = self.rect(uid)
        pins = self.pins(uid)
        n = len(pins)
        k = pins.index(slot) if slot in pins else sum(1 for p in pins if p < slot)
        return x if n <= 1 else x + (w - IO_W) * min(k, n - 1) / (n - 1)

    def inlet_anchor(self, uid, slot):
        """Waar een draad op een ingang aankomt: het midden van het rondje boven de box."""
        return (self.inlet_x(uid, slot) + IO_W / 2, self.rect(uid)[1] - IO_GAP_Y - IO_R)

    def outlet_x(self, uid, j=0):
        x, _, w, _ = self.rect(uid)
        n = self.n_outlets(uid)
        return x if n <= 1 else x + (w - IO_W) * j / (n - 1)

    def outlet_anchor(self, uid, j=0):
        """Waar een draad uit een uitgang vertrekt: het midden van het rondje onder de box."""
        _, y, _, h = self.rect(uid)
        return (self.outlet_x(uid, j) + IO_W / 2, y + h + IO_GAP_Y + IO_R)

    def link_points(self, link):
        """Hoekpunten van een draad: met rechte hoeken om de boxes heen (zie routes())."""
        pts = self.routes().get(link)
        if pts is None:
            s, d, slot = link
            pts = [self.outlet_anchor(s, self.graph.outlet_of(link)), self.inlet_anchor(d, slot)]
        return pts

    def routes(self, moving=None):
        """{draad: punten} voor alle draden van de zichtbare graph. Boxes die je nu versleept (of `moving`) tellen niet als
        obstakel: zo kun je een box met Shift in een draad zetten. Een draad wordt alleen opnieuw berekend als zijn
        uiteinden of de boxes in zijn zoekgebied veranderen; daarna worden draden die over hetzelfde stuk lopen naast
        elkaar gelegd (router.nudge)."""
        g = self.graph
        rects = {u: self.rect(u) for u in g.nodes}
        d = self.drag
        if moving is None:
            moving = frozenset(d["orig"]) if d and d.get("kind") == "move" else frozenset()
        moving = frozenset(moving)
        links = tuple((l, g.outlet_of(l)) for l in g.links)
        key = (id(g), tuple(sorted(rects.items())), moving, links)
        if self._routes[0] == key:
            return self._routes[1]
        obs = [r for u, r in sorted(rects.items()) if u not in moving]
        # de rondjes van de draden en hun rechte stukjes: een andere draad loopt daar niet vlak langs (dat leek een
        # dubbele draad); de draden van hetzelfde rondje zelf hebben er geen last van (zie router.pin_rects)
        obs += sorted({r for (s_, d_, slot), outlet in links if s_ not in moving and d_ not in moving
                       for r in router.pin_rects(self.outlet_anchor(s_, outlet), self.inlet_anchor(d_, slot))})
        out, cache = {}, {}
        for link, outlet in links:
            s_, d_, slot = link
            p, q = self.outlet_anchor(s_, outlet), self.inlet_anchor(d_, slot)
            ck = (id(g), link)
            hit = self._route_cache.get(ck)
            if hit and hit[0] == p and hit[1] == q and hit[2] == router.in_region(hit[3], obs):
                pts = hit[4]
                cache[ck] = hit
            else:
                pts, box = router.route_region(p, q, obs)
                cache[ck] = (p, q, router.in_region(box, obs), box, pts)
            out[link] = pts
        out = router.nudge(out, {l: (l[0], o) for l, o in links}, list(rects.values()))   # draden niet over elkaar
        self._route_cache = {**{k: v for k, v in self._route_cache.items() if k[0] != id(g)}, **cache}
        self._routes = (key, out)
        return out

    def wire_shapes(self):
        """{draad: punten om te tekenen}: routes() met afgeronde bochten en boogjes over kruisende draden."""
        routes = self.routes()
        if self._shapes[0] is routes:
            return self._shapes[1]
        g = self.graph
        hops = wire_hops(routes, {l: (l[0], g.outlet_of(l)) for l in routes})
        out = {l: wire_shape(pts, hops.get(l)) for l, pts in routes.items()}
        self._shapes = (routes, out)
        return out

    # ---- hit-testing ----------------------------------------------------------
    def hit(self, px, py):
        """-> ('outlet'|'inlet'|'box', uid, slot) | ('link', (s, d, slot), 0) | None"""
        under = None                                                 # de boxen onder de muis (pas uitgerekend als nodig)
        for uid in sorted(self.graph.nodes, reverse=True):          # nieuwste box ligt bovenop
            x, y, w, h = self.rect(uid)
            if not (y <= py <= y + h):                               # een rondje buiten de box: een box die je echt aanwijst gaat voor
                if under is None:
                    under = [u for u in self.graph.nodes if (lambda r: r[0] <= px <= r[0] + r[2] and r[1] <= py <= r[1] + r[3])(self.rect(u))]
                if under:
                    continue
            if self.has_outlet(uid) and y + h - 6 <= py <= y + h + IO_PAD_Y:
                near = [(abs(px - (self.outlet_x(uid, j) + IO_W / 2)), j) for j in range(self.n_outlets(uid))
                        if self.outlet_x(uid, j) - IO_PAD_X <= px <= self.outlet_x(uid, j) + IO_W + IO_PAD_X]
                if near:
                    return ("outlet", uid, min(near)[1])
            if y - IO_PAD_Y <= py <= y + 6:
                near = [(abs(px - (self.inlet_x(uid, s) + IO_W / 2)), s) for s in self.pins(uid)
                        if self.inlet_x(uid, s) - IO_PAD_X <= px <= self.inlet_x(uid, s) + IO_W + IO_PAD_X]
                if near:
                    return ("inlet", uid, min(near)[1])
            if x <= px <= x + w and y <= py <= y + h:
                right = px >= x + w - RESIZE_ZONE
                bottom = self.resizable_h(uid) and py >= y + h - RESIZE_ZONE
                if right or bottom:
                    return ("resize", uid, ("w" if right else "") + ("h" if bottom else ""))
                if self.is_slider(uid) and py > y + SLIDER_HEAD:
                    return ("slider", uid, 0)
                if self.widget(uid) == "knob" and py > y + KNOB_HEAD:
                    return ("value", uid, 0)
                if self.widget(uid) == "numbox" and px > x + NUMBOX_TRI:
                    return ("value", uid, 0)
                return ("box", uid, 0)
        for link, pts in self.routes().items():
            if any(_seg_dist(px, py, *p, *q) <= HIT for p, q in zip(pts, pts[1:])):
                return ("link", link, 0)
        return None

    # ---- muis -------------------------------------------------------------------
    def mouse_down(self, px, py, shift=False, double=False, alt=False, ctrl=False):
        if self.edit is not None:
            return                      # de GUI rondt eerst het bewerken af
        self.typing = None              # een klik annuleert het typen in een numbox
        self.msg = ""
        self._begin()
        old_links = set(self.sel_links)
        self.sel_links = set()
        grab = self._grab_end(old_links, px, py)
        if grab:                                    # een geselecteerde draad bij zijn uiteinde pakken: herverbinden
            self.drag = grab
            return
        h = self.hit(px, py)
        if h is None:
            if not shift:
                self.sel.clear()
            elif old_links:
                self.sel_links = old_links           # Shift: de selectie uitbreiden
            self.drag = {"kind": "rubber", "start": (px, py), "cur": (px, py), "base": set(self.sel), "base_links": set(self.sel_links)}
            return
        kind, a, slot = h
        if kind == "link":
            self.sel = set()
            self.sel_links = ({a} | old_links) if shift else {a}
        elif kind == "outlet":
            self.drag = {"kind": "link", "src": a, "outlet": slot, "cur": (px, py)}
        elif kind == "inlet":           # ook van een ingang naar een uitgang slepen maakt een draad
            self.sel = {a}
            cur = [l for l in self.graph.links if l[1] == a and l[2] == slot]
            if alt and cur:             # Alt: de bestaande draad van deze ingang pakken en elders aansluiten
                self.drag = self._start_rewire([cur[0]], "inlet", (px, py))
            else:
                self.drag = {"kind": "link", "dst": a, "slot": slot, "cur": (px, py)}
        elif kind == "resize":          # rand van een box: breder (of bij schuif/getalbox ook hoger) maken
            self.sel = {a}
            x, y, w, h = self.rect(a)
            self.drag = {"kind": "resize", "uid": a, "mode": slot, "start": (px, py), "w0": w, "h0": h}
        elif kind == "slider":          # schuifbaan: de waarde volgt de muis
            self.sel = {a}
            self.drag = {"kind": "slider", "uid": a}
            self.set_slider_from_y(a, py)
        elif kind == "value" and not double:   # knob/numbox: verticaal slepen verandert de stand
            self.sel = {a}
            self.drag = {"kind": "value", "uid": a, "fine": shift, "y0": py, "v0": self.widget_value(a)}
        else:                           # box of inlet-zone: selecteren en verslepen, dubbelklik = bewerken
            if ctrl and not shift and TYPES[self.graph.nodes[a]["type"]]["kind"] in ("sub", "loop"):
                self.enter(a)                            # Ctrl+klik op een patcher opent hem ook
                return
            if double:
                self.begin_edit(a)                       # bij een patcher: de naam bewerken (openen doet Ctrl+klik)
                return
            toggle = None
            if shift:
                if a in self.sel:
                    toggle = a          # Shift+klik haalt hem pas uit de selectie als je niet gesleept hebt
                else:
                    self.sel = self.sel | {a}
            elif a not in self.sel:
                self.sel = {a}
            # Alt+slepen kopieert de selectie (of alleen deze box), maar pas als je echt sleept: zie mouse_move
            self.drag = {"kind": "move", "start": (px, py), "toggle": toggle, "click": a if not shift and not alt else None,
                         "orig": {u: tuple(self.graph.nodes[u]["pos"]) for u in self.sel}, "alt": alt}

    def _start_rewire(self, links, end, cur):
        """Haalt de draden los aan het ene uiteinde ('inlet' = de ingangskant komt los) en laat ze aan de muis hangen;
        de eerste draad is die je pakte. Loslaten op een ingang/uitgang sluit ze daar aan, loslaten op niets zet ze terug."""
        origs = []
        for link in links:
            src, dst, slot = link
            origs.append((src, dst, slot, self.graph.outlet_of(link), link in self.graph.fixed_delays,
                          link in self.graph.block_delays))
            self.graph.disconnect(*link)
        o = origs[0]
        if end == "inlet":
            return {"kind": "link", "src": o[0], "outlet": o[3], "cur": cur, "rewire": origs,
                    "ends": [("out", r[0], r[3]) for r in origs]}
        return {"kind": "link", "dst": o[1], "slot": o[2], "cur": cur, "rewire": origs,
                "ends": [("in", r[1], r[2]) for r in origs]}

    def wire_handles(self):
        """De handvatten van de geselecteerde draden: [(punt, draad, 'inlet'|'outlet')]. Pak er een met de muis om die
        kant van alle geselecteerde draden ergens anders aan te sluiten."""
        out = []
        for link in sorted(self.sel_links):
            if link in self.graph.links and link[0] != link[1]:
                out.append((self.outlet_anchor(link[0], self.graph.outlet_of(link)), link, "outlet"))
                out.append((self.inlet_anchor(link[1], link[2]), link, "inlet"))
        return out

    def _grab_end(self, links, px, py):
        """Klik op een handvat van een geselecteerde draad: die kant van alle geselecteerde draden komt los."""
        self.sel_links = set(links)
        hs = [(math.hypot(px - p[0], py - p[1]), link, end) for p, link, end in self.wire_handles()]
        self.sel_links = set()
        if not hs:
            return None
        dist, link, end = min(hs)
        if dist > GRAB:
            return None
        group = [link] + sorted(l for l in links if l != link and l in self.graph.links and l[0] != l[1])
        self.sel = set()
        return self._start_rewire(group, "inlet" if end == "inlet" else "outlet", (px, py))

    def _copy_while_dragging(self, d):
        """Alt+slepen (Alt voor of tijdens het slepen ingedrukt): de originelen gaan terug naar hun plek en een kopie hangt
        aan de muis. Past de kopie niet meer, dan stopt het slepen en blijft alles staan."""
        uids = {u for u in d["orig"] if u in self.graph.nodes}
        d["copied"] = True                        # ook als het niet lukt: niet elke muisbeweging opnieuw proberen
        if not uids:
            return
        if len(self.graph.nodes) + len(uids) > MAX_NODES:
            for u in uids:
                self.graph.nodes[u]["pos"] = d["orig"][u]
            self.msg = f"niet gekopieerd: maximaal {MAX_NODES} nodes"
            self.drag = None
            return
        for u in uids:
            self.graph.nodes[u]["pos"] = d["orig"][u]
        self.sel = set(self._instantiate(self._snapshot(uids), 0, 0))
        d["orig"] = {u: tuple(self.graph.nodes[u]["pos"]) for u in self.sel}
        d["click"] = d["toggle"] = None
        self.events.append(("structure",))

    def mouse_move(self, px, py, shift=False, alt=False):
        d = self.drag
        if not d:
            return
        if d["kind"] == "resize":
            n, (mw, mh) = self.graph.nodes[d["uid"]], self.min_size(d["uid"])
            if "touching" not in d:
                d["touching"] = self.overlapping({d["uid"]})        # raakte hij al iets (oude patch)? dan niet tegenhouden
            prev = (n.get("w"), n.get("h"))
            if "w" in d["mode"]:
                n["w"] = max(mw, d["w0"] + px - d["start"][0])
            if "h" in d["mode"]:
                n["h"] = max(mh, d["h0"] + py - d["start"][1])
            if not d["touching"] and self.overlapping({d["uid"]}):
                n["w"], n["h"] = prev                               # schalen stopt tegen een andere box
                if n["w"] is None:
                    n.pop("w")
                if n["h"] is None:
                    n.pop("h")
            return
        if shift:
            d["shift_seen"] = True      # Shift tijdens het slepen telt ook als je hem bij het loslaten net niet meer vasthoudt
        if d["kind"] == "slider":
            self.set_slider_from_y(d["uid"], py)
        elif d["kind"] == "value":
            self.drag_value(d, py, shift)
        elif d["kind"] == "move":
            dx, dy = px - d["start"][0], py - d["start"][1]
            if (alt or d.get("alt")) and (dx or dy) and not d.get("copied") and not d.get("detached"):
                self._copy_while_dragging(d)
                if self.drag is None:
                    return
            if dx or dy:
                d["moved"] = True
                dx, dy, d["guides"] = self._snap_move(d["orig"], dx, dy)
            for u, (ox, oy) in d["orig"].items():
                if u in self.graph.nodes:
                    self.graph.nodes[u]["pos"] = (max(0.0, ox + dx), max(0.0, oy + dy))
            if (shift or d.get("shift_seen")) and d.get("moved") and not d.get("detached"):
                d["detached"] = True              # Shift: de box(en) laten meteen los, de draad loopt direct door
                d["bridged"] = self.bridge_out(set(d["orig"]))
                self.events.append(("structure",))
        elif d["kind"] == "link":
            d["cur"] = (px, py)
        elif d["kind"] == "rubber":
            d["cur"] = (px, py)
            lx, hx = sorted((d["start"][0], px))
            ly, hy = sorted((d["start"][1], py))
            hit = set()
            for uid in self.graph.nodes:
                x, y, w, h = self.rect(uid)
                if x <= hx and x + w >= lx and y <= hy and y + h >= ly:
                    hit.add(uid)
            self.sel = d["base"] | hit
            box = (lx, ly, hx - lx, hy - ly)           # ook draden die door de rechthoek lopen worden geselecteerd
            self.sel_links = d["base_links"] | {l for l, pts in self.routes().items() if self._crosses(l, box, pts)}

    def _pins(self, u, at=None):
        """In- en uitgangen van box u als [(x, y, 'in'|'out', nummer)], met de box op `at` (x, y) als dat gegeven is."""
        x, y, w, h = self.rect(u)
        ax, ay = at if at is not None else (x, y)
        out = [(ax + self.inlet_x(u, k) - x + IO_W / 2, ay, "in", k) for k in self.pins(u)]
        out += [(ax + self.outlet_x(u, j) - x + IO_W / 2, ay + h, "out", j) for j in range(self.n_outlets(u))]
        return out

    def _snap_move(self, orig, dx, dy):
        """Slepen van een groep: schuift (dx, dy) zo dat in- en uitgangen uitlijnen. Eerst een draad tussen de groep en
        een andere box (binnen SNAP_PIN): dan loopt hij recht omlaag; anders randen, middens en in-/uitgangen van
        omringende boxes (binnen SNAP_D). Geeft (dx, dy, geleiders); een geleider is ('v', x, van, tot) of ('h', y, van, tot)."""
        mine = [(ox, oy) + self.rect(u)[2:] for u, (ox, oy) in orig.items() if u in self.graph.nodes]
        others = [self.rect(u) for u in self.graph.nodes if u not in orig]
        if not mine or not others:
            return dx, dy, []
        my_pins = {u: self._pins(u, (ox + dx, oy + dy)) for u, (ox, oy) in orig.items() if u in self.graph.nodes}
        other_pins = [p for u in self.graph.nodes if u not in orig for p in self._pins(u)]
        pairs = []                                            # (x van mij, x van de andere kant, y mij, y ander)
        for link in self.graph.links:
            s_, d_, slot = link
            if s_ in my_pins and d_ not in orig and d_ in self.graph.nodes:
                mp = next(p for p in my_pins[s_] if p[2] == "out" and p[3] == self.graph.outlet_of(link))
                op = self.inlet_anchor(d_, slot)
            elif d_ in my_pins and s_ not in orig and s_ in self.graph.nodes:
                mp = next((p for p in my_pins[d_] if p[2] == "in" and p[3] == slot), None)
                op = self.outlet_anchor(s_, self.graph.outlet_of(link))
                if mp is None:
                    continue
            else:
                continue
            pairs.append((mp[0], op[0], mp[1], op[1]))
        pin_sx = min((o - m for m, o, _, _ in pairs if abs(o - m) <= SNAP_PIN), key=abs, default=None)
        gx0, gy0 = min(m[0] for m in mine) + dx, min(m[1] for m in mine) + dy
        gx1, gy1 = max(m[0] + m[2] for m in mine) + dx, max(m[1] + m[3] for m in mine) + dy

        def best(vals, cands):
            b = None
            for v in vals:
                for c in cands:
                    if abs(c - v) <= SNAP_D and (b is None or abs(c - v) < abs(b)):
                        b = c - v
            return b or 0.0 if b is not None else None
        if pin_sx is not None:
            sx = pin_sx
        else:
            ex = best((gx0, (gx0 + gx1) / 2, gx1), [c for r in others for c in (r[0], r[0] + r[2] / 2, r[0] + r[2])])
            px_ = best([p[0] for ps in my_pins.values() for p in ps], [p[0] for p in other_pins])   # pin op pin
            sx = min((v for v in (ex, px_) if v is not None), key=abs, default=None)
        sy = best((gy0, (gy0 + gy1) / 2, gy1), [c for r in others for c in (r[1], r[1] + r[3] / 2, r[1] + r[3])])
        if sx is not None: dx += sx; gx0 += sx; gx1 += sx
        if sy is not None: dy += sy; gy0 += sy; gy1 += sy
        guides = []
        for orient, mine_v, get in (("v", (gx0, (gx0 + gx1) / 2, gx1), lambda r: ((r[0], r[0] + r[2] / 2, r[0] + r[2]), r[1], r[1] + r[3])),
                                    ("h", (gy0, (gy0 + gy1) / 2, gy1), lambda r: ((r[1], r[1] + r[3] / 2, r[1] + r[3]), r[0], r[0] + r[2]))):
            if (sx if orient == "v" else sy) is None:
                continue
            for v in mine_v:
                hits = [r for r in others if any(abs(c - v) < 0.5 for c in get(r)[0])]
                if hits:
                    a = min([get(r)[1] for r in hits] + [gy0 if orient == "v" else gx0])
                    b = max([get(r)[2] for r in hits] + [gy1 if orient == "v" else gx1])
                    guides.append((orient, v, a, b))
        if sx is not None:                                    # in- en uitgangen die nu precies boven elkaar liggen
            for ps in my_pins.values():
                for mx_, my_, _, _ in ps:
                    for ox_, oy_, _, _ in other_pins:
                        if abs(ox_ - (mx_ + sx)) < 0.5:
                            guides.append(("v", ox_, min(oy_, my_ + (sy or 0)), max(oy_, my_ + (sy or 0))))
        return dx, dy, guides

    @property
    def guides(self):
        d = self.drag
        return list(d.get("guides", [])) if d and d["kind"] == "move" else []

    def snap_outlet(self, px, py):
        """Dichtstbijzijnde uitgang binnen SNAP pixels: (uid, uitgangsnummer) of None."""
        best = None
        for uid in self.graph.nodes:
            for j in range(self.n_outlets(uid)):
                ax, ay = self.outlet_anchor(uid, j)
                dist = math.hypot(px - ax, py - ay)
                if dist <= SNAP and (best is None or dist < best[0]):
                    best = (dist, uid, j)
        return best[1:] if best else None

    def snap_inlet(self, px, py):
        """Dichtstbijzijnde ingang binnen SNAP pixels: (uid, slot) of None."""
        best = None
        for uid in self.graph.nodes:
            for s in self.pins(uid):
                ax, ay = self.inlet_anchor(uid, s)
                dist = math.hypot(px - ax, py - ay)
                if dist <= SNAP and (best is None or dist < best[0]):
                    best = (dist, uid, s)
        return best[1:] if best else None

    def mouse_up(self, px, py, shift=False):
        try:
            self._mouse_up(px, py, shift)
        finally:
            self._end()

    def _mouse_up(self, px, py, shift=False):
        d, self.drag = self.drag, None
        try:
            if d and d.get("rewire"):
                self._finish_rewire(d, px, py)
            else:
                self._finish_drag(d, px, py, shift)
        finally:
            rw = d.get("rewire") if d else None
            if rw:
                placed = d.get("placed", set())
                for k, (s0, d0, slot0, out0, delayed, blk) in enumerate(rw):
                    if k in placed or any(l[1] == d0 and l[2] == slot0 for l in self.graph.links):
                        continue                                # aangesloten, of zijn oude ingang is al bezet
                    self.graph.connect(s0, d0, slot0, out0)     # niet opnieuw aangesloten: de draad terugzetten
                    if delayed:
                        self.graph.fixed_delays.add((s0, d0, slot0))
                    if blk:
                        self.graph.block_delays.add((s0, d0, slot0))
                if placed:
                    self.events.append(("structure",))
                    new = d.get("new", set())
                    self.sel_links = {l for l in new if l in self.graph.links}

    def _finish_rewire(self, d, px, py):
        """Loslaten tijdens herverbinden: de losse kant van elke draad gaat naar de plek onder de muis. Een uitgang krijgt
        alle draden; bij ingangen krijgt elke draad zijn eigen ingang, van links naar rechts vanaf de aangewezen ingang
        (op volgorde van hun bron). Wat niet past gaat terug."""
        rw, placed, new = d["rewire"], set(), set()
        if "dst" in d:                                            # de uitgangskant is los: een nieuwe bron
            snap = self.snap_outlet(px, py)
            if snap is None:
                h = self.hit(px, py)
                if h and h[0] in ("outlet", "box") and self.has_outlet(h[1]):
                    snap = (h[1], h[2] if h[0] == "outlet" else min(
                        range(self.n_outlets(h[1])), key=lambda j: abs(px - (self.outlet_x(h[1], j) + IO_W / 2))))
            if snap:
                src, out = snap
                for k, r in enumerate(rw):
                    self.graph.connect(src, r[1], r[2], out)
                    placed.add(k)
                    new.add((src, r[1], r[2]))
        else:                                                     # de ingangskant is los: een nieuw doel
            snap = self.snap_inlet(px, py)
            if snap:
                dst, slot0 = snap
            else:
                h = self.hit(px, py)
                if not (h and h[0] in ("inlet", "box")):
                    return
                dst = h[1]
                pins = self.pins(dst)
                if not pins:
                    self.msg = f"'{self.text_of(dst)}' heeft geen ingang"
                    return
                slot0 = h[2] if h[0] == "inlet" else min(pins, key=lambda s: abs(px - (self.inlet_x(dst, s) + IO_W / 2)))
            pins = self.pins(dst)
            after = [p for p in pins if p >= slot0]              # de draden gaan naar de pinnen vanaf slot0
            order = sorted(range(len(rw)), key=lambda k: (self.outlet_anchor(rw[k][0], rw[k][3])[0], k))
            for i, k in enumerate(order):
                if i >= len(after):
                    self.msg = f"'{self.text_of(dst)}' heeft maar {len(pins)} ingang(en): {len(rw) - i} draad/draden terug"
                    break
                r = rw[k]
                self.graph.connect(r[0], dst, after[i], r[3])
                placed.add(k)
                new.add((r[0], dst, after[i]))
        d["placed"], d["new"] = placed, new

    def _finish_drag(self, d, px, py, shift=False):
        if d and d["kind"] == "link" and "dst" in d:
            snap = self.snap_outlet(px, py)
            if snap is None:
                h = self.hit(px, py)
                if h and h[0] in ("outlet", "box") and self.has_outlet(h[1]):
                    snap = (h[1], h[2] if h[0] == "outlet" else min(
                        range(self.n_outlets(h[1])), key=lambda j: abs(px - (self.outlet_x(h[1], j) + IO_W / 2))))
            if snap:
                src, out = snap
                if (src, d["dst"], d["slot"]) not in self.graph.links or self.graph.outlet_of((src, d["dst"], d["slot"])) != out:
                    self.graph.connect(src, d["dst"], d["slot"], out)
                    self.events.append(("structure",))
        elif d and d["kind"] == "link":
            snap = self.snap_inlet(px, py)
            if snap:
                self._connect(d["src"], snap[0], ("inlet", snap[0], snap[1]), px, d.get("outlet", 0))
            else:
                h = self.hit(px, py)
                if h and h[0] in ("inlet", "box"):
                    self._connect(d["src"], h[1], h, px, d.get("outlet", 0))
        elif d and d["kind"] == "slider":
            self.set_slider_from_y(d["uid"], py)
        elif d and d["kind"] == "move" and not d.get("moved") and d.get("click") is not None \
                and self.widget(d["click"]) in ("toggle", "trigger") and d["click"] in self.graph.nodes:
            self.click_widget(d["click"])             # klikken zonder slepen bedient de toggle of trigger
        elif d and d["kind"] == "move" and not d.get("moved") and d.get("toggle") is not None:
            self.sel ^= {d["toggle"]}
        elif d and d["kind"] == "move" and (shift or d.get("shift_seen")) and d.get("moved"):
            uids = set(d["orig"])
            n = d.get("bridged", 0)
            if not d.get("detached"):                       # Shift pas bij het loslaten ingedrukt: nu alsnog uit de draad halen
                before = list(self.graph.links)
                n = self.bridge_out(uids)
                if self.graph.links != before:
                    self.events.append(("structure",))
            placed = self.insert_into_links(uids)           # en zo nodig in een andere draad plaatsen
            if n and not placed:
                self.msg = f"{n} draad/draden doorverbonden"
        if d and d["kind"] == "move" and d.get("moved"):
            self.settle(set(d["orig"]))                     # niet op een andere box: naar de dichtstbijzijnde vrije plek

    def _connect(self, src, dst, hit, px, outlet=0):
        pins = self.pins(dst)
        if not pins:
            self.msg = f"'{self.text_of(dst)}' heeft geen ingang"
            return
        slot = hit[2] if hit[0] == "inlet" else min(
            pins, key=lambda s: abs(px - (self.inlet_x(dst, s) + IO_W / 2)))
        if (src, dst, slot) not in self.graph.links or self.graph.outlet_of((src, dst, slot)) != outlet:
            self.graph.connect(src, dst, slot, outlet)  # lussen en zelfverbindingen zijn feedback en mogen
            self.events.append(("structure",))

    # ---- een box in een bestaande draad plaatsen ------------------------------------------
    def _crosses(self, link, rect, pts=None):
        """Loopt de draad door de rechthoek (x, y, w, h)?"""
        pts = self.link_points(link) if pts is None else pts
        return any(_seg_in_rect(p, q, rect) for p, q in zip(pts, pts[1:]))

    def insert_preview(self, uids):
        """{uid: draad} voor boxes die nu over een draad liggen en erin geplaatst zouden worden (draden van of naar de
        verplaatste groep zelf doen niet mee, en een draad krijgt maximaal een box)."""
        pairs = []
        for u in uids:
            if not self.pins(u):
                continue
            x, y, w, h = self.rect(u)
            for l, pts in self.routes(moving=uids).items():          # de route zoals tijdens het slepen (zonder de groep)
                if l[0] in uids or l[1] in uids or not self._crosses(l, (x, y, w, h), pts):
                    continue
                mx, my = _midpoint(pts)
                pairs.append((math.hypot(mx - (x + w / 2), my - (y + h / 2)), u, l))
        out, used = {}, set()
        for _, u, l in sorted(pairs, key=lambda t: (t[0], t[1])):   # de box die het dichtst bij het midden van de draad ligt wint
            if u not in out and l not in used:
                out[u] = l
                used.add(l)
        return out

    def _insert(self, u, link):
        s, d, slot = link
        linked = {l[2] for l in self.graph.links if l[1] == u}
        free = [i for i in self.pins(u) if i not in linked]
        out = self.graph.outlet_of(link)
        self.graph.disconnect(*link)
        self.graph.connect(s, u, free[0] if free else 0, out)
        self.graph.connect(u, d, slot)

    def insert_into_links(self, uids):
        todo = self.insert_preview(uids)
        for u, link in todo.items():
            self._insert(u, link)
        if todo:
            self.msg = f"{len(todo)} box(en) in een draad geplaatst"
            self.events.append(("structure",))
        return len(todo)

    # ---- verwijderen ------------------------------------------------------------
    def bridge_out(self, group):
        """Haalt `group` uit de keten: alle draden tussen de groep en de rest vervallen, en elke draad die de groep
        verliet (n -> T) wordt vervangen door een draad van de bron die de groep voedde (S -> T), met behoud van het
        ingangsnummer van T. Per groep-uitgang wordt teruggelopen via de laagste aangesloten ingang. Draden binnen
        de groep blijven. Geeft het aantal nieuwe doorverbindingen."""
        group = set(group)
        links = list(self.graph.links)
        by_dst = {}
        for s_, d_, slot in sorted(links, key=lambda l: l[2]):
            by_dst.setdefault(d_, []).append((s_, d_, slot))

        def source_of(n):
            seen, out = set(), 0
            while n in group and n not in seen:
                seen.add(n)
                ins = [l for l in by_dst.get(n, []) if l[0] != n]
                if not ins:
                    return None
                out = self.graph.outlet_of(ins[0])
                n = ins[0][0]
            return None if n in group else (n, out)

        bridges = []
        for s_, d_, slot in links:
            if s_ in group and d_ not in group:
                src = source_of(s_)
                if src is not None:
                    bridges.append((src[0], d_, slot, src[1]))
        for l in links:
            if (l[0] in group) != (l[1] in group):
                self.graph.disconnect(*l)
        for b in bridges:
            self.graph.connect(*b)
        return len(bridges)

    @_action
    def toggle_block_delay(self, links=None):
        """Blokvertraging aan/uit op de geselecteerde draden (of `links`): allemaal aan, of uit als ze al allemaal aan staan."""
        g = self.graph
        links = [l for l in (self.sel_links if links is None else links) if l in set(g.links)]
        if not links:
            self.msg = "selecteer een draad voor blokvertraging (B)"
            return
        on = not all(l in g.block_delays for l in links)
        msgs = [g.toggle_block_delay(l) for l in links if (l in g.block_delays) != on]
        bad = [m for m in msgs if not m.startswith("blokvertraging")]
        self.msg = bad[0] if bad else msgs[0] if len(msgs) == 1 else f"blokvertraging {'aan' if on else 'uit'} op {len(msgs)} draden"
        if len(bad) < len(msgs):
            self.events.append(("structure",))

    @_action
    def delete_selection(self):
        changed = False
        if self.sel_links:
            for l in list(self.sel_links):
                self.graph.disconnect(*l)
            self.sel_links, changed = set(), True
        if self.sel:
            self.bridge_out(self.sel)          # de draad loopt door waar de box zat
        for u in list(self.sel):
            self.graph.remove_node(u)
            changed = True
        self.sel.clear()
        if changed:
            self.events.append(("structure",))

    # ---- kopieren en plakken ------------------------------------------------------
    def _snapshot(self, uids):
        """Boxes plus de draden TUSSEN die boxes; draden naar boxes buiten de selectie vallen af."""
        order = sorted(uids)
        idx = {u: i for i, u in enumerate(order)}
        nodes = []
        for u in order:
            n = self.graph.nodes[u]
            nodes.append((TYPES[n["type"]]["name"], list(n["args"]), tuple(n["pos"])))
        links = [(idx[s], idx[d], slot, self.graph.outlet_of((s, d, slot))) for s, d, slot in self.graph.links if s in idx and d in idx]
        vals = {idx[u]: self.graph.nodes[u]["val"] for u in order if self.graph.nodes[u].get("val") is not None}
        sizes = {idx[u]: {k: self.graph.nodes[u][k] for k in ("w", "h") if self.graph.nodes[u].get(k) is not None} for u in order}
        subs = {idx[u]: self.graph.nodes[u]["sub"].to_dict() for u in order if self.graph.nodes[u].get("sub") is not None}
        learns = {idx[u]: dict(self.graph.nodes[u]["learn"]) for u in order if self.graph.nodes[u].get("learn")}
        return {"nodes": nodes, "links": links, "vals": vals, "sizes": {i: v for i, v in sizes.items() if v}, "subs": subs,
                "learns": learns}

    def _instantiate(self, snap, dx, dy):
        """Maakt nieuwe boxes uit een snapshot, verschoven met (dx, dy) maar nooit onder 0."""
        dx = max(dx, -min(p[0] for _, _, p in snap["nodes"]))
        dy = max(dy, -min(p[1] for _, _, p in snap["nodes"]))
        new = [self.graph.add_node(name, args, (x + dx, y + dy)) for name, args, (x, y) in snap["nodes"]]
        for i, j, slot, out in snap["links"]:
            self.graph.connect(new[i], new[j], slot, out)
        for i, v in snap.get("vals", {}).items():
            self.graph.nodes[new[i]]["val"] = v
        for i, sz in snap.get("sizes", {}).items():
            self.graph.nodes[new[i]].update(sz)
        for i, sd in snap.get("subs", {}).items():
            self.graph.nodes[new[i]]["sub"] = Graph.from_dict(sd)
        for i, lr in snap.get("learns", {}).items():
            self.graph.nodes[new[i]]["learn"] = dict(lr)
        return new

    def copy_selection(self):
        if not self.sel:
            self.msg = "niets geselecteerd om te kopieren"
            return False
        self.clipboard = self._snapshot(self.sel)
        self.clipboard_json = snapshot_to_json(self.clipboard)       # de GUI zet dit ook op het systeemklembord (tussen editors)
        self._paste_n = 0
        self.msg = f"{len(self.sel)} box(en) gekopieerd"
        return True

    def paste_json(self, text, pos=None):
        """Plakt JSON van het systeemklembord (uit een andere editor, of de inhoud van een patchbestand).
        False als de tekst geen NodeGUI-selectie of patch is."""
        snap = snapshot_from_json(text)
        if snap is None:
            return False
        saved = self.clipboard
        self.clipboard = snap
        try:
            return self.paste(pos)
        finally:
            if not self.sel:
                self.clipboard = saved

    @_action
    def paste(self, pos=None):
        """Plakt het klembord. Met pos komt de linkerbovenhoek van de groep daar; zonder pos
        komt hij steeds iets verder naar rechts-onder van het origineel."""
        cb = self.clipboard
        if not cb:
            self.msg = "klembord is leeg"
            return False
        if len(self.graph.nodes) + len(cb["nodes"]) > MAX_NODES:
            self.msg = f"niet geplakt: maximaal {MAX_NODES} nodes"
            return False
        if pos is None:
            self._paste_n += 1
            dx = dy = 20 * self._paste_n
        else:
            dx = pos[0] - min(p[0] for _, _, p in cb["nodes"])
            dy = pos[1] - min(p[1] for _, _, p in cb["nodes"])
        self.sel, self.sel_links, self.msg = set(self._instantiate(cb, dx, dy)), set(), ""
        self.settle(self.sel)
        self.events.append(("structure",))
        return True

    # ---- subpatch maken -------------------------------------------------------------------------
    @_action
    def encapsulate(self):
        """Ctrl+E: de selectie wordt een patcher-box met een subpatch. Elke draad die de selectie in- of uitgaat wordt een
        inlet of outlet; de volgorde van links naar rechts komt overeen met de plaats van de boxes."""
        g, S = self.graph, set(self.sel)
        if not S:
            self.msg = "niets geselecteerd om samen te nemen"
            return False
        ins, outs = {}, {}
        for link in g.links:
            s_, d_, slot = link
            key = (s_, g.outlet_of(link))
            if d_ in S and s_ not in S:
                ins.setdefault(key, []).append((d_, slot))
            elif s_ in S and d_ not in S:
                outs.setdefault((s_, g.outlet_of(link)), []).append((d_, slot))
        minx = min(g.nodes[u]["pos"][0] for u in S)
        miny = min(g.nodes[u]["pos"][1] for u in S)
        maxy = max(self.rect(u)[1] + self.rect(u)[3] for u in S)
        sub, new = Graph(), {}
        for u in sorted(S):
            n = g.nodes[u]
            nu = sub.add_node(TYPES[n["type"]]["name"], list(n["args"]), (n["pos"][0] - minx + 20, n["pos"][1] - miny + 50))
            for k in ("val", "w", "h", "learn"):
                if n.get(k) is not None:
                    sub.nodes[nu][k] = n[k]
            if n.get("sub") is not None:
                sub.nodes[nu]["sub"] = Graph.from_dict(n["sub"].to_dict())
            new[u] = nu
        for link in g.links:
            s_, d_, slot = link
            if s_ in S and d_ in S:
                sub.connect(new[s_], new[d_], slot, g.outlet_of(link))
                if link in g.fixed_delays:
                    sub.fixed_delays.add((new[s_], new[d_], slot))
                if link in g.block_delays:
                    sub.block_delays.add((new[s_], new[d_], slot))

        order_in = sorted(ins, key=lambda k: (min(sub.nodes[new[u]]["pos"][0] for u, _ in ins[k]), k))
        last = -1e9
        for rank, key in enumerate(order_in):
            x = max(min(sub.nodes[new[u]]["pos"][0] for u, _ in ins[key]), last + 14)
            last = x
            iu = sub.add_node("inlet", [float(rank)], (x, 10))
            for d_, slot in ins[key]:
                sub.connect(iu, new[d_], slot)
        order_out = sorted(outs, key=lambda k: (sub.nodes[new[k[0]]]["pos"][0], k))
        last = -1e9
        for rank, key in enumerate(order_out):
            x = max(sub.nodes[new[key[0]]]["pos"][0], last + 14)
            last = x
            ou = sub.add_node("outlet", [float(rank)], (x, maxy - miny + 90))
            sub.connect(new[key[0]], ou, 0, key[1])
        for u in S:
            g.remove_node(u)
        P = g.add_node("patcher", [self.unique_patcher_name()], (minx, miny))
        g.nodes[P]["sub"] = sub
        for rank, key in enumerate(order_in):
            g.connect(key[0], P, rank, key[1])
        for rank, key in enumerate(order_out):
            for d_, slot in outs[key]:
                g.connect(P, d_, slot, rank)
        self.sel, self.sel_links = {P}, set()
        self.settle({P})
        self.path.append(P)                                 # in- en uitgangen in het subpatch niet over elkaar
        try:
            self._untangle(set(sub.nodes), set())
        finally:
            self.path.pop()
        self.events.append(("structure",))
        self.msg = (f"{len(S)} box(en) samengenomen in '{g.nodes[P]['args'][0]}' (Ctrl+klik opent het subpatch, "
                    f"dubbelklik geeft het een andere naam)")
        return True

    @_action
    def explode(self, P=None):
        """Subpatch uitklappen: de boxes in patcher P komen terug als losse boxes op zijn plek (het omgekeerde van
        samennemen). Draden die via een inlet of outlet liepen worden rechtstreekse draden; een blokvertraging blijft
        alleen op draden binnen het subpatch (net als bij het compileren)."""
        g = self.graph
        if P is None:
            P = next(iter(self.sel)) if len(self.sel) == 1 else None
        n = g.nodes.get(P)
        if n is None or TYPES[n["type"]]["kind"] != "sub":
            self.msg = "selecteer een subpatch om uit te klappen"
            return False
        sub = n["sub"]
        port = lambda u: TYPES[sub.nodes[u]["type"]]["kind"] == "port"          # noqa: E731
        real = sorted(u for u in sub.nodes if not port(u))
        if len(g.nodes) - 1 + len(real) > MAX_NODES:
            self.msg = f"niet uitgeklapt: maximaal {MAX_NODES} nodes"
            return False
        ins, outs = ports_of(sub, "inlet"), ports_of(sub, "outlet")
        outer_in = {l[2]: (l[0], g.outlet_of(l)) for l in g.links if l[1] == P}          # ingang k -> (bron, uitgang)
        outer_out = [(g.outlet_of(l), l[1], l[2]) for l in g.links if l[0] == P]         # (uitgang k, doel, ingang)
        px, py = n["pos"]
        mx = min((sub.nodes[u]["pos"][0] for u in real), default=0)
        my = min((sub.nodes[u]["pos"][1] for u in real), default=0)
        new = {}
        for u in real:
            m = sub.nodes[u]
            x, y = m["pos"]
            vals = n.get("params") or {}                     # de waarden van de box: invullen in wat eruit komt
            nu = g.add_node(TYPES[m["type"]]["name"], [subst_expr(a, vals) for a in m["args"]], (px + x - mx, py + y - my))
            for k in ("val", "w", "h", "learn"):
                if m.get(k) is not None:
                    g.nodes[nu][k] = m[k]
            if m.get("sub") is not None and TYPES[m["type"]]["kind"] == "sub" and (vals or m.get("params")):
                own = {k: subst_expr(v, vals) for k, v in (m.get("params") or {}).items()}
                g.nodes[nu]["params"] = {**{k: v for k, v in vals.items() if k not in own}, **own}   # geërfd en eigen
            if m.get("sub") is not None:
                g.nodes[nu]["sub"] = Graph.from_dict(m["sub"].to_dict())
            new[u] = nu

        def source(s, out):
            """De bron buiten het subpatch voor een draad die in het subpatch bij box s (uitgang out) begint; None = geen."""
            if s in new:
                return new[s], out
            if s in ins:
                return outer_in.get(ins.index(s))
            return None
        todo = []                                            # (bron, uitgang, doel, ingang, vertraging uit het subpatch)
        for l in sub.links:
            s_, d_, slot = l
            if d_ in new:
                src = source(s_, sub.outlet_of(l))
                if src:
                    todo.append((src[0], src[1], new[d_], slot, l if s_ in new else None))
        for k, d_, slot in outer_out:
            if k < len(outs):
                l = next((l for l in sub.links if l[1] == outs[k] and l[2] == 0), None)
                src = source(l[0], sub.outlet_of(l)) if l else None
                if src:
                    todo.append((src[0], src[1], d_, slot, None))
        fixed, block = set(sub.fixed_delays), set(sub.block_delays)
        g.remove_node(P)
        for s_, out, d_, slot, inner in todo:
            g.connect(s_, d_, slot, out)
            if inner in fixed:
                g.fixed_delays.add((s_, d_, slot))
            if inner in block:
                g.block_delays.add((s_, d_, slot))
        self.sel, self.sel_links = set(new.values()), set()
        if self.sel:
            self.settle(self.sel)
        self.events.append(("structure",))
        self.msg = f"subpatch '{' '.join(a for a in n['args'] if isinstance(a, str))}' uitgeklapt: {len(new)} box(en)"
        return True

    def menu_items(self, px, py):
        """Rechtsklik op (px, py): selecteert wat eronder ligt (een box die nog niet geselecteerd is wordt de enige
        selectie) en geeft de keuzes van het menu als [(actie, tekst)]; [] = geen menu (lege plek of een draad)."""
        h = self.hit(px, py)
        if h is None or h[0] == "link":
            return []
        uid = h[1]
        if uid not in self.sel:
            self.sel, self.sel_links = {uid}, set()
        enc, dele = ("encapsulate", "Encapsulate (Ctrl+E)"), ("delete", "Delete (Delete)")
        if len(self.sel) > 1:                                       # een groep: ook uitlijnen en (vanaf drie) verdelen
            n = sum(1 for u in self.sel if u in self.graph.nodes)
            return [enc, dele] + [("align:" + mode, f"{label} ({key})") for mode, label, key in ALIGN_MENU
                                  if n >= (3 if mode.startswith("verdeel") else 2)]
        if TYPES[self.graph.nodes[uid]["type"]]["kind"] == "sub":
            st = self.sub_status(uid)
            files = [("sub_reload", "Reload from File"), ("sub_tofile", "Save to File (Overwrite)")] \
                if st in subfiles.OUT_OF_SYNC or st == "lokaal" else []
            return [("explode", "Explode Subpatch"), ("enter", "Open Subpatch (Ctrl+Click)"),
                    ("rename", "Rename (Enter, F2)")] + files + [dele]
        if TYPES[self.graph.nodes[uid]["type"]]["kind"] == "loop":
            return [("enter", "Open Loop (Ctrl+Click)"), ("rename", "Edit Header (Enter, F2)"), dele]
        return [enc, ("rename", "Rename (Enter, F2)"), dele]

    def menu_do(self, what):
        """Voert een keuze uit menu_items uit op de selectie."""
        if what == "encapsulate":
            return self.encapsulate()
        if what == "delete":
            self.delete_selection()
            return True
        if what == "explode":
            return self.explode()
        if what.startswith("align:"):
            return self.align(what[len("align:"):])
        if what == "enter":
            return len(self.sel) == 1 and self.enter(next(iter(self.sel)))
        if what == "rename":
            return self.edit_selected()
        if what in ("sub_reload", "sub_tofile") and len(self.sel) == 1:
            u = next(iter(self.sel))
            return self.reload_sub(u) if what == "sub_reload" else self.sub_to_file(u)
        return False

    def sub_label(self, uid):
        """De naam van een subpatch-box (voor de status van zijn bestand), anders None."""
        n = self.graph.nodes.get(uid)
        return sub_name(n) if n is not None and TYPES[n["type"]]["kind"] == "sub" else None

    def sub_status(self, uid):
        """Hoe subpatch-box uid zich verhoudt tot zijn bestand (zie subfiles.status), of None buiten een project."""
        n = self.graph.nodes.get(uid)
        if not self.sub_folder or n is None or TYPES[n["type"]]["kind"] != "sub":
            return None
        return subfiles.status(n, self.sub_folder)

    @_action
    def reload_sub(self, uid):
        """Alle boxen van deze subpatch krijgen de inhoud uit het bestand (Ctrl+Z zet terug)."""
        name = sub_name(self.graph.nodes[uid])
        if not self.sub_folder or not subfiles.load_one(self.root, self.sub_folder, name, copy_def):
            self.msg = f"geen bestand voor '{name}' in subpatchers"
            return False
        self.graph.prune_links()
        self.msg = f"'{name}' opnieuw geladen uit subpatchers"
        self.events.append(("structure",))
        return True

    def sub_to_file(self, uid):
        """Overschrijft het bestand van deze subpatch met de versie uit de patch."""
        name = sub_name(self.graph.nodes[uid])
        if not self.sub_folder or not subfiles.save_one(self.root, self.sub_folder, name):
            return False
        self.msg = f"'{name}' opgeslagen in subpatchers (bestand overschreven)"
        return True

    def patcher_names(self):
        """Alle namen van subpatches in de hele patch (ook geneste)."""
        out = set()

        def walk(g):
            for n in g.nodes.values():
                if TYPES[n["type"]]["kind"] == "sub":
                    out.update(a for a in n["args"] if isinstance(a, str))
                    walk(n["sub"])
        walk(self.root)
        return out

    def unique_patcher_name(self, stem="sub"):
        """Een naam voor een nieuw subpatch die nog niet bestaat: sub1, sub2, ..."""
        used, k = self.patcher_names(), 1
        while f"{stem}{k}" in used:
            k += 1
        return f"{stem}{k}"

    # ---- selecteren, schuiven, uitlijnen ---------------------------------------------------------
    def select_all(self):
        self.sel, self.sel_links = set(self.graph.nodes), set(self.graph.links)

    def bounds(self):
        """(links, boven, rechts, onder) van alle boxes, of None."""
        rs = [self.rect(u) for u in self.graph.nodes]
        if not rs:
            return None
        return (min(r[0] for r in rs), min(r[1] for r in rs), max(r[0] + r[2] for r in rs), max(r[1] + r[3] for r in rs))

    # ---- boxes overlappen nooit -------------------------------------------------------------
    def _move_by(self, uids, dx, dy):
        for u in uids:
            x, y = self.graph.nodes[u]["pos"]
            self.graph.nodes[u]["pos"] = (x + dx, y + dy)

    def overlapping(self, uids):
        """Raakt een van de boxes `uids` een box buiten de groep (binnen GAP)?"""
        mine = [self.rect(u) for u in uids if u in self.graph.nodes]
        others = [self.rect(u) for u in self.graph.nodes if u not in uids]
        return any(_overlap(a, b) for a in mine for b in others)

    def settle(self, uids):
        """Zet de groep `uids` (als geheel) op de dichtstbijzijnde plek waar hij geen andere box raakt, en haalt daarna
        boxes binnen de groep die elkaar raken uit elkaar. True als er iets verschoven is."""
        uids = {u for u in uids if u in self.graph.nodes}
        if not uids:
            return False
        off = free_offset([self.rect(u) for u in uids], [self.rect(u) for u in self.graph.nodes if u not in uids])
        moved = bool(off and off != (0, 0))
        if moved:
            self._move_by(uids, *off)
        if len(uids) == 1:
            return moved
        return self._untangle(uids, set(self.graph.nodes) - uids) or moved

    def _untangle(self, uids, fixed, gap=GAP):
        """Plaatst de boxes `uids` een voor een (van boven naar onder, links naar rechts) op de dichtstbijzijnde vrije
        plek naast `fixed` en de al geplaatste boxes; alleen boxes die dichter dan `gap` bij een andere liggen gaan
        (GAP ver) weg. True als er iets verschoven is."""
        placed = [self.rect(u) for u in fixed if u in self.graph.nodes]
        moved = False
        for u in sorted(uids, key=lambda u: (self.graph.nodes[u]["pos"][1], self.graph.nodes[u]["pos"][0], u)):
            r = self.rect(u)
            if any(_overlap(r, o, gap) for o in placed):
                off = free_offset([r], placed)
                if off:
                    self._move_by([u], *off)
                    r, moved = self.rect(u), True
            placed.append(r)
        return moved

    def _graph_paths(self):
        """Paden (lijst van patcher-uids) naar het hoofdpatch en alle subpatches."""
        out, todo = [], [[]]
        while todo:
            path = todo.pop()
            out.append(path)
            g = self.root
            for u in path:
                g = g.nodes[u]["sub"]
            todo.extend(path + [u] for u, n in sorted(g.nodes.items()) if n.get("sub") is not None)
        return out

    @_action
    def fix_overlaps(self):
        """Haalt overlappende boxes uit elkaar, in het hoofdpatch en alle subpatches (bij het laden; Ctrl+Z draait het
        terug). Het aantal verschoven boxes, of 0."""
        keep, n = self.path, 0
        try:
            for path in self._graph_paths():
                self.path = path
                before = {u: nd["pos"] for u, nd in self.graph.nodes.items()}
                self._untangle(set(self.graph.nodes), set(), gap=0)   # alleen boxes die echt overlappen
                n += sum(1 for u, nd in self.graph.nodes.items() if nd["pos"] != before[u])
        finally:
            self.path = keep
        if n:
            self.msg = f"{n} overlappende box(en) uit elkaar gezet (Ctrl+Z zet ze terug)"
        return n

    @_action
    def nudge(self, dx, dy):
        """De selectie een stukje verschuiven (pijltjestoetsen); niet als hij dan een andere box zou raken."""
        old = {u: self.graph.nodes[u]["pos"] for u in self.sel}
        for u in self.sel:
            x, y = self.graph.nodes[u]["pos"]
            self.graph.nodes[u]["pos"] = (max(0.0, x + dx), max(0.0, y + dy))
        if any(_overlap(self.rect(u), self.rect(v)) and not self._was_overlap(old, u, v)
               for u in self.sel for v in self.graph.nodes if v not in self.sel):
            for u, p in old.items():                                # zou een box gaan raken: niet verschuiven
                self.graph.nodes[u]["pos"] = p

    def _was_overlap(self, old, u, v):
        """Raakte box u (op zijn oude plek `old`) box v al voor het verschuiven? (dan mag hij weg schuiven)"""
        x, y, w, h = self.rect(u)
        ox, oy = old[u]
        return _overlap((ox, oy, w, h), self.rect(v))

    ALIGN_MODES = ("links", "rechts", "boven", "onder", "midden horizontaal", "midden verticaal",
                   "verdeel horizontaal", "verdeel verticaal")

    @_action
    def align(self, mode):
        """Uitlijnen (twee of meer boxes) of gelijkmatig verdelen (drie of meer) van de selectie."""
        us = [u for u in self.sel if u in self.graph.nodes]
        dist = mode.startswith("verdeel")
        if len(us) < (3 if dist else 2):
            self.msg = f"selecteer minstens {3 if dist else 2} boxes om te {'verdelen' if dist else 'uitlijnen'}"
            return False
        R = {u: self.rect(u) for u in us}

        def put(u, x=None, y=None):
            ox, oy = self.graph.nodes[u]["pos"]
            self.graph.nodes[u]["pos"] = (max(0.0, ox if x is None else x), max(0.0, oy if y is None else y))

        if mode == "links":
            m = min(R[u][0] for u in us); [put(u, x=m) for u in us]
        elif mode == "rechts":
            m = max(R[u][0] + R[u][2] for u in us); [put(u, x=m - R[u][2]) for u in us]
        elif mode == "boven":
            m = min(R[u][1] for u in us); [put(u, y=m) for u in us]
        elif mode == "onder":
            m = max(R[u][1] + R[u][3] for u in us); [put(u, y=m - R[u][3]) for u in us]
        elif mode == "midden horizontaal":                 # op een gemeenschappelijke verticale as
            m = (min(R[u][0] for u in us) + max(R[u][0] + R[u][2] for u in us)) / 2; [put(u, x=m - R[u][2] / 2) for u in us]
        elif mode == "midden verticaal":
            m = (min(R[u][1] for u in us) + max(R[u][1] + R[u][3] for u in us)) / 2; [put(u, y=m - R[u][3] / 2) for u in us]
        elif mode in ("verdeel horizontaal", "verdeel verticaal"):
            ax = 0 if mode == "verdeel horizontaal" else 1
            order = sorted(us, key=lambda u: (R[u][ax], u))
            size = lambda u: R[u][2 + ax]                  # noqa: E731
            lo, hi = R[order[0]][ax], R[order[-1]][ax] + size(order[-1])
            gap = (hi - lo - sum(size(u) for u in order)) / (len(order) - 1)
            pos = lo
            for u in order:
                put(u, x=pos) if ax == 0 else put(u, y=pos)
                pos += size(u) + gap
        else:
            return False
        self._untangle(set(us), set(self.graph.nodes) - set(us))   # uitgelijnde boxes die elkaar raken uit elkaar
        return True

    # ---- tekst bewerken -----------------------------------------------------------
    def new_box(self, x, y):
        if len(self.graph.nodes) >= MAX_NODES:
            self.msg = f"maximaal {MAX_NODES} nodes"
            return False
        link = self.sel_link if self.sel_link in self.graph.links else None
        if link:                                    # draad geselecteerd: de nieuwe box komt midden op die draad
            mx, my = _midpoint(self.link_points(link))
            x = mx - 10
            y = my - BOX_H / 2
        self.sel, self.sel_links, self.msg = set(), set(), ""
        self.edit = Edit(None, max(0.0, x), max(0.0, y), "", link)
        return True

    def edit_selected(self):
        """Enter of F2: de tekst van de enige geselecteerde box bewerken (bij een patcher de naam). True als dat lukt."""
        if self.edit is not None or self.drag or len(self.sel) != 1:
            return False
        uid = next(iter(self.sel))
        if uid not in self.graph.nodes:
            return False
        self.begin_edit(uid)
        return True

    def begin_edit(self, uid):
        x, y = self.graph.nodes[uid]["pos"]
        self.sel, self.msg = {uid}, ""
        self.edit = Edit(uid, x, y, self.text_of(uid))

    @_action
    def commit_edit(self, text):
        """Enter. True als het bewerken klaar is; False als de tekst ongeldig is (blijft open)."""
        ed = self.edit
        if ed is None:
            return True
        text = (text or "").strip()
        if not text:
            self.cancel_edit()
            return True
        try:
            named = self._sub_text(text, ed)
            spec, args = named[:2] if named else parse_box_text(text, self.names(text))
        except (BoxTextError, TextError) as e:
            self.msg = str(e.args[0]) if isinstance(e, TextError) else str(e)
            return False
        self.msg = ""
        before = self.graph.nodes.get(ed.uid) if ed.uid is not None else None
        old_param = before["args"][0] if before is not None and TYPES[before["type"]]["kind"] == "param" else None
        old_values = dict(before.get("params") or {}) if before is not None else {}
        old_sub = sub_name(before) if before is not None and TYPES[before["type"]]["kind"] == "sub" else None
        sub = expr_graph(args[0], self.names(args[0])) if spec["kind"] == "expr" else None   # de nodes van een expressiebox
        if named and named[2] is not None:
            sub = named[2]                                     # [naam code] of [naam]: de inhoud van de subpatch
        new_params = named[3] if named and len(named) > 3 else {}
        if ed.uid is None:
            uid = self.graph.add_node(spec["name"], args, (ed.x, ed.y))
            if sub is not None:
                if spec["kind"] == "sub":
                    copy_def(sub, self.graph.nodes[uid])       # [naam]: zelfde inhoud; [naam code]: de inhoud uit de code
                else:
                    self.graph.nodes[uid]["sub"] = sub
            self.sel = {uid}
            if ed.insert and ed.insert in self.graph.links:
                if spec["inputs"]:
                    self._insert(uid, ed.insert)
                else:
                    self.msg = f"'{spec['name']}' heeft geen ingang: niet in de draad geplaatst"
            self.events.append(("structure",))
        else:
            node = self.graph.nodes[ed.uid]
            if node.get("sub") is not None and spec["kind"] == "sub" and sub_name(node) != next(
                    (a for a in args if isinstance(a, str)), None):
                self._renamed.append(tuple(self.path) + (ed.uid,))    # andere naam: zie _share
            if spec["kind"] in ("sub", "loop") and node.get("sub") is None:
                node["sub"] = Graph()                           # een box wordt een loop-box of patcher: eerst leeg
            if sub is not None and spec["kind"] == "sub":       # een box wordt een (andere) subpatch
                node["type"], node["args"] = spec["id"], args
                copy_def(sub, node)
                node.pop("val", None)
                self.graph.prune_links()
                self.events.append(("structure",))
            elif sub is not None:
                changed = node["type"] != spec["id"] or node["args"] != args
                node["type"], node["args"], node["sub"] = spec["id"], args, sub
                node.pop("val", None)
                if changed:
                    self.graph.prune_links()                    # minder pinnen: die draden vervallen
                    self.events.append(("structure",))
            elif node["type"] == EXPR_ID:                       # expressiebox wordt een gewone box
                node.pop("sub", None)
                node["type"], node["args"] = spec["id"], args
                self.graph.prune_links()
                self.events.append(("structure",))
            elif node["type"] != spec["id"]:
                node["type"], node["args"] = spec["id"], args
                node.pop("val", None)
                # draden naar ingangen die niet meer bestaan vervallen
                self.graph.prune_links()
                self.events.append(("structure",))
            elif node["args"] != args:
                node["args"] = args
                if self.graph.prune_links():                    # minder ingangen/uitgangen (mc.combine, mc.split)
                    self.events.append(("structure",))
                elif mc_role(TYPES[node["type"]]) or spec["kind"] in ("loop", "param") or self.loop_vars() \
                        or any(is_expr(a) for a in args):
                    self.events.append(("structure",))          # kanaalaantal, nummers of een loop wijzigen het programma
                else:
                    self.events.append(("param", ed.uid))
        self.edit = None
        if spec["kind"] == "sub":                              # waarden van de subpatch-box ([echo time_ms=6])
            target = self.graph.nodes[uid if ed.uid is None else ed.uid]
            if (target.get("params") or {}) != new_params:
                if new_params:
                    target["params"] = new_params
                else:
                    target.pop("params", None)
                self.events.append(("structure",))
        if old_param is not None and spec["kind"] == "param" and args[0] != old_param:
            keep = {sub_name(m) for _p, _g, m in walk_patchers(self.root) if old_param in (m.get("params") or {})}
            n_ = rename_name(self.graph, old_param, args[0], keep)   # een parameter hernoemd: waar hij gebruikt wordt ook
            if n_:
                self.msg = f"'{old_param}' heet nu '{args[0]}' (ook op {n_} plek{'ken' if n_ > 1 else ''} waar hij gebruikt wordt)"
                self.events.append(("structure",))
        if spec["kind"] == "sub" and before is not None and old_values:
            gone, came = set(old_values) - set(new_params), set(new_params) - set(old_values)
            if len(gone) == 1 and len(came) == 1:             # een waarde van de subpatch-box hernoemd: ook in de subpatch
                o_, n_new = gone.pop(), came.pop()
                name, k_ = sub_name(self.graph.nodes[ed.uid]), 0
                for _p, _g, m in walk_patchers(self.root):
                    if sub_name(m) != name:
                        continue
                    k_ += rename_name(m["sub"], o_, n_new) if not any(
                        TYPES[x["type"]]["kind"] == "param" and x["args"][:1] == [o_] for x in m["sub"].nodes.values()) else 0
                    if m is self.graph.nodes[ed.uid]:
                        continue
                    if o_ in (m.get("params") or {}):           # de andere boxen van deze subpatch: zelfde nieuwe naam
                        m["params"] = {(n_new if k == o_ else k): v for k, v in m["params"].items()}
                    else:                                       # die gebruikten de parameter van buiten: blijft zo
                        m["params"] = {**(m.get("params") or {}), n_new: {"expr": o_}}
                self.msg = f"'{o_}' heet nu '{n_new}' in subpatch {name}"
                self.events.append(("structure",))
        if spec["kind"] == "sub" and (ed.uid is None or old_sub != args[0] or (named and named[2] is not None)):
            self._sync_mark(self.graph.nodes[uid if ed.uid is None else ed.uid])   # nieuw, hernoemd of andere inhoud
        if spec["kind"] == "port":
            number_ports(self.graph, deep=False)              # [in] zonder nummer: het eerste vrije
        self.settle({uid} if ed.uid is None else {ed.uid})   # een nieuwe of bredere box raakt geen andere box
        return True

    def _sync_mark(self, node):
        """Een (nieuwe of hernoemde) subpatch-box: dezelfde 'synced' als de andere boxen met die naam, of die van het bestand
        als de inhoud ermee gelijk is."""
        name = sub_name(node)
        other = next((m for _p, _g, m in walk_patchers(self.root) if m is not node and sub_name(m) == name
                      and TYPES[m["type"]]["kind"] == "sub"), None)
        if other is not None and other.get("synced"):
            node["synced"] = other["synced"]
            return
        node.pop("synced", None)
        fg = subfiles.read(self.sub_folder, name) if self.sub_folder else None
        if fg is not None and subfiles.content_hash(fg) == subfiles.content_hash(node["sub"]):
            node["synced"] = subfiles.content_hash(fg)

    def _sub_text(self, text, ed):
        """[naam] en [naam code] voor subpatches, of None (dan is het een gewone box). Geeft (spec, args, inhoud): inhoud is
        de graph van een bestaande subpatch met die naam, de inhoud uit de code, of None (alleen hernoemen). Gooit
        BoxTextError. Een bestaande nodenaam ([clip 0 1]) is altijd de node."""
        word = text.split()[0]
        rest = text[len(word):].strip()
        if word.isidentifier() and legacy_only(word) and (word in self.patcher_names() or self.sub_folder
                                                          and subfiles.read(self.sub_folder, word) is not None):
            pass                                              # oude nodenaam (metro), maar er is een subpatch metro: die wint
        elif not word.isidentifier() or LOOKUP.get(word.lower()) is not None or word.lower() in ("sub", "in", "out", "for", "loop") \
                or rest.startswith("=") and not rest.startswith("=="):
            return None                                       # een node, of code (x = ...): geen subpatch
        subs = {}
        for _p, _g, m in walk_patchers(self.root):
            subs.setdefault(sub_name(m), m)
        node = self.graph.nodes.get(ed.uid) if ed.uid is not None else None
        is_sub = node is not None and TYPES[node["type"]]["kind"] == "sub"
        pairs = self._param_pairs(rest)
        if pairs is not None:                                           # [echo time_ms=6 fb=0.5]
            if word not in subs and not is_sub:
                raise BoxTextError(f"'{word}' bestaat niet: maak eerst de subpatch (sub {word}, of {word} met code)")
            same = is_sub and sub_name(node) == word
            return LOOKUP["patcher"], [word], (None if same or word not in subs else subs[word]["sub"]), pairs
        value = self._param_value(rest)
        if value is not None:                                           # [fb 0.5]: een parameter
            if word in subs or self.sub_folder and subfiles.read(self.sub_folder, word) is not None:
                raise BoxTextError(f"'{word}' is al een subpatch: kies een andere naam voor de parameter")
            mine = node is not None and TYPES[node["type"]]["kind"] == "param" and node["args"][:1] == [word]
            if not mine and any(TYPES[n["type"]]["kind"] == "param" and n["args"][:1] == [word] for n in self.graph.nodes.values()):
                raise BoxTextError(f"parameter '{word}' bestaat hier al")
            return PARAM, [word, value], None
        if not rest and word not in subs and not is_sub and self.sub_folder:
            fg = subfiles.read(self.sub_folder, word)            # [naam] van een subpatch die als bestand in het project staat
            if fg is not None:
                return LOOKUP["patcher"], [word], fg
        if not rest:
            if is_sub and sub_name(node) == word:
                return LOOKUP["patcher"], list(node["args"]), None      # niets veranderd
            if word in subs:
                return LOOKUP["patcher"], [word], subs[word]["sub"]     # nog een box van die subpatch
            if is_sub:
                return LOOKUP["patcher"], [word], None                  # hernoemen
            try:
                parse_box_text(text, self.names(text))
            except BoxTextError as e:                                   # onbekende naam: de gewone melding (met suggestie)
                raise BoxTextError(f"{e}; een nieuwe subpatch: sub {word}")
            return None
        if word in subs:
            raise BoxTextError(f"'{word}' bestaat al: typ {word} voor nog een box van deze subpatch, of kies een andere naam")
        if self.sub_folder and subfiles.read(self.sub_folder, word) is not None:
            raise BoxTextError(f"'{word}' bestaat al als bestand in subpatchers: typ {word} om hem te gebruiken, of kies een andere naam")
        try:
            sp = box_from_text(rest, self.names(rest, True))[0] if ("(" in rest or "\n" in rest) else parse_box_text(rest, self.names(rest, True))[0]
        except (BoxTextError, TextError):
            sp = None
        return LOOKUP["patcher"], [word], code_subpatch(rest, self.names(rest, True))

    @staticmethod
    def _param_value(rest):
        """De waarde van [naam waarde] als het een parameter is (getallen, namen die geen node zijn, + - * / % en haakjes;
        samplerate en blocksize mogen), anders None."""
        t = re.sub(r"(?<=\d),(?=\d)", ".", rest.strip())                # decimale komma
        if not t or "\n" in t:
            return None
        try:
            tree = ast.parse(t, mode="eval")
        except SyntaxError:
            return None
        ok = (ast.Expression, ast.Constant, ast.Name, ast.Load, ast.BinOp, ast.UnaryOp, ast.Add, ast.Sub, ast.Mult, ast.Div,
              ast.Mod, ast.FloorDiv, ast.USub, ast.UAdd)
        for x in ast.walk(tree):
            if not isinstance(x, ok) or isinstance(x, ast.Constant) and not isinstance(x.value, (int, float)):
                return None
            if isinstance(x, ast.Name) and x.id not in SYSTEM_CONSTS and LOOKUP.get(x.id.lower()) is not None:
                return None                                             # een node: code, geen parameter
        try:
            return float(t)
        except ValueError:
            return {"expr": t.replace(" ", "")}

    def _param_pairs(self, rest):
        """{naam: waarde} voor 'time_ms=6 fb=0.5' (de waarden van een subpatch-box), anders None."""
        parts = re.split(r"([A-Za-z_]\w*)\s*=(?!=)", rest)
        if len(parts) < 3 or parts[0].strip():
            return None
        out = {}
        for k, v in zip(parts[1::2], parts[2::2]):
            val = self._param_value(v)
            if val is None or k in out:
                return None
            out[k] = val
        return out

    @_action
    def set_args(self, uid, args, learn=None):
        """Argumenten van een bestaande box vervangen (bijv. na MIDI-learn), met dezelfde gevolgen als een tekstwijziging.
        `learn` ({'kind', 'ch', 'num'}) markeert de box als gekoppeld via MIDI-learn (in dezelfde ongedaan-maakstap)."""
        node = self.graph.nodes[uid]
        args = list(args)
        if learn is not None:
            node["learn"] = dict(learn)
        if node["args"] == args:
            return
        node["args"] = args
        if self.graph.prune_links() or mc_role(TYPES[node["type"]]):
            self.events.append(("structure",))
        else:
            self.events.append(("param", uid))

    @_action
    def set_learn(self, uid, learn):
        """MIDI-learn van een bedieningsbox zetten ({'kind', 'ch', 'num'}) of loskoppelen (None)."""
        node = self.graph.nodes[uid]
        if node.get("learn") == learn:
            return
        if learn is None:
            node.pop("learn", None)
        else:
            node["learn"] = dict(learn)
        self.events.append(("structure",))
        self.settle({uid})                                     # de box wordt groter (kanaal en nummer erin): raakt niets

    @_action
    def clear_learn(self, uids):
        """De MIDI-learn van meerdere boxen loskoppelen, in een ongedaan-maakstap."""
        for u in uids:
            if self.graph.nodes[u].pop("learn", None) is not None:
                self.events.append(("structure",))

    def cancel_edit(self):
        self.edit = None

    def finish_edit(self, text):
        """Klik buiten de box: geldige tekst wordt toegepast, ongeldige tekst vervalt."""
        if self.edit is not None and not self.commit_edit(text):
            self.cancel_edit()
