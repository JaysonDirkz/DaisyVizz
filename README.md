# Node-graph livecoding voor Arduino Nano en Daisy Seed

Dear PyGui-editor op de PC, kleine interpreter op de MCU, verbonden via de COM-poort. Dezelfde editor werkt met de **Arduino Nano** (int16 Q8.8, `firmware/`) en de **Daisy Seed** (float, per sample, MIDI, 10 audio in/uit; bibliotheek in `daisy/`, zie [daisy/README.md](daisy/README.md)). De editor herkent de aangesloten MCU aan de PONG en past limieten, waardeformaat en beschikbare nodes aan.
Alle standaard C++-operatoren en basis-DSP-nodes (`change`, `delta`, `counter`, `min`, `max`, `clip`, `wrap`, `fold`,
`slide`, `map`, ...) staan in [NODES.md](NODES.md). Feedback (lussen) werkt.

## Mappen
- `shared/nodes.json`: de enige definitie van nodetypes, protocol-ID's, limieten, aantal I/O en foutcodes
- `tools/gen_header.py`: maakt `firmware/nodegraph_nano/nodetypes.h` en `daisy/NodeGraph/ng_types.h` uit nodes.json (opnieuw draaien na elke wijziging)
- `tools/gen_docs.py`: maakt `NODES.md`
- `daisy/NodeGraph/`: de Daisy-bibliotheek (float, per sample; `ng_types.h` is gegenereerd), `daisy/examples/`: libDaisy-voorbeeld
- `firmware/nodegraph_nano/`: Arduino-sketch (`.ino`) en platform-onafhankelijke kern (`ngcore.*`)
- `pc/editor.py`: de GUI (Pure Data-stijl, eigen canvas op een Dear PyGui-drawlist)
- `pc/canvas.py`: alle canvas-logica zonder GUI (boxes, hit-testing, slepen, verbinden, tekst parsen)
- `pc/compiler.py`: graph, volgorde en feedback-analyse, celindeling (`Device`) en de berichten naar de MCU
- `pc/protocol.py` (framing en berichten), `pc/link.py` (serieel)
- `test/`: firmware-kern op de PC getest tegen een Python-referentie, canvas-logica en een smoketest van de editor

## Starten
1. `pip install dearpygui pyserial`
2. Open `firmware/nodegraph_nano/nodegraph_nano.ino` in de Arduino IDE en upload naar de Nano
3. `cd pc && python editor.py`: staat er precies een COM-poort, dan kiest de editor die en verbindt hij na 100 ms; bij meerdere poorten kies je er een in het uitklapmenu (dat verbindt meteen)
4. Bouwen zoals in Pure Data (zie Bediening); elke wijziging gaat na 50 ms live naar de Nano.

## Bediening
Nieuw: **Ctrl+Z / Ctrl+Y** (ongedaan maken, 100 stappen; een schuifstand telt niet mee), **Ctrl+A**, pijltjestoetsen (Shift = 10), uitlijnen en verdelen (menu), **F** = alles in beeld, uitleg bij een box na 0,7 s stilhouden, **F1** = hulpvenster met sneltoetsen en alle nodes doorzoekbaar,
een selectiebox selecteert nu ook draden, en **Shift+slepen** laat de box meteen los van zijn draden. De statusregel toont verbonden/niet verbonden, de belasting van de MCU en overruns; foutmeldingen blijven rood staan tot de fout weg is. Kleuren volgen Cycling '74 Max (licht patcher-vlak, lichte boxen, donkere draden, blauwe selectie).
- **N**: nieuwe box op de muispositie (is een draad geselecteerd, dan komt de box midden op die draad en wordt erin geplaatst). Typ de naam en eventueel argumenten, bijvoorbeeld `0.8` (een los getal is een constante), `clip 0 0.5`,
  `+ 3`, `map 0 1 -1 1`, `ain 1`, `dout 0`, `slider 0 10`, `num`. Enter bevestigt, Esc annuleert. Ongeldige tekst blijft open met een melding;
  klik je ernaast, dan vervalt ongeldige tekst.
- **Keuzelijst**: zodra je de naam typt klapt een lijst met passende nodes uit (met argumentnamen en uitleg). Pijltjes omhoog/omlaag
  of klik kiezen, Enter of Tab neemt de naam over (en laat je de argumenten typen); Enter zonder keuze bevestigt de box.
