"""Tekstmodus: de graph als C++-achtige tekst, en terug (zie SPEC.md, "tekstmodus"). Geen GUI-afhankelijkheden.

    osc1 = dsy.osc(440) * 0.5          een regel per naam of uitgang, zonder ; op het einde
    low, , band = dsy.svf(adc(0), 440)  meerdere uitgangen op volgorde (leeg = overslaan), of f = dsy.svf(...) en f.band
    dac(3) = low + band                 een uitgang als doel: dac(3) = x is dsy.dac(x, 3)
    fb = dsy.delay(adc(0) + fb * 0.6)   een naam die nog niet (opnieuw) is toegewezen: de vorige sample (feedback)
    y = blk(x)                          draad met blokvertraging

Een getal als argument wordt een argument in de box (geen ingang), een naam of expressie een draad. Open ingangen: svf(, , 0.5).
Elke toewijzing maakt een nieuwe versie van een naam; lezen geeft de laatste versie erboven, of (zonder versie erboven) de
laatste versie van de hele tekst, een sample eerder.

Boxes houden hun uid bij het omschakelen: parser en generator geven elke box een sleutel (de regel en de plek in de
expressie). Een box met dezelfde sleutel en hetzelfde type krijgt bij het lezen de uid, plek en stand van de oude box, zodat
de toestand op de MCU (delays, filters, tellers) blijft.
"""
import math
import re

from compiler import (LOOKUP, TYPES, Graph, GraphError, arg_slots, delay_late, mc_args_error, mc_role, n_inputs_of,
                      n_outlets_of)

# ---- namen ---------------------------------------------------------------------------------------------------------------
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
DOTTED = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*$")
KEYWORDS = {"sub", "for", "in", "return", "blk", "out", "if"}
PREFIXES = {"dsy", "midi", "mc"}                       # voorvoegsels van nodenamen: geen naam voor een variabele
TEXT_ALIAS = {"mc.==": "mc.eq"}                        # nodenamen die geen geldige functienaam zijn
BINARY = {"||": 2, "&&": 3, "|": 4, "^": 5, "&": 6, "==": 7, "!=": 7, "<": 8, ">": 8, "<=": 8, ">=": 8,
          "<<": 9, ">>": 9, "+": 10, "-": 10, "*": 11, "/": 11, "%": 11}
UNARY = {"-": "neg", "!": "!", "~": "~"}               # tekst -> node
UNARY_OF = {v: k for k, v in UNARY.items()}            # node -> tekst
P_TERNARY, P_UNARY, P_POSTFIX = 1, 12, 13
SINKS = {"dac", "mc.dac", "midi.ccout", "midi.noteout", "midi.nrpnout", "write", "outlet"}   # schrijft de tekst als dac(0) = x
FOLD = {"+": lambda a, b: a + b, "-": lambda a, b: a - b, "*": lambda a, b: a * b,
        "/": lambda a, b: a / b, "%": lambda a, b: math.fmod(a, b)}


class TextError(Exception):
    """Fout in de tekst; `line` is het regelnummer (vanaf 1) of None."""
    def __init__(self, msg, line=None):
        super().__init__(msg)
        self.line = line

    def __str__(self):
        return f"regel {self.line}: {self.args[0]}" if self.line else self.args[0]


def text_name(spec):
    """De functienaam van een node in de tekst."""
    name = TEXT_ALIAS.get(spec["name"], spec["name"])
    if DOTTED.match(name):
        return name
    for a in spec["aliases"]:                          # + -> add, ?: -> sel
        if DOTTED.match(a):
            return a
    raise ValueError(f"geen tekstnaam voor {spec['name']}")


FUNCS = {}                                             # functienaam (kleine letters) -> node-spec
for _k, _sp in LOOKUP.items():
    if DOTTED.match(_k):
        FUNCS[_k] = _sp
for _k, _v in TEXT_ALIAS.items():
    FUNCS[_v] = LOOKUP[_k]


def fmt_num(v):
    v = float(v)
    if v == int(v) and abs(v) < 1e15:
        return str(int(v))
    return repr(v)


# ---- syntaxboom ------------------------------------------------------------------------------------------------------------
class Node:
    line = 0
    key = None
    uid = None             # alleen in de boom van de generator: de box waar dit stuk uit komt


class Num(Node):
    def __init__(self, v, line=0):
        self.v, self.line = float(v), line


class Str(Node):
    def __init__(self, s, line=0):
        self.s, self.line = s, line


class Name(Node):
    def __init__(self, name, line=0):
        self.name, self.line = name, line


class Member(Node):
    """base.attr of base[index]: een uitgang van een box met meerdere uitgangen."""
    def __init__(self, base, attr, line=0):
        self.base, self.attr, self.line = base, attr, line


class Call(Node):
    def __init__(self, fn, args, named=None, line=0):
        self.fn, self.args, self.named, self.line = fn, list(args), dict(named or {}), line


class Op(Node):
    """Operator: op is een binaire operator, 'u-'/'u!'/'u~' (unair) of '?:'."""
    def __init__(self, op, operands, line=0):
        self.op, self.operands, self.line = op, list(operands), line


