"""Code editor: de graph als C++-achtige tekst, en terug (zie SPEC.md, "code editor"). Geen GUI-afhankelijkheden.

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
import heapq
import math
import re

from compiler import (COMMENT, EXPR, FLAT_BASE, LOOP, LOOP_MUL, MAX_LOOP, is_expr, port_name, LOOKUP, TYPES, Device, Graph, GraphError, arg_slots, copy_def, delay_late, flatten,
                      mc_args_error, mc_role, n_inputs_of, n_outlets_of, ports_of, sub_name, walk_patchers, port_nr, PARAM, SYSTEM_CONSTS,
                      BANK, BANK_MAX, LOOKUP_NODE, OLD_NOTE, SYSEX_TEXT, macro_error)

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
SYMOPS = {"+", "-", "*", "/", "%"}                  # rekenen met een loopvariabele geeft een argument (i + 2)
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
    for a in spec["aliases"]:                          # + -> add, ? -> if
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


class Param(Assign):
    """param fb = 0.5: een parameterbox; de naam is overal (ook in subs) een vast getal."""
    def __init__(self, name, expr, line=0):
        super().__init__([name], expr, line)
        self.name = name


class Sink(Node):
    """F(...) = expr: de expressie gaat naar de eerste ingang van F."""
    def __init__(self, call, expr, line=0):
        self.call, self.expr, self.line = call, expr, line


class Bare(Node):
    def __init__(self, call, line=0):
        self.call, self.line = call, line


class Comment(Node):
    """// tekst: een commentaarbox in de nodes."""
    def __init__(self, text, line=0):
        self.text, self.line = text, line


class Return(Node):
    """return a, , c: de uitgangen van een sub (een lege plek laat die uitgang open)."""
    def __init__(self, exprs, line=0):
        self.exprs, self.line = list(exprs), line


class For(Node):
    """for i in a..b { ... }: een loop-box; i loopt van a tot (zonder) b."""
    def __init__(self, var, lo, hi, body, line=0):
        self.var, self.lo, self.hi, self.body, self.line = var, lo, hi, list(body), line


class SubDef(Node):
    """sub naam(a, b) { ... }: een subpatch; de parameters zijn de inlets, return (of out(n) = x) de outlets."""
    def __init__(self, name, params, body, line=0):
        self.name, self.params, self.body, self.line = name, list(params), list(body), line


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


def assign_keys(stmts, prefix=()):
    """Geeft elke regel en elk stuk expressie een sleutel. Parser en generator gebruiken dezelfde regels, zodat een box na
    heen en weer schakelen dezelfde sleutel heeft. Regels in een sub krijgen ("sub", naam) ervoor."""
    seen = {}
    for st in stmts:
        if isinstance(st, SubDef):
            st.key = ("sub", st.name)
            assign_keys(st.body, ("sub", st.name))
            continue
        if isinstance(st, For):
            base = prefix + ("for", st.var)
            n = seen.get(base, 0)
            seen[base] = n + 1
            st.key = base + (n,)
            assign_keys(st.body, st.key)
            continue
        if isinstance(st, Comment):
            base = prefix + ("//", st.text)
            n = seen.get(base, 0)
            seen[base] = n + 1
            st.key = base + (n,)
            continue
        if isinstance(st, Return):
            base = prefix + ("ret",)
            exprs = list(st.exprs)
        elif isinstance(st, Assign):
            base = prefix + ("=", ",".join(t or "" for t in st.targets))
            exprs = [st.expr]
        elif isinstance(st, Sink):
            base = prefix + ("<-", print_expr(st.call))
            exprs = [st.call, st.expr]
        else:
            base = prefix + ("()", print_expr(st.call))
            exprs = [st.call]
        n = seen.get(base, 0)
        seen[base] = n + 1
        st.key = base + (n,)

        def walk(e, path):
            e.key = (st.key, path)
            for k, c in children(e):
                walk(c, path + (k,))
        for i, e in enumerate(exprs):
            if e is not None:
                walk(e, (i,) if isinstance(st, (Sink, Return)) else ())


# ---- lezen: tekst -> syntaxboom ----------------------------------------------------------------------------------------------
TOKEN = re.compile(r"""
    (?P<ws>[ \t\r]+) | (?P<comment>//[^\n]*) | (?P<nl>\n)
  | (?P<pos>@[ \t]*\([ \t]*-?\d+(?:\.\d+)?[ \t]*,[ \t]*-?\d+(?:\.\d+)?[ \t]*\))
  | (?P<num>\d+(?:\.\d+)?(?:[eE][-+]?\d+)? | \.\d+(?:[eE][-+]?\d+)?)
  | (?P<str>"[^"\n]*")
  | (?P<name>[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)
  | (?P<op>\.\.|==|!=|<=|>=|&&|\|\||<<|>>|[-+*/%<>!&|^~?:=(),\[\]{}.])
""", re.VERBOSE)


PLACE_W = len("@(000, 000)")                    # zo breed is de kolom met @(x, y) minstens (zie add_places)
POS_TAIL = re.compile(r"\s*@\s*\(\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\)\s*$")


def _pos_of(val):
    m = POS_TAIL.search(val)
    return (float(m.group(1)), float(m.group(2))) if m else None


def tokenize(text):
    """[(soort, tekst, regel)]; regeleindes binnen haakjes tellen niet."""
    return tokenize_pos(text)[0]


def tokenize_pos(text):
    """(tokens, {regel van een opdracht: (x, y)}, {regel van commentaar: (x, y)}): @(x, y) vooraan een regel (zo schrijft
    graph_to_text hem, in een kolom) of aan het einde is de plek van de box van die regel; hij komt niet in de tokens.
    @(x, y) vooraan een regel zonder opdracht of commentaar telt niet."""
    out, line, depth, pos = [], 1, 0, 0
    start = 0                                          # waar de lopende opdracht begint in out
    places, cplaces = {}, {}
    cur = None                                         # de regel waar de lopende opdracht begint
    after_pos = None                                   # na @(x, y) mag alleen nog commentaar of het einde van de regel
    lead = None                                        # @(x, y) vooraan de regel: voor wat er op de regel begint
    line_tok = False                                   # staat er al iets (behalve @(x, y)) op deze regel?
    while pos < len(text):
        m = TOKEN.match(text, pos)
        if not m:
            raise TextError(f"onbekend teken '{text[pos]}'", line)
        pos = m.end()
        kind, val = m.lastgroup, m.group()
        if kind == "ws":
            continue
        if after_pos is not None and kind not in ("comment", "nl"):
            raise TextError("@(x, y) hoort vooraan of aan het einde van de regel", line)
        if kind == "pos" and not line_tok and lead is None and depth == 0:
            lead = _pos_of(val)
            continue
        if kind == "pos":
            if cur is None or depth:
                raise TextError("@(x, y) hoort vooraan of aan het einde van een regel met een opdracht", line)
            places[cur] = _pos_of(val)
            after_pos = line
            continue
        if kind == "comment":                          # commentaar achter een opdracht komt er als eigen regel boven
            p = _pos_of(val)
            if p is not None:
                val = val[:POS_TAIL.search(val).start()]
                cplaces[line] = p
            elif lead is not None and not line_tok:
                cplaces[line] = lead
            lead, line_tok = None, True
            c = ("comment", val[2:].strip(), line)
            if len(out) > start:
                out[start:start] = [c, ("nl", "\n", line)]
            else:
                out.append(c)
            continue
        if kind == "nl":
            if depth == 0 and out and out[-1][0] != "nl":
                out.append(("nl", "\n", line))
            if depth == 0:
                start, cur = len(out), None
            line, after_pos, lead, line_tok = line + 1, None, None, False
            continue
        if len(out) == start and cur is None:
            cur = line
        if lead is not None:
            if cur == line:
                places[line] = lead
            lead = None
        line_tok = True
        if kind == "op" and val in "([":
            depth += 1
        elif kind == "op" and val in ")]":
            depth = max(0, depth - 1)
        out.append((kind, val, line))
        if kind == "op" and val in "{}" and depth == 0:   # sub a(x) { en } zijn een regel op zich voor commentaar
            start = len(out)
    if out and out[-1][0] != "nl":
        out.append(("nl", "\n", line))
    out.append(("end", "", line))
    return out, places, cplaces


class Parser:
    def __init__(self, text):
        self.toks, self.places, self.cplaces = tokenize_pos(text)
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
            if self.at("}"):
                raise TextError("'}' zonder sub ervoor", self.peek()[2])
            if self.peek()[0] == "name" and self.peek()[1] == "sub" and self.peek(1)[0] == "name":
                stmts.append(self.subdef())
            else:
                stmts.append(self.statement())
        return stmts

    def subdef(self):
        line = self.next()[2]
        name = self.next()[1]
        if "." in name or name in KEYWORDS or name in PREFIXES or name.lower() in FUNCS:
            raise TextError(f"'{name}' kan geen naam van een sub zijn", line)
        self.expect("(")
        params = []
        while not self.at(")"):
            t = self.next()
            if t[0] != "name" or "." in t[1] or t[1] in KEYWORDS or t[1] in PREFIXES:
                raise TextError("naam van een ingang verwacht", t[2])
            if t[1] in params:
                raise TextError(f"ingang '{t[1]}' staat er twee keer", t[2])
            params.append(t[1])
            if self.at(","):
                self.next()
            elif not self.at(")"):
                raise TextError("',' of ')' verwacht", self.peek()[2])
        self.expect(")")
        self.expect("{")
        body = []
        while True:
            t = self.peek()
            if t[0] == "end":
                raise TextError(f"sub {name}: '}}' ontbreekt", line)
            if t[0] == "nl":
                self.next()
                continue
            if self.at("}"):
                self.next()
                self.end_of_line()
                break
            if t[0] == "name" and t[1] == "sub" and self.peek(1)[0] == "name":
                raise TextError("een sub in een sub kan niet; zet hem erbuiten", t[2])
            body.append(self.statement())
        return SubDef(name, params, body, line)

    def end_of_line(self):
        if self.at("}"):                                   # het einde van een sub mag direct na een regel komen
            return
        t = self.next()
        if t[0] not in ("nl", "end"):
            raise TextError(f"onverwacht '{t[1]}' (een opdracht per regel)", t[2])

    def forloop(self):
        line = self.next()[2]
        t = self.next()
        if t[0] != "name" or "." in t[1] or t[1] in KEYWORDS or t[1] in PREFIXES:
            raise TextError("for: naam van de loopvariabele verwacht (for i in 0..8 {)", t[2])
        var = t[1]
        t = self.next()
        if not (t[0] == "name" and t[1] == "in"):
            raise TextError("for i in van..tot { verwacht", t[2])
        lo = self.expr()
        self.expect("..")
        hi = self.expr()
        self.expect("{")
        body = []
        while True:
            t = self.peek()
            if t[0] == "end":
                raise TextError("for: '}' ontbreekt", line)
            if t[0] == "nl":
                self.next()
                continue
            if self.at("}"):
                self.next()
                self.end_of_line()
                break
            if t[0] == "name" and t[1] == "sub" and self.peek(1)[0] == "name":
                raise TextError("een sub in een loop kan niet; zet hem erbuiten", t[2])
            body.append(self.statement())
        return For(var, lo, hi, body, line)

    def statement(self):
        line = self.peek()[2]
        if self.peek()[0] == "name" and self.peek()[1] == "for":
            return self.forloop()
        if self.peek()[0] == "comment":
            t = self.next()
            self.end_of_line()
            return Comment(t[1], line)
        if self.peek()[0] == "name" and self.peek()[1] == "param" and self.peek(1)[0] == "name" \
                and self.peek(2)[0] == "op" and self.peek(2)[1] == "=":
            self.next()
            name = self.next()[1]
            if "." in name or name in KEYWORDS or name in PREFIXES or LOOKUP.get(name.lower()) is not None:
                raise TextError(f"'{name}' kan geen naam van een parameter zijn", line)
            self.next()
            e = self.expr()
            self.end_of_line()
            return Param(name, e, line)
        if self.peek()[0] == "name" and self.peek()[1] == "return":
            self.next()
            exprs = []
            if self.peek()[0] not in ("nl", "end") and not self.at("}"):
                while True:
                    if self.at(",") or self.peek()[0] in ("nl", "end") or self.at("}"):
                        exprs.append(None)
                    else:
                        exprs.append(self.expr())
                    if self.at(","):
                        self.next()
                        continue
                    break
            if not self.at("}"):
                self.end_of_line()
            return Return(exprs, line)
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
        while args and args[-1] is None and fn.lower() != "midi.sysexout":   # midi.sysexout("abc", ): de lege plek is een ingang
            args.pop()
        return Call(fn, args, named, line)


