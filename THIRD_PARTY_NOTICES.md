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


### Drum and percussion bank

`src/quant_pads/drums.npz` uses the same VCSL revision and CC0 dedication.
The [original files](https://github.com/sgossner/VCSL/tree/c1ea7bcc3c7309650ab0da9d15c9cd1fbc4a4c7e)
were converted to 48 kHz mono PCM, high-pass filtered, trimmed at the
onset, damped, faded and normalized. Source files in bank order follow.

- `bass` — `BDrumNew_hit_v3_rr1_Sum.wav`, `BDrumNew_hit_v3_rr2_Sum.wav`, `BDrumNew_hit_v7_rr1_Sum.wav`, `BDrumNew_hit_v7_rr2_Sum.wav`
- `snare` — `Snare2_HitSN_v3_rr1_Mid.wav`, `Snare2_HitSN_v3_rr2_Mid.wav`, `Snare2_HitSN_v9_rr1_Mid.wav`, `Snare2_HitSN_v9_rr2_Mid.wav`
- `tight` — `Snare3M_HitSN_v2_rr1_Mid.wav`, `Snare3M_HitSN_v2_rr2_Mid.wav`, `Snare3M_HitSN_v5_rr1_Mid.wav`, `Snare3M_HitSN_v5_rr2_Mid.wav`
- `rim` — `Snare3M_Xstick_v2_rr1_Mid.wav`, `Snare3M_Xstick_v2_rr2_Mid.wav`
- `rack` — `TomH_HitS_v2_rr1_Mid.wav`, `TomH_HitS_v2_rr2_Mid.wav`, `TomH_HitS_v4_rr1_Mid.wav`, `TomH_HitS_v4_rr2_Mid.wav`
- `floor` — `TomL_HitS_v2_rr1_Mid.wav`, `TomL_HitS_v2_rr2_Mid.wav`, `TomL_HitS_v4_rr1_Mid.wav`, `TomL_HitS_v4_rr2_Mid.wav`
- `bongo` — `BongoH_Hit1_v1_rr1_Mid.wav`, `BongoH_Hit1_v1_rr2_Mid.wav`, `BongoH_Hit1_v3_rr1_Mid.wav`, `BongoH_Hit1_v3_rr2_Mid.wav`
- `conga` — `Conga_HitN_v1_rr1_Sum.wav`, `Conga_HitN_v1_rr2_Sum.wav`, `Conga_HitN_v3_rr1_Sum.wav`, `Conga_HitN_v3_rr2_Sum.wav`
- `quinto` — `Quinto_HitN_v1_rr1_Sum.wav`, `Quinto_HitN_v1_rr2_Sum.wav`, `Quinto_HitN_v3_rr1_Sum.wav`, `Quinto_HitN_v3_rr2_Sum.wav`
- `tumba` — `Tumba_HitN_v2_rr1_Sum.wav`, `Tumba_HitN_v2_rr2_Sum.wav`, `Tumba_HitN_v4_rr1_Sum.wav`, `Tumba_HitN_v4_rr2_Sum.wav`
- `slap` — `Quinto_HitFM1_v2_rr1_Sum.wav`, `Quinto_HitFM1_v2_rr2_Sum.wav`
- `clap` — `Clap_rr1.wav`, `Clap_rr2.wav`, `Clap_rr3.wav`, `Clap_rr4.wav`
- `bell` — `Cowbell1_Normal_v2_rr1_Mid.wav`, `Cowbell1_Normal_v3_rr1_Mid.wav`
- `clave` — `Claves1_Hit_v2_rr1_Mid.wav`, `Claves1_Hit_v3_rr1_Mid.wav`
- `tamb` — `Tamb1_Hit_v1_rr1_Mid.wav`, `Tamb1_Hit_v2_rr1_Mid.wav`
- `shaker` — `LShaker_Hit_rr1_Mid.wav`, `LShaker_Hit_rr2_Mid.wav`
- `swish` — `LShaker_Shake1D_rr2_Mid.wav`, `LShaker_Shake1D_rr3_Mid.wav`
- `marimba` — `Marimba_hit_Outrigger_C4_med_01.wav`, `Marimba_hit_Outrigger_C4_loud_01.wav`
- `high` — `Marimba_hit_Outrigger_G4_med_01.wav`, `Marimba_hit_Outrigger_G4_loud_01.wav`
- `cajon` — `Cajon_hit1_mp_rr1.wav`, `Cajon_hit1_mp_rr2.wav`, `Cajon_hit1_fff_rr1.wav`, `Cajon_hit1_fff_rr2.wav`
- `stick` — `Snare2_stick_v1_rr1_Mid.wav`, `Snare2_stick_v1_rr2_Mid.wav`
- `muted` — `BongoH_HitMuted1_v3_rr1_Mid.wav`, `BongoH_HitMuted1_v3_rr2_Mid.wav`
