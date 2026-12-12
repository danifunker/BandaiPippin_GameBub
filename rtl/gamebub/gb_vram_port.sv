// ============================================================================
// gb_vram_port.sv: Taos's VRAM, the machine's DDR3 port (MiSTer's DDRAM:
// Avalon bursts of 64-bit beats), on the SDRAM controller's memory port (the
// CPU port's protocol: 32-byte lines, or words with byte enables).
//
// On MiSTer the Pippin keeps its 1 MB of VRAM in DDR3 at byte 3000_0000
// (Pippin_taosvideo DDR_BASE). Here it is SDRAM chip 1: VBASE + (ddr_addr -
// DDR_BASE) * 8. Only Taos uses the VRAM, both for the CPU's accesses and for
// the scan-out, so the bytes only have to come back as they went in. A beat's
// byte i (bits 8i+7..8i, be[i]) is the SDRAM's byte at offset + i.
//
// The port, as Pippin_taosvideo drives it (it holds a command against busy):
//   - read: rd with the address and a count; the beats come back in order,
//     one per dout_ready. Each 32-byte line is read once and its beats given
//     from it (the scan-out's bursts are long, the CPU's one beat or four);
//   - write: we with the address, the count and the first beat; then a beat
//     with each we that busy lets through. The beats of one 32-byte line are
//     gathered, with their byte enables, and the line goes out as one write
//     with its byte mask (m_lbe: Pippin_sdram's import patch makes it one
//     SDRAM burst with DQM) once its last beat or the burst's has come; a
//     line with no byte enabled is skipped. (Up to 2026-12-12 each beat went
//     as two word writes, each with its own ACTIVE and PRECHARGE: about four
//     times slower for the CPU's frame-buffer stores, which Pippin_vramwc
//     sends as masked lines.)
// The line read is not kept past its burst, so a write never leaves it stale.
//
// SPDX-License-Identifier: GPL-3.0-or-later
// ============================================================================
`default_nettype none

module gb_vram_port #(
	parameter logic [28:0] DDR_BASE = 29'h0600_0000,   // in 64-bit beats (byte 3000_0000)
	parameter logic [26:0] VBASE    = 27'h400_0000      // SDRAM byte offset: chip 1 (rank 1)
)(
	input  wire          clk,
	input  wire          reset,

	// the machine's DDR3 port
	output logic         ddr_busy,
	input  wire   [7:0]  ddr_burstcnt,
	input  wire  [28:0]  ddr_addr,
	output logic [63:0]  ddr_dout,
	output logic         ddr_dout_ready,
	input  wire          ddr_rd,
	input  wire  [63:0]  ddr_din,
	input  wire   [7:0]  ddr_be,
	input  wire          ddr_we,

	// the memory port (req held until ack)
	output logic         m_req,
	output logic         m_we,
	output logic         m_line,
	output logic [26:2]  m_addr,
	output logic  [3:0]  m_be,
	output logic [31:0]  m_lbe,          // a line write's byte enables (bit j: bits 8j+7..8j)
	output logic [255:0] m_wdata,
	input  wire          m_ack,
	input  wire  [255:0] m_rdata
);

	function automatic [31:0] sw(input [31:0] x);
		sw = {x[7:0], x[15:8], x[23:16], x[31:24]};
	endfunction
	function automatic [3:0] swbe(input [3:0] b);
		swbe = {b[0], b[1], b[2], b[3]};
	endfunction

	typedef enum logic [2:0] { S_IDLE, S_RLINE, S_RBEAT, S_WDEC, S_WLINE, S_WNEXT } state_t;
	state_t       st = S_IDLE;
	logic [26:3]  a;                 // the next beat's SDRAM address (in beats)
	logic [8:0]   n;                 // beats still to come or go
	logic         have;              // lbuf holds the line of a
	logic [26:5]  have_l;
	logic [255:0] lbuf;
	logic [255:0] wline;             // the line being gathered
	logic [31:0]  wmask;             // ... its byte enables

	// a beat into the line being gathered: at beat address ba, words 2j and 2j+1
	task automatic put(input [26:3] ba, input [63:0] d, input [7:0] be);
		wline[255 - 64 * ba[4:3] -: 32] <= sw(d[31:0]);
		wline[223 - 64 * ba[4:3] -: 32] <= sw(d[63:32]);
		wmask[31 - 8 * ba[4:3] -: 4]    <= swbe(be[3:0]);
		wmask[27 - 8 * ba[4:3] -: 4]    <= swbe(be[7:4]);
	endtask

	wire [26:3] beat_a = VBASE[26:3] + 24'(ddr_addr - DDR_BASE);
	// the line's beat j: words 2j and 2j+1 of the line (word 0 in bits 255:224)
	wire  [1:0] j      = a[4:3];
	wire [31:0] lw0    = lbuf[255 - 64 * j -: 32];
	wire [31:0] lw1    = lbuf[223 - 64 * j -: 32];

	always_ff @(posedge clk) begin
		ddr_dout_ready <= 1'b0;
		case (st)
		S_IDLE: begin
			have <= 1'b0;
			if (ddr_rd) begin
				a  <= beat_a;
				n  <= {1'b0, ddr_burstcnt};
				st <= S_RLINE;
			end
			else if (ddr_we) begin
				a     <= beat_a;
				n     <= {1'b0, ddr_burstcnt};
				wmask <= 32'd0;
				put(beat_a, ddr_din, ddr_be);
				st    <= S_WDEC;
			end
		end

		// read: the line of a, unless it is the one held
		S_RLINE: begin
			if (have && have_l == a[26:5]) st <= S_RBEAT;
			else if (m_req && m_ack) begin
				m_req  <= 1'b0;
				lbuf   <= m_rdata;
				have   <= 1'b1;
				have_l <= a[26:5];
				st     <= S_RBEAT;
			end
			else if (!m_req) begin
				m_req  <= 1'b1;
				m_we   <= 1'b0;
				m_line <= 1'b1;
				m_addr <= {a[26:5], 3'b000};
				m_be   <= 4'hF;
				m_lbe  <= 32'hFFFF_FFFF;
			end
		end
		S_RBEAT: begin
			ddr_dout       <= {sw(lw1), sw(lw0)};
			ddr_dout_ready <= 1'b1;
			a <= a + 1'd1;
			n <= n - 1'd1;
			st <= (n == 9'd1) ? S_IDLE : S_RLINE;
		end

		// write: gather the line's beats; at its last beat or the burst's, write it
		S_WDEC: st <= (a[4:3] == 2'd3 || n == 9'd1) ? S_WLINE : S_WNEXT;
		S_WLINE: begin
			if (m_req) begin
				if (m_ack) begin
					m_req <= 1'b0;
					wmask <= 32'd0;
					st    <= (n == 9'd1) ? S_IDLE : S_WNEXT;
				end
			end
			else if (wmask == 32'd0)
				st <= (n == 9'd1) ? S_IDLE : S_WNEXT;
			else begin
				m_req   <= 1'b1;
				m_we    <= 1'b1;
				m_line  <= 1'b1;
				m_addr  <= {a[26:5], 3'b000};
				m_be    <= 4'hF;
				m_wdata <= wline;
				m_lbe   <= wmask;
			end
		end
		S_WNEXT: begin
			// the burst's next beat comes with we while busy is low
			if (ddr_we) begin
				a <= a + 1'd1;
				n <= n - 1'd1;
				put(a + 1'd1, ddr_din, ddr_be);
				st <= S_WDEC;
			end
		end
		default: st <= S_IDLE;
		endcase

		if (reset) begin
			st             <= S_IDLE;
			m_req          <= 1'b0;
			ddr_dout_ready <= 1'b0;
			have           <= 1'b0;
		end
	end

	// a command or a write's next beat is taken only in these states
	assign ddr_busy = !((st == S_IDLE) || st == S_WNEXT);

endmodule

`default_nettype wire