def parse(text):
    p = Parser(text)
    stmts = p.program()
    assign_keys(stmts)

    def place(sts):
        for st in sts:
            st.pos = None if isinstance(st, SubDef) else (p.cplaces if isinstance(st, Comment) else p.places).get(st.line)
            if isinstance(st, (SubDef, For)):
                place(st.body)
    place(stmts)
    return stmts


def anchor_key(st):
    """De sleutel van de box die @(x, y) van een regel plaatst: de box die de regel maakt (bij x = a * b de *, bij
    dac(0) = x de dac); None als de regel er geen heeft."""
    if isinstance(st, (Comment, Param, For)):
        return st.key
    if isinstance(st, (Assign, Bare)):
        return (st.key, ())
    if isinstance(st, Sink):
        return (st.key, (0,))
    return None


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


def print_stmt(st, indent=""):
    if isinstance(st, SubDef):
        body = "".join(print_stmt(b, indent + "    ") + "\n" for b in st.body)
        return f"{indent}sub {st.name}({', '.join(st.params)}) {{\n{body}}}"
    if isinstance(st, Comment):
        return indent + ("// " + st.text if st.text else "//")
    if isinstance(st, For):
        body = "".join(print_stmt(b, indent + "    ") + "\n" for b in st.body)
        return f"{indent}for {st.var} in {print_expr(st.lo)}..{print_expr(st.hi)} {{\n{body}{indent}}}"
    if isinstance(st, Return):
        return indent + ("return " + ", ".join("" if e is None else print_expr(e) for e in st.exprs).strip()).rstrip()
    return indent + _print_stmt(st)


def _print_stmt(st):
    if isinstance(st, Param):
        return f"param {st.name} = {print_expr(st.expr)}"
    if isinstance(st, Assign):
        return f"{', '.join(t or '' for t in st.targets).strip()} = {print_expr(st.expr)}"
    if isinstance(st, Sink):
        return f"{print_expr(st.call)} = {print_expr(st.expr)}"
    return print_expr(st.call)


def print_program(stmts):
    out = []
    for k, s in enumerate(stmts):
        out.append(print_stmt(s) + "\n")
        if isinstance(s, SubDef) and k + 1 < len(stmts):
            out.append("\n")
    return "".join(out)


# ---- tekst -> graph ----------------------------------------------------------------------------------------------------------
KEEP = ("pos", "w", "h", "val", "learn", "synced")             # wat een box van zijn oude versie overneemt


class Built:
    """Resultaat van text_to_graph: de graph, sleutel -> uid, uid -> regel (voor foutmeldingen), de nieuwe boxes (in het
    hoofdpatch) en de namen van subs die nergens gebruikt worden (die verdwijnen in de nodes)."""
    def __init__(self, graph, keys, lines, new, unused=()):
        self.graph, self.keys, self.lines, self.new, self.unused = graph, keys, lines, new, list(unused)


class _Shared:
    """Wat de builders van het hoofdpatch en van de subs delen."""
    def __init__(self, old_root, old_keys, defs):
        self.old_root = old_root or Graph()
        self.old_keys = old_keys or {}
        self.defs = defs                         # naam -> SubDef
        self.built = {}                          # naam -> Graph (de inhoud van de sub)
        self.stack = []
        self.keys = {}
        self.old_defs = {}                       # naam -> de oude inhoud (van de eerste subpatch-box met die naam)
        self.real = {k[1]: v for k, v in self.old_keys.items() if isinstance(k, tuple) and k[:1] == ("subname",)}
        alias = {v: k for k, v in self.real.items()}
        self.keys.update({("subname", k): v for k, v in self.real.items()})
        for _p, _g, n in walk_patchers(self.old_root):
            nm = sub_name(n)
            nm = alias.get(nm, nm)                     # de naam in de tekst (metro -> metro1: metro is een functie)
            if nm and nm not in self.old_defs:
                self.old_defs[nm] = n["sub"]

    def build(self, name, line):
        if name in self.built:
            return self.built[name]
        if name in self.stack:
            raise TextError(f"sub {name} gebruikt zichzelf", line)
        d = self.defs[name]
        self.stack.append(name)
        b = _Builder(self, self.old_defs.get(name), sub=name)
        b.boxing = getattr(self, "boxing", True)
        b.block = d.body
        b.loopvars = sub_params(d, getattr(self, "params", ()))
        for k, p in enumerate(d.params):
            uid = b.inlet(k, d.line)
            b.g.nodes[uid]["name"] = p
            b.env[p] = ("node", uid)
        for st in d.body:
            b.statement(st)
        g = b.finish()
        place_new(g, [u for u in b.new if TYPES[g.nodes[u]["type"]]["kind"] not in ("port", "comment")])
        place_ports(g, b.inlets, b.outlets, b.new)
        place_comments(g, b)
        if self.old_defs.get(name) is None:
            to_corner(g)
        apply_places(g, b)
        self.stack.pop()
        self.built[name] = g
        return g