class Assign(Node):
    def __init__(self, targets, expr, line=0):
        self.targets, self.expr, self.line = list(targets), expr, line


class Sink(Node):
    """F(...) = expr: de expressie gaat naar de eerste ingang van F."""
    def __init__(self, call, expr, line=0):
        self.call, self.expr, self.line = call, expr, line


class Bare(Node):
    def __init__(self, call, line=0):
        self.call, self.line = call, line


def children(e):
    """De deelexpressies van e, met hun plek (voor de sleutels)."""
    if isinstance(e, Call):
        out = [(i, a) for i, a in enumerate(e.args) if a is not None]
        out += [(f"={k}", v) for k, v in sorted(e.named.items())]
        return out
    if isinstance(e, Op):
        return list(enumerate(e.operands))
    if isinstance(e, Member):
        return [("m", e.base)]
    return []


def assign_keys(stmts):
    """Geeft elke regel en elk stuk expressie een sleutel. Parser en generator gebruiken dezelfde regels, zodat een box na
    heen en weer schakelen dezelfde sleutel heeft."""
    seen = {}
    for st in stmts:
        if isinstance(st, Assign):
            base = ("=", ",".join(t or "" for t in st.targets))
            exprs = [st.expr]
        elif isinstance(st, Sink):
            base = ("<-", print_expr(st.call))
            exprs = [st.call, st.expr]
        else:
            base = ("()", print_expr(st.call))
            exprs = [st.call]
        n = seen.get(base, 0)
        seen[base] = n + 1
        st.key = base + (n,)

        def walk(e, path):
            e.key = (st.key, path)
            for k, c in children(e):
                walk(c, path + (k,))
        for i, e in enumerate(exprs):
            walk(e, (i,) if isinstance(st, Sink) else ())


# ---- lezen: tekst -> syntaxboom ----------------------------------------------------------------------------------------------
TOKEN = re.compile(r"""
    (?P<ws>[ \t\r]+) | (?P<comment>//[^\n]*) | (?P<nl>\n)
  | (?P<num>\d+(?:\.\d+)?(?:[eE][-+]?\d+)? | \.\d+(?:[eE][-+]?\d+)?)
  | (?P<str>"[^"\n]*")
  | (?P<name>[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)
  | (?P<op>\.\.|==|!=|<=|>=|&&|\|\||<<|>>|[-+*/%<>!&|^~?:=(),\[\]{}.])
""", re.VERBOSE)


def tokenize(text):
    """[(soort, tekst, regel)]; regeleindes binnen haakjes tellen niet."""
    out, line, depth, pos = [], 1, 0, 0
    while pos < len(text):
        m = TOKEN.match(text, pos)
        if not m:
            raise TextError(f"onbekend teken '{text[pos]}'", line)
        pos = m.end()
        kind, val = m.lastgroup, m.group()
        if kind in ("ws", "comment"):
            continue
        if kind == "nl":
            if depth == 0 and out and out[-1][0] != "nl":
                out.append(("nl", "\n", line))
            line += 1
            continue
        if kind == "op" and val in "([":
            depth += 1
        elif kind == "op" and val in ")]":
            depth = max(0, depth - 1)
        out.append((kind, val, line))
    if out and out[-1][0] != "nl":
        out.append(("nl", "\n", line))
    out.append(("end", "", line))
    return out


