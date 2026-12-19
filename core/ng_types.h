// GENERATED door tools/gen_header.py uit shared/nodes.json - niet met de hand bewerken
#pragma once
#include <stdint.h>

#define NG_PROTOCOL_VERSION 26
#define NG_DEFAULT_SAMPLE_RATE 48000
#define NG_REPORT_HZ 1000
#define NG_MAX_CELLS 2048
#define NG_OUT_CELLS 1024
#define NG_MAX_PROG 4096
#define NG_META_BYTES 16384
// standaardgrootte van de geheugenpool (bytes): snel deel (intern RAM, begint met de cellen) en groot deel (SDRAM, met NG_POOL_SDRAM)
#define NG_POOL_FAST_DEFAULT 49152u
#define NG_POOL_BIG_DEFAULT 62885864u
#define NG_NBUF 16
// blokuitvoering: tijdelijke buffers (ingangsadres NG_TMP_ADDR + id, uitgang in de ob-byte) van NG_BLOCK_MAX samples;
// process() rekent in stukken van hooguit NG_BLOCK_MAX samples
#define NG_TMP_BUFS 32
#define NG_BLOCK_MAX 48
#define NG_TMP_ADDR 0xFF00u
#define NG_OB_NONE 0x7Fu
#define NG_OB_ISLAND 0x80u
#define NG_NADC 10
#define NG_NDAC 10
#define NG_CMD_PING 1
#define NG_CMD_RESET 2
#define NG_CMD_MEM_WRITE 3
#define NG_CMD_PROG_WRITE 4
#define NG_CMD_PROG_COMMIT 5
#define NG_CMD_SAVE 6
#define NG_CMD_META_WRITE 7
#define NG_CMD_DUMP 8
#define NG_CMD_SETTINGS 9
#define NG_CMD_LEARN 10
#define NG_CMD_PROFILE 11
#define NG_CMD_OVERLOAD 12
#define NG_EVT_PONG 129
#define NG_EVT_ERROR 130
#define NG_EVT_STATS 131
#define NG_EVT_CELLS 132
#define NG_EVT_COMMITTED 133
#define NG_EVT_SAVED 134
#define NG_EVT_DUMP 135
#define NG_EVT_LEARNED 136
#define NG_EVT_ACTIVITY 137
#define NG_EVT_PROFILE 138
#define NG_ERR_BAD_LEN 1
#define NG_ERR_BAD_CRC 2
#define NG_ERR_BAD_CMD 3
#define NG_ERR_BAD_ADDR 4
#define NG_ERR_BAD_OP 5
#define NG_ERR_BAD_IMM 6
#define NG_ERR_TOO_BIG 7
#define NG_ERR_BAD_VALUE 8

