# DaisyVizz: specificaties

specs
* node editor die een audio mcu live configureerd
* midi learn mogelijk op GUI objecten
    * note on/offs op toggles en trigger,
    * voor sliders, potmeters en numboxes:
        - cc normaal en cc nrpn
        - note velocity
        - pitchbend
        - aftertouch
        - program change
* ondersteuning voor subpatches:
    - openen door ctrl+linkermuisklik op de box
    - dubbelklik op de box opent hem niet, maar bewerkt de naam
    - ESC sluit de subpatch
* welke objecten (nodes)?
    * alle c++ operators:
        ook if, in de vorm van "if" en "?".
    * alle objecten uit de DaisySP library
        - gaan altijd voor met dsy., bijvoorbeeld: dsy.looper, dsy.ladder
    * GUI bedienings objecten:
        * slider
        * potmeter
        * number box
        * toggle switch die 0 of 1 geeft
        * trigger box die een flank geeft van 0 naar 1 naar 0 voor 1 tick
    * GUI weergave objecten
        * number box
        * VU meter verticaal (gewoon een simpele balk zonder getallen)
* audio IO limiet van 24 in 24 uit
* feedback mogelijk zonder extra object:
    * patchkabel wel een duidelijke afwijkend kleur geven.

specs van de c++ core
* laag cpu verbuik van de mcu bij veel nodes (100+ nodes moet zeker kunnen)
* geen bugs
* nooit vastlopen
* zo veel mogelijk objecten kunnen gebruik
* midi IO
* aantal audio kanalen configureerbaar
* bruikbaar op verschillende mcu's, sbc's of andere software zonder specifiek ondersteuning hiervoor moeten inbouwen en een makkelijk c++ interface is dan fijn. Dat houdt in, makkelijke connectie op:
    - audio callback
    - nvs geheugen
    - midi IO

specs van de node editor:
* ingevulde parameter haalt inputpinnen weg.
* mogelijkheid om objecten aan elkaar te knopen in een objectbox, bijv.: [+ wrap] of [? ==5]
* mogelijk om parameter over te slaan met ".", bijv.: [? . . 5], dit laat in1 en in2 zien en in3 niet.
* schakelaar tussen node-patching mode vs text mode (uitgewerkt onder "tekstmodus")
* keuze uit: lightmode, darkmode, yellowmode, greenmode
* node editor bruikbaar op windows, mac, linux
* node editor bevat:
    - globale signaalweergave van:
        - alle audio kanalen
        - midi IO activiteit
        - laatst ontvangen midi data
        - laatste uitgaande midi data
    - weergave terminal van error berichten
    - opslaan knop voor de patch
    - openen knop voor een patch
    - cpu verbruik van de mcu
    - instellingen interval GUI weergave (nu alleen number box)
* patch openen door de .json file erin te slepen
* delen van de patch kunnen kopieren/plakken, ook naar andere openstaande editors toe
* objecten een nieuwe naam kunnen geven op deze verschillende manieren:
    - dubbelklik op text
    - box geselecteerd en dan enter
    - F2
    - je kan met je linkermuisknop ook altijd een deel van de text selecteren om te renamen
* bij een rechtermuisknopselectie van:
    - meerdere objecten met wel/niet patchkabels, optie met de rechtermuisknop:
        - subpatch maken
        - delete
    - 1 object:
        - subpatch maken
        - rename
        - delete
    - subpatch:
        - subpatch uitklappen
        - subpatch openen
        - rename
        - delete
* 1 of meerdere patchkabels kunnen selecteren en op een andere input of output kunnen aansluiten met de linkermuisknop, laat op de patchkabels ook altijd handvatten zien waar aan je kan slepen
* kopieren door linkermuisknop slepen terwijl alt ingedrukt is (volgorde maakt niet uit)
* ctrl+z, ctrl+y moet werken
* F1 hulp menu met een lijst van alle objecten
* nieuw object in canvas zetten met "N"
* patchkabels altijd om objecten heen routen
* objecten mogen elkaar niet overlappen
* objecten snappen naar een uitlijning van uitgelijnde IO punten
* weergave hoeveel object en verbindingen je nog kan plaatsen
* ESC deselecteerd de selectie

tekstmodus
* C++-achtige tekst; je kan op elk moment wisselen tussen de node- en de tekstversie
    - zolang de tekst een fout bevat, wacht het wisselen; de foute regel wordt rood gemarkeerd
    - een geldige tekst gaat live naar de mcu, net als een wijziging in de nodes (na 50 ms, alleen het verschil)
    - GUI elementen (slider, knob, toggle, trigger, numbox, meter) staan in een paneel naast de tekst en blijven bedienbaar;
      midi learn hoort bij de naam van het element
* regels:
    - geen ; op het einde; een regeleinde sluit de opdracht af (binnen open haakjes mag een expressie doorlopen)
    - elke regel begint met een naam of een uitgang: `var1 = ...`, `dac(3) = ...`, `out(1) = ...`
    - objecten zijn functies: `osc1 = dsy.osc(440) * 0.5`; de editor schrijft `dsy.`-namen, oude namen (svf) werken ook
    - operators (+ * == ?: ...) worden de bestaande operator-nodes
    - een getal als argument wordt een argument in de box (geen ingang); een naam of expressie wordt een patchkabel
    - open ingangen: `dsy.svf(, , 0.5)`; lege ingangen aan het einde mag je weglaten
    - ingangen bij naam mag ook: `dsy.svf(x, res: 0.7)`