- **Argumenten** zijn de standaardwaarde van ingangen zonder draad, van links naar rechts (`clip` = ingangen `lo` en `hi`).
  Een ingang met een draad negeert zijn argument. Bij `din`, `dout`, `ain` en `aout` is het argument het nummer van de pin.
- **Dubbelklik** op een box bewerkt de tekst. Verandert alleen een argument, dan gaat alleen die waarde naar de Nano en
  blijft de toestand van alle nodes behouden.
- **Draad**: sleep vanaf de uitgang (onderrand) naar een ingang (bovenrand) of op de box zelf (dichtstbijzijnde ingang).
  Klik op een draad om hem te selecteren.
- **Shift ingedrukt loslaten** na het slepen van een box (of groep) over een bestaande draad plaatst die box in de draad: bron -> box -> bestemming,
  met behoud van het ingangsnummer. Bij een groep krijgt de box die het dichtst bij het midden van de draad ligt de verbinding, de rest
  beweegt mee (maximaal een box per draad). Tijdens het slepen met Shift kleurt de draad groen. Werkt ook met Alt (een kopie in de draad).
- **Raakzone**: ingangen en uitgangen hebben een ruimere raakzone, en een losgelaten draad kiest de dichtstbijzijnde ingang binnen 18 px.
- **Shift ingedrukt slepen** haalt een box (of groep) uit zijn keten: de draad loopt door van de bron naar de bestemmingen (ingangsnummer blijft, bij een box met
  meerdere ingangen telt de laagste aangesloten ingang; draden binnen een groep blijven). Laat je de box boven een andere draad los, dan komt hij daar in.
- **Delete** verwijdert de selectie en verbindt de draden door zoals hierboven (een geselecteerde draad wordt gewoon verwijderd). Slepen op leeg vlak maakt een selectiekader, Shift voegt toe.
- **Alt+slepen** sleept een kopie weg (bij een groepsselectie de hele groep). **Ctrl+C / Ctrl+V** kopieert en plakt op
  de muispositie. Bij een groep gaan de draden tussen de gekopieerde boxes mee.
- **Getalbox** (`num`): sluit een draad aan en de box toont de waarde die hij van de Nano terugkrijgt (hij kopieert zijn ingang naar een eigen cel; 3 bytes programma). Alleen cellen met een getalbox worden teruggestuurd; hoe vaak staat bij *waarden/s* in de werkbalk. Een box wordt 3 s rood bij een foutmelding.
- **Slider** (`slider lo hi`): verticale schuif met eigen grenzen; is een echt nodetype met de stand in zijn eigen cel: een constante die je met de muis instelt (verslepen stuurt alleen die waarde). Stand en grenzen worden bewaard en komen terug bij laden uit de Nano. De kop van de box sleept de box zelf.
- **Zoomen** met het scrollwiel (rond de muis). De schuifbalken groeien mee met de boxes.
- **Tekstveld**: cursor en selectie met de muis (ook na opnieuw klikken in het veld), Ctrl+A selecteert alles; het veld groeit mee met wat je typt en elke keer dat je opnieuw bewerkt werkt het weer.
- **COM-poort**: precies een poort wordt automatisch gekozen en na 100 ms verbonden; bij meerdere kies je er een in het uitklapmenu, dat verbindt meteen. *Ververs* leest de poorten opnieuw.
- **Laden** vraagt eerst of een niet opgeslagen patch bewaard moet worden (zonder eerdere naam wordt het `patch.json`, of `patch-<tijd>.json` als die al bestaat).
- **Opslaan als...** opent een bestandskiezer (in de map van het huidige bestand); de gekozen naam komt daarna in het bestandsveld.
- **Slepen:** sleep een `.json`-patch uit de Verkenner op het venster om hem te openen (net als Laden, dus met de vraag om eerst op te slaan). Alleen op Windows.
- **Draden** kun je ook van een ingang naar een uitgang slepen. **Herverbinden:** klik een draad en sleep een van zijn uiteinden naar een andere ingang of uitgang (loslaten op niets zet hem terug); Alt+slepen vanaf een aangesloten ingang pakt die draad ook.
- **Box schalen:** sleep de rechterrand (bij `slider` en `num` ook de onderrand); de ingangen en uitgangen verdelen zich gelijk over de breedte. Slider en getalbox zijn los van verhouding te schalen.
- **Uitlijnen tijdens slepen:** randen en middens klikken vast op omringende boxes (binnen 6 px), met een doorzichtige roze lijn.
- **Klembord:** Ctrl+C zet de selectie als JSON-tekst op het systeemklembord; Ctrl+V plakt die weer, ook in een andere geopende editor. Je kunt ook de complete inhoud van een patchbestand (bijv. `patch.json`) kopieren en met Ctrl+V plakken: de boxes komen dan bij wat er al staat, in de weergave waar je bent (Ctrl+Z maakt het ongedaan). MIDI-learn-koppelingen gaan mee.
- **Subpatch (Ctrl+E):** de selectie wordt een `patcher`-box met een naam (`sub1`, `sub2`, ...; Shift+dubbelklik op de box of `patcher naam` typen geeft hem een eigen naam). Elke draad die de selectie in- of uitgaat wordt een `inlet` of `outlet` (de volgorde van links naar rechts bepaalt het nummer). Dubbelklik opent het subpatch, Backspace of *Terug* gaat omhoog; de naam staat in de broodkruimel. Je kunt zelf `inlet`/`outlet`-boxes toevoegen en subpatches nesten.
  De compiler klapt alles open: de MCU ziet gewoon alle boxes. Een fout in een subpatch kleurt de patcher-box rood.
