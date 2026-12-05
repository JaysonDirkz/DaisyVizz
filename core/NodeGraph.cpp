#include "NodeGraph.h"

#include <math.h>
#include <string.h>

#ifdef NG_DAISYSP
#include "NodeGraphDaisySP.h"
#endif

namespace ng {

// ---- hulpfuncties ---------------------------------------------------------
static uint8_t crc8(const uint8_t* d, size_t n) {
  uint8_t crc = 0;
  while (n--) {
    crc ^= *d++;
    for (int k = 0; k < 8; k++) crc = (crc & 0x80) ? (uint8_t)((crc << 1) ^ 0x07) : (uint8_t)(crc << 1);
  }
  return crc;
}

static size_t cobsEncode(const uint8_t* in, size_t n, uint8_t* out) {
  size_t r = 0, w = 1, codeIdx = 0;
  uint8_t code = 1;
  while (r < n) {
    if (in[r] == 0) {
      out[codeIdx] = code; code = 1; codeIdx = w++; r++;
    } else {
      out[w++] = in[r++]; code++;
      if (code == 0xFF) { out[codeIdx] = code; code = 1; codeIdx = w++; }
    }
  }
  out[codeIdx] = code;
  return w;
}

// in-place; geeft 0 bij een fout
static size_t cobsDecode(uint8_t* buf, size_t n) {
  size_t r = 0, w = 0;
  while (r < n) {
    uint8_t code = buf[r++];
    if (code == 0) return 0;
    size_t k = code - 1;
    if (r + k > n) return 0;
    while (k--) buf[w++] = buf[r++];
    if (code != 0xFF && r < n) buf[w++] = 0;
  }
  return w;
}

static inline uint16_t rd16(const uint8_t* p) { return (uint16_t)(p[0] | (p[1] << 8)); }
static inline void wr16(uint8_t* p, uint16_t v) { p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8); }
static inline float rdf(const uint8_t* p) { float f; memcpy(&f, p, 4); return f; }
static inline void wrf(uint8_t* p, float f) { memcpy(p, &f, 4); }

static inline float b2f(bool b) { return b ? 1.0f : 0.0f; }
static inline int32_t toInt(float x) {           // het gehele deel (naar beneden) voor de bit-nodes
  if (!(x > -1e9f)) return -1000000000;
  if (x > 1e9f) return 1000000000;
  return (int32_t)floorf(x);
}
static inline int chanOf(float x) { int c = (int)(x + 0.5f); return c < 0 ? 0 : (c > 15 ? 15 : (c & 15)); }
static inline int ccOf(float x) { int c = (int)(x + 0.5f); return c < 0 ? 0 : (c > 127 ? 127 : c); }
static inline int nrpnOf(float x) { int c = (int)(x + 0.5f); return c < 0 ? 0 : (c > 16383 ? 16383 : c); }
static inline uint32_t nrpnKey(int ch, int num) { return 1u + (((uint32_t)ch << 14) | (uint32_t)num); }

// -DNG_POOL_SDRAM: zet de pool in de Daisy SDRAM (zelfde sectie als DSY_SDRAM_BSS uit libDaisy)
#if defined(NG_POOL_SDRAM) && !defined(NG_POOL_ATTR)
#define NG_POOL_ATTR __attribute__((section(".sdram_bss")))
#endif
#ifndef NG_POOL_ATTR
#define NG_POOL_ATTR
#endif
static float g_defaultPool[NG_POOL_FLOATS] NG_POOL_ATTR;

// ---- geheugen voor de DaisySP-nodes ---------------------------------------------------------------------------------
// NG_DSP_FAST_BYTES: intern RAM voor kleine objecten; NG_DSP_POOL_BYTES: de grote pool, met NG_POOL_SDRAM in de SDRAM.
// Standaard krijgt de grote pool alles wat er van de 64 MB SDRAM van de Daisy Seed overblijft na de buffers en NG_DSP_SDRAM_RESERVE
// (4 MB voor je eigen DSY_SDRAM_BSS-variabelen). Zet ze met -D om, of geef je eigen geheugen met setDspPool().
#ifdef NG_DAISYSP
#ifndef NG_DSP_FAST_BYTES
#define NG_DSP_FAST_BYTES (64u * 1024u)
#endif
#ifndef NG_DSP_FAST_OBJ
#define NG_DSP_FAST_OBJ 4096u                       // objecten tot zo groot gaan bij voorkeur in het snelle interne RAM
#endif
#ifndef NG_DSP_POOL_BYTES
#if defined(NG_POOL_SDRAM)
#ifndef NG_DSP_SDRAM_RESERVE
#define NG_DSP_SDRAM_RESERVE (4u * 1024u * 1024u)
#endif
#define NG_DSP_POOL_BYTES (64u * 1024u * 1024u - (uint32_t)NG_POOL_FLOATS * 4u - NG_DSP_SDRAM_RESERVE)
#else
#define NG_DSP_POOL_BYTES 0u
#endif
#endif
alignas(8) static uint8_t g_dspFast[(NG_DSP_FAST_BYTES) > 0 ? (NG_DSP_FAST_BYTES) : 8];
alignas(8) static uint8_t g_dspBig[(NG_DSP_POOL_BYTES) > 0 ? (NG_DSP_POOL_BYTES) : 8] NG_POOL_ATTR;
#endif

NodeGraph::NodeGraph()
    : active_(0), patching_(false), watch_(0), invSr_(1.0f / NG_DEFAULT_SAMPLE_RATE), sr_(NG_DEFAULT_SAMPLE_RATE),
      mo_w_(0), mo_r_(0), learn_(false), learnNrpn_(false), learned_(false), learnedLen_(3), mstatus_(0), mcount_(0), msysex_(false),
      write_(nullptr), write_user_(nullptr), save_(nullptr), save_user_(nullptr),
      rxLen_(0), rxOverflow_(false), pongReq_(false), saveReq_(false), dumpStage_(0), dumpIdx_(0), dumpMetaEnd_(0), sweep_(0),
      lastCells_(0), lastStats_(0), timeInit_(false) {
  lastAct_ = 0;
  mi_w_ = mi_r_ = 0;
  rawSt_ = rawD1_ = rawD2_ = rawNew_ = 0.0f;
  lastIn_[0] = lastIn_[1] = lastIn_[2] = 0;
  lastSeq_ = 0;
  for (int i = 0; i < kAudioIn; i++) inPk_[i] = 0.0f;
  for (int i = 0; i < kAudioOut; i++) outPk_[i] = 0.0f;
  midiInN_ = midiOutN_ = 0;
  plen_[0] = plen_[1] = 0;
  memset(bufs_, 0, sizeof bufs_);
  curBuf_ = bufs_[0];
  memset(dsp_, 0, sizeof dsp_);
  curDsp_ = dsp_[0];
#ifdef NG_DAISYSP
  dspMem_[0] = g_dspFast; dspCap_[0] = NG_DSP_FAST_BYTES;
  dspMem_[1] = g_dspBig; dspCap_[1] = NG_DSP_POOL_BYTES;
#else
  dspMem_[0] = dspMem_[1] = nullptr; dspCap_[0] = dspCap_[1] = 0;
#endif
  pool_ = g_defaultPool;
  poolN_ = NG_POOL_FLOATS;
  memset(m_, 0, sizeof m_);
  memset(prog_, 0, sizeof prog_);
  memset(meta_, 0, sizeof meta_);
  memset(chan_, 0, sizeof chan_);
  memset((void*)nrpn_, 0, sizeof nrpn_);
  memset(learnedMsg_, 0, sizeof learnedMsg_);
}

