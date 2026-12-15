#!/usr/bin/env python3
"""
Import the Bandai Pippin machine RTL from the MiSTer core into rtl/pippin/.

The MiSTer repository (../BandaiPippin_MiSTer by default) stays the source of
truth for the machine itself. This script copies the files the Game Bub build
needs and applies the small number of platform patches listed in PATCHES
below. Every patch is an exact text match: if upstream changes the text a
patch targets, the import stops with an error instead of silently producing a
different design. Re-run it after pulling MiSTer changes, review the diff,
and commit.

    python3 scripts/import_pippin.py [--src ../BandaiPippin_MiSTer]

What goes where:
  rtl/pippin/      the CPU (DSPPC603) and the machine, built by Vivado
                    (every .v/.sv/.vhdl under rtl/ is picked up by the
                    framework build; any other file type there makes the
                    build crash). The file lists come from the MiSTer
                    .qip files, in their order (the packages first).
  scripts/import_pippin.txt
                    the MiSTer commit the RTL was imported from

Not imported: BandaiPippin.sv and sys/ (the MiSTer top and framework).
Pippin_sdram.sv is imported (EXTRA): it drives both SDRAM chips, as two ranks.
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

QIPS = ["rtl/DSPPC603/DSPPC603.qip", "rtl/machine/Pippin_machine.qip"]
# Files the build needs that no .qip lists: the SDRAM controller (files.qip
# names it beside the top), which drives both of the Game Bub's chips.
EXTRA = [Path("rtl/machine/Pippin_sdram.sv")]


class PatchError(Exception):
    pass


def replace_once(text, old, new, what):
    n = text.count(old)
    if n != 1:
        raise PatchError(f"{what}: expected 1 match, found {n}")
    return text.replace(old, new)


def qip_files(src, qip):
    """The SystemVerilog files a MiSTer .qip lists, relative to the repo."""
    out = []
    base = Path(qip).parent
    for line in (src / qip).read_text().splitlines():
        m = re.search(r"SYSTEMVERILOG_FILE \[file join \$::quartus\(qip_path\) (\S+)\]", line)
        if m:
            out.append(base / m.group(1))
    if not out:
        raise PatchError(f"{qip}: no files found")
    return out


# --- Patches ------------------------------------------------------------------

CACHE_RAM_XILINX = """`ifdef VERILATOR
logic [127:0] ram [1 << IDXW];
always_ff @(posedge clk) begin
	q <= ram[raddr[IDXW+1:2]][32*raddr[1:0] +: 32];
	for (int s = 0; s < 4; s++)
		if (we[s]) ram[waddr][32*s +: 32] <= d[32*s +: 32];
end
`else
// Game Bub (Vivado). Xilinx block RAM has no 128-bit write port: a 128-bit
// row costs two RAMB36 (or four RAMB18) whatever the depth up to 512, so
// below 256 sets the RAM is LUT RAM, from 256 sets block RAM. Both read the
// old data when the row read is being written, as MiSTer's altsyncram.
if (IDXW < 8) begin : lut
	// four word-wide RAMs, one per slot, read asynchronously and the word
	// picked before the register: q is a register, as in the altsyncram
	wire [31:0] rd [4];
	for (genvar s = 0; s < 4; s++) begin : slot
		(* ram_style = "distributed" *) logic [31:0] m [1 << IDXW];
		always_ff @(posedge clk)
			if (we[s]) m[waddr] <= d[32*s +: 32];
		assign rd[s] = m[raddr[IDXW+1:2]];
	end
	always_ff @(posedge clk)
		q <= rd[raddr[1:0]];
end
else begin : bram
	// one 128-bit row a set, a word-wide write enable each slot; the row is
	// read and its word picked after the RAM (a LUT behind the block RAM)
	(* ram_style = "block" *) logic [127:0] m [1 << IDXW];
	logic [127:0] row_q;
	logic [1:0]   slot_q;
	always_ff @(posedge clk) begin
		for (int s = 0; s < 4; s++)
			if (we[s]) m[waddr][32*s +: 32] <= d[32*s +: 32];
	end
	always_ff @(posedge clk) begin
		row_q  <= m[raddr[IDXW+1:2]];
		slot_q <= raddr[1:0];
	end
	assign q = row_q[32*slot_q +: 32];
