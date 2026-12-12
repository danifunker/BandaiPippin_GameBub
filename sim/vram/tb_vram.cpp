// tb_vram.cpp: the VRAM path (gb_vram_port, gb_mem_arb, Pippin_sdram with the
// Game Bub's import patches) against a behavioural SDRAM: random bursts on
// Taos's DDR3 port (masked writes of 1-8 beats, the write combiner's whole
// lines, reads up to the scan-out's 128 beats) and random words and lines on
// the CPU's port at the same time. Every read is checked against a copy of
// the memory, the chip's whole contents at the end, and every command
// against the part's timings. Then the speed of Pippin_vramwc's masked
// line writes alone, in memory clocks per 32-byte line.
//
// The chip model is the MiSTer core's (BandaiPippin_MiSTer verilator/
// sdram_main.cpp, struct Chip), with DQM from the DQM pins.
//
//   sim/vram/run.sh
//
// SPDX-License-Identifier: GPL-3.0-or-later

#include <verilated.h>
#include "Vvram_tb_top.h"
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <random>
#include <string>
#include <vector>

namespace {

uint32_t SIZE = 128u << 20;                  // the board
uint32_t UP_BASE = SIZE - (4u << 20);        // where the ROM goes
int RANKS = 2, COLS = 1024;

// timings in ns (AS4C32M16SB-6: tRCD = tRP = 18; the -7 grade's 21 ns would
// need three clocks at 100 MHz where sdram.sv has run two on hardware)
const double T_RCD = 18, T_RP = 18, T_RAS = 42, T_RC = 60, T_RFC = 60, T_RRD = 12, T_WR = 12;
const double T_REFI = 7812.5, T_POWERUP = 100000;
const int CL = 2;

int errors = 0, show = 10;
void fail(long cyc, const char* fmt, ...) __attribute__((format(printf, 2, 3)));
void fail(long cyc, const char* fmt, ...) {
	if (errors++ < show) {
		std::printf("SDRAM clock %ld: ", cyc);
		va_list ap;
		va_start(ap, fmt);
		std::vprintf(fmt, ap);
		va_end(ap);
		std::printf("\n");
	}
}

uint8_t init_byte(uint32_t a) { return (uint8_t)((a * 2654435761u) >> 24); }


struct Chip {
	double tck;                                   // SDRAM clock period, ns
	std::vector<uint16_t> mem;                    // [rank][bank][row][col]
	struct Bank { bool open = false; int row = 0; long t_act = -1000000, t_pre = -1000000, t_wr = -1000000; };
	struct Rank {
		Bank b[4];
		int stage = 0;                            // 0 none, 1 precharged, 2-3 refreshes, 4 mode set
		long t_ref = -1000000, t_mode = -1000000, t_act = -1000000;
		long refreshes = 0, ready_at = -1;
	} rk[2];
	// read data on the bus: per SDRAM clock, the halfword index or -1
	struct Beat { long cyc; int rank; uint32_t index; };
	std::vector<Beat> beats;                      // pending, in order
	int dqm_hist[3] = {0, 0, 0};                  // DQM of the last three clocks
	long first_cmd = -1;
	int max_owed = 0;

	explicit Chip(double tck_ns) : tck(tck_ns), mem(SIZE / 2) {
		for (uint32_t i = 0; i < SIZE / 2; i++) {
			// the same contents the bench's copy starts with, by byte offset
			uint32_t off = offset_of(i);
			mem[i] = (uint16_t)(init_byte(off) << 8 | init_byte(off + 1));
		}
	}
	static uint32_t index(int rank, int bank, int row, int col) {
		return (((uint32_t)rank * 4 + bank) * 8192 + row) * COLS + col;
	}
	// the controller's documented map: rank off[26], column bit 9 off[25],
	// bank off[24:23], row off[22:10], columns 8-0 off[9:1]
	static uint32_t offset_of(uint32_t idx) {
		uint32_t col = idx % COLS, rest = idx / COLS;
		uint32_t row = rest & 8191, bank = (rest >> 13) & 3, rank = rest >> 15;
		return rank << 26 | (col >> 9) << 25 | bank << 23 | row << 10 | (col & 511) << 1;
	}
	bool met(long since, double ns, long now) const { return (now - since) * tck >= ns - 1e-6; }