class _Builder:
    def __init__(self, shared, old, sub=None):
        self.sh = shared
        self.old = old or Graph()
        self.sub = sub                       # de naam van de sub die hier gebouwd wordt, of None (hoofdpatch)
        self.g = Graph()
        self.g._next_uid = max(1, self.old._next_uid)
        self.lines, self.used, self.new = {}, set(), []
        self.env = {}                 # naam -> binding: ("node", uid) | ("out", uid, uitgang) | ("pend", naam, attr)
        self.wires = []               # (bron-waarde, doel-uid, ingang, regel)
        self.inlets, self.outlets = {}, {}   # nummer -> uid (alleen in een sub)
        self.assigned = set()                # uitgangen die al een waarde kregen
        self.cur, self.groups = None, []     # de boxes die elke regel maakt (om commentaar bij te plaatsen)
        self.comments = []                   # (uid, nummer van de regel eronder in groups)
        self.boxing = False                  # een expressie met meerdere nodes wordt een expressiebox (tekst -> nodes)
        self.loopvars = []                   # de loopvariabelen hier (in een loop-box)
        self.block = []                      # de regels van dit blok (om te zien welke namen een loop doorgeeft)
        self.placed = []                     # (plek, anker-uid, uids van de regel): @(x, y) achter een regel

    # -- boxes
    def make(self, spec, args, key, line):
        cand = self.sh.old_keys.get(key)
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
            if on.get("sub") is not None:
                n["sub"] = on["sub"]                         # voor de standen in deze subpatch-box (copy_def)
        self.g.nodes[uid] = n
        if self.cur is not None:
            self.cur.append(uid)
        if key is not None:
            self.sh.keys[key] = uid
        self.lines[uid] = line
        return uid

    def inlet(self, k, line):
        if k not in self.inlets:
            for j in range(k + 1):
                if j not in self.inlets:
                    self.inlets[j] = self.make(LOOKUP["inlet"], [float(j)], ("sub", self.sub, "in", j), line)
        return self.inlets[k]

    def outlet_port(self, k, line, name=None):
        if not self.sub:
            raise TextError("out(n) en return kunnen alleen in een sub", line)
        if k in self.assigned:
            raise TextError(f"uitgang {k} krijgt twee keer een waarde", line)
        self.assigned.add(k)
        for j in range(k + 1):                             # lagere nummers bestaan ook (open), anders schuift de telling
            if j not in self.outlets:
                self.outlets[j] = self.make(LOOKUP["outlet"], [float(j)], ("sub", self.sub, "out", j), line)
        uid = self.outlets[k]
        if name:
            self.g.nodes[uid]["name"] = name
        return uid

    # -- waarden
    def value(self, e):
        """("lit", v) | ("str", s) | ("node", uid) | ("out", uid, uitgang) | ("pend", naam, attr) | ("blk", waarde)."""
        if self.boxing and isinstance(e, (Call, Op, Member)):
            b = self.boxed(e)
            if b is not None:
                return b
        if isinstance(e, Num):
            return ("lit", e.v)
        if isinstance(e, Str):
            return ("str", e.s)
        if isinstance(e, Name):
            if e.name in self.loopvars:                    # loopvariabele: een vast getal per kopie
                return ("sym", Name(e.name))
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
            fn = e.fn.lower()
            if fn == "blk":
                if len(e.args) != 1 or e.args[0] is None or e.named:
                    raise TextError("blk(x) heeft precies een ingang", e.line)
                v = self.value(e.args[0])
                if v[0] not in ("node", "out", "pend"):
                    raise TextError("blk() werkt alleen op een draad", e.line)
                return ("blk", v)
            if fn == "in" and e.fn not in self.sh.defs:
                if not self.sub:
                    raise TextError("in(n) kan alleen in een sub", e.line)
                if len(e.args) != 1 or not isinstance(e.args[0], Num) or e.args[0].v != int(e.args[0].v) or e.args[0].v < 0:
                    raise TextError("in(n): n is het nummer van de ingang (0, 1, ...)", e.line)
                return ("node", self.inlet(int(e.args[0].v), e.line))
            return ("node", self.call(e))
        if isinstance(e, Op):
            vals = [self.value(o) for o in e.operands]
            if e.op in FOLD and all(v[0] == "lit" for v in vals):
                try:
                    r = FOLD[e.op](vals[0][1], vals[1][1])
                except (ZeroDivisionError, ValueError):
                    raise TextError("delen door 0", e.line)
                return ("lit", r)
            if all(v[0] in ("lit", "sym") for v in vals) and (e.op in SYMOPS or e.op == "u-"):
                return ("sym", Op(e.op, [Num(v[1]) if v[0] == "lit" else v[1] for v in vals]))   # rekenen met i: argument
            name = "?" if e.op == "?:" else (e.op if e.op in BINARY else UNARY[e.op[1]])
            spec = LOOKUP[name]
            return ("node", self.node_from(spec, [(o, v) for o, v in zip(e.operands, vals)], {}, e))
        raise TextError("onbekende expressie", e.line)

    def boxed(self, e):
        """De grootste expressie vanaf e met meerdere nodes als een expressiebox, of None. Wat er niet in mag (een naam,
        een bedieningsbox, een subpatch, blk(), in(n), ...) wordt een pin met een draad van buiten."""
        def blk(x):                                         # blk(...) direct op een ingang: die node blijft los
            return isinstance(x, Call) and x.fn.lower() == "blk"

        def conv(x):
            if x is None or isinstance(x, (Num, Str)):
                return x
            if isinstance(x, Call) and any(blk(a) for a in list(x.args) + list(x.named.values())) or \
                    isinstance(x, Op) and any(blk(o) for o in x.operands):
                return _Ext(x)
            if isinstance(x, Name):
                return x if x.name in self.loopvars else _Ext(x)
            if isinstance(x, Call):
                fn = x.fn.lower()
                spec = FUNCS.get(fn)
                if x.fn in self.sh.defs or fn in ("in", "out", "blk") or spec is None or not expr_ok(spec):
                    return _Ext(x)
                c = Call(x.fn, [None if a is None else conv(a) for a in x.args], {k: conv(v) for k, v in x.named.items()}, x.line)
                args, pins = _pin_args(c, spec)
                if any(isinstance(a, _Ext) and i not in pins for i, a in enumerate(args)) \
                        or any(isinstance(v, _Ext) for v in c.named.values()):
                    return _Ext(x)                         # een draad waar geen pin kan: de gewone weg (en zijn melding)
                return c
            if isinstance(x, Op):
                ops = [conv(o) for o in x.operands]
                if any(isinstance(o, _Ext) for o in ops):   # een draad op een operator: de functievorm (add(, 5))
                    name = "?" if x.op == "?:" else (x.op if x.op in BINARY else UNARY[x.op[1]])
                    return Call(text_name(LOOKUP[name]), ops, {}, x.line)
                return Op(x.op, ops, x.line)
            if isinstance(x, Member) and isinstance(x.base, Call):
                b = conv(x.base)
                if not isinstance(b, _Ext):
                    return Member(b, x.attr, x.line)
            return _Ext(x)

        def fixed(x):                                       # wordt een getal (argument), geen node
            return isinstance(x, Num) or (isinstance(x, Name) and x.name in self.loopvars) or \
                (isinstance(x, Op) and (x.op in FOLD or x.op == "u-") and all(fixed(o) for o in x.operands))

        def count(x):
            if isinstance(x, Call):
                return 1 + sum(count(a) for a in x.args if a is not None) + sum(count(v) for v in x.named.values())
            if isinstance(x, Op):
                return (0 if fixed(x) else 1) + sum(count(o) for o in x.operands)
            if isinstance(x, Member):
                return count(x.base)
            return 0
        t = conv(e)
        if isinstance(t, _Ext) or count(t) < 2:
            return None
        text = print_expr(_strip_ext(t))
        try:
            sub = expr_graph(text, self.loopvars)
        except TextError as err:
            raise TextError(err.args[0], e.line)
        uid = self.make(EXPR, [text], e.key, e.line)
        self.g.nodes[uid]["sub"] = sub
        for k, a in enumerate(_pin_order(t)):
            if isinstance(a, _Ext):
                v = self.value(a.e)
                if v[0] in ("lit", "sym"):
                    v = ("node", self.make(LOOKUP["const"], [self.num(v)], a.e.key, a.line))
                elif v[0] == "str":
                    raise TextError("tekst kan niet als ingang", a.line)
                self.wires.append((v, uid, k, a.line))
        return ("node", uid)

    @staticmethod
    def num(v):
        """Een getal of een uitdrukking in loopvariabelen als argument van een box."""
        return v[1] if v[0] == "lit" else {"expr": print_expr(v[1]).replace(" ", "")}

    def outlet(self, uid, attr, line):
        n = self.g.nodes[uid]
        spec = TYPES[n["type"]]
        k = n_outlets_of(n, spec)
        if isinstance(attr, int):
            if not 0 <= attr < k:
                raise TextError(f"{self.fn_name(n)} heeft {k} uitgang(en)", line)
            return attr
        names = out_names(n)
        if attr not in names:
            known = [x for x in names if x]
            raise TextError(f"{self.fn_name(n)} heeft geen uitgang '{attr}'" + (f" (wel: {', '.join(known)})" if known else ""), line)
        return names.index(attr)

    @staticmethod
    def fn_name(n):
        sp = TYPES[n["type"]]
        return sub_name(n) or "subpatch" if sp["kind"] == "sub" else text_name(sp)

    # -- een box uit een aanroep
    def call(self, e, first=None):
        if e.fn in self.sh.defs:
            return self.instance(e, first)
        fn = e.fn.lower()
        if fn in ("in", "out", "blk"):
            raise TextError(f"{fn}(...) kan hier niet", e.line)
        spec = FUNCS.get(fn)
        if spec is None:
            raise TextError(f"onbekende functie '{e.fn}'", e.line)
        if spec["name"] in OLD_NOTE:                         # midi.gate/pitch/vel: nu een uitgang van midi.note
            raise TextError(f"{spec['name']} is nu een uitgang van midi.note: gate, pitch, vel = midi.note(ch)", e.line)
        args = list(e.args)
        if first is not None:                              # F(...) = x: x gaat naar de eerste ingang (na de tekstargumenten)
            k = 0
            while k < len(args) and isinstance(args[k], Str):
                k += 1
            args.insert(k, first)
        pairs = [(a, None if a is None else self.value(a)) for a in args]
        named = {k: (v, self.value(v)) for k, v in e.named.items()}
        return self.node_from(spec, pairs, named, e)

    def instance(self, e, first=None):
        """Een aanroep van een sub: een subpatch-box met (een kopie van) de inhoud van de sub."""
        name = e.fn
        defg = self.sh.build(name, e.line)
        params = self.sh.defs[name].params
        n_in = len(ports_of(defg, "inlet"))
        args = ([first] if first is not None else []) + list(e.args)
        if len(args) > n_in:
            raise TextError(f"{name} heeft {n_in} ingang(en)", e.line)
        ins = [(a, None if a is None else self.value(a)) for a in args] + [(None, None)] * (n_in - len(args))
        values = {}
        for k, v in e.named.items():
            if k not in params:                                # geen ingang: een parameter van deze subpatch-box
                pv = self.value(v)
                if pv[0] not in ("lit", "sym"):
                    raise TextError(f"{name}: {k} is een parameter, die krijgt een vaste waarde", e.line)
                values[k] = self.num(pv)
                continue
            i = params.index(k)
            if ins[i][1] is not None:
                raise TextError(f"ingang '{k}' staat er twee keer", e.line)
            ins[i] = (v, self.value(v))
        uid = self.make(LOOKUP["patcher"], [self.sh.real.get(name, name)], e.key, e.line)
        node = self.g.nodes[uid]
        node.setdefault("sub", Graph())
        copy_def(defg, node)
        if values:
            node["params"] = values
        else:
            node.pop("params", None)
        for i, (ex, v) in enumerate(ins):
            if v is None:
                continue
            if v[0] == "str":
                raise TextError(f"{name}: tekst kan niet als ingang", e.line)
            if v[0] in ("lit", "sym"):
                cu = self.make(LOOKUP["const"], [self.num(v)], ex.key, ex.line)
                v = ("node", cu)
            self.wires.append((v, uid, i, ex.line if ex is not None else e.line))
        return uid

    def node_from(self, spec, pairs, named, e):
        line = e.line
        kind, role = spec["kind"], mc_role(spec)
        tn = text_name(spec)
        if kind in ("sub", "port"):
            raise TextError(f"{tn}: schrijf een subpatch als sub naam(...) {{ }}, in(n) en out(n) = x", line)
        if spec is SYSEX_TEXT:                             # midi.sysexout("abc", , 65, x): tekst, vaste bytes en ingangen door elkaar
            if named:
                raise TextError("midi.sysexout: geen ingangen bij naam", line)
            args, wires = [], []
            for ex, v in pairs:
                if v is not None and v[0] == "str":
                    args.append(v[1])
                elif v is not None and v[0] in ("lit", "sym"):
                    args.append(self.num(v))
                else:
                    if v is not None:
                        wires.append((sum(1 for a in args if a is None), ex, v))
                    args.append(None)
            err = macro_error(spec, args)
            if err:
                raise TextError(err, line)
            uid = self.make(spec, args, e.key, line)
            for i, ex, v in wires:
                self.wires.append((v, uid, i, ex.line if ex is not None else line))
            return uid
        strs = []
        while pairs and pairs[0][1] is not None and pairs[0][1][0] == "str":
            strs.append(pairs.pop(0)[1][1])
        if strs and not spec["strs"]:
            raise TextError(f"{tn} heeft geen tekstargumenten", line)
        if any(v is not None and v[0] == "str" for _, v in pairs):
            raise TextError(f"{tn}: tekst (\"...\") alleen vooraan", line)
        inputs = spec["inputs"]
        if spec is BANK:                                   # bank("seq", 8, a, b): grootte, dan de ingangen (de rest open)
            if named:
                raise TextError("bank: geen ingangen bij naam", line)
            size = pairs[0][1] if pairs else None
            if size is None or size[0] != "lit" or size[1] != int(size[1]) or not 1 <= size[1] <= BANK_MAX:
                raise TextError(f"bank: eerst de naam en de grootte (1 t/m {BANK_MAX}), bijv. bank(\"seq\", 8, a, b)", line)
            n_in = int(size[1])
            if len(pairs) - 1 > n_in:
                raise TextError(f"bank: {n_in} plekken, maar {len(pairs) - 1} ingangen", line)
            ins, rest = pairs[1:], []
        elif role == "combine":
            n_in = len(pairs)
            if not 1 <= n_in <= 16:
                raise TextError("mc.combine: 1 t/m 16 ingangen", line)
            ins, rest = pairs, []
        else:
            n_in = len(inputs)
            ins, rest = pairs[:n_in], pairs[n_in:]
        ins = ins + [(None, None)] * (n_in - len(ins))
        for k, (ex, v) in named.items():                   # ingangen bij naam
            idx = next((i for i, inp in enumerate(inputs) if inp["name"] == k), None) if role != "combine" else None
            if idx is None:
                raise TextError(f"{tn} heeft geen ingang '{k}'", line)
            if ins[idx][1] is not None:
                raise TextError(f"ingang '{k}' staat er twee keer", line)
            ins[idx] = (ex, v)
        nums = []                                          # getallen achter de ingangen: imm en nums, of de kanalen
        for ex, v in rest:
            if v is None or v[0] not in ("lit", "sym"):
                raise TextError(f"{tn} heeft {n_in} ingang(en); daarna komen alleen getallen", line)
            nums.append(self.num(v))
        args = list(strs)
        lits, consts = {}, []
        for i, (ex, v) in enumerate(ins):
            if v is None:
                continue
            if v[0] in ("lit", "sym"):
                if role is None and spec is not BANK and inputs[i]["arg"]:
                    lits[i] = self.num(v)
                elif not spec.get("hidden_inputs"):
                    consts.append((i, ex, self.num(v)))             # een getal op een ingang zonder argument: een const-box
            elif spec.get("hidden_inputs"):
                raise TextError(f"{tn}: {inputs[i]['name']} moet een getal zijn", line)
        if role == "combine":
            args = [float(n_in)]
            if nums:
                raise TextError("mc.combine: alleen ingangen", line)
        elif spec is BANK:
            args += [float(n_in)]
        elif spec is LOOKUP_NODE:                          # lookup(idx, 4, 5, 8, 3): de waarden achter de ingang
            args += nums
        elif role is not None:
            args += nums
        else:
            slots = arg_slots(spec)
            last = max([k for k, i in enumerate(slots) if i in lits], default=-1)
            if nums:
                last = len(slots) - 1
            for k in range(last + 1):
                i = slots[k]
                args.append(lits.get(i))                   # None: een lege plek (de ingang houdt zijn pin)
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
            if v is not None and v[0] not in ("lit", "str", "sym"):
                self.wires.append((v, uid, i, ex.line if ex is not None else line))
        return uid

    def port_value(self, ex, line):
        """De waarde voor een outlet: een getal wordt een const-box."""
        v = self.value(ex)
        if v[0] in ("lit", "sym"):
            v = ("node", self.make(LOOKUP["const"], [self.num(v)], ex.key, ex.line))
        elif v[0] == "str":
            raise TextError("tekst kan niet naar een uitgang", line)
        elif v[0] == "blk":
            raise TextError("blk() kan niet naar een uitgang van een sub", line)
        return v

    # -- regels
    def statement(self, st):
        n0 = len(self.groups)
        self._statement(st)
        if getattr(st, "pos", None) is None:
            return
        if isinstance(st, Comment):
            uids = [self.sh.keys.get(st.key)]
        else:
            uids = list(self.groups[n0]) if len(self.groups) > n0 else []
        k = anchor_key(st)
        anchor = self.sh.keys.get(k) if k is not None else None
        if anchor not in uids:
            anchor = uids[-1] if uids else None
        if anchor is not None:
            self.placed.append((st.pos, anchor, [u for u in uids if u is not None]))

    def _statement(self, st):
        if isinstance(st, Comment):
            self.cur = None
            uid = self.make(COMMENT, [st.text] if st.text else [], st.key, st.line)
            self.comments.append((uid, len(self.groups)))
            return
        self.cur = []
        self.groups.append(self.cur)
        if isinstance(st, For):
            self.forloop(st)
            return
        if isinstance(st, Return):
            if not self.sub:
                raise TextError("return kan alleen in een sub", st.line)
            for k, ex in enumerate(st.exprs):
                if ex is None:
                    self.outlet_port(k, st.line)
                    continue
                v = self.port_value(ex, st.line)
                o = self.outlet_port(k, st.line, ex.name if isinstance(ex, Name) else None)
                self.wires.append((v, o, 0, st.line))
            return
        if isinstance(st, Param):
            v = self.value(st.expr)
            if v[0] not in ("lit", "sym"):
                raise TextError(f"param {st.name}: een vaste waarde (getallen, andere parameters, samplerate, + - * /)", st.line)
            if any(TYPES[n["type"]]["kind"] == "param" and n["args"][:1] == [st.name] for n in self.g.nodes.values()):
                raise TextError(f"parameter '{st.name}' staat er twee keer", st.line)
            self.make(PARAM, [st.name, self.num(v)], st.key, st.line)
            if st.name not in self.loopvars:                   # vanaf hier (en in een sub) een vast getal
                self.loopvars.append(st.name)
            return
        if isinstance(st, Assign):
            for t in st.targets:
                if t is not None and t in self.loopvars:
                    raise TextError(f"'{t}' is een parameter of loopvariabele: die krijgt hier geen waarde", st.line)
            if len(st.targets) == 1:
                t = st.targets[0]
                v = self.value(st.expr)
                made = v[0] in ("lit", "sym")
                if made:
                    v = ("node", self.make(LOOKUP["const"], [self.num(v)], st.expr.key, st.line))
                elif v[0] in ("str", "blk"):
                    raise TextError("blk() en tekst kunnen alleen als ingang" if v[0] == "blk" else "tekst kan niet in een naam",
                                    st.line)
                if v[0] == "node" and (made or isinstance(st.expr, (Num, Call, Op, Member))) and \
                        TYPES[self.g.nodes[v[1]]["type"]]["kind"] != "port":      # een box die op deze regel ontstaat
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
            if st.call.fn.lower() == "out" and st.call.fn not in self.sh.defs:
                c = st.call
                if len(c.args) != 1 or not isinstance(c.args[0], Num) or c.args[0].v != int(c.args[0].v) or c.args[0].v < 0:
                    raise TextError("out(n) = x: n is het nummer van de uitgang (0, 1, ...)", st.line)
                v = self.port_value(st.expr, st.line)
                o = self.outlet_port(int(c.args[0].v), st.line)
                self.wires.append((v, o, 0, st.line))
                return
            self.call(st.call, first=st.expr)
            return
        self.call(st.call)

    def forloop(self, st):
        """for i in a..b { }: een loop-box. Namen van buiten die de loop leest worden inlets; namen die hij een waarde geeft
        en die erbuiten bestaan of gebruikt worden, outlets (met dezelfde naam: doorgeven naar de volgende kopie)."""
        rng = []
        for ex in (st.lo, st.hi):
            v = self.value(ex)
            if v[0] not in ("lit", "sym"):
                raise TextError("for: van en tot zijn vaste getallen (of rekenen met een loopvariabele)", st.line)
            rng.append(float(v[1]) if v[0] == "lit" else self.num(v))
        if st.var in self.loopvars:
            raise TextError(f"loopvariabele '{st.var}' wordt al gebruikt", st.line)
        if all(isinstance(x, float) for x in rng) and rng[1] - rng[0] > MAX_LOOP:
            raise TextError(f"for: hoogstens {MAX_LOOP} keer", st.line)
        rest = [x for x in self.block if x is not st]
        known = set(self.env) | {t for x in rest if isinstance(x, Assign) for t in x.targets if t}   # namen van dit blok
        ins = [n for n in first_reads(st.body, set(self.loopvars) | {st.var}) if n in known]
        later = set(reads(rest))
        outs = [n for n in assigns(st.body) if n in known or n in later]
        cand = self.sh.old_keys.get(st.key)
        on = self.old.nodes.get(cand) if cand is not None else None
        old_body = on["sub"] if on is not None and on["type"] == LOOP["id"] and on.get("sub") is not None else None
        child = _Builder(self.sh, old_body)
        child.loopvars, child.block, child.boxing = self.loopvars + [st.var], st.body, self.boxing
        for k, name in enumerate(ins):
            u = child.make(LOOKUP["inlet"], [name, float(k)], st.key + ("in", name), st.line)
            child.inlets[k] = u
            child.env[name] = ("node", u)
        for s2 in st.body:
            child.statement(s2)
        for j, name in enumerate(outs):
            o = child.make(LOOKUP["outlet"], [name, float(j)], st.key + ("out", name), st.line)
            child.outlets[j] = o
            child.wires.append((child.env[name], o, 0, st.line))
        body = child.finish()
        place_new(body, [u for u in child.new if TYPES[body.nodes[u]["type"]]["kind"] not in ("port", "comment")])
        place_loop_ports(body, child.inlets, child.outlets, child.new)
        place_comments(body, child)
        if old_body is None:
            to_corner(body)
        apply_places(body, child)
        self.cur = self.groups[-1]
        uid = self.make(LOOP, [st.var] + rng, st.key, st.line)
        self.g.nodes[uid]["sub"] = body
        for k, name in enumerate(ins):
            self.wires.append((self.value(Name(name, st.line)), uid, k, st.line))
        for j, name in enumerate(outs):
            self.env[name] = ("out", uid, j)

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
                raise TextError(f"{self.fn_name(n)} heeft geen uitgang", line)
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
        kind = {u: TYPES[n["type"]]["kind"] for u, n in g.nodes.items()}
        want = {l for l in forward if kind[l[0]] in ("op", "mc") and kind[l[1]] in ("op", "mc") and not delay_late(g, l)}
        edge = {l for l in forward if kind[l[0]] in ("sub", "port", "loop", "expr") or kind[l[1]] in ("sub", "port", "loop", "expr")}
        try:
            g.fixed_delays = set()
            if _delayed(g) != want:
                g.fixed_delays = set(want)
                if _delayed(g) != want:
                    raise TextError("de volgorde van de regels geeft een lus die niet klopt")
        except GraphError as e:
            raise TextError(str(e), self.lines.get(e.uid))
        g.fixed_delays |= edge                              # de analyse van de platte graph ziet ze (flatten)
        return g