end
`endif
"""


def patch_cache_ram(text):
    """altsyncram (Quartus) -> an inferred RAM (Vivado): LUT RAM or block RAM."""
    start = text.index("`ifdef VERILATOR\n")
    end = text.index("`endif\n", start) + len("`endif\n")
    if "altsyncram" not in text[start:end]:
        raise PatchError("DSPPC603_cache_ram.sv: altsyncram block not found")
    return text[:start] + CACHE_RAM_XILINX + text[end:]


def patch_system_cpu_params(text):
    """Pass the CPU's cache and branch-predictor sizes through the system.

    The MiSTer build uses DSPPC603's defaults (the 603's 8 KB two-way
    caches, a 2048-entry BTB, a 4096-entry indirect target table). The Game
    Bub has far less block RAM left after the framework's framebuffers, so
    its top chooses smaller predictor tables. The defaults here are
    DSPPC603's own, so a build that sets nothing gets the MiSTer machine.
    """
    m = re.search(r"\tparameter int unsigned INT_REPORT = 1( *)(//[^\n]*)\n\)", text)
    if not m or text.count("parameter int unsigned INT_REPORT") != 1:
        raise PatchError("Pippin_system.sv: parameter list (INT_REPORT last) not found")
    text = (text[:m.start()]
            + "\tparameter int unsigned INT_REPORT = 1," + m.group(1)[1:] + m.group(2) + "\n"
            + "\t// Game Bub: the CPU's sizes (DSPPC603's parameters, its defaults)\n"
              "\tparameter int          IC_IDXW  = 7,           // instruction cache sets, a power of two: 7 is the 603's 8 KB (two ways)\n"
              "\tparameter int          DC_IDXW  = 7,           // data cache sets, likewise\n"
              "\tparameter int          BTB_BITS = 11,          // branch target buffer entries, a power of two\n"
              "\tparameter int          ITT_BITS = 12           // indirect target table entries, a power of two (8 to 12)\n"
              ")"
            + text[m.end():])
    return replace_once(
        text,
        "DSPPC603 #(.PERF(PERF), .CAPTURE(CAPTURE)) cpu (",
        "DSPPC603 #(.PERF(PERF), .CAPTURE(CAPTURE), .IC_IDXW(IC_IDXW), .DC_IDXW(DC_IDXW), .BTB_BITS(BTB_BITS), .ITT_BITS(ITT_BITS)) cpu (",
        "Pippin_system.sv: DSPPC603 instance")


def patch_cache_tags(text):
    """The tag RAM as one flat RAM per way.

    Vivado does not infer a RAM from a two-dimensional array of structs
    ([WAYS][SETS] of tag_t) and builds it from registers (11,264 of them at
    128 sets). One packed-vector array per way is the same RAM.
    """
    text = replace_once(
        text,
        '(* ramstyle = "no_rw_check" *) tag_t tag_mem [WAYS][SETS];\n',
        "// (Game Bub: the tag RAMs are one flat array per way, in the generate below)\n",
        "DSPPC603_cache.sv: tag_mem declaration")
    return replace_once(
        text,
        "always_ff @(posedge clk) begin\n"
        "\tfor (int w = 0; w < WAYS; w++) begin\n"
        "\t\ttag_ram_q[w] <= tag_mem[w][rd_idx];\n"
        "\t\tif (tag_we[w]) tag_mem[w][wr_idx] <= tag_wd;\n"
        "\tend\n"
        "end\n",
        "for (genvar tw = 0; tw < WAYS; tw++) begin : tagway\n"
        "\t(* ramstyle = \"no_rw_check\" *) logic [$bits(tag_t)-1:0] tag_mem [SETS];\n"
        "\talways_ff @(posedge clk) begin\n"
        "\t\ttag_ram_q[tw] <= tag_mem[rd_idx];\n"
        "\t\tif (tag_we[tw]) tag_mem[wr_idx] <= tag_wd;\n"
        "\tend\n"
        "end\n",
        "DSPPC603_cache.sv: tag RAM process")


