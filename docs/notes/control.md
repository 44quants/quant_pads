# Notes: Control mode

Desktop polling, agent detection, dictation, input handling and mode
switching. Read before changing `app.py`, `hypr.py`, `activity.py`,
`usage.py`, `jobs.py` or `maschine.py`.

## Responsiveness (measured 2026-12)

- Control went from 14.5% to 5.7% of a core at twice the refresh rate.
  Hyprland is polled in one batch over its socket (0.2 ms against 11 ms
  for four hyprctl processes) and NVML replaced nvidia-smi (0.4 ms
  against 40 ms). The desktop is polled only in Control.
- **Nothing that spawns a process belongs in `_frame()` or a HID
  callback.** Submit it to a lane in jobs.py. One lane keeps order, and
  a waiting job under the same key is replaced by the newer one.
- `_wake` paints early after input or a desktop event. In Jam,
  `send_display` asks `urgent_pads` between LCD strips, so a strike lights
  its pad in about 2 ms (4 ms worst) instead of 30 (100 worst).
- Audio, Jam, Games and splashes run at FRAME = 36 ms. A 40 s Jam soak on
  the real MK2 kept 748 input reports/s with a 3.4 ms longest gap. Repeat
  that soak before raising the report rate.
- hyprctl's repl discards io.write and answers "ok" to a chunk without a
  value. Only `return` can report failure. The old check never failed,
  so shortcuts sent to missing windows counted as delivered.
- A Hyprland request whose reply is lost must not be repeated through
  hyprctl. It could close a second window.
- Use `clock.now()` for app timers and `time.time()` only against file
  dates and database rows. NTP steps used to freeze gestures.

## Several controllers (2026-12)

- Every MK2 has a serial number in HID_UNIQ. hidraw numbers change with every
  plug, so never remember a unit by its node.
- A new hidraw node belongs to root for a moment. Retry instead of giving up.
- A unit outside Control must not reset the shared poll time. Every frame of
  the other one would become a full poll.
- Leaving Audio on one unit cut the EQ and the spectrum for the other, and
  leaving Control stopped its dictation. Count users, and note who started.
- Pinning was on SHIFT + group first. SHIFT shows the cheat sheet, so nobody
  saw the confirmation. Don't put anything that answers on the LCD behind SHIFT.
- A pinned unit works on its monitor only, as the user decided: group buttons
  of the others are dark and refuse, the wheel, its press and knob 7 stay on the
  monitor, and knob 6 is the one way to send a window off it. Unplugging the
  monitor suspends all of this, or nothing could unpin the unit.
- The focus is often on another monitor then. The target is the window with the
  lowest focusHistoryID on the workspace that the pinned monitor shows. Close it
  by address: `close_active()` would hit the other monitor. With several
  windows there nothing on the screen marks the target, so the first press only
  focuses it.
- Knob 6 takes the focus along to the other monitor. Without `_carried`, a turn
  of two notches sent two windows instead of one window two monitors on.
  The wheel then goes on from the windows left on the pinned monitor.
- What belongs to a monitor is what its workspaces hold right now, not the
  number block. The scratchpad belongs to none, so a pinned wheel skips it.
- ENTER and knob 2 still act on the focused window, wherever it is.
- `sys.setswitchinterval` is global. Restoring it per unit slowed the threads
  down while the other one still played.

## Mode switching

- The HID reader counts every press. The mode worker owns the active
  lifecycle and rechecks the requested mode after teardown. Never replay
  a backlog of intermediate audio routes. Spectrum retry delays must
  use stop.wait() or every Audio exit pays a full second after parec dies.

## Agent detection

- A single Codex PID can hold several rollout files open. Check all of
  them. Live headers can include an ordinal between timestamp and type.
  Item completion and tool output do not end a turn. Keep tests synthetic.
- OpenCode's shared database changes even when the visible session is
  idle. Prefer time_busy/time_idle in milliseconds by directory. Historical
  running tool rows can survive a completed session.
- OpenCode sets `time_suspended` together with `time_busy` on every prompt
  and clears it at the end. Waiting for the first reply after it made the
  pad 11 and 18 s late while the model was thinking (live, 2026-12-25).
- OpenCode's turn stays open while its `question` tool waits for the user.
  Its terminal then still sends about 16 B/s, so silence can't show it.
- Headless OpenCode can set time_suspended and time_busy to the same
  millisecond at launch, then update the session while both run and
  serve are quiet. Accept a tie only with later session progress.
  Interactive OpenCode also stamped suspension 1 ms AFTER busy, with
  the new assistant reply created 14 ms after suspension. Check the
  latest message by seq in that session. An older reply updated after
  suspension doesn't count. A subsequent idle still ends the turn.
- A benchmark ran `opencode run` in bwrap with a tmpfs on /home. Its database
  has the usual path but is another file, so the pad stayed blue for an hour.
  It printed nothing to the terminal and used 1% CPU, so no other signal
  showed the work. SQLite resolves /proc/<pid>/root back to our own file.
- The Claude extension makes Chrome start `claude --chrome-native-host`. One
  Chrome process owns every browser window and web app, so workspaces 11, 12
  and 13 all said Claude within a second of its start (2026-12-28). It has no
  session file, so load alone could turn them red. A terminal opened from a
  browser is a window of its own and keeps its agents.
- Difference CPU counters per PID before grouping. Summing lifetime
  counters first lets an exiting tool erase a sibling's current CPU.

## Work timer and clock panel