- **Subpatches bewaren in en terughalen uit de Daisy:** bij elke opslag zet de editor de complete patch (subpatches met namen, boxformaten, MIDI-learn, buffernamen en de bestandsnaam) gecomprimeerd in de meta-ruimte van de Daisy (16 kB, vanaf byte 1024).
  Laad je de graph uit de Daisy (bij verbinden), dan komt die patch terug in plaats van een platte graph, zonder iets opnieuw te sturen: de toestand op de Daisy blijft. De editor controleert eerst of de bewaarde patch precies het programma geeft dat draait; zo niet (bijv. gewijzigd en nog niet bewaard),
  dan komt de platte graph terug en staat de reden in de melding. De Nano heeft er geen ruimte voor (255 bytes meta): daar blijft het een platte graph. Opslaan stuurt alleen de stukken meta die veranderd zijn.
- **IO-balk bovenin** (naast *Verbind*): peilmeters voor alle 10 audio-ingangen en -uitgangen, lampjes voor MIDI in/uit, samplerate, blokgrootte en cpu-belasting, en het laatst ontvangen MIDI-bericht (leesbaar en ruw, bijv. `CC 74 = 127, kanaal 1  [B0 4A 7F]`; groen als het net binnenkwam). Bij de Nano alleen tick en belasting.
- **Kleuren van in- en uitgangen:** audio-IO (`adc`, `dac`, `mc.adc`, `mc.dac`, en op de Nano `din`/`dout`/`ain`/`aout`) is groen, MIDI-boxes zijn lila en een via MIDI-learn gekoppelde box is oranje met een dikkere rand. Naast elke midi-box staat waar hij aan gekoppeld is, bijv. `<- CC 74, kanaal 3` (kanalen 1..16 zoals op apparaten; het argument is 0..15) of `-> noten, kanaal 1` bij uitgaande MIDI.
- **MIDI-learn (L):** de geselecteerde midi-box knippert met `MIDI-learn: wacht op een regelaar (CC)...` erboven en de werkbalk toont dat learn loopt. Speel een noot of beweeg een regelaar: de box krijgt kanaal (en cc-nummer) en wordt oranje. Een noot voor een cc-box wordt genegeerd en learn blijft wachten. Nog eens **L** of **Esc** stopt. Ctrl+Z maakt een learn ongedaan; verander je de argumenten zelf, dan is de box niet meer 'geleerd'.
- **Uitleg bij in- en uitgangen:** houd de muis stil boven een ingang/uitgang voor naam, beschrijving, standaardwaarde, waar de draad vandaan komt en (bij uitgangen) de actuele waarde.
- **Tick Hz** in de werkbalk stelt de snelheid van de graph in (31..5000); hij gaat als SETTINGS naar de Nano en wordt mee bewaard, net als *waarden/s*; laad je de graph uit de Nano, dan komen die twee uit de Nano in de werkbalk.
- Decimale komma mag (`0,5`). Namen zijn niet hoofdlettergevoelig; `add`, `mul`, `and`, `select` enz. werken als alias.