class Parser:
    def __init__(self, text):
        self.toks = tokenize(text)
        self.i = 0

    def peek(self, k=0):
        return self.toks[min(self.i + k, len(self.toks) - 1)]

    def next(self):
        t = self.toks[self.i]
        self.i += 1
        return t

    def at(self, val, k=0):
        t = self.peek(k)
        return t[0] == "op" and t[1] == val

    def expect(self, val):
        t = self.next()
        if not (t[0] == "op" and t[1] == val):
            raise TextError(f"'{val}' verwacht, niet '{t[1].strip() or 'einde van de regel'}'", t[2])
        return t

    def program(self):
        stmts = []
        while self.peek()[0] != "end":
            if self.peek()[0] == "nl":
                self.next()
                continue
            stmts.append(self.statement())
        return stmts

    def end_of_line(self):
        t = self.next()
        if t[0] not in ("nl", "end"):
            raise TextError(f"onverwacht '{t[1]}' (een opdracht per regel)", t[2])

    def statement(self):
        line = self.peek()[2]
        # doelen: naam? (, naam?)* =      (een lege plek slaat een uitgang over)
        j, names, ok, want_name = 0, [], False, True
        while True:
            t = self.peek(j)
            if want_name:
                if t[0] == "name" and "." not in t[1] and not (self.peek(j + 1)[0] == "op" and self.peek(j + 1)[1] == "("):
                    names.append(t[1])
                    j, want_name = j + 1, False
                    continue
                if t[0] == "op" and t[1] == ",":
                    names.append(None)
                    j += 1
                    continue
                break
            if t[0] == "op" and t[1] == ",":
                j, want_name = j + 1, True
                continue
            if t[0] == "op" and t[1] == "=":
                ok = True
            break
        if ok:
            targets = names
            self.i += j + 1
            for n in targets:
                if n is not None and (n in KEYWORDS or n in PREFIXES):
                    raise TextError(f"'{n}' kan geen naam zijn", line)
            if all(n is None for n in targets):
                raise TextError("geef een naam voor het =-teken", line)
            e = self.expr()
            self.end_of_line()
            return Assign(targets, e, line)
        e = self.expr()
        if not isinstance(e, Call):
            raise TextError("een regel begint met een naam (x = ...) of een uitgang (dac(0) = ...)", line)
        if self.at("="):
            self.next()
            v = self.expr()
            self.end_of_line()
            return Sink(e, v, line)
        self.end_of_line()
        return Bare(e, line)

    def expr(self):
        return self.ternary()

    def ternary(self):
        c = self.binary(2)
        if self.at("?"):
            t = self.next()
            a = self.expr()
            self.expect(":")
            b = self.ternary()
            return Op("?:", [c, a, b], t[2])
        return c

    def binary(self, prec):
        if prec > 11:
            return self.unary()
        left = self.binary(prec + 1)
        while True:
            t = self.peek()
            if t[0] == "op" and BINARY.get(t[1]) == prec:
                self.next()
                right = self.binary(prec + 1)
                left = Op(t[1], [left, right], t[2])
            else:
                return left

    def unary(self):
        t = self.peek()
        if t[0] == "op" and t[1] in UNARY:
            self.next()
            e = self.unary()
            if t[1] == "-" and isinstance(e, Num):
                return Num(-e.v, t[2])                    # een negatief getal
            return Op("u" + t[1], [e], t[2])
        return self.postfix()

    def postfix(self):
        e = self.primary()
        while True:
            t = self.peek()
            if t[0] == "op" and t[1] == ".":
                self.next()
                n = self.next()
                if n[0] != "name" or "." in n[1]:
                    raise TextError("naam van een uitgang verwacht na de punt", n[2])
                e = Member(e, n[1], t[2])
            elif t[0] == "op" and t[1] == "[":
                self.next()
                n = self.next()
                if n[0] != "num" or float(n[1]) != int(float(n[1])):
                    raise TextError("nummer van een uitgang verwacht tussen [ ]", n[2])
                self.expect("]")
                e = Member(e, int(float(n[1])), t[2])
            else:
                return e

    def primary(self):
        t = self.next()
        kind, val, line = t
        if kind == "num":
            return Num(float(val), line)
        if kind == "str":
            return Str(val[1:-1], line)
        if kind == "op" and val == "(":
            e = self.expr()
            self.expect(")")
            return e
        if kind == "name":
            if self.at("("):
                return self.call(val, line)
            if "." in val:                                 # f.band: een uitgang van naam f
                parts = val.split(".")
                e = Name(parts[0], line)
                for p in parts[1:]:
                    e = Member(e, p, line)
                return e
            return Name(val, line)
        raise TextError(f"onverwacht '{val.strip() or 'einde van de regel'}'", line)

    def call(self, fn, line):
        self.expect("(")
        args, named = [], {}
        if self.at(")"):
            self.next()
            return Call(fn, args, named, line)
        while True:
            if self.at(",") or self.at(")"):
                args.append(None)                          # open ingang
            elif self.peek()[0] == "name" and self.at(":", 1):
                n = self.next()[1]
                self.next()
                if n in named:
                    raise TextError(f"'{n}' staat er twee keer", line)
                named[n] = self.expr()
            else:
                if named:
                    raise TextError("na een ingang bij naam (naam: waarde) komen alleen nog ingangen bij naam", line)
                args.append(self.expr())
            if self.at(","):
                self.next()
                continue
            self.expect(")")
            break
        while args and args[-1] is None:
            args.pop()
        return Call(fn, args, named, line)


def parse(text):
    stmts = Parser(text).program()
    assign_keys(stmts)
    return stmts


# ---- schrijven: syntaxboom -> tekst --------------------------------------------------------------------------------------------
def prec_of(e):
    if isinstance(e, Op):
        if e.op == "?:":
            return P_TERNARY
        if e.op.startswith("u"):
            return P_UNARY
        return BINARY[e.op]
    if isinstance(e, Num) and e.v < 0:
        return P_UNARY
    return P_POSTFIX


def print_expr(e, need=0):
    s = _print(e)
    return f"({s})" if prec_of(e) < need else s


def _print(e):
    if isinstance(e, Num):
        return fmt_num(e.v)
    if isinstance(e, Str):
        return f'"{e.s}"'
    if isinstance(e, Name):
        return e.name
    if isinstance(e, Member):
        b = print_expr(e.base, P_POSTFIX)
        return f"{b}[{e.attr}]" if isinstance(e.attr, int) else f"{b}.{e.attr}"
    if isinstance(e, Call):
        parts = ["" if a is None else print_expr(a) for a in e.args]
        parts += [f"{k}: {print_expr(v)}" for k, v in e.named.items()]
        return f"{e.fn}({', '.join(parts)})"
    if isinstance(e, Op):
        if e.op == "?:":
            c, a, b = e.operands
            return f"{print_expr(c, P_TERNARY + 1)} ? {print_expr(a)} : {print_expr(b, P_TERNARY)}"
        if e.op.startswith("u"):
            return f"{e.op[1]}{print_expr(e.operands[0], P_UNARY)}"
        p = BINARY[e.op]
        a, b = e.operands
        return f"{print_expr(a, p)} {e.op} {print_expr(b, p + 1)}"
    raise TypeError(e)