	// one SDRAM clock: the command on the pins, and the bus for the next half
	void edge(long n, bool ncs, bool nras, bool ncas, bool nwe, int ba, int a, int dqm,
	          bool fpga_drives, uint16_t fpga_dq, bool& drive, uint16_t& dq) {
		int r = ncs ? 1 : 0;                      // the board inverts nCS for rank 1
		int cmd = (nras << 2) | (ncas << 1) | nwe;
		if (r >= RANKS) cmd = 7;                  // a one-chip board: nCS high deselects it
		Rank& R = rk[r];
		dqm_hist[2] = dqm_hist[1]; dqm_hist[1] = dqm_hist[0]; dqm_hist[0] = dqm;
		if (cmd != 7) {
			if (first_cmd < 0) {
				first_cmd = n;
				if (n * tck < T_POWERUP) fail(n, "first command after %.1f us, before 100 us of NOPs", n * tck / 1000);
			}
			if (cmd != 2 && cmd != 1 && cmd != 0 && R.stage < 4) fail(n, "rank %d: command %d before its mode register is set", r, cmd);
			if (R.stage == 4 && !met(R.t_mode, 2 * tck, n)) fail(n, "rank %d: command within tMRD of LOAD MODE", r);
			if (!met(R.t_ref, T_RFC, n)) fail(n, "rank %d: command %d within tRFC of a refresh", r, cmd);
		}
		switch (cmd) {
		case 3: {                                  // ACTIVE
			Bank& B = R.b[ba];
			if (B.open) fail(n, "rank %d bank %d: ACTIVE on an open bank", r, ba);
			if (!met(B.t_pre, T_RP, n)) fail(n, "rank %d bank %d: ACTIVE %ld clocks after PRECHARGE (tRP)", r, ba, n - B.t_pre);
			if (!met(B.t_act, T_RC, n)) fail(n, "rank %d bank %d: ACTIVE %ld clocks after ACTIVE (tRC)", r, ba, n - B.t_act);
			if (!met(R.t_act, T_RRD, n)) fail(n, "rank %d: ACTIVE within tRRD of another", r);
			B.open = true; B.row = a & 8191; B.t_act = n; R.t_act = n;
			break;
		}
		case 5: case 4: {                          // READ, WRITE
			Bank& B = R.b[ba];
			int col = a & (COLS - 1);
			if (a & 0x400) fail(n, "auto-precharge requested (A10) on a %s", cmd == 5 ? "READ" : "WRITE");
			if (!B.open) { fail(n, "rank %d bank %d: %s on a closed bank", r, ba, cmd == 5 ? "READ" : "WRITE"); break; }
			if (!met(B.t_act, T_RCD, n)) fail(n, "rank %d bank %d: %s %ld clocks after ACTIVE (tRCD)", r, ba, cmd == 5 ? "READ" : "WRITE", n - B.t_act);
			// a new command ends a read burst still on the bus
			while (!beats.empty() && beats.back().cyc > n + (cmd == 5 ? CL - 1 : -1)) {
				if (cmd == 4 && beats.back().cyc <= n) fail(n, "WRITE while read data is on the bus");
				beats.pop_back();
			}
			if (cmd == 5) {
				for (int k = 0; k < 8; k++) {      // burst of 8, sequential, wrapping in the aligned block
					int c = (col & ~7) | ((col + k) & 7);
					beats.push_back({n + CL + k, r, index(r, ba, B.row, c)});
				}
			} else {
				if (!fpga_drives) fail(n, "WRITE without the data bus driven");
				uint16_t& w = mem[index(r, ba, B.row, col)];
				if (!(dqm & 2)) w = (uint16_t)((w & 0x00FF) | (fpga_dq & 0xFF00));
				if (!(dqm & 1)) w = (uint16_t)((w & 0xFF00) | (fpga_dq & 0x00FF));
				B.t_wr = n;
			}
			break;
		}
		case 2: {                                  // PRECHARGE
			for (int b = 0; b < 4; b++) {
				if (!(a & 0x400) && b != ba) continue;
				Bank& B = R.b[b];
				if (B.open && !met(B.t_act, T_RAS, n)) fail(n, "rank %d bank %d: PRECHARGE %ld clocks after ACTIVE (tRAS)", r, b, n - B.t_act);
				if (B.open && !met(B.t_wr, T_WR, n) ) fail(n, "rank %d bank %d: PRECHARGE within tWR of a write", r, b);
				if (B.open || (a & 0x400)) B.t_pre = n;
				B.open = false;
			}
			for (const Beat& bt : beats) if (bt.rank == r && bt.cyc > n) fail(n, "PRECHARGE during a read burst");
			if ((a & 0x400) && R.stage == 0) R.stage = 1;
			break;
		}
		case 1: {                                  // AUTO REFRESH
			for (int b = 0; b < 4; b++) {
				if (R.b[b].open) fail(n, "rank %d: refresh with bank %d open", r, b);
				if (!met(R.b[b].t_pre, T_RP, n)) fail(n, "rank %d: refresh within tRP of a precharge", r);
			}
			if (R.stage >= 1 && R.stage < 3) R.stage++;
			R.t_ref = n;
			R.refreshes++;
			break;
		}
		case 0: {                                  // LOAD MODE
			for (int b = 0; b < 4; b++) if (R.b[b].open) fail(n, "rank %d: LOAD MODE with a bank open", r);
			if (R.stage != 3) fail(n, "rank %d: LOAD MODE before PRECHARGE ALL and two refreshes", r);
			if ((a & 0x1FFF) != 0x223) fail(n, "rank %d: mode %03X, expected 223 (burst 8, sequential, CAS 2, single writes)", r, a & 0x1FFF);
			R.stage = 4; R.t_mode = n; R.ready_at = n;
			break;
		}
		default: break;
		}
		// refresh debt, once the rank is set up
		for (int k = 0; k < 2; k++) {
			if (rk[k].ready_at < 0) continue;
			long owed = (long)((n - rk[k].ready_at) * tck / T_REFI) - rk[k].refreshes + 2;
			if (owed > max_owed) max_owed = (int)owed;
			if (owed > 8) { fail(n, "rank %d owes %ld refreshes", k, owed); rk[k].ready_at = n; rk[k].refreshes = 0; }
		}
		// the bus for the next half clock
		drive = false;
		dq = 0xDEAD;
		while (!beats.empty() && beats.front().cyc < n) beats.erase(beats.begin());
		if (!beats.empty() && beats.front().cyc == n) {
			if (dqm_hist[2] != 0) fail(n, "a read beat masked by DQM");
			drive = true;
			dq = mem[beats.front().index];
		}
	}
};

} // namespace

