// DaisyVizz NodeGraph: een patch uit de node-editor (PC) draait hier als per-sample float-graph.
//
// Gebruik in je eigen project (zie README.md):
//   1. voeg core/ toe aan C_INCLUDES en core/NodeGraph.cpp aan CPP_SOURCES
//   2. ng.init(samplerate); ng.setWriter(...); ng.setSaver(...)           (eenmalig)
//   3. in je audio-callback:  ng.process(in, out, size);                   (10 in, 10 uit)
//   4. in je hoofdlus:        ng.feed(bytes, n) voor alles wat uit USB/UART komt, en ng.poll(System::GetNow());
//   5. MIDI: ng.midiIn(...) voor elk bericht dat jij ontvangt; while (ng.midiOut(msg)) { stuur msg }
//
// Threads: process() mag in de audio-interrupt draaien, al het andere in je hoofdlus (feed/poll/midiIn/midiOut mogen
// niet tegelijk met elkaar draaien). Een nieuw programma wordt in de ongebruikte buffer opgebouwd en tussen twee
// audioblokken omgezet, dus er valt geen audio weg bij het patchen; de toestand (filters, fases) blijft behouden.
#pragma once
#include <stddef.h>
#include <stdint.h>

#include "ng_types.h"

namespace ng {

// grootste opslagbeeld (ca. 18,4 kB: de meta-ruimte bevat ook de complete patch van de editor, met subpatches en namen)
constexpr size_t kBlobMax = 16 + NG_MAX_PROG + NG_MAX_CELLS * 4 + NG_META_BYTES + 1;
constexpr int kAudioIn = NG_NADC;     // 10
constexpr int kAudioOut = NG_NDAC;    // 10

// Bytes naar de PC (USB-CDC of UART). Geef true terug als alles in de verzendbuffer is gekomen; false = busy, de kern probeert later opnieuw.
typedef bool (*WriteFn)(const uint8_t* data, size_t len, void* user);
// Bewaar de blob (permanent: QSPI-flash, SD, ...). true = gelukt. Laad hem bij het opstarten terug met deserialize().
typedef bool (*SaveFn)(const uint8_t* blob, size_t len, void* user);

struct Stats {
  uint16_t overruns = 0;       // zet zelf als je ze telt
  uint16_t max_load_us = 0;    // zet zelf: de duur van de langste process() in microseconden (bijv. met de DWT-cyclusteller); wordt na elk STATS-bericht gewist.
                               // De editor rekent hier het cpu-percentage mee uit (t.o.v. de duur van een blok); 0 = niet gemeten
};

class NodeGraph {
 public:
  NodeGraph();

  void init(float sampleRate);                       // roep voor de eerste process() aan
  void setWriter(WriteFn fn, void* user = nullptr) { write_ = fn; write_user_ = user; }
  void setSaver(SaveFn fn, void* user = nullptr) { save_ = fn; save_user_ = user; }

  // ---- audio ----------------------------------------------------------------
  // in[0..9] en out[0..9]: pointers naar `n` samples; `in` zelf of een nullptr-ingang is stilte, een nullptr-uitgang wordt overgeslagen.
  // Uitgangen die geen dac-node schrijft krijgen 0.
  void process(const float* const* in, float* const* out, size_t n);

  // ---- verbinding met de editor -----------------------------------------------
  void feed(const uint8_t* data, size_t len);        // ontvangen bytes van de PC
  void feed(uint8_t b);
  void poll(uint32_t nowMs);                         // dump, opslaan, waarden en statistieken naar de PC

  // ---- MIDI: jij levert het, de graph geeft het terug ------------------------------
  void midiIn(uint8_t status, uint8_t d1, uint8_t d2 = 0);   // een compleet kanaalbericht (0x80..0xEF)
  void midiIn(const uint8_t* bytes, size_t len);             // ruwe stroom (UART): running status en realtime-bytes worden afgehandeld
  bool midiOut(uint8_t msg[3]);                              // true als er een bericht klaarstond (3 bytes: status, d1, d2)
  bool learning() const { return learn_; }                   // een LEARN van de editor wacht op het volgende bericht

