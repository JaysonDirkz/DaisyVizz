#include "ngcore.h"

// ---- hulpfuncties ---------------------------------------------------------
static inline uint8_t crc8_step(uint8_t crc, uint8_t b) {
  return pgm_read_byte(&NG_CRC8[(uint8_t)(crc ^ b)]);
}

static uint8_t crc8(const uint8_t* d, uint8_t n) {
  uint8_t crc = 0;
  while (n--) crc = crc8_step(crc, *d++);
  return crc;
}

static uint8_t cobs_encode(const uint8_t* in, uint8_t n, uint8_t* out) {
  uint8_t r = 0, w = 1, code_idx = 0, code = 1;
  while (r < n) {
    if (in[r] == 0) {
      out[code_idx] = code; code = 1; code_idx = w++; r++;
    } else {
      out[w++] = in[r++]; code++;
      if (code == 0xFF) { out[code_idx] = code; code = 1; code_idx = w++; }
    }
  }
  out[code_idx] = code;
  return w;
}

// Decodeert in-place (schrijfindex blijft altijd achter bij leesindex). Geeft 0 bij fout.
static uint8_t cobs_decode(uint8_t* buf, uint8_t n) {
  uint8_t r = 0, w = 0;
  while (r < n) {
    uint8_t code = buf[r++];
    if (code == 0) return 0;
    uint8_t k = code - 1;
    if ((uint16_t)r + k > n) return 0;
    while (k--) buf[w++] = buf[r++];
    if (code != 0xFF && r < n) buf[w++] = 0;
  }
  return w;
}

static const int32_t ONE = 1L << NG_SHIFT;

// cel (int16, NG_CELL_FRAC bits achter de komma) <-> rekenwaarde (Q16.16); terug naar de cel met afronden en verzadigen
static inline int32_t rd16(int16_t r) { return (int32_t)r * (1L << NG_CS); }
static inline int16_t pk16(int32_t v) {
  int32_t r = (v >> NG_CS) + ((v >> (NG_CS - 1)) & 1);
  return r > 32767 ? (int16_t)32767 : (r < -32768 ? (int16_t)-32768 : (int16_t)r);
}

static inline int32_t sat(int64_t v) {
  return v > 2147483647LL ? 2147483647L : (v < -2147483648LL ? (int32_t)(-2147483647L - 1) : (int32_t)v);
}
// ---- 32-bit rekenhulpen: 64-bit vermenigvuldigen en delen kosten op een AVR honderden microseconden ----
static const int32_t I32_MAX = 2147483647L, I32_MIN = (int32_t)(-2147483647L - 1);

static inline int32_t sadd(int32_t a, int32_t b) {
  int32_t r;
  if (__builtin_add_overflow(a, b, &r)) return a < 0 ? I32_MIN : I32_MAX;
  return r;
}
static inline int32_t ssub(int32_t a, int32_t b) {
  int32_t r;
  if (__builtin_sub_overflow(a, b, &r)) return a < 0 ? I32_MIN : I32_MAX;
  return r;
}
static inline int32_t sneg(int32_t a) { return a == I32_MIN ? I32_MAX : -a; }

// floor(n * 65536 / d), d > 0; ovf = true als het niet in 32 bit past. Alleen 32-bit delingen.
static uint32_t divq16(uint32_t n, uint32_t d, bool* ovf) {
  *ovf = false;
  if (n < 65536UL) return (n << 16) / d;
  uint32_t qh = n / d, r = n % d;
  if (qh >= 65536UL) { *ovf = true; return 0xFFFFFFFFUL; }
  uint32_t q = qh;
  for (uint8_t i = 0; i < 16; i++) {
    bool carry = (r >> 31) != 0;
    r <<= 1; q <<= 1;
    if (carry || r >= d) { r -= d; q |= 1; }
  }
  return q;
}

static inline uint32_t mag(int32_t a) { return a < 0 ? 0u - (uint32_t)a : (uint32_t)a; }

// verzadigend (a * b) >> 16 (naar beneden afgerond) uit 16x16-bit producten: gelijk aan sat((int64)a * b >> 16)
static int32_t mulq16(int32_t a, int32_t b) {
  bool neg = (a < 0) != (b < 0);
  uint32_t ua = mag(a), ub = mag(b);
  uint16_t ah = (uint16_t)(ua >> 16), al = (uint16_t)ua, bh = (uint16_t)(ub >> 16), bl = (uint16_t)ub;
  uint32_t hh = (uint32_t)ah * bh;
  int32_t over = neg ? I32_MIN : I32_MAX;
  if (hh >= 32768UL) return over;
  uint32_t mid = (uint32_t)ah * bl + (uint32_t)al * bh;
  uint32_t lo = (uint32_t)al * bl;
  uint32_t q = hh << 16, t = q + mid;
  if (t < q) return over;
  q = t; t = q + (lo >> 16);
  if (t < q) return over;
  q = t;
  if (!neg) return q > 0x7FFFFFFFUL ? I32_MAX : (int32_t)q;
  if ((lo & 0xFFFF) != 0) { if (q == 0xFFFFFFFFUL) return I32_MIN; q++; }   // floor van een negatief getal
  return q >= 0x80000000UL ? I32_MIN : -(int32_t)q;
}

