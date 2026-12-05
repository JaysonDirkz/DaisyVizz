// DaisyVizz: de DaisySP-objecten van Electrosmith als nodes. Zie NodeGraphDaisySP.h.
//
// Alleen met -DNG_DAISYSP (en DaisySP in het include-pad); anders is dit bestand leeg.
// Geen heap en geen statische constructors: elk type heeft een ruwe, uitgelijnde opslag voor NG_MAX_DSP_* instanties en een
// instantie wordt met placement-new gebouwd als hij (her)start. Zo mag de opslag in de SDRAM staan, die pas na hw.Init() bruikbaar is.
//
// Elke wrapper roept een setter alleen aan als zijn ingang veranderd is (setters als Svf::SetFreq rekenen coefficienten uit),
// en een trigger-ingang reageert op de stijgende flank (van <= 0 naar > 0).
#ifdef NG_DAISYSP

#include "NodeGraphDaisySP.h"

#include <math.h>
#include <new>

#include "daisysp.h"

using namespace daisysp;

// grote objecten (delays, chorus, phaser, ...) in de SDRAM, net als de buffers (zelfde sectie als DSY_SDRAM_BSS uit libDaisy)
#if (defined(NG_POOL_SDRAM) || defined(NG_DSP_SDRAM)) && !defined(NG_DSP_BIG_ATTR)
#define NG_DSP_BIG_ATTR __attribute__((section(".sdram_bss")))
#endif
#ifndef NG_DSP_BIG_ATTR
#define NG_DSP_BIG_ATTR
#endif
#ifndef NG_DSP_SMALL_ATTR
#define NG_DSP_SMALL_ATTR
#endif