void NodeGraph::init(float sampleRate) {
  sr_ = sampleRate > 1.0f ? sampleRate : (float)NG_DEFAULT_SAMPLE_RATE;
  invSr_ = 1.0f / sr_;
}

// ---- DaisySP-instanties --------------------------------------------------------------------
static inline bool isDsp(uint8_t op) { return op >= NG_DSP_FIRST && op < NG_NTYPES; }

static inline bool supported(uint8_t op) {
#ifdef NG_DAISYSP
  if (NG_SUPPORTED_DSP[op >> 3] & (1u << (op & 7))) return true;
#endif
  return (NG_SUPPORTED[op >> 3] & (1u << (op & 7))) != 0;
}

void NodeGraph::setDspPool(void* fast, size_t fastBytes, void* big, size_t bigBytes) {
  dspMem_[0] = (uint8_t*)fast; dspCap_[0] = fast ? fastBytes : 0;
  dspMem_[1] = (uint8_t*)big; dspCap_[1] = big ? bigBytes : 0;
}

size_t NodeGraph::dspUsed() const {
  size_t n = 0;
  for (int i = 0; i < NG_DSP_SLOTS; i++) if (dsp_[active_][i].op) n += dsp_[active_][i].size;
  return n;
}

#ifdef NG_DAISYSP
// Eerste vrije plek van `size` bytes in een pool (pref eerst, dan de andere). Bezet is wat het draaiende programma gebruikt
// plus wat programma `slot` al heeft; wat alleen in een ouder programma stond is vrij (process() draait in de audio-interrupt
// op dezelfde kern, dus na de wissel gebruikt niemand het nog).
bool NodeGraph::dspAlloc(uint8_t slot, uint32_t size, uint8_t pref, uint8_t* pool, uint32_t* off) const {
  for (int t = 0; t < 2; t++) {
    const uint8_t pl = (uint8_t)(t ? pref ^ 1 : pref);
    const size_t cap = dspCap_[pl];
    if (!dspMem_[pl] || size > cap) continue;
    // kandidaten: het begin van de pool en het eind van elk bezet blok; de laagste die nergens overlapt
    bool found = false;
    uint32_t best = 0;
    for (int c = -1; c < 2 * NG_DSP_SLOTS; c++) {
      uint32_t at = 0;
      if (c >= 0) {
        const DspInst& e = dsp_[c < NG_DSP_SLOTS ? active_ : slot][c % NG_DSP_SLOTS];
        if (!e.op || e.pool != pl) continue;
        at = e.off + e.size;
      }
      if ((uint64_t)at + size > cap || (found && at >= best)) continue;
      bool clash = false;
      for (int k = 0; k < 2 * NG_DSP_SLOTS && !clash; k++) {
        const DspInst& e = dsp_[k < NG_DSP_SLOTS ? active_ : slot][k % NG_DSP_SLOTS];
        if (e.op && e.pool == pl && at < e.off + e.size && e.off < at + size) clash = true;
      }
      if (!clash) { best = at; found = true; }
    }
    if (found) { *pool = pl; *off = best; return true; }
  }
  return false;
}
#endif

// Geheugen voor de DaisySP-instanties van programma `slot` (nog niet actief). keep: een instantie met hetzelfde nummer, type en
// dezelfde buffer in het draaiende programma houdt haar geheugen (en toestand); de rest krijgt nieuw geheugen (fresh).
// false: de pool is vol bij de instructie op *at; het draaiende programma blijft dan ongemoeid.
bool NodeGraph::dspPrepare(uint8_t slot, bool keep, uint16_t* at) {
  memset(dsp_[slot], 0, sizeof dsp_[slot]);
#ifdef NG_DAISYSP
  const uint8_t a = active_;
  const uint8_t* p = prog_[slot];
  for (uint16_t pc = 0; pc < plen_[slot]; pc += NG_ILEN[p[pc]]) {
    const uint8_t op = p[pc];
    if (!isDsp(op)) continue;
    const uint8_t* q = p + pc + 2 + NG_NIN[op];          // [instantie][buffer-id?]
    const uint8_t id = q[0];
    const bool hasBuf = NG_ILEN[op] - 2 - NG_NIN[op] > 1;
    DspInst& e = dsp_[slot][id];
    e.op = op; e.buf = hasBuf ? q[1] : 0xFF; e.size = dsp::size(op);
    const DspInst& o = dsp_[a][id];
    bool same = keep && slot != a && o.op == op;
    if (same && hasBuf) {
      const BufDef &ob = bufs_[a][o.buf], &nb = bufs_[slot][e.buf];
      same = ob.off == nb.off && ob.size == nb.size;
    }
    if (same) { e.pool = o.pool; e.off = o.off; e.fresh = 0; continue; }
    e.op = 0;                                            // nog niet bezet tijdens het zoeken
    uint8_t pool; uint32_t off;
    if (!dspAlloc(slot, dsp::size(op), dsp::size(op) <= NG_DSP_FAST_OBJ ? 0 : 1, &pool, &off)) { *at = pc; return false; }
    e.op = op; e.pool = pool; e.off = off; e.fresh = 1;
  }
#else
  (void)keep; (void)at;
#endif
  return true;
}

// Start de nieuwe instanties van programma `slot`. Alleen vanuit de hoofdlus, voor de wissel: process() gebruikt ze dan nog niet.
void NodeGraph::dspStartNew(uint8_t slot) {
#ifdef NG_DAISYSP
  for (int id = 0; id < NG_DSP_SLOTS; id++) {
    const DspInst& e = dsp_[slot][id];
    if (!e.op || !e.fresh) continue;
    dsp::Buf b = {nullptr, 0};
    if (e.buf != 0xFF && bufs_[slot][e.buf].size) { b.mem = pool_ + bufs_[slot][e.buf].off; b.size = bufs_[slot][e.buf].size; }
    dsp::init(e.op, dspMem_[e.pool] + e.off, sr_, b);
  }
#else
  (void)slot;
#endif
}

void NodeGraph::reset() {
  uint8_t other = active_ ^ 1;
  plen_[other] = 0;
  memset(bufs_[other], 0, sizeof bufs_[other]);
  memset(dsp_[other], 0, sizeof dsp_[other]);
  active_ = other;                         // de audio draait vanaf het volgende blok een lege graph
  patching_ = false;
  watch_ = 0;
  sweep_ = 0;
  for (int i = 0; i < NG_MAX_CELLS; i++) m_[i] = 0;
}

// ---- verbinding: binnenkomend ------------------------------------------------
void NodeGraph::feed(uint8_t b) {
  if (b != 0) {
    if (rxLen_ < sizeof rx_) rx_[rxLen_++] = b; else rxOverflow_ = true;
    return;
  }
  if (rxOverflow_) sendError(NG_ERR_BAD_LEN, 0);
  else if (rxLen_ > 0) handleFrame(rx_, rxLen_);
  rxLen_ = 0;
  rxOverflow_ = false;
}

void NodeGraph::feed(const uint8_t* data, size_t len) {
  for (size_t i = 0; i < len; i++) feed(data[i]);
}