def patch_btb_meta(text):
    """The BTB's metadata RAMs as packed vectors.

    Vivado builds an array of structs from registers (12,288 each at 256
    sets); a packed vector of the struct's width is the same RAM, and the
    assignments to and from btb_meta_t are between packed types.
    """
    text = replace_once(
        text,
        '(* ramstyle = "no_rw_check" *) btb_meta_t btb_meta0 [BTB_SETS], btb_meta1 [BTB_SETS];\n',
        '(* ramstyle = "no_rw_check" *) logic [$bits(btb_meta_t)-1:0] btb_meta0 [BTB_SETS], btb_meta1 [BTB_SETS];\n',
        "DSPPC603.sv: btb_meta declaration")
    return patch_btb_write_late(text)


def patch_btb_meta_one_port(text):
    """(Documentation only: the change is in patch_btb_write_late's text.)

    The metadata RAMs had two writers at two addresses, the reset's sweep
    (btb_sweep_idx) and the update (btb_widx_d): Vivado built each as a true
    dual-port block RAM, whose read returns undefined data when it meets a
    write to the same row in the same clock (Synth 8-6430, "may get memory
    collision error"). Verilator returns the old row, so every simulation
    passed; on the board a corrupted row was a false hit, and a folded
    branch went to another entry's target (FF80B8A0 to FF80AE50 in Open
    Firmware's FCode evaluator, then its DSI: the black screen, 2026-12-14).
    With the sweep through the update's port (its address and zeros) each
    RAM has one write port, which Vivado builds as the target RAMs beside
    them: simple dual-port, the write port read-first, collision-safe.
    """
    return text


def patch_btb_write_late(text):
    """The BTB's writes a clock after EX decides them.

    The write's enable and its entry's valid bit come from EX's commit (ex_final,
    behind the instruction leaving EX, a fanout of 122) and went into the BTB's
    LUT RAMs in the same clock: -0.23 ns at the 7300 port's 75 MHz (and part
    of the one-port write above). Registered, they are
    written a clock later; the forwarding of a write to the row being read
    compares the registered index. A fetch in that clock may still see the
    old entry, which EX checks as it checks any prediction (and a folded
    branch's entry carries the fold epoch, so an icbi still retires it).
    """
    text = replace_once(
        text,
        "// Whether the row read at this edge is the row written: the candidates\n",
        "// Game Bub: the write a clock after EX decides it (import_pippin.py, patch_btb_write_late)\n"
        "logic                    btb_wr_meta_d, btb_wway_d, btb_wtgt_d;\n"
        "logic [BTB_SET_BITS-1:0] btb_widx_d;\n"
        "btb_meta_t               btb_new_meta_d;\n"
        "logic [29:0]             btb_wtgt_data_d;\n"
        "always_ff @(posedge clk) begin\n"
        "\tbtb_wr_meta_d   <= btb_wr_meta & ~reset;\n"
        "\tbtb_wtgt_d      <= btb_we & btb_wtgt & ~reset;\n"
        "\tbtb_wway_d      <= btb_wway;\n"
        "\tbtb_widx_d      <= btb_widx;\n"
        "\tbtb_new_meta_d  <= btb_new_meta;\n"
        "\tbtb_wtgt_data_d <= btb_wtgt_data;\n"
        "end\n"
        "// The metadata RAMs' one write port: the sweep's address and zeros, else the write's\n"
        "wire [BTB_SET_BITS-1:0] btb_meta_widx = btb_sweep ? btb_sweep_idx : btb_widx_d;\n"
        "wire btb_meta_we0 = btb_sweep | (btb_wr_meta_d & ~btb_wway_d);\n"
        "wire btb_meta_we1 = btb_sweep | (btb_wr_meta_d & btb_wway_d);\n"
        "wire [$bits(btb_meta_t)-1:0] btb_meta_wdata = btb_sweep ? '0 : btb_new_meta_d;\n\n"
        "// Whether the row read at this edge is the row written: the candidates\n",
        "DSPPC603.sv: before the BTB's write compare")
    for w in ("btb_write_current = (btb_widx == btb_idx)", "btb_write_next = (btb_widx == btb_next_idx)",
              "btb_write_tgt = (btb_widx == btb_tgt_idx)", "btb_write_seq = (btb_widx == btb_seq_idx)"):
        text = replace_once(text, w, w.replace("(btb_widx ==", "(btb_widx_d =="), "DSPPC603.sv: " + w)
    return replace_once(
        text,
        "\tbtb_forward0 <= btb_wr_meta & ~btb_wway & btb_write_read & ~reset;\n"
        "\tbtb_forward1 <= btb_wr_meta & btb_wway & btb_write_read & ~reset;\n"
        "\tbtb_write_meta <= btb_new_meta;\n"
        "\tif (btb_sweep) begin\n"
        "\t\tbtb_meta0[btb_sweep_idx] <= '0;\n"
        "\t\tbtb_meta1[btb_sweep_idx] <= '0;\n"
        "\tend\n"
        "\telse begin\n"
        "\t\tif (btb_wr_meta & ~btb_wway) btb_meta0[btb_widx] <= btb_new_meta;\n"
        "\t\tif (btb_wr_meta & btb_wway) btb_meta1[btb_widx] <= btb_new_meta;\n"
        "\tend\n"
        "\tif (btb_we & btb_wtgt & ~btb_wway) btb_target0[btb_widx] <= btb_wtgt_data;\n"
        "\tif (btb_we & btb_wtgt & btb_wway) btb_target1[btb_widx] <= btb_wtgt_data;\n",
        "\tbtb_forward0 <= btb_wr_meta_d & ~btb_wway_d & btb_write_read & ~reset;\n"
        "\tbtb_forward1 <= btb_wr_meta_d & btb_wway_d & btb_write_read & ~reset;\n"
        "\tbtb_write_meta <= btb_new_meta_d;\n"
        "\t// one write port (the reset's sweep is a write of zeros through it): see\n"
        "\t// patch_btb_meta_one_port\n"
        "\tif (btb_meta_we0) btb_meta0[btb_meta_widx] <= btb_meta_wdata;\n"
        "\tif (btb_meta_we1) btb_meta1[btb_meta_widx] <= btb_meta_wdata;\n"
        "\tif (btb_wtgt_d & ~btb_wway_d) btb_target0[btb_widx_d] <= btb_wtgt_data_d;\n"
        "\tif (btb_wtgt_d & btb_wway_d) btb_target1[btb_widx_d] <= btb_wtgt_data_d;\n",
        "DSPPC603.sv: the BTB's writes")