## Multikanaals nodes (mc.*)
Een multikanaals draad is een rij cellen. De editor klapt mc-boxen bij het compileren uit naar gewone instructies, dus de firmware
verandert niet; elk kanaal kost wel een boxcel en een instructie (maximaal 16 kanalen per box, samen met de 80 cellen en 255 bytes).
- `mc.dout 0 1 2 3`, `mc.aout 0 1`: kanaal k van de ingang gaat naar uitgang k (het argument is het pinnummer). `mc.din 0 1 2 3`, `mc.ain 0 1`: een kanaal per pin.
- `mc.== 4 3 6 7`: kanaal k van de ingang == argument k geeft 0 of 1 op kanaal k van de uitgang.
- `mc.combine n`: n ingangen worden een draad (de kanalen komen achter elkaar). `mc.split 4 3 1 2`: knipt een draad in stukken van 4, 3, 1 en 2 kanalen
  op uitgang 1 t/m 4; de laatste uitgang (altijd aanwezig, dus 5 bij dit voorbeeld) krijgt de rest, of niets als er niets overblijft.
- Verschilt het aantal kanalen van uitgang en ingang, dan wordt het laatste kanaal herhaald naar de lege kanalen (een gewone draad gaat dus naar alle kanalen)
  en vallen overtollige kanalen af. Een gewone (niet-mc) node leest van een mc-draad alleen kanaal 1.
- `mc.combine` en `mc.split` kosten geen cel of instructie. Draden via een split hebben een uitgangsnummer (in het patchbestand onder `outlets`).
- Bij laden uit de Nano komen mc-boxen terug: de editor bewaart een kleine tabel (de mc-boxen, hun kanalen en alle draden eraan, 95 bytes) achter de posities in de meta-ruimte van de Nano. Past hij niet (grote mc-structuur) of klopt hij niet met het programma, dan komen het gewone boxes terug die hetzelfde doen; de editor meldt dat.

## Feedback
Een draad terug naar een eerdere box (of naar de box zelf, bijvoorbeeld `+` naar zijn eigen ingang) is toegestaan.
Zo'n draad leest de waarde van de **vorige tick** en wordt oranje gestippeld getekend. Bij een lus kiest de editor
automatisch de laatst gemaakte draad van die lus. Wil je het zelf bepalen, zet dan een `z` in de lus: die vertraagt
precies een tick en wordt altijd als laatste uitgevoerd. Een lus van alleen `z`'s kan niet.

## Geheugenmodel
Alle waarden staan in de cellen als int16 met 8 bits achter de komma (Q8.8: 256 = 1.0, bereik -128 .. 127,996, stap 0,0039), verzadigend. Elke node rekent intern in Q16.16 en rondt het resultaat af naar de cel (`cell_frac_bits` in `nodes.json` verandert de verdeling, bijv. 10 voor bereik ±32 en stap 0,001). Waar = 1, onwaar = 0, elke waarde
ongelijk aan 0 telt als waar. De Nano heeft 160 int16-cellen in een ruimte: de eerste 80 zijn voor boxes (een per box, ook voor `const`; hier horen ook de posities bij), de rest is een pool
van 80 cellen voor toestand en gedeelde constanten. Zijn er minder dan 80 boxes, dan loopt de pool vanzelf over in de ongebruikte boxcellen (hij vult van boven naar beneden). Een instructie is `[type][uitgang][toestand?][ingangen...][nummer?]`,
elke ingang is een celadres. De PC houdt een stabiele indeling bij, zodat een gewijzigde patch alleen verschillen stuurt.
Limieten: 80 boxes, 255 bytes programma, 80 poolcellen. De editor meldt een overschrijding in plaats van te sturen.

