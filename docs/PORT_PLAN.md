# Bandai Pippin on Game Bub: port plan

The Pippin core of `../BandaiPippin_MiSTer` (the DSPPC603 CPU and the Pippin's
chips) on the Game Bub rev 4. The approach is the Mac LC port's
(`../MacLC_GameBub`): the machine is imported unchanged except for listed
patches, and a thin Game Bub layer (`rtl/gamebub/`) goes around it. The
picture follows the Minimig port (`apolkosnik/Minimig_GameBub`), which shows
more than the framework's own frame buffers can hold.

## 1. Decisions (2026-12-12)

| | |
|---|---|
| Machine | The Pippin first, the Performa 6200 later. The 7300 was dropped: at ~63 MHz on this FPGA it runs at half a real 604/120, and a core should run at its machine's speed |
| CPU clock | 66.67 MHz, the Pippin's own. The fit meets it with +0.37 ns (`syn/fit/README.md`) |
| CPU sizes | The 603's 8 KB two-way caches, BTB and indirect target table of 512 entries (`BTB_BITS=9`, `ITT_BITS=9`) |
| Picture | 640 x 480, one to one on the 800 x 480 panel, kept by the core in two frames of its own (framework patches, section 4) |
| Framework | v1.1.0 (`ea5a519`) with the Minimig port's five patches in `patches/framework/`, applied by `tools/patch_framework.sh` |
| Licence | GPL-3.0-or-later. The machine is GPL-2.0-or-later (as the 7300 core), the Minimig patches and any code taken from that port are GPL-3.0-or-later, and the framework is used modified under its GPL-2.0-or-later option |
| Repository | https://github.com/danifunker/BandaiPippin_GameBub (0.9.0 to 0.9.2, 2026-12-15, previews) |

## 2. Budget

The machine alone, post-route (`syn/fit/`): 43.2k LUTs, 65 block RAM tiles,
CPU timing met at 66.67 MHz. The whole core is estimated at ~54k LUTs (86 %)
and ~97 of 135 tiles. That is the machine, ~9.7k LUTs of framework and glue
from the Mac LC port, and a frame store of about 1.5k LUTs and 24 tiles.

The save flash is 32 of the machine's tiles (128 KB in block RAM, as on
MiSTer). It stays there unless block RAM runs short. It could then move to
SDRAM chip 1 behind a small cache.

## 3. Clocks

One MMCM from the board's 50 MHz, VCO 800 MHz (x16):

| Output | Divide | Frequency | Use |
|---|---|---|---|
| CPU | 12 | 66.67 MHz | `clk`: DSPPC603 and the machine |
| Memory, system | 8 | 100 MHz | `clk_b`: SDRAM, VRAM, disks, video scan-out. It is also the framework's system clock, because the machine's picture and block devices already run in it |
| SPI | 5 | 160 MHz | MCU link (at least 160 MHz) |
| Display | N | ~29.6 MHz (N = 27) | Panel. Chosen from the framework's range for the frame period, as Minimig does |

Risk: the framework has run at 28-33 MHz system clocks in the cores seen so
far. If 100 MHz does not close timing, the fallback is a 50 MHz system clock
with the video and block-device ports crossed over.

## 4. Picture: the core keeps its frames

The framework's own frame buffers are block RAM, two frames at the core's
size. At 640 x 480 x 8 bits they need ~150 tiles, more than the chip has. The
Minimig patches solve this:

* `0005-own-frames`: the framework builds no frame buffers. It still reads
  `dataEnable`, `hblank` and `vblank`, decides which of two frames is
  written (`frames.write`, `frames.drop`) and which is shown, and tells the
  core (`external.frame`).
* `0003-external-picture`: the framework names each pixel shown (`external.x`,
  `.y`), and the core answers with its 24-bit colour `externalLatency` = 12
  clocks later. On the panel, which is a rotated panel scanned in columns of
  the landscape picture, `x` stays constant through a scan line and `y`
  counts the rows.
* `0001`, `0002`, `0004`: per-direction scaling, 720p HDMI and fitting
  across. These come with the set; `0003` and `0005` are written on top of
  them.

