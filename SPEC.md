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
    * alle c++ operators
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
* darkmode schakelaar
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