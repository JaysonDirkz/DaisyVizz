# Voorbeeld-Makefile voor libDaisy. Zet LIBDAISY_DIR op je libDaisy-map (bijv. via een git-submodule).
TARGET = ng_basic
CPP_SOURCES = main.cpp ../../core/NodeGraph.cpp
C_INCLUDES += -I../../core
# buffers (nodes buffer/read/write) en de grote DaisySP-objecten (delay, chorus, phaser, ...) staan in de SDRAM:
# 4 MB past niet in het interne RAM (libDaisy's core Makefile leest alleen C_DEFS, niet CPP_DEFS)
C_DEFS += -DNG_POOL_SDRAM

LIBDAISY_DIR ?= ../../../../libDaisy

# DaisySP-nodes (osc, svf, adsr, drums, effecten, ...): bouw eerst DaisySP (make in DAISYSP_DIR).
# Zet USE_DAISYSP = 0 voor een firmware zonder DaisySP; de editor weigert die nodes dan.
USE_DAISYSP ?= 1
DAISYSP_DIR ?= ../../../../DaisySP
ifeq ($(USE_DAISYSP),1)
CPP_SOURCES += ../../core/NodeGraphDaisySP.cpp
C_DEFS += -DNG_DAISYSP
C_INCLUDES += -I$(DAISYSP_DIR)/Source
LIBDIR += -L$(DAISYSP_DIR)/build
LIBS += -ldaisysp
endif

SYSTEM_FILES_DIR = $(LIBDAISY_DIR)/core
include $(SYSTEM_FILES_DIR)/Makefile