static inline int32_t clipv(int32_t x, int32_t lo, int32_t hi) {
  if (x < lo) x = lo;
  if (x > hi) x = hi;
  return x;
}
static inline int32_t b2f(bool b) { return b ? ONE : 0; }

// ---- NgCore ---------------------------------------------------------------
NgCore::NgCore(const NgHal* hal)
    : stats(), cells_div(20), tick_hz(NG_TICK_HZ), hal_(hal), plen_(0), patching_(false), patch_ticks_(0),
      watch_(0), sweep_pos_(0), save_req_(false), saving_(false), sv_pos_(0), sv_total_(0),
      sv_plen_(0), sv_watch_(0), sv_crc_(0), nv_wait_(0), dump_stage_(0), dump_idx_(0), rx_len_(0), rx_overflow_(false), cells_ctr_(0), stats_ctr_(0) {
  set_tick_hz(NG_TICK_HZ);
  for (uint8_t i = 0; i < NG_MAX_CELLS; i++) m_[i] = 0;
  for (uint8_t i = 0; i < NG_META_BYTES; i++) meta_[i] = 0;
}

bool NgCore::feed(uint8_t b) {
  if (b != 0) {
    if (rx_len_ < NG_RX_MAX) rx_[rx_len_++] = b; else rx_overflow_ = true;
    return false;
  }
  if (rx_overflow_) send_error(NG_ERR_BAD_LEN, 0);
  else if (rx_len_ > 0) handle_frame(rx_, rx_len_);
  bool had = rx_len_ > 0 || rx_overflow_;
  rx_len_ = 0;
  rx_overflow_ = false;
  return had;
}

void NgCore::handle_frame(uint8_t* data, uint8_t len) {
  uint8_t n = cobs_decode(data, len);
  if (n < 2) { send_error(NG_ERR_BAD_LEN, 0); return; }
  if (crc8(data, n - 1) != data[n - 1]) { send_error(NG_ERR_BAD_CRC, 0); return; }
  const uint8_t* p = data + 1;
  uint8_t plen = n - 2;
  switch (data[0]) {
    case NG_CMD_MEM_WRITE:   cmd_mem_write(p, plen); break;
    case NG_CMD_PROG_WRITE:  cmd_prog_write(p, plen); break;
    case NG_CMD_PROG_COMMIT: cmd_prog_commit(p, plen); break;
    case NG_CMD_RESET:       cmd_reset(); break;
    case NG_CMD_PING:        cmd_ping(); break;
    case NG_CMD_SAVE:        cmd_save(); break;
    case NG_CMD_META_WRITE:  cmd_meta_write(p, plen); break;
    case NG_CMD_SETTINGS:    cmd_settings(p, plen); break;
    case NG_CMD_DUMP:        dump_stage_ = 1; dump_idx_ = 0; break;
    default: send_error(NG_ERR_BAD_CMD, data[0]);
  }
}

// Tick-snelheid en CELLS-snelheid. ph_mul_ = 2^32 / hz (afgerond) met alleen 32-bit rekenen.
void NgCore::set_tick_hz(uint16_t hz) {
  if (hz < NG_TICK_HZ_MIN) hz = NG_TICK_HZ_MIN;
  if (hz > NG_TICK_HZ_MAX) hz = NG_TICK_HZ_MAX;
  tick_hz = hz;
  uint32_t q = 0xFFFFFFFFUL / hz, r = 0xFFFFFFFFUL % hz + 1;     // 2^32 = (2^32 - 1) + 1
  if (r >= hz) { q++; r -= hz; }
  if (2 * r >= hz) q++;                                           // naar het dichtstbijzijnde getal afronden
  ph_mul_ = q;
  nv_gap_ = (uint8_t)(((uint32_t)hz * 4 + 999) / 1000 + 1);       // ticks tussen twee echte EEPROM-schrijfacties (3,4 ms per byte)
}

void NgCore::cmd_settings(const uint8_t* p, uint8_t len) {
  if (len != 4) { send_error(NG_ERR_BAD_LEN, 0); return; }
  uint16_t hz = (uint16_t)(p[0] | (p[1] << 8)), div = (uint16_t)(p[2] | (p[3] << 8));
  if (hz < NG_TICK_HZ_MIN || hz > NG_TICK_HZ_MAX || div == 0) { send_error(NG_ERR_BAD_VALUE, 0); return; }
  set_tick_hz(hz);
  cells_div = div;
}

