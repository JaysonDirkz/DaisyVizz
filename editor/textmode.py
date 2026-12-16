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

Dit bestand verzamelt alleen; de code staat in: textparse.py (tokenizer, parser, printer), text2graph.py (tekst naar graph,
ook de tekst in een box) en graph2text.py (graph naar tekst).
"""
# herexport: wat naar de deelmodules verhuisde is ook hier te importeren
from textparse import (IDENT, DOTTED, KEYWORDS, PREFIXES, TEXT_ALIAS, BINARY, UNARY, UNARY_OF, P_TERNARY, P_UNARY, P_POSTFIX,
    SINKS, SYMOPS, FOLD, TextError, text_name, FUNCS, fmt_num, Node, Num, Str, Name, Member, Call, Op, Assign, Param, Sink, Bare,
    Comment, Return, For, SubDef, children, assign_keys, TOKEN, PLACE_W, POS_TAIL, _pos_of, tokenize, tokenize_pos, Parser,
    parse, anchor_key, prec_of, print_expr, _print, print_stmt, _print_stmt, print_program, expr_reads, stmt_exprs, sub_params,
    loop_vars_in, reads, assigns, first_reads, out_names, arg_ast)
from text2graph import (KEEP, Built, _Shared, _Builder, _delayed, text_to_graph, apply_places, flat_check, place_ports,
    place_comments, to_corner, place_loop_ports, place_new, program_of, graph_shape, text_changes, _box_sink, OUT_NAME,
    _box_program, _box_expr, program_text, box_from_text, EXPR_NOT, expr_ok, _Ext, _pin_args, _pin_order, _strip_ext, expr_graph,
    code_subpatch, box_to_text)
from graph2text import (_ident, ORDERED, _levels, _Gen, inline_exprs, _inline_exprs, graph_to_text, add_places, line_boxes,
    main_key)