def patch_fpu_sticky(text):
    """The divider's sticky bit compared beside its last subtraction.

    r_sticky was (d_next_b != 0): the second radix-4 step's remainder, behind
    its subtraction's carry chain, then a 53-bit OR (34 logic levels, -0.17 ns
    at the 7300 port's 75 MHz). A candidate's low 53 bits are zero exactly when the
    subtraction's operands agree there, so each candidate's test is an
    equality of d_r4_b with what it subtracts, made beside the subtraction;
    the step's own choice picks one. The same value (checked on 5 million
    operand pairs, 187,000 with a zero remainder).
    """
    text = replace_once(
        text,
        "wire [56:0] d_quo_next = {d_quo[52:0], d_digit, d_digit_b};\n",
        "wire [56:0] d_quo_next = {d_quo[52:0], d_digit, d_digit_b};\n"
        "// Game Bub: d_next_b != 0, each candidate's as an equality beside its subtraction (patch_fpu_sticky)\n"
        "wire        d_nz_b = ~d_t3_b[55] ? (d_r4_b[52:0] != d_three[52:0]) :\n"
        "                     ~d_t2_b[55] ? (d_r4_b[52:0] != {mz[51:0], 1'b0}) :\n"
        "                     ~d_t1_b[55] ? (d_r4_b[52:0] != mz) : (d_r4_b[52:0] != 53'd0);\n",
        "DSPPC603_fpu.sv: d_quo_next")
    return replace_once(
        text,
        "\t\t\tr_sticky <= (d_next_b != 53'd0);\n",
        "\t\t\tr_sticky <= d_nz_b;\n",
        "DSPPC603_fpu.sv: the division's sticky bit")


