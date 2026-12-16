"""Compilatie naar het MCU-programma: Device houdt de celindeling en de pool bij (zie compiler.py) en maakt de berichten
die alleen de verschillen sturen. Het overnemen van wat er al op de MCU staat zit in adopt.py (DeviceAdopt)."""
import copy
import struct

import protocol as proto
from protocol import SPEC, msg_mem_write, msg_prog_commit, msg_prog_write, msg_reset
from adopt import DeviceAdopt
from devcommon import NTMP, OB, OB_ISLAND, OB_NONE, TMP_ADDR, _State, _addr, _enc_len, _size_txt
from graph import Compiled, Graph, MIDI_OUTS, _tarjan, flatten, plan_blocks
from nodespec import (BIND, DELAY_ID, DELAY_LATE, DELAY_RD, DELAY_WR, FAST_OBJ, GraphError, LIM, LOOKUP, NBUF, TMP_GET, TMP_PUT,
    TYPES, VALUE_WIDGETS, ZB_IDS, ZB_RD, ZB_WORDS, ZB_WR, ZS, buf_mode, const_value, control_rate, holds_value, is_dsp,
    mc_args_error, mc_channels, mc_role, midi_bind, n_inputs_of, n_outs, split_args, to_raw)
from patchpack import VREF


class Device(DeviceAdopt):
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