def print_stmt(st):
    if isinstance(st, Assign):
        return f"{', '.join(t or '' for t in st.targets).strip()} = {print_expr(st.expr)}"
    if isinstance(st, Sink):
        return f"{print_expr(st.call)} = {print_expr(st.expr)}"
    return print_expr(st.call)


def print_program(stmts):
    return "".join(print_stmt(s) + "\n" for s in stmts)


# ---- tekst -> graph ----------------------------------------------------------------------------------------------------------
KEEP = ("pos", "w", "h", "val", "learn")             # wat een box van zijn oude versie overneemt


class Built:
    """Resultaat van text_to_graph: de graph, sleutel -> uid, en uid -> regel (voor foutmeldingen)."""
    def __init__(self, graph, keys, lines, new):
        self.graph, self.keys, self.lines, self.new = graph, keys, lines, new


class _Builder:
    def __init__(self, old, old_keys):
        self.old = old or Graph()
        self.old_keys = old_keys or {}
        self.g = Graph()
        self.g._next_uid = max(1, self.old._next_uid)
        self.keys, self.lines, self.used, self.new = {}, {}, set(), []
        self.env = {}                 # naam -> binding: ("node", uid) | ("out", uid, uitgang) | ("pend", naam, attr)
        self.wires = []               # (bron-waarde, doel-uid, ingang, regel)

    # -- boxes
    def make(self, spec, args, key, line):
        cand = self.old_keys.get(key)
        on = self.old.nodes.get(cand) if cand is not None else None
        if on is not None and on["type"] == spec["id"] and cand not in self.used and cand not in self.g.nodes:
            uid = cand
            self.used.add(uid)
        else:
            uid, on = self.g._next_uid, None
            self.new.append(uid)
        self.g._next_uid = max(self.g._next_uid, uid + 1)
        n = {"type": spec["id"], "args": list(args), "pos": (0, 0)}
        if on is not None:
            n.update({k: on[k] for k in KEEP if on.get(k) is not None})
        self.g.nodes[uid] = n
        if key is not None:
            self.keys[key] = uid
        self.lines[uid] = line
        return uid

    # -- waarden
    def value(self, e):
        """("lit", v) | ("str", s) | ("node", uid) | ("out", uid, uitgang) | ("pend", naam, attr), met blk-vlag."""
        if isinstance(e, Num):
            return ("lit", e.v)
        if isinstance(e, Str):
            return ("str", e.s)
        if isinstance(e, Name):
            if e.name in self.env:
                return self.env[e.name]
            return ("pend", e.name, None)
        if isinstance(e, Member):
            if isinstance(e.base, Name) and e.base.name not in self.env:
                return ("pend", e.base.name, e.attr)
            b = self.value(e.base)
            if b[0] == "pend":
                if b[2] is not None:
                    raise TextError("een uitgang van een uitgang kan niet", e.line)
                return ("pend", b[1], e.attr)
            if b[0] != "node":
                raise TextError("alleen een box met meerdere uitgangen heeft .naam of [nummer]", e.line)
            return ("out", b[1], self.outlet(b[1], e.attr, e.line))
        if isinstance(e, Call):
            if e.fn.lower() == "blk":
                if len(e.args) != 1 or e.args[0] is None or e.named:
                    raise TextError("blk(x) heeft precies een ingang", e.line)
                v = self.value(e.args[0])
                if v[0] not in ("node", "out", "pend"):
                    raise TextError("blk() werkt alleen op een draad", e.line)
                return ("blk", v)
            return ("node", self.call(e))
        if isinstance(e, Op):
            vals = [self.value(o) for o in e.operands]
            if e.op in FOLD and all(v[0] == "lit" for v in vals):
                try:
                    r = FOLD[e.op](vals[0][1], vals[1][1])
                except (ZeroDivisionError, ValueError):
                    raise TextError("delen door 0", e.line)
                return ("lit", r)
            name = e.op if e.op in BINARY or e.op == "?:" else UNARY[e.op[1]]
            spec = LOOKUP[name]
            return ("node", self.node_from(spec, [(o, v) for o, v in zip(e.operands, vals)], {}, e))
        raise TextError("onbekende expressie", e.line)

    def outlet(self, uid, attr, line):
        n = self.g.nodes[uid]
        spec = TYPES[n["type"]]
        k = n_outlets_of(n, spec)
        if isinstance(attr, int):
            if not 0 <= attr < k:
                raise TextError(f"{text_name(spec)} heeft {k} uitgang(en)", line)
            return attr
        names = [o["name"] for o in spec["outs"]]
        if attr not in names:
            raise TextError(f"{text_name(spec)} heeft geen uitgang '{attr}'" +
                            (f" (wel: {', '.join(names)})" if names else ""), line)
        return names.index(attr)

    # -- een box uit een aanroep
    def call(self, e, first=None):
        spec = FUNCS.get(e.fn.lower())
        if spec is None:
            raise TextError(f"onbekende functie '{e.fn}'", e.line)
        args = list(e.args)
        if first is not None:                              # F(...) = x: x gaat naar de eerste ingang (na de tekstargumenten)
            k = 0
            while k < len(args) and isinstance(args[k], Str):
                k += 1
            args.insert(k, first)
        pairs = [(a, None if a is None else self.value(a)) for a in args]
        named = {k: (v, self.value(v)) for k, v in e.named.items()}
        return self.node_from(spec, pairs, named, e)

    def node_from(self, spec, pairs, named, e):
        line = e.line
        kind, role = spec["kind"], mc_role(spec)
        tn = text_name(spec)
        if kind in ("sub", "port"):
            raise TextError(f"{tn}: subpatches komen in de tekstmodus via sub ... {{ }}", line)
        strs = []
        while pairs and pairs[0][1] is not None and pairs[0][1][0] == "str":
            strs.append(pairs.pop(0)[1][1])
        if strs and not spec["strs"]:
            raise TextError(f"{tn} heeft geen tekstargumenten", line)
        if any(v is not None and v[0] == "str" for _, v in pairs):
            raise TextError(f"{tn}: tekst (\"...\") alleen vooraan", line)
        inputs = spec["inputs"]
        if role == "combine":
            n_in = len(pairs)
            if not 1 <= n_in <= 16:
                raise TextError("mc.combine: 1 t/m 16 ingangen", line)
            ins, rest = pairs, []
        else:
            n_in = len(inputs)
            ins, rest = pairs[:n_in], pairs[n_in:]
        ins = ins + [(None, None)] * (n_in - len(ins))
        # ingangen bij naam
        for k, (ex, v) in named.items():
            idx = next((i for i, inp in enumerate(inputs) if inp["name"] == k), None) if role != "combine" else None
            if idx is None:
                raise TextError(f"{tn} heeft geen ingang '{k}'", line)
            if ins[idx][1] is not None:
                raise TextError(f"ingang '{k}' staat er twee keer", line)
            ins[idx] = (ex, v)
        # getallen achter de ingangen: imm en nums, of de kanalen van een mc-box
        nums = []
        for ex, v in rest:
            if v is None or v[0] != "lit":
                raise TextError(f"{tn} heeft {n_in} ingang(en); daarna komen alleen getallen", line)
            nums.append(v[1])
        args = list(strs)
        lits, consts = {}, []
        for i, (ex, v) in enumerate(ins):
            if v is None:
                continue
            if v[0] == "lit":
                if role is None and inputs[i]["arg"]:
                    lits[i] = v[1]
                elif spec.get("hidden_inputs"):
                    pass
                else:
                    consts.append((i, ex, v[1]))             # een getal op een ingang zonder argument: een const-box
            elif spec.get("hidden_inputs"):
                raise TextError(f"{tn}: {inputs[i]['name']} moet een getal zijn", line)
        if role == "combine":
            args = [float(n_in)]
            if nums:
                raise TextError("mc.combine: alleen ingangen", line)
        elif role is not None:
            args += nums
        else:
            slots = arg_slots(spec)
            has_tail = bool(nums)
            last = max([k for k, i in enumerate(slots) if i in lits], default=-1)
            if has_tail:
                last = len(slots) - 1
            for k in range(last + 1):
                i = slots[k]
                args.append(lits.get(i, inputs[i]["default"]))
            n_tail = (1 if spec["imm"] else 0) + len(spec["nums"])
            if len(nums) > n_tail:
                raise TextError(f"{tn}: te veel argumenten", line)
            args += nums
        uid = self.make(spec, args, e.key, line)
        n = self.g.nodes[uid]
        try:
            err = mc_args_error(spec, n["args"])
            if err:
                raise GraphError(err)
            if role is None:
                self.g.resolve_args(uid)
        except GraphError as ge:
            raise TextError(str(ge), line)
        for i, ex, val in consts:
            cu = self.make(LOOKUP["const"], [val], ex.key, ex.line)
            self.wires.append((("node", cu), uid, i, ex.line))
        for i, (ex, v) in enumerate(ins):
            if v is not None and v[0] not in ("lit", "str"):
                self.wires.append((v, uid, i, ex.line if ex is not None else line))
        return uid

    # -- regels
    def statement(self, st):
        if isinstance(st, Assign):
            if len(st.targets) == 1:
                t = st.targets[0]
                v = self.value(st.expr)
                if v[0] == "lit":
                    v = ("node", self.make(LOOKUP["const"], [v[1]], st.expr.key, st.line))
                elif v[0] in ("str", "blk"):
                    raise TextError("blk() en tekst kunnen alleen als ingang" if v[0] == "blk" else "tekst kan niet in een naam",
                                    st.line)
                if v[0] == "node" and isinstance(st.expr, (Num, Call, Op)):     # een box die op deze regel ontstaat
                    self.g.nodes[v[1]]["name"] = t
                elif v[0] == "out" and isinstance(st.expr, Member) and isinstance(st.expr.base, Call):
                    self.g.nodes[v[1]]["name"] = "," * v[2] + t
                self.env[t] = v
                return
            v = self.value(st.expr)
            if v[0] != "node" or not isinstance(st.expr, Call):
                raise TextError("meerdere namen links van = vragen om een box met meerdere uitgangen", st.line)
            uid = v[1]
            k = n_outlets_of(self.g.nodes[uid], TYPES[self.g.nodes[uid]["type"]])
            if len(st.targets) > k:
                raise TextError(f"{st.expr.fn} heeft maar {k} uitgang(en)", st.line)
            self.g.nodes[uid]["name"] = ",".join(t or "" for t in st.targets)
            for j, t in enumerate(st.targets):
                if t is not None:
                    self.env[t] = ("out", uid, j)
            return
        if isinstance(st, Sink):
            self.call(st.call, first=st.expr)
            return
        self.call(st.call)

    def resolve(self, v, line, seen=()):
        """Een waarde -> (bron-uid, uitgang, vooruit?)."""
        fwd = False
        while v[0] == "pend":
            name, attr = v[1], v[2]
            if name in seen:
                raise TextError(f"'{name}' verwijst naar zichzelf zonder box ertussen", line)
            seen = seen + (name,)
            if name not in self.env:
                raise TextError(f"'{name}' bestaat niet", line)
            fwd = True
            b = self.env[name]
            if attr is not None:
                if b[0] == "node":
                    b = ("out", b[1], self.outlet(b[1], attr, line))
                elif b[0] == "pend" and b[2] is None:
                    b = ("pend", b[1], attr)
                else:
                    raise TextError(f"'{name}' heeft geen uitgang '{attr}'", line)
            v = b
        if v[0] == "node":
            n = self.g.nodes[v[1]]
            if n_outlets_of(n, TYPES[n["type"]]) == 0:
                raise TextError(f"{text_name(TYPES[n['type']])} heeft geen uitgang", line)
            return v[1], 0, fwd
        return v[1], v[2], fwd

    def finish(self):
        g, forward = self.g, set()
        todo = []
        for v, dst, slot, line in self.wires:
            blk = v[0] == "blk"
            if blk:
                v = v[1]
            todo.append((self.resolve(v, line), blk, dst, slot, line))
        # vooruitverwijzingen als laatste: de analyse breekt een lus op de laatst gemaakte draad
        for (src, outlet, fwd), blk, dst, slot, line in sorted(todo, key=lambda t: t[0][2] and not t[1]):
            try:
                g.connect(src, dst, slot, outlet)
            except GraphError as e:
                raise TextError(str(e), line)
            link = (src, dst, slot)
            if blk:
                why = g.block_delay_ok(link)
                if why:
                    raise TextError(why, line)
                g.block_delays.add(link)
            elif fwd:
                forward.add(link)
        ops = {u for u, n in g.nodes.items() if TYPES[n["type"]]["kind"] in ("op", "mc")}
        want = {l for l in forward if l[0] in ops and l[1] in ops and not delay_late(g, l)}
        try:
            g.fixed_delays = set()
            if _delayed(g) != want:
                g.fixed_delays = set(want)
                if _delayed(g) != want:
                    raise TextError("de volgorde van de regels geeft een lus die niet klopt")
        except GraphError as e:
            raise TextError(str(e), self.lines.get(e.uid))
        return g


