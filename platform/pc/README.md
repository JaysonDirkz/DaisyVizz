# DaisyVizz PC-host

De DaisyVizz-kern (`core/`) als gewoon programma op de PC: patchen en luisteren zonder Daisy Seed. De editor praat er hetzelfde
protocol mee als met de Seed, alleen over TCP in plaats van USB.

| | Seed | PC-host |
|---|---|---|
| verbinding met de editor | USB-CDC | TCP, standaard `127.0.0.1:5876` (een editor tegelijk) |
| audio | codec, kanaal 0/1 | geluidskaart via [miniaudio](https://miniaud.io) (2 in/2 uit op kanaal 0/1; 2..9 stil), of zonder geluidskaart (`--audio none`) |
| blokgrootte, samplerate | 48, 48 kHz | 48 (de stroom van de geluidskaart wordt in blokken van 48 geknipt), 48 kHz (`--rate`) |
| geheugen | 48 kB snel + ~60 MB SDRAM | standaard even groot (`--pool-big`), dus de editor weigert hetzelfde |
| SAVE | QSPI-flash | bestand (`--store`, standaard `daisyvizz-host.flash`), zelfde twee vakken |
| cpu-meter, overbelasting, profiler | ja | ja, maar gemeten op de PC: een patch die hier licht is, kan op de Seed te zwaar zijn |
| MIDI | UART-MIDI | nog niet |
| DaisySP-nodes | met `-DNG_DAISYSP` | met `-DDAISYSP_DIR=...` (zie onder) |

## Bouwen

Nodig: CMake 3.14+ en een C++14-compiler (gcc, clang, Visual Studio). CMake haalt miniaudio (0.11.25) zelf op van GitHub.

```sh
cmake -S platform/pc -B build/pc -DCMAKE_BUILD_TYPE=Release
cmake --build build/pc --config Release
```

Het programma staat dan in `build/pc/` (Visual Studio: `build/pc/Release/`) als `daisyvizz-host`.

- Met de DaisySP-nodes: voeg `-DDAISYSP_DIR=/pad/naar/DaisySP` toe (DaisySP vanaf master, zoals voor de Seed).
- Zonder internet: `-DMINIAUDIO_DIR=/map/met/miniaudio.h`, of `-DDAISYVIZZ_AUDIO=OFF` (dan alleen `--audio none`).
- Zonder CMake, zonder geluidskaart (zo bouwt `test/test_pchost.py` hem):
  `g++ -std=c++14 -O2 -Icore -o daisyvizz-host platform/pc/host_main.cpp core/NodeGraph.cpp -pthread` (Windows: `-lws2_32` erbij).

## Gebruiken

```sh
build/pc/daisyvizz-host                   # standaard geluidskaart, editor op 127.0.0.1:5876
build/pc/daisyvizz-host --list-devices    # welke geluidskaarten er zijn
build/pc/daisyvizz-host --out 2 --in none # uitgang 2, geen ingang
```

Start daarna de editor: kies `tcp:127.0.0.1:5876 - PC-host` in de poortlijst (hij staat er alleen als de host draait; is het de
enige poort, dan verbindt de editor vanzelf). Een andere computer of poort: zet in de editor `DAISYVIZZ_PC_HOST=adres:poort` en
start de host met `--bind`/`--port` (`--bind 0.0.0.0` heeft geen beveiliging: alleen op een vertrouwd netwerk).

Overige opties: `--wav uit.wav` neemt uitgang 0/1 op, `--seconds S` stopt na S seconden, `-q` alleen fouten, `--help` alles.

## Hoe het werkt

`host_main.cpp` is een firmware zoals `examples/seed_basic/main.cpp`: het werk doen `ng::Host` en `ng::FlashStore`
(`core/NodeGraphHost.h`), het bestand levert alleen de aansluitingen (klok, editorverbinding, "flash" in een bestand, audio).

Op de Daisy lopen de audio en de hoofdlus nooit tegelijk; de kern rekent daarop (zie `DESIGN.md`, sectie 4). Op de PC zijn het
draden op verschillende kernen, dus houdt een mutex ze uit elkaar: de audio per blok, de hoofdlus per ronde (bytes invoeren en
`poll`). Beide zijn kort, maar een programmawissel valideert in de hoofdlus; dat kan een blok vertragen. Kies bij haperingen een
grotere buffer van de geluidskaart (in het audiosysteem van je OS). De profiler-draad speelt de timer-interrupt van de Daisy.

Nog niet: MIDI (de MIDI-boxen draaien, maar er komt niets binnen of buiten) en de host meeleveren met de editor-app.