def patch_sdram_oe(text):
    """The data pins' output enable a clock before the first WRITE.

    On the Game Bub the enable is one register driving sixteen output
    buffers (the framework's sdram_dataDir), which cannot sit in the I/O
    blocks; through the buffers' turn-on time it just misses the SDRAM's
    setup at 100 MHz. Raised a clock early (the bus is free then: the ACTIVE's
    tRCD wait, or a read-modify-write's burst gone), it has two clocks, which
    pippin.xdc gives it; it still falls the clock after the last WRITE, long
    before any read data comes back.
    """
    text = replace_once(
        text,
        "\t\t\tif (t == 8'(T_RCD - 2)) state <= (r_we & ~r_rmw) ? S_WRITE : S_READ;\n",
        "\t\t\tif (t == 8'(T_RCD - 2)) state <= (r_we & ~r_rmw) ? S_WRITE : S_READ;\n"
        "\t\t\tif (t == 8'(T_RCD - 2) && r_we && ~r_rmw) dq_oe <= 1'b1;   // Game Bub: a clock early\n",
        "Pippin_sdram.sv: S_ACT")
    return replace_once(
        text,
        "\t\t\t\t\tr_rmw  <= 1'b0;\n\t\t\t\t\tissued <= 5'd0;\n\t\t\t\t\tt      <= 8'd0;\n\t\t\t\t\tstate  <= S_WRITE;\n",
        "\t\t\t\t\tr_rmw  <= 1'b0;\n\t\t\t\t\tissued <= 5'd0;\n\t\t\t\t\tt      <= 8'd0;\n\t\t\t\t\tstate  <= S_WRITE;\n"
        "\t\t\t\t\tdq_oe  <= 1'b1;                           // Game Bub: a clock early\n",
        "Pippin_sdram.sv: the read-modify-write's turn to S_WRITE")


def patch_sdram_line_mask(text):
    """A line write with byte enables, in one burst.

    On the Game Bub, Taos's VRAM shares this controller (gb_vram_port), and
    the CPU's frame-buffer stores reach it as 32-byte lines with a byte mask
    (Pippin_vramwc). Without masks a masked line went out as up to eight word
    writes, each with its own ACTIVE and PRECHARGE; with lbe (bit j: the
    line's byte in bits 8j+7..8j, all ones for the CPU's lines) it is one
    burst of sixteen WRITEs with DQM.
    """
    text = replace_once(
        text,
        "\tinput  logic [3:0]   be,\n",
        "\tinput  logic [3:0]   be,\n"
        "\tinput  logic [31:0]  lbe,                  // Game Bub: a line write's byte enables (bit j: bits 8j+7..8j)\n",
        "Pippin_sdram.sv: be port")
    text = replace_once(
        text,
        "logic [3:0]  r_be0;",
        "logic [31:0] r_lbe;                    // a line write's byte enables (Game Bub)\nlogic [3:0]  r_be0;",
        "Pippin_sdram.sv: r_be0")
    text = replace_once(
        text,
        "\t\t\t\tr_be0  <= be;\n",
        "\t\t\t\tr_be0  <= be;\n\t\t\t\tr_lbe  <= lbe;\n",
        "Pippin_sdram.sv: r_be0 latch")
    return replace_once(
        text,
        "wire [1:0]  wmask   = (r_up | r_line) ? 2'b00 : issued[0] ? ~r_be[1:0] : ~r_be[3:2];",
        "wire [1:0]  wmask   = r_up ? 2'b00 :\n"
        "                      r_line ? ~{r_lbe[5'd31 - {issued[3:0], 1'b0}], r_lbe[5'd30 - {issued[3:0], 1'b0}]} :   // Game Bub\n"
        "                      issued[0] ? ~r_be[1:0] : ~r_be[3:2];",
        "Pippin_sdram.sv: wmask")


def patch_sdram(text):
    return patch_sdram_line_mask(patch_sdram_oe(text))