# ---- welke namen een stuk tekst leest en een waarde geeft (voor de in- en uitgangen van een loop) ---------------------------
def expr_reads(e, out):
    if e is None:
        return out
    if isinstance(e, Name):
        out.append(e.name)
    elif isinstance(e, Member):
        expr_reads(e.base, out)
    elif isinstance(e, Call):
        for a in list(e.args) + list(e.named.values()):
            expr_reads(a, out)
    elif isinstance(e, Op):
        for o in e.operands:
            expr_reads(o, out)
    return out


def stmt_exprs(st):
    if isinstance(st, Assign):
        return [st.expr]
    if isinstance(st, Sink):
        return [st.call, st.expr]
    if isinstance(st, Bare):
        return [st.call]
    if isinstance(st, Return):
        return list(st.exprs)
    if isinstance(st, For):
        return [st.lo, st.hi]
    return []


def sub_params(d, outer=()):
    """De parameternamen in sub d: die van het hoofdpatch, plus elke naam die de sub leest zonder dat hij er een waarde
    krijgt (geen ingang, geen naam = ..., geen loopvariabele, geen node): de subpatch-box geeft hem (echo(x, time_ms: 6))."""
    known = set(d.params) | set(assigns(d.body)) | set(loop_vars_in(d.body))
    out = list(outer)
    for nm in reads(d.body):
        if nm not in known and nm not in out and LOOKUP.get(nm.lower()) is None:
            out.append(nm)
    return out


def loop_vars_in(stmts):
    out = []
    for st in stmts:
        if isinstance(st, For):
            out += [st.var] + loop_vars_in(st.body)
    return out


def reads(stmts):
    out = []
    for st in stmts:
        for e in stmt_exprs(st):
            expr_reads(e, out)
        if isinstance(st, For):
            out += reads(st.body)
    return out


def assigns(stmts):
    out = []
    for st in stmts:
        names = [t for t in st.targets if t] if isinstance(st, Assign) else assigns(st.body) if isinstance(st, For) else []
        out += [n for n in names if n not in out]
    return out


def first_reads(stmts, skip):
    """Namen die gelezen worden voordat ze hier een waarde krijgen (op volgorde)."""
    done, out = set(), []
    for st in stmts:
        r = []
        for e in stmt_exprs(st):
            expr_reads(e, r)
        if isinstance(st, For):
            r += first_reads(st.body, skip | {st.var})
        out += [n for n in r if n not in done and n not in skip and n not in out]
        done |= set(assigns([st]))
    return out


def out_names(n):
    """De namen van de uitgangen van een box (None = zonder naam, alleen [nummer])."""
    sp = TYPES[n["type"]]
    if sp["kind"] == "sub":
        return [n["sub"].nodes[o].get("name") for o in ports_of(n["sub"], "outlet")]
    if sp["kind"] == "expr":                             # de namen van de buitenste aanroep (bij meer dan een uitgang)
        sub, outs = n["sub"], ports_of(n["sub"], "outlet")
        srcs = {l[0] for l in sub.links if l[1] in outs}
        src = next(iter(srcs)) if len(srcs) == 1 else None
        if len(outs) > 1 and src is not None and TYPES[sub.nodes[src]["type"]]["kind"] != "port":
            return [o["name"] for o in TYPES[sub.nodes[src]["type"]]["outs"]]
        return [None] * len(outs)
    return [o["name"] for o in sp["outs"]]


def _delayed(g):
    return set(g.analyze().broken)


def text_to_graph(text, old=None, old_keys=None, boxes=True):
    """Leest de tekst. old/old_keys: de vorige graph en zijn sleutels (uit graph_to_text of een vorige text_to_graph),
    zodat boxes hun uid, plek, stand en MIDI-learn houden. boxes: een expressie met meerdere nodes wordt een expressiebox
    (False: losse boxes). Gooit TextError."""
    stmts = parse(text)
    defs, main = {}, []
    for st in stmts:
        if isinstance(st, SubDef):
            if st.name in defs:
                raise TextError(f"sub {st.name} staat er twee keer", st.line)
            defs[st.name] = st
        elif isinstance(st, Return):
            raise TextError("return kan alleen in een sub", st.line)
        else:
            main.append(st)
    sh = _Shared(old, old_keys, defs)
    sh.boxing = boxes
    sh.params = [st.name for st in main if isinstance(st, Param)] + list(SYSTEM_CONSTS)
    b = _Builder(sh, old)
    b.boxing = boxes
    b.loopvars = list(sh.params)
    b.block = main
    for st in main:
        b.statement(st)
    g = b.finish()
    place_new(g, [u for u in b.new if TYPES[g.nodes[u]["type"]]["kind"] != "comment"])
    place_comments(g, b)
    apply_places(g, b)
    flat_check(g)
    return Built(g, sh.keys, b.lines, b.new, [n for n in defs if n not in sh.built])


def apply_places(g, b):
    """@(x, y) achter een regel: de box van die regel komt daar, de andere boxes van de regel schuiven even ver mee."""
    for (x, y), anchor, uids in b.placed:
        if anchor not in g.nodes:
            continue
        ax, ay = g.nodes[anchor]["pos"]
        dx, dy = x - ax, y - ay
        if dx or dy:
            for u in uids:
                if u in g.nodes:
                    px, py = g.nodes[u]["pos"]
                    g.nodes[u]["pos"] = (px + dx, py + dy)


def flat_check(g):
    """Een lus van alleen z's (ook door subpatches heen) is een fout in de tekst."""
    try:
        flatten(g)[0].analyze()
    except GraphError as e:
        raise TextError(str(e))


def place_ports(g, inlets, outlets, new):
    """In- en uitgangen van een nieuwe sub: inlets bovenaan, outlets onderaan, van links naar rechts op nummer (de
    volgorde van links naar rechts bepaalt welke ingang welke is). Bestaande poorten schuiven alleen op als de volgorde
    anders niet klopt."""
    for ports, top in ((inlets, True), (outlets, False)):
        if not ports:
            continue
        others = [n["pos"] for u, n in g.nodes.items() if TYPES[n["type"]]["kind"] not in ("port", "comment")]
        y = min((p[1] for p in others), default=70) - 60 if top else max((p[1] for p in others), default=0) + 80
        prev = None
        for k in sorted(ports):
            u = ports[k]
            x, yy = g.nodes[u]["pos"] if u not in new else (40 + 140 * k, y)
            if prev is not None and x <= prev:
                x = prev + 100
            g.nodes[u]["pos"] = (x, yy)
            prev = x


def place_comments(g, b):
    """Een nieuwe commentaarbox komt boven de bovenste box van de regel eronder (meer commentaar: op een stapel)."""
    new = set(b.new)
    stacks = {}
    for uid, k in b.comments:
        stacks.setdefault(next((j for j in range(k, len(b.groups)) if b.groups[j]), None), []).append(uid)
    bottom = max((n["pos"][1] for n in g.nodes.values() if TYPES[n["type"]]["kind"] != "comment"), default=0) + 60
    for j, uids in stacks.items():
        if j is None:
            ax, ay = 40, bottom + 30 * len(uids)
        else:
            ax, ay = min((g.nodes[u]["pos"] for u in b.groups[j]), key=lambda p: (p[1], p[0]))
        for i, uid in enumerate(uids):
            if uid in new:
                g.nodes[uid]["pos"] = (ax, ay - 30 * (len(uids) - i))


def to_corner(g):
    """Een nieuwe inhoud (sub of loop) begint linksboven."""
    if not g.nodes:
        return
    x0 = min(n["pos"][0] for n in g.nodes.values())
    y0 = min(n["pos"][1] for n in g.nodes.values())
    for n in g.nodes.values():
        n["pos"] = (n["pos"][0] - x0 + 20, n["pos"][1] - y0 + 10)


