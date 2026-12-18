// DaisyVizz PC-host: de kern (core/) als gewoon programma op de PC, zodat je zonder Daisy Seed kunt patchen en luisteren.
//
//   - editor:  TCP op 127.0.0.1:5876 (in plaats van USB-CDC); in de editor heet hij "PC-host" in de poortlijst
//   - audio:   de geluidskaart via miniaudio (2 in/2 uit naar graph-kanaal 0/1), of --audio none (een klok zonder geluidskaart)
//   - opslaan: SAVE gaat naar een bestand (zelfde FlashStore met twee vakken als op de Seed)
//   - geheugen: standaard dezelfde poolgroottes als de Seed, dus de editor weigert hier wat hij daar ook weigert
//   - MIDI:    nog niet (de MIDI-boxen draaien wel, maar er komt niets binnen of buiten)
//
// Draden: de audio draait in een eigen draad (van miniaudio of de klok), de editor en het opslaan in de hoofddraad. Op de Daisy
// onderbreekt de audio de hoofdlus en lopen ze nooit tegelijk; de kern rekent daarop (twee programmabanken, een wissel met een
// schrijfactie). Hier draaien ze op verschillende kernen, dus houdt een mutex ze uit elkaar: de hoofddraad pakt hem per ronde
// heel kort (bytes invoeren en poll), de audio per blok. De profiler-draad doet wat de timer-interrupt op de Daisy doet.
//
// Bouwen: zie platform/pc/README.md (CMake haalt miniaudio op; zonder miniaudio alleen --audio none).
#include <atomic>
#include <chrono>
#include <csignal>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

#ifdef _WIN32
#if !defined(_WIN32_WINNT) || _WIN32_WINNT < 0x0600
#undef _WIN32_WINNT
#define _WIN32_WINNT 0x0600                   // inet_pton (Vista en nieuwer)
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <winsock2.h>
#include <ws2tcpip.h>
typedef SOCKET sock_t;
static const sock_t kNoSock = INVALID_SOCKET;
static void sockClose(sock_t s) { closesocket(s); }
static bool sockWouldBlock() { return WSAGetLastError() == WSAEWOULDBLOCK; }
static void sockNonBlock(sock_t s) { u_long on = 1; ioctlsocket(s, FIONBIO, &on); }
#else
#include <arpa/inet.h>
#include <cerrno>
#include <fcntl.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <unistd.h>
typedef int sock_t;
static const sock_t kNoSock = -1;
static void sockClose(sock_t s) { close(s); }
static bool sockWouldBlock() { return errno == EAGAIN || errno == EWOULDBLOCK; }
static void sockNonBlock(sock_t s) { fcntl(s, F_SETFL, fcntl(s, F_GETFL, 0) | O_NONBLOCK); }
#endif

#ifdef NG_PC_MINIAUDIO
#define MINIAUDIO_IMPLEMENTATION
#define MA_NO_DECODING
#define MA_NO_ENCODING
#define MA_NO_GENERATION
#define MA_NO_RESOURCE_MANAGER
#define MA_NO_NODE_GRAPH
#define MA_NO_ENGINE
#include "miniaudio.h"
#endif

#include "NodeGraph.h"
#include "NodeGraphHost.h"