## Bewaren in de Nano (EEPROM) en verbinden
- Na elke wijziging (10 s rust, ook bij verplaatste boxes) zet de editor de graph in de EEPROM van de Nano: programma, constanten en toestand
  plus de posities van de boxes. Bij het opstarten laadt de Nano dit zelf en draait meteen door, ook zonder editor. Uitschakelen kan met het
  vinkje *Auto-opslaan in EEPROM*; *Bewaar nu* doet het handmatig. Er wordt alleen geschreven wat veranderd is (EEPROM-slijtage), en nooit
  sneller dan een byte per tick, zodat de graph niet haperen (bij 1000 Hz duurt een volledige opslag dus < 1 s, bij 31 Hz ca. 25 s). Het beeld heeft een controlesom: een onderbroken opslag wordt bij het opstarten
  genegeerd in plaats van half geladen.
- Sluit je de editor of de verbinding, dan blijft de graph op de Nano draaien; er wordt niets gewist. Een lopende opslag wordt eerst afgemaakt
  (zo lang als nodig is voor de ingestelde tick-snelheid), omdat het sluiten van de poort een Nano kan resetten. Na zo'n reset start hij met de bewaarde graph.
- **Verbinden**: staat er op de Nano een graph en in de editor ook, dan vraagt een popup of je de graph uit de Nano wilt laden of je patch
  wilt uploaden. Staat er maar aan een kant iets, dan gebeurt dat vanzelf. Laden bouwt de graph terug uit programma, cellen en posities;
  boxes zonder positie worden automatisch gerangschikt, `const`-boxes die nergens op aangesloten zijn bestaan op de Nano niet en komen niet terug.
  Daarna kun je gewoon verder bewerken zonder dat de Nano opnieuw begint (de celindeling wordt overgenomen).

## Geheugen (RAM) en limieten aanpassen
De limieten staan in `shared/nodes.json` (`limits`); `python3 tools/gen_header.py` controleert ze en toont het geschatte RAM-gebruik.
Het RAM van de kern is ongeveer `2 x cells + prog_bytes + meta_bytes + 64 (RX) + 48`, op de Nano komt daar ca. 180 bytes Serial/Arduino bij:

| instelling | boxes | RAM kern | totaal (van 2048) |
|---|---|---|---|
| standaard: 160 cellen (int16), 80 boxes, 255 B programma, 160 B meta | 80 | 847 B | ca. 50% |
| klein: 96 cellen, 32 boxes, 128 B programma, 64 B meta | 32 | 448 B | ca. 31% |

Een box met een instructie kost gemiddeld 4 a 5 bytes programma, dus 255 bytes zijn ca. 55 rekennodes (`const`-boxes tellen alleen voor de uitgangscellen).
`prog_bytes` en `cells` zijn begrensd op 255 omdat het protocol adressen in een byte stuurt; meer boxes vraagt 16-bit adressen in het protocol. Het EEPROM-beeld
(9 + programma + 2 x cellen + meta + 1 bytes) moet in 1024 bytes passen; berekende uitgangscellen worden niet bewaard, alleen `const`-cellen en de pool.

## Precisie (int16-cellen)
- Een waarde in een cel heeft een stap van 1/256 (0,0039): 256 stappen tussen 0 en 1. Bereik is ±128.
- Constanten en argumenten worden naar die stap afgerond (`0.001` wordt 0). Een getalbox toont de afgeronde waarde.
- Een `phasor` of `lfo` houdt zijn fase in twee cellen (32 bit) en loopt dus ook bij lage frequenties goed; de uitgang is wel op 1/256 afgerond, dus 256 stappen per periode.
- **`counter inc min max` is veranderd:** hij telt nu elke tick `inc` op (geen trigger meer) en blijft binnen `min..max` (max exclusief). Wil je tellen op een puls, gebruik dan `change` of `latch` ervoor. Oude patches met `counter` gedragen zich dus anders.
- `slide`, `acc`, `counter` en `latch` bewaren hun toestand in een cel. Een stap kleiner dan 1/256 verdwijnt: `slide` doet daarom minimaal een stap per tick (hij komt altijd aan), `acc` met een zeer kleine invoer blijft staan.
- Frequenties in Hz en tijden in ticks zijn begrensd op 127.

