"""Pure Data-stijl node-editor in Dear PyGui (eigen canvas op een drawlist).

Starten:  pip install dearpygui pyserial   en dan   python editor.py

Bediening
  N                 nieuwe box op de muispositie (of midden op de geselecteerde draad: dan komt hij erin); typ de naam,
                    een keuzelijst klapt uit (pijltjes of klik, Tab neemt over), Tab bevestigt, Enter = nieuwe regel
                    (een expressiebox met meerdere regels), Esc annuleert
  dubbelklik        tekst van een box bewerken ("clip 0 0.5": naam gevolgd door argumenten voor de ingangen); ook Enter of F2
  slepen            box verplaatsen; vanaf de uitgang (onderrand) naar een ingang (bovenrand) = draad
  klik op een draad selecteren; Delete verwijdert de selectie (boxes en/of draad)
  slepen op leeg    selectiekader (Shift voegt toe)
  Shift+loslaten    na het slepen van een box (of groep) over een draad: de box wordt in die draad geplaatst
  Alt+slepen        kopie van de box (of van de hele selectie, met de draden ertussen) wegslepen
  Ctrl+C / Ctrl+V   selectie kopieren en plakken op de muispositie (zonder muis: iets verschoven)
  scrollwiel        verticaal schuiven; Shift+scrollwiel horizontaal; Ctrl+scrollwiel zoomen (rond de muis)
                    de schuifbalken groeien mee met de boxes
  een getal typen   maakt een constante (bijv. "0.5"); "slider 0 10" is een verticale schuif, "num" een getalbox
  bedieningsboxen   "knob 0 1", "toggle", "trigger", "numbox" (sleep over het getal, of kies hem en typ een getal + Enter), "meter" (VU-meter); een klik
                    bedient toggle/trigger, slepen verplaatst ze; bij knob/numbox sleep je de box aan de kop/het driehoekje
  tekstveld         muis (cursor, selectie), Ctrl+A = alles selecteren; de box houdt zijn grootte
  Ctrl+T            weergave: nodes -> code -> split (code links, nodes rechts). De code editor toont de hele patch als
                    C++-achtige tekst (textmode.py); in 'code' staan de bedieningsboxen in
                    een paneel ernaast
De vernieuwsnelheid van de getalboxen staat in het menu Device (values/s; hij gaat als SETTINGS naar de MCU).
Bij het verbinden vraagt de editor, als er zowel in de MCU als hier een graph staat, welke je wilt houden. De graph
wordt (na 10 s rust) in het geheugen van de MCU bewaard en start weer bij een herstart, ook als de editor dicht is.
Draden mogen terug naar eerdere boxes of naar de box zelf (feedback). Zo'n draad leest de waarde van de vorige sample
en is oranje gestippeld; met een z-box maak je de vertraging zelf zichtbaar. Elke wijziging gaat na 50 ms naar de MCU
als verschil met wat daar al staat; de toestand van ongewijzigde boxes (slide, counter, ...) blijft behouden.
"""
import collections
import datetime
import json
import math
import os
import queue
import sys
import time

import dearpygui.dearpygui as dpg

import canvas as canvas_mod
import dropfiles
import subfiles
from canvas import (ALIGN_MENU, BOX_ROUND, IO_GAP_Y, IO_R, CHAR_W, TAG_CHAR_W, IO_H, IO_W, KNOB_HEAD, NUMBOX_TRI, SLIDER_HEAD, TEXT_PAD, Canvas, box_width, display_name, suggestions, wire_shape)
from compiler import (Device, Graph, GraphError, LEARN_WIDGETS, TYPES, VALUE_WIDGETS, arg_names, build_mc_table, flatten, pack_patch,
                      patch_offset, sub_name, to_raw, unpack_patch, walk_fids, macro_sub,
                      MIDI_NOTE, LOOKUP_NODE, BANK, OLD_NOTE, SYSEX_TEXT)
from link import SerialLink, list_port_names, list_port_labels
import protocol as proto
from protocol import SPEC
from textmode import TextError, graph_to_text, line_boxes, main_key, text_changes, text_to_graph

CANVAS_MARGIN = 300                   # lege ruimte rechts/onder de laatste box (wereldcoordinaten)
ZOOM_MIN, ZOOM_MAX, ZOOM_STEP = 0.3, 3.0, 1.1
WHEEL_STEP = 60.0   # scrollwiel zonder Ctrl: zoveel pixels schuiven per tik
DEFAULT_UPDATE_HZ = 10
RESET_WAIT = 0.3                      # even wachten na het openen van de poort voor de eerste PING
DOUBLE_CLICK_S = 0.4
ERR_SHOW_S = 3.0
TIP_DELAY = 0.7                       # seconden stilhouden boven een box voor de uitleg
LOAD_WARN = 85                        # % belasting waarbij de statusregel rood wordt
OVL_LABELS = ["overload: ragged", "overload: silence", "overload: repeat", "overload: half speed"]
PROF_WARN = 10                        # % van een blok waarbij het profiler-getal bij een box rood wordt
ERROR_WORDS = ("niet gestuurd", "fout", "mislukt", "verbroken", "geen antwoord", "antwoordde niet", "kies eerst")
HELP_KEYS = [
    ("N", "nieuwe box op de muispositie (draad geselecteerd: midden op die draad)"),
    ("dubbelklik / Enter / F2", "tekst van een box bewerken (een geselecteerde box: Enter of F2); typ de naam en argumenten, bijv. clip 0 1 of 0.8; Tab maakt de box af, Enter geeft een nieuwe regel (expressiebox met meerdere uitgangen)"),
    ("slepen uit een uitgang", "draad maken; ook van een ingang naar een uitgang kan"),
    ("slepen op leeg canvas", "selectiebox: kiest boxes en de draden die erdoor lopen (Shift: erbij)"),
    ("Shift + box slepen", "de box laat de draad meteen los (draad loopt door); loslaten boven een draad plaatst hem erin"),
    ("Alt + slepen", "kopieren (Alt mag ook pas tijdens het slepen)"),
    ("Ctrl+C / Ctrl+V", "kopieren en plakken; de selectie staat als JSON op het klembord en is te plakken in een andere editor"),
    ("Ctrl+E", "de selectie samennemen in een subpatch (patcher) met in- en uitgangen; Ctrl+klik opent hem, dubbelklik bewerkt zijn naam, Esc (zonder selectie), Backspace of de knop gaat terug"),
    ("Esc", "selectie opheffen; zonder selectie: het subpatch sluiten (tijdens bewerken: de bewerking annuleren; tijdens MIDI-learn: stoppen)"),
    ("knob / numbox", "verticaal slepen verandert de waarde (Shift = fijn); de kop van de knob en het driehoekje van de numbox slepen de box"),
    ("numbox: getal typen", "kies de numbox (klik) en typ cijfers, '.' of '-'; Enter zet de waarde (binnen de grenzen), Esc of een klik elders annuleert"),
    ("toggle / trigger", "klikken zet de toggle om of geeft een puls van een sample; slepen verplaatst de box"),
    ("rand van een box slepen", "box breder maken (schuif en getalbox ook hoger); de ingangen verdelen zich over de breedte"),
    ("draadeinde slepen", "geselecteerde draden hebben handvatten: sleep er een naar een andere ingang/uitgang; met meerdere draden geselecteerd gaat die kant van allemaal mee (Alt + sleep vanaf een aangesloten ingang kan ook)"),
    ("rechtsklik op een box", "menu: subpatch maken, naam wijzigen, verwijderen; bij een subpatch ook uitklappen en openen"),
    ("Ctrl+Z / Ctrl+Y", "ongedaan maken / opnieuw (ook Ctrl+Shift+Z)"),
    ("Ctrl+A", "alles selecteren"),
    ("pijltjes", "selectie schuiven (Shift = 10 stappen)"),
    ("Alt+pijltjes, Alt+H/V", "selectie uitlijnen: links, rechts, boven, onder; Alt+H midden horizontaal, Alt+V midden verticaal. "
                              "Alt+Shift+H/V verdeelt (vanaf drie boxes). Ook via rechtsklik op een groep of Edit > Align / Distribute"),
    ("Delete", "selectie of geselecteerde draden verwijderen"),
    ("B / rechtsklik op een draad", "blokvertraging aan/uit: de draad levert de bron een blok (48 samples) later, blauw gestreept; "
                                    "een lus erdoor rekent per blok (veel sneller dan per sample) en de draad telt als een box"),
    ("CPU per Box", "vinkje in het menu View: de MCU meet elke seconde hoeveel van een blok elke box kost en zet dat boven de box (een patcher telt zijn inhoud op); steekproeven, dus de getallen schommelen wat; kost bijna niets"),
    ("overload: ...", "keuzelijst in het menu Device: wat de audio doet als de patch te zwaar is (een blok rekent langer dan het duurt): rafelig doorrekenen, een blok stilte, het vorige blok herhalen of op halve snelheid (octaaf lager); de editor blijft werken, en haal je een box weg dan herstelt alles. Wordt op de MCU bewaard"),
    ("L", "MIDI-learn voor de geselecteerde midi-box of bedieningsbox: de box knippert tot er een bericht komt; nog eens L of Esc stopt"),
    ("Shift+L", "MIDI-learn van de geselecteerde bedieningsboxen loskoppelen"),
    ("F", "alles in beeld"),
    ("scrollwiel", "verticaal schuiven"),
    ("Shift+scrollwiel", "horizontaal schuiven"),
    ("Ctrl+scrollwiel", "zoomen rond de muis"),
    ("F1", "dit hulpvenster"),
    ("Ctrl+T", "weergave wisselen: nodes, code of split (code links, nodes rechts; de rand ertussen kun je slepen). De code "
               "editor is C++-achtig: osc1 = dsy.osc(440) * 0.5, dac(0) = osc1 (zie SPEC.md). In split kiest een klik op een regel (of de pijltjes) zijn boxes, en geselecteerde "
               "boxes kleuren hun regelnummer. In 'code' staan de bedieningsboxen in een paneel ernaast"),
]
CODE_DELAY = 0.3                      # seconden na de laatste toets in de code editor: dan lezen en (als het klopt) sturen
PANEL_W = 270                         # breedte van het paneel met bedieningsboxen in de weergave 'code'
VIEWS = ("nodes", "code", "split")    # de weergaven (Ctrl+T wisselt in deze volgorde)
GUTTER_W = 40                         # breedte van de kolom met regelnummers naast de code
CODE_PAD_Y = 3                        # ruimte boven de eerste regel in het tekstveld (FramePadding van Dear PyGui)
CODE_PAD_X = 4                        # ruimte links van de eerste letter in het tekstveld
SPLIT_BAR_W = 8                       # de sleepbare rand tussen nodes en code
SPLIT_MIN = 200                       # zo smal kan een helft van de split hooguit worden

PING_TRIES = 6
SAVE_DELAY = 10.0                     # seconden rust voordat de graph in het geheugen van de MCU wordt bewaard
DUMP_TIMEOUT = 4.0
LOG_MAX = 300                         # meldingen die het meldingenvenster onthoudt
ROOM_WARN = 0.9                       # deel van een limiet waarbij de ruimte-aanduiding oranje wordt
SUGG_ROW_H = 18
EDIT_H = 24                           # hoogte van het venstertje met het tekstveld (pixels)
EDIT_LINE = 17                        # extra hoogte per regel in het tekstveld

# Kleuren van het canvas: licht in de stijl van Cycling '74 Max (lichtgrijs patcher-vlak, lichte boxen met een donkere rand,
# donkere draden, blauw voor selectie) of donker. set_palette() zet de namen hieronder om; de werkbalk is altijd donker.
WHITE, BLACK = (255, 255, 255, 255), (0, 0, 0, 255)
PALETTES = {
    "licht": {
        "BG": (229, 229, 229, 255),              # patcher-achtergrond
        "BOX_FILL": (248, 248, 248, 255),
        "BOX_SEL_FILL": (222, 232, 252, 255),
        "BOX_LINE": (96, 96, 96, 255),
        "TEXT": (25, 25, 25, 255),
        "CURSOR": (0, 0, 0, 255),                # typcursor in het tekstveld van een box
        "WIRE": (58, 58, 58, 255),               # draden en in-/uitgangen
        "SEL": (46, 108, 232, 255),              # selectie: Max-blauw
        "RED": (214, 48, 49, 255),
        "GRAY": (120, 120, 120, 255),            # bijschriften op het canvas
        "ORANGE": (222, 125, 0, 255),            # draad met een sample vertraging (feedback)
        "BLOCK_WIRE": (0, 150, 190, 255),        # draad met blokvertraging
        "GUIDE": (255, 64, 160, 130),            # doorzichtige uitlijnlijn bij het slepen
        "RUBBER": (46, 108, 232, 40),
        "GREEN": (36, 168, 82, 255),
        "SYNC": (190, 140, 0, 255),              # rand van een subpatch die niet synchroon is met zijn bestand
        "TIP_FILL": (255, 253, 225, 255),
        "WIDGET_FILL": (255, 255, 255, 255),     # binnenkant van schuif-, knop- en draadhandvatten en de suggestielijst
        # in- en uitgangen van de MCU: audio groen, MIDI lila, via MIDI-learn gekoppelde boxes oranje (rand en label in dezelfde tint)
        "IO_FILL": {"audio": (214, 238, 220, 255), "midi": (234, 224, 250, 255), "learned": (255, 228, 190, 255)},
        "IO_LINE": {"audio": (52, 140, 80, 255), "midi": (124, 84, 196, 255), "learned": (214, 120, 20, 255)},
        "LEARN_A": (255, 214, 120, 255), "LEARN_B": (255, 250, 230, 255),   # knipperen tijdens MIDI-learn
    },
    "donker": {
        "BG": (36, 37, 40, 255),
        "BOX_FILL": (58, 60, 65, 255),
        "BOX_SEL_FILL": (40, 62, 104, 255),
        "BOX_LINE": (150, 152, 158, 255),
        "TEXT": (228, 228, 228, 255),
        "CURSOR": (240, 240, 240, 255),
        "WIRE": (190, 192, 196, 255),
        "SEL": (96, 156, 255, 255),
        "RED": (245, 96, 96, 255),
        "GRAY": (150, 152, 158, 255),
        "ORANGE": (245, 155, 45, 255),
        "BLOCK_WIRE": (40, 190, 230, 255),
        "GUIDE": (255, 90, 180, 150),
        "RUBBER": (96, 156, 255, 50),
        "GREEN": (70, 205, 115, 255),
        "SYNC": (235, 190, 50, 255),
        "TIP_FILL": (66, 64, 50, 255),
        "WIDGET_FILL": (34, 35, 38, 255),
        "IO_FILL": {"audio": (36, 72, 48, 255), "midi": (64, 52, 94, 255), "learned": (92, 62, 28, 255)},
        "IO_LINE": {"audio": (95, 195, 125, 255), "midi": (175, 135, 245, 255), "learned": (245, 155, 55, 255)},
        "LEARN_A": (200, 140, 40, 255), "LEARN_B": (92, 76, 40, 255),
    },
    "geel": {                                    # licht: crèmekleurig papier met donkerbruine tekst en draden
        "BG": (240, 230, 190, 255),
        "BOX_FILL": (252, 247, 222, 255),
        "BOX_SEL_FILL": (222, 232, 252, 255),
        "BOX_LINE": (112, 92, 52, 255),
        "TEXT": (50, 38, 15, 255),
        "CURSOR": (40, 30, 10, 255),
        "WIRE": (82, 64, 32, 255),
        "SEL": (46, 108, 232, 255),
        "RED": (204, 42, 42, 255),
        "GRAY": (132, 116, 84, 255),
        "ORANGE": (215, 110, 0, 255),
        "BLOCK_WIRE": (0, 140, 180, 255),
        "GUIDE": (255, 64, 160, 130),
        "RUBBER": (46, 108, 232, 40),
        "GREEN": (36, 150, 70, 255),
        "SYNC": (170, 110, 0, 255),
        "TIP_FILL": (255, 252, 235, 255),
        "WIDGET_FILL": (255, 252, 238, 255),
        "IO_FILL": {"audio": (220, 236, 200, 255), "midi": (236, 224, 240, 255), "learned": (255, 222, 170, 255)},
        "IO_LINE": {"audio": (52, 140, 80, 255), "midi": (124, 84, 196, 255), "learned": (214, 120, 20, 255)},
        "LEARN_A": (255, 200, 90, 255), "LEARN_B": (255, 248, 220, 255),
    },
    "groen": {                                   # donker: bijna zwart met fel groene tekst en draden, zoals een oude terminal
        "BG": (10, 18, 12, 255),
        "BOX_FILL": (18, 40, 24, 255),
        "BOX_SEL_FILL": (16, 50, 66, 255),
        "BOX_LINE": (60, 150, 85, 255),
        "TEXT": (120, 240, 140, 255),
        "CURSOR": (170, 255, 180, 255),
        "WIRE": (80, 200, 110, 255),
        "SEL": (90, 200, 255, 255),
        "RED": (245, 96, 96, 255),
        "GRAY": (80, 140, 95, 255),
        "ORANGE": (245, 155, 45, 255),
        "BLOCK_WIRE": (40, 190, 230, 255),
        "GUIDE": (255, 90, 180, 150),
        "RUBBER": (90, 200, 255, 50),
        "GREEN": (150, 255, 120, 255),
        "SYNC": (220, 200, 60, 255),
        "TIP_FILL": (20, 44, 28, 255),
        "WIDGET_FILL": (8, 16, 10, 255),
        "IO_FILL": {"audio": (24, 70, 36, 255), "midi": (52, 44, 84, 255), "learned": (84, 58, 24, 255)},
        "IO_LINE": {"audio": (110, 230, 140, 255), "midi": (175, 135, 245, 255), "learned": (245, 155, 55, 255)},
        "LEARN_A": (200, 140, 40, 255), "LEARN_B": (60, 70, 30, 255),
    },
}
# kleurmodi in het View-menu: (naam in PALETTES, menutekst)
COLOR_MODES = [("licht", "Light Mode"), ("donker", "Dark Mode"), ("geel", "Yellow Mode"), ("groen", "Green Mode")]


def set_palette(mode):
    """Zet de canvaskleuren (de namen uit PALETTES) op een kleurmodus: licht, donker, geel of groen."""
    globals().update(PALETTES[mode])


set_palette("licht")
PREFS_PATH = os.path.join(os.path.expanduser("~"), ".daisyvizz.json")   # voorkeuren van de editor (kleurmodus, breedte van de split)


