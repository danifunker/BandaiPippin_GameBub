import chisel3._
import net.gamebub.framework.Core
import net.gamebub.framework.interface._

/**
 * Bandai Pippin for the Game Bub.
 *
 * This class only declares the framework interfaces and how they are set
 * up. The logic is SystemVerilog under rtl/: the framework binds this bundle
 * to `pippin_gamebub` (rtl/gamebub/pippin_gamebub.sv).
 *
 * Clocks: one MMCM, 50 MHz x 16 = 800 MHz VCO (rtl/gamebub/gb_clocks.sv)
 *   /12 = 66.67 MHz  the CPU and the machine (the Pippin's own clock)
 *   /8  = 100 MHz    memory, video, disks: the system clock
 *   /5  = 160 MHz    host SPI (at least 160 MHz)
 *   /N  = display    N chosen from the display's range
 *
 * Needs the framework patches in patches/framework (tools/patch_framework.sh):
 * the core keeps its two 640 x 480 frames itself (externalPicture,
 * ownFrames). See docs/PORT_PLAN.md.
 */
class BandaiPippin extends Module with Core {
  val vcoHz: Double = 50_000_000.0 * 16

  // The shortest frame the machine sends: NTSC and VGA, 59.94 Hz (16.68 ms),
  // a little less to be safe. A longer frame (PAL, 20 ms) only makes the
  // panel wait in its vertical blanking.
  val framePeriod = 0.0166
  // The panel's clock: 800 / 27 = 29.63 MHz, near the Mac LC port's
  // hardware-tested 29.55 MHz. The panel driver (ILI9806E) needs it above
  // its shortest line times 808 lines a frame (26.3 MHz at this frame
  // period: just above the framework's 25.8 MHz minimum is too slow), and
  // the line it makes, floor(framePeriod * clock / 808) = 608, stays under
  // the 612 the Mac LC port found to be the limit.
  val (displayClockMin, displayClockMax) = ClocksV0.getClockDisplayHz(framePeriod)
  val displayDivider = 27
  val displayClock = (vcoHz / displayDivider).toInt
  require(displayClock >= displayClockMin && displayClock <= displayClockMax,
    s"display clock $displayClock outside $displayClockMin..$displayClockMax")

  val io = IO(new Bundle {
    val clocks = new ClocksV0(
      clockSystemHz = (vcoHz / 8).toInt,
      clockDisplayHz = displayClock,
      clockSpiHz = (vcoHz / 5).toInt,
    )
    // 640 x 480, the Pippin's picture in every video mode (NTSC and PAL
    // shown progressive). The core keeps the two frames itself, in the
    // SRAM and block RAM (rtl/gamebub/gb_fb.sv), and shows them through the
    // external picture. The framework builds no frame buffers and takes no
    // pixel data, only the stream's timing, so the colour depth here is
    // nominal.
    val video = new VideoV0(
      videoWidth = 640,
      videoHeight = 480,
      colorDepthR = 1,
      colorDepthG = 1,
      colorDepthB = 1,
      framePeriod = framePeriod,
      externalPicture = true,
      ownFrames = true,
    )
    val audio = new AudioV0()
    val host = new HostV0()
    val input = new InputBasicV0()
    // Chip 0: RAM and ROM. Chip 1: Taos's VRAM. Both on one controller
    // (two ranks of one bus, as Pippin_sdram drives MiSTer's 128 MB board).
    val sdram = new SdramV0(chips = 2)
    // The two frames of the picture (with block RAM).
    val sram = new SramV0(addressWidth = 18, dataWidth = 16)
  })

  // The host gives the core no wall-clock time, so the Pippin's clock starts
  // at the moment the bitstream was built (as the Mac LC port does).
  val buildUnixTime = (System.currentTimeMillis() / 1000).toInt

  bindExtModule("pippin_gamebub", io, Map(
    "DISPLAY_DIVIDER" -> displayDivider,
    "BUILD_UNIX_TIME" -> buildUnixTime,
  ))
}
