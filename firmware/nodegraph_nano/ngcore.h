// Platform-onafhankelijke kern: protocol + graph-interpreter (Q16.16 vaste komma, geheugenmodel met celadressen).
// Geen Arduino-afhankelijkheden: alle hardware gaat via NgHal.
#pragma once
#include <stdint.h>
#include "nodetypes.h"

#define NG_RX_MAX 64          // grootste binnenkomende COBS-frame (MEM_WRITE met 12 cellen = 53 bytes)
#define NG_TX_MAX 48          // grootste uitgaande frame
#define NG_CHUNK_CELLS 16     // cellen per CELLS-bericht

struct NgHal {
  uint8_t (*din)(uint8_t i);                // logische ingang: 1 = hoog
  void    (*dout)(uint8_t i, uint8_t v);    // logische uitgang: 1 = hoog
  int16_t (*ain)(uint8_t ch);               // laatste ADC-waarde (snel, vrij lopend), 0..1023
  void    (*aout)(uint8_t i, uint16_t v);   // DAC-kanaal i, 12 bit (0..4095)
  bool    (*can_write)(uint8_t n);          // past een frame van n bytes zonder te blokkeren?
  void    (*write)(const uint8_t* buf, uint8_t n);
  uint8_t (*nv_read)(uint16_t addr);                // permanent geheugen (EEPROM)
  bool    (*nv_update)(uint16_t addr, uint8_t v);   // schrijft alleen als de waarde verschilt; true = er is echt geschreven
};

#define NG_DUMP_HEAD 0
#define NG_DUMP_PROG 1
#define NG_DUMP_CELLS 2
#define NG_DUMP_META 3
#define NG_DUMP_END 4
#define NG_NV_HDR 9             // magic, versie, ntypes, plen, watch, tick_hz (2 bytes), cells_div (2 bytes)
#define NG_PATCH_TIMEOUT 400    // ticks zonder PROG_COMMIT voordat een bijwerking wordt afgebroken

struct NgStats {
  uint16_t overruns;      // ticks die te laat kwamen (door de .ino bijgehouden)
  uint16_t max_load_us;   // langste tick sinds vorige STATS (door de .ino bijgehouden)
};

class NgCore {
 public:
  explicit NgCore(const NgHal* hal);

  bool feed(uint8_t byte);   // een byte uit de seriele poort; true als hiermee een compleet bericht verwerkt is
  void tick();               // een control-tick (1 / NG_TICK_HZ s)
  bool load_nv();            // bij het opstarten: programma en cellen uit de EEPROM (alleen als de controlesom klopt)

  NgStats stats;
  uint16_t cells_div;        // stuur een CELLS-chunk elke zoveel ticks
  uint16_t tick_hz;          // huidige tick-snelheid (de .ino leest dit)

  // voor tests / diagnose
  uint8_t prog_len() const { return plen_; }
  int16_t cell(uint8_t i) const { return m_[i]; }   // ruwe celwaarde (int16)

 private:
  void handle_frame(uint8_t* data, uint8_t len);
  void cmd_mem_write(const uint8_t* p, uint8_t len);
  void cmd_prog_write(const uint8_t* p, uint8_t len);
  void cmd_prog_commit(const uint8_t* p, uint8_t len);
  void cmd_reset();
  void cmd_ping();
  void cmd_save();
  void cmd_meta_write(const uint8_t* p, uint8_t len);
  void cmd_settings(const uint8_t* p, uint8_t len);
  void set_tick_hz(uint16_t hz);
  void begin_save();
  void step_save();
  void step_dump();
  uint8_t nv_byte(uint16_t i) const;
  bool validate(const uint8_t* prog, uint8_t len, uint8_t* bad_at, uint8_t* code) const;
  void run_graph();
  bool send(uint8_t cmd, const uint8_t* payload, uint8_t len);
  void send_error(uint8_t code, uint8_t detail);
  void send_cells();
  void send_stats();

  const NgHal* hal_;
  int16_t m_[NG_MAX_CELLS];   // int16-cellen: NG_CELL_FRAC bits achter de komma; rekenen gebeurt in Q16.16
  uint8_t prog_[NG_MAX_PROG];   // een enkele buffer: tijdens PROG_WRITE..PROG_COMMIT staat de graph stil
  uint8_t plen_;             // lengte van het programma
  bool patching_;            // er wordt een programma binnengehaald
  uint16_t patch_ticks_;
  uint8_t watch_;            // aantal te rapporteren uitgangscellen
  uint8_t sweep_pos_;
  uint8_t meta_[NG_META_BYTES];   // ondoorzichtige gegevens van de PC (posities van de boxes)
  bool save_req_, saving_;
  uint16_t sv_pos_, sv_total_;
  uint8_t sv_plen_, sv_watch_, sv_crc_, nv_wait_, nv_gap_;
  uint16_t sv_hz_, sv_div_;
  uint32_t ph_mul_;          // fase-increment per tick voor 1 Hz (2^32 / tick_hz)
  uint8_t sv_derived_[(NG_OUT_CELLS + 7) / 8];   // uitgangscellen die door een instructie berekend worden
  uint8_t dump_stage_, dump_idx_;
  uint8_t rx_[NG_RX_MAX];
  uint8_t rx_len_;
  bool rx_overflow_;
  uint16_t cells_ctr_;
  uint16_t stats_ctr_;
};
