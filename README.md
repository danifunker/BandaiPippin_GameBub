# Bandai Pippin for Game Bub

An FPGA core for the [Game Bub](https://gamebub.net/) that recreates the
**Apple/Bandai Pippin** (@WORLD / Atmark, 1996) with its **PowerPC 603 at its
own 66.67 MHz**. It boots the Pippin's ROM and plays Pippin titles from CD
images on the Game Bub's microSD card.

It is a port of the [MiSTer Bandai Pippin core](https://github.com/MiSTer-devel/BandaiPippin_MiSTer).

> **0.9 is a preview.** It boots and runs titles on the handheld, but it
> hasn't been tested much yet. Saves aren't kept (see
> [Known limitations](#known-limitations)).

## Features

- **The Pippin's board**: Taos video, Grand Central I/O, Cuda, AWACS sound,
  the AppleJack controller over ADB
- **PowerPC 603 at 66.67 MHz**, the real console's speed, with an FPU and
  8 KB caches
- **5, 13 or 21 MB** of memory (5 MB is a retail Pippin)
- **640×480** picture, NTSC, PAL or VGA timing
- **CD-ROM drive** with **CD audio**: `.cue`/`.bin`, `.iso` and `.toast` images
- **Sound**, including the startup chime and CD audio
- **AppleJack** on the Game Bub's buttons, with a trackball mode on the D-pad
- **Eject and insert discs** from the menu

## What you need

- A **Game Bub rev 4** with firmware **1.1.0 or later**
- A **microSD card** formatted FAT32
- A **Pippin boot ROM** file (4 MB): Kinka 1.0, 1.2, 1.3 or the GM flash.
  Kinka 1.3 is recommended, as on MiSTer. The ROM is copyrighted and is not
  included. See [The ROM](#the-rom) to check that yours is a known one.
- **Pippin CD images** (or a Mac OS CD that boots on the Pippin, such as
  Macintosh on Pippin)

### The ROM

Each of these boots on the MiSTer core this one comes from.

| ROM | Apple checksum (first 4 bytes) | CRC32 | MD5 | SHA-1 |
|---|---|---|---|---|
| Kinka 1.3 (1996-09-20, recommended) | `3E6B3EE4` | `87a1337d` | `a52528e9ce8c35df485ebaa8000bfc93` | `8e512af6e34dd823f3defec77d43ecbff1ecad54` |
| Kinka 1.2 (1996-06-28) | `3E10E14C` | `4fead4b3` | `72c40c1af23a664eb778cc09b65d646e` | `3fa02e9b0fa702ac6e02edc08911eac8b50e2d1f` |
| Kinka 1.0 | `2BEF21B7` | `29f06528` | `d0eb08a7375b7fff78f5e14574364ac4` | `6478ee9e8d5cfe3b00f699f7072482210e00c5cc` |
| Kinka GM flash (1996-01-28) | `2BF65931` | `4ff875e6` | `318e40f6a1f47925876eb64cc18c9ede` | `eb8739cab1807c6c7c51acc7f4a3afc1f9c6ddbb` |

Each is exactly 4,194,304 bytes (4 MB). The Apple checksum is the file's
first four bytes, which a hex viewer shows. The CRC32s and SHA-1s match
MAME's Pippin driver (MAME has Kinka 1.0 as four 1 MB chip dumps; the CRC32
here is the joined 4 MB file's).

To check a ROM on Windows (PowerShell):

```powershell
Get-FileHash boot.rom -Algorithm SHA1
```

On Linux: `sha1sum boot.rom` or `md5sum boot.rom`. On macOS:
`shasum boot.rom` or `md5 boot.rom`.

## Installation

1. Download the latest zip from the
   [Releases](https://github.com/danifunker/BandaiPippin_GameBub/releases) page.
2. Unzip it at the root of the SD card. This creates
   `cores/danifunker.BandaiPippin/`.
3. Copy your ROM into that folder and name it `boot.rom`.
4. Copy your CD images anywhere on the card, for example a `pippin/` folder.
5. On the Game Bub, start **Bandai Pippin**.

When the core starts it asks for a CD. Pick one, or none to see the Pippin's
insert-disc screen. To play another disc, choose it from the menu: the
Pippin restarts with it.

## CD images

| File types | Notes |
|---|---|
| `.cue` + `.bin` | Pick the `.cue`. Data and CD audio. |
| `.bin`, `.iso`, `.toast` | A data disc, without CD audio. |

- Keep the `.cue` and `.bin` together in one folder with the same name
  (`Game.cue` and `Game.bin`).
- A CHD image can be turned into a `.cue`/`.bin` pair with
  `scripts/chd2cue.sh` from this repository (needs `chdman`).
- For the best speed, copy images onto a freshly formatted card, so each
  image is stored in one piece.

## Settings

| Setting | |
|---|---|
| Memory (on restart) | 5 MB (a retail Pippin), 13 or 21 MB. Takes effect at the next Restart Pippin. |
| Video out (on restart) | NTSC, VGA or PAL: the console's video switch. Takes effect at the next Restart Pippin. |
| Restart Pippin | Restarts the console. |
| Eject disc | Presses the console's eject button. |
| Insert disc again | Puts the last disc back in the tray. |

## Controls

The Game Bub's buttons are the AppleJack controller:

| Button | AppleJack |
|---|---|
| D-pad | D-pad (or the trackball, in trackball mode) |
| A, B, X, Y | Green, Red, Blue, Yellow |
| L, R | The shoulder buttons |
| L + R together | Diamond |
| Start | Circle |
| Select | Square |
| Start + Select together | Trackball mode on or off |

In trackball mode the D-pad moves the trackball, slowly at first and at full
speed after half a second held. A (Green) clicks.

## Known limitations

- **No saves yet**: the Pippin's flash and its settings are lost when you
  leave the core.
- **Colour** is 256 colours with a dither (RGB 3-3-2), not the exact colour
  of the Pippin's own palette.
- **Speed**: the CPU runs at the console's speed, but drawing to the screen
  is slower than on a real Pippin, so busy games can run slower.
- **No keyboard or mouse** from the dock yet.
- A disc can only be changed from the menu, which restarts the Pippin.

## Building

See [docs/PORT_PLAN.md](docs/PORT_PLAN.md). In short: the Game Bub framework
(v1.1.0) is a submodule, patched by `tools/patch_framework.sh`;
`scripts/import_pippin.py` imports the machine and the CPU from the MiSTer
core into `rtl/pippin/`; `scripts/wsl/build.sh` builds the bitstream with
Vivado.

## Licence

GPL-3.0-or-later. The machine and the CPU come from the MiSTer core
(GPL-2.0-or-later); the Game Bub layer and the framework patches, some from
the [Minimig Game Bub port](https://github.com/apolkosnik/Minimig_GameBub),
are GPL-3.0-or-later.