def _delayed(g):
    return set(g.analyze().broken)


def text_to_graph(text, old=None, old_keys=None):
    """Leest de tekst. old/old_keys: de vorige graph en zijn sleutels (uit graph_to_text of een vorige text_to_graph),
    zodat boxes hun uid, plek, stand en MIDI-learn houden. Gooit TextError."""
    stmts = parse(text)
    b = _Builder(old, old_keys)
    for st in stmts:
        b.statement(st)
    g = b.finish()
    place_new(g, b.new)
    return Built(g, b.keys, b.lines, b.new)


def place_new(g, new):
    """Zet nieuwe boxes bij hun buren: boven de box waar ze in gaan, of onder hun bron."""
    if not new:
        return
    placed = {u for u in g.nodes if u not in set(new)}
    outs, ins = {}, {}
    for s, d, slot in g.links:
        outs.setdefault(s, []).append((d, slot))
        ins.setdefault(d, []).append(s)
    if placed:
        bottom = max(g.nodes[u]["pos"][1] for u in placed) + 80
    else:
        bottom = 40
    col = 40
    for u in reversed(new):                                 # gebruikers eerst (die zijn later gemaakt)
        dst = next(((d, slot) for d, slot in outs.get(u, ()) if d in placed), None)
        if dst is not None:
            p = g.nodes[dst[0]]["pos"]
            g.nodes[u]["pos"] = (p[0] + 45 * dst[1], p[1] - 50)
        else:
            src = next((s for s in ins.get(u, ()) if s in placed), None)
            if src is not None:
                p = g.nodes[src]["pos"]
                g.nodes[u]["pos"] = (p[0], p[1] + 50)
            else:
                g.nodes[u]["pos"] = (col, bottom)
                col += 160
        placed.add(u)