void NodeGraph::handleFrame(uint8_t* data, size_t len) {
  size_t n = cobsDecode(data, len);
  if (n < 2) { sendError(NG_ERR_BAD_LEN, 0); return; }
  if (crc8(data, n - 1) != data[n - 1]) { sendError(NG_ERR_BAD_CRC, 0); return; }
  const uint8_t* p = data + 1;
  size_t plen = n - 2;
  switch (data[0]) {
    case NG_CMD_PING:        cmdPing(); break;
    case NG_CMD_RESET:       reset(); break;
    case NG_CMD_MEM_WRITE:   cmdMemWrite(p, plen); break;
    case NG_CMD_PROG_WRITE:  cmdProgWrite(p, plen); break;
    case NG_CMD_PROG_COMMIT: cmdProgCommit(p, plen); break;
    case NG_CMD_META_WRITE:  cmdMetaWrite(p, plen); break;
    case NG_CMD_SETTINGS:    cmdSettings(p, plen); break;
    case NG_CMD_SAVE:
      if (!save_) sendError(NG_ERR_BAD_CMD, NG_CMD_SAVE); else saveReq_ = true;
      break;
    case NG_CMD_DUMP:        dumpStage_ = 1; dumpIdx_ = 0; break;
    case NG_CMD_LEARN:
      if (plen != 1) { sendError(NG_ERR_BAD_LEN, 0); break; }
      learned_ = false;
      learnNrpn_ = p[0] == 2;              // 1: CC, noot of bend; 2: alleen NRPN
      learn_ = p[0] != 0;
      break;
    default: sendError(NG_ERR_BAD_CMD, data[0]);
  }
}

void NodeGraph::cmdPing() {
  uint8_t b[8 + NG_BITMAP_BYTES + 11];
  b[0] = NG_PROTOCOL_VERSION; b[1] = NG_MAX_CELLS; b[2] = NG_OUT_CELLS; b[3] = NG_NTYPES;
  wr16(b + 4, NG_MAX_PROG); wr16(b + 6, NG_META_BYTES);
  for (int i = 0; i < NG_BITMAP_BYTES; i++) {
    b[8 + i] = NG_SUPPORTED[i];
#ifdef NG_DAISYSP
    b[8 + i] |= NG_SUPPORTED_DSP[i];
#endif
  }
  uint8_t* q = b + 8 + NG_BITMAP_BYTES;
  wr16(q, plen_[active_]); wr16(q + 2, NG_REPORT_HZ); wr16(q + 4, cellsDivMs);
  uint32_t sr = (uint32_t)(sr_ + 0.5f);
  q[6] = (uint8_t)sr; q[7] = (uint8_t)(sr >> 8); q[8] = (uint8_t)(sr >> 16); q[9] = (uint8_t)(sr >> 24);
  q[10] = 1;                                             // bit 0: MIDI (+ learn)
  if (!send(NG_EVT_PONG, b, sizeof b)) pongReq_ = true;
}

void NodeGraph::cmdMemWrite(const uint8_t* p, size_t len) {
  if (len < 2) { sendError(NG_ERR_BAD_LEN, 0); return; }
  unsigned addr = p[0], n = p[1];
  if (n == 0 || len != 2 + 4 * n) { sendError(NG_ERR_BAD_LEN, 0); return; }
  if (addr + n > NG_MAX_CELLS) { sendError(NG_ERR_BAD_ADDR, (uint8_t)addr); return; }
  for (unsigned i = 0; i < n; i++) m_[addr + i] = rdf(p + 2 + 4 * i);
}

void NodeGraph::cmdProgWrite(const uint8_t* p, size_t len) {
  if (len < 3) { sendError(NG_ERR_BAD_LEN, 0); return; }
  size_t off = rd16(p), n = len - 2;
  if (off + n > NG_MAX_PROG) { sendError(NG_ERR_TOO_BIG, (uint8_t)off); return; }
  uint8_t other = active_ ^ 1;
  if (!patching_) {                                      // begin van een wissel: de nieuwe buffer start als kopie van de draaiende
    memcpy(prog_[other], prog_[active_], NG_MAX_PROG);
    plen_[other] = plen_[active_];
    patching_ = true;
  }
  memcpy(prog_[other] + off, p + 2, n);
}

// de buffertabel van een (gevalideerd) programma; ids zonder buffer-instructie krijgen grootte 0 (read geeft 0, write doet niets)
void NodeGraph::buildBufTable(uint8_t slot) {
  memset(bufs_[slot], 0, sizeof bufs_[slot]);
  const uint8_t* p = prog_[slot];
  for (uint16_t pc = 0; pc < plen_[slot]; pc += NG_ILEN[p[pc]]) {
    if (p[pc] != NG_BUFFER) continue;
    const uint8_t* q = p + pc + 2;                       // [op][dst][id off(3) size(3)]
    bufs_[slot][q[0]].off = ((uint32_t)q[1] << 16) | ((uint32_t)q[2] << 8) | q[3];
    bufs_[slot][q[0]].size = ((uint32_t)q[4] << 16) | ((uint32_t)q[5] << 8) | q[6];
  }
}

// een buffer die niet in dezelfde plek en grootte in het draaiende programma zit, begint leeg
void NodeGraph::clearChangedBuffers(uint8_t slot) {
  for (int i = 0; i < NG_NBUF; i++) {
    const BufDef& nb = bufs_[slot][i];
    if (!nb.size) continue;
    bool same = false;
    for (int j = 0; j < NG_NBUF && !same; j++) same = bufs_[active_][j].size == nb.size && bufs_[active_][j].off == nb.off;
    if (!same) memset(pool_ + nb.off, 0, nb.size * sizeof(float));
  }
}

bool NodeGraph::validate(const uint8_t* p, size_t len, uint16_t* at, uint8_t* code) const {
  size_t pc = 0;
  while (pc < len) {
    *at = (uint16_t)pc;
    uint8_t op = p[pc];
    if (op >= NG_NTYPES) { *code = NG_ERR_BAD_OP; return false; }
    uint8_t il = NG_ILEN[op];
    if (il == 0 || pc + il > len || !supported(op)) { *code = NG_ERR_BAD_OP; return false; }
    if ((unsigned)p[pc + 1] + NG_NOUT[op] > NG_OUT_CELLS) { *code = NG_ERR_BAD_ADDR; return false; }   // alle uitgangscellen (midi.in: 4)
    uint8_t nst = NG_NSTATE[op], ib = 2;
    if (nst) {
      if ((unsigned)p[pc + 2] + nst > NG_MAX_CELLS) { *code = NG_ERR_BAD_ADDR; return false; }
      ib = 3;
    }
    uint8_t nin = NG_NIN[op];
    for (uint8_t k = 0; k < nin; k++)
      if (p[pc + ib + k] >= NG_MAX_CELLS) { *code = NG_ERR_BAD_ADDR; return false; }
    uint8_t lim = NG_IMMLIM[op];
    if (lim && p[pc + ib + nin] >= lim) { *code = NG_ERR_BAD_IMM; return false; }
    if (op == NG_BUFFER || op == NG_READ || op == NG_WRITE) {
      const uint8_t* q = p + pc + ib + nin;
      if (q[0] >= NG_NBUF) { *code = NG_ERR_BAD_IMM; return false; }
      if (op == NG_BUFFER) {
        uint32_t off = ((uint32_t)q[1] << 16) | ((uint32_t)q[2] << 8) | q[3], size = ((uint32_t)q[4] << 16) | ((uint32_t)q[5] << 8) | q[6];
        if (size == 0 || (uint64_t)off + size > poolN_) { *code = NG_ERR_BAD_IMM; return false; }
      } else if (q[1] > 3) { *code = NG_ERR_BAD_IMM; return false; }
    }
    if (isDsp(op)) {                                     // [instantie][buffer-id?]: nummer < NG_DSP_SLOTS en uniek in het programma
      const uint8_t* q = p + pc + ib + nin;
      if (q[0] >= NG_DSP_SLOTS || (il - ib - nin > 1 && q[1] >= NG_NBUF)) { *code = NG_ERR_BAD_IMM; return false; }
      for (size_t rc = 0; rc < pc; rc += NG_ILEN[p[rc]])
        if (isDsp(p[rc]) && p[rc + 2 + NG_NIN[p[rc]]] == q[0]) { *code = NG_ERR_BAD_IMM; return false; }
    }
    pc += il;
  }
  return true;
}