def patch_scsidisk_audio_first(text):
    """The CD's audio ahead of the target on the block channel.

    The channel to the card is shared by the drive's data blocks and the CD
    audio's frames, the target first. On MiSTer the Main answers a block in
    microseconds and the audio's two frames (27 ms) never run dry; on the
    Game Bub each block the cache does not hold is a round trip to the MCU
    and its card, and a long data read (the target asking its next block as
    it sends one) can keep the audio waiting past its frames: on the Power
    Macintosh 7300 port the music stuttered while the Mac loaded. The audio
    asks 75 times a second, and gb_maccd answers a frame from its audio way,
    so going first costs the data reads little.
    """
    old = ("\t\tif (t_rq) begin\n"
           "\t\t\tc_bwe   <= t_we;   c_bslot <= t_slot; c_bhalf <= t_half; c_blba <= t_lba;\n"
           "\t\t\tc_baud  <= 1'b0;   c_bfr   <= 1'b0;\n"
           "\t\t\tc_btog  <= ~c_btog;\n"
           "\t\t\tch_aud  <= 1'b0;   ch_busy <= 1'b1;\n"
           "\t\tend\n"
           "\t\telse if (a_req && !a_done) begin\n"
           "\t\t\tc_bwe   <= 1'b0;   c_bslot <= 3'd4;   c_bhalf <= a_half; c_blba <= a_lba;\n"
           "\t\t\tc_baud  <= 1'b1;   c_bfr   <= a_frame;\n"
           "\t\t\tc_btog  <= ~c_btog;\n"
           "\t\t\tch_aud  <= 1'b1;   ch_busy <= 1'b1;\n"
           "\t\tend\n")
    new = ("\t\t// Game Bub: the audio first (import_pippin.py, patch_scsidisk_audio_first)\n"
           "\t\tif (a_req && !a_done) begin\n"
           "\t\t\tc_bwe   <= 1'b0;   c_bslot <= 3'd4;   c_bhalf <= a_half; c_blba <= a_lba;\n"
           "\t\t\tc_baud  <= 1'b1;   c_bfr   <= a_frame;\n"
           "\t\t\tc_btog  <= ~c_btog;\n"
           "\t\t\tch_aud  <= 1'b1;   ch_busy <= 1'b1;\n"
           "\t\tend\n"
           "\t\telse if (t_rq) begin\n"
           "\t\t\tc_bwe   <= t_we;   c_bslot <= t_slot; c_bhalf <= t_half; c_blba <= t_lba;\n"
           "\t\t\tc_baud  <= 1'b0;   c_bfr   <= 1'b0;\n"
           "\t\t\tc_btog  <= ~c_btog;\n"
           "\t\t\tch_aud  <= 1'b0;   ch_busy <= 1'b1;\n"
           "\t\tend\n")
    return replace_once(text, old, new, "Pippin_scsidisk.sv: the channel's order")


def patch_scsidisk_ring(text):
    """The CD audio's frames in a ring of 16 (213 ms), not two (27 ms).

    Each audio frame gb_maccd's audio way does not hold is a FileRead: a
    round trip to the MCU and its card (on the Power Macintosh 7300 port,
    tens to hundreds of milliseconds when the MCU switched files), longer
    than two frames. The ring is filled ahead as fast as the channel allows;
    the playhead the Pippin is told is up to 16 frames ahead of what is
    heard.
    """
    for old, new, what in (
        ("logic        c_bwe, c_bhalf, c_baud, c_bfr;\n",
         "logic        c_bwe, c_bhalf, c_baud, c_bfr;\n"
         "logic [3:0]  c_bfs;                     // Game Bub: an audio frame's slot in the ring\n",
         "the channel's slot"),
        ("logic        h_half, h_aud, h_fr;\n",
         "logic        h_half, h_aud, h_fr;\n"
         "logic [3:0]  h_fs;\n",
         "the card side's slot"),
        ("\t\th_fr       <= c_bfr;\n",
         "\t\th_fr       <= c_bfr;\n"
         "\t\th_fs       <= c_bfs;\n",
         "the slot across"),
        ("logic [7:0]  frb  [4704];               // the CD's two audio frames\n",
         "logic [7:0]  frb  [16*2352];            // the CD's audio frames: a ring of 16 (Game Bub)\n",
         "the ring"),
        ("wire  [12:0] h_fa   = (h_half ? 13'd2352 : 13'd0) + {1'b0, sd_buff_addr[11:0]};\n",
         "wire  [15:0] h_fa   = 16'(h_fs) * 16'd2352 + {4'd0, sd_buff_addr[11:0]};\n",
         "the ring's write address"),
        ("logic        a_req, a_frame, a_half, a_done;\n",
         "logic        a_req, a_frame, a_half, a_done;\n"
         "logic [3:0]  a_slot;\n",
         "the audio's slot"),
        ("logic [12:0] fr_ra;\n",
         "logic [15:0] fr_ra;\n",
         "the ring's read address"),
        ("\t\t\tc_baud  <= 1'b1;   c_bfr   <= a_frame;\n",
         "\t\t\tc_baud  <= 1'b1;   c_bfr   <= a_frame;   c_bfs <= a_slot;\n",
         "the request's slot"),
        ("\tc_bfr   = 1'b0;\n",
         "\tc_bfr   = 1'b0;\n"
         "\tc_bfs   = 4'd0;\n",
         "the slot's start"),
        ("\t.a_req, .a_lba, .a_frame, .a_half, .a_done,\n",
         "\t.a_req, .a_lba, .a_frame, .a_half, .a_slot, .a_done,\n",
         "the audio's port"),
    ):
        text = replace_once(text, old, new, "Pippin_scsidisk.sv: " + what)
    return text