def place_loop_ports(g, inlets, outlets, new):
    """Nieuwe in- en uitgangen van een loop: rechts naast de bestaande (die houden hun plek, en dus hun nummer)."""
    for ports, top in ((inlets, True), (outlets, False)):
        others = [n["pos"] for u, n in g.nodes.items() if TYPES[n["type"]]["kind"] not in ("port", "comment")]
        y = min((p[1] for p in others), default=70) - 60 if top else max((p[1] for p in others), default=0) + 80
        old = [g.nodes[u]["pos"][0] for u in ports.values() if u not in new]
        x = max(old, default=-100) + 140
        for k in sorted(ports):
            u = ports[k]
            if u in new:
                g.nodes[u]["pos"] = (max(40, x), y)
                x = max(40, x) + 140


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
    s = re.sub(r"[^A-Za-z0-9_]", "", s or "")
    return s if s and not s[0].isdigit() else "x" + s


ORDERED = ("op", "mc", "delay", "sub", "loop")                 # boxes met een plek in de volgorde (een subpatch als geheel)


def _levels(root):
    """Volgorde en vertraagde draden per graph: het hoofdpatch en de eerste subpatch-box van elke naam. De platte graph
    (zoals de MCU hem krijgt) bepaalt welke draden een sample vertraagd zijn; een subpatch staat op een plek in de volgorde.
    Geeft ({id(graph): (volgorde, vertraagde draden)}, [(naam of None, inhoud, eerste box)])."""
    prov = {}
    flat, _owner = flatten(root, prov)
    an = flat.analyze()
    fpos = {u: k for k, u in enumerate(an.order)}
    delayed = {}
    for fl, path in prov.items():
        if fl in an.broken:
            for gid, l in path:
                delayed.setdefault(gid, set()).add(l)
    info, defs, seen = {}, [], set()

    def first_pos(G, base):
        out = []
        for u, n in G.nodes.items():
            f = u if base is None else (base + 1) * FLAT_BASE + u
            if n.get("sub") is not None:                       # een loop: de eerste kopie
                out += first_pos(n["sub"], f * LOOP_MUL if TYPES[n["type"]]["kind"] == "loop" else f)
            elif f in fpos:
                out.append(fpos[f])
        return out

    def visit(G, base):
        fid = (lambda u: u) if base is None else (lambda u: (base + 1) * FLAT_BASE + u)
        kind = {u: TYPES[n["type"]]["kind"] for u, n in G.nodes.items()}
        key = {}
        for u, n in G.nodes.items():
            if kind[u] == "sub":
                key[u] = min(first_pos(n["sub"], fid(u)), default=10 ** 12)
            elif kind[u] == "loop":
                key[u] = min(first_pos(n["sub"], fid(u) * LOOP_MUL), default=10 ** 12)
            elif kind[u] in ORDERED:
                key[u] = fpos.get(fid(u), 10 ** 12)
        bad = delayed.get(id(G), set())
        succ, indeg = {u: [] for u in key}, {u: 0 for u in key}
        for l in G.links:
            s, d = l[0], l[1]
            if s in key and d in key and s != d and l not in bad and l not in G.block_delays and not delay_late(G, l) \
                    and kind[s] != "delay" and kind[d] != "delay":
                succ[s].append(d)
                indeg[d] += 1
        heap = [(key[u], u) for u in key if indeg[u] == 0]
        heapq.heapify(heap)
        order, left = [], set(key)
        while left:
            if not heap:                                    # een lus zonder vertraging door een subpatch: kan niet als tekst
                u = min(left, key=lambda u: (key[u], u))
                indeg[u] = 0
                heap = [(key[u], u)]
            _k, u = heapq.heappop(heap)
            if u not in left:
                continue
            left.discard(u)
            order.append(u)
            for d in succ[u]:
                indeg[d] -= 1
                if indeg[d] == 0 and d in left:
                    heapq.heappush(heap, (key[d], d))
        pos = {u: k for k, u in enumerate(order)}
        broken = set(bad) | {l for l in G.links if l[0] in pos and l[1] in pos and pos[l[0]] >= pos[l[1]]
                             and kind[l[0]] != "delay" and kind[l[1]] != "delay" and not delay_late(G, l)
                             and l not in G.block_delays}
        info[id(G)] = (order, broken)
        for u in sorted(G.nodes):
            n = G.nodes[u]
            if n.get("sub") is None:
                continue
            if kind[u] == "loop":                              # de inhoud van een loop: zoals de eerste kopie
                visit(n["sub"], fid(u) * LOOP_MUL)
                continue
            nm = sub_name(n)
            ident = nm if nm else ("anon", id(n["sub"]))
            if ident in seen:
                continue
            seen.add(ident)
            defs.append((nm, n["sub"], n))
            visit(n["sub"], fid(u))
    visit(root, None)
    return info, defs


def arg_ast(a):
    """Een argument als expressie: een getal, of een uitdrukking in loopvariabelen (i + 2)."""
    if is_expr(a):
        p = Parser(a["expr"])
        return p.expr()
    return Num(a)