void NodeGraph::cmdProgCommit(const uint8_t* p, size_t len) {
  if (len != 3) { sendError(NG_ERR_BAD_LEN, 0); return; }
  size_t n = rd16(p);
  uint8_t watch = p[2];
  if (n > NG_MAX_PROG) { sendError(NG_ERR_TOO_BIG, 0); return; }
  if (watch > NG_OUT_CELLS) { sendError(NG_ERR_BAD_ADDR, watch); return; }
  uint8_t other = active_ ^ 1;
  if (!patching_) {                                      // alleen de lengte/watch is veranderd (of niets): kopieer de draaiende
    memcpy(prog_[other], prog_[active_], NG_MAX_PROG);
  }
  uint16_t at = 0;
  uint8_t code = 0;
  if (!validate(prog_[other], n, &at, &code)) {
    patching_ = false;                                   // de draaiende graph blijft ongemoeid
    sendError(code, (uint8_t)at);
    return;
  }
  plen_[other] = (uint16_t)n;
  buildBufTable(other);
  if (!dspPrepare(other, true, &at)) {                   // DaisySP-geheugen vol: het draaiende programma blijft
    patching_ = false;
    sendError(NG_ERR_NO_MEM, (uint8_t)at);
    return;
  }
  clearChangedBuffers(other);
  dspStartNew(other);                                    // nieuwe DaisySP-instanties starten (de draaiende behouden hun toestand)
  watch_ = watch;
  if (sweep_ >= watch_) sweep_ = 0;
  active_ = other;                                       // de wissel: een enkele schrijfactie, het audioblok erna draait het nieuwe programma
  patching_ = false;
  uint8_t b[2];
  wr16(b, (uint16_t)n);
  send(NG_EVT_COMMITTED, b, 2);
}

void NodeGraph::cmdMetaWrite(const uint8_t* p, size_t len) {
  if (len < 3) { sendError(NG_ERR_BAD_LEN, 0); return; }
  size_t off = rd16(p), n = len - 2;
  if (off + n > NG_META_BYTES) { sendError(NG_ERR_BAD_ADDR, (uint8_t)off); return; }
  memcpy(meta_ + off, p + 2, n);
}

void NodeGraph::cmdSettings(const uint8_t* p, size_t len) {
  if (len != 4) { sendError(NG_ERR_BAD_LEN, 0); return; }
  uint16_t div = rd16(p + 2);                            // p[0..1] (report_hz) wordt genegeerd: de graph draait op de samplerate
  if (div == 0) { sendError(NG_ERR_BAD_VALUE, 0); return; }
  cellsDivMs = div;
}

// ---- verbinding: uitgaand --------------------------------------------------------
bool NodeGraph::send(uint8_t cmd, const uint8_t* payload, size_t len) {
  if (!write_ || len > 200) return false;
  uint8_t body[210], enc[230];
  body[0] = cmd;
  memcpy(body + 1, payload, len);
  body[1 + len] = crc8(body, 1 + len);
  size_t n = cobsEncode(body, len + 2, enc);
  enc[n++] = 0;
  return write_(enc, n, write_user_);
}

void NodeGraph::sendError(uint8_t code, uint8_t detail) {
  uint8_t b[2] = {code, detail};
  send(NG_EVT_ERROR, b, 2);
}

bool NodeGraph::sendCells() {
  unsigned n = watch_ - sweep_;
  if (n > 16) n = 16;
  uint8_t b[2 + 4 * 16];
  b[0] = sweep_; b[1] = (uint8_t)n;
  for (unsigned i = 0; i < n; i++) wrf(b + 2 + 4 * i, m_[sweep_ + i]);
  if (!send(NG_EVT_CELLS, b, 2 + 4 * n)) return false;
  sweep_ = (uint8_t)(sweep_ + n);
  if (sweep_ >= watch_) sweep_ = 0;
  return true;
}

void NodeGraph::sendStats() {
  uint8_t b[13];
  b[0] = NG_PROTOCOL_VERSION; wr16(b + 1, stats.overruns); wr16(b + 3, stats.max_load_us); wr16(b + 5, plen_[active_]); wr16(b + 7, (uint16_t)blk_);
  size_t used = (dspUsed() + 1023) / 1024, cap = dspCapacity() / 1024;   // DaisySP-geheugen in kB (verzadigt op 65535)
  wr16(b + 9, (uint16_t)(used > 65535 ? 65535 : used)); wr16(b + 11, (uint16_t)(cap > 65535 ? 65535 : cap));
  if (send(NG_EVT_STATS, b, 13)) stats.max_load_us = 0;
}

// Dump van de huidige graph naar de PC: een bericht per aanroep waar de verzendbuffer ruimte voor heeft.
void NodeGraph::stepDump() {
  uint8_t b[3 + 4 * 16 + 70];
  const uint8_t a = active_;
  while (dumpStage_) {
    const uint16_t plen = plen_[a];
    if (dumpStage_ == 1) {
      b[0] = 0; wr16(b + 1, plen); b[3] = watch_;
      if (!send(NG_EVT_DUMP, b, 4)) return;
      dumpStage_ = 2; dumpIdx_ = 0;
    } else if (dumpStage_ == 2) {
      if (dumpIdx_ >= plen) { dumpStage_ = 3; dumpIdx_ = 0; continue; }
      unsigned n = plen - dumpIdx_;
      if (n > 64) n = 64;
      b[0] = 1; wr16(b + 1, dumpIdx_); memcpy(b + 3, prog_[a] + dumpIdx_, n);
      if (!send(NG_EVT_DUMP, b, 3 + n)) return;
      dumpIdx_ += n;
    } else if (dumpStage_ == 3) {
      if (dumpIdx_ >= NG_MAX_CELLS) { dumpStage_ = 4; dumpIdx_ = 0; continue; }
      unsigned n = NG_MAX_CELLS - dumpIdx_;
      if (n > 16) n = 16;
      b[0] = 2; b[1] = (uint8_t)dumpIdx_; b[2] = (uint8_t)n;
      for (unsigned i = 0; i < n; i++) wrf(b + 3 + 4 * i, m_[dumpIdx_ + i]);
      if (!send(NG_EVT_DUMP, b, 3 + 4 * n)) return;
      dumpIdx_ += n;
    } else if (dumpStage_ == 4) {
      if (dumpIdx_ == 0) {                               // de meta is groot (16 kB) maar meestal grotendeels leeg: alleen tot de laatste gebruikte byte
        unsigned e = NG_META_BYTES;
        while (e > 0 && meta_[e - 1] == 0) e--;
        dumpMetaEnd_ = (uint16_t)e;
      }
      if (dumpIdx_ >= dumpMetaEnd_) { dumpStage_ = 5; continue; }
      unsigned n = dumpMetaEnd_ - dumpIdx_;
      if (n > 64) n = 64;
      b[0] = 3; wr16(b + 1, dumpIdx_); memcpy(b + 3, meta_ + dumpIdx_, n);
      if (!send(NG_EVT_DUMP, b, 3 + n)) return;
      dumpIdx_ += n;
    } else {
      b[0] = 4;
      if (send(NG_EVT_DUMP, b, 1)) dumpStage_ = 0;
      return;
    }
  }
}

