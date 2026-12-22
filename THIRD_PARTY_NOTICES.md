# Third-party protocol references

quant_pads was written against publicly documented, reverse-engineered
descriptions of the Maschine MK2 HID protocol. No code from these projects
is vendored; their documentation informed our implementation and they are
credited here under their own licenses.

## shaduzlabs/cabl — MIT

https://github.com/shaduzlabs/cabl

`src/devices/ni/MaschineMK2.cpp` is a known-working MK2 driver; its report
tables settled the layout of the input/output HID reports (buttons,
encoders, pads, LEDs, displays) used in `src/quant_pads/maschine.py`.

```text
The MIT License (MIT)

Copyright (c) 2015 Vincenzo Pacella

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
THE SOFTWARE.
```

## elmokki/maschine-synth-editor — MIT

https://github.com/elmokki/maschine-synth-editor

`docs/PROTOCOL.md` documents the display-configuration feature reports
(0xF8/0xF9, contrast/brightness at bytes 8–9) used for the LCD backlight
control in `src/quant_pads/maschine.py`.

```text
MIT License

Copyright (c) 2026 Elmokki

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
THE SOFTWARE.
```

## Versilian Community Sample Library — CC0 1.0

The cymbal recordings in `src/quant_pads/metals.npz` come from
[Versilian Studios and VCSL contributors](https://github.com/sgossner/VCSL/tree/c1ea7bcc3c7309650ab0da9d15c9cd1fbc4a4c7e/Idiophones/Struck%20Idiophones).
The [CC0 dedication](src/quant_pads/CC0-1.0.txt) is bundled.

Source WAVs in bank index order (0 through 3)

- crash — Suspended Cymbal 1 and 2, `susCymb{1,2}_hit_f1`, then
  `susCymb{1,2}_hit_fff1`.
- ride — Suspended Cymbal 1 and 2, `susCymb{1,2}_hit_stick_mp1`,
  then `susCymb1_hit_stick_f1` and `susCymb2_hit_stick_mf1`.
- closed — Hi-Hat Cymbal, `HiHat_HitC_v{2,4}_rr{1,2}_Mid`.
- open — Hi-Hat Cymbal, `HiHat_HitLoose_rr{1,2}_Mid`, then
  `HiHat_HitO_rr{1,2}_Mid`.

Converted to 48 kHz mono 16-bit PCM, high-pass filtered, onset trimmed,
enveloped, faded and peak normalized for live playback.
