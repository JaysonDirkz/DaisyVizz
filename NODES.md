# Nodes

Gegenereerd door `tools/gen_docs.py` uit `shared/nodes.json`; niet met de hand bewerken.

Typ de naam met eventuele argumenten in een box, bijvoorbeeld `clip 0 1` of `+ 3`. Argumenten staan tussen haakjes met hun
standaardwaarde; een ingang waar een draad op zit negeert zijn argument. Ingangen zonder argument staan op 0.

Kolom *doel*: op welke firmware de node bestaat (Nano = Arduino Nano, Daisy = Daisy Seed).

| naam | doel | ook | ingangen (argument = standaard) | beschrijving |
|---|---|---|---|---|
| `const` | Nano + Daisy |  | waarde = 0.5 | vaste waarde; typ gewoon een getal in een box (bijv. 0.5) |
| `din` | Nano |  | n = 0 (vast nummer) | logische ingang n: 0 of 1 (pin hoog = 1) |
| `dout` | Nano |  | v, n = 0 (vast nummer) | logische uitgang n: v ongelijk aan 0 = pin hoog; geeft v door |
| `ain` | Nano |  | n = 0 (vast nummer) | analoge ingang n (snelle ADC, 10 bit), 0..1 |
| `aout` | Nano |  | v, n = 0 (vast nummer) | v (0..1) naar kanaal n van de SPI-DAC (MCP4922, 12 bit); geeft v door |
| `slider` | Nano + Daisy |  | min = 0, max = 1 | verticale schuif met eigen grenzen: een constante die je met de muis instelt (de stand staat in zijn eigen cel) |
| `num` | Nano + Daisy | `number` | v | getalbox: toont de waarde van de aangesloten uitgang (geen uitgang zelf) |
| `+` | Nano + Daisy | `add` | a, b = 0 | a + b, verzadigend |
| `-` | Nano + Daisy | `sub` | a, b = 0 | a - b, verzadigend |
| `*` | Nano + Daisy | `mul` | a, b = 1 | a * b, verzadigend |
| `/` | Nano + Daisy | `div` | a, b = 1 | a / b; delen door 0 geeft 0 |
| `%` | Nano + Daisy | `mod` | a, b = 1 | rest van a / b (teken van a, zoals fmod); b = 0 geeft 0 |
| `neg` | Nano + Daisy |  | a | -a |
| `abs` | Nano + Daisy |  | a | absolute waarde |
| `==` | Nano + Daisy | `eq` | a, b = 0 | a == b |
| `!=` | Nano + Daisy | `ne` | a, b = 0 | a != b |
| `<` | Nano + Daisy | `lt` | a, b = 0 | a < b |
| `>` | Nano + Daisy | `gt` | a, b = 0 | a > b |
| `<=` | Nano + Daisy | `le` | a, b = 0 | a <= b |
| `>=` | Nano + Daisy | `ge` | a, b = 0 | a >= b |
| `&&` | Nano + Daisy | `and` | a, b = 0 | a && b (ongelijk aan 0 is waar) |
| `||` | Nano + Daisy | `or` | a, b = 0 | a || b |
| `!` | Nano + Daisy | `not` | a | !a |
| `&` | Nano + Daisy | `band` | a, b = 0 | a & b op de gehele delen |
| `|` | Nano + Daisy | `bor` | a, b = 0 | a | b op de gehele delen |
| `^` | Nano + Daisy | `xor` | a, b = 0 | a ^ b op de gehele delen |
| `~` | Nano + Daisy | `bnot` | a | ~a op het gehele deel |
| `<<` | Nano + Daisy | `shl` | a, b = 1 | gehele deel van a << b (b begrensd op 0..15) |
| `>>` | Nano + Daisy | `shr` | a, b = 1 | gehele deel van a >> b (b begrensd op 0..15) |
| `?:` | Nano + Daisy | `sel`, `select` | c, a = 1, b = 0 | c ? a : b |
| `min` | Nano + Daisy |  | a, b = 0 | kleinste van a en b |
| `max` | Nano + Daisy |  | a, b = 0 | grootste van a en b |
| `clip` | Nano + Daisy |  | in, lo = 0, hi = 1 | begrenst in tot lo..hi |
| `wrap` | Nano + Daisy |  | in, lo = 0, hi = 1 | vouwt in modulo-gewijs naar lo..hi |
| `fold` | Nano + Daisy |  | in, lo = 0, hi = 1 | spiegelt in heen en weer tussen lo en hi |
| `map` | Nano + Daisy |  | in, inlo = 0, inhi = 1, outlo = 0, outhi = 1 | schaalt in van inlo..inhi naar outlo..outhi (zonder begrenzing) |
| `slide` | Nano + Daisy |  | in, up = 1, down = 1 | loopt naar in toe: omhoog met vertraging up, omlaag met vertraging down (1 = direct) |
| `z` | Nano + Daisy |  | in | een tick vertraging; maakt feedback expliciet |
| `delta` | Nano + Daisy |  | in | in minus de vorige waarde van in |
| `change` | Nano + Daisy |  | in | +1 als in steeg, -1 als in daalde, anders 0 |
| `counter` | Nano + Daisy |  | inc, min = 0, max = 16 | telt per tick/sample inc op en geeft de teller; blijft binnen min..max (max exclusief) en begint dan opnieuw bij min |
| `acc` | Nano + Daisy |  | in, lo = 0, hi = 1 | telt in op bij de som, begrensd op lo..hi |
| `latch` | Nano + Daisy |  | in, trig | neemt in over bij een stijgende flank van trig, en houdt die vast |
| `phasor` | Nano + Daisy |  | freq = 1 | ramp 0..1 met freq Hz |
| `lfo` | Nano + Daisy |  | freq = 1 | driehoek 0..1 met freq Hz |
| `sin` | Nano + Daisy |  | phase | sinus van fase 0..1 (een periode), geeft -1..1 |
| `mc.din` | Nano |  |  | meerkanaals: logische ingangen, argumenten = pinnummers, bijv. mc.din 0 1 2 3 (1 kanaal per argument) |
| `mc.ain` | Nano |  |  | meerkanaals: analoge ingangen, argumenten = kanaalnummers, bijv. mc.ain 0 1 |
| `mc.dout` | Nano |  | v | meerkanaals: kanaal k van de ingang naar logische uitgang argument k, bijv. mc.dout 0 1 2 3 |
| `mc.aout` | Nano |  | v | meerkanaals: kanaal k van de ingang naar DAC-kanaal argument k, bijv. mc.aout 0 1 |
| `mc.==` | Nano + Daisy |  | v | meerkanaals: kanaal k van de ingang == argument k geeft 0 of 1, bijv. mc.== 4 3 6 7 |
| `mc.combine` | Nano + Daisy |  |  | voegt n ingangen samen tot een draad (kanalen achter elkaar), bijv. mc.combine 3 |
| `mc.split` | Nano + Daisy |  | v | knipt een draad in stukken: argument = aantal kanalen per uitgang, de laatste uitgang krijgt de rest, bijv. mc.split 4 3 1 2 |
| `adc` | Daisy |  | n = 0 (vast nummer) | audio-ingang n (0..9): het huidige sample, -1..1 |
| `dac` | Daisy |  | v, n = 0 (vast nummer) | v naar audio-uitgang n (0..9); geeft v door; bij twee dac's op dezelfde uitgang wint de laatste |
| `mc.adc` | Daisy |  |  | meerkanaals: audio-ingangen, argumenten = kanaalnummers, bijv. mc.adc 0 1 |
| `mc.dac` | Daisy |  | v | meerkanaals: kanaal k van de ingang naar audio-uitgang argument k, bijv. mc.dac 0 1 |
| `midi.cc` | Daisy |  | ch = 0, cc = 1 | MIDI controller cc op kanaal ch (0..15): laatste waarde, 0..1 (0 voor de eerste ontvangst) |
| `midi.pitch` | Daisy |  | ch = 0 | MIDI-nootnummer (0..127) van de laatst ingedrukte noot op kanaal ch; blijft staan na loslaten |
| `midi.vel` | Daisy |  | ch = 0 | aanslagsterkte 0..1 van de laatste noot-aan op kanaal ch |
| `midi.gate` | Daisy |  | ch = 0 | 1 zolang er een noot ingedrukt is op kanaal ch, anders 0 |
| `midi.bend` | Daisy |  | ch = 0 | pitch bend op kanaal ch, -1..1 |
| `midi.ccout` | Daisy |  | v, ch = 0, cc = 1 | stuurt controller cc (waarde v*127, 0..1) op kanaal ch als de waarde verandert; geeft v door |
| `midi.noteout` | Daisy |  | note, gate, ch = 0, vel = 1 | gate stijgt: noot-aan (nootnummer, vel 0..1); gate daalt of noot verandert: noot-uit; geeft gate door |
| `mtof` | Daisy |  | note | MIDI-nootnummer naar frequentie in Hz (69 = 440 Hz) |
| `noise` | Daisy |  |  | ruisgenerator: een nieuwe willekeurige waarde -1..1 per sample |
| `sah` | Daisy |  | ctrl, sig | sample and hold: zolang ctrl niet 0 is volgt de uitgang sig, bij ctrl 0 blijft de laatste waarde staan |
| `posdelta` | Daisy |  | in, min = 0, max = 1 | verschil met de vorige waarde van in; een negatief verschil telt als positief verschil dat om min..max (max exclusief) heen loopt |
| `negdelta` | Daisy |  | in, min = 0, max = 1 | verschil met de vorige waarde van in; een positief verschil telt als negatief verschil dat om min..max (max exclusief) heen loopt |
| `samplerate` | Daisy |  |  | systeemconstante: de samplerate in Hz |
| `blocksize` | Daisy |  |  | systeemconstante: het aantal samples per audioblok |
| `ticks` | Daisy |  |  | systeemconstante: samples sinds het opstarten (telt tot 16777215 en begint dan opnieuw, vanwege float-precisie) |
| `s2ms` | Daisy |  | in | samples naar milliseconden |
| `ms2s` | Daisy |  | in | milliseconden naar samples |
| `ms2hz` | Daisy |  | in | periode in milliseconden naar frequentie in Hz (0 geeft 0) |
| `hz2ms` | Daisy |  | in | frequentie in Hz naar periode in milliseconden (0 geeft 0) |
| `s2hz` | Daisy |  | in | periode in samples naar frequentie in Hz (0 geeft 0) |
| `hz2s` | Daisy |  | in | frequentie in Hz naar periode in samples (0 geeft 0) |
| `buffer` | Daisy |  |  | declareert een buffer: buffer naam grootte (in samples). De inhoud blijft staan zolang naam en grootte gelijk blijven; de uitgang is de grootte |
| `write` | Daisy |  | index, waarde | schrijft waarde op plek index van de buffer; modus voor index buiten de buffer: clip (vastzetten), wrap (omlopen), fold (heen en weer) of zero (niet schrijven). Uitgang = grootte van de buffer |
| `read` | Daisy |  | index | leest de buffer op plek index (afgerond naar beneden); modus voor index buiten de buffer: clip, wrap, fold of zero (geeft 0) |
| `mc.read` | Daisy |  | index | meerkanaals read: leest n indexen (kanalen van de ingang) uit de buffer, bijv. mc.read loop wrap 4 |
| `patcher` | Pc | `p` |  | subpatch: een groep boxes met eigen ingangen (inlet) en uitgangen (outlet); dubbelklik opent hem. Ctrl+E maakt er een van de selectie. De MCU ziet gewoon alle boxes erin |
| `inlet` | Pc |  |  | ingang van het subpatch: de plek van deze box (van links naar rechts) bepaalt de ingang van de patcher-box |
| `outlet` | Pc |  | v | uitgang van het subpatch: de plek van deze box (van links naar rechts) bepaalt de uitgang van de patcher-box |
| `midi.in` | Daisy | `midiin`, `midi.raw` |  | ruwe MIDI-ingang: elk ontvangen kanaalbericht (alle soorten, alle kanalen) komt in een eigen sample binnen, ook als er meerdere in een blok zitten. Uitgangen: 1 `status`: statusbyte van het laatste bericht (128..239: soort + kanaal, bijv. 176 = CC op kanaal 1); 2 `d1`: eerste databyte (0..127: nootnummer, cc-nummer, ...); 3 `d2`: tweede databyte (0..127: aanslag, cc-waarde, ...; 0 bij berichten met een databyte); 4 `nieuw`: 1 in het sample waarin een bericht binnenkomt, anders 0 |
| `midi.nrpn` | Daisy |  | ch = 0, num = 0, bits = 14 | NRPN-parameter num op kanaal ch: laatste waarde, 0..1 (0 voor de eerste ontvangst). Herkent CC 99/98 (parameter), CC 6/38 (waarde); CC 101/100 (RPN) zet NRPN uit. Onthoudt tot 256 verschillende parameters. |
| `midi.nrpnout` | Daisy |  | v, ch = 0, num = 0, bits = 14 | stuurt NRPN num op kanaal ch als de waarde verandert (CC 99/98 parameter, CC 6/38 waarde); geeft v door. Bij een volle MIDI-uitgang wacht hij tot er ruimte is (de groep wordt nooit half verstuurd). |

**Nano:** waarden worden opgeslagen als int16 met 8 bits achter de komma (bereik -128 t/m 127.996, stap 0.00390625); elke node rekent intern in Q16.16 en rondt het resultaat af naar de cel. Waar = 1, onwaar = 0; elke waarde ongelijk aan 0 is waar.

**Daisy:** alle waarden zijn float32; de graph draait per sample (samplerate, standaard 48 kHz), dus `z` is een sample vertraging en `phasor`/`lfo`/`sin` werken in Hz van het audiosignaal. Audio-ingangen `adc 0..9` en -uitgangen `dac 0..9` zijn -1..1. MIDI-kanalen zijn 0..15, `midi.pitch` is een nootnummer (gebruik `mtof` voor Hz), `midi.cc`/`midi.vel` zijn 0..1, `midi.bend` is -1..1.