void NgCore::cmd_ping() {
  uint8_t b[10 + (NG_NTYPES + 7) / 8];
  b[0] = NG_PROTOCOL_VERSION; b[1] = NG_MAX_CELLS; b[2] = NG_OUT_CELLS; b[3] = NG_MAX_PROG; b[4] = NG_NTYPES;
  for (uint8_t i = 0; i < (NG_NTYPES + 7) / 8; i++) b[5 + i] = 0xFF;   // alle types ondersteund
  if (NG_NTYPES % 8) b[4 + (NG_NTYPES + 7) / 8] = (uint8_t)((1u << (NG_NTYPES % 8)) - 1);
  b[5 + (NG_NTYPES + 7) / 8] = plen_;
  b[6 + (NG_NTYPES + 7) / 8] = (uint8_t)tick_hz;
  b[7 + (NG_NTYPES + 7) / 8] = (uint8_t)(tick_hz >> 8);
  b[8 + (NG_NTYPES + 7) / 8] = (uint8_t)cells_div;
  b[9 + (NG_NTYPES + 7) / 8] = (uint8_t)(cells_div >> 8);
  send(NG_EVT_PONG, b, sizeof b);
}

void NgCore::cmd_mem_write(const uint8_t* p, uint8_t len) {
  if (len < 2) { send_error(NG_ERR_BAD_LEN, 0); return; }
  uint8_t addr = p[0], n = p[1];
  if (n == 0 || len != 2 + 2 * n) { send_error(NG_ERR_BAD_LEN, 0); return; }
  if ((uint16_t)addr + n > NG_MAX_CELLS) { send_error(NG_ERR_BAD_ADDR, addr); return; }
  for (uint8_t i = 0; i < n; i++) {
    const uint8_t* q = p + 2 + 2 * i;
    m_[addr + i] = (int16_t)((uint16_t)q[0] | ((uint16_t)q[1] << 8));
  }
}

void NgCore::cmd_prog_write(const uint8_t* p, uint8_t len) {
  if (len < 2) { send_error(NG_ERR_BAD_LEN, 0); return; }
  uint8_t off = p[0], n = len - 1;
  if ((uint16_t)off + n > NG_MAX_PROG) { send_error(NG_ERR_TOO_BIG, off); return; }
  if (!patching_) {                    // een enkele programmabuffer (spaart RAM): tijdens het bijwerken staat de graph stil
    patching_ = true;
    patch_ticks_ = 0;
    if (saving_) { saving_ = false; save_req_ = true; }   // de opslag begint opnieuw na de wisseling
  }
  uint8_t* dst = prog_ + off;
  for (uint8_t i = 0; i < n; i++) dst[i] = p[1 + i];
}

bool NgCore::validate(const uint8_t* p, uint8_t len, uint8_t* bad_at, uint8_t* code) const {
  uint8_t pc = 0;
  while (pc < len) {
    *bad_at = pc;
    uint8_t op = p[pc];
    if (op >= NG_NTYPES) { *code = NG_ERR_BAD_OP; return false; }
    uint8_t il = pgm_read_byte(&NG_ILEN[op]);
    if (il == 0 || (uint16_t)pc + il > len) { *code = NG_ERR_BAD_OP; return false; }
    if (p[pc + 1] >= NG_OUT_CELLS) { *code = NG_ERR_BAD_ADDR; return false; }
    uint8_t nst = pgm_read_byte(&NG_NSTATE[op]);
    uint8_t ib = 2;
    if (nst) {
      if ((uint16_t)p[pc + 2] + nst > NG_MAX_CELLS) { *code = NG_ERR_BAD_ADDR; return false; }
      ib = 3;
    }
    uint8_t nin = pgm_read_byte(&NG_NIN[op]);
    for (uint8_t k = 0; k < nin; k++)
      if (p[pc + ib + k] >= NG_MAX_CELLS) { *code = NG_ERR_BAD_ADDR; return false; }
    uint8_t lim = pgm_read_byte(&NG_IMMLIM[op]);
    if (lim && p[pc + ib + nin] >= lim) { *code = NG_ERR_BAD_IMM; return false; }
    pc += il;
  }
  return true;
}