namespace ng {
namespace dsp {
namespace {

inline int toInt(float x, int lo, int hi) {           // afgerond en begrensd; NaN geeft lo
  if (!(x >= (float)lo)) return lo;
  if (x >= (float)hi) return hi;
  return (int)(x + 0.5f);
}
inline bool on(float x) { return x > 0.0f; }

// onthoudt de laatst gebruikte waarde van N ingangen; chg() is true bij de eerste keer na init en bij elke verandering
template <int N>
struct Cache {
  float c[N];
  uint32_t fresh;
  void clear() { fresh = 0xFFFFFFFFu; for (int i = 0; i < N; i++) c[i] = 0.0f; }
  bool chg(const float* in, int k) {
    if (!(fresh & (1u << k)) && c[k] == in[k]) return false;
    c[k] = in[k];
    fresh &= ~(1u << k);
    return true;
  }
};

struct Edge {                                        // stijgende flank
  float prev;
  bool rise(float x) { bool r = on(x) && !on(prev); prev = x; return r; }
};

// ---- synthese ----------------------------------------------------------------------------------------------------
struct WOsc : Cache<4> {
  Oscillator o; Edge e;
  void init(float sr, Buf) { o.Init(sr); clear(); e.prev = 0.0f; }
  void run(const float* in, float* out) {
    if (chg(in, 0)) o.SetFreq(in[0]);
    if (chg(in, 1)) o.SetAmp(in[1]);
    if (chg(in, 2)) o.SetWaveform((uint8_t)toInt(in[2], 0, Oscillator::WAVE_LAST - 1));
    if (chg(in, 3)) o.SetPw(in[3]);
    if (e.rise(in[4])) o.Reset();
    out[0] = o.Process();
  }
};

struct WFm2 : Cache<3> {
  Fm2 o;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  void run(const float* in, float* out) {
    if (chg(in, 0)) o.SetFrequency(in[0]);
    if (chg(in, 1)) o.SetRatio(in[1]);
    if (chg(in, 2)) o.SetIndex(in[2]);
    out[0] = o.Process();
  }
};

struct WFormant : Cache<3> {
  FormantOscillator o;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  void run(const float* in, float* out) {
    if (chg(in, 0)) o.SetCarrierFreq(in[0]);
    if (chg(in, 1)) o.SetFormantFreq(in[1]);
    if (chg(in, 2)) o.SetPhaseShift(in[2]);
    out[0] = o.Process();
  }
};

struct WHarm : Cache<10> {
  HarmonicOscillator<8> o;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  void run(const float* in, float* out) {
    if (chg(in, 0)) o.SetFreq(in[0]);
    if (chg(in, 1)) o.SetFirstHarmIdx(toInt(in[1], 1, 64));
    for (int k = 0; k < 8; k++)
      if (chg(in, 2 + k)) o.SetSingleAmp(in[2 + k], k);
    out[0] = o.Process();
  }
};

struct WOscBank : Cache<9> {
  OscillatorBank o;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  void run(const float* in, float* out) {
    if (chg(in, 0)) o.SetFreq(in[0]);
    if (chg(in, 1)) o.SetGain(in[1]);
    for (int k = 0; k < 7; k++)
      if (chg(in, 2 + k)) o.SetSingleAmp(in[2 + k], k);
    out[0] = o.Process();
  }
};

struct WVarSaw : Cache<3> {
  VariableSawOscillator o;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  void run(const float* in, float* out) {
    if (chg(in, 0)) o.SetFreq(in[0]);
    if (chg(in, 1)) o.SetPW(in[1]);
    if (chg(in, 2)) o.SetWaveshape(in[2]);
    out[0] = o.Process();
  }
};

struct WVarShape : Cache<5> {
  VariableShapeOscillator o;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  void run(const float* in, float* out) {
    if (chg(in, 0)) o.SetFreq(in[0]);
    if (chg(in, 1)) o.SetPW(in[1]);
    if (chg(in, 2)) o.SetWaveshape(in[2]);
    if (chg(in, 3)) o.SetSyncFreq(in[3]);
    if (chg(in, 4)) o.SetSync(in[4] != 0.0f);
    out[0] = o.Process();
  }
};

struct WVosim : Cache<4> {
  VosimOscillator o;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  void run(const float* in, float* out) {
    if (chg(in, 0)) o.SetFreq(in[0]);
    if (chg(in, 1)) o.SetForm1Freq(in[1]);
    if (chg(in, 2)) o.SetForm2Freq(in[2]);
    if (chg(in, 3)) o.SetShape(in[3]);
    out[0] = o.Process();
  }
};

struct WZosc : Cache<4> {
  ZOscillator o;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  void run(const float* in, float* out) {
    if (chg(in, 0)) o.SetFreq(in[0]);
    if (chg(in, 1)) o.SetFormantFreq(in[1]);
    if (chg(in, 2)) o.SetShape(in[2]);
    if (chg(in, 3)) o.SetMode(in[3]);
    out[0] = o.Process();
  }
};

struct WGrainlet : Cache<4> {
  GrainletOscillator o;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  void run(const float* in, float* out) {
    if (chg(in, 0)) o.SetFreq(in[0]);
    if (chg(in, 1)) o.SetFormantFreq(in[1]);
    if (chg(in, 2)) o.SetShape(in[2]);
    if (chg(in, 3)) o.SetBleed(in[3]);
    out[0] = o.Process();
  }
};

// ---- envelopes en besturing ---------------------------------------------------------------------------------------
struct WAdsr : Cache<5> {
  Adsr o;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  void run(const float* in, float* out) {
    if (chg(in, 1)) o.SetAttackTime(in[1]);
    if (chg(in, 2)) o.SetDecayTime(in[2]);
    if (chg(in, 3)) o.SetSustainLevel(in[3]);
    if (chg(in, 4)) o.SetReleaseTime(in[4]);
    out[0] = o.Process(on(in[0]));
  }
};

struct WAdEnv : Cache<6> {
  AdEnv o; Edge e;
  void init(float sr, Buf) { o.Init(sr); clear(); e.prev = 0.0f; }
  void run(const float* in, float* out) {
    if (chg(in, 1)) o.SetTime(ADENV_SEG_ATTACK, in[1]);
    if (chg(in, 2)) o.SetTime(ADENV_SEG_DECAY, in[2]);
    if (chg(in, 3)) o.SetCurve(in[3]);
    if (chg(in, 4)) o.SetMin(in[4]);
    if (chg(in, 5)) o.SetMax(in[5]);
    if (e.rise(in[0])) o.Trigger();
    out[0] = o.Process();
  }
};

struct WMetro : Cache<1> {
  Metro o;
  void init(float sr, Buf) { o.Init(2.0f, sr); clear(); }
  void run(const float* in, float* out) {
    if (chg(in, 0)) o.SetFreq(in[0]);
    out[0] = o.Process() ? 1.0f : 0.0f;
  }
};

struct WMaytrig {
  Maytrig o; Edge e; bool pass;
  void init(float, Buf) { e.prev = 0.0f; pass = false; }
  void run(const float* in, float* out) {
    if (e.rise(in[0])) pass = o.Process(in[1]) != 0.0f;   // de beslissing geldt voor deze hele gate
    out[0] = (pass && on(in[0])) ? in[0] : 0.0f;
  }
};

struct WSampleHold {
  SampleHold o;
  void init(float, Buf) {}
  void run(const float* in, float* out) {
    out[0] = o.Process(on(in[0]), in[1], in[2] >= 0.5f ? SampleHold::MODE_TRACK_HOLD : SampleHold::MODE_SAMPLE_HOLD);
  }
};

struct WSmoothRand : Cache<1> {
  SmoothRandomGenerator o;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  void run(const float* in, float* out) {
    if (chg(in, 0)) o.SetFreq(in[0]);
    out[0] = o.Process();
  }
};

// ---- drums: [trig, freq, ...] -----------------------------------------------------------------------------------------
struct WBassDrum : Cache<8> {
  AnalogBassDrum o; Edge e;
  void init(float sr, Buf) { o.Init(sr); clear(); e.prev = 0.0f; }
  void run(const float* in, float* out) {
    if (chg(in, 1)) o.SetFreq(in[1]);
    if (chg(in, 2)) o.SetTone(in[2]);
    if (chg(in, 3)) o.SetDecay(in[3]);
    if (chg(in, 4)) o.SetAccent(in[4]);
    if (chg(in, 5)) o.SetAttackFmAmount(in[5]);
    if (chg(in, 6)) o.SetSelfFmAmount(in[6]);
    if (chg(in, 7)) o.SetSustain(in[7] != 0.0f);
    out[0] = o.Process(e.rise(in[0]));
  }
};

struct WSnare : Cache<7> {
  AnalogSnareDrum o; Edge e;
  void init(float sr, Buf) { o.Init(sr); clear(); e.prev = 0.0f; }
  void run(const float* in, float* out) {
    if (chg(in, 1)) o.SetFreq(in[1]);
    if (chg(in, 2)) o.SetTone(in[2]);
    if (chg(in, 3)) o.SetDecay(in[3]);
    if (chg(in, 4)) o.SetAccent(in[4]);
    if (chg(in, 5)) o.SetSnappy(in[5]);
    if (chg(in, 6)) o.SetSustain(in[6] != 0.0f);
    out[0] = o.Process(e.rise(in[0]));
  }
};

struct WSynthBd : Cache<9> {
  SyntheticBassDrum o; Edge e;
  void init(float sr, Buf) { o.Init(sr); clear(); e.prev = 0.0f; }
  void run(const float* in, float* out) {
    if (chg(in, 1)) o.SetFreq(in[1]);
    if (chg(in, 2)) o.SetTone(in[2]);
    if (chg(in, 3)) o.SetDecay(in[3]);
    if (chg(in, 4)) o.SetAccent(in[4]);
    if (chg(in, 5)) o.SetDirtiness(in[5]);
    if (chg(in, 6)) o.SetFmEnvelopeAmount(in[6]);
    if (chg(in, 7)) o.SetFmEnvelopeDecay(in[7]);
    if (chg(in, 8)) o.SetSustain(in[8] != 0.0f);
    out[0] = o.Process(e.rise(in[0]));
  }
};

struct WSynthSd : Cache<7> {
  SyntheticSnareDrum o; Edge e;
  void init(float sr, Buf) { o.Init(sr); clear(); e.prev = 0.0f; }
  void run(const float* in, float* out) {
    if (chg(in, 1)) o.SetFreq(in[1]);
    if (chg(in, 2)) o.SetFmAmount(in[2]);
    if (chg(in, 3)) o.SetDecay(in[3]);
    if (chg(in, 4)) o.SetAccent(in[4]);
    if (chg(in, 5)) o.SetSnappy(in[5]);
    if (chg(in, 6)) o.SetSustain(in[6] != 0.0f);
    out[0] = o.Process(e.rise(in[0]));
  }
};

template <class H>
struct WHat : Cache<7> {
  H o; Edge e;
  void init(float sr, Buf) { o.Init(sr); this->clear(); e.prev = 0.0f; }
  void run(const float* in, float* out) {
    if (this->chg(in, 1)) o.SetFreq(in[1]);
    if (this->chg(in, 2)) o.SetTone(in[2]);
    if (this->chg(in, 3)) o.SetDecay(in[3]);
    if (this->chg(in, 4)) o.SetAccent(in[4]);
    if (this->chg(in, 5)) o.SetNoisiness(in[5]);
    if (this->chg(in, 6)) o.SetSustain(in[6] != 0.0f);
    out[0] = o.Process(e.rise(in[0]));
  }
};
typedef WHat<HiHat<SquareNoise, LinearVCA, true> > WHiHat;
typedef WHat<HiHat<RingModNoise, SwingVCA, true> > WHiHatRing;

// ---- effecten: [in, ...] --------------------------------------------------------------------------------------------
struct WAutowah : Cache<4> {
  Autowah o;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  void run(const float* in, float* out) {
    if (chg(in, 1)) o.SetWah(in[1]);
    if (chg(in, 2)) o.SetLevel(in[2]);
    if (chg(in, 3)) o.SetDryWet(in[3]);
    out[0] = o.Process(in[0]);
  }
};

struct WChorus : Cache<6> {
  Chorus o;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  void run(const float* in, float* out) {
    if (chg(in, 1)) o.SetLfoFreq(in[1]);
    if (chg(in, 2)) o.SetLfoDepth(in[2]);
    if (chg(in, 3)) o.SetDelay(in[3]);
    if (chg(in, 4)) o.SetFeedback(in[4]);
    if (chg(in, 5)) o.SetPan(0.5f - 0.5f * in[5], 0.5f + 0.5f * in[5]);
    o.Process(in[0]);
    out[0] = o.GetLeft();
    out[1] = o.GetRight();
  }
};

struct WDecimator : Cache<4> {
  Decimator o;
  void init(float, Buf) { o.Init(); clear(); }
  void run(const float* in, float* out) {
    if (chg(in, 1)) o.SetDownsampleFactor(in[1]);
    if (chg(in, 2)) o.SetBitcrushFactor(in[2]);
    if (chg(in, 3)) o.SetSmoothCrushing(in[3] != 0.0f);
    out[0] = o.Process(in[0]);
  }
};

struct WFlanger : Cache<5> {
  Flanger o;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  void run(const float* in, float* out) {
    if (chg(in, 1)) o.SetLfoFreq(in[1]);
    if (chg(in, 2)) o.SetLfoDepth(in[2]);
    if (chg(in, 3)) o.SetDelay(in[3]);
    if (chg(in, 4)) o.SetFeedback(in[4]);
    out[0] = o.Process(in[0]);
  }
};

struct WOverdrive : Cache<2> {
  Overdrive o;
  void init(float, Buf) { o.Init(); clear(); }
  void run(const float* in, float* out) {
    if (chg(in, 1)) o.SetDrive(in[1]);
    out[0] = o.Process(in[0]);
  }
};

struct WPhaser : Cache<6> {
  Phaser o;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  void run(const float* in, float* out) {
    if (chg(in, 1)) o.SetLfoFreq(in[1]);
    if (chg(in, 2)) o.SetLfoDepth(in[2]);
    if (chg(in, 3)) o.SetFreq(in[3]);
    if (chg(in, 4)) o.SetFeedback(in[4]);
    if (chg(in, 5)) o.SetPoles(toInt(in[5], 1, 8));
    out[0] = o.Process(in[0]);
  }
};

struct WPitchShift : Cache<4> {
  PitchShifter o;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  void run(const float* in, float* out) {
    if (chg(in, 1)) o.SetTransposition(in[1]);
    if (chg(in, 2)) o.SetDelSize((uint32_t)toInt(in[2], 64, 16384));
    if (chg(in, 3)) o.SetFun(in[3]);
    out[0] = o.Process(in[0]);
  }
};

struct WSrr : Cache<2> {
  SampleRateReducer o;
  void init(float, Buf) { o.Init(); clear(); }
  void run(const float* in, float* out) {
    if (chg(in, 1)) o.SetFreq(in[1]);
    out[0] = o.Process(in[0]);
  }
};

struct WTremolo : Cache<4> {
  Tremolo o;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  void run(const float* in, float* out) {
    if (chg(in, 1)) o.SetFreq(in[1]);
    if (chg(in, 2)) o.SetDepth(in[2]);
    if (chg(in, 3)) o.SetWaveform(toInt(in[3], 0, Oscillator::WAVE_LAST - 1));
    out[0] = o.Process(in[0]);
  }
};

struct WWavefolder : Cache<3> {
  Wavefolder o;
  void init(float, Buf) { o.Init(); clear(); }
  void run(const float* in, float* out) {
    if (chg(in, 1)) o.SetGain(in[1]);
    if (chg(in, 2)) o.SetOffset(in[2]);
    out[0] = o.Process(in[0]);
  }
};

// ---- filters ------------------------------------------------------------------------------------------------------
struct WSvf : Cache<4> {
  Svf o;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  void run(const float* in, float* out) {
    if (chg(in, 1)) o.SetFreq(in[1]);
    if (chg(in, 2)) o.SetRes(in[2]);
    if (chg(in, 3)) o.SetDrive(in[3]);
    o.Process(in[0]);
    out[0] = o.Low(); out[1] = o.High(); out[2] = o.Band(); out[3] = o.Notch(); out[4] = o.Peak();
  }
};

struct WLadder : Cache<6> {
  LadderFilter o;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  void run(const float* in, float* out) {
    if (chg(in, 1)) o.SetFreq(in[1]);
    if (chg(in, 2)) o.SetRes(in[2]);
    if (chg(in, 3)) o.SetFilterMode((LadderFilter::FilterMode)toInt(in[3], 0, 5));
    if (chg(in, 4)) o.SetInputDrive(in[4]);
    if (chg(in, 5)) o.SetPassbandGain(in[5]);
    out[0] = o.Process(in[0]);
  }
};

struct WOnePole : Cache<3> {
  OnePole o; float invSr;
  void init(float sr, Buf) { o.Init(); clear(); invSr = 1.0f / sr; }
  void run(const float* in, float* out) {
    if (chg(in, 1)) o.SetFrequency(fmaxf(in[1], 0.0f) * invSr);
    if (chg(in, 2)) o.SetFilterMode(in[2] >= 0.5f ? OnePole::FILTER_MODE_HIGH_PASS : OnePole::FILTER_MODE_LOW_PASS);
    out[0] = o.Process(in[0]);
  }
};

struct WSoap : Cache<3> {
  Soap o;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  void run(const float* in, float* out) {
    if (chg(in, 1)) o.SetCenterFreq(in[1]);
    if (chg(in, 2)) o.SetFilterBandwidth(in[2]);
    o.Process(in[0]);
    out[0] = o.Bandpass(); out[1] = o.Bandreject();
  }
};

struct WDcBlock {
  DcBlock o;
  void init(float sr, Buf) { o.Init(sr); }
  void run(const float* in, float* out) { out[0] = o.Process(in[0]); }
};

// ---- ruis ---------------------------------------------------------------------------------------------------------
struct WClockedNoise : Cache<1> {
  ClockedNoise o; Edge e;
  void init(float sr, Buf) { o.Init(sr); clear(); e.prev = 0.0f; }
  void run(const float* in, float* out) {
    if (chg(in, 0)) o.SetFreq(in[0]);
    if (e.rise(in[1])) o.Sync();
    out[0] = o.Process();
  }
};

struct WDust : Cache<1> {
  Dust o;
  void init(float, Buf) { o.Init(); clear(); }
  void run(const float* in, float* out) {
    if (chg(in, 0)) o.SetDensity(in[0]);
    out[0] = o.Process();
  }
};

struct WFractal : Cache<2> {
  FractalRandomGenerator<ClockedNoise, 5> o;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  void run(const float* in, float* out) {
    if (chg(in, 0)) o.SetFreq(in[0]);
    if (chg(in, 1)) o.SetColor(in[1]);
    out[0] = o.Process();
  }
};

struct WParticle : Cache<6> {
  Particle o; Edge e;
  void init(float sr, Buf) { o.Init(sr); clear(); e.prev = 0.0f; }
  void run(const float* in, float* out) {
    if (chg(in, 0)) o.SetFreq(in[0]);
    if (chg(in, 1)) o.SetResonance(in[1]);
    if (chg(in, 2)) o.SetRandomFreq(in[2]);
    if (chg(in, 3)) o.SetDensity(in[3]);
    if (chg(in, 4)) o.SetGain(in[4]);
    if (chg(in, 5)) o.SetSpread(in[5]);
    o.SetSync(e.rise(in[6]));
    out[0] = o.Process();
    out[1] = o.GetNoise();
  }
};

// ---- physical modeling --------------------------------------------------------------------------------------------
struct WString : Cache<5> {
  String o;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  void run(const float* in, float* out) {
    if (chg(in, 1)) o.SetFreq(in[1]);
    if (chg(in, 2)) o.SetNonLinearity(in[2]);
    if (chg(in, 3)) o.SetBrightness(in[3]);
    if (chg(in, 4)) o.SetDamping(in[4]);
    out[0] = o.Process(in[0]);
  }
};

struct WDrip : Cache<2> {
  Drip o; Edge e; float sr;
  void init(float s, Buf) { sr = s; clear(); e.prev = 0.0f; o.Init(sr, 0.01f); }
  void run(const float* in, float* out) {
    if (chg(in, 1)) o.Init(sr, fmaxf(in[1], 0.0001f));   // dettack is een init-parameter
    out[0] = o.Process(e.rise(in[0]));
  }
};

template <class V>
struct WVoice : Cache<7> {                          // ModalVoice / StringVoice: [trig, freq, accent, structure, brightness, damping, sustain]
  V o; Edge e;
  void init(float sr, Buf) { o.Init(sr); this->clear(); e.prev = 0.0f; }
  void run(const float* in, float* out) {
    if (this->chg(in, 1)) o.SetFreq(in[1]);
    if (this->chg(in, 2)) o.SetAccent(in[2]);
    if (this->chg(in, 3)) o.SetStructure(in[3]);
    if (this->chg(in, 4)) o.SetBrightness(in[4]);
    if (this->chg(in, 5)) o.SetDamping(in[5]);
    if (this->chg(in, 6)) o.SetSustain(in[6] != 0.0f);
    out[0] = o.Process(e.rise(in[0]));
    out[1] = o.GetAux();
  }
};
typedef WVoice<ModalVoice> WModal;
typedef WVoice<StringVoice> WStringVoice;

struct WResonator : Cache<6> {
  Resonator o; float sr;
  void init(float s, Buf) { sr = s; clear(); o.Init(0.5f, 24, sr); }
  void run(const float* in, float* out) {
    if (chg(in, 5)) {                                // position is een init-parameter: opnieuw beginnen, alle setters opnieuw
      o.Init(fminf(fmaxf(in[5], 0.0f), 1.0f), 24, sr);
      fresh = 0xFFFFFFFFu & ~(1u << 5);
    }
    if (chg(in, 1)) o.SetFreq(in[1]);
    if (chg(in, 2)) o.SetStructure(in[2]);
    if (chg(in, 3)) o.SetBrightness(in[3]);
    if (chg(in, 4)) o.SetDamping(in[4]);
    out[0] = o.Process(in[0]);
  }
};

// ---- tijd en samples ----------------------------------------------------------------------------------------------
static const size_t kDelayMax = 96000;               // 2 s bij 48 kHz; 384 kB per instantie
struct WDelay : Cache<2> {
  DelayLine<float, kDelayMax> o;
  void init(float, Buf) { o.Init(); clear(); }
  void run(const float* in, float* out) {
    if (chg(in, 1)) {
      float t = in[1];
      o.SetDelay(t >= 1.0f ? (t <= (float)(kDelayMax - 1) ? t : (float)(kDelayMax - 1)) : 1.0f);
    }
    float y = o.Read();
    o.Write(in[0] + in[2] * y);
    out[0] = y;
  }
};

struct WLooper : Cache<6> {
  Looper o; Edge rec, clr; bool ok;
  void init(float, Buf b) {
    ok = b.mem && b.size > 1;
    if (ok) o.Init(b.mem, b.size);                   // wist de buffer
    clear(); rec.prev = clr.prev = 0.0f;
  }
  void run(const float* in, float* out) {
    if (!ok) { out[0] = 0.0f; return; }
    if (chg(in, 2)) o.SetMode((Looper::Mode)toInt(in[2], 0, 3));
    if (chg(in, 3)) o.SetReverse(in[3] != 0.0f);
    if (chg(in, 4)) o.SetHalfSpeed(in[4] != 0.0f);
    if (clr.rise(in[5])) o.Clear();
    if (rec.rise(in[1])) o.TrigRecord();
    out[0] = o.Process(in[0]);
  }
};

struct WGranular {
  GranularPlayer o; bool ok;
  void init(float sr, Buf b) { ok = b.mem && b.size > 1; if (ok) o.Init(b.mem, (int)b.size, sr); }
  void run(const float* in, float* out) {
    out[0] = ok ? o.Process(in[0], in[1], fmaxf(in[2], 1.0f)) : 0.0f;
  }
};

// ---- dynamiek ----------------------------------------------------------------------------------------------------
struct WXfade : Cache<4> {
  CrossFade o;
  void init(float, Buf) { o.Init(); clear(); }
  void run(const float* in, float* out) {
    if (chg(in, 2)) o.SetPos(fminf(fmaxf(in[2], 0.0f), 1.0f));
    if (chg(in, 3)) o.SetCurve((uint8_t)toInt(in[3], 0, CROSSFADE_LAST - 1));
    float a = in[0], b = in[1];
    out[0] = o.Process(a, b);
  }
};

struct WLimiter {
  Limiter o;
  void init(float, Buf) { o.Init(); }
  void run(const float* in, float* out) {
    float x = in[0];
    o.ProcessBlock(&x, 1, in[1]);                   // per sample: een blok van 1
    out[0] = x;
  }
};

// ---- tabel ----------------------------------------------------------------------------------------------------------
// X(cname, wrapper, SMALL/BIG): in dezelfde volgorde als in shared/nodes.json (gecontroleerd door de static_assert hieronder)
#define NG_DSP_LIST(X)                                                                                   \
  X(DSP_OSC, WOsc, SMALL) X(DSP_FM2, WFm2, SMALL) X(DSP_FORMANT, WFormant, SMALL) X(DSP_HARM, WHarm, SMALL) \
  X(DSP_OSCBANK, WOscBank, SMALL) X(DSP_VARSAW, WVarSaw, SMALL) X(DSP_VARSHAPE, WVarShape, SMALL)          \
  X(DSP_VOSIM, WVosim, SMALL) X(DSP_ZOSC, WZosc, SMALL) X(DSP_GRAINLET, WGrainlet, SMALL)                  \
  X(DSP_ADSR, WAdsr, SMALL) X(DSP_ADENV, WAdEnv, SMALL) X(DSP_METRO, WMetro, SMALL)                         \
  X(DSP_MAYTRIG, WMaytrig, SMALL) X(DSP_SAMPLEHOLD, WSampleHold, SMALL) X(DSP_SMOOTHRAND, WSmoothRand, SMALL) \
  X(DSP_BASSDRUM, WBassDrum, SMALL) X(DSP_SNARE, WSnare, SMALL) X(DSP_SYNTHBD, WSynthBd, SMALL)             \
  X(DSP_SYNTHSD, WSynthSd, SMALL) X(DSP_HIHAT, WHiHat, SMALL) X(DSP_HIHAT_RING, WHiHatRing, SMALL)          \
  X(DSP_AUTOWAH, WAutowah, SMALL) X(DSP_CHORUS, WChorus, BIG) X(DSP_DECIMATOR, WDecimator, SMALL)           \
  X(DSP_FLANGER, WFlanger, BIG) X(DSP_OVERDRIVE, WOverdrive, SMALL) X(DSP_PHASER, WPhaser, BIG)             \
  X(DSP_PITCHSHIFT, WPitchShift, BIG) X(DSP_SRR, WSrr, SMALL) X(DSP_TREMOLO, WTremolo, SMALL)              \
  X(DSP_WAVEFOLDER, WWavefolder, SMALL) X(DSP_SVF, WSvf, SMALL) X(DSP_LADDER, WLadder, SMALL)               \
  X(DSP_ONEPOLE, WOnePole, SMALL) X(DSP_SOAP, WSoap, SMALL) X(DSP_DCBLOCK, WDcBlock, SMALL)                 \
  X(DSP_CLOCKEDNOISE, WClockedNoise, SMALL) X(DSP_DUST, WDust, SMALL) X(DSP_FRACTAL, WFractal, SMALL)       \
  X(DSP_PARTICLE, WParticle, SMALL) X(DSP_STRING, WString, BIG) X(DSP_DRIP, WDrip, SMALL)                   \
  X(DSP_MODAL, WModal, SMALL) X(DSP_RESONATOR, WResonator, SMALL) X(DSP_STRINGVOICE, WStringVoice, BIG)     \
  X(DSP_DELAY, WDelay, BIG) X(DSP_LOOPER, WLooper, SMALL) X(DSP_GRANULAR, WGranular, BIG)                \
  X(DSP_XFADE, WXfade, SMALL) X(DSP_LIMITER, WLimiter, SMALL)

#define NG_ATTR_SMALL NG_DSP_SMALL_ATTR
#define NG_ATTR_BIG NG_DSP_BIG_ATTR
#define NG_ISBIG_SMALL false
#define NG_ISBIG_BIG true

// opslag per type: ruwe bytes, geen constructors (de SDRAM is bij het opstarten nog niet bruikbaar)
#define NG_STORE(C, W, WHERE) alignas(8) static uint8_t mem_##C[NG_MAX_##C * sizeof(W)] NG_ATTR_##WHERE;
NG_DSP_LIST(NG_STORE)
#undef NG_STORE

template <class W> void initT(void* p, float sr, Buf b) { (new (p) W())->init(sr, b); }
template <class W> void runT(void* p, const float* in, float* out) { static_cast<W*>(p)->run(in, out); }

struct Entry {
  uint8_t op;
  bool big;
  uint8_t* mem;
  size_t size;
  void (*init)(void*, float, Buf);
  void (*run)(void*, const float*, float*);
};

#define NG_ENTRY(C, W, WHERE) {NG_##C, NG_ISBIG_##WHERE, mem_##C, sizeof(W), &initT<W>, &runT<W>},
const Entry kTable[] = {NG_DSP_LIST(NG_ENTRY)};
#undef NG_ENTRY
const int kCount = (int)(sizeof kTable / sizeof kTable[0]);

#define NG_OPS(C, W, WHERE) NG_##C,
constexpr uint8_t kOps[] = {NG_DSP_LIST(NG_OPS)};
#undef NG_OPS
constexpr bool inOrder(int i) { return i >= (int)sizeof kOps || (kOps[i] == NG_DSP_FIRST + i && inOrder(i + 1)); }
static_assert(inOrder(0) && sizeof kOps == NG_NTYPES - NG_DSP_FIRST, "NG_DSP_LIST moet alle DaisySP-nodes uit nodes.json bevatten, in dezelfde volgorde");

}  // namespace

void init(uint8_t op, uint8_t slot, float sampleRate, Buf buf) {
  if (op < NG_DSP_FIRST || op >= NG_NTYPES || slot >= NG_DSP_MAX[op]) return;
  const Entry& e = kTable[op - NG_DSP_FIRST];
  e.init(e.mem + (size_t)slot * e.size, sampleRate, buf);
}

void process(uint8_t op, uint8_t slot, const float* in, float* out) {
  const Entry& e = kTable[op - NG_DSP_FIRST];           // validate() heeft op en slot al gecontroleerd
  e.run(e.mem + (size_t)slot * e.size, in, out);
}

size_t memoryUsed(bool big) {
  size_t n = 0;
  for (int i = 0; i < kCount; i++)
    if (kTable[i].big == big) n += kTable[i].size * NG_DSP_MAX[kTable[i].op];
  return n;
}

}  // namespace dsp
}  // namespace ng

#endif  // NG_DAISYSP
