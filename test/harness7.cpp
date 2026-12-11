// PC-testharnas rond de Daisy-bibliotheek (NodeGraph). Leest regels van stdin:
//   F <hex>          voer bytes in (seriele ontvangst)
//   ADC <ch> <v..>   zet het ingangssignaal van kanaal ch (patroon, herhaalt zich over het blok)
//   RUN <n>          draai n samples (alle 10 ingangen/uitgangen); print OUT <ch> <v..> voor elk kanaal
//   MIDI <s> <d1> <d2>   midiIn;  MIDIRAW <hex>   ruwe stroom;  MOUT   haal alle uitgaande MIDI op ("MO s d1 d2")
//   POLL <ms>        poll(ms);  SER <0|1>  verzendbuffer vol (0) of vrij (1)
//   SAVE             bewaar het laatste SAVE-beeld in het "flash"-geheugen is automatisch (saver)
//   PROFILER 1/0     profiler beschikbaar (setProfiler) of niet; de kern meldt het aan/uitzetten van de timer als "TIMER 1/0"
//   PTICK <n>        n steekproeven buiten process() (de timer-interrupt). Gebouwd met NG_PROFILE_EACH_INSTR: elke uitgevoerde
//                    instructie geeft ook een steekproef, zodat de tellingen vastliggen
//   OVLDECL 1/0      overbelastingsmodi bekend (setOverloadModes) of niet;  OVLMODE   print "OVLMODE <n>" (overloadMode())
//   REBOOT           nieuwe NodeGraph, deserialize uit het opgeslagen beeld ("BOOT 1/0")
//   V                print "VAL <cellen>" en "PLEN <n>" (afsluiter)
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>
#include <new>
#include "NodeGraph.h"

static bool serOk = true;
static std::vector<uint8_t> flash;
static float sr = 48000.f;
static float adc[10][64];
static int adcLen[10];

static bool wr(const uint8_t* d, size_t n, void*) {
  if (!serOk) return false;
  printf("TX ");
  for (size_t i = 0; i < n; i++) printf("%02x", d[i]);
  printf("\n");
  return true;
}
static void fakeTimer(bool on) { printf("TIMER %d\n", on ? 1 : 0); }
static bool sv(const uint8_t* d, size_t n, void*) { flash.assign(d, d + n); printf("FLASH %zu\n", n); return true; }

int main() {
  ng::NodeGraph* g = new ng::NodeGraph();
  g->init(sr); g->setWriter(wr); g->setSaver(sv); g->setProfiler(fakeTimer); g->setOverloadModes(true);
  g->cellsDivMs = 0xFFFF;
  char line[8192];
  while (fgets(line, sizeof line, stdin)) {
    char cmd[16] = {0};
    int off = 0;
    if (sscanf(line, "%15s%n", cmd, &off) < 1) continue;
    const char* rest = line + off;
    if (!strcmp(cmd, "F")) {
      static char hex[8000];
      if (sscanf(rest, "%7999s", hex) == 1) {
        std::vector<uint8_t> b;
        for (size_t i = 0; hex[i] && hex[i + 1]; i += 2) { unsigned v; sscanf(hex + i, "%2x", &v); b.push_back((uint8_t)v); }
        g->feed(b.data(), b.size());
      }
    } else if (!strcmp(cmd, "ADC")) {
      int ch, n = 0, k;
      if (sscanf(rest, "%d%n", &ch, &k) == 1) {
        rest += k;
        float v;
        while (n < 64 && sscanf(rest, "%f%n", &v, &k) == 1) { adc[ch][n++] = v; rest += k; }
        adcLen[ch] = n;
      }
    } else if (!strcmp(cmd, "RUN")) {
      int n = 1; sscanf(rest, "%d", &n);
      std::vector<std::vector<float>> in(10, std::vector<float>(n, 0.f)), out(10, std::vector<float>(n, 0.f));
      const float* ip[10]; float* op[10];
      for (int c = 0; c < 10; c++) {
        for (int i = 0; i < n; i++) in[c][i] = adcLen[c] ? adc[c][i % adcLen[c]] : 0.f;
        ip[c] = in[c].data(); op[c] = out[c].data();
      }
      g->process(ip, op, n);
      for (int c = 0; c < 10; c++) {
        printf("OUT %d", c);
        for (int i = 0; i < n; i++) printf(" %.9g", out[c][i]);
        printf("\n");
      }
    } else if (!strcmp(cmd, "MIDI")) { int s, a, b; if (sscanf(rest, "%d %d %d", &s, &a, &b) == 3) g->midiIn((uint8_t)s, (uint8_t)a, (uint8_t)b); }
    else if (!strcmp(cmd, "MIDIRAW")) {
      static char hex[8000]; std::vector<uint8_t> b;
      if (sscanf(rest, "%7999s", hex) == 1) {
        for (size_t i = 0; hex[i] && hex[i + 1]; i += 2) { unsigned v; sscanf(hex + i, "%2x", &v); b.push_back((uint8_t)v); }
        g->midiIn(b.data(), b.size());
      }
    } else if (!strcmp(cmd, "MOUT")) { uint8_t m[3]; while (g->midiOut(m)) printf("MO %d %d %d\n", m[0], m[1], m[2]); }
    else if (!strcmp(cmd, "SXOUT")) {                      // sysex-uitgang: een regel per bericht, bytes in hex
      uint8_t m[ng::NodeGraph::kSysexMax]; size_t n;
      while ((n = g->sysexOut(m, sizeof m)) > 0) { printf("SX "); for (size_t k = 0; k < n; k++) printf("%02x", m[k]); printf("\n"); }
    }
    else if (!strcmp(cmd, "POLL")) { unsigned ms; if (sscanf(rest, "%u", &ms) == 1) g->poll(ms); }
    else if (!strcmp(cmd, "SER")) { int v; if (sscanf(rest, "%d", &v) == 1) serOk = v != 0; }
    else if (!strcmp(cmd, "DIV")) { int v; if (sscanf(rest, "%d", &v) == 1) g->cellsDivMs = (uint16_t)v; }
    else if (!strcmp(cmd, "PROFILER")) { int v; if (sscanf(rest, "%d", &v) == 1) g->setProfiler(v ? fakeTimer : nullptr); }
    else if (!strcmp(cmd, "OVLDECL")) { int v; if (sscanf(rest, "%d", &v) == 1) g->setOverloadModes(v != 0); }
    else if (!strcmp(cmd, "OVLMODE")) { printf("OVLMODE %d\n", g->overloadMode()); }
    else if (!strcmp(cmd, "PTICK")) { int v; if (sscanf(rest, "%d", &v) == 1) while (v-- > 0) g->profileSample(); }
    else if (!strcmp(cmd, "LEARNING")) { printf("LEARNING %d\n", g->learning() ? 1 : 0); }
    else if (!strcmp(cmd, "REBOOT")) {
      delete g; g = new ng::NodeGraph();
      g->init(sr); g->setWriter(wr); g->setSaver(sv); g->setProfiler(fakeTimer); g->setOverloadModes(true); g->cellsDivMs = 0xFFFF;
      printf("BOOT %d\n", (!flash.empty() && g->deserialize(flash.data(), flash.size())) ? 1 : 0);
    } else if (!strcmp(cmd, "CORRUPT")) { if (!flash.empty()) flash[flash.size() / 2] ^= 0x55; }
    else if (!strcmp(cmd, "V")) {
      printf("VAL");
      for (int i = 0; i < NG_MAX_CELLS; i++) printf(" %.9g", g->cell(i));
      printf("\nPLEN %d\n", g->progLen());
    }
    fflush(stdout);
  }
  return 0;
}