static const uint32_t DDR_BASE = 0x06000000, VBASE = 0x04000000, VBEATS = (1u << 20) / 8;

int main(int argc, char** argv) {
	long count = 30000;
	unsigned seed = 1;
	for (int i = 1; i < argc; i++) {
		std::string a = argv[i];
		if (a == "--count" && i + 1 < argc) count = std::atol(argv[++i]);
		else if (a == "--seed" && i + 1 < argc) seed = (unsigned)std::strtoul(argv[++i], nullptr, 0);
	}
	auto ctx = std::make_unique<VerilatedContext>();
	ctx->commandArgs(argc, argv);
	auto dut = std::make_unique<Vvram_tb_top>(ctx.get());
	std::mt19937 rng(seed);
	Chip chip(10.0);
	std::vector<uint8_t> model(SIZE);
	for (uint32_t i = 0; i < SIZE; i++) model[i] = init_byte(i);
	auto rd32 = [&](uint32_t a) {
		return (uint32_t)model[a] << 24 | (uint32_t)model[a + 1] << 16 | (uint32_t)model[a + 2] << 8 | model[a + 3];
	};
	auto wr32 = [&](uint32_t a, uint32_t v, uint32_t be) {
		if (be & 8) model[a] = v >> 24;
		if (be & 4) model[a + 1] = v >> 16;
		if (be & 2) model[a + 2] = v >> 8;
		if (be & 1) model[a + 3] = v;
	};

	// ---- the CPU's port: rank 0, below 32 MB ----
	struct { bool req = false, we = false, line = false; uint32_t addr = 0, be = 0, wdata[8] = {0}, expect[8] = {0}; int gap = 0; } c;
	long c_done = 0, wrong = 0;
	uint32_t hot = (rng() % 400) * 65536;
	auto c_new = [&]() {
		c.we = rng() % 2; c.line = rng() % 2;
		uint32_t addr = (rng() % 2) ? hot + rng() % 65536 : rng() % (28u << 20);
		c.addr = addr & (c.line ? ~31u : ~3u);
		c.be = c.line ? 0xF : (rng() % 15 + 1);
		for (int k = 0; k < 8; k++) c.wdata[k] = rng();
		if (c.line) for (int k = 0; k < 8; k++) { if (c.we) wr32(c.addr + 4 * k, c.wdata[7 - k], 0xF); c.expect[7 - k] = rd32(c.addr + 4 * k); }
		else { if (c.we) wr32(c.addr, c.wdata[0], c.be); c.expect[0] = rd32(c.addr); }
		c.req = true;
	};

	// ---- Taos's port ----
	enum { T_IDLE, T_WR, T_RD } ts = T_IDLE;
	uint32_t t_beat = 0; int t_n = 0, t_i = 0;
	bool phase2 = false;                       // the speed run: the write combiner's lines only
	long v_done = 0, v_bytes = 0, lines2 = 0, t2_start = 0;
	std::vector<uint8_t> t_exp;
	uint32_t vhot = rng() % (VBEATS - 1024);
	auto beat_off = [&](uint32_t beat) { return VBASE + beat * 8; };

	dut->init = 1; dut->clk = 0; dut->eval();
	for (int i = 0; i < 4; i++) { dut->clk = 1; dut->eval(); dut->clk = 0; dut->eval(); }
	dut->init = 0;

	long cyc = 0, sd = 0, idle = 0, drain = -1, t2_end = 0;
	bool chip_drives = false;
	while (errors < show && idle < 200000) {
		// ---- inputs for the next rising edge ----
		dut->ddr_rd = 0; dut->ddr_we = 0;
		if (dut->ready && !dut->ddr_busy) {
			if (ts == T_IDLE && (phase2 ? lines2 < 4000 : v_done < count)) {
				uint32_t pick = rng() % 8;
				bool wr = phase2 || pick < 5;
				if (wr) {
					// the write combiner's line (4 beats, aligned) or any burst
					bool wc = phase2 || pick < 3;
					t_n = wc ? 4 : 1 + rng() % 8;
					t_beat = (rng() % 2) ? vhot + rng() % 1024 : rng() % (VBEATS - 8);
					if (wc) t_beat &= ~3u;
					ts = T_WR; t_i = 0;
					dut->ddr_addr = DDR_BASE + t_beat; dut->ddr_burstcnt = t_n;
				} else {
					t_n = (pick == 7) ? 128 : 1 + rng() % 16;
					t_beat = (rng() % 2) ? vhot + rng() % 1024 : rng() % (VBEATS - 128);
					ts = T_RD; t_i = 0;
					t_exp.assign(model.begin() + beat_off(t_beat), model.begin() + beat_off(t_beat) + 8 * t_n);
					dut->ddr_addr = DDR_BASE + t_beat; dut->ddr_burstcnt = t_n;
					dut->ddr_rd = 1;
				}
			}
			if (ts == T_WR) {
				uint64_t d = (uint64_t)rng() << 32 | rng();
				uint32_t r = rng() % 8;
				uint8_t be = r < 3 ? 0xFF : r < 4 ? 0x00 : (uint8_t)rng();
				dut->ddr_din = d; dut->ddr_be = be; dut->ddr_we = 1;
				uint32_t off = beat_off(t_beat + t_i);
				for (int k = 0; k < 8; k++) if (be >> k & 1) model[off + k] = (uint8_t)(d >> (8 * k));
				if (++t_i == t_n) { ts = T_IDLE; v_done++; v_bytes += 8 * t_n; if (phase2) lines2++; }
			}
		}
		if (!phase2 && !c.req && dut->ready && c_done < count) {
			if (c.gap > 0) c.gap--; else if (rng() % 3 == 0) c_new();
		}
		dut->b_req = c.req; dut->b_we = c.we; dut->b_line = c.line; dut->b_addr = c.addr >> 2; dut->b_be = c.be;
		for (int k = 0; k < 8; k++) dut->b_wdata[k] = c.wdata[k];

		// ---- the controller's rising edge ----
		dut->clk = 1; dut->eval(); cyc++;
		if (dut->dq_oe && chip_drives) fail(sd, "the controller and the chip both drive the bus");
		bool progress = false;
		if (dut->ddr_dout_ready && ts == T_RD) {
			uint64_t got = dut->ddr_dout;
			for (int k = 0; k < 8; k++)
				if ((uint8_t)(got >> (8 * k)) != t_exp[8 * t_i + k]) {
					if (wrong++ < show) std::printf("VRAM read at beat %u+%d byte %d: want %02X got %02X\n", t_beat, t_i, k,
						t_exp[8 * t_i + k], (uint8_t)(got >> (8 * k)));
					break;
				}
			if (++t_i == t_n) { ts = T_IDLE; v_done++; }
			progress = true;
		}
		if (c.req && dut->b_ack) {
			int words = c.we ? 0 : c.line ? 8 : 1;
			for (int k = 0; k < words; k++) {
				uint32_t got = dut->b_rdata[c.line ? k : 0];
				if (got != c.expect[c.line ? k : 0] && wrong++ < show)
					std::printf("CPU %s at %08X: word %d want %08X got %08X\n", c.line ? "line" : "word", c.addr, k, c.expect[c.line ? k : 0], got);
			}
			c.req = false; c.gap = 1; c_done++; progress = true;
		}
		if (dut->ddr_we && !dut->ddr_busy) progress = true;
		idle = progress ? 0 : idle + 1;

		// ---- the SDRAM's rising edge (its clock is the controller's inverted) ----
		dut->clk = 0; dut->eval();
		bool drv; uint16_t dq;
		chip.edge(sd, dut->SDRAM_nCS, dut->SDRAM_nRAS, dut->SDRAM_nCAS, dut->SDRAM_nWE, dut->SDRAM_BA,
		          dut->SDRAM_A, dut->SDRAM_DQMH << 1 | dut->SDRAM_DQML, dut->dq_oe, dut->dq_out, drv, dq);
		chip_drives = drv;
		dut->dq_in = dq;
		dut->eval();
		sd++;

		// ---- the speed run, once the mixed traffic is done ----
		if (!phase2 && v_done >= count && c_done >= count && ts == T_IDLE && !c.req) {
			phase2 = true; t2_start = cyc;
		}
		if (phase2 && lines2 >= 4000 && ts == T_IDLE) {
			if (drain < 0) { drain = 400; t2_end = cyc; }   // let the last line reach the chip
			else if (--drain == 0) break;
		}
	}
	long t2 = t2_end - t2_start;
	dut->final();

	long bad = 0;
	for (uint32_t i = 0; i < SIZE / 2; i++) {
		uint32_t off = Chip::offset_of(i);
		uint16_t want = (uint16_t)(model[off] << 8 | model[off + 1]);
		if (chip.mem[i] != want && bad++ < show) std::printf("MEMORY at %08X: want %04X, the chip holds %04X\n", off, want, chip.mem[i]);
	}
	std::printf("VRAM bursts %ld, CPU requests %ld, %ld wrong; protocol errors %d; memory differences %ld\n",
		v_done, c_done, wrong, errors, bad);
	std::printf("write combiner lines: %ld in %ld clocks, %.1f clocks a 32-byte line (%.0f MB/s at 100 MHz)\n",
		lines2, t2, (double)t2 / (lines2 ? lines2 : 1), lines2 ? 32.0 * lines2 / (t2 * 10e-9) / 1e6 : 0.0);
	bool ok = wrong == 0 && errors == 0 && bad == 0 && idle < 200000 && lines2 >= 4000;
	if (idle >= 200000 && phase2) std::printf("speed run so far: %ld lines in %ld clocks, %.1f a line\n", lines2, cyc - 200000 - t2_start, (double)(cyc - 200000 - t2_start) / (lines2 ? lines2 : 1));
	if (idle >= 200000) std::printf("stuck: no progress for 200000 clocks (CPU req %d we %d line %d addr %08X ack %d; Taos state %d busy %d)\n",
		c.req, c.we, c.line, c.addr, dut->b_ack, (int)ts, dut->ddr_busy);
	std::printf("%s\n", ok ? "RESULT: PASS" : "RESULT: FAIL");
	return ok ? 0 : 1;
}
