# Popbuster PB-01 Owner-Manual Product Reference

**Purpose:** factual source material for a printed consumer owner's manual.
This records the repository implementation as of 2026-12-09. It separates
available behavior from planned work and hardware details that need validation.

## Status Labels

| Label | Meaning |
| --- | --- |
| **IMPLEMENTED** | Present in the application or Pi installation scripts. |
| **VALIDATED** | Exercised on the assembled prototype. |
| **PLANNED** | Intended, but not an available product feature. |
| **NEEDS HARDWARE VALIDATION** | Software exists, but final-unit reliability is unqualified. |
| **NOT AVAILABLE** | No owner-facing feature exists. |

## Product Summary

PB-01 plays family-video clips stored locally on its microSD card. It can
browse clips by people, places, occasions, years, and pets; play a tape or a
filtered group; and use a recognized miniature RFID tape to start a collection.

PB-01 stores and plays its video library locally. It does **not** currently
download new videos, show download progress, or let owners edit metadata from
a phone. Those are planned features. Application updates from Popbuster's
private GitHub release channel are **IMPLEMENTED**, pending final prototype
validation.

## Startup, Shutdown, and Restart

### Start

1. Connect USB-C power. The Pi boots automatically; PB-01 has no documented
   standby mode or rear power button.
2. A unit may show Raspberry Pi/Plymouth imagery and the optional app-start
   video.
3. Popbuster then shows, in order:

   ```text
   POPBUSTER BIOS 0.1
   CHECKING TAPE BAY...
   SPINNING UP PHV DECK...
   RETICULATING SPLINES...
   READY.
   ```

4. The Home screen opens.

The boot animation and total boot duration are **NEEDS HARDWARE VALIDATION**.
Do not promise a particular animation or startup time until the shipping image
is fixed.

### Turn Off

1. From Home, press the physical **Menu** button.
2. `Power off` is the first Settings row. Press **Select**.
3. PB-01 displays:

   ```text
   POWERING OFF...

   WAIT FOR THE SCREEN TO GO DARK.
   ```

4. Wait for the display/backlight to go dark before unplugging.

If Linux cannot accept the request, PB-01 shows:

```text
UNABLE TO POWER OFF

PLEASE TRY AGAIN.
```

This requires the one-time Pi manufacturing setup from
`scripts/install-pi-poweroff`. Confirm it on every production image before
publishing the shutdown instruction.

### Restart

There is no owner-facing `Restart` command. After PB-01 has fully powered off,
unplug and reconnect USB-C power. Do not present abrupt unplugging as a normal
shutdown method.

## Physical Buttons and Remote

### Front Panel

The prototype implements six front-panel actions. All six were reported
working in the assembled prototype. Final labels and production reliability are
**NEEDS HARDWARE VALIDATION**.

| Button | Action | Normal use |
| --- | --- | --- |
| Up | `Up` | Move up; raise volume while video is playing. |
| Down | `Down` | Move down; lower volume while video is playing. |
| Left | `Left` | Back, previous/restart, or seek backward. |
| Right | `Right` | Enter/right, next, or seek forward. |
| Select | `Primary` | Choose, pause/resume, or activate a highlighted item. |
| Menu | `Menu` | Open Settings from Home; pause/resume or back during playback. |

### IR Remote

The installed NEC remote supports five actions. It does **not** provide a
mapped Menu action.

| Remote key | Action |
| --- | --- |
| Up arrow | Up |
| Down arrow | Down |
| Left arrow | Left |
| Right arrow | Right |
| Center / Enter | Select |

Numeric, power, media, and other remote keys are **NOT AVAILABLE**. The
front-panel Menu button is required for Menu-specific functions.

The control matrix describes the shared Popbuster actions. Confirm held-key
behavior with the final remote/receiver pair before describing remote seeking
or remote hold-to-eject as a guaranteed owner feature.

### Exact Control Behavior by Screen