def patch_scsidisk(text):
    return patch_scsidisk_ring(patch_scsidisk_audio_first(text))


def patch_cdaudio_ring(text):
    """The player's half of patch_scsidisk_ring: the ring's slots."""
    for old, new, what in (
        ("\toutput logic        a_half,\n",
         "\toutput logic        a_half,\n"
         "\toutput logic [3:0]  a_slot,         // Game Bub: the slot in a ring of 16 frames\n",
         "the slot's port"),
        ("\toutput logic [12:0] fr_ra,\n",
         "\toutput logic [15:0] fr_ra,\n",
         "the ring's read address"),
        ("logic [1:0]  fr_valid;\n",
         "logic [15:0] fr_valid;\n"
         "logic [3:0]  wp;                       // the next slot to fill\n",
         "the ring's slots"),
        ("logic        flush, flush_half;\n",
         "logic        flush;\n"
         "logic [3:0]  flush_half;\n",
         "the flush's slot"),
        ("logic        frame_done, done_half;\n",
         "logic        frame_done;\n"
         "logic [3:0]  done_half;\n",
         "the played slot"),
        ("else if (playing && mounted && toc_ready && !(&fr_valid) && hold == 0) begin\n"
         "\t\t\t\ta_req <= 1'b1; a_lba <= FRAME_BLK; a_frame <= 1'b1; a_half <= fr_valid[0];\n",
         "else if (playing && mounted && toc_ready && !fr_valid[wp] && hold == 0) begin\n"
         "\t\t\t\ta_req <= 1'b1; a_lba <= FRAME_BLK; a_frame <= 1'b1; a_half <= wp[0]; a_slot <= wp;\n",
         "a frame asked while a slot is free"),
        ("if (st_byte != 8'd0) begin fr_valid <= 2'b00; flush <= 1'b1; flush_half <= 1'b0; end\n",
         "if (st_byte != 8'd0) begin fr_valid <= '0; flush <= 1'b1; flush_half <= 4'd0; wp <= 4'd0; end\n",
         "a stop empties the ring"),
        ("\t\t\t\t\tfr_valid   <= a_half ? 2'b10 : 2'b01;\n"
         "\t\t\t\t\tflush      <= 1'b1;\n"
         "\t\t\t\t\tflush_half <= a_half;\n"
         "\t\t\t\tend\n"
         "\t\t\t\telse fr_valid[a_half] <= 1'b1;\n",
         "\t\t\t\t\tfr_valid   <= 16'd1 << a_slot;\n"
         "\t\t\t\t\tflush      <= 1'b1;\n"
         "\t\t\t\t\tflush_half <= a_slot;\n"
         "\t\t\t\t\twp         <= a_slot + 4'd1;\n"
         "\t\t\t\tend\n"
         "\t\t\t\telse if (a_slot == wp) begin   // not a frame asked before a stop\n"
         "\t\t\t\t\tfr_valid[a_slot] <= 1'b1;\n"
         "\t\t\t\t\twp <= a_slot + 4'd1;\n"
         "\t\t\t\tend\n",
         "a frame into its slot"),
        ("\t\t\tast <= 8'd5; fr_valid <= 2'b00; flush <= 1'b1; flush_half <= 1'b0;\n",
         "\t\t\tast <= 8'd5; fr_valid <= '0; flush <= 1'b1; flush_half <= 4'd0; wp <= 4'd0;\n",
         "a stop empties the ring (2)"),
        ("\t\tas <= A_IDLE; a_req <= 1'b0; a_frame <= 1'b0; a_half <= 1'b0; a_lba <= '0;\n"
         "\t\tast <= 8'd5; st_pend <= 1'b0; fr_valid <= 2'b00; gen_r <= '0; hold <= '0;\n"
         "\t\tflush <= 1'b0; flush_half <= 1'b0;",
         "\t\tas <= A_IDLE; a_req <= 1'b0; a_frame <= 1'b0; a_half <= 1'b0; a_lba <= '0;\n"
         "\t\ta_slot <= '0; wp <= '0;\n"
         "\t\tast <= 8'd5; st_pend <= 1'b0; fr_valid <= '0; gen_r <= '0; hold <= '0;\n"
         "\t\tflush <= 1'b0; flush_half <= '0;",
         "the reset"),
        ("logic        play_half;\n",
         "logic [3:0]  play_half;\n",
         "the playing slot"),
        ("wire  [12:0] fbase = play_half ? 13'd2352 : 13'd0;\n",
         "wire  [15:0] fbase = 16'(play_half) * 16'd2352;\n",
         "the playing slot's base"),
        ("\t\t\t\t\t\tplay_half  <= ~play_half;\n",
         "\t\t\t\t\t\tplay_half  <= play_half + 4'd1;\n",
         "the next slot"),
        ("sph <= '0; play_half <= 1'b0; frame_done <= 1'b0; done_half <= 1'b0;",
         "sph <= '0; play_half <= '0; frame_done <= 1'b0; done_half <= '0;",
         "the player's reset"),
    ):
        text = replace_once(text, old, new, "Pippin_cdaudio.sv: " + what)
    return text