void NgCore::cmd_prog_commit(const uint8_t* p, uint8_t len) {
  if (len != 2) { send_error(NG_ERR_BAD_LEN, 0); return; }
  uint8_t n = p[0], watch = p[1];
#if NG_MAX_PROG < 255
  if (n > NG_MAX_PROG) { send_error(NG_ERR_TOO_BIG, n); return; }
#endif
  if (watch > NG_OUT_CELLS) { send_error(NG_ERR_BAD_ADDR, watch); return; }
  uint8_t at = 0, code = 0;
  if (!validate(prog_, n, &at, &code)) {
    send_error(code, at);
    if (patching_) { patching_ = false; plen_ = 0; watch_ = 0; sweep_pos_ = 0; }   // de buffer is al overschreven: er is niets meer om te draaien
    return;
  }
  patching_ = false;
  plen_ = n;
  watch_ = watch;
  if (sweep_pos_ >= watch_) sweep_pos_ = 0;
  if (saving_) { saving_ = false; save_req_ = true; }     // het programma is veranderd tijdens het opslaan: opnieuw beginnen
  send(NG_EVT_COMMITTED, &n, 1);
}

void NgCore::cmd_reset() {
  for (uint8_t i = 0; i < NG_MAX_CELLS; i++) m_[i] = 0;
  plen_ = 0; patching_ = false; watch_ = 0; sweep_pos_ = 0;
  saving_ = save_req_ = false;
}