namespace {

constexpr int kDefaultPort = 5876;
constexpr size_t kBlock = NG_BLOCK_MAX;      // zoals de Seed: blokken van 48 samples
constexpr size_t kOutQMax = 64 * 1024;       // zoveel bytes mogen op de editor wachten; meer = "bezig" (de kern probeert later)
constexpr uint32_t kSector = 4096;           // zoals de QSPI van de Seed

// ---- instellingen -------------------------------------------------------------------------------------------------
struct Options {
  std::string bind = "127.0.0.1";
  int port = kDefaultPort;
  std::string store = "daisyvizz-host.flash";
  std::string wav;                            // leeg = geen opname
  bool audio = true;                          // false: --audio none
  bool nullDevice = false;                    // --audio null: miniaudio met zijn nep-apparaat (tests van de geluidskaartkant)
  int inDev = -1, outDev = -1;                // -1 = standaard; --in none: geen ingang
  bool noInput = false;
  bool listDevices = false;
  double seconds = 0;                         // 0 = tot Ctrl+C
  uint32_t rate = 48000;
  size_t poolFast = NG_POOL_FAST_DEFAULT, poolBig = NG_POOL_BIG_DEFAULT;
  bool quiet = false;
};

void usage() {
  std::printf(
      "DaisyVizz PC-host: de DaisyVizz-kern op de PC; de editor verbindt via TCP (\"PC-host\" in de poortlijst).\n"
      "\n"
      "  --port N          TCP-poort voor de editor (standaard %d)\n"
      "  --bind ADRES      luisteradres (standaard 127.0.0.1; 0.0.0.0 = ook van andere computers, zonder beveiliging)\n"
      "  --store BESTAND   hier bewaart SAVE de patch (standaard daisyvizz-host.flash)\n"
      "  --audio none      geen geluidskaart: een klok draait de blokken (stilte in, uitgang alleen naar --wav)\n"
      "  --audio null      wel de geluidskaartkant, maar met het nep-apparaat van miniaudio (om te testen)\n"
      "  --list-devices    toon de geluidskaarten en stop\n"
      "  --out N           uitgang N uit --list-devices (standaard: de standaarduitgang)\n"
      "  --in N | none     ingang N, of geen ingang (standaard: de standaardingang als die er is)\n"
      "  --rate HZ         samplerate (standaard 48000, zoals de Seed)\n"
      "  --pool-big MB     groot deel van de pool (standaard zoals de Seed: %.1f MB)\n"
      "  --wav BESTAND     neem uitgang 0/1 op (32-bit float WAV)\n"
      "  --seconds S       stop na S seconden (tests)\n"
      "  -q                geen meldingen behalve fouten\n",
      kDefaultPort, NG_POOL_BIG_DEFAULT / (1024.0 * 1024.0));
}

bool parseArgs(int argc, char** argv, Options& o) {
  for (int i = 1; i < argc; i++) {
    const std::string a = argv[i];
    auto val = [&](const char* name) -> const char* {
      if (i + 1 >= argc) { std::fprintf(stderr, "%s mist een waarde\n", name); std::exit(2); }
      return argv[++i];
    };
    if (a == "-h" || a == "--help") { usage(); std::exit(0); }
    else if (a == "--port") o.port = std::atoi(val("--port"));
    else if (a == "--bind") o.bind = val("--bind");
    else if (a == "--store") o.store = val("--store");
    else if (a == "--wav") o.wav = val("--wav");
    else if (a == "--seconds") o.seconds = std::atof(val("--seconds"));
    else if (a == "--rate") o.rate = (uint32_t)std::atoi(val("--rate"));
    else if (a == "--pool-big") o.poolBig = (size_t)(std::atof(val("--pool-big")) * 1024 * 1024) / 8 * 8;
    else if (a == "--list-devices") o.listDevices = true;
    else if (a == "--out") o.outDev = std::atoi(val("--out"));
    else if (a == "--in") { const std::string v = val("--in"); if (v == "none") o.noInput = true; else o.inDev = std::atoi(v.c_str()); }
    else if (a == "--audio") {
      const std::string v = val("--audio");
      if (v == "none") o.audio = false;
      else if (v == "default") o.audio = true;
      else if (v == "null") o.nullDevice = true;
      else { std::fprintf(stderr, "--audio: 'default', 'none' of 'null'\n"); return false; }
    }
    else if (a == "-q") o.quiet = true;
    else { std::fprintf(stderr, "onbekende optie: %s (zie --help)\n", a.c_str()); return false; }
  }
  if (o.port <= 0 || o.port > 65535) { std::fprintf(stderr, "--port: 1..65535\n"); return false; }
  if (o.rate < 8000 || o.rate > 192000) { std::fprintf(stderr, "--rate: 8000..192000\n"); return false; }
  if (((uint64_t)o.poolFast + o.poolBig) / 4 >= (1u << 24)) { std::fprintf(stderr, "--pool-big: te groot (pooladressen zijn 24 bit, < 64 MB)\n"); return false; }
  return true;
}

// ---- klok ---------------------------------------------------------------------------------------------------------
const auto kStart = std::chrono::steady_clock::now();
uint32_t ticksUs() {   // vrijlopende teller in microseconden (overlopen mag, zie Host::setClock)
  return (uint32_t)std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now() - kStart).count();
}
uint32_t nowMs() {     // milliseconden; overloopt na 49 dagen, net als op de Seed (de kern rekent met verschillen)
  return (uint32_t)std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now() - kStart).count();
}

