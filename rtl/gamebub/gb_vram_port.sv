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
//     with each we that busy lets through. Each beat is written as its two
//     32-bit words with their byte enables (a word with none is skipped):
//     the controller writes a whole line only without masks.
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

	typedef enum logic [2:0] { S_IDLE, S_RLINE, S_RBEAT, S_WWORD, S_WNEXT } state_t;
	state_t       st = S_IDLE;
	logic [26:3]  a;                 // the next beat's SDRAM address (in beats)
	logic [8:0]   n;                 // beats still to come or go
	logic         have;              // lbuf holds the line of a
	logic [26:5]  have_l;
	logic [255:0] lbuf;
	logic [63:0]  wbeat;
	logic  [7:0]  wbe;
	logic         whalf;             // the beat's second word (bytes 4..7)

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
				wbeat <= ddr_din;
				wbe   <= ddr_be;
				whalf <= 1'b0;
				st    <= S_WWORD;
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
			end
		end
		S_RBEAT: begin
			ddr_dout       <= {sw(lw1), sw(lw0)};
			ddr_dout_ready <= 1'b1;
			a <= a + 1'd1;
			n <= n - 1'd1;
			st <= (n == 9'd1) ? S_IDLE : S_RLINE;
		end

		// write: the beat's two words, each with its byte enables
		S_WWORD: begin
			if (m_req) begin
				if (m_ack) begin
					m_req <= 1'b0;
					whalf <= 1'b1;
					if (whalf) st <= S_WNEXT;
				end
			end
			else if ((whalf ? wbe[7:4] : wbe[3:0]) == 4'h0) begin
				whalf <= 1'b1;
				if (whalf) st <= S_WNEXT;
			end
			else begin
				m_req   <= 1'b1;
				m_we    <= 1'b1;
				m_line  <= 1'b0;
				m_addr  <= {a, whalf};
				m_be    <= swbe(whalf ? wbe[7:4] : wbe[3:0]);
				m_wdata <= {224'd0, sw(whalf ? wbeat[63:32] : wbeat[31:0])};
			end
		end
		S_WNEXT: begin
			// the burst's next beat comes with we while busy is low
			if (n == 9'd1) st <= S_IDLE;
			else if (ddr_we) begin
				a     <= a + 1'd1;
				n     <= n - 1'd1;
				wbeat <= ddr_din;
				wbe   <= ddr_be;
				whalf <= 1'b0;
				st    <= S_WWORD;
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
	assign ddr_busy = !((st == S_IDLE) || (st == S_WNEXT && n != 9'd1));

endmodule

`default_nettype wire