// ---- graph-interpreter -----------------------------------------------------
void NgCore::run_graph() {
  const uint8_t* const prog = prog_;
  uint8_t pc = 0;
  while (pc < plen_) {
    const uint8_t* p = prog + pc;
    const uint8_t op = p[0];
    const uint8_t nst = pgm_read_byte(&NG_NSTATE[op]);
    const uint8_t ib = nst ? 3 : 2;
    const uint8_t il = pgm_read_byte(&NG_ILEN[op]);
    int32_t outv = 0;
#define IN(k) rd16(m_[p[ib + (k)]])
#define STR(k) rd16(m_[p[2] + (k)])                    // toestand als waarde
#define STW(k, v) (m_[p[2] + (k)] = pk16(v))
#define STRAW(k) (m_[p[2] + (k)])                      // toestand als ruwe int16 (vlaggen, fase)
    switch (op) {
      case NG_AIN: { int16_t v = hal_->ain(p[2]); outv = ((int32_t)v << 6) + (v >> 4) + ((v + 1) >> 10); break; }   // 0..1023 -> 0..1.0 exact
      case NG_DIN: outv = b2f(hal_->din(p[2])); break;
      case NG_DOUT: {
        int32_t v = IN(0);
        hal_->dout(p[3], v != 0);
        outv = v;
        break;
      }
      case NG_AOUT: {
        int32_t v = IN(0);
        int32_t cl = clipv(v, 0, ONE);
        hal_->aout(p[3], (uint16_t)(((uint32_t)cl * 4095UL) >> NG_SHIFT));    // 12-bit DAC
        outv = v;
        break;
      }
      case NG_ADD: { int32_t a = IN(0), b = IN(1); outv = sadd(a, b); break; }
      case NG_SUB: { int32_t a = IN(0), b = IN(1); outv = ssub(a, b); break; }
      case NG_MUL: { int32_t a = IN(0), b = IN(1); outv = mulq16(a, b); break; }
      case NG_DIV: {
        int32_t a = IN(0), b = IN(1);
        if (b == 0) { outv = 0; break; }
        bool ovf, neg = (a < 0) != (b < 0);
        uint32_t q = divq16(mag(a), mag(b), &ovf);
        if (neg) outv = (ovf || q >= 0x80000000UL) ? I32_MIN : -(int32_t)q;
        else outv = (ovf || q > 0x7FFFFFFFUL) ? I32_MAX : (int32_t)q;
        break;
      }
      case NG_MOD: { int32_t a = IN(0), b = IN(1); outv = (b == 0 || b == -1) ? 0 : a % b; break; }
      case NG_NEG: { int32_t a = IN(0); outv = sneg(a); break; }
      case NG_ABS: { int32_t a = IN(0); outv = a < 0 ? sneg(a) : a; break; }
      case NG_EQ:  { int32_t a = IN(0), b = IN(1); outv = b2f(a == b); break; }
      case NG_NE:  { int32_t a = IN(0), b = IN(1); outv = b2f(a != b); break; }
      case NG_LT:  { int32_t a = IN(0), b = IN(1); outv = b2f(a < b); break; }
      case NG_GT:  { int32_t a = IN(0), b = IN(1); outv = b2f(a > b); break; }
      case NG_LE:  { int32_t a = IN(0), b = IN(1); outv = b2f(a <= b); break; }
      case NG_GE:  { int32_t a = IN(0), b = IN(1); outv = b2f(a >= b); break; }
      case NG_LAND: { int32_t a = IN(0), b = IN(1); outv = b2f(a != 0 && b != 0); break; }
      case NG_LOR:  { int32_t a = IN(0), b = IN(1); outv = b2f(a != 0 || b != 0); break; }
      case NG_LNOT: { int32_t a = IN(0); outv = b2f(a == 0); break; }
      case NG_BAND: { int32_t a = IN(0), b = IN(1); outv = ((a >> NG_SHIFT) & (b >> NG_SHIFT)) * ONE; break; }
      case NG_BOR:  { int32_t a = IN(0), b = IN(1); outv = ((a >> NG_SHIFT) | (b >> NG_SHIFT)) * ONE; break; }
      case NG_BXOR: { int32_t a = IN(0), b = IN(1); outv = ((a >> NG_SHIFT) ^ (b >> NG_SHIFT)) * ONE; break; }
      case NG_BNOT: { int32_t a = IN(0); outv = (~(a >> NG_SHIFT)) * ONE; break; }
      case NG_SHL: {
        int32_t a = IN(0), b = IN(1);
        int32_t n = clipv(b >> NG_SHIFT, 0, 15);
        outv = sat((int64_t)(a >> NG_SHIFT) * (1L << n) * ONE);
        break;
      }
      case NG_SHR: {
        int32_t a = IN(0), b = IN(1);
        int32_t n = clipv(b >> NG_SHIFT, 0, 15);
        outv = ((a >> NG_SHIFT) >> n) * ONE;
        break;
      }
      case NG_SEL: { int32_t c = IN(0), a = IN(1), b = IN(2); outv = c != 0 ? a : b; break; }
      case NG_MIN: { int32_t a = IN(0), b = IN(1); outv = a < b ? a : b; break; }
      case NG_MAX: { int32_t a = IN(0), b = IN(1); outv = a > b ? a : b; break; }
      case NG_CLIP: { int32_t x = IN(0), lo = IN(1), hi = IN(2); outv = clipv(x, lo, hi); break; }
      case NG_WRAP: {
        int32_t x = IN(0), lo = IN(1), hi = IN(2);
        int64_t r = (int64_t)hi - lo;
        if (r <= 0) { outv = lo; break; }
        int64_t d = (int64_t)x - lo;
        if (d >= I32_MIN && d <= I32_MAX && r <= I32_MAX) {            // 32-bit rest: veel sneller dan 64-bit
          int32_t t = (int32_t)d % (int32_t)r;
          if (t < 0) t += (int32_t)r;
          outv = lo + t;
        } else {
          int64_t t = d % r;
          if (t < 0) t += r;
          outv = (int32_t)(lo + t);
        }
        break;
      }
      case NG_FOLD: {
        int32_t x = IN(0), lo = IN(1), hi = IN(2);
        int64_t r = (int64_t)hi - lo;
        if (r <= 0) { outv = lo; break; }
        int64_t d = (int64_t)x - lo;
        int64_t t;
        if (d >= I32_MIN && d <= I32_MAX && r <= 0x3FFFFFFFL) {
          int32_t m = 2 * (int32_t)r, t32 = (int32_t)d % m;
          if (t32 < 0) t32 += m;
          t = t32;
        } else {
          t = d % (2 * r);
          if (t < 0) t += 2 * r;
        }
        if (t > r) t = 2 * r - t;
        outv = (int32_t)(lo + t);
        break;
      }
      case NG_MAP: {
        int32_t x = IN(0), inlo = IN(1), inhi = IN(2), outlo = IN(3), outhi = IN(4);
        int32_t din = sat((int64_t)inhi - inlo);
        if (din == 0) { outv = outlo; break; }
        int32_t dx = sat((int64_t)x - inlo), dout = sat((int64_t)outhi - outlo);
        outv = sat((int64_t)outlo + ((int64_t)dx * dout) / din);
        break;
      }
      case NG_SLIDE: {
        int32_t x = IN(0), up = IN(1), down = IN(2);
        int32_t y = STR(0);
        int32_t s = x > y ? up : down;
        if (s <= ONE || x == y) y = x;
        else {
          bool up_ = x > y, ovf;
          uint32_t n = up_ ? (uint32_t)x - (uint32_t)y : (uint32_t)y - (uint32_t)x;   // |x - y| past in 32 bit
          uint32_t q = divq16(n, (uint32_t)s, &ovf);                                   // s > 1, dus q < n
          if (q < (1UL << NG_CS)) q = 1UL << NG_CS;                                     // minimaal een cel-stap, anders blijft hij hangen
          if (q > n) q = n;
          y = up_ ? (int32_t)((uint32_t)y + q) : (int32_t)((uint32_t)y - q);
        }
        STW(0, y);
        outv = y;
        break;
      }
      case NG_Z: outv = IN(0); break;
      case NG_NUM: outv = IN(0); break;                                  // getalbox: kopieert zijn ingang naar zijn eigen cel
      case NG_SLIDER: outv = rd16(m_[p[1]]); break;                      // schuif: de PC zet de waarde in de cel zelf; blijft staan
      case NG_DELTA: { int32_t x = IN(0); outv = ssub(x, STR(0)); STW(0, x); break; }
      case NG_CHANGE: { int32_t x = IN(0), o = STR(0); outv = x > o ? ONE : (x < o ? -ONE : 0); STW(0, x); break; }
      case NG_COUNTER: {
        // geeft de huidige stand en telt er daarna inc bij op; buiten min..max (max exclusief) loopt hij om
        int32_t inc = IN(0), lo = IN(1), hi = IN(2), c = STR(0);
        int64_t r = (int64_t)hi - lo;
        if (r <= 0) c = lo;
        else if (c < lo || c >= hi) {
          int64_t t = ((int64_t)c - lo) % r;
          if (t < 0) t += r;
          c = (int32_t)(lo + t);
        }
        outv = c;
        STW(0, sadd(c, inc));
        break;
      }
      case NG_ACC: {
        int32_t x = IN(0), lo = IN(1), hi = IN(2);
        int32_t v = clipv(sadd(STR(0), x), lo, hi);
        STW(0, v);
        outv = v;
        break;
      }
      case NG_LATCH: {
        int32_t x = IN(0), trig = IN(1);
        bool cur = trig > 0;
        if (cur && STRAW(1) == 0) STW(0, x);
        STRAW(1) = cur ? 1 : 0;
        outv = STR(0);
        break;
      }
      case NG_PHASOR: case NG_LFO: {
        int32_t f = IN(0);
        // (f * ph_mul_) >> 16 modulo 2^32, zonder 64-bit rekenen: f = fh * 65536 + fl
        uint32_t fh = (uint32_t)(int32_t)(f >> 16), fl = (uint32_t)f & 0xFFFFUL;
        uint32_t ph = (((uint32_t)(uint16_t)STRAW(1) << 16) | (uint16_t)STRAW(0)) + fh * ph_mul_ + fl * (ph_mul_ >> 16) + ((fl * (ph_mul_ & 0xFFFFUL)) >> 16);
        STRAW(0) = (int16_t)(uint16_t)ph;                    // 32-bit fase in twee cellen
        STRAW(1) = (int16_t)(uint16_t)(ph >> 16);
        int32_t q = (int32_t)(ph >> 16);
        outv = (op == NG_PHASOR) ? q : (q < 32768 ? q * 2 : (65535 - q) * 2);
        break;
      }
      case NG_SIN: {
        int32_t x = IN(0);
        uint16_t ph = (uint16_t)x;
        uint8_t i = ph >> 8, fr = ph & 255;
        int16_t a = (int16_t)pgm_read_word(&NG_SINTAB[i]), b = (int16_t)pgm_read_word(&NG_SINTAB[i + 1]);
        int32_t v = a + ((((int32_t)b - a) * fr) >> 8);
        outv = v * 2;
        break;
      }
      default: break;
    }
    m_[p[1]] = pk16(outv);
#undef IN
#undef STR
#undef STW
#undef STRAW
    pc += il;
  }
}

