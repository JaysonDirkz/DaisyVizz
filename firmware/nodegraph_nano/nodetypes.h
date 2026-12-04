// GENERATED door tools/gen_header.py uit shared/nodes.json - niet met de hand bewerken
#pragma once
#include "ngcompat.h"

#define NG_PROTOCOL_VERSION 6
#define NG_BAUD 115200UL
#define NG_TICK_HZ 1000
#define NG_SHIFT 16
#define NG_CELL_FRAC 8      // een cel is een int16 met zoveel bits achter de komma
#define NG_CS (NG_SHIFT - NG_CELL_FRAC)   // cel <-> Q16.16: schuif zoveel bits
#define NG_TICK_HZ_MIN 31
#define NG_TICK_HZ_MAX 5000
#define NG_MAX_CELLS 160
#define NG_OUT_CELLS 80
#define NG_MAX_PROG 255
#define NG_META_BYTES 255
#define NG_NV_BYTES 1024
#define NG_NDIN 4
#define NG_NDOUT 4
#define NG_NAIN 4
#define NG_NAOUT 2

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
};
#define NG_NTYPES 53

// instructielengte in bytes; 0 = geen instructie (const), mag niet in een programma voorkomen
static const uint8_t NG_ILEN[NG_NTYPES] PROGMEM = {0, 3, 4, 3, 4, 4, 3, 4, 4, 4, 4, 4, 3, 3, 4, 4, 4, 4, 4, 4, 4, 4, 3, 4, 4, 4, 3, 4, 4, 5, 4, 4, 5, 5, 5, 7, 6, 3, 4, 4, 6, 6, 5, 4, 4, 3, 0, 0, 0, 0, 0, 0, 0};
// aantal toestandscellen
static const uint8_t NG_NSTATE[NG_NTYPES] PROGMEM = {0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 1, 1, 1, 1, 2, 2, 2, 0, 0, 0, 0, 0, 0, 0, 0};
// aantal ingangsoperanden (celadressen)
static const uint8_t NG_NIN[NG_NTYPES] PROGMEM = {0, 0, 1, 0, 1, 2, 1, 2, 2, 2, 2, 2, 1, 1, 2, 2, 2, 2, 2, 2, 2, 2, 1, 2, 2, 2, 1, 2, 2, 3, 2, 2, 3, 3, 3, 5, 3, 1, 1, 1, 3, 3, 2, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0};
// grens voor de directe byte aan het eind van de instructie (0 = geen)
static const uint8_t NG_IMMLIM[NG_NTYPES] PROGMEM = {0, NG_NDIN, NG_NDOUT, NG_NAIN, NG_NAOUT, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0};

// CRC-8 (poly 0x07) per byte: een tabel is veel sneller dan bit voor bit op een AVR
static const uint8_t NG_CRC8[256] PROGMEM = {0, 7, 14, 9, 28, 27, 18, 21, 56, 63, 54, 49, 36, 35, 42, 45, 112, 119, 126, 121, 108, 107, 98, 101, 72, 79, 70, 65, 84, 83, 90, 93, 224, 231, 238, 233, 252, 251, 242, 245, 216, 223, 214, 209, 196, 195, 202, 205, 144, 151, 158, 153, 140, 139, 130, 133, 168, 175, 166, 161, 180, 179, 186, 189, 199, 192, 201, 206, 219, 220, 213, 210, 255, 248, 241, 246, 227, 228, 237, 234, 183, 176, 185, 190, 171, 172, 165, 162, 143, 136, 129, 134, 147, 148, 157, 154, 39, 32, 41, 46, 59, 60, 53, 50, 31, 24, 17, 22, 3, 4, 13, 10, 87, 80, 89, 94, 75, 76, 69, 66, 111, 104, 97, 102, 115, 116, 125, 122, 137, 142, 135, 128, 149, 146, 155, 156, 177, 182, 191, 184, 173, 170, 163, 164, 249, 254, 247, 240, 229, 226, 235, 236, 193, 198, 207, 200, 221, 218, 211, 212, 105, 110, 103, 96, 117, 114, 123, 124, 81, 86, 95, 88, 77, 74, 67, 68, 25, 30, 23, 16, 5, 2, 11, 12, 33, 38, 47, 40, 61, 58, 51, 52, 78, 73, 64, 71, 82, 85, 92, 91, 118, 113, 120, 127, 106, 109, 100, 99, 62, 57, 48, 55, 34, 37, 44, 43, 6, 1, 8, 15, 26, 29, 20, 19, 174, 169, 160, 167, 178, 181, 188, 187, 150, 145, 152, 159, 138, 141, 132, 131, 222, 217, 208, 215, 194, 197, 204, 203, 230, 225, 232, 239, 250, 253, 244, 243};

// sinustabel, een periode in 256 stappen plus een om te interpoleren (Q15)
static const int16_t NG_SINTAB[257] PROGMEM = {0, 804, 1608, 2410, 3212, 4011, 4808, 5602, 6393, 7179, 7962, 8739, 9512, 10278, 11039, 11793, 12539, 13279, 14010, 14732, 15446, 16151, 16846, 17530, 18204, 18868, 19519, 20159, 20787, 21403, 22005, 22594, 23170, 23731, 24279, 24811, 25329, 25832, 26319, 26790, 27245, 27683, 28105, 28510, 28898, 29268, 29621, 29956, 30273, 30571, 30852, 31113, 31356, 31580, 31785, 31971, 32137, 32285, 32412, 32521, 32609, 32678, 32728, 32757, 32767, 32757, 32728, 32678, 32609, 32521, 32412, 32285, 32137, 31971, 31785, 31580, 31356, 31113, 30852, 30571, 30273, 29956, 29621, 29268, 28898, 28510, 28105, 27683, 27245, 26790, 26319, 25832, 25329, 24811, 24279, 23731, 23170, 22594, 22005, 21403, 20787, 20159, 19519, 18868, 18204, 17530, 16846, 16151, 15446, 14732, 14010, 13279, 12539, 11793, 11039, 10278, 9512, 8739, 7962, 7179, 6393, 5602, 4808, 4011, 3212, 2410, 1608, 804, 0, -804, -1608, -2410, -3212, -4011, -4808, -5602, -6393, -7179, -7962, -8739, -9512, -10278, -11039, -11793, -12539, -13279, -14010, -14732, -15446, -16151, -16846, -17530, -18204, -18868, -19519, -20159, -20787, -21403, -22005, -22594, -23170, -23731, -24279, -24811, -25329, -25832, -26319, -26790, -27245, -27683, -28105, -28510, -28898, -29268, -29621, -29956, -30273, -30571, -30852, -31113, -31356, -31580, -31785, -31971, -32137, -32285, -32412, -32521, -32609, -32678, -32728, -32757, -32767, -32757, -32728, -32678, -32609, -32521, -32412, -32285, -32137, -31971, -31785, -31580, -31356, -31113, -30852, -30571, -30273, -29956, -29621, -29268, -28898, -28510, -28105, -27683, -27245, -26790, -26319, -25832, -25329, -24811, -24279, -23731, -23170, -22594, -22005, -21403, -20787, -20159, -19519, -18868, -18204, -17530, -16846, -16151, -15446, -14732, -14010, -13279, -12539, -11793, -11039, -10278, -9512, -8739, -7962, -7179, -6393, -5602, -4808, -4011, -3212, -2410, -1608, -804, 0};

