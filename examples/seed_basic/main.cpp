// Voorbeeld: NodeGraph in een libDaisy-project (Daisy Seed).
//   - audio: 2 ingangen/2 uitgangen van de codec naar graph-kanaal 0/1; kanalen 2..9 zijn voor jouw eigen hardware (zie "UITBREIDEN")
//   - patchen: de node-editor op de PC praat via de USB-poort (CDC, de gewone Micro-USB van de Seed)
//   - MIDI: UART-MIDI (rx = D14, tx = D13 op de Seed) gaat door de graph; learn werkt vanuit de editor (toets L)
//   - bewaren: de graph blijft na uitzetten bewaard in de QSPI-flash
//
// LET OP: dit voorbeeld is niet op echte hardware getest; de API-namen van libDaisy kunnen per versie verschillen (zie de
// opmerkingen "libDaisy:"). De bibliotheek zelf (core/) is onafhankelijk van libDaisy en wel op de PC getest.
#include "daisy_seed.h"
#include "NodeGraph.h"

using namespace daisy;

static DaisySeed hw;
static MidiUartHandler midi;
static ng::NodeGraph graph;

// ---- USB-CDC: ontvangst komt in een interrupt binnen, dus eerst in een ringbuffer ------------------------------
static constexpr size_t kRx = 4096;
static uint8_t rxBuf[kRx];
static volatile size_t rxW = 0, rxR = 0;

static void UsbRx(uint8_t* buf, uint32_t* len) {
  for (uint32_t i = 0; i < *len; i++) {
    size_t n = (rxW + 1) % kRx;
    if (n != rxR) { rxBuf[rxW] = buf[i]; rxW = n; }
  }
}

static bool UsbWrite(const uint8_t* data, size_t len, void*) {
  // libDaisy: TransmitInternal geeft Result::OK als de bytes in de verzendbuffer staan; anders is USB bezig -> de kern probeert opnieuw.
  return hw.usb_handle.TransmitInternal(const_cast<uint8_t*>(data), len) == UsbHandle::Result::OK;
}

// ---- opslaan in QSPI-flash (libDaisy: PersistentStorage) ----------------------------------------------------------
struct Saved {
  uint32_t len;
  uint8_t data[ng::kBlobMax];
  bool operator!=(const Saved& o) const { return len != o.len || memcmp(data, o.data, sizeof data) != 0; }
};
static PersistentStorage<Saved> storage(hw.qspi);

static bool SaveBlob(const uint8_t* blob, size_t len, void*) {
  Saved& s = storage.GetSettings();
  s.len = (uint32_t)len;
  memcpy(s.data, blob, len);
  storage.Save();
  return true;
}

// ---- audio ---------------------------------------------------------------------------------------------------------------
static constexpr size_t kMaxBlock = 48;
static float extraOut[ng::kAudioOut][kMaxBlock];     // uitgangen 2..9: hier eindigen ze (sluit je eigen DAC/codec hier op aan)

static void AudioCallback(AudioHandle::InputBuffer in, AudioHandle::OutputBuffer out, size_t size) {
  const float* inp[ng::kAudioIn] = {in[0], in[1], nullptr};   // ingangen 2..9: stilte (of jouw eigen ADC-buffers)
  float* outp[ng::kAudioOut];
  for (int c = 0; c < ng::kAudioOut; c++) outp[c] = extraOut[c];
  outp[0] = out[0];
  outp[1] = out[1];
  // rekentijd van dit blok meten, zodat de editor het cpu-percentage kan tonen (graph.stats.max_load_us wordt na elk STATS-bericht gewist)
  const uint32_t t0 = System::GetUs();
  graph.process(inp, outp, size);
  const uint32_t us = System::GetUs() - t0;
  if (us > graph.stats.max_load_us) graph.stats.max_load_us = us > 65535 ? 65535 : (uint16_t)us;
}

int main() {
  hw.Init();
  hw.SetAudioBlockSize(kMaxBlock);

  // opgeslagen graph terugladen (voor de audio start)
  static Saved defaults = {};          // static: ca. 18 kB, past niet op de stack
  storage.Init(defaults);
  Saved& s = storage.GetSettings();
  graph.init(hw.AudioSampleRate());
  graph.setWriter(UsbWrite);
  graph.setSaver(SaveBlob);
  if (s.len > 0 && s.len <= sizeof s.data) graph.deserialize(s.data, s.len);

  hw.usb_handle.Init(UsbHandle::FS_INTERNAL);
  System::Delay(500);
  hw.usb_handle.SetReceiveCallback(UsbRx, UsbHandle::FS_INTERNAL);

  MidiUartHandler::Config midiCfg;
  midi.Init(midiCfg);
  midi.StartReceive();

  hw.StartAudio(AudioCallback);

  for (;;) {
    // 1. bytes van de PC (editor) naar de graph
    while (rxR != rxW) { graph.feed(rxBuf[rxR]); rxR = (rxR + 1) % kRx; }

    // 2. MIDI die jij ontvangt naar de graph (jij levert, hij geeft terug)
    midi.Listen();
    while (midi.HasEvents()) {
      MidiEvent ev = midi.PopEvent();
      if (ev.type <= PitchBend)                                // libDaisy: types 0..6 = status >> 4 minus 8
        graph.midiIn((uint8_t)(0x80 + (ev.type << 4) + ev.channel), ev.data[0], ev.data[1]);
    }
    //    en wat de graph aan MIDI maakt (midi.ccout / midi.noteout) naar de UART
    uint8_t msg[3];
    while (graph.midiOut(msg)) {
      size_t n = ((msg[0] & 0xF0) == 0xC0 || (msg[0] & 0xF0) == 0xD0) ? 2 : 3;
      midi.SendMessage(msg, n);
    }
    //    en sysex (midi.sysexout / midi.sysexoutbuf): een compleet bericht F0 ... F7
    static uint8_t sysex[ng::NodeGraph::kSysexMax];
    size_t sn;
    while ((sn = graph.sysexOut(sysex, sizeof(sysex))) > 0)
      midi.SendMessage(sysex, sn);

    // 3. waarden, dump, opslaan, statistieken naar de editor
    graph.poll(System::GetNow());
  }
}