// ---- uitgaand ----------------------------------------------------------------
bool NgCore::send(uint8_t cmd, const uint8_t* payload, uint8_t len) {
  uint8_t body[NG_TX_MAX], enc[NG_TX_MAX];
  body[0] = cmd;
  for (uint8_t i = 0; i < len; i++) body[1 + i] = payload[i];
  body[1 + len] = crc8(body, 1 + len);
  uint8_t n = cobs_encode(body, len + 2, enc);
  enc[n++] = 0;
  if (!hal_->can_write(n)) return false;
  hal_->write(enc, n);
  return true;
}

void NgCore::send_error(uint8_t code, uint8_t detail) {
  uint8_t b[2] = {code, detail};
  send(NG_EVT_ERROR, b, 2);
}

void NgCore::send_cells() {
  uint8_t n = watch_ - sweep_pos_;
  if (n > NG_CHUNK_CELLS) n = NG_CHUNK_CELLS;
  uint8_t b[2 + 2 * NG_CHUNK_CELLS];
  b[0] = sweep_pos_; b[1] = n;
  for (uint8_t i = 0; i < n; i++) {
    uint16_t v = (uint16_t)m_[sweep_pos_ + i];
    b[2 + 2 * i] = (uint8_t)v; b[3 + 2 * i] = (uint8_t)(v >> 8);
  }
  if (send(NG_EVT_CELLS, b, 2 + 2 * n)) {
    sweep_pos_ += n;
    if (sweep_pos_ >= watch_) sweep_pos_ = 0;
    cells_ctr_ = 0;
  }
}