# ---- graph -> tekst ----------------------------------------------------------------------------------------------------------
def _ident(s):
    s = re.sub(r"[^A-Za-z0-9_]", "", s)
    return s if s and not s[0].isdigit() else "x" + s


class _Gen:
    def __init__(self, g):
        self.g = g
        for n in g.nodes.values():
            if TYPES[n["type"]]["kind"] in ("sub", "port"):
                raise TextError("subpatches kunnen nog niet in de tekstmodus")
        an = g.analyze()
        self.order = an.order
        self.broken = an.broken
        self.pos = {u: k for k, u in enumerate(an.order)}
        self.out = {}
        self.inp = {}
        for l in g.links:
            self.out.setdefault(l[0], []).append(l)
            self.inp[(l[1], l[2])] = l
        self.inline = {u for u in g.nodes if self._can_inline(u)}
        self.names = {}                                  # uid -> naam, of [naam per uitgang]
        self.taken = set()

    def spec(self, u):
        return TYPES[self.g.nodes[u]["type"]]

    def is_op(self, u):
        return self.spec(u)["kind"] in ("op", "mc", "delay") and u in self.pos

    def _can_inline(self, u):
        n, sp = self.g.nodes[u], self.spec(u)
        if sp.get("widget") or sp.get("viewer") or n.get("name"):
            return False
        links = self.out.get(u, [])
        if len(links) != 1:
            return False
        link = links[0]
        if link in self.g.block_delays or link in self.broken:
            return False
        d, slot = link[1], link[2]
        if sp["kind"] == "const":
            dsp = self.spec(d)
            return not (mc_role(dsp) is None and dsp["inputs"][slot]["arg"]) and not dsp.get("hidden_inputs")
        if sp["kind"] in ("op", "mc"):
            if not (self.spec(d)["kind"] in ("op", "mc") and self.pos[u] < self.pos[d]):
                return False
            if any(l in self.broken for l in self.g.links if l[1] == u):
                return False
        return True

    def fresh(self, stem, numbered=True):
        """Een vrije naam. Zelf bedachte namen krijgen altijd een nummer (knob1), zodat ze niet op een functie lijken."""
        stem = _ident(stem) or "x"
        if numbered or stem in KEYWORDS or stem in PREFIXES or stem in self.taken or stem.lower() in FUNCS:
            k = 1
            while f"{stem}{k}" in self.taken:
                k += 1
            stem = f"{stem}{k}"
        self.taken.add(stem)
        return stem

    def stem(self, u):
        sp = self.spec(u)
        if sp["kind"] == "const":
            return "c"
        return text_name(sp).split(".")[-1]

    def name_of(self, u):
        if u in self.names:
            return self.names[u]
        sp, n = self.spec(u), self.g.nodes[u]
        k = n_outlets_of(n, sp)
        stored = n.get("name")
        if k > 1:
            used = sorted({self.g.outlet_of(l) for l in self.out.get(u, [])})
            parts = stored.split(",") if isinstance(stored, str) else []
            outn = [o["name"] for o in sp["outs"]]
            names = []
            for j in range(max(used, default=-1) + 1):
                want = parts[j] if j < len(parts) and parts[j] else None
                if j in used or want:
                    if want and want not in self.taken and want not in KEYWORDS and want not in PREFIXES:
                        names.append(self._take(want))
                    elif want:
                        names.append(self.fresh(want))
                    else:
                        names.append(self.fresh(outn[j] if j < len(outn) else f"{self.stem(u)}_{j}",
                                                numbered=j >= len(outn)))
                else:
                    names.append(None)
            if not any(names):                               # geen uitgang in gebruik: een naam voor de hele box
                first = stored.split(",")[0] if isinstance(stored, str) else ""
                ok = first and first not in self.taken and first not in KEYWORDS and first not in PREFIXES
                names = [self._take(first) if ok else self.fresh(first or self.stem(u))]
            self.names[u] = names
        else:
            want = stored.split(",")[-1] if isinstance(stored, str) and stored else None
            self.names[u] = self._take(want) if want and want not in self.taken and want not in KEYWORDS \
                and want not in PREFIXES and IDENT.fullmatch(want) else self.fresh(want or self.stem(u))
        return self.names[u]

    def _take(self, n):
        self.taken.add(n)
        return n

    # -- expressies
    def ref(self, link):
        src, outlet = link[0], self.g.outlet_of(link)
        if src in self.inline:
            e = self.expr(src)
            sp = self.spec(src)
            if n_outlets_of(self.g.nodes[src], sp) > 1:
                outs = [o["name"] for o in sp["outs"]]
                e = Member(e, outs[outlet] if outlet < len(outs) else outlet)
        else:
            nm = self.name_of(src)
            if isinstance(nm, list):
                e = Name(nm[outlet]) if outlet < len(nm) and nm[outlet] else Member(Name(nm[0]), outlet)
            else:
                e = Name(nm)
        if link in self.g.block_delays:
            e = Call("blk", [e])
        return e

    def input_exprs(self, u):
        n, sp = self.g.nodes[u], self.spec(u)
        role = mc_role(sp)
        k = n_inputs_of(n, sp) if not sp.get("hidden_inputs") else len(sp["inputs"])
        strs = [a for a in n["args"] if isinstance(a, str)]
        nums = [a for a in n["args"] if not isinstance(a, str)]
        out = []
        if role is None:
            slots = arg_slots(sp)
            argv = {slots[j]: nums[j] for j in range(min(len(slots), len(nums)))}
            tail = nums[len(slots):]
        else:
            argv, tail = {}, ([] if role == "combine" else nums)
        for i in range(k):
            link = self.inp.get((u, i))
            if link is not None:
                out.append(self.ref(link))
            elif i in argv:
                out.append(Num(argv[i]))
            else:
                out.append(None)
        return [Str(s) for s in strs], out, [Num(v) for v in tail]

    def expr(self, u):
        n, sp = self.g.nodes[u], self.spec(u)
        if sp["kind"] == "const":
            e = Num(n["args"][0] if n["args"] else sp["args"][0]["default"])
            e.uid = u
            return e
        strs, ins, tail = self.input_exprs(u)
        name = sp["name"]
        op = None
        if not strs and not tail and all(x is not None for x in ins) and not all(isinstance(x, Num) for x in ins):
            if name in BINARY and len(ins) == 2:
                op = Op(name, ins)
            elif name == "?:" and len(ins) == 3:
                op = Op("?:", ins)
            elif name in UNARY_OF and len(ins) == 1:
                op = Op("u" + UNARY_OF[name], ins)
        if op is not None:
            op.uid = u
            return op
        args = strs + ins + tail
        while args and args[-1] is None:
            args.pop()
        c = Call(text_name(sp), args)
        c.uid = u
        return c

    # -- regels
    def statements(self):
        g = self.g
        named = [u for u in g.nodes if u not in self.inline]
        for u in sorted(named, key=lambda u: (u not in self.pos, self.pos.get(u, 0), u)):   # gekozen namen eerst vastleggen
            if g.nodes[u].get("name"):
                self.name_of(u)
        consts = sorted(u for u in named if self.spec(u)["kind"] == "const")
        ops = [u for u in self.order if u in set(named)]
        rest = sorted(u for u in named if u not in set(consts) and u not in set(ops))   # mc.combine/split
        seq = consts + ops
        for u in rest:                                      # na de laatste regel waar een bron in staat
            srcs = self._sources(u)
            at = max((seq.index(s) for s in srcs if s in seq), default=len(consts) - 1)
            seq.insert(at + 1, u)
        out = []
        for u in seq:
            out.append(self.statement(u))
        return out

    def _sources(self, u, seen=None):
        seen = seen or set()
        res = set()
        for l in self.g.links:
            if l[1] == u and l[0] not in seen:
                seen.add(l[0])
                res |= self._sources(l[0], seen) if l[0] in self.inline else {l[0]}
        return res

    def statement(self, u):
        n, sp = self.g.nodes[u], self.spec(u)
        used = bool(self.out.get(u)) or sp.get("widget") or sp.get("viewer") or n.get("name") or sp["kind"] == "const"
        e = self.expr(u)
        if not used and sp["name"] in SINKS and isinstance(e, Call) and e.args and e.args[0] is not None \
                and not isinstance(e.args[0], (Str, Num)) and not sp["strs"]:
            first = e.args[0]                                # dac(3) = x
            c = Call(e.fn, e.args[1:])
            while c.args and c.args[-1] is None:
                c.args.pop()
            c.uid = u
            st = Sink(c, first)
        elif not used and isinstance(e, Call) and (sp["name"] in SINKS or sp["strs"]):
            st = Bare(e)                                     # write("buf", i, x), buffer("buf", 100)
        else:
            nm = self.name_of(u)
            st = Assign(nm if isinstance(nm, list) else [nm], e)
        st.uid = u
        return st


def graph_to_text(g):
    """(tekst, sleutel -> uid). Gooit TextError als de graph (nog) niet als tekst kan."""
    gen = _Gen(g)
    stmts = gen.statements()
    text = print_program(stmts)
    # de sleutels zoals de parser ze geeft: lees de tekst terug en koppel de bomen stuk voor stuk
    back = parse(text)
    keys = {}

    def pair(a, b):
        if a is None or b is None:
            return
        if getattr(a, "uid", None) is not None and b.key is not None:
            keys[b.key] = a.uid
        ca, cb = children(a), children(b)
        for (_, x), (_, y) in zip(ca, cb):
            pair(x, y)
    for a, b in zip(stmts, back):
        if isinstance(a, Assign):
            pair(a.expr, b.expr)
        elif isinstance(a, Sink):
            pair(a.call, b.call)
            pair(a.expr, b.expr)
            if getattr(a.call, "uid", None) is not None:
                keys[b.call.key] = a.call.uid
        else:
            pair(a.call, b.call)
    return text, keys
