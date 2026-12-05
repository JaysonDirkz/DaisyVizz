// DaisyVizz: de DaisySP-objecten van Electrosmith als nodes (intern, gebruikt door NodeGraph.cpp).
//
// Aanzetten: compileer core/NodeGraphDaisySP.cpp mee, link DaisySP (libDaisy-Makefile: DAISYSP_DIR) en zet -DNG_DAISYSP
// (libDaisy: C_DEFS += -DNG_DAISYSP). Zonder NG_DAISYSP is dit bestand leeg en meldt de firmware de DaisySP-nodes niet
// in PONG; de editor weigert ze dan.
//
// Geheugen: NodeGraph deelt elke instantie uit een vaste pool uit (zie NG_DSP_POOL_BYTES / setDspPool in NodeGraph.h).
// De editor geeft elke box een instantienummer (0..NG_DSP_SLOTS-1). Bij een PROG_COMMIT krijgt een instantie die nog niet
// (met hetzelfde type en dezelfde buffer) in het draaiende programma zat nieuw geheugen en wordt ze in de hoofdlus gestart;
// de rest houdt geheugen en toestand. Geheugen van verdwenen instanties komt meteen na de wissel vrij.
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

uint32_t size(uint8_t op);                                            // bytes per instantie (veelvoud van 8)
void init(uint8_t op, void* obj, float sampleRate, Buf buf);          // bouwt (placement-new) en start een instantie in `obj`
void process(uint8_t op, void* obj, const float* in, float* out);     // een sample: NG_NIN[op] ingangen, NG_NOUT[op] uitgangen

}  // namespace dsp
}  // namespace ng