class _Gen:
    def __init__(self, g, level, defname, info=None, taken=None):
        self.g = g
        self.info = info or {}
        self.order, self.broken = level
        self.defname = defname                           # id(inhoud van een subpatch-box) -> naam van de sub
        self.pos = {u: k for k, u in enumerate(self.order)}
        self.out = {}
        self.inp = {}
        for l in g.links:
            self.out.setdefault(l[0], []).append(l)
            self.inp[(l[1], l[2])] = l
        self.inline = {u for u in g.nodes if self._can_inline(u)}
        self.names = {}                                  # uid -> naam, of [naam per uitgang]
        self.taken = set() if taken is None else taken   # een loop deelt de namen met het blok eromheen

    def spec(self, u):
        return TYPES[self.g.nodes[u]["type"]]

    def _can_inline(self, u):
        n, sp = self.g.nodes[u], self.spec(u)
        if sp.get("widget") or sp.get("viewer") or n.get("name") or sp["kind"] in ("port", "loop", "param"):
            return False
        links = self.out.get(u, [])
        if len(links) != 1:
            return False
        link = links[0]
        grp = n.get("_expr")                             # een losse box is een eigen regel: alleen nodes uit dezelfde
        if grp is None or self.g.nodes[link[1]].get("_expr") != grp:   # expressiebox komen samen op een regel
            return False
        if link in self.g.block_delays or link in self.broken:
            return False
        d, slot = link[1], link[2]
        dsp = self.spec(d)
        if dsp["kind"] == "loop":                        # wat een loop leest heeft een naam
            return False
        if sp["kind"] == "const":
            if dsp["kind"] in ("sub", "port"):
                return True
            return not (mc_role(dsp) is None and dsp["inputs"][slot]["arg"]) and not dsp.get("hidden_inputs")
        if sp["kind"] in ("op", "mc", "sub"):
            no_late_in = not any(l in self.broken for l in self.g.links if l[1] == u)
            if dsp["kind"] == "port":                    # in return: de box komt aan het eind van de sub
                return no_late_in
            return dsp["kind"] in ("op", "mc", "sub") and d in self.pos and self.pos[u] < self.pos[d] and no_late_in
        return True                                      # z, mc.combine, mc.split: de plek maakt niet uit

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

    def free(self, n):
        return n and IDENT.fullmatch(n) and n not in self.taken and n not in KEYWORDS and n not in PREFIXES

    def stem(self, u):
        sp = self.spec(u)
        if sp["kind"] == "const":
            return "c"
        if sp["kind"] == "sub":
            return self.defname[id(self.g.nodes[u]["sub"])]
        if sp["kind"] == "loop":
            return "uit"
        return text_name(sp).split(".")[-1]

    def name_of(self, u):
        if u in self.names:
            return self.names[u]
        sp, n = self.spec(u), self.g.nodes[u]
        if sp["kind"] == "loop":                         # de namen van de outlets (die de loop een waarde geeft)
            body = n["sub"]
            ins = {port_name(body, i): k for k, i in enumerate(ports_of(body, "inlet"))}
            names = []
            for o in ports_of(body, "outlet"):
                pn = port_name(body, o)
                link = self.inp.get((u, ins[pn])) if pn in ins else None
                src = link[0] if link else None
                if src is not None and all(l[1] == u for l in self.out.get(src, [])) and \
                        n_outlets_of(self.g.nodes[src], self.spec(src)) == 1 and src not in self.names \
                        and not self.g.nodes[src].get("name") and self.free(pn):
                    self.names[src] = pn                # doorgeven: wat erin gaat heet zoals de poort (mix = 0)
                    names.append(self._take(pn))
                elif src is not None and all(l[1] == u for l in self.out.get(src, [])) and \
                        isinstance(self.name_of(src), str):
                    names.append(self.name_of(src))     # doorgeven: zelfde naam als wat erin gaat (mix = mix + ...)
                elif self.free(pn):
                    names.append(self._take(pn))
                else:
                    names.append(self.fresh(pn or "uit"))
            self.names[u] = names if len(names) != 1 else names[0]
            return self.names[u]
        k = n_outlets_of(n, sp)
        stored = n.get("name") if isinstance(n.get("name"), str) else None
        if k > 1:
            used = sorted({self.g.outlet_of(l) for l in self.out.get(u, [])})
            parts = stored.split(",") if stored else []
            outn = out_names(n)
            names = []
            for j in range(max(used, default=-1) + 1):
                want = parts[j] if j < len(parts) and parts[j] else None
                if j in used or want:
                    if self.free(want):
                        names.append(self._take(want))
                    elif want:
                        names.append(self.fresh(want))
                    else:
                        on = outn[j] if j < len(outn) else None
                        names.append(self.fresh(on, numbered=False) if on else self.fresh(f"{self.stem(u)}_{j}"))
                else:
                    names.append(None)
            if not any(names):                           # geen uitgang in gebruik: een naam voor de hele box
                first = parts[0] if parts else ""
                names = [self._take(first) if self.free(first) else self.fresh(first or self.stem(u))]
            self.names[u] = names
        else:
            want = stored.split(",")[-1] if stored else None
            self.names[u] = self._take(want) if self.free(want) else self.fresh(want or self.stem(u))
        return self.names[u]

    def _take(self, n):
        self.taken.add(n)
        return n

    # -- expressies
    def ref(self, link):
        src, outlet = link[0], self.g.outlet_of(link)
        if src in self.inline:
            e = self.expr(src)
            if n_outlets_of(self.g.nodes[src], self.spec(src)) > 1:
                outs = out_names(self.g.nodes[src])
                e = Member(e, outs[outlet] if outlet < len(outs) and outs[outlet] else outlet)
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
        if sp["kind"] == "sub":
            return [], [self.ref(self.inp[(u, i)]) if (u, i) in self.inp else None for i in range(k)], []
        if sp is SYSEX_TEXT:                                # tekst, bytes en ingangen in de volgorde van de box
            parts, i = [], 0
            for a in n["args"]:
                if a is None:
                    parts.append(self.ref(self.inp[(u, i)]) if (u, i) in self.inp else None)
                    i += 1
                else:
                    parts.append(Str(a) if isinstance(a, str) else arg_ast(a))
            return [], parts, []
        strs = [a for a in n["args"] if isinstance(a, str)]
        nums = [a for a in n["args"] if not isinstance(a, str)]       # getallen, of uitdrukkingen in loopvariabelen
        out = []
        if role is None:
            slots = arg_slots(sp)
            argv = {slots[j]: nums[j] for j in range(min(len(slots), len(nums))) if nums[j] is not None}
            tail = nums[len(slots):]
        else:
            argv, tail = {}, ([] if role == "combine" else nums)
        for i in range(k):
            link = self.inp.get((u, i))
            if link is not None:
                out.append(self.ref(link))
            elif i in argv:
                out.append(arg_ast(argv[i]))
            else:
                out.append(None)
        if sp is BANK:                                      # bank("seq", 8, a, b): de grootte staat voor de ingangen
            return [Str(s) for s in strs] + [arg_ast(float(k))], out, []
        return [Str(s) for s in strs], out, [arg_ast(v) for v in tail]

    def expr(self, u):
        n, sp = self.g.nodes[u], self.spec(u)
        if sp["kind"] == "const":
            e = arg_ast(n["args"][0] if n["args"] else sp["args"][0]["default"])
            e.uid = u
            return e
        strs, ins, tail = self.input_exprs(u)
        name = sp["name"]
        op = None
        if sp["kind"] != "sub" and not strs and not tail and all(x is not None for x in ins) \
                and not all(isinstance(x, Num) for x in ins):
            if name in BINARY and len(ins) == 2:
                op = Op(name, ins)
            elif name == "?" and len(ins) == 3:
                op = Op("?:", ins)
            elif name in UNARY_OF and len(ins) == 1:
                op = Op("u" + UNARY_OF[name], ins)
        if op is not None:
            op.uid = u
            return op
        args = strs + ins + tail
        while args and args[-1] is None and sp is not SYSEX_TEXT:
            args.pop()
        c = Call(self.stem(u) if sp["kind"] == "sub" else text_name(sp), args,
                 {k: arg_ast(v) for k, v in (n.get("params") or {}).items()} if sp["kind"] == "sub" else None)
        c.uid = u
        return c

    # -- regels
    def statements(self):
        g = self.g
        named = [u for u in g.nodes if u not in self.inline and self.spec(u)["kind"] not in ("port", "comment")]
        for u in sorted(named, key=lambda u: (u not in self.pos, self.pos.get(u, 0), u)):   # parameters: hun eigen naam
            if self.spec(u)["kind"] == "param":
                self.names[u] = self._take(g.nodes[u]["args"][0])
        for u in sorted(named, key=lambda u: (u not in self.pos, self.pos.get(u, 0), u)):   # gekozen namen eerst vastleggen
            if g.nodes[u].get("name"):
                self.name_of(u)
        for u in sorted(named, key=lambda u: (u not in self.pos, self.pos.get(u, 0), u)):    # loops: namen van wat erin gaat
            if self.spec(u)["kind"] == "loop":
                self.name_of(u)
        params = sorted(u for u in named if self.spec(u)["kind"] == "param")          # in de volgorde waarin ze gemaakt zijn
        consts = sorted(u for u in named if self.spec(u)["kind"] == "const")
        ops = [u for u in self.order if u in set(named) and u not in set(params)]
        rest = sorted(u for u in named if u not in set(consts) and u not in set(ops) and u not in set(params))   # mc.combine/split
        seq = params + consts + ops
        for u in rest:                                      # na de laatste regel waar een bron in staat
            srcs = self._sources(u)
            at = max((seq.index(s) for s in srcs if s in seq), default=len(consts) - 1)
            seq.insert(at + 1, u)
        out = []
        for u in seq:
            st = self.statement(u)
            out += st if isinstance(st, list) else [st]
        return out

    def add_comments(self, stmts):
        """Zet de commentaarboxen als // regel boven de regel van de box die er het dichtst onder staat."""
        g = self.g
        cs = sorted((u for u in g.nodes if self.spec(u)["kind"] == "comment"), key=lambda u: (g.nodes[u]["pos"][1], g.nodes[u]["pos"][0], u))
        if not cs:
            return stmts
        owner = {}

        def walk(e, i):
            if e is None:
                return
            if getattr(e, "uid", None) is not None:
                owner.setdefault(e.uid, i)
            for _k, c in children(e):
                walk(c, i)
        for i, st in enumerate(stmts):
            if getattr(st, "uid", None) is not None:
                owner.setdefault(st.uid, i)
            for e in ([st.expr] if isinstance(st, Assign) else [st.call, st.expr] if isinstance(st, Sink)
                      else list(st.exprs) if isinstance(st, Return) else [st.call] if isinstance(st, Bare) else []):
                walk(e, i)
        at = {}
        for c in cs:
            cx, cy = g.nodes[c]["pos"]
            best = min(((g.nodes[u]["pos"][1] - cy) + 3 * abs(g.nodes[u]["pos"][0] - cx), owner[u])
                       for u in owner if u in g.nodes and g.nodes[u]["pos"][1] >= cy) if any(
                u in g.nodes and g.nodes[u]["pos"][1] >= cy for u in owner) else (0, len(stmts))
            args = g.nodes[c]["args"]
            st = Comment(args[0] if args and isinstance(args[0], str) else "")
            st.uid = c
            at.setdefault(best[1], []).append(st)
        out = []
        for i in range(len(stmts) + 1):
            out += at.get(i, [])
            if i < len(stmts):
                out.append(stmts[i])
        return out

    def _sources(self, u, seen=None):
        seen = seen or set()
        res = set()
        for l in self.g.links:
            if l[1] == u and l[0] not in seen:
                seen.add(l[0])
                res |= self._sources(l[0], seen) if l[0] in self.inline else {l[0]}
        return res

    def loop_statement(self, u):
        """Een loop-box: [namen die erin gaan (als nodig)] + for i in a..b { ... }."""
        n = self.g.nodes[u]
        body = n["sub"]
        var = n["args"][0] if n["args"] and isinstance(n["args"][0], str) else "i"
        lo, hi = (arg_ast(a) for a in (list(n["args"][1:3]) + [0.0, 0.0])[:2])
        outs = ports_of(body, "outlet")
        onames = self.name_of(u)
        onames = onames if isinstance(onames, list) else [onames]
        inner = _Gen(body, self.info[id(body)], self.defname, self.info, self.taken)
        pre, ports = [], {}
        for k, i in enumerate(ports_of(body, "inlet")):
            pn = port_name(body, i)
            link = self.inp.get((u, k))
            if link is None:
                raise TextError("een loop-box met een losse inlet kan niet als tekst")
            if link in self.g.block_delays:
                raise TextError("een draad met blokvertraging naar een loop-box kan niet als tekst")
            e = self.ref(link)
            j = next((j for j, o in enumerate(outs) if pn and port_name(body, o) == pn), None)
            if j is not None:                                 # doorgeven: binnen heet hij zoals de outlet buiten
                nm = onames[j]
                if not (isinstance(e, Name) and e.name == nm):
                    pre.append(Assign([nm], e))
            elif isinstance(e, Name) and (not pn or pn == e.name or not self.free(pn)):
                nm = e.name
            else:
                nm = self._take(pn) if self.free(pn) else self.fresh(pn or "x")
                pre.append(Assign([nm], e))
            inner.names[i] = nm
            ports[("in", nm)] = i
        tail = []
        for j, o in enumerate(outs):
            nm = onames[j]
            ports[("out", nm)] = o
            link = inner.inp.get((o, 0))
            if link is None:
                continue
            src = link[0]
            carried = next((i for i in ports_of(body, "inlet") if port_name(body, o) and port_name(body, i) == port_name(body, o)), None)
            if carried is not None and src in inner.pos and src not in inner.names and inner.spec(src)["kind"] != "port"                     and n_outlets_of(body.nodes[src], inner.spec(src)) == 1                     and all(l[1] == src or (l[1] in inner.pos and inner.pos[l[1]] < inner.pos[src]) for l in inner.out.get(carried, [])):
                inner.names[src] = nm                          # mix = mix + ...: wat de oude waarde leest staat ervoor
                inner.inline.discard(src)
            elif carried is None and src not in inner.inline and src not in inner.names and inner.spec(src)["kind"] != "port" \
                    and n_outlets_of(body.nodes[src], inner.spec(src)) == 1:
                inner.names[src] = nm                          # de box zelf krijgt de naam van de outlet
            else:
                tail.append((o, nm))
        stmts = inner.statements()
        for o, nm in tail:
            e = inner.ref(inner.inp[(o, 0)])
            if not (isinstance(e, Name) and e.name == nm):
                stmts.append(Assign([nm], e))
        st = For(var, lo, hi, inner.add_comments(stmts))
        st.uid, st.ports = u, ports
        return pre + [st]

    def statement(self, u):
        n, sp = self.g.nodes[u], self.spec(u)
        if sp["kind"] == "loop":
            return self.loop_statement(u)
        if sp["kind"] == "param":
            st = Param(n["args"][0], arg_ast(n["args"][1] if len(n["args"]) > 1 else 0.0))
            st.uid = u
            return st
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
        elif not used and isinstance(e, Call) and (sp["name"] in SINKS or sp["strs"] or sp["kind"] == "sub" or sp is SYSEX_TEXT):
            st = Bare(e)                                     # write("buf", i, x), buffer("buf", 100), verb(x)
        else:
            nm = self.name_of(u)
            st = Assign(nm if isinstance(nm, list) else [nm], e)
        st.uid = u
        return st


def inline_exprs(g):
    """Een kopie van g waarin elke expressiebox (ook in subpatches en loops) vervangen is door zijn nodes, met de draden
    van en naar de box op de pinnen en uitgangen erin. Zo schrijft de code editor een expressiebox als gewone expressie.
    Elke node die uit een expressiebox komt krijgt "_expr": de uid van die box (alleen zulke nodes worden samen een regel)."""
    if not any(n.get("sub") is not None for n in g.nodes.values()):
        return g
    g = Graph.from_dict(g.to_dict())
    _inline_exprs(g)
    return g


def _inline_exprs(g):
    for n in g.nodes.values():
        if n.get("sub") is not None and TYPES[n["type"]]["kind"] != "expr":
            _inline_exprs(n["sub"])
    for u, n in list(g.nodes.items()):
        if TYPES[n["type"]]["kind"] != "expr":
            continue
        sub = n["sub"]
        ins, outs = ports_of(sub, "inlet"), ports_of(sub, "outlet")
        out_link = {j: next((l for l in sub.links if l[1] == o and l[2] == 0), None) for j, o in enumerate(outs)}
        first = out_link.get(0)
        outer = first[0] if first is not None and first[0] not in ins else None   # de buitenste node houdt de uid van de box
        into = {l[2]: (l[0], g.outlet_of(l), l in g.fixed_delays) for l in g.links if l[1] == u}
        out_of = [(l[1], l[2], g.outlet_of(l), l in g.fixed_delays) for l in g.links if l[0] == u and l[1] != u]
        g.remove_node(u)
        new = {}
        for v, sn in sorted(sub.nodes.items()):
            if TYPES[sn["type"]]["kind"] == "port":
                continue
            if v == outer:
                new[v] = u
            else:
                new[v] = g._next_uid
                g._next_uid += 1
            g.nodes[new[v]] = {"type": sn["type"], "args": list(sn["args"]), "pos": tuple(n["pos"]), "_expr": u}
        if outer is not None and n.get("name"):
            g.nodes[u]["name"] = n["name"]                   # de naam uit de code editor (x = ...)

        def inner(s_, o, seen):
            """(box, uitgang, vertraagd) in g voor bron s_ (uitgang o) in de expressie, of None (een open pin)."""
            if s_ in new:
                return new[s_], o, False
            return ext(ins.index(s_), seen) if s_ in ins else None

        def ext(k, seen):
            """Wat er van buiten op pin k komt; een draad van de box naar zichzelf (feedback) gaat via zijn uitgang."""
            if k not in into or k in seen:
                return None
            s_, o, fx = into[k]
            if s_ != u:
                return s_, o, fx
            r = out_src(o, seen | {k})
            return r and (r[0], r[1], r[2] or fx)

        def out_src(j, seen=frozenset()):
            l = out_link.get(j)
            return inner(l[0], sub.outlet_of(l), seen) if l else None
        for l in sub.links:
            s_, d, slot = l
            if d in new:
                src = inner(s_, sub.outlet_of(l), frozenset())
                if src is not None:
                    g.connect(src[0], new[d], slot, src[1])
                    if src[2]:
                        g.fixed_delays.add((src[0], new[d], slot))
        for d, slot, j, fixed in out_of:
            src = out_src(j)
            if src is not None:
                g.connect(src[0], d, slot, src[1])
                if fixed or src[2]:
                    g.fixed_delays.add((src[0], d, slot))


