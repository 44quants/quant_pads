# Notes: SWING, the agent party

Beat tracking and choreography. Read before changing `groove.py`,
`party.py`, `moves.py` or `stage.py`. A new persona also needs entries in
`party.py` and `moves.py`.

## Rules

- `groove.py` predicts the beat, dancers never react to it. `party.LEAD`
  covers display and capture lag. Tune only that if nods look late.
  Checked on 24 local tracks and synthetic loops from 76 to 174 BPM: the
  right tempo or its half, found in about 3 s.
- Three rules in the tracker are load-bearing: a better tempo must win
  for 3 s before it replaces the current one, an offbeat hat cannot turn
  the count around, and the count is held while the kick is away.
- The snare outvotes the kick on where the beat falls (`SNARE`). Pickup
  kicks and bass had two of the 24 tracks dancing half a beat off. Judge
  phase by where the snare lands, bass onsets are syncopated.
- `Spectrum.listener` gets the age of a hop, not a time. The capture
  thread uses time.monotonic() and the app uses clock.now(). An offline
  harness that patches both to the same value hides a mix-up.
- The HID thread only flips `Party.wanted` or drops the party. All cast
  changes happen in `frame()`. A mode switch calls `end_party()`.
- Sprites are rows of integers, rasterized once per pose. Both screens
  take about 0.6 ms a frame. Keep live drawing to `Stage.bar`.
- Hand shapes are finger bits. Never use f2, it is a middle finger.
- Keep confetti behind the dancers. In front it reads as broken pixels.
- The user asked for this balance: a full floor of six, few walks, one gag
  at a time about every half a minute, most of the attention on moving to
  the music. Silence means anticipation.
- Nobody walks over anybody. `Party.row` keeps the order from left to right,
  only its ends may leave, and newcomers join at an end while `_arrange`
  makes room. The booth follows the DJ. One change about every 30 s is what
  the user asked for. Shouting "wow" and "nice!" was rejected.
- Heads are rigid. The user rejected tilted and sheared heads, so `Stage.put`
  cannot bend a sprite. Express with eyes, mouth, hands, gadgets, sliding
  (`shift`) and the telescope (`neck`).
- `moves.nod` hits every beat, deeper on the kick, and stands still for half
  of the time. Two versions failed on the hardware: following each bass hit
  looked like spectrum bars and blurred, one nod per two beats looked like
  not dancing at all.
- In time, not in unison. `moves.FEELS` puts a dancer on the beat, the upbeat,
  the snare or half speed. At most `OFFBEAT` of them leave the downbeat, so
  the pulse of the floor stays clear. The DJ always keeps it.
- No clones. `moves.CHARACTER` gives every persona a quirk, a feel and faces,
  `_change_mood` never repeats a face on the floor. Any scene for the whole
  floor (drop, break) needs a variant per dancer. Steps set a face only when
  it belongs to the step (`ACTED`).
- The dancers are geeks: curious, focused, impressed. The user rejected
  angry or sly eyes, bared teeth, tongues, dabs and other kid-like gags.
  Lowered lids and zigzag mouths read as evil at this size.
- Fire the drop on the first kick back. Judging it by averages was half a
  second late. Confidence is held in a break, or a long one ended in a drop
  that nobody danced to. After 20 s it is no break, just quiet music.