enum NgNodeType {
  NG_CONST = 0,
  NG_SLIDER = 1,
  NG_NUM = 2,
  NG_ADD = 3,
  NG_SUB = 4,
  NG_MUL = 5,
  NG_DIV = 6,
  NG_MOD = 7,
  NG_NEG = 8,
  NG_ABS = 9,
  NG_EQ = 10,
  NG_NE = 11,
  NG_LT = 12,
  NG_GT = 13,
  NG_LE = 14,
  NG_GE = 15,
  NG_LAND = 16,
  NG_LOR = 17,
  NG_LNOT = 18,
  NG_BAND = 19,
  NG_BOR = 20,
  NG_BXOR = 21,
  NG_BNOT = 22,
  NG_SHL = 23,
  NG_SHR = 24,
  NG_SEL = 25,
  NG_MIN = 26,
  NG_MAX = 27,
  NG_CLIP = 28,
  NG_WRAP = 29,
  NG_FOLD = 30,
  NG_MAP = 31,
  NG_SLIDE = 32,
  NG_Z = 33,
  NG_DELTA = 34,
  NG_CHANGE = 35,
  NG_COUNTER = 36,
  NG_ACC = 37,
  NG_LATCH = 38,
  NG_PHASOR = 39,
  NG_LFO = 40,
  NG_SIN = 41,
  NG_MC_EQ = 42,
  NG_MC_COMBINE = 43,
  NG_MC_SPLIT = 44,
  NG_ADC = 45,
  NG_DAC = 46,
  NG_MC_ADC = 47,
  NG_MC_DAC = 48,
  NG_MIDI_CC = 49,
  NG_MIDI_PITCH = 50,
  NG_MIDI_VEL = 51,
  NG_MIDI_GATE = 52,
  NG_MIDI_BEND = 53,
  NG_MIDI_CCOUT = 54,
  NG_MIDI_NOTEOUT = 55,
  NG_MTOF = 56,
  NG_NOISE = 57,
  NG_SAH = 58,
  NG_POSDELTA = 59,
  NG_NEGDELTA = 60,
  NG_SAMPLERATE = 61,
  NG_BLOCKSIZE = 62,
  NG_UPTIME = 63,
  NG_S2MS = 64,
  NG_MS2S = 65,
  NG_MS2HZ = 66,
  NG_HZ2MS = 67,
  NG_S2HZ = 68,
  NG_HZ2S = 69,
  NG_BUFFER = 70,
  NG_WRITE = 71,
  NG_READ = 72,
  NG_MC_READ = 73,
  NG_PATCHER = 74,
  NG_INLET = 75,
  NG_OUTLET = 76,
  NG_MIDI_IN = 77,
  NG_MIDI_NRPN = 78,
  NG_MIDI_NRPNOUT = 79,
  NG_KNOB = 80,
  NG_TOGGLE = 81,
  NG_TRIGGER = 82,
  NG_NUMBOX = 83,
  NG_METER = 84,
  NG_MIDI_BIND = 85,
  NG_TMP_GET = 86,
  NG_TMP_PUT = 87,
  NG_ZS = 88,
  NG_DELAY_WR = 89,
  NG_ZB_RD = 90,
  NG_ZB_WR = 91,
  NG_MIDI_SYSEXOUTBUF = 92,
  NG_TICKS2SAMPS = 93,
  NG_SAMPS2TICKS = 94,
  NG_DSP_OSC = 95,
  NG_DSP_FM2 = 96,
  NG_DSP_FORMANT = 97,
  NG_DSP_HARM = 98,
  NG_DSP_OSCBANK = 99,
  NG_DSP_VARSAW = 100,
  NG_DSP_VARSHAPE = 101,
  NG_DSP_VOSIM = 102,
  NG_DSP_ZOSC = 103,
  NG_DSP_GRAINLET = 104,
  NG_DSP_ADSR = 105,
  NG_DSP_ADENV = 106,
  NG_DSP_METRO = 107,
  NG_DSP_MAYTRIG = 108,
  NG_DSP_SAMPLEHOLD = 109,
  NG_DSP_SMOOTHRAND = 110,
  NG_DSP_BASSDRUM = 111,
  NG_DSP_SNARE = 112,
  NG_DSP_SYNTHBD = 113,
  NG_DSP_SYNTHSD = 114,
  NG_DSP_HIHAT = 115,
  NG_DSP_HIHAT_RING = 116,
  NG_DSP_AUTOWAH = 117,
  NG_DSP_CHORUS = 118,
  NG_DSP_DECIMATOR = 119,
  NG_DSP_FLANGER = 120,
  NG_DSP_OVERDRIVE = 121,
  NG_DSP_PHASER = 122,
  NG_DSP_PITCHSHIFT = 123,
  NG_DSP_SRR = 124,
  NG_DSP_TREMOLO = 125,
  NG_DSP_WAVEFOLDER = 126,
  NG_DSP_SVF = 127,
  NG_DSP_LADDER = 128,
  NG_DSP_ONEPOLE = 129,
  NG_DSP_SOAP = 130,
  NG_DSP_DCBLOCK = 131,
  NG_DSP_CLOCKEDNOISE = 132,
  NG_DSP_DUST = 133,
  NG_DSP_FRACTAL = 134,
  NG_DSP_PARTICLE = 135,
  NG_DSP_STRING = 136,
  NG_DSP_DRIP = 137,
  NG_DSP_MODAL = 138,
  NG_DSP_RESONATOR = 139,
  NG_DSP_STRINGVOICE = 140,
  NG_DSP_DELAY = 141,
  NG_DSP_LOOPER = 142,
  NG_DSP_GRANULAR = 143,
  NG_DSP_XFADE = 144,
  NG_DSP_LIMITER = 145,
  NG_DSP_DELAY_RD = 146,
};
#define NG_NTYPES 147

