// Arduino Nano (ATmega328P) - control-rate node-graph runtime.
// Timer1 geeft de tick (snelheid instelbaar vanuit de editor, 31..5000 Hz); de graph draait in loop(), niet in een interrupt.
//
// Standaard pinnen (aanpasbaar, aantallen staan in shared/nodes.json -> nodetypes.h):
//   Analoge ingangen   A0..A3          (snelle, vrij lopende ADC)
//   Logische ingangen  D2, D3, D4, D7  (interne pull-up: open = 1, naar GND = 0)
//   Logische uitgangen D5, D6, D8, D9
//   Analoge uitgangen  SPI-DAC MCP4922 (12 bit, 2 kanalen): CS = D10, SDI = D11 (MOSI), SCK = D13
#include <Arduino.h>
#include <SPI.h>
#include <util/atomic.h>
#include <EEPROM.h>
#include "ngcore.h"

static const uint8_t DIN_PINS[NG_NDIN] = {2, 3, 4, 7};
static const uint8_t DOUT_PINS[NG_NDOUT] = {5, 6, 8, 9};
static const uint8_t DAC_CS = 10;

static_assert(NG_NAIN <= 6, "A0..A5 beschikbaar als analoge ingang");
static_assert(NG_NDIN == 4 && NG_NDOUT == 4, "pinlijsten hierboven aanpassen als het aantal verandert");
static_assert(NG_NAOUT == 2, "de MCP4922 heeft 2 kanalen");

// ---- tick (Timer1, CTC, prescaler 8 -> 2 MHz) --------------------------------
static volatile bool tickFlag = false;
static volatile uint8_t tickMissed = 0;
static uint16_t curHz = 0;

ISR(TIMER1_COMPA_vect) {
  if (tickFlag) tickMissed++;          // vorige tick was nog niet opgepakt: overrun
  tickFlag = true;
}

static void setTickHz(uint16_t hz) {
  uint16_t top = (uint16_t)(2000000UL / hz - 1);
  ATOMIC_BLOCK(ATOMIC_RESTORESTATE) {
    OCR1A = top;
    TCNT1 = 0;
  }
  curHz = hz;
}

// ---- ADC: een conversie per tick, resultaat via interrupt -------------------
static volatile uint16_t adcVal[NG_NAIN];
static volatile uint8_t adcCh = 0;

ISR(ADC_vect) {
  adcVal[adcCh] = ADC;
  adcCh = (adcCh + 1 >= NG_NAIN) ? 0 : adcCh + 1;
  ADMUX = _BV(REFS0) | adcCh;          // kanaal voor de volgende conversie
}

static inline void adcStart() {
  if (!(ADCSRA & _BV(ADSC))) ADCSRA |= _BV(ADSC);
}

// ---- HAL voor de kern -------------------------------------------------------
static uint8_t halDin(uint8_t i) { return digitalRead(DIN_PINS[i]) ? 1 : 0; }
static void halDout(uint8_t i, uint8_t v) { digitalWrite(DOUT_PINS[i], v ? HIGH : LOW); }
static int16_t halAin(uint8_t ch) {
  int16_t v;
  ATOMIC_BLOCK(ATOMIC_RESTORESTATE) { v = adcVal[ch]; }
  return v;
}
static void halAout(uint8_t ch, uint16_t v) {      // MCP4922: [A/B][-][GA=1 (1x)][SHDN=1][12 bit]
  SPI.beginTransaction(SPISettings(8000000, MSBFIRST, SPI_MODE0));
  digitalWrite(DAC_CS, LOW);
  SPI.transfer16((uint16_t)((ch ? 0x8000 : 0x0000) | 0x3000 | (v & 0x0FFF)));
  digitalWrite(DAC_CS, HIGH);
  SPI.endTransaction();
}
static bool halCanWrite(uint8_t n) { return Serial.availableForWrite() >= n; }
static void halWrite(const uint8_t* b, uint8_t n) { Serial.write(b, n); }

static uint8_t halNvRead(uint16_t a) { return EEPROM.read(a); }
static bool halNvUpdate(uint16_t a, uint8_t v) {       // schrijft alleen bij een verschil (spaart de EEPROM)
  if (EEPROM.read(a) == v) return false;
  EEPROM.write(a, v);
  return true;
}

static const NgHal hal = {halDin, halDout, halAin, halAout, halCanWrite, halWrite, halNvRead, halNvUpdate};
static NgCore core(&hal);

void setup() {
  Serial.begin(NG_BAUD);

  for (uint8_t i = 0; i < NG_NDIN; i++) pinMode(DIN_PINS[i], INPUT_PULLUP);
  for (uint8_t i = 0; i < NG_NDOUT; i++) { pinMode(DOUT_PINS[i], OUTPUT); digitalWrite(DOUT_PINS[i], LOW); }
  pinMode(DAC_CS, OUTPUT);
  digitalWrite(DAC_CS, HIGH);
  SPI.begin();
  halAout(0, 0); halAout(1, 0);

  // Arduino's init() heeft de ADC al aan met prescaler 128 (125 kHz); wij voegen de interrupt toe.
  ADMUX = _BV(REFS0);                  // AVcc als referentie, kanaal 0
  ADCSRA |= _BV(ADIE);

  core.load_nv();                      // graph (en tick-snelheid) uit de EEPROM, als die er is: draait meteen door
  TCCR1A = 0;
  TCCR1B = _BV(WGM12) | _BV(CS11);     // CTC, prescaler 8
  setTickHz(core.tick_hz);
  TIMSK1 = _BV(OCIE1A);
}

void loop() {
  // Hooguit een bericht per ronde: een bericht verwerken kost tijd, en de tick mag er niet door te laat komen.
  // De RX-buffer (64 bytes) loopt niet vol: de PC stuurt berichten van ~50 bytes, dat duurt 4 ms per stuk.
  while (Serial.available()) if (core.feed((uint8_t)Serial.read())) break;

  if (core.tick_hz != curHz) setTickHz(core.tick_hz);      // de editor heeft een andere snelheid ingesteld

  if (tickFlag) {
    tickFlag = false;
    uint16_t t0 = (uint16_t)micros();

    uint8_t missed;
    ATOMIC_BLOCK(ATOMIC_RESTORESTATE) { missed = tickMissed; tickMissed = 0; }
    core.stats.overruns += missed;

    adcStart();
    core.tick();

    uint16_t dt = (uint16_t)micros() - t0;
    if (dt > core.stats.max_load_us) core.stats.max_load_us = dt;
  }
}
