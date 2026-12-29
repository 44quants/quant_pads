# MK2 firmware

Native Instruments ended support for the MK2 in
[November 2024](https://synthanatomy.com/2024/10/native-instruments-discontinues-software-support-for-maschine-mk1-and-mk2-ahead-of-maschine-3-0.html).
The hardware is fine, and this project exists to keep it in use instead of in
the waste. That includes units with a firmware that is worse for us.

**Nothing in quant_pads writes firmware, and no unit was flashed so far, only
read.** Never
write to a unit, or switch it to update mode, without its owner's OK for that
very step.

## Versions

The version is the USB `bcdDevice` in hexadecimal, 0x22 is firmware 34:

```bash
grep -l 17cc /sys/bus/usb/devices/*/idVendor | xargs -n1 dirname |
  while read -r d; do echo "$(cat $d/serial) $((16#$(cat $d/bcdDevice)))"; done
```

| Firmware | Where from | Screen endpoint | Both screens in full |
|---|---|---|---|
| 26 | Device Updater 1.1.0 to 1.1.6, 2013 to 2014 | every 0.125 ms | not measured |
| 32 | one of our units, in no updater found | every 0.125 ms | 13 ms |
| 34 | Device Updater 1.1.9 to 1.7.0, 2015 to 2018 | every 1 ms | 126 ms |

- The interval is the last byte of the endpoint descriptor `07 05 02 03 40 00`,
  1 or 4. The host obeys it, so no driver setting on the computer helps.
- What else NI changed is unknown, their notes don't say.
- **Don't run NI's updater on a unit with firmware 32.** It installs 34.
- quant_pads runs on both. A slow unit only gets the strips that changed, see
  the [notes](notes/screens.md#delivery).

## The archive

All 28 packages found on NI's server, the images of 26 and 34, checksums and
the script that extracts them are in `~/maschine-mk2-firmware`. They
are NI's copyright and don't belong in this repository. Most of these files
aren't linked on NI's download page any more.

SHA-256 of the images, to recognize them:

```
3eec374df68bb2165f43daf748f81bf2bf69d3e7cf837cd9543374c3fce72399  maschine-mk2-fw26.bin
d80aef9e9f7133202f3e21dbf3084af8c7e3ee8afdacb97c34051cc4dda0bc18  maschine-mk2-fw34.bin
```

## What we know about it

Read from the files and the USB descriptors, without running anything:

- The chip is an XMOS XS1. The image has XMOS's header: the tag 0x1A551E5, a
  CRC of the first page, a CRC of the whole, the size at byte 20. It is not
  encrypted, and we saw no signature. The bootloader could
  still check something else.
- NI's updater holds the images with the bits of each byte reversed, and its
  write function copies them to USB as they are. 58368 bytes in blocks of 64.
- The update mode is standard USB DFU. The unit then has the id 17cc:1142
  instead of 17cc:1140. The updater sends 0xF2 to enter, DNLOAD and GETSTATUS
  for every block, ABORT, and 0xF3 to leave.
- UPLOAD reads the firmware back. On 2026-12-29 the slow unit went to update mode,
  gave 58368 bytes in 64-byte blocks from block 0, and came back by itself in a
  few seconds. They are byte for byte the image in NI's updater, bits still
  reversed. That also settles the bit order on the wire.
- The normal udev rules don't cover 17cc:1142. Without the rule from the archive
  a unit in update mode can't be opened, not even to send it back.
- XMOS documents a factory image that updates never touch and that starts when
  the update is damaged, and a request 0xF1 to go back to it. Whether NI kept
  both is unknown. If so, a failed update can't brick a unit.

## Ways out for a slow unit

| | Way | For | Against |
|---|---|---|---|
| 1 | read 32 out of the good unit, install it on the slow one | proven fast with quant_pads | 32 isn't read out yet |
| 2 | install 26 | official, complete, in the archive | older than 32, never tried with quant_pads |
| 3 | go back to the factory image with 0xF1 | nothing to transfer | unknown version, unknown support |
| 4 | change that one byte in 34 and its CRC | keeps NI's other changes | not an official image |
| 5 | write our own firmware | open and lasting | pads, LEDs and LCDs are undocumented, XMOS's tools needed, months of work |

The plan, each step only after the one before worked:

1. Done: read the firmware back from the **slow** unit and compare it with the
   known 34. That proves the reading without touching the good unit.
2. Read 32 from the good unit and put it in the archive. This may be the only
   copy we ever get. The tool is `readback.py` in the archive, it can't write.
   If 32 came from the factory and was never updated, UPLOAD may give nothing.
3. Decide on 1, 2 or 4 for the slow unit. Before writing, know how to recover:
   what a unit without a valid update does, and whether a unit that hangs still
   gets into update mode.
4. Only then think about 5. A third unit with a broken part would be the one to
   experiment on.

Risks to keep in mind: newer units could have another display or flash chip that
an older firmware doesn't know. A block sent with the wrong bit order fails the
CRC. A malformed HID report has already hung firmware 34 until it was unplugged.
