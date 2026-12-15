#!/usr/bin/env bash
# Pippin_cdaudio's ring of 16 frames (import_pippin.py, patch_cdaudio_ring):
# frames played in order through the card's stalls, a seek, a stop
set -euo pipefail
cd "$(dirname "$0")"
obj=${OBJ_DIR:-$HOME/.cache/pippingb/cdaudio}
hz=66666667                     # the Pippin's CPU clock (pippin_gamebub.sv, CPU_HZ)
verilator --cc --exe --build -j 4 -O2 --top-module Pippin_cdaudio -Wno-fatal -Wno-WIDTH -GCLK_HZ=$hz -CFLAGS -DCLK_HZ=${hz}L --Mdir "$obj" \
	../../rtl/pippin/Pippin_cdaudio.sv "$(pwd)/tb_cdaudio.cpp" >/dev/null
"$obj/VPippin_cdaudio"