void NgCore::send_stats() {
  uint8_t b[6] = {NG_PROTOCOL_VERSION, (uint8_t)stats.overruns, (uint8_t)(stats.overruns >> 8),
                  (uint8_t)stats.max_load_us, (uint8_t)(stats.max_load_us >> 8), plen_};
  if (send(NG_EVT_STATS, b, 6)) { stats.max_load_us = 0; stats_ctr_ = 0; }
}

// ---- permanent geheugen --------------------------------------------------------------
// Beeld: [magic][versie][ntypes][plen][watch][programma][cellen x4][meta][crc8 over alles ervoor]
uint8_t NgCore::nv_byte(uint16_t i) const {
  if (i < NG_NV_HDR) {
    const uint8_t hdr[NG_NV_HDR] = {0xB7, NG_PROTOCOL_VERSION, NG_NTYPES, sv_plen_, sv_watch_, (uint8_t)sv_hz_, (uint8_t)(sv_hz_ >> 8), (uint8_t)sv_div_, (uint8_t)(sv_div_ >> 8)};
    return hdr[i];
  }
  i -= NG_NV_HDR;
  if (i < sv_plen_) return prog_[i];
  i -= sv_plen_;
  if (i < NG_MAX_CELLS * 2) {
    uint8_t cell = i >> 1;
    // uitgangscellen die een instructie berekent worden niet bewaard (slijtage, tijd): alleen const-cellen en de pool
    if (cell < NG_OUT_CELLS && (sv_derived_[cell >> 3] >> (cell & 7) & 1)) return 0;
    return (uint8_t)((uint16_t)m_[cell] >> ((i & 1) * 8));
  }
  return meta_[i - NG_MAX_CELLS * 2];
}

void NgCore::cmd_save() {
  if (!hal_->nv_update) { send_error(NG_ERR_BAD_CMD, NG_CMD_SAVE); return; }
  save_req_ = true;                       // het beeld wordt bij de volgende tick vastgelegd, na een eventuele programmawissel
}

void NgCore::begin_save() {
  saving_ = true;
  sv_pos_ = 0;
  sv_plen_ = plen_;
  sv_watch_ = watch_;
  sv_hz_ = tick_hz;
  sv_div_ = cells_div;
  sv_total_ = NG_NV_HDR + sv_plen_ + NG_MAX_CELLS * 2 + NG_META_BYTES + 1;
  sv_crc_ = 0;
  nv_wait_ = 0;
  for (uint8_t k = 0; k < (NG_OUT_CELLS + 7) / 8; k++) sv_derived_[k] = 0;
  for (uint8_t pc = 0; pc < plen_; pc += pgm_read_byte(&NG_ILEN[prog_[pc]])) {
    uint8_t d = prog_[pc + 1];
    if (prog_[pc] == NG_SLIDER) continue;                  // de stand van een schuif is geen berekende waarde: wel bewaren
    sv_derived_[d >> 3] |= (uint8_t)(1u << (d & 7));
  }
}

void NgCore::step_save() {
  if (!saving_) return;
  if (nv_wait_) { nv_wait_--; return; }
  for (uint8_t n = 0; n < 1 && sv_pos_ < sv_total_; n++) {     // een byte per tick: de opslag mag langzaam, de tick moet kort blijven
    uint8_t b;
    if (sv_pos_ == sv_total_ - 1) b = sv_crc_;
    else { b = nv_byte(sv_pos_); sv_crc_ = crc8_step(sv_crc_, b); }
    bool wrote = hal_->nv_update(sv_pos_, b);
    sv_pos_++;
    if (wrote) { nv_wait_ = nv_gap_; break; }   // de EEPROM is even bezig; de tick mag niet blokkeren
  }
  if (sv_pos_ >= sv_total_) {
    saving_ = false;
    uint8_t ok = 1;
    send(NG_EVT_SAVED, &ok, 1);
  }
}

bool NgCore::load_nv() {
  if (!hal_->nv_read) return false;
  if (hal_->nv_read(0) != 0xB7 || hal_->nv_read(1) != NG_PROTOCOL_VERSION || hal_->nv_read(2) != NG_NTYPES) return false;
  uint8_t n = hal_->nv_read(3), watch = hal_->nv_read(4);
  uint16_t hz = (uint16_t)(hal_->nv_read(5) | (hal_->nv_read(6) << 8));
  if (hz < NG_TICK_HZ_MIN || hz > NG_TICK_HZ_MAX) return false;
  uint16_t div = (uint16_t)(hal_->nv_read(7) | (hal_->nv_read(8) << 8));
  if (div == 0) return false;
#if NG_MAX_PROG < 255
  if (n > NG_MAX_PROG) return false;
#endif
  if (watch > NG_OUT_CELLS) return false;
  uint16_t total = NG_NV_HDR + n + NG_MAX_CELLS * 2 + NG_META_BYTES + 1;
  uint8_t crc = 0;
  for (uint16_t i = 0; i + 1 < total; i++) crc = crc8_step(crc, hal_->nv_read(i));
  if (crc != hal_->nv_read(total - 1)) return false;
  uint8_t* prog = prog_;
  for (uint8_t i = 0; i < n; i++) prog[i] = hal_->nv_read(NG_NV_HDR + i);
  uint8_t at, code;
  if (!validate(prog, n, &at, &code)) return false;
  uint16_t a = NG_NV_HDR + n;
  for (uint8_t i = 0; i < NG_MAX_CELLS; i++, a += 2)
    m_[i] = (int16_t)((uint16_t)hal_->nv_read(a) | ((uint16_t)hal_->nv_read(a + 1) << 8));
  for (uint8_t i = 0; i < NG_META_BYTES; i++) meta_[i] = hal_->nv_read(a++);
  plen_ = n; watch_ = watch; sweep_pos_ = 0; patching_ = false;
  set_tick_hz(hz);
  cells_div = div;
  return true;
}