void NodeGraph::poll(uint32_t now) {
  if (!timeInit_) { timeInit_ = true; lastCells_ = lastStats_ = now; }
  if (pongReq_) { pongReq_ = false; cmdPing(); }
  if (learned_) {
    uint8_t b[4] = {learnedMsg_[0], learnedMsg_[1], learnedMsg_[2], learnedMsg_[3]};
    if (send(NG_EVT_LEARNED, b, learnedLen_)) learned_ = false;
  }
  if (saveReq_ && !patching_) {
    size_t n = serialize(blob_, sizeof blob_);
    bool ok = n && save_ && save_(blob_, n, save_user_);
    saveReq_ = false;
    if (ok) { uint8_t one = 1; send(NG_EVT_SAVED, &one, 1); }
    else sendError(NG_ERR_BAD_CMD, NG_CMD_SAVE);
  }
  stepDump();
  if (watch_ && (uint32_t)(now - lastCells_) >= cellsDivMs) {
    if (sendCells()) lastCells_ = now;
  }
  if ((uint32_t)(now - lastStats_) >= 1000) { lastStats_ = now; sendStats(); }
  if ((uint32_t)(now - lastAct_) >= 50) {                // audio- en MIDI-activiteit voor de meters in de editor (20 keer per seconde)
    uint8_t b[kAudioIn + kAudioOut + 6];
    for (int i = 0; i < kAudioIn; i++) { float v = inPk_[i] * 255.0f; b[i] = v >= 255.0f ? 255 : (uint8_t)v; }
    for (int i = 0; i < kAudioOut; i++) { float v = outPk_[i] * 255.0f; b[kAudioIn + i] = v >= 255.0f ? 255 : (uint8_t)v; }
    b[kAudioIn + kAudioOut] = midiInN_; b[kAudioIn + kAudioOut + 1] = midiOutN_;
    // het laatst ontvangen MIDI-bericht (de editor toont het) en een volgnummer, zodat hij ziet of er iets nieuws kwam
    b[kAudioIn + kAudioOut + 2] = lastIn_[0]; b[kAudioIn + kAudioOut + 3] = lastIn_[1]; b[kAudioIn + kAudioOut + 4] = lastIn_[2];
    b[kAudioIn + kAudioOut + 5] = lastSeq_;
    if (send(NG_EVT_ACTIVITY, b, sizeof b)) {
      lastAct_ = now;
      for (int i = 0; i < kAudioIn; i++) inPk_[i] = 0.0f;
      for (int i = 0; i < kAudioOut; i++) outPk_[i] = 0.0f;
      midiInN_ = midiOutN_ = 0;
    }
  }
}

// ---- permanent geheugen --------------------------------------------------------------
// Beeld: [0xB8][versie][ntypes][plen u16][watch][div u16][pad..16][programma][cellen x4][meta][crc8]
size_t NodeGraph::serialize(uint8_t* buf, size_t cap) const {
  const uint8_t a = active_;
  const size_t plen = plen_[a];
  const size_t total = 16 + plen + NG_MAX_CELLS * 4 + NG_META_BYTES + 1;
  if (cap < total) return 0;
  memset(buf, 0, 16);
  buf[0] = 0xB8; buf[1] = NG_PROTOCOL_VERSION; buf[2] = NG_NTYPES;
  wr16(buf + 3, (uint16_t)plen); buf[5] = watch_; wr16(buf + 6, cellsDivMs);
  uint8_t* q = buf + 16;
  memcpy(q, prog_[a], plen); q += plen;
  for (int i = 0; i < NG_MAX_CELLS; i++, q += 4) wrf(q, m_[i]);
  memcpy(q, meta_, NG_META_BYTES); q += NG_META_BYTES;
  *q = crc8(buf, total - 1);
  return total;
}

bool NodeGraph::deserialize(const uint8_t* buf, size_t len) {
  if (len < 16 + 1 || buf[0] != 0xB8 || buf[1] != NG_PROTOCOL_VERSION || buf[2] != NG_NTYPES) return false;
  size_t plen = rd16(buf + 3);
  if (plen > NG_MAX_PROG || buf[5] > NG_OUT_CELLS) return false;
  size_t total = 16 + plen + NG_MAX_CELLS * 4 + NG_META_BYTES + 1;
  if (len < total || crc8(buf, total - 1) != buf[total - 1]) return false;
  uint16_t at; uint8_t code;
  if (!validate(buf + 16, plen, &at, &code)) return false;
  uint16_t div = rd16(buf + 6);
  uint8_t other = active_ ^ 1;
  memcpy(prog_[other], buf + 16, plen);
  plen_[other] = (uint16_t)plen;
  buildBufTable(other);
  if (!dspPrepare(other, false, &at)) return false;     // past niet (bijv. kleinere pool dan toen het bewaard werd): leeg starten
  dspStartNew(other);
  const uint8_t* q = buf + 16 + plen;
  for (int i = 0; i < NG_MAX_CELLS; i++, q += 4) m_[i] = rdf(q);
  memcpy(meta_, q, NG_META_BYTES);
  watch_ = buf[5]; sweep_ = 0; patching_ = false;
  if (div) cellsDivMs = div;
  active_ = other;
  return true;
}

// ---- MIDI -------------------------------------------------------------------------------
void NodeGraph::pushMidiOut(uint8_t a, uint8_t b, uint8_t c) {
  uint8_t w = mo_w_, nw = (uint8_t)((w + 1) & 63);
  if (nw == mo_r_) return;                                // vol: verlies liever een bericht dan de audio te blokkeren
  mo_[w][0] = a; mo_[w][1] = b; mo_[w][2] = c;
  mo_w_ = nw;
  if (midiOutN_ < 255) midiOutN_ = (uint8_t)(midiOutN_ + 1);
}

bool NodeGraph::midiOut(uint8_t msg[3]) {
  uint8_t r = mo_r_;
  if (r == mo_w_) return false;
  msg[0] = mo_[r][0]; msg[1] = mo_[r][1]; msg[2] = mo_[r][2];
  mo_r_ = (uint8_t)((r + 1) & 63);
  return true;
}

void NodeGraph::midiIn(uint8_t status, uint8_t d1, uint8_t d2) { midiMsg(status, d1 & 127, d2 & 127); }