// ---- "flash" in een bestand -----------------------------------------------------------------------------------------
class FileFlash : public ng::Flash {
 public:
  bool open(const std::string& path, size_t size) {
    path_ = path;
    mem_.assign(size, 0xFF);                  // gewist
    if (FILE* f = std::fopen(path.c_str(), "rb")) {
      const size_t n = std::fread(mem_.data(), 1, size, f);
      (void)n;                                // korter (of nieuw) bestand: de rest blijft gewist
      std::fclose(f);
    }
    f_ = std::fopen(path.c_str(), "r+b");
    if (!f_) f_ = std::fopen(path.c_str(), "w+b");
    if (!f_) return false;
    return put(0, size);
  }
  ~FileFlash() { if (f_) std::fclose(f_); }
  bool read(uint32_t off, uint8_t* dst, uint32_t n) override {
    if ((size_t)off + n > mem_.size()) return false;
    std::memcpy(dst, mem_.data() + off, n);
    return true;
  }
  bool erase(uint32_t off) override {
    off = off / kSector * kSector;
    if ((size_t)off + kSector > mem_.size()) return false;
    std::memset(mem_.data() + off, 0xFF, kSector);
    return put(off, kSector);
  }
  bool write(uint32_t off, const uint8_t* src, uint32_t n) override {
    if ((size_t)off + n > mem_.size()) return false;
    for (uint32_t i = 0; i < n; i++) mem_[off + i] &= src[i];   // zoals echte flash: alleen bits van 1 naar 0
    return put(off, n);
  }

 private:
  bool put(size_t off, size_t n) {
    return std::fseek(f_, (long)off, SEEK_SET) == 0 && std::fwrite(mem_.data() + off, 1, n, f_) == n && std::fflush(f_) == 0;
  }
  std::string path_;
  std::vector<uint8_t> mem_;
  FILE* f_ = nullptr;
};

// ---- WAV-opname (float32, stereo) -----------------------------------------------------------------------------------
class WavWriter {
 public:
  bool open(const std::string& path, uint32_t rate) {
    f_ = std::fopen(path.c_str(), "wb");
    if (!f_) return false;
    rate_ = rate;
    header();
    return true;
  }
  void add(const float* l, const float* r, size_t n) {   // audiodraad: alleen in het geheugen (de hoofddraad schrijft)
    std::lock_guard<std::mutex> lk(m_);
    for (size_t i = 0; i < n; i++) { pend_.push_back(l[i]); pend_.push_back(r[i]); }
  }
  void flush() {
    if (!f_) return;
    std::vector<float> v;
    { std::lock_guard<std::mutex> lk(m_); v.swap(pend_); }
    if (v.empty()) return;
    std::fwrite(v.data(), sizeof(float), v.size(), f_);
    frames_ += v.size() / 2;
  }
  void close() {
    if (!f_) return;
    flush();
    std::fseek(f_, 0, SEEK_SET);
    header();
    std::fclose(f_);
    f_ = nullptr;
  }
  bool active() const { return f_ != nullptr; }