def load_prefs():
    try:
        with open(PREFS_PATH, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_prefs(prefs):
    try:
        with open(PREFS_PATH, "w", encoding="utf-8") as f:
            json.dump(prefs, f)
    except OSError:
        pass                                            # geen schrijfrechten: dan alleen voor deze sessie
# werkbalk (donker venster van Dear PyGui)
TOOL_GRAY = (175, 205, 230, 255)
OK_GREEN, WARN_AMBER, ERR_RED = (90, 230, 130, 255), (255, 200, 80, 255), (255, 110, 110, 255)
SEL_HL = (96, 156, 255, 255)         # regelnummer van een regel waarvan de boxes geselecteerd zijn
VIEWPORT_TITLE = "Node-graph livecoding"
IOBAR_W, IOBAR_H = 720, 22            # IO-balk bovenin: peilmeters, MIDI-lampjes, samplerate/cpu en het laatste MIDI-bericht
BAR_DARK, BAR_OFF = (60, 64, 72, 255), (90, 96, 106, 255)
MIDI_KINDS = {0x80: "noot uit", 0x90: "noot aan", 0xA0: "aftertouch", 0xB0: "CC", 0xC0: "program", 0xD0: "kanaaldruk", 0xE0: "pitch bend"}


def format_midi(st, d1, d2):
    """Een MIDI-bericht leesbaar: 'CC 74 = 127, kanaal 1  [B0 4A 7F]' (kanalen 1..16 zoals op apparaten)."""
    if st == 0xF0:                                     # sysex (midi.sysexout): F0 en de eerste twee bytes
        return f"sysex  [F0 {d1:02X} {d2:02X} ...]"
    kind = st & 0xF0
    if kind == 0x90 and d2 == 0:
        kind = 0x80
    if kind in (0x80, 0x90):
        what = f"{MIDI_KINDS[kind]} {d1}" + (f" aanslag {d2}" if kind == 0x90 else "")
    elif kind == 0xA0:
        what = f"aftertouch noot {d1} = {d2}"
    elif kind == 0xB0:
        what = f"CC {d1} = {d2}"
    elif kind in (0xC0, 0xD0):
        what = f"{MIDI_KINDS[kind]} {d1}"
    elif kind == 0xE0:
        what = f"pitch bend {((d2 << 7) | d1) - 8192:+d}"
    else:
        what = "?"
    return f"{what}, kanaal {(st & 15) + 1}  [{st:02X} {d1:02X} {d2:02X}]"


def _key(*names):
    """Eerste bestaande toetsconstante; versies van Dear PyGui verschillen hierin."""
    for n in names:
        v = getattr(dpg, n, None)
        if isinstance(v, int):
            return v
    return None


KEY_N, KEY_C, KEY_V = _key("mvKey_N"), _key("mvKey_C"), _key("mvKey_V")
KEY_UP, KEY_DOWN, KEY_TAB = _key("mvKey_Up"), _key("mvKey_Down"), _key("mvKey_Tab")
KEY_DELETE = _key("mvKey_Delete")
KEY_L = _key("mvKey_L")
KEY_B = _key("mvKey_B")
KEY_E, KEY_BACKSPACE = _key("mvKey_E"), _key("mvKey_Back")
KEY_Z, KEY_Y, KEY_A, KEY_F, KEY_F1 = (_key("mvKey_Z"), _key("mvKey_Y"), _key("mvKey_A"), _key("mvKey_F"), _key("mvKey_F1"))
KEY_LEFT, KEY_RIGHT = _key("mvKey_Left"), _key("mvKey_Right")
KEY_ENTER, KEY_F2 = _key("mvKey_Return", "mvKey_Enter"), _key("mvKey_F2")
KEY_T = _key("mvKey_T")
KEY_HOME, KEY_END = _key("mvKey_Home"), _key("mvKey_End")
KEY_PGUP, KEY_PGDN = _key("mvKey_Prior", "mvKey_PageUp"), _key("mvKey_Next", "mvKey_PageDown")
ALIGN_LABELS = {label: mode for mode, label, _key in ALIGN_MENU}
KEY_H = _key("mvKey_H")
ALIGN_KEYS = {(KEY_LEFT, False): "links", (KEY_RIGHT, False): "rechts", (KEY_UP, False): "boven", (KEY_DOWN, False): "onder",
              (KEY_H, False): "midden horizontaal", (KEY_V, False): "midden verticaal",
              (KEY_H, True): "verdeel horizontaal", (KEY_V, True): "verdeel verticaal"}   # (toets, Shift) met Alt
KEY_ESCAPE = _key("mvKey_Escape")
KEY_PAD_ENTER = _key("mvKey_NumPadEnter")
# een getal typen in een numbox: toets -> teken (cijfers boven en op het numpad, punt/komma, min)
NUM_KEYS = [(k, ch) for names, ch in
            [((f"mvKey_{d}", f"mvKey_NumPad{d}"), str(d)) for d in range(10)]
            + [(("mvKey_Period", "mvKey_Decimal", "mvKey_Comma"), "."), (("mvKey_Minus", "mvKey_Subtract"), "-")]
            for k in (_key(n) for n in names) if k is not None]


def _mods(*names):
    return [k for k in (_key(n) for n in names) if k is not None]


KEYS_CTRL = _mods("mvKey_LControl", "mvKey_RControl", "mvKey_Control", "mvKey_ModCtrl")
KEYS_SHIFT = _mods("mvKey_LShift", "mvKey_RShift", "mvKey_Shift", "mvKey_ModShift")
KEYS_ALT = _mods("mvKey_LAlt", "mvKey_RAlt", "mvKey_Alt", "mvKey_ModAlt")
MOUSE_LEFT = getattr(dpg, "mvMouseButton_Left", 0)
MOUSE_RIGHT = getattr(dpg, "mvMouseButton_Right", 1)


def _press_end():
    """Stuurt een End-toets naar het venster (alleen Windows): een opnieuw gemaakt tekstveld zet de cursor vooraan en Dear
    PyGui kan de cursor niet zetten. Geeft False als het niet kan."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        VK_END, KEYUP = 0x23, 0x0002
        ctypes.windll.user32.keybd_event(VK_END, 0, 0, 0)
        ctypes.windll.user32.keybd_event(VK_END, 0, KEYUP, 0)
        return True
    except Exception:
        return False


def _any_down(keys):
    return any(dpg.is_key_down(k) for k in keys)


class Editor:
    def __init__(self):
        self.cv = Canvas()
        self.link = None
        self.device = Device()
        self.compiled = None
        self.cell_uid = {}              # uitgangscel -> uid van het laatst gecompileerde programma
        self.pong = None
        self.ping_tries = 0
        self._last_resync = 0.0
        self.sync_state = None          # None | 'ask' (popup open) | 'dump' (graph wordt uit de MCU gelezen)
        self.dump = None
        self.dump_deadline = 0.0
        self.autosave = True
        self.save_at = None
        self.save_inflight = False
        self._meta_sent = None
        self._meta_check = 0.0
        self.sugg, self.sugg_sel, self._sugg_text, self._sugg_rect = [], -1, None, None
        self._end_in = 0                # frames tot de End-toets na het overnemen van een suggestie
        self._last_path = ()
        self.act = None                 # laatste ACTIVITY: {'in','out','t'}; MIDI-flitsen en cpu staan hieronder
        self.midi_t = {"in": 0.0, "out": 0.0}
        self.last_midi, self._last_seq = None, None   # laatst ontvangen MIDI-bericht: ((status, d1, d2), tijd)
        self.last_midi_out, self._last_out_seq = None, None   # laatst verzonden MIDI-bericht (protocol 22)
        self.learn = None               # MIDI-learn loopt: {'path': subpatch-pad, 'uid': box, 't': begintijd}
        self._pk_key, self._pk = None, b""            # cache van de ingepakte patch (meta-ruimte)
        self._patch_warned = False
        self._recalled_file = None      # bestandsnaam uit een patch die uit de MCU is teruggehaald
        self.cpu = None                 # cpu-belasting in procenten, of None als de MCU hem niet meet
        self.blocksize = 0
        self.cellvals = {}              # cel -> laatste waarde van de MCU (alleen cellen met een getalbox)
        self.zoom = 1.0
        self.wheel = 0.0
        self.pending_scroll = None
        self._scroll_tries = 0      # zo vaak wordt pending_scroll nog gezet (DPG kapt af tot het tekengebied groot genoeg is)
        self.update_hz = DEFAULT_UPDATE_HZ
        self._settings_sent = None
        self._edit_tag_alive = False
        self.err_until = {}             # uid -> tijdstip tot wanneer de box rood is
        self.prof_on = False            # profiler aan (vinkje 'cpu per box')
        self.ovl = 0                    # overbelastingsmodus (OVERLOAD), zie OVL_LABELS
        self.prof = {}                  # box in de platte graph -> % van een blok, uit de laatste PROFILE-meting
        self._prof_buf = None           # cycli van de meting die nog binnenkomt (meerdere frames)
        self.dirty = False
        self.push_at = 0.0
        self.note = ""
        self._prev_down = False
        self._t_click, self._p_click = 0.0, (0, 0)
        self._shown_edit = None
        self._edit_rect = None
        self._edit_w, self._edit_zoom, self._edit_w0, self._edit_hh = 140, 1.0, 140, 24
        self._edit_at = None
        self._port_map = {}
        self.cur_path, self._saved_snapshot, self._load_pending = None, None, False
        self.sub_status, self._sub_check = {}, 0.0      # subpatch-naam -> status t.o.v. zijn bestand (zie subfiles)
        self.auto_connect_at = None
        self._mc_warned = False
        self._canvas_size = (2000, 1200)
        self._focus_in = 0
        self.note_err = False
        self._mouse, self._tip_key, self._tip_since, self._tip = (0, 0, False), None, 0.0, None
        self.help_open = False
        self._edit_theme = None
        self.prefs = load_prefs()
        self.mode = self.prefs.get("mode")
        if self.mode not in PALETTES:                   # oude voorkeuren hadden alleen "dark": true/false
            self.mode = "donker" if self.prefs.get("dark") else "licht"
        set_palette(self.mode)
        self._was_editing = False
        self.log = collections.deque(maxlen=LOG_MAX)   # (tijd, tekst, soort): alle meldingen, voor het meldingenvenster
        self.log_open, self._log_shown, self._log_unseen = False, None, 0
        self._last_cv_msg = ""
        self.view = "nodes"             # weergave: nodes, code of split (Ctrl+T)
        self.text_mode = False          # alleen de code (weergave 'code'): het canvas is weg en krijgt geen toetsen
        self.split_w = float(self.prefs.get("split_code_w", 0.5))   # deel van de breedte voor de code (links) in de split
        self._split_drag = None         # (muis-x, breedte) bij het begin van het slepen aan de rand
        self._split_sig = None          # stand van de graph waar de code in de split bij hoort
        self.tm_lines = {}              # regel -> [(scope, uid)]: de boxes van elke regel (textmode.line_boxes)
        self._code_prev = ""            # de tekst bij de vorige toets (om de regel te vinden waar je typt)
        self._gutter_key = None         # wat de regelnummers nu tonen
        self._code_h = None             # hoogte van het tekstveld (het groeit mee; de kolom eromheen schuift)
        self._sel_seen = None           # de selectie bij de vorige kijk (om de regel van nieuw geselecteerde boxes te tonen)
        self._code_click = False        # er is in het tekstveld geklikt (item-handler)
        self._code_cur = None           # (regel, kolom) van de cursor in de code, zelf bijgehouden (zie code_input)
        self._code_line_sel = None      # de regel waarvan de boxes het laatst geselecteerd zijn
        self.tm_keys = {}               # sleutel uit de tekst -> uid (zodat boxes hun uid houden bij het bewerken)
        self._tm_root = None            # de graph waar de tekst bij hoort (een andere = er is een patch geladen)
        self._code_at = None            # tijdstip waarop de tekst gelezen wordt (na de laatste toets)
        self.tm_err = None              # laatste fout in de tekst, of None
        self._panel_key = None          # welke bedieningsboxen het paneel nu toont

    # ---- UI opbouw ---------------------------------------------------------------
    def build(self):
        dpg.create_context()
        self.build_help()
        self.build_log()
        with dpg.window(tag="sync_modal", modal=True, show=False, no_close=True, label="Verbonden met de MCU",
                        pos=[220, 180], width=480, autosize=False):
            self.sync_text = dpg.add_text("", wrap=450)
            with dpg.group(horizontal=True):
                dpg.add_button(label="Laad de graph uit de MCU", callback=self.choose_load)
                dpg.add_button(label="Upload mijn patch naar de MCU", callback=self.choose_upload)
        with dpg.window(tag="load_modal", modal=True, show=False, no_close=True, label="Patch niet opgeslagen",
                        pos=[220, 180], width=480, autosize=False):
            self.load_text = dpg.add_text("", wrap=450)
            with dpg.group(horizontal=True):
                dpg.add_button(label="Opslaan en laden", callback=lambda *_: self.load_answer("save"))
                dpg.add_button(label="Laden zonder opslaan", callback=lambda *_: self.load_answer("discard"))
                dpg.add_button(label="Annuleren", callback=lambda *_: self.load_answer("cancel"))
        with dpg.window(tag="wire_menu", popup=True, show=False, no_title_bar=True, autosize=True):   # rechtsklik op een draad
            dpg.add_button(tag="wire_menu_blk", label="Block Delay On (B)", callback=lambda *_: self.wire_menu_do("blk"))
            dpg.add_button(label="Delete Wire (Delete)", callback=lambda *_: self.wire_menu_do("del"))
        with dpg.window(tag="box_menu", popup=True, show=False, no_title_bar=True, autosize=True):   # rechtsklik op een box
            pass
        # Openen: bestandskiezer (werkt op elk systeem; slepen werkt niet overal)
        with dpg.file_dialog(directory_selector=False, show=False, modal=True, tag="open_dlg", width=640, height=420,
                             callback=self.on_open, cancel_callback=lambda *_: None):
            dpg.add_file_extension(".json", color=(150, 255, 150, 255))
        # Opslaan als: bestandskiezer (verborgen tot de knop)
        with dpg.file_dialog(directory_selector=False, show=False, modal=True, tag="saveas_dlg", width=640, height=420,
                             default_filename="patch", callback=self.on_save_as, cancel_callback=lambda *_: None):
            dpg.add_file_extension(".json", color=(150, 255, 150, 255))
        with dpg.window(tag="main", menubar=True):
            with dpg.menu_bar():                           # de menubalk (Engelse namen)
                with dpg.menu(label="File"):
                    dpg.add_menu_item(label="Open...", callback=self.open_file)
                    dpg.add_menu_item(label="Load", callback=self.request_load)
                    dpg.add_menu_item(label="Save", callback=self.save)
                    dpg.add_menu_item(label="Save As...", callback=self.save_as)
                with dpg.menu(label="Edit"):
                    dpg.add_menu_item(label="Undo", shortcut="Ctrl+Z", callback=lambda *_: self.do_undo())
                    dpg.add_menu_item(label="Redo", shortcut="Ctrl+Y", callback=lambda *_: self.do_redo())
                    dpg.add_separator()
                    dpg.add_menu_item(label="New Box", shortcut="N", callback=lambda *_: self.new_box_at(None))
                    dpg.add_menu_item(label="Encapsulate", shortcut="Ctrl+E", callback=lambda *_: self.do_encapsulate())
                    with dpg.menu(label="Align / Distribute"):
                        for _mode, label, key in ALIGN_MENU:
                            dpg.add_menu_item(label=label, shortcut=key, callback=lambda s, a, u: self.on_align(s, u),
                                              user_data=label)
                with dpg.menu(label="View"):
                    self.view_items = {v: dpg.add_menu_item(label=v.capitalize(), check=True, default_value=v == "nodes",
                                                            callback=lambda s, a, u: self.set_view(u), user_data=v)
                                       for v in VIEWS}
                    dpg.add_menu_item(label="Next View", shortcut="Ctrl+T",
                                      callback=lambda *_: self.set_view(VIEWS[(VIEWS.index(self.view) + 1) % len(VIEWS)]))
                    dpg.add_separator()
                    dpg.add_menu_item(label="Fit All", shortcut="F", callback=lambda *_: self.fit_view())
                    dpg.add_menu_item(label="Back", shortcut="Esc", callback=lambda *_: self.do_leave())
                    dpg.add_separator()
                    self.mode_items = {m: dpg.add_menu_item(label=lab, check=True, default_value=m == self.mode,
                                                            callback=lambda s, a, u: self.set_mode(u), user_data=m)
                                       for m, lab in COLOR_MODES}
                    dpg.add_separator()
                    self.prof_chk = dpg.add_menu_item(label="CPU per Box", check=True, default_value=False,
                                                      callback=lambda s, v: self.set_profile(bool(v)))
                with dpg.menu(label="Device"):
                    dpg.add_menu_item(label="Refresh Ports", callback=lambda *_: self.auto_select_port())
                    dpg.add_menu_item(label="Resend Patch", callback=lambda *_: self.mark_dirty(0.0))
                    dpg.add_menu_item(label="Store on Device Now", callback=lambda *_: self.save_now())
                    dpg.add_menu_item(label="Auto-Store on Device", check=True, default_value=True,
                                      callback=lambda s, v: self.set_autosave(bool(v)))
                    self.update_input = dpg.add_input_int(label="values/s", default_value=self.update_hz, width=70, step=0,
                                                          min_value=1, max_value=100, min_clamped=True, max_clamped=True,
                                                          callback=self.on_settings)
                    self.ovl_combo = dpg.add_combo(OVL_LABELS, default_value=OVL_LABELS[0], width=190, show=False,
                                                   callback=lambda s, v: self.set_overload(OVL_LABELS.index(v)))
                with dpg.menu(label="Help"):
                    dpg.add_menu_item(label="Keys and Mouse", shortcut="F1", callback=lambda *_: self.toggle_help())
                self.log_btn = dpg.add_menu_item(label="Messages", callback=lambda *_: self.toggle_log())
                # rechts in de menubalk: het bestand, de poort en de verbinding (dat scheelt een regel)
                dpg.add_spacer(width=16)
                self.file_name = dpg.add_input_text(default_value="patch.json", width=180, hint="file")
                with dpg.tooltip(self.file_name):
                    dpg.add_text("het patchbestand (File > Load leest dit bestand, Save schrijft het)")
                dpg.add_spacer(width=8)
                self.port_combo = dpg.add_combo(list_port_names(), width=170, callback=self.on_port_combo)
                self.connect_btn = dpg.add_button(label="Connect", callback=self.toggle_connect)
                self.status = dpg.add_text("o niet verbonden", color=ERR_RED)
                try:                                       # in de menubalk hebben invoervelden geen kader: geef ze er een
                    with dpg.theme() as field_theme:
                        with dpg.theme_component(dpg.mvAll):
                            dpg.add_theme_color(dpg.mvThemeCol_FrameBg, (58, 62, 72, 255))
                            dpg.add_theme_color(dpg.mvThemeCol_FrameBgHovered, (72, 78, 92, 255))
                            dpg.add_theme_color(dpg.mvThemeCol_Button, (58, 62, 72, 255))
                    for item in (self.file_name, self.port_combo, self.connect_btn):
                        dpg.bind_item_theme(item, field_theme)
                except Exception:                          # noqa: BLE001 (dan het standaardthema)
                    pass
            # een regel: IO-balk (peilmeters, MIDI-lampjes, samplerate/blok/cpu, laatste MIDI-berichten), ruimte, MIDI-learn
            # een drawlist kan zelf geen tooltip krijgen: zet hem in een group en hang de tooltip daaraan
            with dpg.group(horizontal=True):
                with dpg.group(tag="iobar_grp"):
                    dpg.add_drawlist(IOBAR_W, IOBAR_H, tag="iobar")
                with dpg.tooltip("iobar_grp"):
                    dpg.add_text("audio in 0..9 en uit 0..9 (piek, rood = vol), MIDI in/uit,\n"
                                 "samplerate, blokgrootte, cpu en het laatst ontvangen en verzonden MIDI-bericht (kanaal 1..16)")
                with dpg.group(tag="room_grp"):
                    self.room_text = dpg.add_text("", color=TOOL_GRAY)
                with dpg.tooltip("room_grp"):
                    dpg.add_text("Wat het programma op de MCU gebruikt van wat er past:\n"
                                 "boxes = uitgangscellen (een per box, bij mc-boxen een per kanaal),\n"
                                 "programma = bytes bytecode (elke draad kost 2 bytes),\n"
                                 "cellen = alle cellen (boxes, constanten, toestand).")
                self.learn_text = dpg.add_text("", color=WARN_AMBER)
            # een regel: terug uit een subpatch (alleen daar te zien), waar je bent, en de laatste melding
            with dpg.group(horizontal=True):
                self.back_btn = dpg.add_button(label="< Back (Esc)", show=False, callback=lambda *_: self.do_leave())
                self.crumb = dpg.add_text("")
                self.msg_item = dpg.add_text("")
            with dpg.group(horizontal=True):
                # de code editor (in de split links): regelnummers en het tekstveld (in 'code' rechts de bedieningsboxen)
                with dpg.group(tag="text_area", horizontal=True, show=False):
                    with dpg.group():
                        self.code_err = dpg.add_text("", color=ERR_RED, show=False)   # alleen bij een fout
                        with dpg.child_window(tag="code_win", width=-PANEL_W - 12, height=-1, border=False):
                            with dpg.group(horizontal=True):
                                dpg.add_drawlist(GUTTER_W, 200, tag="gutter")
                                dpg.add_input_text(tag="code", multiline=True, width=-1, height=200, tab_input=True,
                                                   callback=lambda *_: self.on_code())
                        # een klik in het tekstveld: Dear PyGui meldt die niet via is_mouse_button_clicked zolang het
                        # veld actief is (na de eerste klik), een item-handler wel
                        with dpg.item_handler_registry() as code_handlers:
                            dpg.add_item_clicked_handler(button=dpg.mvMouseButton_Left,
                                                         callback=lambda *_: setattr(self, "_code_click", True))
                        dpg.bind_item_handler_registry("code", code_handlers)
                    with dpg.child_window(tag="gui_panel", width=PANEL_W, height=-1):
                        pass
                dpg.add_button(tag="split_bar", label="", width=SPLIT_BAR_W, height=-1, show=False)   # slepen: andere verdeling
                try:                                           # de rand goed zichtbaar, blauw onder de muis
                    with dpg.theme() as bar_theme:
                        with dpg.theme_component(dpg.mvButton):
                            dpg.add_theme_color(dpg.mvThemeCol_Button, (95, 105, 120, 255))
                            dpg.add_theme_color(dpg.mvThemeCol_ButtonHovered, (96, 156, 255, 255))
                            dpg.add_theme_color(dpg.mvThemeCol_ButtonActive, (96, 156, 255, 255))
                    dpg.bind_item_theme("split_bar", bar_theme)
                except Exception:                              # noqa: BLE001 (dan het standaardthema)
                    pass
                with dpg.child_window(tag="area", border=False, no_scroll_with_mouse=True, horizontal_scrollbar=True,
                                      width=-1, height=-1):
                    dpg.add_drawlist(2000, 1200, tag="canvas")
        with dpg.handler_registry():
            dpg.add_mouse_wheel_handler(callback=lambda s, d: setattr(self, "wheel", self.wheel + (d if isinstance(d, (int, float)) else 0)))

    # ---- invoer (elk frame gepolld) -------------------------------------------------
    def handle_input(self):
        cv = self.cv
        typing = any(dpg.is_item_active(i) for i in (self.file_name, self.update_input, self.help_filter))   # niet reageren op toetsen in een invoerveld
        if self.view == "split" and dpg.is_item_active("code"):
            typing = True                                    # in de split: typen in de code is niet voor het canvas
        was_editing = self._was_editing                      # de Enter die een bewerking afsluit opent geen nieuwe
        hovered = bool(dpg.is_item_hovered("area") or dpg.is_item_hovered("canvas"))
        mx, my = dpg.get_drawing_mouse_pos()
        mx, my = mx / self.zoom, my / self.zoom                # wereldcoordinaten
        self._mouse = (mx, my, hovered)
        self.apply_wheel(hovered, (mx, my))

        if self.sync_state == "ask" or self._load_pending:
            return                                           # de popup is modaal
        ctrl_t = _any_down(KEYS_CTRL) and KEY_T is not None and dpg.is_key_pressed(KEY_T)
        if ctrl_t and cv.edit is None and (self.view != "nodes" or not typing):
            self.set_view(VIEWS[(VIEWS.index(self.view) + 1) % len(VIEWS)])
            return
        if self.view != "nodes":
            self.code_input()
        if self.text_mode:                                   # alleen code: het tekstveld krijgt de toetsen
            if KEY_F1 is not None and dpg.is_key_pressed(KEY_F1) and not typing:
                self.toggle_help()
            return
        esc = KEY_ESCAPE is not None and dpg.is_key_pressed(KEY_ESCAPE)
        if cv.typing is not None and (typing or cv.edit is not None):
            cv.type_numbox_done(apply=False)                 # een invoerveld of boxbewerking neemt het over
        if cv.typing is not None and not typing:             # een getal typen in een numbox (zoals Max/Pd)
            if esc:
                cv.type_numbox_done(apply=False)
                return
            if any(k is not None and dpg.is_key_pressed(k) for k in (KEY_ENTER, KEY_PAD_ENTER)):
                cv.type_numbox_done()
                return
            if KEY_BACKSPACE is not None and dpg.is_key_pressed(KEY_BACKSPACE):
                cv.type_numbox_back()
        if cv.edit is None and self.learn and esc:
            self.stop_learn("MIDI-learn gestopt")
        elif cv.edit is None and esc and not was_editing and not cv.drag:
            if cv.sel or cv.sel_links:
                cv.sel, cv.sel_links = set(), set()          # Esc deselecteert eerst de selectie ...
            else:
                self.do_leave()                              # ... en sluit dan het subpatch (terug naar het niveau erboven)
        if cv.edit is not None:
            if KEY_ESCAPE is not None and dpg.is_key_pressed(KEY_ESCAPE):
                cv.cancel_edit()
            elif self.sugg:
                if KEY_DOWN is not None and dpg.is_key_pressed(KEY_DOWN):
                    self.sugg_sel = min(len(self.sugg) - 1, self.sugg_sel + 1)
                if KEY_UP is not None and dpg.is_key_pressed(KEY_UP):
                    self.sugg_sel = max(0, self.sugg_sel - 1)
                if KEY_TAB is not None and dpg.is_key_pressed(KEY_TAB):
                    self.accept_suggestion(max(0, self.sugg_sel))
            elif KEY_TAB is not None and dpg.is_key_pressed(KEY_TAB):
                self.on_edit_enter("edit_input", dpg.get_value("edit_input") or "")   # Tab maakt de box af
        elif not typing:
            ctrl, shift = _any_down(KEYS_CTRL), _any_down(KEYS_SHIFT)
            if not ctrl and not shift and not _any_down(KEYS_ALT):
                for key, ch in NUM_KEYS:                     # cijfers bij een geselecteerde numbox: typen
                    if dpg.is_key_pressed(key):
                        cv.type_numbox(ch)
            if cv.typing is not None:
                pass                                         # tijdens het typen geen andere toetsen (Enter, Backspace, pijltjes)
            elif ctrl:
                if KEY_C is not None and dpg.is_key_pressed(KEY_C):
                    self.do_copy()
                if KEY_V is not None and dpg.is_key_pressed(KEY_V):
                    self.do_paste((mx, my) if hovered else None)
                if KEY_Z is not None and dpg.is_key_pressed(KEY_Z):
                    self.do_redo() if shift else self.do_undo()
                if KEY_Y is not None and dpg.is_key_pressed(KEY_Y):
                    self.do_redo()
                if KEY_E is not None and dpg.is_key_pressed(KEY_E):
                    self.do_encapsulate()
                if KEY_A is not None and dpg.is_key_pressed(KEY_A):
                    cv.select_all()
            elif KEY_N is not None and dpg.is_key_pressed(KEY_N) and not _any_down(KEYS_ALT):
                self.new_box_at((mx, my) if hovered else None)
            elif KEY_L is not None and dpg.is_key_pressed(KEY_L):
                self.unlearn() if shift else self.start_learn()
            elif KEY_F is not None and dpg.is_key_pressed(KEY_F):
                self.fit_view()
            elif KEY_B is not None and dpg.is_key_pressed(KEY_B):
                cv.toggle_block_delay()
            elif not was_editing and any(k is not None and dpg.is_key_pressed(k) for k in (KEY_ENTER, KEY_F2)):
                cv.edit_selected()                           # Enter of F2: de geselecteerde box hernoemen / bewerken
            alt = _any_down(KEYS_ALT)
            free = cv.typing is None                         # tijdens het typen in een numbox doen deze toetsen niets
            if free and alt and not ctrl:                    # Alt+pijltjes, Alt+H/V (met Shift: verdelen): uitlijnen
                for (key, sh), mode in ALIGN_KEYS.items():
                    if key is not None and sh == shift and dpg.is_key_pressed(key):
                        if not cv.align(mode) and cv.msg:
                            self.set_msg(cv.msg, True)
            step = 10 if shift else 1
            for key, dx, dy in ((KEY_LEFT, -step, 0), (KEY_RIGHT, step, 0), (KEY_UP, 0, -step), (KEY_DOWN, 0, step)):
                if free and key is not None and not ctrl and not alt and cv.sel and dpg.is_key_pressed(key):
                    cv.nudge(dx, dy)
            if KEY_F1 is not None and dpg.is_key_pressed(KEY_F1):
                self.toggle_help()
            if free and KEY_DELETE is not None and dpg.is_key_pressed(KEY_DELETE):
                cv.delete_selection()
            if free and KEY_BACKSPACE is not None and dpg.is_key_pressed(KEY_BACKSPACE) and not cv.sel and not cv.sel_links:
                self.do_leave()

        if hovered and cv.edit is None and not cv.drag and dpg.is_mouse_button_clicked(MOUSE_RIGHT):
            self.wire_menu(mx, my)
        down = bool(dpg.is_mouse_button_down(MOUSE_LEFT))
        pressed, released = down and not self._prev_down, self._prev_down and not down
        self._prev_down = down
        if pressed and hovered:
            if cv.edit is not None:
                r = self._edit_rect
                pad = 6 / self.zoom
                if dpg.is_item_hovered("edit_input") or (r and r[0] - pad <= mx <= r[0] + r[2] + pad and r[1] - pad <= my <= r[1] + r[3] + pad):
                    return                                   # klik in het tekstveld zelf: cursor/selectie met de muis
                sr = self._sugg_rect
                if self.sugg and sr and sr[0] <= mx <= sr[0] + sr[2] and sr[1] <= my <= sr[1] + sr[3]:
                    self.accept_suggestion(int((my - sr[1]) * self.zoom // SUGG_ROW_H))
                    return                                   # klik in de keuzelijst
                cv.finish_edit(dpg.get_value("edit_input"))  # klik elders: tekst toepassen of laten vallen
            now = time.time()
            double = (now - self._t_click < DOUBLE_CLICK_S and abs(mx - self._p_click[0]) < 6
                      and abs(my - self._p_click[1]) < 6)
            self._t_click, self._p_click = (0.0, (0, 0)) if double else (now, (mx, my))
            cv.mouse_down(mx, my, shift=_any_down(KEYS_SHIFT), double=double, alt=_any_down(KEYS_ALT), ctrl=_any_down(KEYS_CTRL))
        elif down and cv.drag:
            cv.mouse_move(mx, my, shift=_any_down(KEYS_SHIFT), alt=_any_down(KEYS_ALT))
        if released:
            cv.mouse_up(mx, my, shift=_any_down(KEYS_SHIFT))

    # ---- zoomen en schuifbalken ----------------------------------------------------------
    def _area_size(self):
        try:
            w, h = dpg.get_item_rect_size("area")
            return float(w), float(h)
        except Exception:
            return 1000.0, 600.0

    def apply_wheel(self, hovered, world):
        """Scrollwiel: verticaal schuiven, met Shift horizontaal, met Ctrl zoomen rond de muis."""
        w, self.wheel = self.wheel, 0.0
        if not w or not hovered:
            return
        if _any_down(KEYS_CTRL):
            self.apply_zoom(w, world)
            return
        horizontal = _any_down(KEYS_SHIFT)
        try:
            if self.pending_scroll is not None:
                cur = self.pending_scroll[0 if horizontal else 1]
            else:
                cur = dpg.get_x_scroll("area") if horizontal else dpg.get_y_scroll("area")
            aw, ah = self._area_size()
            cw, ch = self._canvas_size
            top = max(0.0, (cw - aw) if horizontal else (ch - ah))
            new = max(0.0, min(top, cur - w * WHEEL_STEP))
            if self.pending_scroll is not None:
                sx, sy = self.pending_scroll
                self._set_scroll((new, sy) if horizontal else (sx, new))
            elif horizontal:
                dpg.set_x_scroll("area", new)
            else:
                dpg.set_y_scroll("area", new)
        except Exception:
            pass

    def _set_scroll(self, xy):
        self.pending_scroll = (max(0.0, xy[0]), max(0.0, xy[1]))
        self._scroll_tries = 3

    def apply_zoom(self, w, world):
        """Ctrl+scrollwiel: zoom rond de muis (het punt onder de muis blijft staan)."""
        old = self.zoom
        self.zoom = max(ZOOM_MIN, min(ZOOM_MAX, old * ZOOM_STEP ** w))
        if self.zoom == old:
            return
        # het punt onder de muis (op het canvas: world * old) moet onder de muis blijven: de scrollpositie schuift mee met
        # wat dat punt opschuift. (get_item_rect_min werkt niet op een child window: daarom niet via schermcoordinaten.)
        try:
            if self.pending_scroll is not None:
                sx0, sy0 = self.pending_scroll
            else:
                sx0, sy0 = dpg.get_x_scroll("area"), dpg.get_y_scroll("area")
            self._set_scroll((sx0 + world[0] * (self.zoom - old), sy0 + world[1] * (self.zoom - old)))
        except Exception:
            self.pending_scroll = None

    def _canvas_offset(self):
        """Waar het tekengebied binnen het schuifvenster begint (opvulling): tekstvelden staan in venstercoordinaten."""
        try:
            x, y = dpg.get_item_pos("canvas")
            return float(x), float(y)
        except Exception:
            return 0.0, 0.0

    def update_canvas_size(self):
        """Tekengebied = alle boxes (plus marge) bij de huidige zoom, minimaal zo groot als het venster."""
        ex, ey = self.cv.extent()
        aw, ah = self._area_size()
        w = max(aw, (ex + CANVAS_MARGIN) * self.zoom)
        h = max(ah, (ey + CANVAS_MARGIN) * self.zoom)
        dpg.configure_item("canvas", width=int(w), height=int(h))
        self._canvas_size = (w, h)
        if self.pending_scroll is not None:                     # een paar frames na elkaar: DPG kapt af op de oude grootte
            sx, sy = self.pending_scroll                        # zolang het vergrote tekengebied nog niet meetelt
            self._scroll_tries -= 1
            if self._scroll_tries <= 0:
                self.pending_scroll = None
            try:
                dpg.set_x_scroll("area", max(0.0, sx))
                dpg.set_y_scroll("area", max(0.0, sy))
            except Exception:
                pass

    def new_box_at(self, pos):
        if pos is None:                                      # geen muis boven het canvas: onder elkaar
            k = len(self.cv.graph.nodes) % 12
            pos = (30 + 24 * k, 30 + 26 * k)
        self.cv.new_box(pos[0], pos[1])

    def on_edit_enter(self, sender, text):
        if self.sugg and self.sugg_sel >= 0:                 # een keuze uit de lijst: overnemen, nog niet bevestigen
            return self.accept_suggestion(self.sugg_sel)
        self.cv.commit_edit(text)

    def accept_suggestion(self, idx):
        if not 0 <= idx < len(self.sugg):
            return
        text = self.sugg[idx][0] + " "
        dpg.set_value("edit_input", text)
        if self.cv.edit is not None:                         # een actief veld negeert set_value: maak het opnieuw met deze tekst
            self.cv.edit.text = text
            self._shown_edit = None
            self._end_in = 4                                 # daarna de cursor achter de tekst zetten (zie _press_end)
        self._sugg_text, self.sugg, self.sugg_sel = text, [], -1
        self._focus_in = 2                                   # het tekstveld houdt de focus om argumenten te typen

    def update_suggestions(self):
        if self.cv.edit is None:
            self.sugg, self._sugg_text, self.sugg_sel, self._sugg_rect = [], None, -1, None
            return
        text = dpg.get_value("edit_input") or ""
        if text != self._sugg_text:
            self._sugg_text = text
            subs = set(self.cv.patcher_names()) | set(subfiles.names_in(self.cv.sub_folder) if self.cv.sub_folder else ())
            self.sugg = suggestions(text, subs=sorted(subs))
            self.sugg_sel = 0 if self.sugg else -1             # de eerste suggestie is altijd gekozen
        ed = self.cv.edit
        self._sugg_rect = (ed.x, ed.y + 26 / self.zoom, 300 / self.zoom, SUGG_ROW_H * len(self.sugg) / self.zoom) if self.sugg else None

    def _edit_pos(self, ed):
        """Plek van het tekstveld in viewport-coordinaten (het venstertje ligt boven het canvas, ook als dat geschoven is)."""
        try:
            cx, cy = dpg.get_item_rect_min("canvas")
        except Exception:
            cx, cy = self._canvas_offset()
        return [int(cx + ed.x * self.zoom), int(cy + ed.y * self.zoom)]

    def sync_edit_widget(self):
        """Toont een echt tekstveld precies boven de box die bewerkt wordt. Het veld staat in een eigen randloos venstertje
        boven het canvas: zo gaat een klik in het veld (cursor verzetten, selecteren) naar het veld en niet naar het canvas
        eronder, dat anders de focus pakt. Het venstertje wordt elke keer nieuw gemaakt: een verborgen veld dat opnieuw
        getoond wordt, krijgt de focus niet betrouwbaar (alleen de eerste keer)."""
        ed, z = self.cv.edit, self.zoom
        if ed is not self._shown_edit:
            if self._edit_tag_alive:
                dpg.delete_item("edit_win")
                self._edit_tag_alive = False
            if ed is not None:
                if ed.uid is not None and ed.uid in self.cv.graph.nodes:
                    w = max(self.cv.rect(ed.uid)[2], box_width(ed.text))        # de box houdt zijn grootte
                else:
                    w = max(60, box_width(ed.text))
                self._edit_w = w
                self._edit_w0 = w
                self._edit_at = self._edit_pos(ed)
                self._edit_hh = self._edit_h(ed.text)
                with dpg.window(tag="edit_win", pos=self._edit_at, width=int(w * z), height=self._edit_hh, no_title_bar=True,
                                no_resize=True, no_move=True, no_scrollbar=True, no_collapse=True, no_background=True,
                                no_saved_settings=True):
                    dpg.add_input_text(tag="edit_input", default_value=ed.text, multiline=True, width=int(w * z),
                                       height=self._edit_h(ed.text))         # Enter: nieuwe regel; Tab maakt af
                self.style_edit_input()
                dpg.set_value("edit_input", ed.text)
                self._edit_tag_alive = True
                self._edit_rect = (ed.x, ed.y, w, self._edit_hh / z)
                self._focus_in = 2                           # focus een frame later, als het veld getekend is
                self._edit_zoom = z
            else:
                self._edit_rect = None
            self._shown_edit = ed
        elif ed is not None:                                    # het veld groeit mee met wat je typt (en met zoom en schuiven)
            text = dpg.get_value("edit_input") or ""
            w = max(self._edit_w0, box_width(text) + 12)
            at = self._edit_pos(ed)
            hh = self._edit_h(text)
            if w != self._edit_w or self._edit_zoom != z or at != self._edit_at or hh != self._edit_hh:
                self._edit_w, self._edit_zoom, self._edit_at, self._edit_hh = w, z, at, hh
                dpg.configure_item("edit_win", pos=at, width=int(w * z), height=hh)
                dpg.configure_item("edit_input", width=int(w * z), height=hh)
            self._edit_rect = (ed.x, ed.y, self._edit_w, hh / z)
        if self._focus_in:
            self._focus_in -= 1
            if self._focus_in == 0 and self.cv.edit is not None:
                dpg.focus_item("edit_input")
        if self._end_in:
            self._end_in -= 1
            if self._end_in == 0 and self.cv.edit is not None:
                _press_end()

    def _edit_h(self, text):
        """Hoogte (pixels) van het tekstveld: een regel EDIT_H, elke regel meer EDIT_LINE."""
        return EDIT_H + text.count("\n") * EDIT_LINE

    def set_mode(self, mode):
        """Kleurmodus van het canvas (licht, donker, geel, groen); onthouden in de voorkeuren (PREFS_PATH)."""
        self.mode = mode
        set_palette(mode)
        for m, item in getattr(self, "mode_items", {}).items():   # een vinkje, ook als de gekozen modus opnieuw is aangeklikt
            try:
                dpg.set_value(item, m == mode)
            except Exception:
                pass
        if self._edit_theme not in (None, False):          # het tekstveld van een box: thema opnieuw opbouwen met de nieuwe kleuren
            try:
                dpg.delete_item(self._edit_theme)
            except Exception:
                pass
            self._edit_theme = None
        self.prefs.pop("dark", None)
        self.prefs["mode"] = mode
        save_prefs(self.prefs)

    def style_edit_input(self):
        """Het tekstveld krijgt de kleuren van een Max-box (licht met een blauwe rand); mislukt dat, dan blijft het standaardthema."""
        try:
            if self._edit_theme is False:
                return
            if self._edit_theme is None:
                with dpg.theme() as th:
                    with dpg.theme_component(dpg.mvAll):       # het venstertje zelf: geen rand of opvulling
                        dpg.add_theme_style(dpg.mvStyleVar_WindowPadding, 0, 0)
                        dpg.add_theme_style(dpg.mvStyleVar_WindowBorderSize, 0)
                        dpg.add_theme_style(dpg.mvStyleVar_WindowMinSize, 1, 1)
                    with dpg.theme_component(dpg.mvInputText):
                        dpg.add_theme_color(dpg.mvThemeCol_FrameBg, BOX_SEL_FILL)
                        dpg.add_theme_color(dpg.mvThemeCol_Text, TEXT)
                        dpg.add_theme_color(dpg.mvThemeCol_Border, SEL)
                        dpg.add_theme_color(dpg.mvThemeCol_InputTextCursor, CURSOR)
                        dpg.add_theme_style(dpg.mvStyleVar_FrameBorderSize, 1)
                self._edit_theme = th
            dpg.bind_item_theme("edit_win", self._edit_theme)
        except Exception:
            self._edit_theme = False

    def process_canvas_events(self):
        for ev in self.cv.pop_events():
            if ev[0] == "structure":
                self.mark_dirty()
            elif ev[0] == "param":
                self.mark_dirty(0.0)                            # alleen een argument: meteen sturen

    def wire_menu(self, mx, my):
        """Rechtsklik op een draad: menuutje met blokvertraging aan/uit en verwijderen. Op een box: het boxmenu."""
        h = self.cv.hit(mx, my)
        if h is not None and h[0] != "link":
            return self.box_menu(mx, my)
        if h is None:
            return
        link = h[1]
        self.cv.sel, self.cv.sel_links = set(), {link}
        self._menu_link = link
        dpg.configure_item("wire_menu_blk", label=("Block Delay Off" if link in self.cv.graph.block_delays else "Block Delay On") + " (B)")
        dpg.configure_item("wire_menu", pos=dpg.get_mouse_pos(local=False), show=True)

    def box_menu(self, mx, my):
        """Rechtsklik op een box of selectie: subpatch maken, naam wijzigen, verwijderen; bij een subpatch ook uitklappen
        en openen. Het menu wordt elke keer opnieuw opgebouwd, want de keuzes hangen af van wat er geselecteerd is."""
        items = self.cv.menu_items(mx, my)
        if not items:
            return
        dpg.delete_item("box_menu", children_only=True)
        for what, label in items:
            dpg.add_button(label=label, parent="box_menu", callback=lambda s, a, u: self.box_menu_do(u), user_data=what)
        dpg.configure_item("box_menu", pos=dpg.get_mouse_pos(local=False), show=True)

    def box_menu_do(self, what):
        dpg.configure_item("box_menu", show=False)
        depth = len(self.cv.path)
        self.cv.menu_do(what)
        if what.startswith("sub_"):
            self.refresh_sub_status()
        if len(self.cv.path) != depth:
            self.after_view_change()                            # subpatch geopend

    def wire_menu_do(self, what):
        dpg.configure_item("wire_menu", show=False)
        link = getattr(self, "_menu_link", None)
        if link is None or link not in self.cv.graph.links:
            return
        if what == "blk":
            self.cv.toggle_block_delay([link])
        else:
            self.cv.sel, self.cv.sel_links = set(), {link}
            self.cv.delete_selection()

    def _dashed_poly(self, pts, col, on=6.0, off=4.0, z=1.0, thick=1.5):
        """Streepjeslijn langs een reeks punten; het patroon loopt door over de bochten."""
        on, off = on * z, off * z
        phase = 0.0                                          # hoe ver we in het patroon (on + off) zijn
        dash = []
        for p, q in zip(pts, pts[1:]):
            L = math.hypot(q[0] - p[0], q[1] - p[1])
            t = 0.0
            while t < L:
                drawing = phase < on
                step = min(L - t, (on - phase) if drawing else (on + off - phase))
                a = (p[0] + (q[0] - p[0]) * t / L, p[1] + (q[1] - p[1]) * t / L)
                t += step
                b = (p[0] + (q[0] - p[0]) * t / L, p[1] + (q[1] - p[1]) * t / L)
                if drawing:
                    if not dash:
                        dash.append(a)
                    dash.append(b)
                phase += step
                if phase >= on and dash:
                    dpg.draw_polyline(dash, color=col, thickness=thick, parent="canvas")
                    dash = []
                if phase >= on + off - 1e-9:
                    phase = 0.0
        if len(dash) > 1:
            dpg.draw_polyline(dash, color=col, thickness=thick, parent="canvas")

    def view_value(self, uid):
        """De waarde die een getalbox of meter van de MCU terugkreeg (None als er nog niets bekend is)."""
        cell = self.compiled.views.get(self.cv.fid(uid)) if self.compiled else None
        return self.cellvals.get(cell) if cell is not None else None

    def view_text(self, uid):
        """Tekst van een getalbox: de waarde van de cel waar hij naar kijkt (leeg als er nog niets bekend is)."""
        v = self.view_value(uid)
        return "-" if v is None else f"{v:.3f}"

    # ---- tekenen -----------------------------------------------------------------------
    def draw(self):
        cv, now, z = self.cv, time.time(), self.zoom
        if tuple(cv.path) != self._last_path:                   # je bent een subpatch in of uit gegaan (ook via dubbelklik)
            self._last_path = tuple(cv.path)
            self.after_view_change()
        self.update_canvas_size()
        self.update_tip()
        dpg.delete_item("canvas", children_only=True)
        cw, ch = self._canvas_size
        dpg.draw_rectangle((0, 0), (cw, ch), color=BG, fill=BG, parent="canvas")

        def P(p):
            return (p[0] * z, p[1] * z)

        fs = 13 * z

        delayed = cv.delay_wires.get(id(cv.graph), set())     # vertraagde draden in de graph die je ziet (ook in een subpatch)
        for link, route in cv.wire_shapes().items():          # draden om de boxes heen: ronde bochten, boogjes bij kruisingen
            sel = link in cv.sel_links
            blk = link in cv.graph.block_delays
            col = SEL if sel else (BLOCK_WIRE if blk else (ORANGE if link in delayed else WIRE))
            pts = [P(q) for q in route]
            if blk:                                           # blokvertraging: lange streepjes, dikker
                self._dashed_poly(pts, col, on=10.0, off=4.0, z=z, thick=(3.0 if sel else 2.5) * z)
            elif link in delayed:
                self._dashed_poly(pts, col, z=z, thick=1.5 * z)
            else:
                dpg.draw_polyline(pts, color=col, thickness=(2.5 if sel else 1.5) * z, parent="canvas")

        pulse = 0.5 + 0.5 * math.sin(now * 2 * math.pi * 1.5)  # MIDI-learn: de box knippert
        for uid in sorted(cv.graph.nodes):
            x, y, w, h = cv.rect(uid)
            bad = max(self.err_until.get(uid, 0), self.err_until.get(cv.fid(uid), 0) if cv.path else 0) > now
            selected = uid in cv.sel
            io = cv.io_kind(uid)                              # audio/MIDI/geleerd: eigen kleur, ook als hij geselecteerd is
            learning = self.learning_here(uid)
            out_of_sync = self.sub_status.get(cv.sub_label(uid)) in subfiles.OUT_OF_SYNC
            line = RED if bad else (SEL if selected else (SYNC if out_of_sync else IO_LINE.get(io, BOX_LINE)))
            col = RED if bad else (SEL if selected else TEXT)
            fill = IO_FILL.get(io, BOX_SEL_FILL if selected else BOX_FILL)
            if learning:
                fill = tuple(round(a + (b - a) * pulse) for a, b in zip(LEARN_A, LEARN_B))
                line = IO_LINE["learned"]
            comment = cv.kind_of(uid)["kind"] == "comment"
            if comment:                                        # commentaar: alleen tekst; een rand als hij geselecteerd is
                col = col if (selected or bad) else GRAY
                if selected or bad:
                    dpg.draw_rectangle(P((x, y)), P((x + w, y + h)), color=line, thickness=max(1.0, z), rounding=BOX_ROUND * z,
                                       parent="canvas")
            else:
                dpg.draw_rectangle(P((x, y)), P((x + w, y + h)), color=line, fill=fill, rounding=BOX_ROUND * z,
                                   thickness=max(1.0, (2 if selected or bad or learning or io == "learned" else 1) * z), parent="canvas")
            load = self.box_load(uid) if self.prof_on and not learning else None
            if load is not None:                               # profiler: deel van een blok dat deze box kost, boven de box
                dpg.draw_text(P((x, y - 14)), f"{load:.1f}%" if load < 9.95 else f"{load:.0f}%",
                              color=RED if load >= PROF_WARN else GRAY, size=11 * z, parent="canvas")
            if learning:
                dpg.draw_text(P((x, y - 15)), "MIDI-learn: " + self.learn_wait_text(uid), color=IO_LINE["learned"],
                              size=11 * z, parent="canvas")
            editing = bool(cv.edit and cv.edit.uid == uid)
            widget = cv.widget(uid)
            if widget in ("slider", "knob", "toggle", "trigger", "numbox", "meter"):
                inner, strip = cv.tag_rect(uid)                # geleerd: kanaal en nummer in de box zelf
                getattr(self, "draw_" + widget)(uid, inner, col, z, editing)
                if strip:                                      # strook onder een lijn, tekst zoals de naam van een box
                    sx_, sy_, sw_, sh_ = strip
                    if widget != "numbox":
                        dpg.draw_line(P((sx_, sy_)), P((sx_ + sw_, sy_)), color=IO_LINE["learned"], parent="canvas")
                    tag = cv.learn_tag(uid)
                    tx_ = sx_ + (sw_ - len(tag) * TAG_CHAR_W) / 2
                    dpg.draw_text(P((tx_, sy_ + (sh_ - 13) / 2)), tag, color=col, size=fs, parent="canvas")
            elif not editing:                                 # tijdens het bewerken staat het tekstveld erover
                txt = cv.text_of(uid)
                if out_of_sync:                               # niet synchroon met het bestand in subpatchers
                    txt = txt.split(" ")[0] + " *" + txt[len(txt.split(" ")[0]):]
                if cv.kind_of(uid).get("viewer"):
                    txt = self.view_text(uid)
                dpg.draw_text(P((x + TEXT_PAD, y + (h - 13) / 2)), txt, color=col, size=fs, parent="canvas")
            if selected:                                        # greepje rechtsonder: hier schaal je de box
                dpg.draw_line(P((x + w - 7, y + h - 1)), P((x + w - 1, y + h - 7)), color=SEL, parent="canvas")
                dpg.draw_line(P((x + w - 4, y + h - 1)), P((x + w - 1, y + h - 4)), color=SEL, parent="canvas")
            iocol = SEL if selected else WIRE
            for s_ in cv.pins(uid):                            # in- en uitgangen: rondjes die boven en onder de box zweven
                ix = cv.inlet_x(uid, s_) + IO_W / 2
                dpg.draw_circle(P((ix, y - IO_GAP_Y - IO_R)), IO_R * z, color=iocol, fill=iocol, parent="canvas")
            for j in range(cv.n_outlets(uid)):
                ox = cv.outlet_x(uid, j) + IO_W / 2
                dpg.draw_circle(P((ox, y + h + IO_GAP_Y + IO_R)), IO_R * z, color=iocol, fill=iocol, parent="canvas")

        hs = 3.5 * max(z, 0.6)                                     # handvatten op de geselecteerde draden (pak er een om te herverbinden)
        for p_, _, _ in cv.wire_handles():
            c_ = P(p_)
            dpg.draw_rectangle((c_[0] - hs, c_[1] - hs), (c_[0] + hs, c_[1] + hs), color=SEL, fill=WIDGET_FILL, thickness=1.5, parent="canvas")
        for orient, v, a, b in cv.guides:                          # uitlijnlijnen tijdens het slepen
            if orient == "v":
                dpg.draw_line(P((v, a - 10)), P((v, b + 10)), color=GUIDE, thickness=1, parent="canvas")
            else:
                dpg.draw_line(P((a - 10, v)), P((b + 10, v)), color=GUIDE, thickness=1, parent="canvas")
        d = cv.drag
        if d and d["kind"] == "move" and (_any_down(KEYS_SHIFT) or d.get("shift_seen")):   # welke draden de box (groep) zou krijgen
            for link in cv.insert_preview(set(d["orig"])).values():
                pts = [P(q) for q in wire_shape(cv.link_points(link))]
                dpg.draw_polyline(pts, color=GREEN, thickness=3 * z, parent="canvas")
        if self.sugg and self._sugg_rect:
            sx, sy, sw, sh = self._sugg_rect
            dpg.draw_rectangle(P((sx, sy)), P((sx + sw, sy + sh)), color=BOX_LINE, fill=WIDGET_FILL, parent="canvas")
            rh = SUGG_ROW_H
            for i, (name, args, doc) in enumerate(self.sugg):
                ry = sy + i * rh / z
                if i == self.sugg_sel:
                    dpg.draw_rectangle(P((sx, ry)), P((sx + sw, ry + rh / z)), color=SEL, fill=BOX_SEL_FILL, parent="canvas")
                dpg.draw_text(P((sx + 6 / z, ry + 2 / z)), f"{name}  {args}", color=TEXT, size=fs, parent="canvas")
                dpg.draw_text(P((sx + 150 / z, ry + 2 / z)), doc[:24], color=GRAY, size=fs, parent="canvas")
        if d and d["kind"] == "link":
            ends = d.get("ends") or [("in", d["dst"], d["slot"]) if "dst" in d else ("out", d["src"], d.get("outlet", 0))]
            for side, u_, k_ in ends:                              # bij herverbinden: een lijn per losse draad
                a_ = cv.inlet_anchor(u_, k_) if side == "in" else cv.outlet_anchor(u_, k_)
                dpg.draw_line(P(a_), P(d["cur"]), color=SEL, thickness=1.5 * z, parent="canvas")
        elif d and d["kind"] == "rubber":
            dpg.draw_rectangle(P(d["start"]), P(d["cur"]), color=SEL, fill=RUBBER, thickness=1, parent="canvas")
        self.draw_iobar(now)
        if self._tip:
            mx, my, _ = self._mouse
            tw = max(len(s) for s in self._tip) * CHAR_W * z + 12
            th = len(self._tip) * 16 * z + 8
            tx = min(mx * z + 14, max(0, cw - tw - 4))
            ty = my * z + 20
            dpg.draw_rectangle((tx, ty), (tx + tw, ty + th), color=BOX_LINE, fill=TIP_FILL, parent="canvas")
            for k, line in enumerate(self._tip):
                dpg.draw_text((tx + 6, ty + 4 + k * 16 * z), line, color=RED if line.startswith("!") else (TEXT if k else SEL), size=fs, parent="canvas")

        if cv.msg != self._last_cv_msg:                      # meldingen van het canvas ook in het meldingenvenster
            self._last_cv_msg = cv.msg
            if cv.msg:
                self.add_log(cv.msg, "warn")
        if cv.msg:
            dpg.set_value(self.msg_item, cv.msg)
            dpg.configure_item(self.msg_item, color=WARN_AMBER)
        else:
            dpg.set_value(self.msg_item, self.note)
            dpg.configure_item(self.msg_item, color=ERR_RED if self.note_err else TOOL_GRAY)

    def info_text(self):
        """Globale info van de MCU: samplerate, blokgrootte en cpu-belasting."""
        if self.pong is None:
            return ""
        parts = [f"{self.pong['sample_rate'] / 1000:g} kHz", f"blok {self.blocksize}" if self.blocksize else "blok ?"]
        parts.append(f"cpu {self.cpu}%" if self.cpu is not None else "cpu ?")
        return "   ".join(parts)

    def draw_iobar(self, now):
        """Bovenin de werkbalk: peilmeters van alle audio-ingangen en -uitgangen en MIDI-lampjes, de globale info
        (samplerate, blok, cpu) en het laatst ontvangen MIDI-bericht. Ook de tekst bij een lopende MIDI-learn."""
        dpg.delete_item("iobar", children_only=True)
        self.update_learn_text(now)
        if self.pong is None:
            dpg.draw_text((2, 4), "niet verbonden", color=TOOL_GRAY, size=13, parent="iobar")
            return
        x = 0
        BW, GAP, Y0, H = 4, 1, 2, IOBAR_H - 4
        act = self.act
        fade = 0.5 ** ((now - act["t"]) / 0.25) if act else 0.0
        for label, key in (("in", "in"), ("uit", "out")):
            dpg.draw_text((x, 5), label, color=TOOL_GRAY, size=11, parent="iobar")
            x += 18
            for i in range(10):
                lv = min(1.0, (act[key][i] if act else 0.0) * fade)
                dpg.draw_rectangle((x, Y0), (x + BW, Y0 + H), color=BAR_DARK, fill=BAR_DARK, parent="iobar")
                if lv > 0.01:
                    col = RED if lv >= 0.98 else (WARN_AMBER if lv > 0.7 else GREEN)
                    dpg.draw_rectangle((x, Y0 + H * (1 - lv)), (x + BW, Y0 + H), color=col, fill=col, parent="iobar")
                x += BW + GAP
            x += 8
        for k, lab, yy in (("in", "MIDI in", 6), ("out", "MIDI uit", 16)):   # twee lampjes onder elkaar
            on = now - self.midi_t[k] < 0.12
            dpg.draw_circle((x + 4, yy), 3, color=BAR_OFF, fill=GREEN if on else BAR_OFF, parent="iobar")
            dpg.draw_text((x + 10, yy - 6), lab, color=TOOL_GRAY, size=10, parent="iobar")
        x += 56
        hot = (self.cpu or 0) >= LOAD_WARN
        info = self.info_text()
        dpg.draw_text((x, 4), info, color=ERR_RED if hot else WHITE, size=13, parent="iobar")
        x += 7 * len(info) + 14
        for yy, lab, last, none in ((0, "MIDI in: ", self.last_midi, "nog niets ontvangen"),
                                    (11, "MIDI uit: ", self.last_midi_out, "nog niets verzonden")):
            if last:
                (st, d1, d2), t = last
                fresh = now - t < 1.5
                dpg.draw_text((x, yy), lab + format_midi(st, d1, d2), color=OK_GREEN if fresh else TOOL_GRAY, size=11, parent="iobar")
            else:
                dpg.draw_text((x, yy), lab + none, color=TOOL_GRAY, size=11, parent="iobar")

    def draw_slider(self, uid, rect, col, z, editing):
        """Verticale schuif: kop met de waarde, baan met een knop; de limieten staan aan de uiteinden van de baan."""
        cv = self.cv
        x, y, w, h = rect
        fs = 13 * z
        lo, hi = cv.slider_limits(uid)
        v = cv.slider_value(uid)
        cx, top, bot = cv.slider_track(uid)
        if not editing:
            dpg.draw_text(((x + TEXT_PAD) * z, (y + 1) * z), f"{v:.4g}", color=col, size=fs, parent="canvas")
        dpg.draw_line((x * z, (y + SLIDER_HEAD) * z), ((x + w) * z, (y + SLIDER_HEAD) * z), color=BOX_LINE, parent="canvas")
        dpg.draw_line((cx * z, top * z), (cx * z, bot * z), color=WIRE, thickness=2 * z, parent="canvas")
        t = 0.0 if hi == lo else max(0.0, min(1.0, (v - lo) / (hi - lo)))
        ky = bot - (bot - top) * t
        dpg.draw_rectangle(((cx - 9) * z, (ky - 4) * z), ((cx + 9) * z, (ky + 4) * z), color=col if col != TEXT else BOX_LINE, fill=WIDGET_FILL, parent="canvas")
        dpg.draw_text(((x + 3) * z, (top - 6) * z), f"{hi:.3g}", color=GRAY, size=11 * z, parent="canvas")
        dpg.draw_text(((x + 3) * z, (bot - 4) * z), f"{lo:.3g}", color=GRAY, size=11 * z, parent="canvas")

    def draw_knob(self, uid, rect, col, z, editing):
        """Draaiknop: kop met de waarde, daaronder een boog van 270 graden met een wijzer; de limieten staan onderaan."""
        cv = self.cv
        x, y, w, h = rect
        lo, hi = cv.slider_limits(uid)
        v = cv.widget_value(uid)
        if not editing:
            dpg.draw_text(((x + TEXT_PAD) * z, (y + 1) * z), f"{v:.4g}", color=col, size=13 * z, parent="canvas")
        dpg.draw_line((x * z, (y + KNOB_HEAD) * z), ((x + w) * z, (y + KNOB_HEAD) * z), color=BOX_LINE, parent="canvas")
        cx, cy = x + w / 2, y + KNOB_HEAD + (h - KNOB_HEAD) / 2 - 3
        r = max(6.0, min(w, h - KNOB_HEAD) / 2 - 8)
        t = 0.0 if hi == lo else max(0.0, min(1.0, (v - lo) / (hi - lo)))

        def at(f, rr=r):                                    # f = 0 (min, linksonder) .. 1 (max, rechtsonder)
            a = math.radians(225 - 270 * f)
            return ((cx + rr * math.cos(a)) * z, (cy - rr * math.sin(a)) * z)
        steps = 36
        dpg.draw_polyline([at(k / steps) for k in range(steps + 1)], color=GRAY, thickness=2 * z, parent="canvas")
        if t > 0:
            n_ = max(1, int(steps * t))
            dpg.draw_polyline([at(t * k / n_) for k in range(n_ + 1)], color=SEL, thickness=3 * z, parent="canvas")
        dpg.draw_line((cx * z, cy * z), at(t, r - 2), color=col if col != TEXT else WIRE, thickness=2 * z, parent="canvas")
        dpg.draw_text(((x + 3) * z, (y + h - 13) * z), f"{lo:.3g}", color=GRAY, size=11 * z, parent="canvas")
        hs = f"{hi:.3g}"
        dpg.draw_text(((x + w - 3 - CHAR_W * 11 / 13 * len(hs)) * z, (y + h - 13) * z), hs, color=GRAY, size=11 * z, parent="canvas")

    def draw_toggle(self, uid, rect, col, z, editing):
        """Schakelaar: een kruis als hij aan staat (zoals in Max)."""
        x, y, w, h = rect
        if self.cv.widget_value(uid):
            m = max(3.0, min(w, h) * 0.2)
            c = col if col != TEXT else WIRE
            dpg.draw_line(((x + m) * z, (y + m) * z), ((x + w - m) * z, (y + h - m) * z), color=c, thickness=2 * z, parent="canvas")
            dpg.draw_line(((x + w - m) * z, (y + m) * z), ((x + m) * z, (y + h - m) * z), color=c, thickness=2 * z, parent="canvas")

    def draw_trigger(self, uid, rect, col, z, editing):
        """Knop: een cirkel die na een klik even oplicht."""
        x, y, w, h = rect
        r = max(3.0, min(w, h) / 2 - 4)
        lit = time.time() - self.cv.graph.nodes[uid].get("flash", 0) < 0.15
        dpg.draw_circle(((x + w / 2) * z, (y + h / 2) * z), r * z, color=col if col != TEXT else WIRE,
                        fill=SEL if lit else WIDGET_FILL, thickness=1.5 * z, parent="canvas")

    def draw_numbox(self, uid, rect, col, z, editing):
        """Getalbox als invoer: driehoekje links (daar sleep je de box), daarnaast de waarde."""
        x, y, w, h = rect
        c = col if col != TEXT else WIRE
        dpg.draw_triangle(((x + 4) * z, (y + 5) * z), ((x + 4) * z, (y + h - 5) * z), ((x + NUMBOX_TRI - 3) * z, (y + h / 2) * z),
                          color=c, fill=c, parent="canvas")
        if not editing:
            t = self.cv.typing
            if t is not None and t["uid"] == uid:            # aan het typen: de tekst met een streepje als cursor, in de kleur van een selectie
                txt, c2 = t["text"] + "_", SEL
            else:
                txt, c2 = f"{self.cv.widget_value(uid):.6g}", col
            dpg.draw_text(((x + NUMBOX_TRI + 2) * z, (y + (h - 13) / 2) * z), txt, color=c2, size=13 * z, parent="canvas")

    def draw_meter(self, uid, rect, col, z, editing):
        """VU-meter: een balk van onder naar boven, -60 dB (leeg) tot 0 dB (vol); rood vanaf 0 dB (clippen)."""
        x, y, w, h = rect
        v = self.view_value(uid)
        if v is None or v <= 1e-6:
            return
        t = max(0.0, min(1.0, (20 * math.log10(v) + 60) / 60))
        if t > 0:
            dpg.draw_rectangle(((x + 2) * z, (y + h - 2 - (h - 4) * t) * z), ((x + w - 2) * z, (y + h - 2) * z),
                               color=RED if v >= 1.0 else GREEN, fill=RED if v >= 1.0 else GREEN, parent="canvas")

    # ---- opslaan / laden ------------------------------------------------------------------
    def _snapshot(self):
        return json.dumps(self.cv.root.to_dict(), sort_keys=True)

    def unsaved(self):
        """Is er in de editor iets dat niet in een bestand staat? (Een lege, nooit opgeslagen patch telt niet.)"""
        if self._saved_snapshot is None:
            return bool(self.cv.root.nodes)
        return self._snapshot() != self._saved_snapshot

    def write_patch(self, path):
        """Schrijft de patch. In een project (een map met subpatchers/) ook de subpatches die nieuw of hier veranderd zijn."""
        left = {}
        try:
            if subfiles.is_project(path):
                left = subfiles.save_all(self.cv.root, subfiles.sub_dir(path))   # eerst: zet "synced" in de patch
            with open(path, "w", encoding="utf-8") as f:
                json.dump(dict(self.cv.root.to_dict(), update_hz=self.update_hz), f, indent=1)
        except OSError as e:
            self.set_msg(f"opslaan mislukt: {e}")
            return False
        self.cur_path, self._saved_snapshot = path, self._snapshot()
        self.set_project(path)
        self.set_msg(f"opgeslagen: {path}" + self.sync_note(left))
        return True

    def set_project(self, path):
        """De subpatchers-map van het project van `path` (of geen, voor een los bestand)."""
        self.cv.sub_folder = subfiles.sub_dir(path) if subfiles.is_project(path) else None
        self.refresh_sub_status()

    def refresh_sub_status(self):
        self._sub_check = time.time()
        self.sub_status = subfiles.statuses(self.cv.root, self.cv.sub_folder) if self.cv.sub_folder else {}

    @staticmethod
    def sync_note(left):
        """Melding voor subpatches die niet synchroon zijn met hun bestand."""
        if not left:
            return ""
        return "; niet synchroon: " + ", ".join(f"{k} ({subfiles.TEXT[v]})" for k, v in sorted(left.items())) + \
            " - rechtsklik op de box: opnieuw laden of opslaan naar bestand"

    def save(self, *_):
        path = dpg.get_value(self.file_name)
        if not subfiles.is_project(path):                       # een los bestand: eerst een project van maken
            self.set_msg("deze patch staat nog niet in een projectmap: kies een plek en een naam (Opslaan als)")
            return self.save_as()
        self.write_patch(path)

    def save_as(self, *_):
        """Opent de bestandskiezer in de map van het huidige bestand, met de huidige naam voorgevuld."""
        cur = os.path.abspath(dpg.get_value(self.file_name) or "patch.json")
        name = os.path.splitext(os.path.basename(cur))[0] or "patch"
        dpg.configure_item("saveas_dlg", default_path=os.path.dirname(cur), default_filename=name, show=True)

    def on_save_as(self, sender, app_data, *_):
        path = (app_data or {}).get("file_path_name", "")
        if not path:
            return
        while path.lower().endswith(".json.json"):            # de kiezer plakt het filter er soms nog eens achter
            path = path[:-5]
        path = subfiles.project_path(path)                   # <map>/<naam>/<naam>.json, of in een bestaand project
        try:
            os.makedirs(subfiles.sub_dir(path), exist_ok=True)
        except OSError as e:
            return self.set_msg(f"opslaan mislukt: {e}")
        if self.write_patch(path):
            dpg.set_value(self.file_name, path)

    def open_file(self, *_):
        """Openen...: de bestandskiezer in de map van het huidige bestand."""
        cur = os.path.abspath(dpg.get_value(self.file_name) or "patch.json")
        dpg.configure_item("open_dlg", default_path=os.path.dirname(cur), show=True)

    def on_open(self, sender, app_data, *_):
        path = (app_data or {}).get("file_path_name", "")
        while path.lower().endswith(".json.json"):            # de kiezer plakt het filter er soms nog eens achter
            path = path[:-5]
        if path:
            self.open_dropped([path])

    def open_dropped(self, paths):
        """Bestanden uit de Verkenner op het venster gesleept: open het eerste .json-bestand (met de vraag om eerst op te slaan)."""
        js = [p for p in paths if p.lower().endswith(".json")]
        if not js:
            return self.set_msg("losgelaten bestand is geen .json")
        if self._load_pending:
            return self.set_msg("beantwoord eerst de vraag over opslaan")
        dpg.set_value(self.file_name, js[0])
        self.request_load()

    def request_load(self, *_):
        """Laden: eerst vragen wat er met de huidige, niet opgeslagen patch moet gebeuren."""
        if self.unsaved():
            dpg.set_value(self.load_text, f"De huidige patch ({self.cur_path or 'nog zonder naam'}) is niet opgeslagen. "
                                          f"Wil je hem opslaan voordat je '{dpg.get_value(self.file_name)}' opent?")
            dpg.configure_item("load_modal", show=True)
            self._load_pending = True
        else:
            self.load()

    def load_answer(self, what):
        dpg.configure_item("load_modal", show=False)
        self._load_pending = False
        if what == "cancel":
            return self.set_msg("laden geannuleerd")
        if what == "save":
            path = self.cur_path
            if not path:                                       # nog geen bestand: kies een naam die niets overschrijft
                path = "patch.json"
                if os.path.exists(path):
                    path = time.strftime("patch-%Y%m%d-%H%M%S.json")
            if not self.write_patch(path):
                return
        self.load()

    def load(self, *_):
        path = dpg.get_value(self.file_name)
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
                g = Graph.from_dict(data)
        except (OSError, ValueError, KeyError, GraphError) as e:
            return self.set_msg(f"laden mislukt: {e}")
        try:
            self.update_hz = max(1, min(100, int(data.get("update_hz", self.update_hz))))
        except (TypeError, ValueError, AttributeError):
            pass
        dpg.set_value(self.update_input, self.update_hz)
        self.cv.set_graph(g)
        self.cur_path, self._saved_snapshot = path, self._snapshot()
        self.set_project(path)
        self.cv.fix_overlaps()                  # na de momentopname: verschoven boxes tellen als niet opgeslagen (Ctrl+Z zet terug)
        self.cellvals.clear()
        self.set_msg(f"geladen: {path}" + self.sync_note({k: v for k, v in self.sub_status.items() if v in subfiles.OUT_OF_SYNC}))
        self.mark_dirty()

    # ---- verbinding -------------------------------------------------------------------------
    def auto_select_port(self):
        """Is er precies een poort, dan kiezen we die (en verbinden kort daarna); bij meerdere kiezen we niets."""
        self.refresh_ports()
        if not self.link and len(self._port_map) == 1:
            label = next(iter(self._port_map))
            dpg.set_value(self.port_combo, label)
            self.auto_connect_at = time.time() + 0.1             # even wachten tot de poort echt vrij is

    def on_port_combo(self, sender, label):
        """Een poort kiezen in het uitklapmenu verbindt meteen."""
        if not self.link:
            self.connect_to(self._port_map.get(label, label).split(" - ")[0].strip())

    def refresh_ports(self, *_):
        ports = list_port_labels()
        self._port_map = {label: dev for dev, label in ports}
        dpg.configure_item(self.port_combo, items=[label for _, label in ports])

    def toggle_connect(self, *_):
        if self.link:
            self.flush_save()
            return self.disconnect("verbinding gesloten; de graph blijft op de MCU draaien")
        label = dpg.get_value(self.port_combo)
        self.connect_to(self._port_map.get(label, label))

    def connect_to(self, port):
        port = (str(port) if port else "").split(" - ")[0].strip()          # lijsttekst -> apparaatnaam (COM4)
        if not port or port == "None":
            return self.set_msg("kies eerst een COM-poort")
        try:
            self.link = SerialLink(port, SPEC["baud"])
        except Exception as e:
            self.link = None
            return self.set_msg(f"openen van {port} mislukt: {e}")
        dpg.set_item_label(self.connect_btn, "Disconnect")
        self.set_status(f"o verbinden met {port}...", WARN_AMBER)
        self.pong, self.ping_tries = None, 0
        self._settings_sent = None
        self._meta_sent = None                                  # onbekend wat er in de meta van deze MCU staat: de eerste opslag stuurt alles
        self.device.reset()                                     # nieuwe sessie: eerst RESET, dan alles opnieuw
        self.mark_dirty(RESET_WAIT)

    def disconnect(self, text):
        if self.link:
            self.link.close()
            self.link = None
        dpg.set_item_label(self.connect_btn, "Connect")
        self.set_status("o niet verbonden", ERR_RED)
        self.cellvals.clear()
        self.act, self.cpu, self.blocksize = None, None, 0
        self.prof_on, self.prof, self._prof_buf = False, {}, None
        dpg.set_value(self.prof_chk, False)
        dpg.configure_item(self.ovl_combo, show=False)
        self.last_midi, self._last_seq, self.learn, self._meta_sent = None, None, None, None
        self.last_midi_out, self._last_out_seq = None, None
        self.pong = None
        self.sync_state, self.dump, self.save_at, self.save_inflight = None, None, None, False
        dpg.configure_item("sync_modal", show=False)
        self.set_msg(text)

    # ---- programma sturen en terugkoppeling ----------------------------------------------------
    def mark_dirty(self, delay=0.05):
        self.dirty = True
        self.push_at = time.time() + delay

    def cells_div(self):
        """Milliseconden tussen twee CELLS-berichten, zo dat elke getalbox ongeveer update_hz keer per seconde ververst wordt."""
        chunks = max(1, -(-(self.compiled.watch_n if self.compiled else 0) // proto.CELLS_CHUNK))
        return max(1, min(65535, round(self.pong["report_hz"] / (self.update_hz * chunks))))

    def adopt_settings(self, watch):
        """Graph uit de MCU geladen: dan hoort ook zijn vernieuwsnelheid in de werkbalk."""
        if not self.pong:
            return
        chunks = max(1, -(-watch // proto.CELLS_CHUNK))
        div = max(1, int(self.pong.get("cells_div", 1)))
        self.update_hz = max(1, min(100, round(self.pong["report_hz"] / (div * chunks))))
        dpg.set_value(self.update_input, self.update_hz)
        self._settings_sent = div

    def on_settings(self, *_):
        try:
            self.update_hz = max(1, min(100, int(dpg.get_value(self.update_input))))
        except (TypeError, ValueError):
            return
        self.send_settings()
        self.schedule_save()

    def send_settings(self, force=False):
        if not self.link or self.pong is None:
            return
        cur = self.cells_div()
        if force or cur != self._settings_sent:
            try:
                self.link.send_frames([proto.msg_settings(cur)])
            except Exception as e:
                return self.disconnect(f"versturen mislukt: {e}")
            self._settings_sent = cur

    def push_program(self):
        if self.sync_state:
            return self.mark_dirty(0.3)                        # eerst afmaken welke graph we houden
        self.dirty = False
        if self.link and self.pong is None:                     # eerst weten wat de firmware kan
            if self.ping_tries >= PING_TRIES:
                return self.set_msg("geen antwoord van de MCU: staat de firmware erop en klopt de baudrate?")
            self.ping_tries += 1
            self.link.ping()
            return self.mark_dirty(0.5)
        try:
            c = self.device.compile(self.cv.root, dry=self.link is None)
        except GraphError as e:
            if e.uid in self.cv.root.nodes:
                self.err_until[e.uid] = float("inf")                # rood tot de fout weg is
            inner = getattr(e, "inner_uid", None)
            if inner is not None:
                self.err_until[inner] = float("inf")                # (de box in het subpatch zelf, als je daar kijkt)
            return self.set_msg(f"graph niet gestuurd: {e}")    # de MCU draait gewoon het vorige programma door
        if self.compiled is None or c.offsets != self.compiled.offsets:
            self.prof = {}                                      # andere instructies: de oude meting klopt niet meer
        self.compiled = c
        self.update_room(c)
        self.err_until = {u: v for u, v in self.err_until.items() if v != float("inf")}
        self.cell_uid = c.uid_of_cell()
        self.cv.delays, self.cv.delay_wires = c.delays, c.delay_wires
        if self.link:
            fresh = self.device._need_reset                    # na een RESET de instellingen opnieuw sturen
            try:
                self.link.send_frames(self.device.frames(c))
            except Exception as e:
                self.device.reset()
                return self.disconnect(f"versturen mislukt: {e}")
            self.send_settings(force=fresh)
            self.schedule_save()
            self.set_msg(f"{len(c.order)} nodes gestuurd ({len(c.program)} bytes)"
                         + (f", {len(c.delays)} draad(en) met een sample vertraging" if c.delays else ""))

    # ---- keuze bij verbinden, graph uit de MCU halen -----------------------------------------
    def ask_sync(self):
        n = self.pong["prog_len"]
        dpg.set_value(self.sync_text, f"Op de MCU draait al een graph ({n} bytes programma), en in de editor staat ook een patch.\n\n"
                      "Wil je de graph uit de MCU laden (jouw huidige patch in de editor wordt dan vervangen), "
                      "of de patch uit de editor naar de MCU uploaden (de graph daar wordt dan vervangen)?")
        dpg.configure_item("sync_modal", show=True)
        self.sync_state = "ask"

    def choose_upload(self, *_):
        dpg.configure_item("sync_modal", show=False)
        self.sync_state = None
        self.device.reset()
        self.send_overload()
        self.mark_dirty(0.0)

    def choose_load(self, *_):
        dpg.configure_item("sync_modal", show=False)
        self.request_dump()

    def request_dump(self):
        if not self.link:
            return
        self.sync_state = "dump"
        dv = self.device
        self.dump = {"plen": 0, "watch": 0, "prog": bytearray(dv.prog_bytes), "cells": [0] * dv.cells, "meta": bytearray(dv.meta_bytes)}
        self.dump_deadline = time.time() + DUMP_TIMEOUT
        self.link.send_frames([proto.msg_dump()])
        self.set_msg("graph uit de MCU ophalen...")

    def on_dump(self, kind, data):
        d = self.dump
        if d is None or self.sync_state != "dump":
            return
        if kind == proto.DUMP_HEAD:
            d["plen"], d["watch"] = data[:2]
            d["ctrl"] = data[2] if len(data) > 2 else 0
            d["ovl"] = data[3] if len(data) > 3 else 0
        elif kind == proto.DUMP_PROG:
            d["prog"][data[0]:data[0] + len(data[1])] = data[1]
        elif kind == proto.DUMP_CELLS:
            d["cells"][data[0]:data[0] + len(data[1])] = data[1]
        elif kind == proto.DUMP_META:
            d["meta"][data[0]:data[0] + len(data[1])] = data[1]
        elif kind == proto.DUMP_END:
            self.sync_state = None
            prog, how = bytes(d["prog"][:d["plen"]]), ""
            try:
                g = self.device.adopt(d["plen"], d["watch"], prog, d["cells"], bytes(d["meta"]), d.get("ctrl", 0))
                rec = unpack_patch(bytes(d["meta"]))            # de complete patch (subpatches, namen), als de editor hem bewaard heeft
                self._recalled_file = None
                if rec is not None:
                    try:
                        g = self.device.recall(rec, prog, d["cells"])
                        self._recalled_file = rec.get("file")
                        how = " (complete patch" + (f" '{rec['file']}'" if rec.get("file") else "") + ")"
                    except GraphError as e:
                        how = f" (plat: {e})"
                c = self.device.compile(g, dry=True)
            except GraphError as e:
                self.device.reset()
                return self.set_msg(f"graph uit de MCU laden mislukt: {e}")
            self.cv.set_graph(g)
            self.cellvals.clear()
            self.adopt_settings(d["watch"])
            self._saved_snapshot = self._snapshot()
            self.cv.fix_overlaps()                              # overlappende boxes uit elkaar (Ctrl+Z zet ze terug)
            self.compiled, self.cell_uid, self.cv.delays, self.cv.delay_wires = c, c.uid_of_cell(), c.delays, c.delay_wires
            self.ovl = d.get("ovl", 0) if d.get("ovl", 0) < len(OVL_LABELS) else 0
            dpg.set_value(self.ovl_combo, OVL_LABELS[self.ovl])
            self._meta_sent = bytes(d["meta"])                  # wat er nu werkelijk in de meta van de MCU staat
            self.dump = None
            self.set_msg(f"graph uit de MCU geladen: {len(g.nodes)} boxes{how}")
            if c.program != prog:                               # niet precies terug te bouwen: laat de PC het verschil sturen
                self.mark_dirty(0.2)

    # ---- bewaren in de MCU ------------------------------------------------------------------
    def meta_bytes(self):
        """Wat de editor in de meta-ruimte van de MCU zet: posities (per uitgangscel), de mc-tabel en, als er ruimte is,
        de complete patch met subpatches, namen en MIDI-learn (zie compiler.pack_patch)."""
        meta = bytearray(self.device.meta_bytes)
        if self.compiled:
            root, o = self.cv.root, self.device.out_cells
            poff = patch_offset(len(meta))
            for uid, cell in self.compiled.out_cell.items():
                if uid in root.nodes and 2 * cell + 1 < 2 * o:
                    x, y = root.nodes[uid]["pos"]
                    meta[2 * cell], meta[2 * cell + 1] = max(1, min(255, round(x / 16))), max(1, min(255, round(y / 16)))   # nooit 0: (0, 0) betekent 'geen box'
            flat = flatten(root)[0]                             # de mc-tabel volgt de platte graph (die bouwt adopt() terug), ook met subpatches
            if all(u in self.compiled.chan or TYPES[n["type"]]["kind"] == "virtual" for u, n in flat.nodes.items()):
                table = build_mc_table(flat, self.compiled, (poff or len(meta)) - 2 * o)
                if table is None:
                    if not self._mc_warned:
                        self._mc_warned = True
                        self.set_msg("mc-boxen te groot om terug te laden uit de MCU (ze werken wel); laden geeft gewone boxes")
                else:
                    self._mc_warned = False
                    meta[2 * o:2 * o + len(table)] = table
            if poff is not None:
                pk = self.packed_patch()
                if len(pk) <= len(meta) - poff:
                    meta[poff:poff + len(pk)] = pk
                    self._patch_warned = False
                elif not self._patch_warned:
                    self._patch_warned = True
                    self.set_msg(f"patch te groot om compleet in de MCU te bewaren ({len(pk)} bytes); "
                                 "laden uit de MCU geeft dan een platte graph")
        return bytes(meta)

    def packed_patch(self):
        """De patch ingepakt voor de meta-ruimte; onthouden zolang patch en celindeling niet veranderen."""
        key = (self._snapshot(), id(self.compiled), tuple(sorted(self.device._s.bufs.items())))
        if key != self._pk_key:
            name = os.path.basename(self.cur_path) if self.cur_path else self._recalled_file
            self._pk = pack_patch(self.cv.root, self.compiled, self.device._s.bufs, {"file": name} if name else None)
            self._pk_key = key
        return self._pk

    def set_autosave(self, on):
        self.autosave = on
        if not on:
            self.save_at = None                                # een al geplande opslag vervalt

    def schedule_save(self):
        if self.autosave and self.link:
            self.save_at = time.time() + SAVE_DELAY

    def maybe_save(self):
        now = time.time()
        if not self.link or self.pong is None or self.sync_state or self.dirty or self.compiled is None:
            return
        if now - self._meta_check > 0.3:                      # boxes verplaatst? dan ook de posities bewaren
            self._meta_check = now
            try:
                changed = self.meta_bytes() != self._meta_sent
            except GraphError:                                 # de patch heeft nu een fout: niets bewaren
                changed = False
            if self.autosave and self.save_at is None and changed:
                self.schedule_save()
        if self.save_at is not None and now >= self.save_at:
            self.save_now()

    def save_now(self, *_):
        self.save_at = None
        if not self.link or self.pong is None or self.dirty or self.compiled is None:
            return self.set_msg("nog niet verbonden of nog niet gestuurd: niets te bewaren")
        try:
            meta = self.meta_bytes()
        except GraphError as e:
            return self.set_msg(f"niet bewaard: de patch heeft een fout ({e})")
        old, C = self._meta_sent, proto.META_CHUNK
        if old is not None and len(old) != len(meta):
            old = None
        # alleen de stukken die veranderd zijn (de meta is 16 kB); weet de editor niet wat er staat, dan alles
        frames = [proto.msg_meta_write(o, meta[o:o + C]) for o in range(0, len(meta), C) if old is None or old[o:o + C] != meta[o:o + C]]
        frames.append(proto.msg_save())
        try:
            self.link.send_frames(frames)
        except Exception as e:
            return self.disconnect(f"versturen mislukt: {e}")
        self._meta_sent = meta
        self.save_inflight = True

    def flush_save(self, timeout=None):
        """Voor het sluiten: een lopende of geplande opslag afmaken (wachten op SAVED)."""
        if self.link and self.save_at is not None and not self.dirty:
            self.save_now()
        end = time.time() + (3.0 if timeout is None else timeout)
        while self.link and self.save_inflight and time.time() < end:
            self.poll_events()
            time.sleep(0.02)

    def resync(self):
        """Begin opnieuw: nieuwe sessie (RESET) en alles opnieuw sturen. Hoogstens een keer per seconde."""
        now = time.time()
        if now - self._last_resync < 1.0:
            return
        self._last_resync = now
        self.device.reset()
        self._meta_sent = None                                 # na een fout of herstart van de MCU: bij de volgende opslag alles sturen
        self.mark_dirty(0.1)

    def poll_events(self):
        if self.sync_state == "dump" and time.time() > self.dump_deadline:
            self.sync_state, self.dump = None, None
            self.set_msg("de MCU antwoordde niet op het ophalen van de graph")
        while self.link:
            try:
                ev = self.link.events.get_nowait()
            except queue.Empty:
                break
            kind = ev[0]
            if kind == "cells" and not self.dirty:
                for k, v in enumerate(ev[2]):
                    self.cellvals[ev[1] + k] = v
                self.sync_bound_widgets()
            elif kind == "pong":
                if self.pong is not None:
                    continue                                    # een dubbele PONG van een herhaalde ping
                if ev[1]["version"] != SPEC["protocol_version"]:
                    self.set_msg(f"firmware spreekt protocol {ev[1]['version']}, deze editor {SPEC['protocol_version']}: "
                                 "bouw de firmware opnieuw met deze DaisyVizz-versie")
                    self.ping_tries = PING_TRIES
                else:
                    self.pong = ev[1]
                    self.device.configure(self.pong)            # limieten en ondersteunde nodes, en nieuwe sessie
                    canvas_mod.MAX_NODES = self.device.out_cells
                    self.set_status("* MCU verbonden", OK_GREEN)
                    if self.pong["flags"] & 2:
                        self.link.profile(False)                # een profiler van een vorige sessie stoppen
                    dpg.configure_item(self.ovl_combo, show=bool(self.pong["flags"] & 4))
                    theirs, mine = self.pong["prog_len"] > 0, len(self.cv.root.nodes) > 0
                    if theirs and mine:
                        self.ask_sync()
                    elif theirs:
                        self.request_dump()                     # neemt ook de overbelastingsmodus van de MCU over
                    else:
                        self.send_overload()
                        self.mark_dirty(0.0)
            elif kind == "dump":
                self.on_dump(ev[1], ev[2])
            elif kind == "saved":
                self.save_inflight = False
                self.set_msg("graph bewaard in het geheugen van de MCU")
            elif kind == "learned":
                self.on_learned(ev[1], ev[2], ev[3])
            elif kind == "profile":
                self.on_profile(ev[1])
            elif kind == "error" and ev[1] == "BAD_CMD" and ev[2] == SPEC["commands"]["PROFILE"]:
                self.stop_profile("de firmware kan niet meten: geen klok voor de profiler (setProfiler) ingesteld")
            elif kind == "error":
                name, detail = ev[1], ev[2]
                uid = self.compiled.offsets.get(detail) if self.compiled and name in ("BAD_OP", "BAD_IMM", "BAD_ADDR") else None
                if uid is not None:
                    top = self.compiled.owner.get(uid, uid)             # een box in een subpatch: ook de patcher-box rood
                    self.err_until[top] = self.err_until[uid] = time.time() + ERR_SHOW_S
                    uid = top
                self.set_msg(f"MCU-fout {name} ({detail})"
                             + (f" bij '{self.cv.text_of(uid)}'" if uid in self.cv.graph.nodes else ""))
                self.resync()
            elif kind == "stats":
                s = ev[1]
                self.show_stats(s)
                if self.compiled and not self.dirty and s["prog_len"] != len(self.compiled.program):
                    self.resync()                               # de MCU heeft een ander programma: herstart of verloren frame
            elif kind == "activity":
                a, now = ev[1], time.time()
                self.act = {"in": [v / 255 for v in a["in"]], "out": [v / 255 for v in a["out"]], "t": now}
                for k in ("in", "out"):
                    if a["midi_" + k]:
                        self.midi_t[k] = now
                if "last" in a and a["last"][0] >= 0x80 and a["last_seq"] != self._last_seq:
                    fresh = self._last_seq is not None              # het eerste bericht na verbinden kan al oud zijn
                    self._last_seq = a["last_seq"]
                    self.last_midi = (a["last"], now if fresh else now - 10.0)
                if "last_out" in a and a["last_out"][0] >= 0x80 and a["last_out_seq"] != self._last_out_seq:
                    fresh = self._last_out_seq is not None
                    self._last_out_seq = a["last_out_seq"]
                    self.last_midi_out = (a["last_out"], now if fresh else now - 10.0)
            elif kind == "closed":
                self.disconnect(f"verbinding verbroken: {ev[1]}")

    # ---- overbelasting ------------------------------------------------------------------------
    def set_overload(self, mode):
        """Keuzelijst: wat de audio doet als de patch te zwaar is. Meteen naar de MCU, en (auto-)opslaan bewaart het daar."""
        self.ovl = mode
        self.send_overload()
        self.schedule_save()

    def send_overload(self):
        if self.link and self.pong is not None and self.pong["flags"] & 4:
            self.link.overload(self.ovl)

    # ---- profiler ---------------------------------------------------------------------------
    def set_profile(self, on):
        """Vinkje 'cpu per box': de MCU meet per instructie de rekentijd en stuurt elke seconde een PROFILE."""
        if on and (not self.link or self.pong is None):
            return self.stop_profile("cpu per box: kies eerst een poort en verbind")
        if on and not self.pong["flags"] & 2:
            return self.stop_profile("cpu per box: deze firmware heeft geen klok voor de profiler (setProfiler)")
        self.prof_on, self.prof, self._prof_buf = on, {}, None
        if self.link:
            self.link.profile(on)
        self.set_msg("cpu per box: meten... (elke seconde nieuw)" if on else "", False)

    def stop_profile(self, text):
        self.prof_on, self.prof, self._prof_buf = False, {}, None
        dpg.set_value(self.prof_chk, False)
        self.set_msg(text)

    def on_profile(self, d):
        """Een stuk van een meting: steekproeven per instructie in programmavolgorde. Compleet: per box het deel van de rekentijd."""
        if not self.prof_on:
            return
        if d["first"] == 0:
            self._prof_buf = []
        buf = self._prof_buf
        if buf is None or len(buf) != d["first"]:
            self._prof_buf = None                               # een stuk gemist: wacht op de volgende meting
            return
        buf.extend(d["hits"])
        if len(buf) < d["ninstr"]:
            return
        self._prof_buf = None
        c = self.compiled
        if c is None or self.dirty or d["ninstr"] != len(c.offsets) or not d["total"]:
            return                                              # ander programma dan wat de editor nu heeft
        prof = {}                                               # deel van de rekentijd = deel van een blok
        for off, hits in zip(sorted(c.offsets), buf):
            uid = c.offsets[off]
            prof[uid] = prof.get(uid, 0.0) + 100.0 * hits / d["total"]
        self.prof = prof

    def box_load(self, uid):
        """% van een blok voor een box in de huidige weergave; een patcher telt alles erin op. None: geen instructies."""
        f = self.cv.fid(uid)
        n = self.cv.graph.nodes[uid]
        sub = n.get("sub") if n.get("sub") is not None else (macro_sub(n, f) if TYPES[n["type"]]["kind"] == "macro" else None)
        fids = [f] + ([g for g, _ in walk_fids(sub, f)] if sub is not None else [])   # lookup/bank: de nodes waar hij uit bestaat
        vals = [self.prof[g] for g in fids if g in self.prof]
        return sum(vals) if vals else None

    def set_msg(self, text, error=None):
        """Melding onder de werkbalk; meldingen over een fout blijven rood staan tot er iets nieuws te melden is."""
        self.note = text
        self.note_err = any(w in text.lower() for w in ERROR_WORDS) if error is None else error
        if text:
            self.add_log(text, "err" if self.note_err else "info")

    # ---- meldingenvenster -----------------------------------------------------------------
    def add_log(self, text, kind="info"):
        """Bewaart een melding (met tijd) voor het meldingenvenster; dezelfde melding direct na elkaar telt een keer."""
        if self.log and self.log[-1][1] == text:
            return
        self.log.append((time.time(), text, kind))
        if not self.log_open and kind == "err":
            self._log_unseen += 1

    def build_log(self):
        with dpg.window(tag="log_win", label="Meldingen", show=False, width=700, height=360, pos=[160, 110],
                        on_close=lambda *_: self.toggle_log(False)):
            dpg.add_button(label="Wissen", callback=lambda *_: self.clear_log())
            with dpg.child_window(tag="log_list", border=True, height=-1):
                pass

    def toggle_log(self, show=None):
        self.log_open = (not self.log_open) if show is None else show
        dpg.configure_item("log_win", show=self.log_open)
        if self.log_open:
            self._log_unseen, self._log_shown = 0, None       # opnieuw vullen

    def clear_log(self):
        self.log.clear()
        self._log_unseen, self._log_shown = 0, None

    def update_log(self):
        """Werkt de knop (aantal nieuwe fouten) en, als het venster open is, de lijst bij."""
        dpg.configure_item(self.log_btn, label=f"Messages ({self._log_unseen})" if self._log_unseen else "Messages")
        key = (len(self.log), self.log[-1] if self.log else None)
        if not self.log_open or key == self._log_shown:
            return
        self._log_shown = key
        dpg.delete_item("log_list", children_only=True)
        colors = {"err": ERR_RED, "warn": WARN_AMBER, "info": WHITE}
        for t, text, kind in reversed(self.log):              # nieuwste bovenaan
            dpg.add_text(f"{datetime.datetime.fromtimestamp(t):%H:%M:%S}  {text}", parent="log_list", wrap=660, color=colors.get(kind, WHITE))

    def update_room(self, c):
        """Toont hoeveel boxes, programmabytes en cellen het programma gebruikt van wat de MCU heeft."""
        dv = self.device
        used = [("boxes", c.boxes_used, dv.out_cells, ""), ("programma", len(c.program), dv.prog_bytes, " B"),
                ("cellen", c.cells_used, dv.cells, "")]
        dpg.set_value(self.room_text, "   ".join(f"{name} {u}/{cap}{unit}" for name, u, cap, unit in used))
        full = any(cap and u >= ROOM_WARN * cap for _n, u, cap, _x in used)
        dpg.configure_item(self.room_text, color=WARN_AMBER if full else TOOL_GRAY)

    def show_stats(self, s):
        """Statusregel: verbonden, programmagrootte en hoe vol de MCU zit (duur van de langste process() t.o.v. een blok)."""
        parts = ["* MCU", f"{s['prog_len']} B"]
        color = OK_GREEN
        self.blocksize = s.get("blocksize", 0)
        sr = self.pong["sample_rate"] if self.pong else SPEC["sample_rate"]
        self.cpu = round(100 * s["max_load_us"] * sr / (self.blocksize * 1e6)) if s["max_load_us"] and self.blocksize else None
        if self.cpu is not None:
            parts.append(f"{s['max_load_us']} us/blok")
            if self.cpu >= LOAD_WARN:
                color = ERR_RED
        used, cap = self.device.mem_usage()                      # de pool op de MCU: de editor maakt de indeling, dus weet hij wat er bezet is
        parts.append(f"geheugen {used / 1048576:.1f} / {cap / 1048576:.0f} MB")
        if s["overruns"]:
            parts.append(f"{s['overruns']} overruns/s")
            color = ERR_RED
        self.set_status(" | ".join(parts), color)

    def set_status(self, text, color):
        dpg.set_value(self.status, text)
        dpg.configure_item(self.status, color=color)

    # ---- ongedaan maken, uitlijnen, beeld --------------------------------------------------------
    def do_encapsulate(self):
        self.cv.encapsulate()

    def do_leave(self):
        if self.cv.leave():
            self.after_view_change()

    def after_view_change(self):
        dpg.set_value(self.crumb, self.cv.breadcrumb() if self.cv.path else "")
        dpg.configure_item(self.back_btn, show=bool(self.cv.path))
        self.fit_view()

    def do_copy(self):
        """Ctrl+C: de selectie als JSON op het systeemklembord, zodat je hem ook in een andere geopende editor kunt plakken."""
        if self.cv.copy_selection():
            try:
                dpg.set_clipboard_text(self.cv.clipboard_json)
            except Exception:                                   # noqa: BLE001  geen systeemklembord beschikbaar: het interne klembord blijft werken
                pass

    def do_paste(self, pos):
        """Ctrl+V: JSON van het systeemklembord (ook uit een andere editor); anders het interne klembord."""
        try:
            text = dpg.get_clipboard_text()
        except Exception:                                       # noqa: BLE001
            text = ""
        if text and self.cv.paste_json(text, pos):
            if canvas_mod.is_patch_json(text):                   # de inhoud van een patchbestand: zeg wat er gebeurd is
                self.set_msg(f"patch geplakt als {len(self.cv.sel)} boxes in deze weergave (Ctrl+Z maakt het ongedaan)")
        else:
            self.cv.paste(pos)

    def do_undo(self):
        self.cv.undo()
        if self.text_mode:
            self.refresh_text()

    def do_redo(self):
        self.cv.redo()
        if self.text_mode:
            self.refresh_text()

    # ---- code editor ---------------------------------------------------------------------------------
    def set_text_mode(self, on):
        """Alleen code (True) of alleen nodes (False)."""
        self.set_view("code" if on else "nodes")

    def set_view(self, view):
        """Weergave kiezen: nodes, code of split. Naar alleen nodes kan alleen als de code klopt."""
        if view not in VIEWS or view == self.view:
            self._show_view(self.view)
            return
        cv, old = self.cv, self.view
        if cv.edit is not None:
            cv.cancel_edit()
        if old == "nodes":
            if not self.refresh_text():
                self._show_view(old)
                return
        elif view == "nodes" and (self._code_at is not None or self.tm_err is not None):
            if not self.apply_code():
                self._show_view(old)
                return self.set_msg(f"eerst de fout in de code oplossen: {self.tm_err}", True)
        if view == "code":
            while cv.path:                                   # alleen code: de tekst is de hele patch
                cv.leave()
        if old == "code":
            cv.sel, cv.sel_links = set(), set()
        self.view, self.text_mode = view, view == "code"
        self._split_sig = self._graph_sig()
        self.layout_views()
        if view == "code":
            dpg.focus_item("code")
        self._show_view(view)
        self._panel_key = self._gutter_key = None

    def _show_view(self, view):
        """Het vinkje in het menu View bij de weergave `view`."""
        for v, item in self.view_items.items():
            dpg.set_value(item, v == view)

    def layout_views(self):
        """Laat zien wat bij de weergave hoort; in de split de breedte van de code (links)."""
        v = self.view
        dpg.configure_item("area", show=v != "code", width=-1)
        dpg.configure_item("split_bar", show=v == "split")
        dpg.configure_item("text_area", show=v != "nodes")
        dpg.configure_item("gui_panel", show=v == "code")
        dpg.configure_item("code_win", width=-PANEL_W - 12 if v == "code" else self._split_px())

    def _total_w(self):
        try:
            return float(dpg.get_viewport_client_width()) - 24
        except Exception:
            return 1200.0

    def _split_px(self):
        t = self._total_w()
        return int(max(SPLIT_MIN, min(t - SPLIT_MIN, t * self.split_w)))

    def _graph_sig(self):
        """Verandert als de graph verandert (een stap ongedaan maken telt), of als er een andere patch is."""
        cv = self.cv
        us, rs = cv.undo_stack, cv.redo_stack
        return (id(cv.root), len(us), id(us[-1]) if us else 0, len(rs), id(rs[-1]) if rs else 0)

    def refresh_text(self):
        """De tekst opnieuw uit de graph maken (na het wisselen, laden of ongedaan maken). False als dat niet kan."""
        try:
            text, keys = graph_to_text(self.cv.root)
        except (TextError, GraphError) as e:
            self.set_msg(f"code editor: {e}", True)
            return False
        dpg.set_value("code", text)
        self.tm_keys, self._tm_root, self._code_at, self.tm_err = keys, self.cv.root, None, None
        self.tm_lines, self._code_prev, self._gutter_key = line_boxes(text, keys), text, None
        self._split_sig = self._graph_sig()
        dpg.set_value(self.code_err, "")
        dpg.configure_item(self.code_err, show=False)
        if any(n.get("sub") is not None for n in self.cv.root.nodes.values()) and text_changes(self.cv.root, text, keys):
            self.set_msg("let op: een lus door een subpatch zonder vertraging krijgt in de code een sample vertraging", True)
        self._panel_key = None
        return True

    def on_code(self):
        self._code_at = time.time() + CODE_DELAY
        text = dpg.get_value("code") or ""
        prev, self._code_prev = self._code_prev, text
        k = next((i for i, (a, b) in enumerate(zip(prev, text)) if a != b), min(len(prev), len(text)))
        e = 0                                               # zoveel tekens aan het einde zijn hetzelfde gebleven
        while e < min(len(prev), len(text)) - k and prev[-1 - e] == text[-1 - e]:
            e += 1
        cur = len(text) - e                                 # de cursor staat achter wat er veranderde
        line = text.count("\n", 0, cur) + 1
        self._code_cur = (line, cur - (text.rfind("\n", 0, cur) + 1))
        self.show_code_line(line)                           # de regel waar je typt blijft in beeld

    def apply_code(self):
        """De tekst lezen; klopt hij, dan wordt hij de graph (en gaat hij naar de MCU). False bij een fout."""
        self._code_at = None
        text = dpg.get_value("code")
        cv = self.cv
        try:
            built = text_to_graph(text, cv.root, self.tm_keys)
        except TextError as e:
            self.tm_err = e
            lines = text.splitlines()
            src = lines[e.line - 1].strip() if e.line and e.line <= len(lines) else ""
            dpg.set_value(self.code_err, f"{e}" + (f"     >  {src}" if src else ""))
            dpg.configure_item(self.code_err, show=True)
            return False
        self.tm_err = None
        dpg.set_value(self.code_err, "")
        dpg.configure_item(self.code_err, show=False)
        before = cv._key(cv.root.to_dict())
        g, root = built.graph, cv.root
        cv._begin()
        root.nodes, root.links, root.outlets = g.nodes, g.links, g.outlets
        root.fixed_delays, root.block_delays = g.fixed_delays, g.block_delays
        root._next_uid = max(root._next_uid, g._next_uid)
        new = {u for u in built.new if u in root.nodes}
        if new:
            cv._untangle(new, set(root.nodes) - new)        # nieuwe boxes niet over andere heen
        keep = cv.path
        try:                                                # in subs en loops: boxes die echt overlappen uit elkaar
            for path in cv._graph_paths():
                if path:
                    cv.path = path
                    cv._untangle(set(cv.graph.nodes), set(), gap=0)
        finally:
            cv.path = keep
        cv._end()
        self.tm_keys = built.keys
        self.tm_lines, self._gutter_key = line_boxes(text, built.keys), None
        try:                                                # het subpatch dat je in de split bekijkt is er niet meer
            cv.graph
        except (KeyError, TypeError, AttributeError):
            cv.path = []
        if cv._key(root.to_dict()) != before:
            self.mark_dirty()
        if built.unused:
            self.set_msg(f"sub {', '.join(built.unused)} wordt nergens gebruikt: in de nodes bestaat hij niet", True)
        return True

    def update_text_mode(self):
        if self.view == "nodes":
            return
        if self.cv.root is not self._tm_root:                # er is een andere patch geladen
            if not self.refresh_text():
                self.set_view("nodes")
                return
        if self._code_at is not None and time.time() >= self._code_at:
            self.apply_code()
            self._split_sig = self._graph_sig()              # de code zelf veranderde de graph: niet opnieuw schrijven
        if self.view == "split":
            self.update_split()
        else:
            self.update_panel()
        self.update_code_area()

    def update_split(self):
        """Split: de rand slepen, en de code volgt de nodes (als je niet in de code aan het typen bent)."""
        if dpg.is_item_active("split_bar"):
            mx = dpg.get_mouse_pos(local=False)[0]
            if self._split_drag is None:
                self._split_drag = (mx, self._split_px())
            x0, w0 = self._split_drag
            t = self._total_w()
            self.split_w = max(SPLIT_MIN, min(t - SPLIT_MIN, w0 + mx - x0)) / t
            dpg.configure_item("code_win", width=self._split_px())
        elif self._split_drag is not None:
            self._split_drag = None
            self.prefs["split_code_w"] = round(self.split_w, 3)
            save_prefs(self.prefs)
        else:
            dpg.configure_item("code_win", width=self._split_px())   # het venster kan van grootte veranderen
        if self._code_at is None and self.tm_err is None and not dpg.is_item_active("code") \
                and self._graph_sig() != self._split_sig:
            self.refresh_text()

    def code_scope(self):
        """De scope (zie line_boxes) van wat het canvas nu toont, of False als die niet in de code staat (een loop)."""
        cv = self.cv
        if not cv.path:
            return None
        parent = cv.root
        for u in cv.path[:-1]:
            parent = parent.nodes[u]["sub"]
        n = parent.nodes.get(cv.path[-1])
        if n is None or TYPES[n["type"]]["kind"] != "sub":
            return False
        real = sub_name(n)
        alias = {v: k[1] for k, v in self.tm_keys.items() if isinstance(k, tuple) and k[:1] == ("subname",)}
        return ("sub", alias.get(real, real))

    def code_line_at(self, my):
        """Het regelnummer onder schermhoogte my in het tekstveld."""
        try:
            top = float(dpg.get_item_rect_min("code")[1])
        except Exception:
            return None
        return int((my - top - CODE_PAD_Y) // self._line_h()) + 1

    def _line_h(self):
        try:
            h = dpg.get_text_size("Ag")
            h = float(h[1]) if h and h[1] else 0.0
        except Exception:
            h = 0.0
        return h if h > 4 else 13.0

    def code_col_at(self, mx):
        """De kolom onder schermpositie mx in het tekstveld (het lettertype heeft letters van gelijke breedte)."""
        try:
            left = float(dpg.get_item_rect_min("code")[0])
            cw = dpg.get_text_size("M")
            cw = float(cw[0]) if cw and cw[0] else 0.0
        except Exception:
            return 0
        return max(0, int(round((mx - left - CODE_PAD_X) / (cw if cw > 2 else 7.0))))

    def _move_cursor(self, cur, lines):
        """De cursor na de toetsen van dit frame: pijltjes, Home/End (met Ctrl: begin/einde van de tekst), PgUp/PgDn.
        Ook met Shift (selecteren) beweegt de cursor. De kolom blijft bij omhoog/omlaag staan, zoals in het tekstveld."""
        def hit(k):
            return k is not None and dpg.is_key_pressed(k)
        line, col = cur
        ctrl = _any_down(KEYS_CTRL)
        n = len(lines)
        line = max(1, min(n, line))
        here = len(lines[line - 1])
        col = min(col, here)
        if hit(KEY_UP):
            line -= 1
        if hit(KEY_DOWN):
            line += 1
        if hit(KEY_PGUP) or hit(KEY_PGDN):
            # het tekstveld bladert met zijn eigen hoogte, en dat is zo hoog als de tekst (de kolom eromheen schuift)
            page = max(1, int(((self._code_h or 0) - CODE_PAD_Y) // self._line_h()))
            line += page if hit(KEY_PGDN) else -page
        if hit(KEY_HOME):
            line, col = (1 if ctrl else line), 0
        if hit(KEY_END):
            line = n if ctrl else line
            col = len(lines[max(1, min(n, line)) - 1])
        if hit(KEY_LEFT):
            text = lines[line - 1]
            if col == 0 and line > 1:
                line, col = line - 1, len(lines[line - 2])
            elif ctrl:                                      # een woord terug
                while col and text[col - 1] in " \t":
                    col -= 1
                while col and (text[col - 1].isalnum() or text[col - 1] == "_"):
                    col -= 1
            else:
                col -= 1
        if hit(KEY_RIGHT):
            text = lines[line - 1]
            if col >= len(text) and line < n:
                line, col = line + 1, 0
            elif ctrl:                                      # een woord verder
                while col < len(text) and (text[col].isalnum() or text[col] == "_"):
                    col += 1
                while col < len(text) and text[col] in " \t":
                    col += 1
            else:
                col += 1
        return max(1, min(n, line)), max(0, col)

    def code_input(self):
        """De cursor in de code bijhouden: Dear PyGui kan hem niet uitlezen. Een klik (of slepen) zet hem onder de muis,
        pijltjes, Home/End en PgUp/PgDn verplaatsen hem, typen zet hem achter wat er veranderde (on_code). Split: een klik
        of een andere regel selecteert de boxes van die regel in de nodes."""
        clicked, self._code_click = self._code_click, False
        if not clicked:
            clicked = dpg.is_mouse_button_clicked(dpg.mvMouseButton_Left) and dpg.is_item_hovered("code")
        text = dpg.get_value("code") or ""
        lines = text.split("\n")
        moved = False
        if clicked or (dpg.is_mouse_button_down(dpg.mvMouseButton_Left) and dpg.is_item_active("code")
                       and dpg.is_item_hovered("code")):
            mx, my = dpg.get_mouse_pos(local=False)
            line = self.code_line_at(my)
            if line is not None:
                line = max(1, min(len(lines), line))
                self._code_cur = (line, min(self.code_col_at(mx), len(lines[line - 1])))
        elif self._code_cur is not None and dpg.is_item_active("code"):
            cur = self._move_cursor(self._code_cur, lines)
            moved = cur[0] != self._code_cur[0]
            self._code_cur = cur
        if self._code_cur is None:
            return
        line = self._code_cur[0]
        if moved:
            self.show_code_line(line)                       # de code schuift mee met de cursor
        if self.view != "split" or (line == self._code_line_sel and not clicked):
            return
        self._code_line_sel = line
        scope, cv = self.code_scope(), self.cv
        if scope is False:
            return
        uids = {u for sc, u in self.tm_lines.get(line, ()) if sc == scope and u in cv.graph.nodes}
        if uids:
            cv.sel, cv.sel_links = uids, set()
            self._sel_seen = frozenset(uids)                # de code hoeft niet naar deze regel te schuiven
            self.show_boxes(uids)

    def show_boxes(self, uids):
        """Schuift het canvas zodat de boxes in beeld zijn (als ze dat nog niet zijn)."""
        cv, z = self.cv, self.zoom
        rs = [cv.rect(u) for u in uids if u in cv.graph.nodes]
        if not rs:
            return
        x0, y0 = min(r[0] for r in rs), min(r[1] for r in rs)
        x1, y1 = max(r[0] + r[2] for r in rs), max(r[1] + r[3] for r in rs)
        w, h = self._area_size()
        sx, sy = dpg.get_x_scroll("area"), dpg.get_y_scroll("area")
        if x0 * z >= sx and x1 * z <= sx + w and y0 * z >= sy and y1 * z <= sy + h:
            return
        dpg.set_x_scroll("area", max(0.0, (x0 + x1) / 2 * z - w / 2))
        dpg.set_y_scroll("area", max(0.0, (y0 + y1) / 2 * z - h / 2))

    def show_code_line(self, line):
        """Schuift de code zodat regel `line` in beeld is."""
        lh = self._line_h()
        try:
            h = float(dpg.get_item_rect_size("code_win")[1])
            sy = float(dpg.get_y_scroll("code_win"))
        except Exception:
            return
        top = CODE_PAD_Y + (line - 1) * lh
        if top < sy:
            dpg.set_y_scroll("code_win", max(0.0, top - lh))
        elif top + 2 * lh > sy + h:
            dpg.set_y_scroll("code_win", top + 2 * lh - h)

    def update_code_area(self):
        """Het tekstveld zo hoog als de tekst (de kolom eromheen schuift) en de regelnummers ernaast: blauw als de
        geselecteerde boxes erbij horen, rood bij een fout."""
        text = dpg.get_value("code") or ""
        n, lh = text.count("\n") + 1, self._line_h()
        try:
            vis = float(dpg.get_item_rect_size("code_win")[1])
        except Exception:
            vis = 600.0
        h = int(max(vis - 4, (n + 2) * lh + 2 * CODE_PAD_Y + 16))
        if h != self._code_h:
            self._code_h = h
            dpg.configure_item("code", height=h)
            dpg.configure_item("gutter", height=h)
        cv, scope, hl = self.cv, self.code_scope(), set()
        if self.view == "split" and cv.sel and scope is not False:
            sel = set(cv.sel)
            hl = {ln for ln, us in self.tm_lines.items() if any(sc == scope and u in sel for sc, u in us)}
            if frozenset(sel) != self._sel_seen and hl and not dpg.is_item_active("code"):
                self.show_code_line(min(hl))               # nieuw geselecteerd in de nodes: de code toont de regel
        self._sel_seen = frozenset(cv.sel)
        err = getattr(self.tm_err, "line", None) if self.tm_err is not None else None
        key = (n, lh, h, frozenset(hl), err, self.mode)
        if key == self._gutter_key:
            return
        self._gutter_key = key
        dpg.delete_item("gutter", children_only=True)
        for i in range(n):
            y = CODE_PAD_Y + i * lh
            if i + 1 == err:
                dpg.draw_rectangle((0, y), (GUTTER_W - 4, y + lh), color=ERR_RED, fill=ERR_RED, parent="gutter")
            elif i + 1 in hl:
                dpg.draw_rectangle((0, y), (GUTTER_W - 4, y + lh), color=SEL_HL, fill=SEL_HL, parent="gutter")
            dpg.draw_text((4, y), f"{i + 1:>3}", size=lh, color=(20, 20, 20, 255) if (i + 1 == err or i + 1 in hl)
                          else TOOL_GRAY, parent="gutter")

    def update_panel(self):
        """Het paneel met de bedieningsboxen naast de tekst: opbouwen als er andere zijn, en de standen bijwerken."""
        g, cv = self.cv.root, self.cv
        order = {u: k for k, (key, u) in enumerate((k, u) for k, u in self.tm_keys.items() if main_key(k))}
        ws = sorted((u for u, n in g.nodes.items() if TYPES[n["type"]].get("widget") or TYPES[n["type"]]["name"] == "num"),
                    key=lambda u: (order.get(u, 1e9), u))
        key = tuple((u, g.nodes[u]["type"], tuple(g.nodes[u]["args"]), g.nodes[u].get("name"), cv.widget_midi_label(u))
                    for u in ws)
        if key != self._panel_key:
            self._panel_key = key
            dpg.delete_item("gui_panel", children_only=True)
            if not ws:
                dpg.add_text("Geen bedieningsboxen.\nMaak er een met bijv.\n  vol = knob(0, 1)\n  aan = toggle()",
                             parent="gui_panel", color=TOOL_GRAY)
            for u in ws:
                n = g.nodes[u]
                w = TYPES[n["type"]].get("widget") or "num"
                label = n.get("name") or f"{w}{u}"
                tag = f"gp_{u}"
                if w in ("slider", "knob"):
                    lo, hi = cv.widget_limits(u)
                    dpg.add_slider_float(label=label, tag=tag, parent="gui_panel", width=150, min_value=min(lo, hi),
                                         max_value=max(lo, hi), default_value=cv.widget_value(u),
                                         callback=lambda s, v, u=u: cv.set_value(u, float(v)))
                elif w == "numbox":
                    lims = cv.widget_limits(u)
                    if lims is None or not math.isfinite(lims[1]):
                        dpg.add_input_float(label=label, tag=tag, parent="gui_panel", width=150, step=0,
                                            default_value=cv.widget_value(u),
                                            min_value=lims[0] if lims else 0.0, min_clamped=lims is not None,
                                            callback=lambda s, v, u=u: cv.set_value(u, float(v)))
                    else:
                        dpg.add_drag_float(label=label, tag=tag, parent="gui_panel", width=150, min_value=lims[0],
                                           max_value=lims[1], default_value=cv.widget_value(u), speed=(lims[1] - lims[0]) / 200,
                                           callback=lambda s, v, u=u: cv.set_value(u, float(v)))
                elif w == "toggle":
                    dpg.add_checkbox(label=label, tag=tag, parent="gui_panel", default_value=bool(cv.widget_value(u)),
                                     callback=lambda s, v, u=u: cv.set_value(u, 1.0 if v else 0.0))
                elif w == "trigger":
                    dpg.add_button(label=label, tag=tag, parent="gui_panel", width=150, callback=lambda s, a, u=u: cv.click_widget(u))
                elif w == "meter":
                    dpg.add_progress_bar(tag=tag, parent="gui_panel", width=150, overlay=label)
                else:                                        # num: de waarde die de MCU terugstuurt
                    dpg.add_text("", tag=tag, parent="gui_panel", user_data=label)
                midi = cv.widget_midi_label(u)
                if midi:
                    dpg.add_text(f"   {midi}", parent="gui_panel", color=TOOL_GRAY)
        for u in ws:                                         # standen bijwerken (ook als MIDI ze verandert)
            tag, w = f"gp_{u}", TYPES[g.nodes[u]["type"]].get("widget") or "num"
            if not dpg.does_item_exist(tag):
                continue
            if w in ("slider", "knob", "numbox", "toggle") and dpg.is_item_active(tag):   # tekst heeft geen 'active' (KeyError)
                continue
            if w in ("slider", "knob", "numbox"):
                dpg.set_value(tag, cv.widget_value(u))
            elif w == "toggle":
                dpg.set_value(tag, bool(cv.widget_value(u)))
            elif w == "meter":
                v = self.view_value(u)
                dpg.set_value(tag, 0.0 if v is None else max(0.0, min(1.0, abs(v))))
            elif w == "num":
                dpg.set_value(tag, f"{dpg.get_item_user_data(tag)}: {self.view_text(u)}")

    def on_align(self, sender, label):
        mode = ALIGN_LABELS.get(label)
        if mode:
            self.cv.align(mode)

    def fit_view(self):
        """Zoom en scroll zo dat alle boxes in beeld zijn."""
        b = self.cv.bounds()
        if b is None:
            return self.set_msg("er zijn geen boxes om in beeld te brengen", False)
        aw, ah = self._area_size()
        m = 30
        w, h = max(1.0, b[2] - b[0]), max(1.0, b[3] - b[1])
        self.zoom = max(ZOOM_MIN, min(1.5, (aw - 2 * m) / w, (ah - 2 * m) / h))
        self._set_scroll(((b[0] - m / self.zoom) * self.zoom, (b[1] - m / self.zoom) * self.zoom))

    # ---- hulp: uitleg bij een box en het hulpvenster ----------------------------------------------------
    def tip_lines(self, hit):
        """Regels uitleg bij wat onder de muis ligt: ('box'|'slider'|'inlet'|'outlet', uid, slot) -> [str]."""
        kind, uid, slot = hit
        n = self.cv.graph.nodes.get(uid)
        if n is None:
            return []
        spec = TYPES[n["type"]]
        if kind == "inlet":
            if spec.get("hidden_inputs") or slot >= len(spec["inputs"]):
                return [f"ingang {slot + 1} van {display_name(spec)}"]
            i = spec["inputs"][slot]
            n_in = len(spec["inputs"])
            lines = [f"ingang {slot + 1}/{n_in}: {i['name']}" + (f" - {i['doc']}" if i.get("doc") else "")]
            src = [l for l in self.cv.graph.links if l[1] == uid and l[2] == slot]
            if src:
                lines.append(f"komt van: {self.cv.text_of(src[0][0])}")
            else:
                lines.append(("niet verbonden; waarde uit het argument of standaard " if i["arg"] else "niet verbonden; standaard ") + f"{i['default']:g}")
            if i["arg"]:
                lines.append("ook in te vullen als argument in de box (een draad gaat voor)")
            return lines
        if kind == "outlet":
            head = f"uitgang {slot + 1}" if self.cv.n_outlets(uid) > 1 else "uitgang"
            if spec.get("role") == "split" or (spec.get("mc") or {}).get("role") == "split":
                sizes = [int(a) for a in n["args"]]
                head += f": {sizes[slot]} kanaal/kanalen" if slot < len(sizes) else ": de overige kanalen"
                return [head]
            if spec["outs"] and slot < len(spec["outs"]):          # node met meerdere uitgangen (midi.in): elke uitgang eigen uitleg
                o = spec["outs"][slot]
                lines = [f"{head}: {o['name']} - {o['doc']}"]
            else:
                lines = [head + (f": {spec['out']}" if spec.get("out") else "")]
            cells = self.compiled.chan.get(self.cv.fid(uid)) if self.compiled else None
            cell = (cells[slot] if spec["outs"] and slot < len(cells) else cells[0]) if cells else None
            v = self.cellvals.get(cell) if cell is not None else None
            if v is not None and not spec.get("viewer"):
                lines.append(f"nu: {v:.4g}")
            return lines
        lines = [" ".join([display_name(spec)] + arg_names(spec)), spec["doc"]]
        ins = [i["name"] + (f"={i['default']:g}" if i["arg"] else "") for i in spec["inputs"]]
        if ins and not spec.get("hidden_inputs"):
            lines.append("ingangen: " + ", ".join(ins))
        if spec.get("imm"):
            lines.append(f"vast nummer: {spec['imm']['name']}")
        if spec["outs"]:
            lines.append("uitgangen: " + ", ".join(o["name"] for o in spec["outs"]))
        label = self.cv.midi_label(uid) if spec["name"].startswith("midi.") or self.cv.widget(uid) in LEARN_WIDGETS else ""
        if label:
            lr = n.get("learn") if self.cv.is_learned(uid) else None
            lines.append(f"MIDI: {label[3:]}" + (" (via MIDI-learn)" if lr else "")
                         + ("" if self.learn_mode(uid) is None else "; L = MIDI-learn")
                         + ("; Shift+L = loskoppelen" if self.cv.widget(uid) in LEARN_WIDGETS else ""))
        elif self.cv.widget(uid) in LEARN_WIDGETS:
            lines.append("L = MIDI-learn")
        if self.pong and spec["id"] not in self.pong["supported"] and spec["kind"] in ("op", "mc", "delay"):
            lines.append("! niet beschikbaar op de MCU")
        st = self.sub_status.get(self.cv.sub_label(uid))
        if st in subfiles.OUT_OF_SYNC:
            lines.append(f"* niet synchroon met subpatchers/{self.cv.sub_label(uid)}.json: {subfiles.TEXT[st]} "
                         f"(rechtsklik: opnieuw laden of opslaan naar bestand)")
        return lines

    def update_tip(self):
        """Onthoudt waar de muis stil boven ligt; na TIP_DELAY seconden verschijnt de uitleg."""
        cv, now = self.cv, time.time()
        mx, my, hovered = getattr(self, "_mouse", (0, 0, False))
        hit = None
        if hovered and cv.drag is None and cv.edit is None and not self.sugg:
            hit = cv.hit(mx, my)
            if hit and hit[0] == "link":
                hit = None
        key = tuple(hit) if hit else None
        if key != self._tip_key:                                # ander ding onder de muis: de wachttijd begint opnieuw
            self._tip_key, self._tip_since = key, now
        self._tip = self.tip_lines(hit) if hit and now - self._tip_since >= TIP_DELAY else None

    def build_help(self):
        with dpg.window(tag="help_win", label="Hulp", show=False, width=700, height=540, pos=[140, 70]):
            dpg.add_text("Bediening", color=OK_GREEN)
            for k, v in HELP_KEYS:
                dpg.add_text(f"{k}:  {v}", wrap=660)
            dpg.add_separator()
            dpg.add_text("Nodes (typ in een box de naam met argumenten)", color=OK_GREEN)
            self.help_filter = dpg.add_input_text(hint="zoek een node of woord...", width=300, callback=self.fill_help_list)
            with dpg.child_window(tag="help_list", border=True, height=-1):
                pass
        self.fill_help_list()

    def help_entries(self, query=""):
        q = (query or "").strip().lower()
        out = []
        for spec in SPEC["nodes"] + [MIDI_NOTE, LOOKUP_NODE, BANK, SYSEX_TEXT]:   # ook de nodes die alleen in de editor bestaan
            if spec.get("internal") or spec["name"] in OLD_NOTE:
                continue
            head = " ".join([display_name(spec)] + arg_names(spec))
            hay = " ".join([spec["name"], *spec["aliases"], spec["doc"]]).lower()
            if q and q not in hay:
                continue
            off = bool(self.pong and spec["id"] not in self.pong["supported"] and spec["kind"] in ("op", "mc", "delay"))
            out.append((head, spec["doc"] + ("  [niet op de MCU]" if off else ""), off))
        return out

    def fill_help_list(self, *_):
        dpg.delete_item("help_list", children_only=True)
        for head, doc, off in self.help_entries(dpg.get_value(self.help_filter)):
            dpg.add_text(head, parent="help_list", color=GRAY if off else WARN_AMBER)
            dpg.add_text("     " + doc, parent="help_list", wrap=640, color=GRAY if off else WHITE)

    def toggle_help(self):
        self.help_open = not self.help_open
        dpg.configure_item("help_win", show=self.help_open)
        if self.help_open:
            self.fill_help_list()

    # ---- MIDI-learn ---------------------------------------------------------------------------
    LEARN_NODES = {"midi.cc": "cc", "midi.ccout": "cc", "midi.note": "ch", "midi.pitch": "ch", "midi.vel": "ch", "midi.gate": "ch",
                   "midi.bend": "ch", "midi.noteout": "ch", "midi.nrpn": "nrpn", "midi.nrpnout": "nrpn"}
    LEARN_KINDS = ("controller (CC)", "noot", "pitch bend", "NRPN", "kanaal-aftertouch", "polyfone aftertouch",
                   "program change")                            # soort uit LEARNED, leesbaar
    LEARN_KEYS = ("cc", "note", "bend", "nrpn", "at", "pat", "prog")   # soort uit LEARNED -> 'kind' in node['learn']

    def learn_mode(self, uid):
        """Waar een box op wacht bij MIDI-learn: 'cc', 'nrpn', 'ch' (midi-boxen), 'gate' (toggle/trigger: een noot),
        'value' (slider/knob/numbox: CC, NRPN, bend, velocity, aftertouch of program change) of None."""
        w = self.cv.widget(uid)
        if w in ("toggle", "trigger"):
            return "gate"
        if w in LEARN_WIDGETS:
            return "value"
        return self.LEARN_NODES.get(self.cv.kind_of(uid)["name"])

    def _arm_learn(self, mode):
        self.link.learn(True, nrpn=mode == "nrpn", any_msg=mode == "value")

    def start_learn(self):
        """L op een geselecteerde midi-box of bedieningsbox: het volgende MIDI-bericht koppelt hem (bij een midi-box: vult
        zijn kanaal (en cc) in). Loopt er al een MIDI-learn, dan stopt L hem (net als Esc)."""
        if self.learn:
            return self.stop_learn("MIDI-learn gestopt")
        sel = [u for u in self.cv.sel if u in self.cv.graph.nodes]
        if len(sel) != 1 or self.learn_mode(sel[0]) is None:
            return self.set_msg("MIDI-learn: selecteer eerst een midi-box (midi.cc, midi.note, ...) of een bedieningsbox "
                                "(slider, knob, numbox, toggle, trigger) en druk op L")
        if not self.link or self.pong is None:
            return self.set_msg("MIDI-learn werkt alleen met een verbonden MCU")
        try:
            self._arm_learn(self.learn_mode(sel[0]))
        except Exception as e:
            return self.disconnect(f"versturen mislukt: {e}")
        self.learn = {"path": tuple(self.cv.path), "uid": sel[0], "t": time.time()}
        self.set_msg(f"MIDI-learn: '{self.cv.text_of(sel[0])}' {self.learn_wait_text(sel[0])} (L of Esc stopt)", False)

    def stop_learn(self, text=None):
        """MIDI-learn afbreken (ook op de MCU)."""
        if self.learn and self.link:
            try:
                self.link.learn(False)
            except Exception:                                       # noqa: BLE001  de verbinding is weg; disconnect volgt via 'closed'
                pass
        self.learn = None
        if text:
            self.set_msg(text, False)

    def learning_here(self, uid):
        """Wacht deze box (in het subpatch dat je nu ziet) op MIDI-learn?"""
        return bool(self.learn and self.learn["uid"] == uid and self.learn["path"] == tuple(self.cv.path))

    def unlearn(self):
        """Shift+L: de MIDI-learn van de geselecteerde bedieningsboxen loskoppelen."""
        sel = [u for u in self.cv.sel if u in self.cv.graph.nodes and self.cv.widget(u) in LEARN_WIDGETS
               and self.cv.graph.nodes[u].get("learn")]
        if not sel:
            return self.set_msg("MIDI-learn loskoppelen: selecteer een gekoppelde bedieningsbox en druk op Shift+L")
        self.cv.clear_learn(sel)
        self.set_msg(f"MIDI-learn losgekoppeld ({len(sel)} box{'en' if len(sel) > 1 else ''})", False)

    def sync_bound_widgets(self):
        """MIDI-learn: de stand die de MCU zelf zette (midi.bind) overnemen in de boxen en in wat de compiler denkt dat
        de MCU heeft, zonder iets terug te sturen. Een box die je nu met de muis bedient, slaat hij over."""
        c, binds = self.compiled, self.device._s.binds
        if not c or not binds:
            return
        d = self.cv.drag
        busy = self.cv.fid(d["uid"]) if d and d.get("uid") in self.cv.graph.nodes else None
        shadow = self.device._s.shadow
        for f, n in walk_fids(self.cv.root):
            cell = c.views.get(f)
            if f not in binds or f == busy or cell is None or TYPES[n["type"]].get("widget") not in VALUE_WIDGETS:
                continue
            v = self.cellvals.get(cell)
            if v is not None and n.get("val") != v:
                n["val"] = v
                shadow[cell] = to_raw(v)

    def learn_wait_text(self, uid):
        mode = self.learn_mode(uid)
        return {"cc": "wacht op een regelaar (CC)...", "nrpn": "wacht op een NRPN (CC 99/98 + 6)...",
                "gate": "wacht op een noot...",
                "value": "wacht op een regelaar (CC/NRPN), pitch bend, aftertouch, program change of noot (velocity)..."}.get(
            mode, "wacht op een noot, regelaar of pitch bend...")

    def update_learn_text(self, now):
        """Tekst in de werkbalk zolang MIDI-learn loopt (knippert), anders leeg."""
        if not self.learn:
            dpg.set_value(self.learn_text, "")
            return
        on = int((now - self.learn["t"]) * 3) % 2 == 0
        where = "" if self.learn["path"] == tuple(self.cv.path) else " (ander subpatch)"
        dpg.set_value(self.learn_text, f"{'[*]' if on else '[ ]'} MIDI-learn loopt{where} (L/Esc stopt)")

    def on_learned(self, kind, ch, num):
        lr, self.learn = self.learn, None
        if lr is None:
            return
        cv, here = self.cv, list(self.cv.path)
        try:                                                    # de box kan in een ander subpatch zitten dan wat je nu ziet
            cv.path = list(lr["path"])
            uid = lr["uid"]
            if uid not in cv.graph.nodes:
                return self.set_msg("MIDI-learn: de box bestaat niet meer")
            node = cv.graph.nodes[uid]
            mode = self.learn_mode(uid)
            args = list(node["args"])
            if mode in ("gate", "value"):                       # bedieningsbox: de koppeling zelf, de argumenten blijven
                if mode == "gate" and kind != 1 or kind >= len(self.LEARN_KEYS):
                    self.learn = lr
                    try:
                        self._arm_learn(mode)
                    except Exception as e:                      # noqa: BLE001
                        self.learn = None
                        return self.disconnect(f"versturen mislukt: {e}")
                    return self.set_msg(f"MIDI-learn: dat was een {self.LEARN_KINDS[min(kind, 6)]}; druk een toets (noot) "
                                        "voor deze box", False)
                cv.set_learn(uid, {"kind": self.LEARN_KEYS[kind], "ch": ch, "num": num})
                return self.set_msg(f"MIDI-learn: '{cv.text_of(uid)}' {cv.midi_label(uid)}", False)
            if mode in ("cc", "nrpn"):
                want = 0 if mode == "cc" else 3
                if kind != want:                                # verkeerde soort (bijv. een noot voor een cc-box): blijf wachten
                    self.learn = lr
                    try:
                        self._arm_learn(mode)
                    except Exception as e:                      # noqa: BLE001
                        self.learn = None
                        return self.disconnect(f"versturen mislukt: {e}")
                    return self.set_msg(f"MIDI-learn: dat was een {self.LEARN_KINDS[min(kind, 3)]}, geen {self.LEARN_KINDS[want]}; "
                                        f"beweeg een {'regelaar (CC)' if mode == 'cc' else 'NRPN-regelaar'} voor deze box", False)
                args = [ch, num] + (args[2:] if mode == "nrpn" else [])   # nrpn: 'bits' blijft staan
            elif mode == "ch":
                args = [ch] + args[1:]
            else:
                return
            what = ("cc", "note", "bend", "nrpn")[min(kind, 3)]
            cv.set_args(uid, args, learn={"kind": what, "ch": ch, "num": num})
            self.set_msg(f"MIDI-learn: '{cv.text_of(uid)}' {cv.midi_label(uid)}", False)
        finally:
            if cv.path != here:
                try:
                    cv.path = here
                    cv.graph                                    # bestaat het subpatch nog?
                except KeyError:
                    cv.path = []

    # ---- hoofdlus ---------------------------------------------------------------------------------
    def frame(self):
        if self.auto_connect_at is not None and time.time() >= self.auto_connect_at:
            self.auto_connect_at = None
            if not self.link:
                label = dpg.get_value(self.port_combo)
                self.connect_to(self._port_map.get(label, label))
        dropped = dropfiles.take()
        if dropped:
            self.open_dropped(dropped)
        if self.cv.sub_folder and time.time() - self._sub_check > 1.0:   # ook een ander programma kan een bestand veranderen
            self.refresh_sub_status()
        self.handle_input()
        self.update_text_mode()
        self.process_canvas_events()
        self.sync_edit_widget()
        self.update_suggestions()
        self.poll_events()
        self.maybe_save()
        if self.dirty and time.time() >= self.push_at:
            self.push_program()
        self.draw()
        self.update_log()
        self._was_editing = self.cv.edit is not None         # stond er aan het eind van dit frame een bewerking open?

    def run(self):
        self.build()
        dpg.create_viewport(title=VIEWPORT_TITLE, width=1280, height=760)
        dpg.setup_dearpygui()
        dpg.show_viewport()
        dpg.render_dearpygui_frame()                                # het venster moet bestaan voordat we het slepen aanzetten
        dropfiles.install(VIEWPORT_TITLE)
        dpg.set_primary_window("main", True)
        self.auto_select_port()                                    # precies een poort: die kiezen en verbinden
        while dpg.is_dearpygui_running():
            self.frame()
            dpg.render_dearpygui_frame()
        self.flush_save()                    # bewaren afmaken; verder sturen we bij het sluiten niets: de graph blijft draaien
        if self.link:
            self.link.close()
        dpg.destroy_context()


if __name__ == "__main__":
    if getattr(sys, "frozen", False) and os.getcwd() in ("/", ""):
        os.chdir(os.path.expanduser("~"))   # een macOS-app start in "/": dan openen de bestandsvensters in de thuismap
    Editor().run()