  // ---- permanent geheugen ---------------------------------------------------------
  size_t serialize(uint8_t* buf, size_t cap) const;          // 0 als cap te klein is; kBlobMax bytes is altijd genoeg
  bool deserialize(const uint8_t* buf, size_t len);          // false bij een ongeldig of ander-versie beeld (de graph blijft dan leeg)

  // ---- directe toegang (tests, eigen UI) ----------------------------------------------
  float cell(int i) const { return m_[i]; }
  void setCell(int i, float v) { m_[i] = v; }
  uint16_t progLen() const { return plen_[active_]; }
  void reset();                                              // wist graph en cellen (zoals RESET van de editor)

  // ---- buffers (nodes buffer/read/write) -----------------------------------------------
  // Standaard een eigen array van NG_POOL_FLOATS floats. Dat is groot (4 MB): zet hem met -DNG_POOL_SDRAM (libDaisy: C_DEFS) in de SDRAM,
  // of geef met setBufferPool() je eigen geheugen (dan moet `floats` minstens zo groot zijn als de editor aanneemt: NG_POOL_FLOATS).
  void setBufferPool(float* mem, size_t floats) { pool_ = mem; poolN_ = floats; }

  // ---- geheugen voor de DaisySP-nodes (-DNG_DAISYSP) ----------------------------------------------------
  // Twee vaste pools waaruit de kern elke DaisySP-instantie uitdeelt: `fast` (intern RAM) voor kleine objecten
  // (<= NG_DSP_FAST_OBJ bytes), `big` (SDRAM) voor de rest; is er in de ene geen plek, dan de andere. Standaard eigen arrays van
  // NG_DSP_FAST_BYTES (64 kB) en NG_DSP_POOL_BYTES (met NG_POOL_SDRAM: de SDRAM min de buffers en 4 MB voor jezelf, 56 MB).
  // Alleen aanroepen voor de eerste PROG_COMMIT / deserialize(). Geheugen moet 8-byte uitgelijnd zijn.
  void setDspPool(void* fast, size_t fastBytes, void* big, size_t bigBytes);
  size_t dspUsed() const;                                    // bytes in gebruik door het draaiende programma (beide pools)
  size_t dspCapacity() const { return dspCap_[0] + dspCap_[1]; }

  Stats stats;
  uint16_t cellsDivMs = 50;                                  // interval tussen CELLS-stukjes (editor: SETTINGS)

 private:
  // frame-laag
  void handleFrame(uint8_t* data, size_t len);
  bool send(uint8_t cmd, const uint8_t* payload, size_t len);
  void sendError(uint8_t code, uint8_t detail);
  void cmdPing();
  void cmdMemWrite(const uint8_t* p, size_t len);
  void cmdProgWrite(const uint8_t* p, size_t len);
  void cmdProgCommit(const uint8_t* p, size_t len);
  void cmdMetaWrite(const uint8_t* p, size_t len);
  void cmdSettings(const uint8_t* p, size_t len);
  bool validate(const uint8_t* p, size_t len, uint16_t* at, uint8_t* code) const;
  void stepDump();
  bool sendCells();
  void sendStats();
  void trackPeaks(const float* const* in, float* const* out, size_t n);
  // buffers
  void buildBufTable(uint8_t slot);
  void clearChangedBuffers(uint8_t slot);
  // DaisySP-instanties (NG_DAISYSP)
  bool dspPrepare(uint8_t slot, bool keep, uint16_t* at);   // geheugen voor programma `slot`; false = pool vol (bij instructie *at)
  void dspStartNew(uint8_t slot);                            // de nieuwe instanties van `slot` starten
  bool dspAlloc(uint8_t slot, uint32_t size, uint8_t pref, uint8_t* pool, uint32_t* off) const;
  // graph
  void runSample(const uint8_t* prog, uint16_t plen, const float* const* in, float* const* out, size_t s);
  // midi
  void midiMsg(uint8_t status, uint8_t d1, uint8_t d2);
  void pushMidiOut(uint8_t a, uint8_t b, uint8_t c);
  uint8_t midiOutFree() const { return (uint8_t)((mo_r_ - mo_w_ - 1) & 63); }
  void nrpnCC(uint8_t ch, uint8_t d1, uint8_t d2);         // CC 99/98/101/100/6/38: NRPN-parser per kanaal
  int nrpnFind(uint32_t key, bool insert);                 // slot in nrpn_ (of -1)