 private:
  void header() {
    const uint32_t data = (uint32_t)(frames_ * 8);
    uint8_t h[44];
    auto w32 = [&](int at, uint32_t v) { for (int b = 0; b < 4; b++) h[at + b] = (uint8_t)(v >> (8 * b)); };
    auto w16 = [&](int at, uint16_t v) { h[at] = (uint8_t)v; h[at + 1] = (uint8_t)(v >> 8); };
    std::memcpy(h, "RIFF", 4); w32(4, 36 + data); std::memcpy(h + 8, "WAVEfmt ", 8);
    w32(16, 16); w16(20, 3); w16(22, 2); w32(24, rate_); w32(28, rate_ * 8); w16(32, 8); w16(34, 32);
    std::memcpy(h + 36, "data", 4); w32(40, data);
    std::fwrite(h, 1, sizeof h, f_);
  }
  FILE* f_ = nullptr;
  uint32_t rate_ = 48000;
  uint64_t frames_ = 0;
  std::mutex m_;
  std::vector<float> pend_;
};

// ---- de kern en zijn omgeving -----------------------------------------------------------------------------------------
ng::NodeGraph graph;
ng::Host host(graph);
std::mutex coreLock;                          // audio tegen hoofddraad (zie boven)
WavWriter wav;
std::atomic<bool> running(true);
std::atomic<bool> profOn(false);
bool quiet = false;

sock_t client = kNoSock;
bool announced = false;                       // de editor stuurde iets (de poortlijst die even kijkt, stuurt niets)
std::string outQ;                             // bytes voor de editor (alleen de hoofddraad)

bool editorWrite(const uint8_t* d, size_t n, void*) {
  if (client == kNoSock) return true;         // geen editor: weggooien (zoals USB zonder host)
  if (outQ.size() + n > kOutQMax) return false;
  outQ.append((const char*)d, n);
  return true;
}

void profiler(bool on) { profOn = on; }

// Een blok voor de kern: de audio-callback op de Daisy. in/out: per kanaal n samples (n <= kBlock).
float scratchOut[ng::kAudioOut][kBlock];
void runBlock(const float* inL, const float* inR, float* outL, float* outR, size_t n) {
  const float* in[ng::kAudioIn] = {inL, inR};   // 2..9: stilte
  float* out[ng::kAudioOut];
  for (int c = 0; c < ng::kAudioOut; c++) out[c] = scratchOut[c];
  out[0] = outL; out[1] = outR;
  {
    std::lock_guard<std::mutex> lk(coreLock);
    host.audio(in, out, n);
  }
  if (wav.active()) wav.add(outL, outR, n);
}

// Doorlopende stroom (geluidskaart) in blokken van kBlock knippen; deinterleave/interleave.
struct Blocker {
  float inL[kBlock] = {}, inR[kBlock] = {}, outL[kBlock] = {}, outR[kBlock] = {};
  void process(const float* in, uint32_t inCh, float* out, uint32_t outCh, size_t frames) {
    size_t done = 0;
    while (done < frames) {
      const size_t n = frames - done < kBlock ? frames - done : kBlock;
      for (size_t i = 0; i < n; i++) {
        inL[i] = in && inCh > 0 ? in[(done + i) * inCh] : 0.0f;
        inR[i] = in && inCh > 1 ? in[(done + i) * inCh + 1] : inL[i];
      }
      runBlock(in ? inL : nullptr, in ? inR : nullptr, outL, outR, n);
      for (size_t i = 0; i < n; i++) {
        float* o = out + (done + i) * outCh;
        o[0] = outL[i];
        if (outCh > 1) o[1] = outR[i];
        for (uint32_t c = 2; c < outCh; c++) o[c] = 0.0f;
      }
      done += n;
    }
  }
};
Blocker blocker;

// ---- audio: geluidskaart --------------------------------------------------------------------------------------------
#ifdef NG_PC_MINIAUDIO
ma_context maCtx;
ma_device maDev;
bool maCtxOk = false, maDevOk = false;

void maCallback(ma_device* dev, void* out, const void* in, ma_uint32 frames) {
  const bool duplex = dev->type == ma_device_type_duplex;
  blocker.process(duplex ? (const float*)in : nullptr, dev->capture.channels, (float*)out, dev->playback.channels, frames);
}