void NodeGraph::midiIn(const uint8_t* bytes, size_t len) {
  for (size_t i = 0; i < len; i++) {
    uint8_t b = bytes[i];
    if (b >= 0xF8) continue;                              // realtime: negeren, mag midden in een bericht zitten
    if (b >= 0xF0) { msysex_ = (b == 0xF0); mstatus_ = 0; mcount_ = 0; continue; }
    if (b & 0x80) { mstatus_ = b; mcount_ = 0; msysex_ = false; continue; }
    if (msysex_ || !mstatus_) continue;
    mdata_[mcount_++] = b;
    uint8_t need = ((mstatus_ & 0xF0) == 0xC0 || (mstatus_ & 0xF0) == 0xD0) ? 1 : 2;
    if (mcount_ >= need) { midiMsg(mstatus_, mdata_[0], need == 2 ? mdata_[1] : 0); mcount_ = 0; }   // running status: mstatus_ blijft
  }
}

void NodeGraph::midiMsg(uint8_t status, uint8_t d1, uint8_t d2) {
  if (status < 0x80 || status >= 0xF0) return;            // alleen kanaalberichten
  uint8_t kind = status & 0xF0, ch = status & 15;
  if (midiInN_ < 255) midiInN_ = (uint8_t)(midiInN_ + 1);
  lastIn_[0] = status; lastIn_[1] = d1; lastIn_[2] = d2;
  lastSeq_ = (uint8_t)(lastSeq_ + 1);
  {                                                        // ruw, zoals ontvangen, voor midi.in; vol: dit bericht valt weg
    uint8_t w = mi_w_, nw = (uint8_t)((w + 1) & 63);
    if (nw != mi_r_) {
      mi_[w][0] = status; mi_[w][1] = d1; mi_[w][2] = d2;
      mi_w_ = nw;
    }
  }
  Chan& c = chan_[ch];
  if (kind == 0x90 && d2 == 0) kind = 0x80;
  if (learn_ && !learnNrpn_ && !learned_ && (kind == 0xB0 || kind == 0x90 || kind == 0xE0)) {
    learnedMsg_[0] = kind == 0xB0 ? 0 : (kind == 0x90 ? 1 : 2);
    learnedMsg_[1] = ch;
    learnedMsg_[2] = kind == 0xE0 ? 0 : d1;
    learnedLen_ = 3;
    learn_ = false;
    learned_ = true;
  }
  if (kind == 0xB0) {
    c.cc[d1] = d2;
    nrpnCC(ch, d1, d2);
  } else if (kind == 0xE0) {
    c.bend = (int16_t)(((d2 << 7) | d1) - 8192);
  } else if (kind == 0x90 || kind == 0x80) {
    uint8_t k = 0;
    for (uint8_t i = 0; i < c.depth; i++) if (c.stack[i] != d1) c.stack[k++] = c.stack[i];   // deze noot eruit
    c.depth = k;
    if (kind == 0x90) {
      if (c.depth == 16) { for (uint8_t i = 1; i < 16; i++) c.stack[i - 1] = c.stack[i]; c.depth = 15; }
      c.stack[c.depth++] = d1;
      c.note = d1; c.vel = d2;
    } else if (c.depth) {
      c.note = c.stack[c.depth - 1];                      // terug naar de vorige ingedrukte noot
    }
  }
}

// ---- NRPN -------------------------------------------------------------------------------
// Slot van een NRPN-sleutel (zie nrpnKey), of -1. insert: maak hem aan als hij er nog niet is (alleen de hoofdlus).
int NodeGraph::nrpnFind(uint32_t key, bool insert) {
  uint32_t h = (key * 2654435761u) >> 24;                  // 8 bits: kNrpnSlots = 256
  for (int i = 0; i < kNrpnSlots; i++) {
    int s = (int)((h + (uint32_t)i) & (kNrpnSlots - 1));
    uint32_t k = nrpn_[s].key;
    if (k == key) return s;
    if (k == 0) {
      if (!insert) return -1;
      nrpn_[s].val = 0;                                    // eerst de waarde, dan de sleutel: process() ziet nooit een half slot
      nrpn_[s].key = key;
      return s;
    }
  }
  return -1;                                               // vol
}

// CC 99/98 kiezen een NRPN, CC 101/100 een RPN (dan hoort CC 6/38 niet bij ons). CC 6 zet de MSB en wist de LSB
// (zoals de MIDI-spec voorschrijft), CC 38 zet de LSB. De parameter komt uit c.cc[99] en c.cc[98], die midiMsg al bijhoudt.
void NodeGraph::nrpnCC(uint8_t ch, uint8_t d1, uint8_t d2) {
  Chan& c = chan_[ch];
  switch (d1) {
    case 99: case 98: c.nrpnOn = true; break;
    case 101: case 100: c.nrpnOn = false; break;
    case 6: case 38: {
      if (!c.nrpnOn) break;
      if (learn_ && learnNrpn_ && !learned_) {           // NRPN-learn: de eerste waarde voor een gekozen NRPN
        learnedMsg_[0] = 3; learnedMsg_[1] = ch; learnedMsg_[2] = c.cc[99]; learnedMsg_[3] = c.cc[98];
        learnedLen_ = 4;
        learn_ = false;
        learned_ = true;
      }
      int s = nrpnFind(nrpnKey(ch, (c.cc[99] << 7) | c.cc[98]), true);
      if (s < 0) break;
      uint16_t v = nrpn_[s].val;
      nrpn_[s].val = d1 == 6 ? (uint16_t)(d2 << 7) : (uint16_t)((v & 0x3F80) | d2);
      break;
    }
    default: break;
  }
}

// ---- de graph, per sample -----------------------------------------------------------------------
void NodeGraph::trackPeaks(const float* const* in, float* const* out, size_t n) {
  for (int ch = 0; ch < kAudioIn; ch++) {
    if (!in || !in[ch]) continue;
    float pk = inPk_[ch];
    for (size_t i = 0; i < n; i++) { float a = fabsf(in[ch][i]); if (a > pk) pk = a; }
    inPk_[ch] = pk;
  }
  for (int ch = 0; ch < kAudioOut; ch++) {
    if (!out || !out[ch]) continue;
    float pk = outPk_[ch];
    for (size_t i = 0; i < n; i++) { float a = fabsf(out[ch][i]); if (a > pk) pk = a; }
    outPk_[ch] = pk;
  }
}

void NodeGraph::process(const float* const* in, float* const* out, size_t n) {
  const uint8_t a = active_;
  const uint8_t* prog = prog_[a];
  const uint16_t plen = plen_[a];
  for (int ch = 0; ch < kAudioOut; ch++) if (out && out[ch]) memset(out[ch], 0, n * sizeof(float));
  blk_ = (uint32_t)n;
  curBuf_ = bufs_[a];
  curDsp_ = dsp_[a];
  if (!plen) { mi_r_ = mi_w_; trackPeaks(in, nullptr, n); ticks_ = (ticks_ + (uint32_t)n) & 0xFFFFFFu; return; }
  for (size_t s = 0; s < n; s++) {
    uint8_t r = mi_r_;                                   // ruwe MIDI: hooguit een bericht per sample, zo ziet midi.in ze allemaal
    if (r != mi_w_) {
      rawSt_ = mi_[r][0]; rawD1_ = mi_[r][1]; rawD2_ = mi_[r][2]; rawNew_ = 1.0f;
      mi_r_ = (uint8_t)((r + 1) & 63);
    } else {
      rawNew_ = 0.0f;
    }
    runSample(prog, plen, in, out, s);
  }
  trackPeaks(in, out, n);
  ticks_ = (ticks_ + (uint32_t)n) & 0xFFFFFFu;
}