## Pinnen (standaard)
- Logische ingangen `din 0..3`: D2, D3, D4, D7 (INPUT_PULLUP; de waarde is het pinniveau: HIGH = 1, een schakelaar naar GND geeft dus 0 als hij dicht is).
- Logische uitgangen `dout 0..3`: D5, D6, D8, D9 (waarde ongelijk aan 0 = HIGH).
- Analoge ingangen `ain 0..3`: A0..A3, snel (ADC loopt vrij door in een interrupt), 0..1023 wordt 0..1,0.
- Analoge uitgangen `aout 0..1`: 12-bit DAC via SPI, aangenomen MCP4922 (CS D10, MOSI D11, SCK D13); 0..1 wordt 0..4095.
- De graph tikt via Timer1 (instelbaar met *tick Hz*).
Aantallen staan in `shared/nodes.json`; pinnen bovenin de `.ino`.

## Protocol (versie 6)
Frame: `COBS(cmd | payload | crc8) 0x00`, little-endian, CRC-8 poly 0x07.
PC -> MCU: `PING`, `RESET`, `MEM_WRITE(adres, n, n x int16)`, `PROG_WRITE(offset, bytes)`, `PROG_COMMIT(lengte, watch_n)`,
`SAVE` (naar EEPROM), `META_WRITE(offset, bytes)` (255 bytes ondoorzichtig: posities en de mc-tabel), `DUMP`, `SETTINGS(tick_hz, cells_div)`.
MCU -> PC: `PONG` (versie, limieten, bitmap van ondersteunde nodetypes, lengte van het draaiende programma, tick_hz, cells_div), `SAVED`, `DUMP(soort, ...)` (kop, programma, alle cellen, meta, einde), `ERROR(code, detail)`, `STATS` (1 Hz),
`CELLS(eerste, n, waarden)` (de eerste `watch_n` uitgangscellen, in stukken van 16, int16), `COMMITTED`.
De MCU heeft een enkele programmabuffer (spaart RAM). Vanaf de eerste `PROG_WRITE` tot `PROG_COMMIT` staat de graph stil (uitgangen blijven op hun laatste waarde); de editor stuurt alleen de
programmastukken die veranderd zijn, dus meestal een of twee berichten (ca. 10 ms). `PROG_COMMIT` controleert (type, adressen, nummers). Is een programma dat al is binnengehaald ongeldig, dan stopt de graph
en volgt een fout (de editor stuurt dan alles opnieuw); een `PROG_COMMIT` zonder `PROG_WRITE` die faalt laat het draaiende programma ongemoeid. Komt er 0,4 s geen `PROG_COMMIT`, dan laadt de Nano de bewaarde graph uit de EEPROM.
De editor stuurt bij een verbinding eerst `PING`, past zich aan de PONG aan en begint met `RESET`. Meldt de MCU een fout of
een ander programma in `STATS` dan verwacht, dan stuurt de editor alles opnieuw.

## Protocol versie 7 (Daisy)
Zelfde framing en commando's als versie 6, met deze verschillen (zie `Fmt` in `pc/protocol.py`): celwaarden zijn `float32` (MEM_WRITE, CELLS, DUMP); offsets en lengtes
(PROG_WRITE, PROG_COMMIT, META_WRITE, COMMITTED, DUMP) zijn `u16`; PONG meldt `prog_bytes`/`meta_bytes` als u16, de samplerate en een vlag voor MIDI; `SETTINGS(tick_hz, cells_div)` negeert
`tick_hz` en `cells_div` telt in milliseconden (de PONG meldt als "tick_hz" de waarde 1000). Nieuw: `LEARN(aan)` en het event `LEARNED(soort, kanaal, nummer)`. `LEARN(2)` wacht alleen op een NRPN (CC 99/98 en dan CC 6/38); dat komt terug als `LEARNED(3, kanaal, MSB, LSB)` (4 bytes, nummer = MSB * 128 + LSB).
`ACTIVITY` (20 keer per seconde): piek van 10 ingangen en 10 uitgangen, aantal MIDI-berichten in/uit, en (26 bytes) het laatst ontvangen MIDI-bericht (status, d1, d2) met een volgnummer; een editor die het oude bericht van 22 bytes krijgt toont dan geen laatste bericht.
De meta-ruimte is 16 kB; `DUMP` stuurt hem maar tot de laatste byte die niet 0 is. Een instructie mag meer dan een uitgangscel hebben (`midi.in`: `dst` t/m `dst+3`, tabel `NG_NOUT`).
De editor zet de PC-kant om met `protocol.set_version()` zodra de PONG binnenkomt. Een programma wordt op de Daisy in een tweede buffer opgebouwd en tussen twee audioblokken omgezet: geen stilte tijdens het patchen en een ongeldig programma laat het draaiende ongemoeid.