bool listDevices() {
  if (ma_context_init(nullptr, 0, nullptr, &maCtx) != MA_SUCCESS) { std::fprintf(stderr, "geen audiosysteem gevonden\n"); return false; }
  ma_device_info *pb, *cap;
  ma_uint32 npb, ncap;
  if (ma_context_get_devices(&maCtx, &pb, &npb, &cap, &ncap) != MA_SUCCESS) { ma_context_uninit(&maCtx); return false; }
  std::printf("audiosysteem: %s\nuitgangen (--out N):\n", ma_get_backend_name(maCtx.backend));
  for (ma_uint32 i = 0; i < npb; i++) std::printf("  %u  %s%s\n", i, pb[i].name, pb[i].isDefault ? "  (standaard)" : "");
  std::printf("ingangen (--in N):\n");
  for (ma_uint32 i = 0; i < ncap; i++) std::printf("  %u  %s%s\n", i, cap[i].name, cap[i].isDefault ? "  (standaard)" : "");
  ma_context_uninit(&maCtx);
  return true;
}

bool startSoundcard(const Options& o) {
  const ma_backend nullBackend[] = {ma_backend_null};
  if (ma_context_init(o.nullDevice ? nullBackend : nullptr, o.nullDevice ? 1 : 0, nullptr, &maCtx) != MA_SUCCESS) { std::fprintf(stderr, "geen audiosysteem gevonden\n"); return false; }
  maCtxOk = true;
  ma_device_info *pb, *cap;
  ma_uint32 npb, ncap;
  if (ma_context_get_devices(&maCtx, &pb, &npb, &cap, &ncap) != MA_SUCCESS) { npb = ncap = 0; pb = cap = nullptr; }
  if (o.outDev >= (int)npb || o.inDev >= (int)ncap) { std::fprintf(stderr, "dat apparaatnummer bestaat niet (zie --list-devices)\n"); return false; }
  for (int duplex = o.noInput ? 0 : 1; duplex >= 0; duplex--) {
    ma_device_config cfg = ma_device_config_init(duplex ? ma_device_type_duplex : ma_device_type_playback);
    cfg.sampleRate = o.rate;
    cfg.playback.format = ma_format_f32;
    cfg.playback.channels = 2;
    cfg.playback.pDeviceID = o.outDev >= 0 ? &pb[o.outDev].id : nullptr;
    cfg.capture.format = ma_format_f32;
    cfg.capture.channels = 2;
    cfg.capture.pDeviceID = o.inDev >= 0 ? &cap[o.inDev].id : nullptr;
    cfg.performanceProfile = ma_performance_profile_low_latency;
    cfg.dataCallback = maCallback;
    if (ma_device_init(&maCtx, &cfg, &maDev) == MA_SUCCESS) {
      maDevOk = true;
      if (ma_device_start(&maDev) != MA_SUCCESS) { std::fprintf(stderr, "de geluidskaart start niet\n"); return false; }
      if (!quiet)
        std::printf("audio: %s, uit: %s%s%s, %u Hz\n", ma_get_backend_name(maCtx.backend), maDev.playback.name,
                    duplex ? ", in: " : " (geen ingang)", duplex ? maDev.capture.name : "", maDev.sampleRate);
      return true;
    }
    if (duplex && !quiet) std::printf("audio: geen ingang beschikbaar, alleen een uitgang\n");
  }
  std::fprintf(stderr, "de geluidskaart gaat niet open (probeer --list-devices, of --audio none)\n");
  return false;
}

void stopSoundcard() {
  if (maDevOk) ma_device_uninit(&maDev);
  if (maCtxOk) ma_context_uninit(&maCtx);
}
#else
bool listDevices() { std::fprintf(stderr, "gebouwd zonder geluidskaart (miniaudio); alleen --audio none\n"); return false; }
bool startSoundcard(const Options&) { std::fprintf(stderr, "gebouwd zonder geluidskaart (miniaudio); start met --audio none\n"); return false; }
void stopSoundcard() {}
#endif

