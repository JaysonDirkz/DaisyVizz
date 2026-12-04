// PC-testharnas rond ngcore. Leest regels van stdin:
//   F <hex>        voer bytes in (seriele ontvangst)
//   T <n>          draai n ticks
//   AIN <ch> <v>   zet analoge ingang (0..1023)  DIN <i> <0|1>   logische ingang
//   V              print alle cellen ('VAL c0 c1 ...') en de programmalengte ('PLEN n')
//   DIV <n>        stuur een CELLS-chunk elke n ticks (standaard: nooit)
//   SER <n>        simuleer een seriele TX-buffer met n vrije bytes (standaard 1000)
// Uitvoer: "TX <hex>" voor elk verzonden frame, "DOUT <i> <v>" en "AOUT <i> <v>" bij elke uitvoer, "VAL ..." voor V.
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <new>
#include "ngcore.h"

static int16_t ains[NG_NAIN];
static uint8_t dins[NG_NDIN];
static int freeTx = 1000;
static uint8_t nv[NG_NV_BYTES];
static int nvWrites = 0;
static uint8_t hNvRead(uint16_t a) { return a < NG_NV_BYTES ? nv[a] : 0xFF; }
static bool hNvUpdate(uint16_t a, uint8_t v) {
  if (a >= NG_NV_BYTES || nv[a] == v) return false;
  nv[a] = v; nvWrites++; return true;
}

static int16_t hAin(uint8_t c) { return ains[c]; }
static uint8_t hDin(uint8_t i) { return dins[i]; }
static void hDout(uint8_t i, uint8_t v) { printf("DOUT %d %d\n", i, v); }
static void hAout(uint8_t i, uint16_t v) { printf("AOUT %d %d\n", i, v); }
static bool hCan(uint8_t n) { return freeTx >= n; }
static void hWrite(const uint8_t* b, uint8_t n) {
  printf("TX ");
  for (uint8_t i = 0; i < n; i++) printf("%02x", b[i]);
  printf("\n");
}

int main() {
  memset(nv, 0xFF, sizeof nv);
  NgHal hal = {hDin, hDout, hAin, hAout, hCan, hWrite, hNvRead, hNvUpdate};
  NgCore core(&hal);
  core.load_nv();
  core.cells_div = 0xFFFF;                 // standaard geen CELLS-verkeer; tests zetten dit met DIV
  char line[4096];
  while (fgets(line, sizeof line, stdin)) {
    char cmd[16] = {0};
    int off = 0;
    if (sscanf(line, "%15s%n", cmd, &off) < 1) continue;
    const char* rest = line + off;
    if (!strcmp(cmd, "F")) {
      char hex[4000];
      if (sscanf(rest, "%3999s", hex) == 1)
        for (size_t i = 0; hex[i] && hex[i + 1]; i += 2) {
          unsigned v; sscanf(hex + i, "%2x", &v); core.feed((uint8_t)v);
        }
    } else if (!strcmp(cmd, "T")) {
      int n = 1; sscanf(rest, "%d", &n);
      while (n--) core.tick();
    } else if (!strcmp(cmd, "AIN")) { int c, v; if (sscanf(rest, "%d %d", &c, &v) == 2) ains[c] = (int16_t)v; }
    else if (!strcmp(cmd, "DIN")) { int i, v; if (sscanf(rest, "%d %d", &i, &v) == 2) dins[i] = (uint8_t)v; }
    else if (!strcmp(cmd, "SER")) { sscanf(rest, "%d", &freeTx); }
    else if (!strcmp(cmd, "REBOOT")) {          // stroom eraf en weer aan: RAM weg, EEPROM blijft
      core.~NgCore(); new (&core) NgCore(&hal);
      core.cells_div = 0xFFFF;
      printf("BOOT %d\n", core.load_nv() ? 1 : 0);
    }
    else if (!strcmp(cmd, "NVPOKE")) { int a, v; if (sscanf(rest, "%d %d", &a, &v) == 2) nv[a] = (uint8_t)v; }
    else if (!strcmp(cmd, "DIV")) { int n; if (sscanf(rest, "%d", &n) == 1) core.cells_div = (uint16_t)n; }
    else if (!strcmp(cmd, "V")) {
      printf("VAL");
      for (uint8_t i = 0; i < NG_MAX_CELLS; i++) printf(" %d", (int)core.cell(i));
      printf("\nNVW %d\nHZ %d\nPLEN %d\n", nvWrites, core.tick_hz, core.prog_len());
    }
    fflush(stdout);
  }
  return 0;
}