def graph_to_text(g, places=False):
    """(tekst, sleutel -> uid). Gooit TextError als de graph niet als tekst kan. places: achter elke regel met een box
    @(x, y), de plek van die box (zie anchor_key); de code editor toont dat."""
    g = inline_exprs(g)
    try:
        info, defs = _levels(g)
    except GraphError as e:
        raise TextError(str(e))
    defname, used, ports, stmts = {}, set(), {}, []
    for nm, sub, _n in defs:                             # namen van de subs (een subpatch zonder naam krijgt er een)
        ok = nm and IDENT.fullmatch(nm) and nm not in KEYWORDS and nm not in PREFIXES and nm.lower() not in FUNCS \
            and nm not in used
        if not ok:
            k = 1
            stem = _ident(nm) if nm else "sub"
            while f"{stem}{k}" in used or f"{stem}{k}".lower() in FUNCS:
                k += 1
            nm = f"{stem}{k}"
        used.add(nm)
        defname[id(sub)] = nm
        if nm != sub_name(_n) and sub_name(_n):
            ports[("subname", nm)] = sub_name(_n)       # de echte naam, voor de weg terug

    def name_subs(G):                                    # alle subpatch-boxes (ook de tweede, derde, ...) -> naam
        for n in G.nodes.values():
            if n.get("sub") is not None:
                if id(n["sub"]) not in defname:
                    nm = sub_name(n)
                    defname[id(n["sub"])] = next((v for (x, s, _m) in defs if x == nm for v in [defname[id(s)]]), nm)
                name_subs(n["sub"])
    name_subs(g)
    for nm, sub, _n in defs:
        name = defname[id(sub)]
        gen = _Gen(sub, info[id(sub)], defname, info)
        params = []
        for k, u in enumerate(ports_of(sub, "inlet")):
            p = sub.nodes[u].get("name")
            p = gen._take(p) if gen.free(p) and p.lower() not in FUNCS else gen.fresh("in")
            gen.names[u] = p
            params.append(p)
            ports[("sub", name, "in", k)] = u
        body = gen.statements()
        outs = ports_of(sub, "outlet")
        if outs:
            exprs = [gen.ref(gen.inp[(o, 0)]) if (o, 0) in gen.inp else None for o in outs]
            for k, o in enumerate(outs):
                ports[("sub", name, "out", k)] = o
            body.append(Return(exprs))
        stmts.append(SubDef(name, params, gen.add_comments(body)))
    gen = _Gen(g, info[id(g)], defname, info)
    stmts += gen.add_comments(gen.statements())
    text = print_program(stmts)
    # de sleutels zoals de parser ze geeft: lees de tekst terug en koppel de bomen stuk voor stuk
    back = parse(text)
    keys = dict(ports)

    def pair(a, b):
        if a is None or b is None:
            return
        if getattr(a, "uid", None) is not None and b.key is not None:
            keys[b.key] = a.uid
        for (_, x), (_, y) in zip(children(a), children(b)):
            pair(x, y)

    def pair_stmts(A, B):
        for a, b in zip(A, B):
            if isinstance(a, SubDef):
                pair_stmts(a.body, b.body)
            elif isinstance(a, (Comment, Param)):
                if getattr(a, "uid", None) is not None:
                    keys[b.key] = a.uid
            elif isinstance(a, For):
                keys[b.key] = a.uid
                for k, v in a.ports.items():
                    keys[b.key + k] = v
                pair_stmts(a.body, b.body)
            elif isinstance(a, Return):
                for x, y in zip(a.exprs, b.exprs):
                    pair(x, y)
            elif isinstance(a, Assign):
                pair(a.expr, b.expr)
            elif isinstance(a, Sink):
                pair(a.call, b.call)
                pair(a.expr, b.expr)
            else:
                pair(a.call, b.call)
    pair_stmts(stmts, back)
    if places:
        text = add_places(text, back, keys, g, {defname[id(sub)]: sub for _nm, sub, _n in defs})
    return text, keys


def add_places(text, stmts, keys, g, subs):
    """Zet @(x, y) vooraan de regels van `stmts` (geparst uit `text`), in een kolom van vaste breedte: de plek van de box
    van elke regel. Regels zonder box krijgen spaties, zodat de code recht onder elkaar blijft staan."""
    lines = text.split("\n")
    tags = {}

    def walk(sts, G):
        for st in sts:
            if isinstance(st, SubDef):
                if st.name in subs:
                    walk(st.body, subs[st.name])
                continue
            k = anchor_key(st)
            u = keys.get(k) if k is not None else None
            n = G.nodes.get(u) if u is not None else None
            if n is not None and 0 < st.line <= len(lines):
                x, y = n["pos"]
                tags[st.line - 1] = f"@({round(x)}, {round(y)})"
            if isinstance(st, For) and n is not None and n.get("sub") is not None:
                walk(st.body, n["sub"])
    walk(stmts, g)
    if not tags:
        return text
    w = max(PLACE_W, *(len(t) for t in tags.values())) + 2
    return "\n".join((tags.get(i, "").ljust(w) + ln) if ln.strip() or i in tags else ln for i, ln in enumerate(lines))


def line_boxes(text, keys):
    """{regelnummer: [(scope, uid)]}: de boxes die elke regel maakt. scope None = het hoofdpatch, ("sub", naam) = in de sub
    met die naam. De regels in een for-loop horen bij de loop-box. Een tekst die niet klopt geeft {}."""
    try:
        stmts = parse(text)
    except TextError:
        return {}
    idx = {}
    for k, u in keys.items():
        sk = k[0] if isinstance(k, tuple) and k and isinstance(k[0], tuple) else k
        idx.setdefault(sk, []).append(u)
    out = {}

    def walk(sts, scope, loop=None):
        for st in sts:
            if isinstance(st, SubDef):
                walk(st.body, ("sub", st.name))
                continue
            if loop is not None:
                us = [loop]
            else:
                us = list(idx.get(st.key, []))
            if us:
                out.setdefault(st.line, []).extend((scope, u) for u in us)
            if isinstance(st, For):
                walk(st.body, scope, loop if loop is not None else keys.get(st.key))
    walk(stmts, None)
    return out


def main_key(k):
    """True voor de sleutel van een box in het hoofdpatch (niet in een sub)."""
    head = k[0] if isinstance(k, tuple) and k else None
    return not (head in ("sub", "subname") or (isinstance(head, tuple) and head[:1] == ("sub",)))


def program_of(g):
    """Het MCU-programma van een graph (om te vergelijken), of de foutmelding."""
    try:
        return Device().compile(g, dry=True).program
    except GraphError as e:
        return f"fout: {e}"


def graph_shape(g):
    """Wat een graph doet, zonder de nummers van de boxes: per box in de platte graph (type, args, wat er op elke ingang
    komt, en of die draad vertraagd is), recursief. Een expressiebox of subpatch die anders genummerd openklapt, geeft
    dezelfde vorm. Een graph die niet compileert: de foutmelding."""
    try:
        Device().compile(g, dry=True)
    except GraphError as e:
        return f"fout: {e}"
    f, _ = flatten(g)
    late = set(f.fixed_delays) | set(f.analyze().broken)      # vertraagd: zelf gekozen of door de analyse
    into = {}
    for l in f.links:
        into.setdefault(l[1], []).append(l)
    memo = {}

    const = LOOKUP["const"]["id"]

    def h(u, seen=()):
        if u in memo:
            return memo[u]
        if u in seen:
            return "lus"
        n, sp = f.nodes[u], TYPES[f.nodes[u]["type"]]
        args, links = list(n["args"]), list(into.get(u, ()))
        if mc_role(sp) is None and sp["kind"] != "const":   # een constante op een ingang = dat getal als argument
            strs = [a for a in args if isinstance(a, str)]
            nums = [a for a in args if not isinstance(a, str)]
            slots = arg_slots(sp)
            vals = [nums[j] if j < len(nums) and nums[j] is not None else sp["inputs"][i].get("default", 0)
                    for j, i in enumerate(slots)]
            for l in list(links):
                if l[2] in slots and f.nodes[l[0]]["type"] == const and l not in late and l not in f.block_delays:
                    vals[slots.index(l[2])] = f.nodes[l[0]]["args"][0] if f.nodes[l[0]]["args"] else 0.0
                    links.remove(l)
            args = strs + [float(v) for v in vals] + nums[len(slots):]
        ins = sorted((l[2], f.outlet_of(l), l in late, l in f.block_delays, h(l[0], seen + (u,))) for l in links)
        memo[u] = repr((n["type"], args, ins))
        return memo[u]
    return sorted(h(u) for u in f.nodes if f.nodes[u]["type"] != const)


def text_changes(g, text, keys):
    """True als de tekst iets anders doet dan de graph (een lus door een subpatch zonder vertraging kan niet als tekst:
    de tekst geeft daar een sample vertraging)."""
    try:
        g2 = text_to_graph(text, g, keys).graph
    except TextError:
        return True
    return graph_shape(g2) != graph_shape(g)


# ---- boxtekst in de notatie van de tekst (voor boxes met meerdere nodes op een regel) ----------------------------------------
# clip(, 0, 1): een lege plek is een open ingang (pin), net als alles wat aan het einde ontbreekt; een naam zonder haakjes is
# het object met al zijn ingangen open (clip, +, dsy.svf). Een uitgang (dac, midi.ccout, ...) zonder =: dac(3) = de eerste
# ingang is de pin, zoals dac(3) = x in de tekst. Een gewone box (een node) gebruikt de gewone notatie (clip 0 1).


def _box_sink(spec):
    return spec["name"] in SINKS and not spec["strs"] and spec["kind"] != "port"


OUT_NAME = re.compile(r"out\((\d+)\)$")       # out(n) gelezen in een box: intern een naam


def _box_program(t, loopvars):
    """Leest de tekst van een box: een of meer regels, elk ("bare", None, e) (de volgende vrije uitgang), ("name", naam, e)
    (een naam in de box) of ("out", k, e) (out(k) = e). Een naam zonder haakjes in een argument wordt een aanroep met alle
    ingangen open (change -> change()); andere namen mogen alleen als ze in de box een waarde krijgen, of een loopvariabele
    zijn. out(n) rechts van = leest wat er naar uitgang n gaat. Gooit TextError."""
    p = Parser(t)
    prog = []
    while True:
        while p.peek()[0] == "nl":
            p.next()
        if p.peek()[0] == "end":
            break
        line = p.peek()[2]
        e = p.expr()
        if p.at("="):
            p.next()
            v = p.expr()
            if isinstance(e, Name) and "." not in e.name:
                if e.name in KEYWORDS or e.name in PREFIXES or e.name in loopvars:
                    raise TextError(f"'{e.name}' kan geen naam zijn", line)
                prog.append(("name", e.name, v))
            elif isinstance(e, Call) and e.fn.lower() == "out" and len(e.args) == 1 and isinstance(e.args[0], Num) \
                    and e.args[0].v == int(e.args[0].v) and e.args[0].v >= 0 and not e.named:
                prog.append(("out", int(e.args[0].v), v))
            else:
                raise TextError("links van = staat een naam of out(n)", line)
        else:
            prog.append(("bare", None, e))
        if p.peek()[0] not in ("nl", "end"):
            if len(prog) == 1 and prog[0][0] == "bare" and isinstance(e, Name):
                raise TextError(f"schrijf de argumenten tussen haakjes met komma's, bijv. {e.name}(, 0, 1)", line)
            raise TextError(f"na de expressie staat nog '{p.peek()[1]}'", line)
    if not prog:
        raise TextError("lege tekst", 1)
    if len(prog) == 1 and prog[0][0] == "bare" and isinstance(prog[0][2], Name) and prog[0][2].name not in loopvars:
        import difflib
        nm = prog[0][2].name
        close = difflib.get_close_matches(nm.lower(), [k for k in LOOKUP if k.isidentifier() or "." in k], n=3, cutoff=0.5)
        raise TextError(f"onbekende node '{nm}'" + (f" - bedoel je: {', '.join(close)}?" if close else ""), 1)
    names = {tg for kind, tg, _e in prog if kind == "name"}
    seen = [n for kind, n, _e in prog if kind == "name"]
    dup = next((n for n in seen if seen.count(n) > 1), None)
    if dup is not None:
        raise TextError(f"'{dup}' krijgt twee keer een waarde", 1)

    def calls(x):
        if isinstance(x, Name) and (x.name in loopvars or x.name in names):
            return x
        if isinstance(x, Call) and x.fn.lower() == "in":             # in(n): deze plek is ingang n (een lege plek telt door)
            if len(x.args) != 1 or not isinstance(x.args[0], Num) or x.args[0].v != int(x.args[0].v) or x.args[0].v < 0 or x.named:
                raise TextError("in(n): n is het nummer van de ingang (0, 1, ...)", x.line)
            return x
        if isinstance(x, Call) and x.fn.lower() == "out":            # out(n) lezen: wat er naar uitgang n gaat
            if len(x.args) != 1 or not isinstance(x.args[0], Num) or x.args[0].v != int(x.args[0].v) or x.args[0].v < 0 or x.named:
                raise TextError("out(n): n is het nummer van de uitgang (0, 1, ...)", x.line)
            return Name(f"out({int(x.args[0].v)})", x.line)
        if isinstance(x, Name) and x.name.lower() in FUNCS:
            return Call(x.name, [], {}, x.line)
        if isinstance(x, Name):
            if loopvars:
                raise TextError(f"'{x.name}' is geen getal (loopvariabele: {', '.join(loopvars)})", x.line)
            raise TextError(f"'{x.name}': geen namen van buiten in een box; laat de plek leeg, dan komt er een pin voor een draad",
                            x.line)
        if isinstance(x, Call):
            return Call(x.fn, [None if a is None else calls(a) for a in x.args], {k: calls(v) for k, v in x.named.items()}, x.line)
        if isinstance(x, Op):
            return Op(x.op, [calls(o) for o in x.operands], x.line)
        if isinstance(x, Member):
            return Member(calls(x.base), x.attr, x.line)
        return x
    return [(kind, tg, calls(e)) for kind, tg, e in prog]