| Screen | Up / Down | Left | Right | Select | Hold Select | Menu |
| --- | --- | --- | --- | --- | --- | --- |
| Startup / `PHV` transition | No documented owner action. | No documented owner action. | No documented owner action. | No documented owner action. | Returns Home. | No documented owner action. |
| Home | Move through the focused column. | From results, returns to filters. | From filters, moves to results; from results, activates the row. | Activates a filter, `+ More`, Settings, `Play all`, tape, or `Clear filters`. | Returns Home. | Opens Settings. |
| Settings | Move between rows. | Toggle Jingle/Commercials if highlighted; otherwise no change. | Same as Left. | Activates the row. | Returns Home. | Returns Home. |
| Wi-Fi setup | No action. | Closes setup. | No action. | Closes setup. | Closes setup. | Closes setup. |
| Playing | Volume in 5% steps. | Tap: restart/previous. Hold: seek back. | Tap: next. Hold: seek forward. | Pause. | Eject queue and return Home. | Pause. |
| Pause controls | Move through actions. | Tap: restart/previous. Hold: seek back. | Tap: next. Hold: seek forward. | Activate action. | Eject queue and return Home. | Resume playback. |
| Chapters | Move through chapters. | Hide Chapter Info; then return to controls. | Open Chapter Info. | Start highlighted chapter. | Eject queue and return Home. | Return to pause controls. |
| Error | No action. | No action. | No action. | Open Home. | Open Home. | Open Home. |

### Press-and-Hold Details

- Hold **Left** or **Right** for about 0.45 seconds in playback or normal
  pause controls to seek. PB-01 moves in 5-second steps about every 0.18
  seconds while held.
- Seeking is disabled in Chapters.
- Hold **Select** for about 1.2 seconds to eject the current queue. This is a
  playback action, not a physical cassette eject mechanism.
- A Left tap restarts the current clip when it is more than three seconds in;
  otherwise it moves to the previous clip, if one exists.

## Home Screen and Filters

The Home header is `POPBUSTER HOME VIDEO` with the current time. The left
column is `FILTER BY`. The right column is `TAPES` with no filters,
`SELECTION` with matches, or `NO TAPES FOUND` when a filter combination has
no matching clips.

Available categories depend on the local library. The current order is:

```text
People
Places
Occasions
Years
Pets
```

- Categories begin in a six-item preview. Extra values appear through
  `+ More (n)`.
- Select a category heading to collapse or reopen it; select `+ More (n)` for
  the full list.
- `People` and `Pets` are multi-select. A clip must contain **all** selected
  values.
- `Places`, `Occasions`, and `Years` are single-select. Selecting the same
  value again clears that category.
- Across categories, matches overlap: a clip must satisfy every active filter.

The results begin with `Play all <n> clips`, followed by matching tape rows.
Selecting a tape plays only its matching clips. When nothing matches, the
only results action is `Clear filters`.

Tape rows may show original tape-label photography. A tape without a supplied
image displays a generated dark label; do not promise an image for every tape.

## Playback, Pause, Chapters, Seeking, and Volume

### Queue and Playback

Starting a Home selection or recognized tape shows:

```text
PHV
POPBUSTER HOME VIDEO
```

for about 1.8 seconds, then begins the first clip. PB-01 stores a resume
position per clip when paused, stopped, or ejected. Returning to a clip can
resume it from that saved position.

At a clip's end, PB-01 starts the next queue item. At the end of a queue it
returns Home; there is no separate end-of-queue screen.

At clip start or resume, the screen briefly shows `NOW PLAYING`, the clip
title, selected tape/filter title, and `n OF n`. Up/Down shows `VOLUME n%`.
Volume is remembered from 5% through 100%. Seeking feedback reads
`<<  mm:ss / mm:ss` or `>>  mm:ss / mm:ss`.

### Pause Menu

Press Select or the front-panel Menu button during playback. The header shows
the clip title, queue title, `PAUSED`, and the clock. The video panel shows
`STEREO / <position> / <duration>` and `CLIP n OF n`.

Exact pause rows:

```text
▶ Resume
◀◀ Previous clip
▶▶ Next clip
■ Stop playback
ⓘ Tape info
☷ Chapters
▴ Eject tape
```

| Row | Behavior |
| --- | --- |
| `Resume` | Returns to video playback. |
| `Previous clip` | Uses the standard Left restart/previous behavior. |
| `Next clip` | Advances; returns Home at the queue end. |
| `Stop playback` | Stops the queue and returns Home. |
| `Tape info` | **INCOMPLETE.** It redraws pause controls; it has no detail screen. |
| `Chapters` | Opens the queue browser. |
| `Eject tape` | Stops the queue and returns Home. |