- Busy detection flickers. Of 65 journaled Claude pauses, 37 ended within
  5 s and only two more within 20 s. `activity.RESUME_SECS` bridges them,
  or the timer restarts mid-turn. Spans belong to an agent process, not to
  a workspace, and survive the other modes, where nothing is polled.
- Claude Code 2.1 keeps `status`, `statusUpdatedAt` and `promptedAt` per PID.
  `promptedAt` matched its own timer to the second (1h 19m) where counting
  from a service restart showed 4 minutes. The format is undocumented, so
  anything unexpected must fall back to the heuristics. The `.key` files
  next to it are secrets: never open them.
- Recorded history, 2026-12: all 278 Codex turns and all 285 OpenCode
  sessions had a proper end, also failed and interrupted ones. OpenCode's
  `time_busy` is the time of the prompt. All 22 finished Devin sessions
  ended in a reply without tool calls, but `last_activity_at` moved up to
  hours later and made idle sessions look busy. Sorting its messages by
  `created_at` took up to 250 ms per poll, by `row_id` 0.06 ms.
- A working Claude never left its terminal silent for more than one poll in
  45 s of three sessions, and Codex stayed above 400 B/s for a whole turn.
  Both have the 10 s rule for an open question. The approval prompt of
  Codex itself has not been seen live.
- Codex creates its rollout file with the first prompt. Judged by activity
  before that, it looked busy while starting and while the user typed.
- Agents fork short-lived processes under their own name, and wrappers keep
  it. Once one process in a window reports its state, ignore the rest.
- The clock panel is the one place that shows `time.time()`. `clock.now()`
  ignores NTP corrections, so it would display a wrong time after boot.

## Apps on a display button (tried on Hyprland 0.57, 2026-12)

- A dwindle layout is a tree of straight cuts, so the window places alone are
  enough to rebuild it: focus a window, `preselect` a side, open the next one,
  then `window.resize` with an address and an exact size. Resize right after
  each split, later it moves the wrong one. Eight random layouts with up to
  five windows came back within 1 px, also floating and on a scaled monitor.
- Exec rules can't place these apps. They go through `uwsm-app` or a running
  browser, so the window belongs to another process. Wait for a new address.
- A window floated by hand opens tiled the next time. Don't wait for a
  floating one.
- Chromium leaves the port out of an app window's class. All local tools are
  `chrome-127.0.0.1__-default`, and only the title tells them apart.
- Agents start through an interactive shell. PATH and aliases come from
  `.bashrc`, and the compositor doesn't have them.
- To test windows without touching the desktop, run Hyprland inside a headless
  sway (`WLR_BACKENDS=headless`) with its own `XDG_RUNTIME_DIR`. Hyprland needs
  a newer `xdg_wm_base` than sway 1.x offers, so a small proxy has to raise the
  announced version from 5 to 6.

## Dictation (voxtype)

- Backend caps takes at `max_duration_secs = 60` — recording can end
  under a held button. `_watch_dictation` polls `voxtype status`
  (idle/recording/transcribing) ~1/s while we believe we record,
  with a 3s grace for warm-up.
- Pad 16: dark at rest, red blink while recording, green flash on
  double-tap Enter. REC button = click-to-talk toggle (NOT hold), no
  tap actions. During a take: one tap stops; double-tap stops and
  queues Enter fired only after the transcript pastes
  (`_enter_when_transcribed`, ~20s cap). REC key LED is single-color
  hardware; pads are RGB.

## Input and transport regression checks

- One HID report can contain both SHIFT and STEP, or a jog release
  and the last turn. Publish SHIFT before callbacks and process the turn
  before releasing the jog. Require a matching Control press. An empty
  cached client list can mean a failed poll. Only a fresh explicit []
  confirms shutdown. Always mock shutdown and close_active in tests.
- Every knob goes through `knobs.py` and steps by distance, never on a
  timer. Knob 7 used to step every 32 ticks and 0.25 s: 140 journaled moves
  never skipped a slot, but any normal turn ran at the time limit and
  overshot (3, 2, 1, 2, 3, 2, 1). Brightness ran its whole range, and locked
  the unit, in a fifth of a turn. A whole turn was too slow for the user,
  0.4 is the middle. A quick turn is about 750 ticks a second.
- Moves land the same with the monitor blanked. Reaching a slot that holds
  a window can light it again, probably by the cursor warp and Hyprland's
  `mouse_move_enables_dpms`.
- The wheel sorts the windows from a fresh poll at every click. It used to
  keep the order for a walk, and knob 7 put a window on a workspace which that
  order didn't know, so it was skipped or came last. Random moves on a nested
  Hyprland with two monitors: 63 wrong steps in 24 runs before, none after.
- A fullscreen window reports the corner of its monitor, and focusing its
  neighbor hands the fullscreen over. Sorted by that, the wheel bounced between
  two windows for good. `Client.spot` keeps the place it had before.
- After a close the neighbor slides into the very same place. Remember who
  comes next before closing, places compared afterwards skip it half the time.
- A disconnected MK2 loses release edges. Clear holds on unplug and
  invalidate the closed descriptor before retrying. Other threads can
  reuse its number while the device is absent.
- Consume a dictation hold once. Otherwise the recorder timeout becomes
  a new start on the next tick. A failed status poll is unknown. A result
  from an earlier take must never stop or submit a newer one.
- An absent stream PID and a failed mpv probe both produce None, which
  used to pass the equality check. Require a positive PID. Match IPC
  replies by request_id, since events can precede a split reply.
- Logind announces the resume once, and it can fall between two `busctl
  wait` calls. `_overslept()` wakes the unit when CLOCK_BOOTTIME shows that
  the machine slept, or a minute after a cancelled suspend.