void NgCore::cmd_meta_write(const uint8_t* p, uint8_t len) {
  if (len < 2) { send_error(NG_ERR_BAD_LEN, 0); return; }
  uint8_t off = p[0], n = len - 1;
  if ((uint16_t)off + n > NG_META_BYTES) { send_error(NG_ERR_BAD_ADDR, off); return; }
  for (uint8_t i = 0; i < n; i++) meta_[off + i] = p[1 + i];
}

// ---- de huidige graph naar de PC (in stukjes, een bericht per tick) ---------------------------
void NgCore::step_dump() {
  uint8_t b[3 + 2 * NG_CHUNK_CELLS];
  while (dump_stage_) {
    if (dump_stage_ == 1) {
      b[0] = NG_DUMP_HEAD; b[1] = plen_; b[2] = watch_;
      if (!send(NG_EVT_DUMP, b, 3)) return;
      dump_stage_ = 2; dump_idx_ = 0;
      return;
    } else if (dump_stage_ == 2) {
      if (dump_idx_ >= plen_) { dump_stage_ = 3; dump_idx_ = 0; continue; }
      uint8_t n = plen_ - dump_idx_;
      if (n > 32) n = 32;
      b[0] = NG_DUMP_PROG; b[1] = dump_idx_;
      for (uint8_t i = 0; i < n; i++) b[2 + i] = prog_[dump_idx_ + i];
      if (!send(NG_EVT_DUMP, b, 2 + n)) return;
      dump_idx_ += n;
      return;
    } else if (dump_stage_ == 3) {
      if (dump_idx_ >= NG_MAX_CELLS) { dump_stage_ = 4; dump_idx_ = 0; continue; }
      uint8_t n = NG_MAX_CELLS - dump_idx_;
      if (n > NG_CHUNK_CELLS) n = NG_CHUNK_CELLS;
      b[0] = NG_DUMP_CELLS; b[1] = dump_idx_; b[2] = n;
      for (uint8_t i = 0; i < n; i++) {
        uint16_t v = (uint16_t)m_[dump_idx_ + i];
        b[3 + 2 * i] = (uint8_t)v; b[4 + 2 * i] = (uint8_t)(v >> 8);
      }
      if (!send(NG_EVT_DUMP, b, 3 + 2 * n)) return;
      dump_idx_ += n;
      return;
    } else if (dump_stage_ == 4) {
      if (dump_idx_ >= NG_META_BYTES) { dump_stage_ = 5; continue; }
      uint8_t n = NG_META_BYTES - dump_idx_;
      if (n > 32) n = 32;
      b[0] = NG_DUMP_META; b[1] = dump_idx_;
      for (uint8_t i = 0; i < n; i++) b[2 + i] = meta_[dump_idx_ + i];
      if (!send(NG_EVT_DUMP, b, 2 + n)) return;
      dump_idx_ += n;
      return;
    } else {
      b[0] = NG_DUMP_END;
      if (send(NG_EVT_DUMP, b, 1)) dump_stage_ = 0;
      return;
    }
  }
}

void NgCore::tick() {
  if (patching_) {                      // een programma wordt binnengehaald: de graph staat stil, maar niet voor lang
    if (++patch_ticks_ > NG_PATCH_TIMEOUT) {   // de PC is verdwenen halverwege: terug naar de bewaarde graph (of leeg)
      patching_ = false;
      plen_ = 0; watch_ = 0; sweep_pos_ = 0;
      load_nv();
      send_error(NG_ERR_BAD_LEN, 0xFF);
    }
  }
  if (save_req_ && !patching_) { save_req_ = false; begin_save(); }
  if (!patching_) run_graph();
  step_save();
  step_dump();
  if (watch_ && ++cells_ctr_ >= cells_div) send_cells();
  if (++stats_ctr_ >= tick_hz) send_stats();
}