def _box_expr(t, loopvars):
    """Een box met een expressie (een regel zonder =): die expressie. Gooit TextError."""
    prog = _box_program(t, loopvars)
    if len(prog) != 1 or prog[0][0] != "bare":
        raise TextError("hier past maar een expressie", 1)
    return prog[0][2]


def program_text(prog):
    """De tekst van een box uit _box_program (de vaste schrijfwijze, een regel per opdracht)."""
    lines = []
    for kind, tg, e in prog:
        lines.append(print_expr(e) if kind == "bare" else f"{tg} = {print_expr(e)}" if kind == "name"
                     else f"out({tg}) = {print_expr(e)}")
    return "\n".join(lines)


def box_from_text(text, loopvars=()):
    """Boxtekst met haakjes -> (node-spec, args). Is het een node, dan die node (met lege plekken als None); zijn het er
    meer, dan een expressiebox (EXPR, [expressie]) waarvan expr_graph de inhoud maakt. loopvars: de loopvariabelen op
    deze plek (in een loop-box). Gooit TextError."""
    t = text.strip()
    if not t:
        raise TextError("lege tekst", 1)
    sp = LOOKUP.get(t.lower())
    if sp is not None and not sp.get("internal") and sp["kind"] != "expr":   # een naam zonder haakjes: alle ingangen open
        return sp, []
    prog = _box_program(t, loopvars)
    if len(prog) > 1 or prog[0][0] != "bare":                  # meerdere regels of out(n)/naam =: altijd een expressiebox
        expr_graph(t, loopvars)
        return EXPR, [program_text(prog)]
    e = prog[0][2]
    one = e
    if isinstance(e, Call):
        spec = FUNCS.get(e.fn.lower())
        if spec is not None and _box_sink(spec):
            one = Call(e.fn, [None] + e.args, e.named, e.line)  # dac(3): de eerste ingang is de pin
    nested = isinstance(e, Member) or any(isinstance(c, (Call, Op, Member)) for _k, c in children(e))
    b = _Builder(_Shared(None, None, {}), None)
    b.loopvars = list(loopvars)
    try:
        v = b.value(one)
    except TextError:
        if not nested:
            raise                                            # een node: zijn eigen melding
        v = ("expr",)
    if v[0] in ("lit", "sym"):
        return LOOKUP["const"], [b.num(v)]
    if v[0] == "node" and len(b.g.nodes) == 1 and not b.wires:
        n = b.g.nodes[v[1]]
        return TYPES[n["type"]], list(n["args"])
    expr_graph(t, loopvars)                                  # meerdere nodes: controleren
    return EXPR, [print_expr(e)]


EXPR_NOT = ("sub", "port", "loop", "comment", "virtual", "expr")


def expr_ok(spec):
    """Mag deze node in een expressiebox?"""
    return not (spec.get("widget") or spec.get("viewer") or spec["kind"] in EXPR_NOT or mc_role(spec) or spec["name"] in SINKS or spec is SYSEX_TEXT
                or spec.get("internal"))


class _Ext(Node):
    """Een plek in een expressiebox die een draad van buiten krijgt (een naam, een bedieningsbox, een subpatch, ...)."""
    def __init__(self, e):
        self.e, self.line = e, e.line


def _pin_args(x, spec):
    """(argumenten van aanroep x aangevuld tot al zijn ingangen, de plekken die een pin zijn): een lege plek of een _Ext op een
    ingang (niet op een tekstargument, een ingang bij naam of een getal achter de ingangen). Zelfde volgorde als expr_graph."""
    nstr = 0
    while nstr < len(x.args) and isinstance(x.args[nstr], Str):
        nstr += 1
    n_in = 0 if spec.get("hidden_inputs") else len(spec["inputs"])
    named = {i for i, inp in enumerate(spec["inputs"]) if inp["name"] in x.named}
    args = list(x.args) + [None] * max(0, nstr + n_in - len(x.args))
    pins = {i for i, a in enumerate(args) if (a is None or isinstance(a, _Ext)) and 0 <= i - nstr < n_in and i - nstr not in named}
    return args, pins


def _pin_order(e):
    """Wat er op elke pin van een expressiebox staat, op volgorde: None (open) of een _Ext."""
    out = []

    def walk(x):
        if isinstance(x, Call):
            args, pins = _pin_args(x, FUNCS[x.fn.lower()])
            for i, a in enumerate(args):
                if i in pins:
                    out.append(a)
                elif a is not None:
                    walk(a)
            for v in x.named.values():
                walk(v)
        elif isinstance(x, Op):
            for o in x.operands:
                walk(o)
        elif isinstance(x, Member):
            walk(x.base)
    walk(e)
    return out


def _strip_ext(x):
    """Dezelfde expressie met elke _Ext als lege plek (om te printen)."""
    if isinstance(x, _Ext):
        return None
    if isinstance(x, Call):
        return Call(x.fn, [None if a is None else _strip_ext(a) for a in x.args], {k: _strip_ext(v) for k, v in x.named.items()}, x.line)
    if isinstance(x, Op):
        return Op(x.op, [_strip_ext(o) for o in x.operands], x.line)
    if isinstance(x, Member):
        return Member(_strip_ext(x.base), x.attr, x.line)
    return x


def expr_graph(text, loopvars=()):
    """De inhoud van een expressiebox: de nodes van de regels, een inlet per lege plek (van links naar rechts en van boven
    naar onder, ook de ingangen die aan het einde van een aanroep ontbreken) en de outlets: out(k) = x gaat naar uitgang k,
    een regel zonder = naar de volgende vrije uitgang(en) (alle uitgangen van zijn buitenste aanroep). Een naam (x = ...)
    blijft in de box; out(n) rechts van = leest wat er naar uitgang n gaat. Zelfde tekst -> zelfde graph (zelfde uid's), zodat de MCU zijn
    objecten houdt. Gooit TextError."""
    prog = _box_program(text.strip(), loopvars)
    count = [0]
    forced = set()                                       # ingangen die in(n) zelf kiest: een lege plek slaat ze over

    def walk_in(x):
        if isinstance(x, Call) and x.fn.lower() == "in":
            forced.add(int(x.args[0].v))
        for _k, c in children(x):
            walk_in(c)
    for _kind, _tg, e in prog:
        walk_in(e)

    def fill(x):
        if isinstance(x, Call):
            fn = x.fn.lower()
            if fn == "in":
                return x
            if fn in ("out", "blk"):
                raise TextError(f"{fn}(...) kan niet in een box", x.line)
            spec = FUNCS.get(fn)
            if spec is None:
                raise TextError(f"onbekende functie '{x.fn}'", x.line)
            if not expr_ok(spec):
                raise TextError(f"{text_name(spec)} kan niet in een box met meerdere nodes", x.line)
            args, pins = _pin_args(x, spec)
            new = []
            for i, a in enumerate(args):
                if i in pins:
                    while count[0] in forced:
                        count[0] += 1
                    new.append(Call("in", [Num(count[0])], {}, x.line))     # een lege plek: een pin
                    count[0] += 1
                else:
                    new.append(None if a is None else fill(a))
            return Call(x.fn, new, {k: fill(v) for k, v in x.named.items()}, x.line)
        if isinstance(x, Op):
            return Op(x.op, [fill(o) for o in x.operands], x.line)
        if isinstance(x, Member):
            return Member(fill(x.base), x.attr, x.line)
        return x
    b = _Builder(_Shared(None, None, {}), None, sub="expr")
    b.loopvars = list(loopvars)
    fixed = {tg for kind, tg, _e in prog if kind == "out"}
    outs, nxt = {}, [0]

    def val(e):
        line = getattr(e, "line", 1)
        v = b.value(fill(e))
        if v[0] in ("lit", "sym"):
            v = ("node", b.make(LOOKUP["const"], [b.num(v)], None, line))
        elif v[0] == "pend":
            raise TextError(f"'{v[1]}' heeft hier (nog) geen waarde: geef het een waarde voor je het leest", line)
        elif v[0] not in ("node", "out"):
            raise TextError("geen geldige expressie voor een box", line)
        return v

    def put(j, v, line):
        if j in outs:
            raise TextError(f"uitgang {j} krijgt twee keer een waarde", line)
        outs[j] = v
        b.env[f"out({j})"] = v
    for kind, tg, e in prog:
        line = getattr(e, "line", 1)
        v = val(e)
        if kind == "name":
            b.env[tg] = v
        elif kind == "out":
            put(tg, v, line)
        else:
            n = b.g.nodes[v[1]] if v[0] == "node" else None
            k = n_outlets_of(n, TYPES[n["type"]]) if n is not None else 1
            for j, vj in enumerate([v] if k <= 1 else [("out", v[1], j) for j in range(k)]):
                while nxt[0] in fixed or nxt[0] in outs:
                    nxt[0] += 1
                put(nxt[0], vj, line)
    if not outs:
        raise TextError("de box heeft geen uitgang: schrijf een regel zonder = of out(n) = ...", 1)
    missing = [j for j in range(max(outs) + 1) if j not in outs]
    if missing:
        raise TextError(f"uitgang {missing[0]} heeft geen waarde", 1)
    for j in sorted(outs):
        b.wires.append((outs[j], b.outlet_port(j, 1), 0, 1))
    g = b.finish()
    for k, u in b.inlets.items():
        g.nodes[u]["pos"] = (20 * k, 0)
    for j, u in b.outlets.items():
        g.nodes[u]["pos"] = (20 * j, 200)
    return g


def code_subpatch(code, loopvars=()):
    """De inhoud van een subpatch uit [naam code]: dezelfde regels als een expressiebox (lege plekken en in(n) zijn de
    ingangen, regels zonder = en out(n) = de uitgangen, namen blijven binnen), maar als losse boxen met [in n] en [out n],
    netjes neergezet. Gooit TextError."""
    g = expr_graph(code, loopvars)
    inner = [u for u, n in g.nodes.items() if TYPES[n["type"]]["kind"] != "port"]
    level = {u: 0 for u in inner}
    late = set(g.analyze().broken) | set(g.fixed_delays)
    for _ in range(len(inner)):                          # laag = langste weg vanaf de ingangen (zonder terugkoppeling)
        for l in g.links:
            if l[0] in level and l[1] in level and l not in late:
                level[l[1]] = max(level[l[1]], level[l[0]] + 1)
    x_at = {}
    for u in sorted(inner, key=lambda u: (level[u], u)):
        n = g.nodes[u]
        w = 8 * len(text_name(TYPES[n["type"]]) + "".join(f" {a}" for a in n["args"])) + 30
        x = x_at.get(level[u], 20)
        n["pos"] = (x, 70 + 50 * level[u])
        x_at[level[u]] = x + max(w, 60)
    bottom = 70 + 50 * (max(level.values(), default=-1) + 1)
    for kind, y in (("inlet", 10), ("outlet", bottom)):
        for u in ports_of(g, kind):
            g.nodes[u]["pos"] = (20 + 70 * port_nr(g.nodes[u]), y)
    return g


def box_to_text(spec, args):
    """(node-spec, args) -> boxtekst, de omgekeerde van box_from_text."""
    if spec is SYSEX_TEXT:                                   # midi.sysexout("abc", , 65, ): ook een lege plek aan het eind
        return print_expr(Call(spec["name"], [Str(a) if isinstance(a, str) else (None if a is None else arg_ast(a)) for a in args]))
    if not args:
        return spec["name"]
    strs = [a for a in args if isinstance(a, str)]
    nums = [a for a in args if not isinstance(a, str)]
    ins = [None] * len(spec["inputs"])
    tail = []
    if mc_role(spec) is None:
        slots = arg_slots(spec)
        for k, a in enumerate(nums[:len(slots)]):
            ins[slots[k]] = None if a is None else arg_ast(a)
        tail = [arg_ast(a) for a in nums[len(slots):]]
    else:
        tail = [arg_ast(a) for a in nums]
    if _box_sink(spec):
        ins = ins[1:]
    parts = [Str(s) for s in strs] + ins + tail
    while parts and parts[-1] is None:
        parts.pop()
    return print_expr(Call(text_name(spec), parts))