### Chapters and Chapter Info

The queue browser title is `CHAPTERS (n)`. Each chapter is a clip in the
current queue. Select starts the highlighted chapter. Right opens `CHAPTER
INFO`; Left closes that panel or returns to pause controls.

When present locally, Chapter Info may show the clip title and:

```text
Year:
People:
Places:
Occasion:
Pets:
```

Long values wrap. Only existing local metadata appears; PB-01 has no owner
metadata editing feature.

## RFID Tapes: Recognition, Removal, Ejection, and Switching

A miniature tape uses a passive RFID/NFC tag. PB-01 reads its immutable UID
and matches it against the locally installed tape library.

| Situation | Current behavior |
| --- | --- |
| Recognized tape with local clips | Starts the assigned queue. |
| Same tape remains inserted | Does not trigger again. Remove it before using it again. |
| Tape removed during playback | Playback continues; removal does not stop or eject. |
| New tape inserted during playback | Ignored until the current queue is stopped/ejected and PB-01 is at Home or an error screen. |
| Eject | Hold Select for about 1.2 seconds, or select `▴ Eject tape`. |
| Switch tapes | Eject/stop, remove the first tape, then insert the next. |

The final tag model, read range, placement tolerance, and insertion
orientation are **NEEDS HARDWARE VALIDATION**. A prototype tape was reported
to read in both directions; that is not yet a final product specification.

### Unknown Tapes and Missing Content

| Wi-Fi state | Current result |
| --- | --- |
| Connected to household Wi-Fi | Shows `CHECKING FOR TAPE UPDATES...`, then `UPDATE CHECK FAILED: Updates are not configured for this Popbuster yet.` |
| Not connected to household Wi-Fi | Opens Wi-Fi setup. |
| Future refresh succeeds but tape remains absent | Controller is prepared to show `TAPE NOT AVAILABLE` and `CALL CUSTOMER SUPPORT`; no real refresh service exists today. |

The final friendly unknown-tape/support screen is **PLANNED**.

## Settings

Press the physical Menu button from Home. Exact Settings rows, in order:

```text
Power off
Wi-Fi setup
Opening jingle   On/Off
Commercials      On/Off
Back
```

| Setting | Current behavior | Publication status |
| --- | --- | --- |
| `Power off` | Requests a clean Linux shutdown. | **IMPLEMENTED**, pending per-unit authorization validation. |
| `Wi-Fi setup` | Starts temporary Wi-Fi and a phone setup page. | **IMPLEMENTED**, needs final gift-unit testing. |
| `Opening jingle` | Enables/disables the app-start video when installed; remembered by the unit. | **IMPLEMENTED.** |
| `Commercials` | Remembers an On/Off preference but does not insert commercials. | Setting implemented; playback feature **NOT AVAILABLE**. |
| `Back` | Returns Home. | **IMPLEMENTED.** |

Left and Right directly toggle `Opening jingle` and `Commercials` when one is
highlighted. Select performs the same toggle or activates the selected row.

## Wi-Fi Setup and Disconnection

### Connect

1. Select `Wi-Fi setup` in Settings.
2. PB-01 displays `WI-FI SETUP`, then:

   ```text
   On your phone, join:
   Popbuster Setup

   Password:
   PB-XXXX-XXXX

   Then open:
   10.42.0.1:8080

   Select or Left to close
   ```

3. Join `Popbuster Setup` on a phone, then open the displayed address.
4. The phone page title is `POPBUSTER SETUP` and says `Choose the Wi-Fi
   network for this TV.` Choose a listed network or `Other network…`, provide
   its password, and press `Connect Popbuster`.
5. On success the phone says `Connected to <network>. You can return to
   Popbuster.` PB-01 leaves temporary setup and returns to Settings or Home.

Starting setup disconnects any active household Wi-Fi connection. Select,
Left, or Menu closes setup and removes the temporary setup network. There is
no owner-facing “forget network” command.

### Disconnection

- Local playback continues when household Wi-Fi disconnects.
- PB-01 has no visible Wi-Fi-status indicator or owner-facing reconnect
  command.
- Application updates are checked during startup after a saved household
  network becomes available. There is no update notification or manual
  update command in the owner interface.
- Setup startup errors read `WI-FI SETUP FAILED: <detail>`.