  struct Chan {
    uint8_t cc[128];
    int16_t bend;            // -8192..8191
    uint8_t stack[16];       // ingedrukte noten, laatste bovenop
    uint8_t depth;
    uint8_t note, vel;
    bool nrpnOn;             // CC 99/98 kwam na de laatste CC 101/100: CC 6/38 horen bij NRPN cc[99]*128 + cc[98]
  };

  // NRPN-waarden: open adressering op sleutel 1 + (kanaal << 14 | parameter); 0 = leeg. Alleen de hoofdlus schrijft
  // (eerst de waarde, dan de sleutel), process() leest. Vol: nieuwe parameters worden genegeerd.
  static constexpr int kNrpnSlots = 256;
  struct NrpnSlot { volatile uint32_t key; volatile uint16_t val; };
  NrpnSlot nrpn_[kNrpnSlots];

  float m_[NG_MAX_CELLS];
  uint8_t prog_[2][NG_MAX_PROG];
  uint16_t plen_[2];
  volatile uint8_t active_;
  bool patching_;
  uint8_t watch_;
  uint8_t meta_[NG_META_BYTES];
  struct BufDef { uint32_t off, size; };
  BufDef bufs_[2][NG_NBUF];                // per programma: waar elke buffer ligt
  const BufDef* curBuf_;                   // tabel van het programma dat nu draait (alleen audio-kant)
  // per programma en instantienummer: waar het DaisySP-object staat (op 0 = geen)
  struct DspInst { uint32_t off, size; uint8_t op, pool, buf, fresh; };
  DspInst dsp_[2][NG_DSP_SLOTS];
  const DspInst* curDsp_;
  uint8_t* dspMem_[2];                     // 0: intern RAM, 1: SDRAM
  size_t dspCap_[2];
  float* pool_;
  size_t poolN_;
  volatile float inPk_[kAudioIn], outPk_[kAudioOut];   // piek per kanaal sinds het laatste ACTIVITY-bericht
  volatile uint8_t midiInN_, midiOutN_;                  // aantal MIDI-berichten sinds het laatste ACTIVITY-bericht (verzadigt op 255)
  uint32_t lastAct_;
  float invSr_;
  float sr_;
  uint32_t blk_ = 0, ticks_ = 0;     // blokgrootte van de laatste process(); samples sinds de start (24 bit)

  Chan chan_[16];
  uint8_t mo_[64][3];
  volatile uint8_t mo_w_, mo_r_;
  // ruwe MIDI-ingang (midi.in): de hoofdlus zet elk bericht in deze ring, process() haalt er een per sample uit
  volatile uint8_t mi_[64][3];
  volatile uint8_t mi_w_, mi_r_;
  float rawSt_, rawD1_, rawD2_, rawNew_;   // het bericht dat de graph nu ziet (alleen audio-kant)
  uint8_t lastIn_[3], lastSeq_;            // laatst ontvangen bericht en volgnummer, voor de editor (ACTIVITY)
  volatile bool learn_;
  volatile bool learnNrpn_;                // LEARN 2: wacht alleen op een NRPN (CC 99/98 + 6/38), geen losse CC/noot/bend
  volatile bool learned_;
  uint8_t learnedMsg_[4];                  // soort, kanaal, nummer (NRPN: soort 3, nummer als MSB en LSB)
  uint8_t learnedLen_;
  uint8_t mstatus_, mdata_[2], mcount_;
  bool msysex_;

  WriteFn write_;
  void* write_user_;
  SaveFn save_;
  void* save_user_;

  uint8_t blob_[kBlobMax];
  uint8_t rx_[640];
  size_t rxLen_;
  bool rxOverflow_;
  bool pongReq_, saveReq_;
  uint8_t dumpStage_;
  uint16_t dumpIdx_;
  uint16_t dumpMetaEnd_;                   // meta tot en met de laatste byte die niet 0 is (de rest stuurt de dump niet)
  uint8_t sweep_;
  uint32_t lastCells_, lastStats_;
  bool timeInit_;
};

}  // namespace ng