## Tests
- `python3 test/test_system.py`: echte firmware-kern + protocol + compiler (vereist g++). Elk nodetype wordt met
  willekeurige invoer, ook de uiterste waarden, vergeleken met de Python-referentie `test/sim.py`; verder feedback,
  foutpaden, hot-patch met behoud van toestand, CELLS-sweep, volle seriele buffer en capaciteit, EEPROM (herstart, kapotte of onderbroken
  opslag, slijtage) en 60 willekeurige graphs door DUMP -> terugbouwen -> zelfde programma.
- `python3 test/test_daisy.py` (265 controles): de Daisy-bibliotheek (`test/harness7.cpp`, per sample, `test/sim7.py` met float-referenties): elke node tegen de referentie, 10 audio in/uit, mc.adc/mc.dac, MIDI in/uit, learn,
  hot-patch, ongeldige programma's, programma > 255 bytes, opslaan/herstarten, dump -> adopt, CELLS bij een volle buffer.
- `python3 test/test_patchstore.py` (zonder C++): `midi.in` met vier uitgangen (cellen, draden, adopt) en de complete patch in de meta: inpakken, terughalen met subpatches/namen/formaten/learn/buffernamen, zelfde programma en toestandscellen, weigeren bij een oudere patch.
- `python3 test/test_canvas.py`: canvas-logica, inclusief insert in draden, raakzones en de keuzelijst
- `python3 test/test_editor_smoke.py`: editor-glue met een nep-dearpygui. Dit controleert niet of de echte Dear
  PyGui-aanroepen zich zo gedragen; dat blijft alleen door de editor echt te starten te zien.

## Een nodetype toevoegen
1. Regel in `shared/nodes.json` (naam, aliassen, ingangen met standaardwaarde en `arg`, `state`, `imm`)
2. `python3 tools/gen_header.py` en `python3 tools/gen_docs.py` (`"targets": ["nano"]` of `["daisy"]` als de node maar op een MCU bestaat; nano-nodes moeten de eerste id's hebben)
3. `case` in `run_graph()` in `ngcore.cpp` en dezelfde regel in `ref_op()` in `test/sim.py` (Nano), en/of `case` in `runSample()` in `daisy/NodeGraph/NodeGraph.cpp` en `ref_op7()` in `test/sim7.py` (Daisy)
De editor en de tests pakken het nieuwe type automatisch op.

## Let op
- Een stroomuitval midden in een EEPROM-opslag (tot ca. 3 s bij een grote wijziging) laat geen bruikbaar beeld achter; de Nano start dan leeg.
- Toestand die tijdens het opslaan doorloopt (bijv. een teller) wordt niet op een enkel moment vastgelegd; na een herstart loopt hij licht anders door.
- De keuzelijst-bediening met Tab/Enter en de focus van het tekstveld na overnemen zijn alleen met een nep-Dear PyGui getest.
- De AVR-build en de echte Dear PyGui-GUI zijn hier niet gedraaid (geen avr-gcc/dearpygui beschikbaar). De kern is wel op de
  PC gecompileerd en getest. Meet op de Nano de werkelijke tijd per tick: `max us/tick` staat in de statusregel.
  Rekenen gebeurt in 32 bit (`*`, `/`, `slide`, `wrap`, `fold`, `phasor`, `lfo` hebben eigen 32-bit routines); alleen `map` gebruikt nog 64-bit en is op een AVR de duurste node.
  De CRC werkt met een tabel, de loop verwerkt hooguit een bericht per ronde en de EEPROM-opslag doet hooguit 8 bytes per tick, zodat bewerken geen overruns geeft.
- Patchbestanden en boxnamen uit de eerste versie (`slew`, de oude `lfo`, `smooth`) zijn niet compatibel; `slide` vervangt `slew`.

## Daisy Seed
Zie [daisy/README.md](daisy/README.md). Niet gedaan en niet getest: de libDaisy-build van het voorbeeld en draaien op echte hardware.
