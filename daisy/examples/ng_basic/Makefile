# Voorbeeld-Makefile voor libDaisy. Zet LIBDAISY_DIR op je libDaisy-map (bijv. via een git-submodule).
TARGET = ng_basic
CPP_SOURCES = main.cpp ../../NodeGraph/NodeGraph.cpp
C_INCLUDES += -I../../NodeGraph
# buffers (nodes buffer/read/write) staan in de SDRAM: 4 MB past niet in het interne RAM
# (libDaisy's core Makefile leest alleen C_DEFS, niet CPP_DEFS)
C_DEFS += -DNG_POOL_SDRAM

LIBDAISY_DIR ?= ../../../../libDaisy
SYSTEM_FILES_DIR = $(LIBDAISY_DIR)/core
include $(SYSTEM_FILES_DIR)/Makefile
