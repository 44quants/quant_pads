# MK2 firmware

Native Instruments ended support for the MK2 in
[November 2024](https://synthanatomy.com/2024/10/native-instruments-discontinues-software-support-for-maschine-mk1-and-mk2-ahead-of-maschine-3-0.html).
The hardware is fine, and this project exists to keep it in use instead of in
the waste. That includes units with a firmware that is worse for us.

**A slow unit can be rescued:** remove NI's update, and it runs its factory
firmware again. See [below](#rescuing-a-slow-unit). Nothing in quant_pads itself
touches the firmware. Never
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
| 26 | Device Updater 1.1.0 to 1.1.6, 2013 to 2014, and the factory firmware of two of our units | every 0.125 ms | 13 ms |
| 32 | the factory firmware of our third unit, in no updater found | every 0.125 ms | 13 ms |
| 34 | Device Updater 1.1.9 to 1.7.0, 2015 to 2018 | every 1 ms | 126 ms |

- The interval is the last byte of the endpoint descriptor `07 05 02 03 40 00`,
  1 or 4. The host obeys it, so no driver setting on the computer helps.
- You notice it in use: with 34, the screens of unit A lagged a lot.
- What else NI changed is unknown, their notes don't say.
- **Don't run NI's updater.** It installs 34 on any MK2.
- quant_pads runs on both. A slow unit only gets the strips that changed, see
  the [notes](notes/screens.md#delivery).

## The images

NI's firmware is NI's copyright, so it isn't in this repository. The images of 26 and
34 come from the Device Updater packages on NI's server. Most of these files aren't
linked on NI's download page any more.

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
- The normal udev rules don't cover 17cc:1142. Without a rule for that id
  a unit in update mode can't be opened, not even to send it back.
- The flash holds a factory image and, after it, at most one update. The chip
  starts the update when it is valid, else the factory image. An update is
  written behind the factory image and never over it.
- UPLOAD only gives the update. A unit without one gives 0 bytes, so a factory
  firmware can't be read over USB. That is why we have no copy of 32.
- 0xF1 removes the update.

All of this matches the device code in
[XMOS's USB Audio software 6.1](https://github.com/itdaniher/USB-Audio-2.0-Software-v6.1/tree/master/sc_usb_audio/module_dfu/src),
`dfu.xc` and `flash_interface.c`, which NI's firmware behaves like.

## Rescuing a slow unit

Done on 2026-12-29 with unit A:

| | Before | After |
|---|---|---|
| Firmware | 34, an update | 26, its factory one |
| One LCD strip, median | 7.9 ms | 0.80 ms, 0.78 on the unit with 32 |

Done again on 2026-12-31 with unit C, also from 34 to 26. Its screen endpoint went
from 1 ms to 0.125 ms. The strips weren't timed on this one.

The tools for this, `readback.py` and `revert.py`, aren't published: they were tried on
only two units, and a mistake could make a controller unusable. This is how they work:

- `readback.py` reads the update over USB and saves it.
- `revert.py` erases only if the unit first returns an update that is byte for
  byte one of the saved images. That also shows that the unit found its factory
  image, the code looks for that one first.
- The version you get is the one the unit was built with. Both of ours had 26, but
  it could be another one.
- If a unit stays dark: pull the cable, wait five seconds, plug it in again.
- Untested: writing an update back. Without need, don't. An image with a valid
  CRC that doesn't work on the hardware would start every time, and nothing we
  know gets such a unit back into update mode. That is the way to brick one,
  and the reason why removing the update was the better choice than installing
  26 or a 34 with that one byte changed.

## Still open

- What 34 and 32 fixed is unknown. If a unit with 26 misbehaves, look here first.
- 32 exists only inside units. Reading it takes access to the flash chip.
- Our own firmware: possible, as nothing is signed that we know of. But pads,
  LEDs and LCDs are undocumented, it needs XMOS's tools and months of work. Try
  it on a unit that is broken anyway, never on a working one.
- A malformed HID report hung firmware 34 until it was unplugged. Assume the
  same of the others.