// ---- audio zonder geluidskaart: een klok -------------------------------------------------------------------------------
void clockThread(uint32_t rate) {
  float out[kBlock * 2];
  const auto period = std::chrono::duration<double>((double)kBlock / rate);
  auto next = std::chrono::steady_clock::now();
  while (running) {
    blocker.process(nullptr, 0, out, 2, kBlock);
    next += std::chrono::duration_cast<std::chrono::steady_clock::duration>(period);
    const auto now = std::chrono::steady_clock::now();
    if (next < now - std::chrono::milliseconds(100)) next = now;   // ver achter (bijv. de pc sliep): niet inhalen
    std::this_thread::sleep_until(next);
  }
}

// ---- profiler: de timer-interrupt van de Daisy ------------------------------------------------------------------------
void profilerThread() {
  while (running) {
    if (profOn) {
      graph.profileSample();
      std::this_thread::sleep_for(std::chrono::microseconds(50));   // ~20000x/s; de slaaptijd is onregelmatig, dat geeft niets
    } else {
      std::this_thread::sleep_for(std::chrono::milliseconds(5));
    }
  }
}

// ---- TCP ------------------------------------------------------------------------------------------------------------
sock_t listenOn(const Options& o) {
  sock_t s = socket(AF_INET, SOCK_STREAM, 0);
  if (s == kNoSock) return kNoSock;
  int one = 1;
#ifndef _WIN32
  setsockopt(s, SOL_SOCKET, SO_REUSEADDR, (const char*)&one, sizeof one);
#endif
  sockaddr_in a;
  std::memset(&a, 0, sizeof a);
  a.sin_family = AF_INET;
  a.sin_port = htons((uint16_t)o.port);
  if (inet_pton(AF_INET, o.bind.c_str(), &a.sin_addr) != 1) { std::fprintf(stderr, "--bind: geen IPv4-adres: %s\n", o.bind.c_str()); sockClose(s); return kNoSock; }
  if (bind(s, (sockaddr*)&a, sizeof a) != 0 || listen(s, 2) != 0) {
    std::fprintf(stderr, "poort %d is bezet (draait er al een PC-host?); kies een andere met --port\n", o.port);
    sockClose(s);
    return kNoSock;
  }
  sockNonBlock(s);
  return s;
}

void dropClient(const char* why) {
  if (client == kNoSock) return;
  sockClose(client);
  client = kNoSock;
  outQ.clear();
  if (!quiet && announced) std::printf("editor weg (%s)\n", why);
  announced = false;
}

// Een ronde van de hoofdlus: hooguit ~1 ms wachten op de editor, dan bytes naar de kern, poll, en verzenden.
void serviceNet(sock_t lst) {
  fd_set rd;
  FD_ZERO(&rd);
  FD_SET(lst, &rd);
  sock_t maxfd = lst;
  if (client != kNoSock) { FD_SET(client, &rd); if (client > maxfd) maxfd = client; }
  timeval tv = {0, 1000};
  const int r = select((int)maxfd + 1, &rd, nullptr, nullptr, &tv);
  uint8_t buf[4096];
  if (client != kNoSock && r > 0 && FD_ISSET(client, &rd)) {
    for (;;) {
      const int n = (int)recv(client, (char*)buf, sizeof buf, 0);
      if (n > 0) {
        if (!announced && !quiet) std::printf("editor verbonden\n");
        announced = true;
        host.rx(buf, (size_t)n);              // in de ring; host.loop() voert ze in (onder de mutex)
        if (n < (int)sizeof buf) break;
        continue;
      }
      if (n == 0) dropClient("verbinding gesloten");
      else if (!sockWouldBlock()) dropClient("leesfout");
      break;
    }
  }
  if (r > 0 && FD_ISSET(lst, &rd)) {
    sock_t c = accept(lst, nullptr, nullptr);
    if (c != kNoSock) {
      // een editor tegelijk: een tweede gaat meteen dicht. Behalve als de huidige nog niets stuurde: dat is de poortlijst die
      // even keek (een echte editor stuurt meteen RESET), en die maakt plaats.
      if (client != kNoSock && !announced) dropClient("vervangen");
      if (client != kNoSock) {
        sockClose(c);
      } else {
        sockNonBlock(c);
        int one = 1;
        setsockopt(c, IPPROTO_TCP, TCP_NODELAY, (const char*)&one, sizeof one);
        client = c;
      }
    }
  }
  {
    std::lock_guard<std::mutex> lk(coreLock);
    host.loop(nowMs());
  }
  while (client != kNoSock && !outQ.empty()) {
    const int n = (int)send(client, outQ.data(), (int)outQ.size(), 0);
    if (n > 0) { outQ.erase(0, (size_t)n); continue; }
    if (n < 0 && !sockWouldBlock()) dropClient("schrijffout");
    break;
  }
}