PATCHES = {
    "Pippin_scsidisk.sv": patch_scsidisk,
    "Pippin_cdaudio.sv": patch_cdaudio_ring,
    "Pippin_sdram.sv": patch_sdram,
    "DSPPC603_cache_ram.sv": patch_cache_ram,
    "DSPPC603_fpu.sv": patch_fpu_sticky,
    "DSPPC603_cache.sv": patch_cache_tags,
    "DSPPC603.sv": patch_btb_meta,
    "Pippin_system.sv": patch_system_cpu_params,
}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--src", type=Path, default=ROOT.parent / "BandaiPippin_MiSTer")
    args = parser.parse_args()

    if not (args.src / "rtl").is_dir():
        sys.exit(f"MiSTer source not found at {args.src}")

    try:
        commit = subprocess.check_output(
            ["git", "-C", str(args.src), "rev-parse", "HEAD"], text=True).strip()
        dirty = subprocess.check_output(
            ["git", "-C", str(args.src), "status", "--porcelain", "--", "rtl"], text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        commit, dirty = "unknown", ""

    dst = ROOT / "rtl" / "pippin"
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True)

    names = []
    try:
        files = [rel for qip in QIPS for rel in qip_files(args.src, qip)] + EXTRA
        for rel in files:
            text = (args.src / rel).read_bytes().decode("latin-1").replace("\r\n", "\n")
            if rel.name in PATCHES:
                text = PATCHES[rel.name](text)
            (dst / rel.name).write_bytes(text.encode("latin-1"))
            names.append(rel.name)
    except (PatchError, ValueError) as e:
        sys.exit(f"Patch failed (upstream changed?): {e}")

    missing = set(PATCHES) - set(names)
    if missing:
        sys.exit(f"Patched files not in the .qip lists: {sorted(missing)}")

    # The compile order (packages first), for scripts and the lint; not in
    # rtl/, whose non-RTL files crash the framework build.
    (ROOT / "scripts" / "import_pippin.txt").write_bytes((
        "rtl/pippin/ is imported by scripts/import_pippin.py - do not edit it by hand.\n"
        "Change the MiSTer source (or the patches in the script) and re-import.\n\n"
        f"source: {os.path.relpath(args.src.resolve(), ROOT)}\n"
        f"commit: {commit}{' (rtl/ had uncommitted changes)' if dirty else ''}\n\n"
        "order:\n" + "".join(f"  {n}\n" for n in names)
    ).encode())
    print(f"Imported {len(names)} files from {commit[:12]} into {dst}")


if __name__ == "__main__":
    main()