The phone setup flow is **IMPLEMENTED**. Network range, final enclosure
behavior, and multi-unit setup remain **NEEDS HARDWARE VALIDATION**.

## Content Downloading, Progress, Errors, and Retry

| Feature | Status |
| --- | --- |
| Check on a missing-tape scan | **IMPLEMENTED trigger.** |
| `CHECKING FOR TAPE UPDATES...` status | **IMPLEMENTED.** |
| Content download | **NOT AVAILABLE.** |
| Progress percentage/bar | **NOT AVAILABLE.** |
| Retry button or automatic retry after failure | **NOT AVAILABLE.** |
| Application update/install flow | **IMPLEMENTED**, pending final prototype validation. A verified release is installed before Popbuster opens; a failed verification restores the prior revision. |
| Google Drive delivery | **PLANNED.** |

The current delivery adapter deliberately returns this exact detail:

```text
Updates are not configured for this Popbuster yet.
```

Do not state that PB-01 can receive new mailed-tape content over Wi-Fi until
authenticated delivery, cache handling, progress UI, failure recovery, and
production validation exist. Automatic application updates need final
prototype validation before they appear in consumer copy.

### Other Current Status and Error Text

| Condition | Exact current text |
| --- | --- |
| No configured tapes available to the legacy default-tape action | `NO TAPES CONFIGURED` |
| A selected tape has no playable local clips | `NO VIDEOS FOUND` |
| No locally installed clips are available for shuffle playback | `NO LOCAL VIDEOS FOUND` |
| Unknown legacy RFID payload | `UNKNOWN TAPE` |
| Wi-Fi setup cannot start | `WI-FI SETUP FAILED: <detail>` |
| Shutdown request is rejected | `UNABLE TO POWER OFF` followed by `PLEASE TRY AGAIN.` |

The final consumer-friendly error/support design is **PLANNED**. In
particular, do not present `CALL CUSTOMER SUPPORT` as a usable instruction
until a real support contact exists.

## Known Limitations and Publication Holds

### Implemented but Incomplete

- `Tape info` exists but has no detail screen.
- `Commercials` is only a remembered preference; no commercial playback exists.
- End-of-queue returns Home without a dedicated final screen.
- No cassette-insertion switch exists; RFID presentation is the only tape
  detection signal.
- No status LED behavior exists.
- No captions, mute, search, playlists, or owner metadata editing exist.
- Micro-HDMI is a development/service path, not a consumer feature.

### Do Not Publish as Owner Instructions Yet

- A guaranteed boot duration or exact boot animation.
- RFID tag model, read distance, placement tolerance, or orientation.
- Final button labels, remote range, or IR receiver viewing angle.
- Safe repeated hard-unplug behavior or microSD recovery expectations.
- Final enclosure temperature, airflow, or sustained-playback thermal limits.
- Wi-Fi-delivered content, QR codes, Google Drive access, or phone metadata
  entry.
- A support contact for `CALL CUSTOMER SUPPORT`.

## Manufacturing / Service Notes (Not Owner Manual Copy)

- Every Pi needs kiosk setup, local media, the button dependency, and
  `scripts/install-pi-poweroff` authorization.
- Every miniature tape UID must appear in its intended tape definition's
  `rfid_uids` list before it works offline.
- The display, buttons, remote, RFID reader, audio, and final ventilation need
  a final acceptance test for each unit.
- Preserve a known-good microSD image and recovery procedure before shipping.

## Evidence

| Area | Repository source |
| --- | --- |
| Controls and state behavior | `src/popbuster/app.py`, `src/popbuster/input.py` |
| Front-panel buttons | `src/popbuster/adapters/gpio_buttons.py`, `scripts/install-pi-buttons` |
| Screen terms and playback UI | `src/popbuster/ui/qt_app.py`, `src/popbuster/ports.py` |
| RFID and catalog lookup | `src/popbuster/adapters/rc522.py`, `src/popbuster/catalog.py`, `assets/library/*.yml` |
| Remote keymap | `support/ir/popbuster-nec.keymap` |
| Wi-Fi setup | `src/popbuster/wifi.py`, `src/popbuster/wifi_setup.py`, `src/popbuster/wifi_launcher.py` |
| Shutdown | `src/popbuster/power.py`, `scripts/install-pi-poweroff` |
| Disabled delivery | `src/popbuster/delivery.py` |