The frame store (`gb_fb`, new; Minimig's `gb_fb.sv` is the reference):

* Two frames of 640 x 480 at 8 bits a pixel: 614,400 bytes. The 512 KiB SRAM
  holds 524,288 of them and block RAM the other 90,112 (~20 tiles).
* Two frames are required. The panel is read in columns while the Pippin
  draws rows, so one frame shown while being written would tear diagonally.
* The column a panel scan line needs (480 pixels) is read from the SRAM
  ahead into a line buffer, between the writes of the picture coming in.
  HDMI reads rows the same way.
* Colour: in the Pippin's 8-bit modes the store keeps each pixel's CLUT
  index. A copy of Taos's CLUT at the output gives the exact 24-bit colour.
  This needs Taos's pre-CLUT index brought out of `Pippin_taosvideo`, an
  import patch. In the 16-bit (thousands) mode the store keeps RGB 3-3-2
  with an ordered dither, and a per-frame flag says which. **The first
  version** stores dithered 3-3-2 from the 24-bit output in every mode, with
  no patch.
* Interlace: the core's progressive mode (`vid_progressive`) gives all 480
  lines each frame. NTSC and PAL both show 640 x 480.

## 5. Memory

`SdramV0(chips = 2)`: the two 32 MiB chips share one bus and differ only in
chip select. `Pippin_sdram` already drives two ranks on one bus, for the
MiSTer 128 MB board, with rank = offset bit 26. One controller serves both
chips, with `cs = {~nCS, nCS}`: `gb_sdram`, from `Pippin_sdram`, rewritten
for the Game Bub (below).

| Where | What |
|---|---|
| Chip 0 (rank 0), 0-32 MB | Pippin RAM (5, 13 or 21 MB) from 0; the 4 MB ROM at the top (`rom_at`), loaded by the host through the controller's upload port |
| Chip 1 (rank 1), 64-96 MB | Taos VRAM (1 MB), the machine's `ddr_*` port, through an adapter |
| SRAM, 512 KiB | The frame store (section 4) |
| Block RAM | The save flash (128 KB), Grand Central's NVRAM (8 KB), the caches' tags, line buffers |

Two clients share the controller, each on a port of its own (the CPU
first, then the VRAM; until 2026-12-13 through an arbiter, `gb_mem_arb`):
the CPU's line port (`b_*`, 32-byte lines from `DSPPC603_memcdc`) and the
VRAM's `ddr_*` (64-bit beats, bursts from `Pippin_ddrarb`) through
`gb_vram_port`. The VRAM scan-out reads about
18 MB/s at 8 bits a pixel and 37 MB/s at 16.

**VRAM writes (2026-12-12).** On the board Racing Days drew choppily while
it ran at full speed: the CPU's frame-buffer stores reach the VRAM port as
32-byte lines with a byte mask (`Pippin_vramwc`), and `gb_vram_port` wrote
each as up to eight word writes, each with its own ACTIVE and PRECHARGE
(about 110 memory clocks a line, ~29 MB/s; MiSTer's VRAM is in DDR3, apart
from the RAM). Now the line's beats are gathered and written in one burst,
the mask on DQM (`Pippin_sdram`'s `lbe`, an import patch): 32 clocks a
line, 100 MB/s, measured by `sim/vram/run.sh`. That bench (the adapter,
the arbiter and the controller against the MiSTer core's SDRAM chip model,
random masked bursts and CPU traffic together) also found an arbiter hang:
a master that let its request go on the clock its answer was marked was
never served again (fixed in `gb_mem_arb`).

**Still about half speed (2026-12-12).** With the burst writes the board
still drew Racing Days at about half the real console's rate.
`sim/vidload/run.sh --table` measures why: Taos's real scan-out
(`Pippin_taosvideo`, 640 x 480 NTSC shown progressive) with modelled CPU
traffic, on the Game Bub's memory and on a model of MiSTer's (the VRAM in
DDR3 with a 24-clock read latency, the RAM alone on the SDRAM). Two kinds
of time were lost: every 32-byte line, the scan-out's included, opened and
closed its own row; and a VRAM write held Taos's port until it was in the
SDRAM. Now:

- `gb_sdram` (the controller, no longer an import patch) serves up to 15
  consecutive lines of one 1 KB row in one request: one ACTIVE, the READs
  or WRITEs back to back, one PRECHARGE. Each line read is passed on as it
  comes (`lvalid`); a write takes each line's data and mask in turn (`wtake`);
- `gb_vram_port` posts writes: Taos's beats go into eight line slots (a
  block RAM) one a clock, and the slots go out oldest first, consecutive
  lines as one run (up to 4). The scan-out's 32-beat bursts are read as
  runs of 4 lines and do not wait for the posted writes (a line written as
  the beam reads it may show its older bytes for a frame); the CPU's reads
  wait only for a posted write to their own line;
- the CPU goes first unless all eight slots are full: the CPU waits for
  its lines, the posted writes do not.

Measured (MB/s, 2 frames; CPU traffic paced by a 12-clock crossing):

| Load | Picture | Before | Now | MiSTer model |
|---|---|---|---|---|
| Copy, RAM to VRAM (a line read, 12 clocks of work, a store) | 8-bit | 46 | 58 | 68 |
| | 16-bit | 35 | 51 | 68 |
| CPU stores to the VRAM only | 8-bit | 81 | 145 | 182 |
| | 16-bit | 62 | 126 | 175 |
| Copy within the VRAM | 8-bit | 33 | 37 | 53 |
| CPU's RAM reads only (latency, clocks) | 8-bit | 83 (27) | 82 (27) | 94 (22) |

The scan-out was never late. `sim/vram/run.sh` (correctness against the
chip model) runs the same path, with scan-out reads allowed older bytes;
taking away the check of a CPU read against the posted writes makes it fail.

**Both chips at once (2026-12-13).** The two chips share their pins but
each has its own chip select, so only one moves data at a time, but a row
can be opened (ACTIVE, two clocks) or closed (PRECHARGE, three) on one while
the other moves data. `gb_sdram` now has a request slot per port (A the
VRAM, B the CPU, the ROM upload in B's) and opens a slot's row as soon as
its chip is free, on the clock the request comes if it can; the data pins
go to one slot at a time, and the CPU, its row open, takes them from a VRAM
run between two of its lines (the VRAM row stays open, the run carries on
after). Cutting into a line's WRITEs as well, or into the scan-out runs
less, measured worse: Taos waits for a whole scan-out burst before posting
the CPU's next store, so a CPU line in the middle of the burst delays the
stores; the CPU's RAM reads gain more than the copy loses.
`sim/vram/sdram_chip.h` now also checks the pins between the chips and the
FPGA: both chips driving, one chip's burst the clock after the other's, the
FPGA's output enable within two clocks of a chip driving (each caught by a
deliberately broken timing).

| Load | Picture | 2026-12-12 | Now | MiSTer model |
|---|---|---|---|---|
| Copy, RAM to VRAM | 8-bit | 57.9 | 61.4 | 67.7 |
| | 16-bit | 50.7 | 54.1 | 67.7 |
| Copy, 40 clocks of work a line | 8-bit | 39.5 | 41.5 | 42.7 |
| | 16-bit | 36.6 | 37.7 | 42.7 |
| CPU stores to the VRAM only | 8-bit | 145 | 152 | 182 |
| | 16-bit | 126 | 133 | 175 |
| Copy within the VRAM | 8-bit | 37.4 | 38.5 | 53.2 |
| | 16-bit | 33.0 | 34.0 | 51.6 |
| CPU's RAM reads only (latency, clocks) | 8-bit | 82.0 (27.0) | 89.5 (23.7) | 94.0 (22.0) |
| | 16-bit | 73.7 (31.4) | 85.0 (25.7) | 94.0 (22.0) |

What is left is the VRAM's own chip: the CPU's VRAM stores and reads and
the scan-out are all on chip 1, so nothing overlaps them; a copy within the
VRAM waits on the SDRAM's read latency where MiSTer's DDR3 runs beside it.

## 6. Files and disks (the host)

The framework's on-demand files (v1.1.0), served by `gb_host` with
`gb_maccd` (the CD) and, later, the saves:

| File (files.json id) | Use |
|---|---|
| Boot ROM (3) | `boot.rom` (Kinka 1.0, 1.2, 1.3, GM flash), 4 MB, loaded into SDRAM before the CPU runs |
| CD image (0, with 5 and 6) | `.cue/.bin`, `.bin`, `.iso` or `.toast`, read on demand: the selected file, its `.cue` and `.bin` of the same name |
| Save flash | `Pippin flash.sav`, 136 KB (flash and NVRAM), loaded at start, written back on change (the MiSTer core's `fl_ld_*` and `nv_ld_*` ports); not done yet |
| Hard disk | Optional, SCSI ID 0, data only; not planned |

**The CD (done 2026-12-12).** `Pippin_scsidisk` talks to MiSTer Main's Mac CD
layer in its newer "optimized" contract: answers (INQUIRY, MODE SENSE, READ
TOC, READ SUB-CHANNEL, Q SUBCODE, AUDIO STATUS) are read from a response
window at block `7E000000 + opcode << 16 + CDB bytes`; transport commands
(play, pause, stop, eject) are written to a command window at `7D000000`;
the audio reads "the next frame at the playhead" from `7C000000`; the TOC
blob's header is read at `7FFF0000`.

`rtl/gamebub/gb_maccd.sv` is that Main part in logic. The image handling (the
`.cue` through `gb_cue`, raw or 2048-byte sectors, the MCU's FileRead) is the
Mac LC port's `gb_blockdev`; the answers and the audio player (playhead,
scan, the volume and channel routing of MODE SELECT page 0E) are
`mac_cdrom_resp.cpp` and `mac_cdrom_play.cpp`, byte for byte. Its cache is
two ways of 16 KiB (since 0.9.2; 8 KiB before), the data reads' and the audio
frames', one FileRead per 16 KiB of a stream (section 10).

`sim/maccd/run.sh` checks it against those two files themselves (copied to
`sim/maccd/ref/`): an MCU model serves a four-track `.cue`/`.bin` (a data
track, audio tracks with an INDEX 00 pregap and a PREGAP line), and every
answer window, 120 data blocks, and 1,000 random player commands with the
answers and audio frames after each must match, for both host byte orders.
Seven deliberate breaks of the logic were each caught.

The menu has Eject disc (the console's eject button, held 0.17 s) and Insert
disc again (the last disc back in the tray, the drive's `cd_insert`).
Another disc is chosen in the menu, which restarts the Pippin with it.

## 7. Input and audio

* Pad (`rtl/gamebub/gb_pad.sv`, done 2026-12-12): the Game Bub's buttons
  are the AppleJack (Pippin_adb's `joy`): the d-pad, A/B/X/Y as Green, Red,
  Blue, Yellow, L/R as the shoulder buttons, Start as Circle, Select as
  Square, L + R together as Diamond. Start + Select together switch
  trackball mode, where the d-pad moves the AppleJack's trackball (slow at
  first, full speed after half a second) and A (Green) clicks. Start or
  Select alone reaches the Pippin 60 ms late, so the combination never sends
  a stray Circle or Square. `sim/pad/run.sh` checks it. A second AppleJack
  is possible on the dock.
* Eject and insert disc: the framework's menu (done). Settings: RAM size, video out
  (NTSC, VGA or PAL: the console's switch), saves immediately or at shut down.
* Audio: AWACS plus CD audio, mixed, to the framework's 48 kHz.

## 8. Order of work

1. Framework patches in, core class (`chisel/src/BandaiPippin.scala`) and top
   (`rtl/gamebub/pippin_gamebub.sv`) with the clocks, the machine, the SDRAM
   for both RAM and the VRAM on chip 1 through the arbiter (`gb_vram_port`,
   `gb_sdram`'s two ports; the picture needs the VRAM from the first boot), and the
   first frame store (3-3-2, dithered). Build, fit, timing. (Written
   2026-12-12.)
2. ROM from the host, boot to the insert-disc animation on the board. This
   checks the CPU, SDRAM, Cuda, Taos and the picture.
3. The CD (section 6; written and checked against the Main's code
   2026-12-12), then the titles on the board: Super Marathon, Racing Days,
   Power Rangers Zeo, Macintosh on Pippin.
4. Saves, audio, the pad, settings and metadata.
5. Colour from the CLUT index (section 4), then the release notes.

Simulation follows the Mac LC port: a Verilator bench of the whole Game Bub
top with an MCU model, booting the ROM to its first picture.

## 9. The CPU fixes from the 7300 port (0.9.1, 2026-12-15)

The Power Macintosh 7300 port (`../PowerMac7300_GameBub`) runs the same
DSPPC603, imported from the same MiSTer commit. Its first days on the board
found a fault in Vivado's build of the CPU that no simulation shows, and
`scripts/import_pippin.py` now has the same three patches:

| Patch | What |
|---|---|
| `patch_btb_meta_one_port` (in `patch_btb_write_late`'s text) | The BTB's metadata RAMs had two writers, the reset's sweep and the update: Vivado built true dual-port RAMs, whose read is undefined when it meets a write to the same row (Synth 8-6430). On the 7300 a false hit sent a folded branch to another entry's target (Open Firmware's black screen). Now one write port, the sweep's zeros through it |
| `patch_btb_write_late` | The BTB's writes a clock after EX decides them (a timing fix at the 7300's 75 MHz, and the registered write the one port uses) |
| `patch_fpu_sticky` | The divider's sticky bit compared beside its last subtraction (timing; the same value) |

`rtl/pippin/DSPPC603.sv` and `DSPPC603_fpu.sv` are now the 7300 port's
files, but for one comment. Synthesis no longer warns of a collision in the
BTB's RAMs (8-6430 is left only on the framework's overlay frame buffer).
Build: all timing met (WNS +0.155 ns), 48,851 LUTs (77 %), 100.5 block RAM
tiles of 135. Not yet tried on the board.

## 10. The CD's reads from the 7300 port (0.9.2, 2026-12-15)

On the 7300 port the CD audio cracked while the Mac loaded: each block the
cache does not hold is a FileRead, a round trip to the MCU and its card, and
the audio's two frames (27 ms) ran dry behind them. The Pippin reads one
file (no hard disk, so none of the 7300's switches between files), but its
data and its audio are two streams at two places in that file, through one
8 KiB cache. 0.9.2 takes the 7300's changes:

| Change | Where |
|---|---|
| The audio first on the drive's channel | `patch_scsidisk_audio_first` (`Pippin_scsidisk.sv`) |
| The audio's frames in a ring of 16 (213 ms), not two | `patch_scsidisk_ring`, `patch_cdaudio_ring` |
| The cache two ways of 16 KiB (the 7300's are 32 KiB): way 0 the data (and the .cue, the raw sniff), way 1 the audio frames | `gb_maccd.sv` (`BUF_AW` 13, `q_way`); `gb_host` maps 0x2000_0000..7FFF |
| The disc's files at up to 15,000 KB/s (the MCU's 20 MHz SPI; the default 5,000 is 10 MHz) | `metadata/files.json`, `max_transfer_speed` |

The patched `Pippin_scsidisk.sv` and `Pippin_cdaudio.sv` differ from the
MiSTer files exactly as the 7300 port's do from theirs. `sim/cdaudio/run.sh`
(the 7300 port's bench, at 66.67 MHz) plays 239 frames in 3 s through 150 ms
stalls every 30 frames; the longest gap between frames is 891,829 clocks (a
frame is 888,888: the player's own 0.3 %), a seek plays at once, a stop with
a frame in flight does not wedge the ring. `sim/maccd/run.sh` passes for both
host byte orders (74 FileReads for the data, 190 for the player).

Build: all timing met (WNS +0.168 ns), 48,961 LUTs, 120.5 block RAM tiles of
135. The ring is 16 tiles (Vivado builds its 36 K x 8 as 16 RAMB36) and the
cache 8; with 32 KiB ways (16 tiles) the build had 128.5 tiles and missed
the memory clock by 0.012 ns in `gb_sdram`, a path the change does not touch.
Not yet tried on the board.
