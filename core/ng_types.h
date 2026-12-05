// GENERATED door tools/gen_header.py uit shared/nodes.json - niet met de hand bewerken
#pragma once
#include <stdint.h>

#define NG_PROTOCOL_VERSION 7
#define NG_DEFAULT_SAMPLE_RATE 48000
#define NG_REPORT_HZ 1000
#define NG_MAX_CELLS 250
#define NG_OUT_CELLS 120
#define NG_MAX_PROG 1024
#define NG_META_BYTES 16384
#define NG_POOL_FLOATS 1048576
#define NG_NBUF 16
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
#define NG_EVT_PONG 129
#define NG_EVT_ERROR 130
#define NG_EVT_STATS 131
#define NG_EVT_CELLS 132
#define NG_EVT_COMMITTED 133
#define NG_EVT_SAVED 134
#define NG_EVT_DUMP 135
#define NG_EVT_LEARNED 136
#define NG_EVT_ACTIVITY 137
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
  NG_DIN = 1,
  NG_DOUT = 2,
  NG_AIN = 3,
  NG_AOUT = 4,
  NG_SLIDER = 5,
  NG_NUM = 6,
  NG_ADD = 7,
  NG_SUB = 8,
  NG_MUL = 9,
  NG_DIV = 10,
  NG_MOD = 11,
  NG_NEG = 12,
  NG_ABS = 13,
  NG_EQ = 14,
  NG_NE = 15,
  NG_LT = 16,
  NG_GT = 17,
  NG_LE = 18,
  NG_GE = 19,
  NG_LAND = 20,
  NG_LOR = 21,
  NG_LNOT = 22,
  NG_BAND = 23,
  NG_BOR = 24,
  NG_BXOR = 25,
  NG_BNOT = 26,
  NG_SHL = 27,
  NG_SHR = 28,
  NG_SEL = 29,
  NG_MIN = 30,
  NG_MAX = 31,
  NG_CLIP = 32,
  NG_WRAP = 33,
  NG_FOLD = 34,
  NG_MAP = 35,
  NG_SLIDE = 36,
  NG_Z = 37,
  NG_DELTA = 38,
  NG_CHANGE = 39,
  NG_COUNTER = 40,
  NG_ACC = 41,
  NG_LATCH = 42,
  NG_PHASOR = 43,
  NG_LFO = 44,
  NG_SIN = 45,
  NG_MC_DIN = 46,
  NG_MC_AIN = 47,
  NG_MC_DOUT = 48,
  NG_MC_AOUT = 49,
  NG_MC_EQ = 50,
  NG_MC_COMBINE = 51,
  NG_MC_SPLIT = 52,
  NG_ADC = 53,
  NG_DAC = 54,
  NG_MC_ADC = 55,
  NG_MC_DAC = 56,
  NG_MIDI_CC = 57,
  NG_MIDI_PITCH = 58,
  NG_MIDI_VEL = 59,
  NG_MIDI_GATE = 60,
  NG_MIDI_BEND = 61,
  NG_MIDI_CCOUT = 62,
  NG_MIDI_NOTEOUT = 63,
  NG_MTOF = 64,
  NG_NOISE = 65,
  NG_SAH = 66,
  NG_POSDELTA = 67,
  NG_NEGDELTA = 68,
  NG_SAMPLERATE = 69,
  NG_BLOCKSIZE = 70,
  NG_TICKS = 71,
  NG_S2MS = 72,
  NG_MS2S = 73,
  NG_MS2HZ = 74,
  NG_HZ2MS = 75,
  NG_S2HZ = 76,
  NG_HZ2S = 77,
  NG_BUFFER = 78,
  NG_WRITE = 79,
  NG_READ = 80,
  NG_MC_READ = 81,
  NG_PATCHER = 82,
  NG_INLET = 83,
  NG_OUTLET = 84,
  NG_MIDI_IN = 85,
  NG_MIDI_NRPN = 86,
  NG_MIDI_NRPNOUT = 87,
};
#define NG_NTYPES 88

static const uint8_t NG_ILEN[NG_NTYPES] = {0, 0, 0, 0, 0, 4, 3, 4, 4, 4, 4, 4, 3, 3, 4, 4, 4, 4, 4, 4, 4, 4, 3, 4, 4, 4, 3, 4, 4, 5, 4, 4, 5, 5, 5, 7, 6, 3, 4, 4, 6, 6, 5, 4, 4, 3, 0, 0, 0, 0, 0, 0, 0, 3, 4, 0, 0, 4, 3, 3, 3, 3, 6, 7, 3, 3, 5, 6, 6, 2, 2, 2, 3, 3, 3, 3, 3, 3, 9, 6, 5, 0, 0, 0, 0, 2, 5, 7};
static const uint8_t NG_NSTATE[NG_NTYPES] = {0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 1, 1, 1, 1, 2, 2, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 2, 0, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1};
static const uint8_t NG_NIN[NG_NTYPES] = {0, 0, 0, 0, 0, 2, 1, 2, 2, 2, 2, 2, 1, 1, 2, 2, 2, 2, 2, 2, 2, 2, 1, 2, 2, 2, 1, 2, 2, 3, 2, 2, 3, 3, 3, 5, 3, 1, 1, 1, 3, 3, 2, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 2, 1, 1, 1, 1, 3, 4, 1, 0, 2, 3, 3, 0, 0, 0, 1, 1, 1, 1, 1, 1, 0, 2, 1, 0, 0, 0, 0, 0, 3, 4};
static const uint8_t NG_IMMLIM[NG_NTYPES] = {0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, NG_NADC, NG_NDAC, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0};
// aantal uitgangscellen (dst, dst+1, ...): 1, of meer bij een node met meerdere uitgangen (midi.in)
static const uint8_t NG_NOUT[NG_NTYPES] = {1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 4, 1, 1};
// PONG: welke nodetypes deze firmware kent (bitmap, bit i = type i)
#define NG_BITMAP_BYTES 11
static const uint8_t NG_SUPPORTED[NG_BITMAP_BYTES] = {225, 255, 255, 255, 255, 63, 252, 255, 255, 255, 227};
