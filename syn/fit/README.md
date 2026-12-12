# Fit and timing check: the Pippin on the Game Bub

The Pippin machine of `../BandaiPippin_MiSTer` (`edcb91a`), as imported into
`rtl/pippin/`, built alone (out of context) for the Game Bub rev 4's
XC7A100T-1CSG324 with Vivado 2025.2. It goes through place and route, and
the timing is checked with the CPU clock at the Pippin's own 66.67 MHz
(15.0 ns) and the memory clock at 100 MHz (10.0 ns).

    .\syn\fit\run_fit.ps1 pip9 15.0 10.0 1 BTB_BITS=9 ITT_BITS=9

`fit_top.sv` ties every input of `Pippin_system` to a port and leaves open only
the test-bench outputs: the trace, the CPU's memory port, the debug words. The
framework, the SDRAM controllers and the video, audio and host glue are not
in it. Ethernet (MACE, `Pippin_enet`) is still built, with `net_on` held low.

## Results (2026-12-12, post-route)

| | `pip9`: BTB and ITT 512 entries | `pipdef`: MiSTer's 2048 / 4096 |
|---|---|---|
| LUTs | 43,190 (68 %), 4,504 as RAM | 47,879 (76 %) |
| Flip-flops | 24,588 (19 %) | 25,366 (20 %) |
| Slices | 13,146 (83 %) | 13,672 (86 %) |
| Block RAM tiles | 65 (49 RAMB36 + 32 RAMB18) | 69.5 |
| DSP | 26 | 26 |
| CPU clock, 15.0 ns | met, WNS +0.372 ns (about 68.4 MHz) | met, WNS +0.049 ns |
| Memory clock, 10.0 ns | met, +1.204 ns | met, +0.940 ns |

Both use the 603's own 8 KB two-way caches (`IC_IDXW` = `DC_IDXW` = 7), in LUT
RAM, and no L2 (the Pippin has none). `pip9` is the Game Bub configuration.
Its worst path is the data cache's tag RAM into the MMU (`dcache/tagway[0]` to
`mmu/w_i`, 14 levels), the address translation and cache lookup in one cycle
that the MiSTer README names as its slow path. `pipdef`'s worst path is the
BTB metadata written from `fold_prev_pc`.

Where `pip9` goes:

| Block | LUTs | Block RAM |
|---|---|---|
| CPU (DSPPC603) | 26,022 | 3 RAMB36 + 22 RAMB18 |
| &nbsp;&nbsp;FPU | 6,658 | |
| &nbsp;&nbsp;D-cache / I-cache | 3,856 / 2,342 | (LUT RAM) |
| &nbsp;&nbsp;MMU | 2,247 | 4 RAMB18 |
| Machine | 15,306 | 41 RAMB36 + 10 RAMB18 |
| &nbsp;&nbsp;Grand Central (DMA, MESH, Curio, AWACS, ESCC, SWIM3, MACE) | 9,154 | 3 + 1 |
| &nbsp;&nbsp;Save flash (128 KB) | 574 | **32 RAMB36** |
| &nbsp;&nbsp;Disks / CD | 2,260 | 2 + 2 |
| &nbsp;&nbsp;ADB, Cuda, Taos | 1,009 / 898 / 400 | |
| Video scan-out (`Pippin_taosvideo`) | 756 | 4 RAMB36 |
| VRAM write combiner, clock crossings | 1,182 | |

## The whole core: estimate

The Pippin draws 640 x 480. The framework's own double buffer in block RAM
cannot hold that: it needs about 150 tiles at 8 bits a pixel. The estimate
below uses the method of the Minimig port (`apolkosnik/Minimig_GameBub`,
framework patches `0003-external-picture` and `0005-own-frames`). The core
keeps its two frames itself, and the framework only times them.

Two 640 x 480 frames at 8 bits a pixel are 4.9 Mbit. The 512 KiB SRAM holds
4.2 Mbit of them and block RAM holds the rest, about 20 tiles. In the
Pippin's 256-colour mode, each pixel stores its colour-table index, which is
looked up as the pixel is shown, so the colours are exact. Its
thousands-of-colours mode would be dithered.

| | LUTs | Block RAM tiles |
|---|---|---|
| Pippin machine (`pip9`) | 43.2k | 65 |
| Framework and glue, from the Mac LC port | ~9.7k | ~8 (overlay and the rest) |
| Frame store and line buffers | ~1.5k | ~24 |
| **Total** | **~54.4k (86 %)** | **~97 of 135** |

Moving the save flash to SDRAM would free another 32 tiles. With that much
headroom, 9 bits a pixel would also fit: about 37 tiles for the frames'
remainder.

Not checked yet: the whole build with the framework, which would confirm the
LUT, slice and timing figures above.

## How fast can the CPU go? (2026-12-12)

The same `pip9` machine, out of context, with the CPU clock tightened (memory
still at 100 MHz):

    .\syn\fit\run_fit.ps1 cpu75 13.333 10.0 1 BTB_BITS=9 ITT_BITS=9
    .\syn\fit\run_fit.ps1 cpu80 12.5 10.0 1 BTB_BITS=9 ITT_BITS=9

| Target | CPU WNS | Failing endpoints | Reached |
|---|---|---|---|
| 66.67 MHz (`pip9`) | +0.372 ns | 0 | met |
| 75 MHz (13.333 ns) | -0.115 ns | 12 | about 74.4 MHz |
| 80 MHz (12.5 ns) | -0.639 ns | 487 | about 76 MHz |

The memory clock met 100 MHz in both. The worst paths at 80 MHz are three
families, so about 76 MHz is the ceiling without changing the CPU:

* the data cache's tag RAM into the instruction cache's line registers
  (`dcache/tagway` to `icache/way[].lut.q`): the only family failing at 75;
* the FPU's rounding (`fpu/rn_q` to `fpu/fin_den`, `fin_result`), the path
  that held the 7300 to 63 MHz;
* the BTB's metadata written from `mem_own_left_q` (LUT RAM inputs).

A register on the first family alone would very likely give 75 MHz, the
speed of the Performa 6200's 603. Going past 76 MHz needs all three cut.