static const uint8_t NG_ILEN[NG_NTYPES] = {0, 8, 6, 8, 8, 8, 8, 8, 6, 6, 8, 8, 8, 8, 8, 8, 8, 8, 6, 8, 8, 8, 6, 8, 8, 10, 8, 8, 10, 10, 10, 14, 12, 6, 8, 8, 14, 12, 10, 8, 8, 6, 0, 0, 0, 5, 7, 0, 0, 8, 6, 6, 6, 6, 12, 14, 6, 6, 10, 12, 12, 4, 4, 4, 6, 6, 6, 6, 6, 6, 11, 10, 8, 0, 0, 0, 0, 4, 10, 14, 8, 4, 6, 4, 6, 16, 6, 6, 8, 13, 7, 9, 10, 6, 6, 17, 13, 13, 27, 25, 13, 17, 15, 15, 15, 17, 19, 9, 11, 13, 9, 23, 21, 25, 21, 21, 21, 15, 19, 15, 17, 11, 19, 15, 11, 15, 13, 15, 19, 13, 13, 9, 11, 9, 11, 21, 17, 11, 21, 19, 21, 13, 20, 14, 15, 11, 9};
static const uint8_t NG_NSTATE[NG_NTYPES] = {0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 1, 1, 1, 1, 2, 2, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 2, 0, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 2, 0, 0, 0, 0, 0, 1, 0, 0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0};
static const uint8_t NG_NIN[NG_NTYPES] = {0, 2, 1, 2, 2, 2, 2, 2, 1, 1, 2, 2, 2, 2, 2, 2, 2, 2, 1, 2, 2, 2, 1, 2, 2, 3, 2, 2, 3, 3, 3, 5, 3, 1, 1, 1, 4, 3, 2, 1, 1, 1, 0, 0, 0, 0, 1, 0, 0, 2, 1, 1, 1, 1, 3, 4, 1, 0, 2, 3, 3, 0, 0, 0, 1, 1, 1, 1, 1, 1, 0, 2, 1, 0, 0, 0, 0, 0, 3, 4, 2, 0, 0, 0, 1, 6, 1, 1, 1, 3, 0, 1, 1, 1, 1, 5, 3, 3, 10, 9, 3, 5, 4, 4, 4, 5, 6, 1, 2, 3, 1, 8, 7, 9, 7, 7, 7, 4, 6, 4, 5, 2, 6, 4, 2, 4, 3, 4, 6, 3, 3, 1, 2, 1, 2, 7, 5, 2, 7, 6, 7, 3, 6, 3, 4, 2, 1};
static const uint8_t NG_IMMLIM[NG_NTYPES] = {0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, NG_NADC, NG_NDAC, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0};
// aantal uitgangscellen (dst, dst+1, ...): 1, of meer bij een node met meerdere uitgangen (midi.in)
static const uint8_t NG_NOUT[NG_NTYPES] = {1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 4, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 2, 1, 1, 1, 1, 1, 1, 1, 1, 5, 1, 1, 2, 1, 1, 1, 1, 2, 1, 1, 2, 1, 2, 1, 1, 1, 1, 1, 1};
// DaisySP-nodes (alleen met -DNG_DAISYSP en core/NodeGraphDaisySP.cpp): [op][dst][ob][ingangen...][adres u24][buffer-id?]
#define NG_DSP_FIRST 95
#define NG_DSP_MAXIN 10
// alle nodetypes van de kern (geen DaisySP), voor de uitvoerlus: X(NG_ADD) X(NG_SUB) ...
#define NG_CORE_OPS(X) X(NG_SLIDER) X(NG_NUM) X(NG_ADD) X(NG_SUB) X(NG_MUL) X(NG_DIV) X(NG_MOD) X(NG_NEG) X(NG_ABS) X(NG_EQ) X(NG_NE) X(NG_LT) X(NG_GT) X(NG_LE) X(NG_GE) X(NG_LAND) X(NG_LOR) X(NG_LNOT) X(NG_BAND) X(NG_BOR) X(NG_BXOR) X(NG_BNOT) X(NG_SHL) X(NG_SHR) X(NG_SEL) X(NG_MIN) X(NG_MAX) X(NG_CLIP) X(NG_WRAP) X(NG_FOLD) X(NG_MAP) X(NG_SLIDE) X(NG_Z) X(NG_DELTA) X(NG_CHANGE) X(NG_COUNTER) X(NG_ACC) X(NG_LATCH) X(NG_PHASOR) X(NG_LFO) X(NG_SIN) X(NG_ADC) X(NG_DAC) X(NG_MIDI_CC) X(NG_MIDI_PITCH) X(NG_MIDI_VEL) X(NG_MIDI_GATE) X(NG_MIDI_BEND) X(NG_MIDI_CCOUT) X(NG_MIDI_NOTEOUT) X(NG_MTOF) X(NG_NOISE) X(NG_SAH) X(NG_POSDELTA) X(NG_NEGDELTA) X(NG_SAMPLERATE) X(NG_BLOCKSIZE) X(NG_UPTIME) X(NG_S2MS) X(NG_MS2S) X(NG_MS2HZ) X(NG_HZ2MS) X(NG_S2HZ) X(NG_HZ2S) X(NG_BUFFER) X(NG_WRITE) X(NG_READ) X(NG_MIDI_IN) X(NG_MIDI_NRPN) X(NG_MIDI_NRPNOUT) X(NG_KNOB) X(NG_TOGGLE) X(NG_TRIGGER) X(NG_NUMBOX) X(NG_METER) X(NG_MIDI_BIND) X(NG_TMP_GET) X(NG_TMP_PUT) X(NG_ZS) X(NG_DELAY_WR) X(NG_ZB_RD) X(NG_ZB_WR) X(NG_MIDI_SYSEXOUTBUF) X(NG_TICKS2SAMPS) X(NG_SAMPS2TICKS)
// PONG: welke nodetypes deze firmware kent (bitmap, bit i = type i); de DaisySP-nodes alleen met NG_DAISYSP
#define NG_BITMAP_BYTES 19
static const uint8_t NG_SUPPORTED[NG_BITMAP_BYTES] = {255, 255, 255, 255, 255, 255, 255, 255, 255, 227, 255, 127, 0, 0, 0, 0, 0, 0, 0};
static const uint8_t NG_SUPPORTED_DSP[NG_BITMAP_BYTES] = {0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 128, 255, 255, 255, 255, 255, 255, 7};