void NodeGraph::runSample(const uint8_t* prog, uint16_t plen, const float* const* in, float* const* out, size_t s) {
  float* const m = m_;
  uint16_t pc = 0;
  while (pc < plen) {
    const uint8_t* p = prog + pc;
    const uint8_t op = p[0];
    const uint8_t il = NG_ILEN[op];
    const uint8_t nst = NG_NSTATE[op];
    const uint8_t ib = nst ? 3 : 2;
#define IN(k) m[p[ib + (k)]]
#define ST(k) m[p[2] + (k)]
    float v = 0.0f;
    switch (op) {
      case NG_ADD: v = IN(0) + IN(1); break;
      case NG_SUB: v = IN(0) - IN(1); break;
      case NG_MUL: v = IN(0) * IN(1); break;
      case NG_DIV: { float b = IN(1); v = b == 0.0f ? 0.0f : IN(0) / b; break; }
      case NG_MOD: { float b = IN(1); v = b == 0.0f ? 0.0f : fmodf(IN(0), b); break; }
      case NG_NEG: v = -IN(0); break;
      case NG_ABS: v = fabsf(IN(0)); break;
      case NG_EQ:  v = b2f(IN(0) == IN(1)); break;
      case NG_NE:  v = b2f(IN(0) != IN(1)); break;
      case NG_LT:  v = b2f(IN(0) < IN(1)); break;
      case NG_GT:  v = b2f(IN(0) > IN(1)); break;
      case NG_LE:  v = b2f(IN(0) <= IN(1)); break;
      case NG_GE:  v = b2f(IN(0) >= IN(1)); break;
      case NG_LAND: v = b2f(IN(0) != 0.0f && IN(1) != 0.0f); break;
      case NG_LOR:  v = b2f(IN(0) != 0.0f || IN(1) != 0.0f); break;
      case NG_LNOT: v = b2f(IN(0) == 0.0f); break;
      case NG_BAND: v = (float)(toInt(IN(0)) & toInt(IN(1))); break;
      case NG_BOR:  v = (float)(toInt(IN(0)) | toInt(IN(1))); break;
      case NG_BXOR: v = (float)(toInt(IN(0)) ^ toInt(IN(1))); break;
      case NG_BNOT: v = (float)(~toInt(IN(0))); break;
      case NG_SHL: { int32_t k = toInt(IN(1)); k = k < 0 ? 0 : (k > 15 ? 15 : k); v = (float)((int64_t)toInt(IN(0)) * ((int64_t)1 << k)); break; }
      case NG_SHR: { int32_t k = toInt(IN(1)); k = k < 0 ? 0 : (k > 15 ? 15 : k); v = (float)(toInt(IN(0)) >> k); break; }
      case NG_SEL: v = IN(0) != 0.0f ? IN(1) : IN(2); break;
      case NG_MIN: { float x = IN(0), y = IN(1); v = x < y ? x : y; break; }
      case NG_MAX: { float x = IN(0), y = IN(1); v = x > y ? x : y; break; }
      case NG_CLIP: { float x = IN(0), lo = IN(1), hi = IN(2); if (x < lo) x = lo; if (x > hi) x = hi; v = x; break; }
      case NG_WRAP: {
        float x = IN(0), lo = IN(1), r = IN(2) - lo;
        if (r <= 0.0f) { v = lo; break; }
        float t = fmodf(x - lo, r);
        if (t < 0.0f) t += r;
        v = lo + t;
        break;
      }
      case NG_FOLD: {
        float x = IN(0), lo = IN(1), r = IN(2) - lo;
        if (r <= 0.0f) { v = lo; break; }
        float t = fmodf(x - lo, 2.0f * r);
        if (t < 0.0f) t += 2.0f * r;
        if (t > r) t = 2.0f * r - t;
        v = lo + t;
        break;
      }
      case NG_MAP: {
        float x = IN(0), inlo = IN(1), din = IN(2) - inlo, outlo = IN(3);
        v = din == 0.0f ? outlo : outlo + (x - inlo) * (IN(4) - outlo) / din;
        break;
      }
      case NG_SLIDE: {
        float x = IN(0), y = ST(0);
        float sl = x > y ? IN(1) : IN(2);
        if (sl <= 1.0f || x == y) y = x; else y += (x - y) / sl;
        ST(0) = y;
        v = y;
        break;
      }
      case NG_Z: v = IN(0); break;
      case NG_NUM: v = IN(0); break;
      case NG_SLIDER: v = m[p[1]]; break;
      case NG_DELTA: { float x = IN(0); v = x - ST(0); ST(0) = x; break; }
      case NG_CHANGE: { float x = IN(0), o = ST(0); v = x > o ? 1.0f : (x < o ? -1.0f : 0.0f); ST(0) = x; break; }
      case NG_COUNTER: {
        // teller: geeft de huidige stand en telt er daarna inc bij op; buiten min..max (max exclusief) loopt hij om
        float c = ST(0), lo = IN(1), hi = IN(2), r = hi - lo;
        if (r <= 0.0f) c = lo;
        else if (c < lo || c >= hi) { float t = fmodf(c - lo, r); if (t < 0.0f) t += r; c = lo + t; }
        ST(0) = c + IN(0);
        v = c;
        break;
      }
      case NG_SAH: { if (IN(0) != 0.0f) ST(0) = IN(1); v = ST(0); break; }
      case NG_POSDELTA: case NG_NEGDELTA: {
        float x = IN(0), d = x - ST(0), r = IN(2) - IN(1);
        ST(0) = x;
        if (r > 0.0f) { if (op == NG_POSDELTA ? d < 0.0f : d > 0.0f) d += (op == NG_POSDELTA ? r : -r); }
        v = d;
        break;
      }
      case NG_NOISE: {
        // 24-bit LCG in de toestandscel (exact in een float); de optelling hangt van de plek in het programma af, zodat twee noise-nodes verschillen
        uint32_t x = (uint32_t)ST(0);
        x = (x * 0x43FD43FDu + 0xC39EC3u + 2u * pc) & 0xFFFFFFu;
        ST(0) = (float)x;
        v = (float)x * (1.0f / 8388608.0f) - 1.0f;
        break;
      }
      case NG_BUFFER: v = (float)curBuf_[p[ib]].size; break;
      case NG_WRITE: case NG_READ: {
        const uint8_t* q = p + ib + NG_NIN[op];            // [id][modus]
        const BufDef& b = curBuf_[q[0]];
        int64_t i = (int64_t)floorf(IN(0));
        bool inside = b.size != 0;
        if (inside) {
          const int64_t n = b.size;
          if (i < 0 || i >= n) {
            switch (q[1]) {
              case 0: i = i < 0 ? 0 : n - 1; break;
              case 1: i %= n; if (i < 0) i += n; break;
              case 2: {
                if (n == 1) { i = 0; break; }
                int64_t per = 2 * (n - 1);
                i %= per; if (i < 0) i += per;
                if (i > n - 1) i = per - i;
                break;
              }
              default: inside = false; break;
            }
          }
        }
        if (op == NG_READ) v = inside ? pool_[b.off + i] : 0.0f;
        else { if (inside) pool_[b.off + i] = IN(1); v = (float)b.size; }
        break;
      }
      case NG_SAMPLERATE: v = sr_; break;
      case NG_BLOCKSIZE: v = (float)blk_; break;
      case NG_TICKS: v = (float)((ticks_ + (uint32_t)s) & 0xFFFFFFu); break;
      case NG_S2MS: v = IN(0) * (1000.0f * invSr_); break;
      case NG_MS2S: v = IN(0) * (sr_ * 0.001f); break;
      case NG_MS2HZ: case NG_HZ2MS: { float x = IN(0); v = x == 0.0f ? 0.0f : 1000.0f / x; break; }
      case NG_S2HZ: case NG_HZ2S: { float x = IN(0); v = x == 0.0f ? 0.0f : sr_ / x; break; }
      case NG_ACC: {
        float c = ST(0) + IN(0), lo = IN(1), hi = IN(2);
        if (c < lo) c = lo;
        if (c > hi) c = hi;
        ST(0) = c;
        v = c;
        break;
      }
      case NG_LATCH: {
        bool cur = IN(1) > 0.0f;
        if (cur && ST(1) == 0.0f) ST(0) = IN(0);
        ST(1) = cur ? 1.0f : 0.0f;
        v = ST(0);
        break;
      }
      case NG_PHASOR: case NG_LFO: {
        // fase in cel 0, Kahan-correctie in cel 1: zonder correctie loopt een trage oscillator uit de maat
        float y = IN(0) * invSr_ - ST(1);
        float ph = ST(0), t = ph + y;
        ST(1) = (t - ph) - y;
        if (t >= 1.0f || t < 0.0f) t -= floorf(t);
        ST(0) = t;
        v = (op == NG_PHASOR) ? t : (t < 0.5f ? t * 2.0f : (1.0f - t) * 2.0f);
        break;
      }
      case NG_SIN: { float x = IN(0); x -= floorf(x); v = sinf(6.28318530718f * x); break; }
      case NG_MTOF: v = 440.0f * exp2f((IN(0) - 69.0f) * (1.0f / 12.0f)); break;
      case NG_ADC: { const float* src = in ? in[p[ib]] : nullptr; v = src ? src[s] : 0.0f; break; }
      case NG_DAC: { v = IN(0); float* dst = out ? out[p[ib + 1]] : nullptr; if (dst) dst[s] = v; break; }
      case NG_MIDI_CC: v = chan_[chanOf(IN(0))].cc[ccOf(IN(1))] * (1.0f / 127.0f); break;
      case NG_MIDI_PITCH: v = (float)chan_[chanOf(IN(0))].note; break;
      case NG_MIDI_VEL: v = chan_[chanOf(IN(0))].vel * (1.0f / 127.0f); break;
      case NG_MIDI_GATE: v = b2f(chan_[chanOf(IN(0))].depth > 0); break;
      case NG_MIDI_BEND: v = chan_[chanOf(IN(0))].bend * (1.0f / 8192.0f); break;
      case NG_MIDI_IN:                                     // vier uitgangscellen: status, d1, d2, nieuw (validate controleert dst + 4)
        m[p[1] + 1] = rawD1_; m[p[1] + 2] = rawD2_; m[p[1] + 3] = rawNew_;
        v = rawSt_;
        break;
      case NG_MIDI_CCOUT: {
        v = IN(0);
        float x = v * 127.0f + 0.5f;
        int val = x < 0.0f ? 0 : (x > 127.0f ? 127 : (int)x);
        if (ST(0) != (float)(val + 1)) {                  // alleen bij verandering (de cel onthoudt de laatst verstuurde waarde + 1)
          ST(0) = (float)(val + 1);
          pushMidiOut((uint8_t)(0xB0 | chanOf(IN(1))), (uint8_t)ccOf(IN(2)), (uint8_t)val);
        }
        break;
      }
      case NG_MIDI_NRPN: {
        int sl = nrpnFind(nrpnKey(chanOf(IN(0)), nrpnOf(IN(1))), false);
        uint16_t val = sl < 0 ? 0 : nrpn_[sl].val;
        v = IN(2) <= 7.5f ? (float)(val >> 7) * (1.0f / 127.0f) : (float)val * (1.0f / 16383.0f);
        break;
      }
      case NG_MIDI_NRPNOUT: {
        // vier CC's (99, 98, 6, 38; bij 7 bit zonder 38) en alleen als ze er allemaal in passen, met 16 plekken over
        // voor ccout/noteout; anders volgende sample opnieuw (de cel onthoudt de laatst verstuurde waarde + 1)
        v = IN(0);
        const bool lo = IN(3) <= 7.5f;
        const int full = lo ? 127 : 16383;
        float x = v * (float)full + 0.5f;
        int val = x < 0.0f ? 0 : (x > (float)full ? full : (int)x);
        if (ST(0) != (float)(val + 1) && midiOutFree() >= (lo ? 3 : 4) + 16) {
          const uint8_t st = (uint8_t)(0xB0 | chanOf(IN(1)));
          const int num = nrpnOf(IN(2));
          pushMidiOut(st, 99, (uint8_t)(num >> 7));
          pushMidiOut(st, 98, (uint8_t)(num & 127));
          if (lo) {
            pushMidiOut(st, 6, (uint8_t)val);
          } else {
            pushMidiOut(st, 6, (uint8_t)(val >> 7));
            pushMidiOut(st, 38, (uint8_t)(val & 127));
          }
          ST(0) = (float)(val + 1);
        }
        break;
      }
      case NG_MIDI_NOTEOUT: {
        v = IN(1);
        bool gate = v > 0.0f;
        int note = ccOf(IN(0)), snd = (int)ST(0);          // ST(0): klinkende noot + 1 (0 = geen); ST(1): kanaal van die noot
        if (snd && (!gate || note != snd - 1)) { pushMidiOut((uint8_t)(0x80 | (int)ST(1)), (uint8_t)(snd - 1), 0); ST(0) = 0; snd = 0; }
        if (gate && !snd) {
          float x = IN(3) * 127.0f + 0.5f;
          int vel = x < 1.0f ? 1 : (x > 127.0f ? 127 : (int)x);
          int ch = chanOf(IN(2));
          pushMidiOut((uint8_t)(0x90 | ch), (uint8_t)note, (uint8_t)vel);
          ST(0) = (float)(note + 1); ST(1) = (float)ch;
        }
        break;
      }
      default:
#ifdef NG_DAISYSP
        if (isDsp(op)) {                                   // [op][dst][ingangen...][instantie]: uitgangen in dst, dst+1, ...
          float x[NG_DSP_MAXIN];
          const uint8_t nin = NG_NIN[op];
          for (uint8_t k = 0; k < nin; k++) x[k] = IN(k);
          const DspInst& d = curDsp_[p[ib + nin]];
          dsp::process(op, dspMem_[d.pool] + d.off, x, &m[p[1]]);
          v = m[p[1]];
        }
#endif
        break;
    }
    m[p[1]] = v;
#undef IN
#undef ST
    pc += il;
  }
}

}  // namespace ng