void onSignal(int) { running = false; }

}  // namespace

int main(int argc, char** argv) {
  Options o;
  if (!parseArgs(argc, argv, o)) return 2;
  quiet = o.quiet;
#ifdef _WIN32
  setvbuf(stdout, nullptr, _IONBF, 0);         // de Windows-CRT kent geen regelbuffer
#else
  setvbuf(stdout, nullptr, _IOLBF, 0);
#endif
  if (o.listDevices) return listDevices() ? 0 : 1;

#ifdef _WIN32
  WSADATA wsa;
  if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0) { std::fprintf(stderr, "winsock start niet\n"); return 1; }
#endif
  std::signal(SIGINT, onSignal);
  std::signal(SIGTERM, onSignal);

  // het geheugen van de pool: standaard zo groot als op de Seed (PONG meldt het de editor)
  std::vector<uint64_t> poolFast(o.poolFast / 8), poolBig(o.poolBig / 8 ? o.poolBig / 8 : 1);
  graph.init((float)o.rate);
  if (!graph.setPool(poolFast.data(), o.poolFast, poolBig.data(), o.poolBig)) { std::fprintf(stderr, "ongeldige poolgrootte\n"); return 1; }
  graph.setWriter(editorWrite);
  graph.setProfiler(profiler);
  host.setClock(ticksUs, 1);

  static FileFlash flash;
  static ng::FlashStore<kSector> store(flash, 0);
  if (!flash.open(o.store, 2 * ng::FlashStore<kSector>::kSlot)) { std::fprintf(stderr, "kan %s niet openen om in te bewaren\n", o.store.c_str()); return 1; }
  const bool loaded = store.begin(graph);

  if (!o.wav.empty() && !wav.open(o.wav, o.rate)) { std::fprintf(stderr, "kan %s niet schrijven\n", o.wav.c_str()); return 1; }

  sock_t lst = listenOn(o);
  if (lst == kNoSock) return 1;
  if (!quiet)
    std::printf("DaisyVizz PC-host (protocol %d): editor op %s:%d, %s %s\n", NG_PROTOCOL_VERSION, o.bind.c_str(), o.port,
                loaded ? "patch geladen uit" : "nog geen patch in", o.store.c_str());

  std::thread clk, prof(profilerThread);
  if (o.audio) {
    if (!startSoundcard(o)) { running = false; prof.join(); stopSoundcard(); sockClose(lst); return 1; }
  } else {
    clk = std::thread(clockThread, o.rate);
    if (!quiet) std::printf("audio: geen geluidskaart (klok), %u Hz\n", o.rate);
  }

  const uint32_t t0 = ticksUs();
  while (running) {
    serviceNet(lst);
    wav.flush();
    if (o.seconds > 0 && (ticksUs() - t0) / 1e6 >= o.seconds) running = false;
  }

  if (o.audio) stopSoundcard();
  if (clk.joinable()) clk.join();
  prof.join();
  wav.close();
  dropClient("host stopt");
  sockClose(lst);
#ifdef _WIN32
  WSACleanup();
#endif
  if (!quiet) std::printf("gestopt\n");
  return 0;
}