* meerdere uitgangen:
    - op volgorde, met lege plekken om over te slaan: `low, , band = dsy.svf(adc(0), 440, 0.5)` (low, high, band, ...)
    - of met een naam en een punt: `f = dsy.svf(...)` en dan `f.band`
    - zonder punt in een expressie: de eerste uitgang
    - genummerde uitgangen (mc.split, subpatches zonder namen): `s[0]`, `s[1]`
* feedback en hergebruik van namen:
    - elke toewijzing maakt een nieuwe versie van een naam
    - een naam lezen geeft de laatste versie erboven; staat er geen versie boven, dan is het de vorige sample (feedback, oranje patchkabel)
    - `blk(x)`: patchkabel met blokvertraging
    - van nodes naar tekst volgt de tekst de volgorde van de compiler, zodat de feedbackkabel op dezelfde plek terugkomt
* subpatches:
    - `sub verb(time, drywet, feedback) { ... return left, right }`: de parameters zijn de inlets (op volgorde), de return-waarden de outlets
    - in(n) en out(n) werken ook: `ding = in(0)`, `out(1) = luidsignaal`
    - aanroep: `l, r = verb(adc(0), 0.5, 0.3)`
    - de naam is de definitie: een wijziging van de inhoud geldt altijd voor alle subpatches met dezelfde naam (in nodes en tekst);
      elke aanroep houdt wel zijn eigen toestand (delays, filters)
    - hernoemen naar een nieuwe naam maakt een losse kopie; hernoemen naar een bestaande naam neemt die inhoud over (met waarschuwing)
    - oude patches met verschillende subpatches onder dezelfde naam: bij het laden krijgt de tweede naam_2
    - een sub staat altijd los (geen sub in een sub), maar mag wel andere subs aanroepen; zichzelf aanroepen kan niet
    - een sub die nergens aangeroepen wordt bestaat in de nodes niet: de editor meldt dat
    - een subpatch-naam die ook een functie is (metro) krijgt in de tekst een nummer (metro1); in de nodes blijft hij metro
    - de standen van bedieningsboxen in een subpatch zijn per aanroep eigen (alleen de inhoud wordt gedeeld)
    - een lus door een subpatch zonder vertraging (kan in de nodes) krijgt in de tekst een sample vertraging; de editor waarschuwt
* for loops:
    - `for i in 0..8 { dac(i + 2) = dsy.svf(adc(i + 2), 200 * (i + 1), 0.5) }`
    - het aantal herhalingen ligt vast bij het compileren (geen signaal); de loop wordt uitgerold tot N kopieën
    - `i` is per kopie een vaste waarde, dus rekenen met `i` geeft argumenten in de boxen
    - optellen over de herhalingen: `mix = 0` voor de loop, `mix = mix + ...` erin (zie de versieregel bij feedback)
    - in de nodes wordt een loop een loop-box (een soort subpatch met kop `for i 0 8`); binnenin staat één kopie met `i` als constante;
      een wijziging binnenin geldt voor alle kopieën en de tekst krijgt de loop terug
    - `0..8` is 0 t/m 7 (tot, zonder 8); hoogstens 256 keer; van en tot mogen een buitenste loopvariabele gebruiken (`for j in 0..i + 1`)
    - namen van buiten die de loop leest worden inlets van de loop-box; namen die de loop een waarde geeft en die buiten bestaan of
      erna gebruikt worden, outlets. Een inlet en outlet met dezelfde naam geven hun waarde door aan de volgende kopie (`mix`)
    - in de nodes: typ `for i 0 8`; binnenin mag een argument `i` gebruiken (`dac i+2`, `const i`), en `inlet mix` / `outlet mix`
      geven de naam; een loop deelt niets met andere loops (geen naam als bij subpatches)
    - bedieningsboxen in een loop hebben één stand voor alle kopieën
* commentaar:
    - `//` in de tekst wordt in de nodes een commentaarbox (alleen in de editor, gaat niet naar de mcu)
    - terug naar tekst komt het commentaar boven de regel van de box die er het dichtst onder staat
    - commentaar achter een regel (`x = 1 // uitleg`) wordt ook een commentaarbox; terug in tekst staat het boven die regel
    - in de nodes: typ `// tekst` in een box (alleen tekst, zonder rand; geen in- en uitgangen)
* van nodes naar tekst:
    - een uitgang die één keer gebruikt wordt komt in de expressie; meer gebruikt of in een feedbacklus: een naam (bijv. svf1)
    - posities van de boxen worden per naam bewaard; een nieuwe naam krijgt automatisch een plek

toekomst
* sample player met mogelijkheid:
    - om samples in te laden vanuit de editor
    - om een audio sample op te nemen uit de mcu
    - samples af te spelen uit flash of sd kaart
    - nvs opslag in flash of sd kaart
* mogelijkheid om subpatch te compileren tot een object die meegenomen kan worden in de compilatie van de c++ core, wat de cpu efficientie toen goede komt en waardoor je het gewoon als object kan kiezen in de editor:
    - met flash knop in de editor
        - en altijd optie om originele firmware terug te flashen
* editor openen vanuit flash geheugen van Daisy