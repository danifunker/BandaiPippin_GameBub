// ============================================================================
// gb_mem_arb.sv: two masters of the CPU port's protocol (req held until ack;
// a 32-byte line, or a word with byte enables) on one memory port, the
// SDRAM controller's (gb_sdram).
//
// Master A may ask for several lines at once (a_nl) and is told of each
// line read (a_lvalid) and each line write's data taken (a_wtake); master
// B (the CPU) asks for one.
//
// When both ask, master B (the CPU, which waits for its line) is taken first,
// unless A says it must go first (a_pri: Taos's posted writes have filled
// their slots, which holds the CPU's stores; or a read, the scan-out's or the
// CPU's). Each master only asks again some clocks after its ack, so neither
// keeps the other out. A master keeps the port until its ack; then the port's req is low
// for one clock, which gb_sdram needs to take the next request (it
// ignores a req that stayed up past its ack).
//
// SPDX-License-Identifier: GPL-3.0-or-later
// ============================================================================
`default_nettype none

module gb_mem_arb (
	input  wire          clk,
	input  wire          reset,

	input  wire          a_req, a_we, a_line,
	input  wire  [26:2]  a_addr,
	input  wire   [3:0]  a_be,
	input  wire   [3:0]  a_nl,
	input  wire          a_pri,
	input  wire  [31:0]  a_lbe,
	input  wire  [255:0] a_wdata,
	output logic         a_ack,
	output logic         a_lvalid,
	output logic         a_wtake,

	input  wire          b_req, b_we, b_line,
	input  wire  [26:2]  b_addr,
	input  wire   [3:0]  b_be,
	input  wire  [31:0]  b_lbe,
	input  wire  [255:0] b_wdata,
	output logic         b_ack,

	output logic         m_req, m_we, m_line,
	output logic [26:2]  m_addr,
	output logic  [3:0]  m_be,
	output logic  [3:0]  m_nl,
	output logic [31:0]  m_lbe,
	output logic [255:0] m_wdata,
	input  wire          m_ack,
	input  wire          m_lvalid,
	input  wire          m_wtake
	// the read data goes to both masters as it is (m_rdata), valid with ack or lvalid
);

	typedef enum logic [1:0] { S_FREE, S_A, S_B, S_GAP } state_t;
	state_t st = S_FREE;

	// a master's req stays up for a clock after its ack (its own register):
	// not a new request
	logic a_done, b_done;

	always_ff @(posedge clk) begin
		case (st)
		S_FREE:
			if (a_req && !a_done && (a_pri || !(b_req && !b_done))) st <= S_A;
			else if (b_req && !b_done) st <= S_B;
		S_A: if (m_ack) st <= S_GAP;
		S_B: if (m_ack) st <= S_GAP;
		S_GAP: st <= S_FREE;
		endcase
		// (a master that has already let its req go at the ack is not marked:
		// otherwise a new request right after would wait for ever; found by
		// sim/vram, 2026-12-12)
		if (st == S_A && m_ack && a_req) a_done <= 1'b1;
		if (st == S_B && m_ack && b_req) b_done <= 1'b1;
		if (!a_req) a_done <= 1'b0;
		if (!b_req) b_done <= 1'b0;
		if (reset) begin
			st     <= S_FREE;
			a_done <= 1'b0;
			b_done <= 1'b0;
		end
	end

	wire sel_b = (st == S_B);
	assign m_req   = (st == S_A) ? a_req : (st == S_B) ? b_req : 1'b0;
	assign m_we    = sel_b ? b_we    : a_we;
	assign m_line  = sel_b ? b_line  : a_line;
	assign m_addr  = sel_b ? b_addr  : a_addr;
	assign m_be    = sel_b ? b_be    : a_be;
	assign m_nl    = sel_b ? 4'd1    : a_nl;
	assign m_lbe   = sel_b ? b_lbe   : a_lbe;
	assign m_wdata = sel_b ? b_wdata : a_wdata;
	assign a_ack   = (st == S_A) && m_ack;
	assign a_lvalid = (st == S_A) && m_lvalid;
	assign a_wtake  = (st == S_A) && m_wtake;
	assign b_ack   = (st == S_B) && m_ack;

endmodule

`default_nettype wire
