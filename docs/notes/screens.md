# Notes: screens

Text, delivery to the panels and the visual style. Read before changing
`lcd.py`, `ui.py`, `dashboard.py`, `console.py`, `robot.py`, `personas.py`,
`splash.py` or `power.py`.

## Text rendering (lcd.py)

- The font is whatever console font load_font() finds (here:
  lat4-16, PSF2, 256 glyphs, 8x16). Titles arrive in full Unicode —
  the resolution chain in Font.glyph() is: exact unicode-table match,
  ASCII translation of typographic punctuation (_PUNCT) and
  undecomposable letters (_LETTERS — ł is the one Polish letter with
  no canonical decomposition), NFKD base stripping, then '?'. Every
  stage is load-bearing: curly apostrophes/dashes have NO glyph in
  latin console fonts (the "I?m 22 years old" regression), while
  é/ą/curly-dquotes DO and must render exactly.
- PSF2 unicode tables concatenate alternative codepoints per glyph
  without separators (space+nbsp+em-spaces share one entry); base+
  combining fragments map ONLY their NFC-composed char — reverse-
  mapping the bare base letter would accent every plain 'e'.
  tests/test_lcd.py has both traps.
- text() NFC-normalizes and expands (… ß æ) string-wise before
  per-glyph lookup. Never index glyphs by bare ord() — legacy direct
  indexing exists only for table-less fonts.

- The 8px font leaves its top row blank and draws down to its last one. Pad
  an inverted box around the ink, not the cell, or it looks cut off below.
- Measure dynamic strings after `lcd.display_text()` expansion. Seven
  8px letters with 1px spacing occupy 62px of a 64px control column.
  `tests/test_screens.py` checks occupied text cells, including spaces.
- Control reserves the top 12 pixels for CPU/RAM. Page only GPU readings
  beyond eight devices. VRAM is weighted across all reporting devices.
- Jam packs a 224px scope in the first 28 bytes of each 32-byte LCD row.
  Reserve the remaining four bytes for the stereo peak meters.

## Delivery

- Each panel takes eight HID reports. Losing the final 0xE1 report
  leaves the bottom eight rows of the right LCD stale. This was
  reproduced by fault injection, not confirmed on the physical panel.
  A short write invalidates the whole cached frame. Even successful
  writes lack a panel acknowledgement, so repaint a settled screen
  once after 600 ms. Stagger the two repaints and keep the 33 ms cap.

- Units differ. [Firmware](../firmware.md) 26 and 32 ask for output every 125 us, 34
  every 1 ms, until that update is removed, with the same reports. A strip is five packets. Measured, it takes
  0.8 ms on one and 7.9 ms on the other, so both screens need 126 ms, 8 fps. Such a unit only gets
  changed strips, plus one unchanged strip per picture that repairs a lost one.
  Simulated at that speed, Audio went from 8 to 19 fps, but SWING only to 10.
- HIDIOCSOUTPUT takes the same slow endpoint as write(). SET_REPORT on the
  control endpoint isn't a way out either: 34 stalled it, and a 265-byte
  report with an unknown id hung the unit until it was unplugged. Don't probe it.
- The same two units came with contrast 25 and backlight 35, and 55 and 65. The
  app sets the first pair on every unit. Both then report the same numbers, but
  the user still saw a difference, also after trying other backlights. Hence
  SHIFT + knob 7 and 8, contrast and backlight of one unit.
  By eye, 22 and 39 on unit A came close to 25 and 35 on unit B. Its right
  LCD stays more yellow than the left one, with the same settings on both.
- Knob 8 dims the backlight with the LEDs and leaves the contrast alone. One
  setting takes 0.4 ms per LCD, sent from the frame and only when it changed.
  `_screens_off` means dark, at 0%. `_locked` lasts from 0% until 100%, so a unit
  can be lit and locked. A press then says so.

- The journal recorded a 16 s input gap about 6 s after Jam → Games
  while the reader was still running. The cause remains unconfirmed.
  Pace writes across panel and LED boundaries. With 1 ms spacing,
  499 dual-panel frames plus all three LED reports per frame over 20 s
  had a maximum observed input gap of 1.91 ms. Pause writes after
  50 ms of silence and invalidate both panels and all LEDs on recovery.
  The farewell still needs writes after the reader stops.
- LEDs need repeats too. On 2027-01-01 13 of the 16 pads of the unit with 32 were lit
  in random colors, while a memory dump of the service showed 48 zeros for them. The
  other LEDs and both LCDs were right, and no input gap was logged. The agent party
  was dancing in silence: both LCDs stream, but the pads stay dark and so were
  never sent again. Playing music wiped the colors at once. `LED_REFRESH` repeats one
  of the three LED reports every 0.7 s, so wrong lights last about 2 s.
- The cause is a guess: the unit took the middle of an LCD report for a pad report.
  In a simulated silent party about 1% of the LCD packets start with 0x80, and over
  half of those would light 11 to 13 pads. In a photo of the pads, color bytes 32 apart
  agreed best, which is one LCD row, but that is only 8 pairs. How the unit gets
  out of step is unknown.

## Visual style

- Keep the original binary robot arrival and hand wave on the right LCD,
  with QUANT PADS and EXIT 0 on the left. The arrival must not wink: the
  user asked for a cooler greeting. A visor scan opens both eyes, a ring
  starts the level meters, then sunglasses land and stay on.
- The farewell mirrors it: LOGOUT is typed and tears into EXIT 0 while
  the robot waves in its sunglasses, then both screens dissolve upwards
  into bits, the sunglasses fall, and the CRT collapses to a dot.
- Keep the robot on the Control splash and agent workspaces, including
  idle eye tracking. Jam pairs the current title with the original robot
  drummer on the right LCD during entry. The robot also hosts Games from setup through the
  final scores. Keep the grid tunnel for Games entry. Avoid captions suggesting
  a real Git operation. Keep hearts off both screens and pads, including
  negative space in game icons.
- The Control splash tells one story in 1.5 s: rain opens from the middle,
  the robot wakes four agents and tiles three windows, then ENTER sends a
  pulse, the agents smile and the sunglasses land. No glitch effects: torn
  scanlines were tried and the user read them as a display bug.
- The Audio, Jam and Games titles leave the bottom 19 rows to the STEP cycle.
  Only the bit on its links moves, the names have to be readable at once.
- The Jam splash is a tiny gig: spotlight and stick twirl, groove and roll
  for a robot crowd, then both cymbals and the sunglasses on beat 12. Hits
  live in `_STICKS`, and drums, notes and sticks all follow them.
- The idle robot sits between controls 5 and 6 on the right LCD, over
  pad column 2. The jog, transport (including REC), groups and the whole
  SCENE–MUTE strip are to its left. Display buttons are above the eyes.
  Track PLAY before its early return in the button handler.

- A shared workspace is one steady screen. It used to open with a timer, then
  switch to bare names, and the user couldn't tell what was going on. Every
  row carries its own state: the workspace's state made an idle Claude type
  next to a working OpenCode. Only the row in the speech bubble pages through
  a long session name. The others rest on their first line.
- Agents differ only by headgear, ears, helmet corners and lines, all in
  personas.py. Eyes, gestures and gaze stay shared so behavior is equal.
  Ten rows above the helmet and 42 px either side of center is the limit.
  Captions hold 17 cells, session names two rows of them. The names tell two
  Claudes apart, so they come first after a workspace switch. The splash, power and Games robots stay generic.
