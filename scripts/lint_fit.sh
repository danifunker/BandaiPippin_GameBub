#!/bin/bash
# Verilator lint of syn/fit/fit_top.sv over the imported RTL, in import order.
# Run in WSL from the repository root: bash scripts/lint_fit.sh [-GNAME=VALUE ...]
set -e
cd "$(dirname "$0")/.."
files=$(sed -n '/^order:/,$p' scripts/import_pippin.txt | tail -n +2 | sed 's#^ *#rtl/pippin/#' | tr -d '\r')
verilator --lint-only -Wno-fatal -Wno-WIDTH -Wno-UNUSED -Wno-PINCONNECTEMPTY -Wno-UNOPTFLAT \
	-Wno-CASEINCOMPLETE -Wno-UNDRIVEN -Wno-DECLFILENAME -Wno-VARHIDDEN -Wno-SYNCASYNCNET \
	-Wno-PINMISSING --top-module fit_top "$@" $files syn/fit/fit_top.sv
