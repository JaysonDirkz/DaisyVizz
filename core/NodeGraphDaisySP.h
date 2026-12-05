// DaisyVizz: de DaisySP-objecten van Electrosmith als nodes (intern, gebruikt door NodeGraph.cpp).
//
// Aanzetten: compileer core/NodeGraphDaisySP.cpp mee, link DaisySP (libDaisy-Makefile: DAISYSP_DIR) en zet -DNG_DAISYSP
// (libDaisy: C_DEFS += -DNG_DAISYSP). Zonder NG_DAISYSP is dit bestand leeg en meldt de firmware de DaisySP-nodes niet
// in PONG; de editor weigert ze dan.
//
// Elk DaisySP-type heeft een vast aantal instanties (NG_MAX_DSP_* in ng_types.h, uit "dsp.max" in shared/nodes.json).
// De editor geeft elke box een eigen slot. Een instantie wordt bij een PROG_COMMIT in de hoofdlus (her)gestart als haar
// slot nog niet in het draaiende programma zat; zo blijft de toestand (fases, filters, delays) bij het patchen staan.
// Grote objecten (chorus, phaser, pitchshift, delay, ...) staan met -DNG_POOL_SDRAM in de SDRAM, net als de buffers.
#pragma once
#include <stddef.h>
#include <stdint.h>

#include "ng_types.h"

namespace ng {
namespace dsp {

struct Buf {                 // de buffer van een looper/granular (nullptr/0 = geen buffer)
  float* mem;
  uint32_t size;
};

// (her)start instantie `slot` van DaisySP-type `op` (alleen aanroepen als process() hem niet gebruikt)
void init(uint8_t op, uint8_t slot, float sampleRate, Buf buf);
// een sample: `in` heeft NG_NIN[op] waarden, `out` krijgt NG_NOUT[op] waarden
void process(uint8_t op, uint8_t slot, const float* in, float* out);
// RAM per type (bytes, alle instanties samen) en in totaal; big = in de SDRAM-sectie (met NG_POOL_SDRAM)
size_t memoryUsed(bool big);

}  // namespace dsp
}  // namespace ng
