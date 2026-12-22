# Popbuster

Popbuster is a custom Barbie-scale CRT-style home-video appliance prototype. This repository starts with a desktop vertical slice that can run on macOS and later move toward Raspberry Pi OS.

The current slice is intentionally small:

- Python application with native windows
- mocked hardware through keyboard controls
- boot/loading sequence
- app-start intro video
- home menu that doubles as the idle screen
- PHV / Popbuster Home Video bumper
- local video playback
- play/pause, eject/back, and resume position
- persisted config with opening-jingle and commercial-breaks toggles
- two-window DSI/HDMI simulation with mirrored output for development
- application logic separated from future RFID, IR, GPIO, LED, microswitch, audio, and display integrations

## Architecture

The smallest sensible shape is:

- `popbuster.app`: appliance state machine and user actions
- `popbuster.catalog`: loads the YAML media library, tape filters, and filter menus
- `popbuster.config`: loads and saves appliance settings
- `popbuster.input`: hardware-neutral appliance actions for keyboard, IR, and GPIO adapters
- `popbuster.resume`: stores playback positions
- `popbuster.ports`: protocols for display/video/hardware-facing adapters
- `popbuster.ui.qt_app`: desktop adapter using Qt windows, keyboard input, and QtMultimedia playback

This keeps the first prototype concrete while leaving a clean replacement point for Raspberry Pi hardware adapters later.

## UI and Playback Stack

Recommended stack: **PySide6 / Qt for Python** with **QtMultimedia**.

Why:

- runs as a local appliance-style app, not a browser app
- supports multiple native windows for HDMI/internal display simulation
- handles keyboard input and media playback in one toolkit
- works on macOS for development and has a realistic Raspberry Pi OS path

Tradeoffs:

- QtMultimedia depends on platform media backends. MP4/H.264 generally works on macOS, but Raspberry Pi OS may require installing the right GStreamer packages.
- PySide6 wheels are not available for every bleeding-edge Python release. Use Python 3.11, 3.12, or 3.13.
- The current adapter is desktop-first. Later Pi display/audio routing may need a dedicated adapter or launch configuration.

Alternatives considered:

- `pygame`: simple input and drawing, but video playback is not a good fit.
- `tkinter`: built in, but no strong native video story.
- VLC bindings: capable playback, but adds a heavier external runtime dependency.
- Browser UI: flexible, but the project goal is a local appliance rather than a web app.

## Visual Direction

Popbuster's design north star is a text-first "VHS player meets streaming library" interface: a cozy family-video catalog that feels like a CRT appliance, not a modern app reskin. Main menu and browsing screens should lean into tape labels, simple rows, metadata filters, black backgrounds, white text, restrained blue selection states, and subtle scanline/static texture.

![Popbuster UI north star](docs/design/popbuster-ui-north-star.png)

The pause menu should move toward this split-control VHS overlay reference:

![Popbuster pause menu north star](docs/design/pause-menu-north-star.png)

Do not require thumbnails or clip stills for the core library UI. The home videos themselves are the visual payoff, and many clips will only have metadata. Playback overlays should stay minimal so pause, fast-forward, and rewind never obscure the image: title, tape/filter title, elapsed time, queue position, and temporary volume/scrub indicators are enough.

## Setup

From this directory:

```bash
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
python -m popbuster
```

If `python3.13` is not available, use Python 3.11 or 3.12. Avoid Python 3.14 for now because PySide6 support may lag behind it.

Resume positions are saved in `~/.popbuster/resume_positions.json`. For sandboxed development or tests, override that location:

```bash
POPBUSTER_STATE_DIR=/tmp/popbuster-state python -m popbuster
```

Appliance settings are saved next to the resume file in `config.json`.

## Raspberry Pi Development

### New Pi Setup Checklist

For a complete gift-unit card provision, follow
[SD card provisioning](docs/sd-card-provisioning.md). The checklist below is
older development-oriented reference material and does not cover the complete
shipping flow.

Use this path for each fresh Popbuster unit. It assumes a Raspberry Pi 5, Raspberry Pi OS with desktop, the Waveshare 4.3-inch 800x480 DSI display connected to `CAM/DISP 0`, and SSH access from the Mac.

1. Flash the microSD card with Raspberry Pi Imager.
   - OS: Raspberry Pi OS with desktop, 64-bit.
   - Hostname: `popbuster` for the prototype, or a per-unit name like `popbuster-jessie`.
   - User: `johnp` for the prototype, or the intended owner/user for a gift unit.
   - Enable SSH.
   - Configure Wi-Fi.
   - Use a real password for gift units.

2. Boot the Pi with the official Raspberry Pi 5 power supply.
   - Avoid powering the Pi from a laptop or low-current USB-C power strip.
   - If the display shows a low-voltage warning, fix power before debugging software.

3. SSH in from the Mac.

```bash
ssh johnp@popbuster.local
```

If `.local` name resolution is flaky, use the Pi's IP address instead.

4. Update Raspberry Pi OS.

```bash
sudo apt update
sudo apt full-upgrade
sudo reboot
```

5. Install system packages.

```bash
sudo apt install git python3-venv labwc x11-apps wlr-randr pulseaudio-utils
```

6. Configure the DSI display in `/boot/firmware/config.txt`.

```bash
sudo nano /boot/firmware/config.txt
```

Use the display settings in [Pi DSI Display](#pi-dsi-display), then reboot.

7. Verify that the display is detected.

```bash
wlr-randr
ls -la /sys/class/drm
```

Expected: an enabled `DSI-1` output at `800x480`. If you see `NOOP-1 "Headless output"`, recheck the DSI cable direction, the `CAM/DISP 0` port, and the `dsi0` overlay option.

8. Deploy Popbuster from the Mac.

```bash
cd "$HOME/Documents/Popbuster"
PI_HOST=popbuster.local scripts/deploy-pi
```

Use `PI_HOST=192.168.0.18` or the current IP address if `.local` is not resolving.

9. Create the Python environment on the Pi.

```bash
cd ~/popbuster
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e .
```

10. Hide the Linux console flash during boot handoff.

```bash
cd ~/popbuster
scripts/install-pi-console-hide
```

This adds `vt.global_cursor_default=0 loglevel=3` to `/boot/firmware/cmdline.txt` and keeps a backup at `/boot/firmware/cmdline.txt.before-popbuster-console-hide`.

11. Keep Plymouth on the stable stock spinner.

```bash
sudo plymouth-set-default-theme -R spinner
```

12. Remove any leftover input-rule experiment from earlier prototypes.

```bash
sudo rm -f /etc/udev/rules.d/99-popbuster-input.rules
sudo udevadm control --reload-rules
```

13. Install the current appliance boot mode.

```bash
cd ~/popbuster
scripts/install-pi-kiosk
sudo reboot
```

Expected boot path:

```text
Plymouth spinner
Popbuster fullscreen
```

If kiosk mode misbehaves, recover over SSH:

```bash
ssh johnp@popbuster.local
cd ~/popbuster
scripts/restore-pi-desktop
sudo reboot
```

After restoring the desktop, reinstall desktop-session autostart if needed:

```bash
cd ~/popbuster
scripts/install-pi-autostart
sudo reboot
```

### Deploy From macOS

Deploy the current project from macOS to the Pi:

```bash
scripts/deploy-pi
```

Defaults:

```text
PI_HOST=popbuster.local
PI_USER=johnp
PI_PATH=/home/johnp/popbuster
```

Override any of those environment variables if needed.

### Private GitHub App Updates

Popbuster units can update their application code from the private GitHub
repository without replacing their SD cards. Videos in
`assets/videos/home_videos/`, saved settings, and viewing progress stay on the
Pi and are not changed by this process.

Use `main` for normal development. After testing a commit, promote it to the
branch that gift units receive:

```bash
git push origin main:release
```

After deploying this version to each Pi, configure that Pi once:

```bash
cd ~/popbuster
scripts/install-pi-github-updater
```

The first run creates a unique public key and prints it. Add that key in the
GitHub repository's **Settings > Deploy keys** with write access disabled, then
run the installer again. Each Pi should have its own key.

At startup, Popbuster waits briefly for its saved Wi-Fi connection and then
checks the `release` branch. It also checks once after a successful household
Wi-Fi setup or later reconnection. A check during active or paused playback is
deferred until Popbuster returns to a non-playback screen. If a newer approved
version is available, Popbuster installs and verifies it, then restarts into
the updated application. A failed installation restores the previous working
revision. To bypass a startup check during troubleshooting:

```bash
POPBUSTER_AUTO_UPDATE=0 scripts/run-pi
```

To check manually after Wi-Fi is connected:

```bash
scripts/update-from-github
```

### Pi Preflight

Before sealing or shipping a unit, run this on the Pi:

```bash
cd ~/popbuster
scripts/pi-doctor
```

It verifies the deployed application, local video library, kiosk, RFID and IR
services, button dependency, audio device, Wi-Fi state, GitHub update setup,
clean power-off permission, and available storage. Warnings identify items
that need a physical check; failures name the install script or log to use.

On the Raspberry Pi 5 desktop session, run Popbuster against the active Wayland display:

```bash
cd /home/johnp/popbuster
source .venv/bin/activate
XDG_RUNTIME_DIR=/run/user/1000 WAYLAND_DISPLAY=wayland-0 python -m popbuster
```

For the current DSI appliance-style test mode, use:

```bash
scripts/run-pi
```

That wraps:

```bash
XDG_RUNTIME_DIR=/run/user/1000 WAYLAND_DISPLAY=wayland-0 python -m popbuster --single-display --fullscreen
```

To compare against the windowed desktop path while debugging Pi video rendering:

```bash
POPBUSTER_FULLSCREEN=0 scripts/run-pi
POPBUSTER_FULLSCREEN=0 POPBUSTER_SINGLE_DISPLAY=0 scripts/run-pi
```

The default macOS/development mode still opens two mirrored windows. Pi mode uses
one fullscreen window, hides the cursor, and uses tighter text padding for the
smaller screen. If HDMI is connected before Popbuster starts, it prefers the
TV display and routes audio to its HDMI sink; without HDMI it uses the internal
MAX98357A speaker. Connecting HDMI from any normal Popbuster screen presents a
restart prompt. During playback, the clip pauses first. Choose `Restart TV` to
reboot into the HDMI configuration, or `Cancel` to return to the prior internal
display screen. On the prompt, `Up` restarts and `Down` cancels.
Set
`POPBUSTER_OUTPUT_SCREEN=DSI` or `POPBUSTER_OUTPUT_SCREEN=HDMI` to force a
particular display while troubleshooting, and use
`POPBUSTER_AUDIO_OUTPUT=internal`, `hdmi`, or `none` to override automatic
audio selection. When `wlr-randr` is installed, the kiosk selects 1920x1080
for HDMI by default: the TV still fills its panel, while Pi playback remains
responsive. Set `POPBUSTER_HDMI_MODE=native` before `scripts/run-pi` to retain
the display's native mode for troubleshooting.

### Wi-Fi Setup Service

Popbuster's phone-first onboarding service is intentionally separate from the TV UI. It scans nearby networks before creating a temporary `Popbuster Setup` WPA2 access point, then serves a small local setup page at `http://10.42.0.1:8080`. The phone joins that temporary network, chooses the household Wi-Fi network, and supplies its password. NetworkManager saves the resulting connection; Popbuster can then use the household network for future software updates.

Develop the phone page on macOS without Pi hardware:

```bash
cd "$HOME/Documents/Popbuster"
source .venv/bin/activate
popbuster-wifi-setup --demo --host 127.0.0.1
```

For a Pi integration test, start a temporary access point using a unique password. This intentionally disconnects the Pi from its current Wi-Fi network while setup mode is active:

```bash
cd ~/popbuster
scripts/start-wifi-setup --setup-password "choose-a-unique-password"
```

Join `Popbuster Setup` from a phone, then open `http://10.42.0.1:8080`. Stopping the service removes the temporary NetworkManager connection. The TV's `Settings > Wi-Fi setup` screen generates and displays the temporary network password and local URL; QR-code presentation is still pending.

### Remote Library Delivery

Google Drive is Popbuster's canonical remote library. It holds the master, shareable home-video files so the family can watch them without using a Popbuster TV.

Settings will eventually offer a QR code that opens the family Google Drive library on a phone. This is a companion path for browsing or sharing the videos, not a replacement for Popbuster's authenticated device-delivery flow.

Each Popbuster unit will authenticate to a small delivery service with its own revocable device token. That service reads the approved catalog and media from Drive, returns only the updates needed by that device, and records download acknowledgements. The appliance never receives a Google credential that can browse the whole family library.

When a tape UID is not available locally, Popbuster should first check for updates when it has Wi-Fi. If it does not have Wi-Fi, it should offer the phone-first Wi-Fi setup flow. After a successful update, it rechecks the tape UID; a UID still absent from the refreshed catalog leads to the friendly support screen.

The appliance controller already owns this Wi-Fi-triggered retry flow. The Drive-backed service is not implemented yet, so ordinary Popbuster units retain the safe default of no remote media delivery.

#### Local Package Development

The delivery core has a deliberately local, checksum-verified package format now. It makes the eventual Drive transport replaceable: Drive only needs to obtain a package before the same installer validates and applies it. A package includes the full catalog plus the selected clips, and its manifest records a revision, byte count, and SHA-256 checksum for every file.

Build a test package on the Mac without changing the catalog or source clips:

```bash
cd "$HOME/Documents/Popbuster"
scripts/build-library-package \
  --output /tmp/popbuster-library-test \
  --tape rinaldi_popenuck_1996 \
  --revision test-001
```

Copy that directory to a test Pi, then apply it directly:

```bash
cd ~/popbuster
scripts/apply-library-package /path/to/popbuster-library-test
```

The command validates every source file before it changes Popbuster's library. Repeating a package with the same revision is a no-op. This is development and staging tooling only: it does not download from Google Drive, authenticate a device, show download progress, or restart the app.

### Pi DSI Display

The Waveshare 4.3-inch 800x480 non-touch DSI display should be configured explicitly instead of relying on Raspberry Pi OS display auto-detection. Auto-detect worked intermittently after kernel/initramfs updates, and warm reboots could come back headless.

Edit `/boot/firmware/config.txt` on the Pi:

```bash
sudo nano /boot/firmware/config.txt
```

Use this display section:

```text
# Automatically load overlays for detected DSI displays
display_auto_detect=0

# Automatically load initramfs files, if found
auto_initramfs=1

# Enable Waveshare 4.3" 800x480 non-touch DSI display on Pi DSI0
dtoverlay=vc4-kms-dsi-waveshare-800x480,dsi0,disable_touch

# Enable DRM VC4 V3D driver
dtoverlay=vc4-kms-v3d
max_framebuffers=2
```

After saving, reboot and verify that the desktop sees the real panel:

```bash
wlr-randr
ls -la /sys/class/drm
```

Expected output includes an enabled `DSI` connector at `800x480`. If `wlr-randr` shows `NOOP-1 "Headless output"`, the OS is running but did not detect the display.

### Pi Autostart

The current autostart path is a user-level systemd service that runs after the Pi desktop session starts. This assumes the Pi is configured to log into the desktop automatically, because Popbuster currently renders into that Wayland session.

After deploying to the Pi, install the service on the Pi:

```bash
cd /home/johnp/popbuster
scripts/install-pi-autostart
```

Start it immediately without rebooting:

```bash
systemctl --user start popbuster.service
```

Useful service commands:

```bash
systemctl --user status popbuster.service
journalctl --user -u popbuster.service -f
systemctl --user restart popbuster.service
systemctl --user stop popbuster.service
systemctl --user disable popbuster.service
```

The installed unit lives at `~/.config/systemd/user/popbuster.service`. It runs `scripts/run-pi`, so the same `POPBUSTER_FULLSCREEN`, `POPBUSTER_SINGLE_DISPLAY`, and `WAYLAND_DISPLAY` overrides still apply through the service file.

### Pi Kiosk Session

Kiosk mode is the current appliance-style boot path. It uses a minimal `labwc` Wayland session and configures LightDM autologin to start `popbuster-kiosk` instead of the normal Raspberry Pi desktop. The regular desktop is not deleted and can be restored over SSH.

Install the compositor dependency on the Pi:

```bash
sudo apt install labwc x11-apps
```

After deploying Popbuster, install kiosk mode:

```bash
cd /home/johnp/popbuster
scripts/install-pi-kiosk
sudo reboot
```

Expected boot path:

```text
Plymouth spinner
Popbuster fullscreen
```

A brief black screen with a blinking text cursor between Plymouth and Popbuster is the Linux virtual terminal showing during session handoff. It is separate from the mouse pointer inside Popbuster. Leave this alone for now unless it becomes more distracting than the risk of boot/display churn.

The kiosk installer creates a transparent cursor theme at `~/.icons/popbuster-blank` and starts the kiosk compositor with that cursor theme. The restore script also removes the old experimental `99-popbuster-input.rules` udev rule if it exists, because that rule can leave the Pi in a confusing input state after cursor experiments.

If kiosk mode fails, recover over SSH:

```bash
ssh johnp@192.168.0.18
cd ~/popbuster
scripts/restore-pi-desktop
sudo reboot
```

If the normal desktop still appears instead of Popbuster, verify that LightDM can read the kiosk session file:

```bash
ls -la /usr/share/wayland-sessions/popbuster-kiosk.desktop
cat /etc/lightdm/lightdm.conf.d/90-popbuster-kiosk.conf
lightdm --show-config
```

The session file should be readable by everyone, for example `-rw-r--r--`. Raspberry Pi OS may load `/etc/lightdm/lightdm.conf` after the `conf.d` file, so `scripts/install-pi-kiosk` also backs up and patches the main config at `/etc/lightdm/lightdm.conf.before-popbuster-kiosk`. The kiosk session should live in `/usr/share/wayland-sessions`, not `/usr/share/xsessions`; an X session launches Cage nested under Xorg and can produce a black screen.

After returning to the normal desktop, reinstall desktop-session autostart if desired:

```bash
cd ~/popbuster
scripts/install-pi-autostart
```

### Plymouth Boot Splash

The current stable boot splash uses Plymouth's stock `spinner` theme:

```bash
sudo plymouth-set-default-theme -R spinner
sudo reboot
```

The Pi 5 boots quickly enough that this is a reasonable prototype baseline, and it avoids Plymouth/display handoff flicker while the app launch path is still evolving.

Popbuster also includes an experimental custom Plymouth theme. It plays a fixed sequence, a short deterministic static run, then a CRT shutoff tail before holding black. That makes the variable display handoff read as the TV being off, until Popbuster begins its own static/jingle turn-on.

Bundled splash sequences:

- `ken_tv_unboxing`
- `antenna_fixing`

The default install uses `ken_tv_unboxing` in animated mode:

```bash
cd /home/johnp/popbuster
scripts/install-pi-plymouth
sudo reboot
```

To install a still-frame fallback instead:

```bash
POPBUSTER_SPLASH_MODE=static scripts/install-pi-plymouth
sudo reboot
```

The animated flow uses three timing groups: active sequence frames, static frames, and the final shutoff frames. Higher values hold that group longer:

```bash
POPBUSTER_SPLASH_ACTIVE_TICKS=20 \
POPBUSTER_SPLASH_STATIC_TICKS=3 \
POPBUSTER_SPLASH_SHUTOFF_TICKS=4 \
scripts/install-pi-plymouth
sudo reboot
```

The seven 800x480 PNGs in `support/plymouth/popbuster/images/tv_shutoff/` are extracted from a local CRT-shutoff source video. Regenerate them after replacing that source:

```bash
scripts/extract-plymouth-shutoff-frames /path/to/tv-shutoff.mp4
```

To install the antenna sequence instead:

```bash
POPBUSTER_SPLASH_SEQUENCE=antenna_fixing scripts/install-pi-plymouth
sudo reboot
```

The installer copies the selected sequence into `/usr/share/plymouth/themes/popbuster`, generates the Plymouth script for the selected mode, sets it as the default Plymouth theme, and rebuilds the boot image with `plymouth-set-default-theme -R popbuster`. Plymouth starts after the earliest firmware/kernel phase, so a tiny amount of Raspberry Pi boot output may still appear before the custom splash.

If the custom splash misbehaves, restore the stock spinner:

```bash
scripts/restore-pi-plymouth-spinner
sudo reboot
```

If Linux console text or the terminal cursor appears between Plymouth and Popbuster, install the console-hide boot options:

```bash
scripts/install-pi-console-hide
sudo reboot
```

To restore the previous command line:

```bash
scripts/restore-pi-console-hide
sudo reboot
```

## Memory Assist And Local Network

Future metadata entry should be built as a local-only "Memory Assist" flow rather than a full editor on the 5-button appliance UI. The TV should show a sympathetic Popbuster-styled instruction screen for the current clip, then a phone or laptop on the same Wi-Fi should do the real typing.

The QR code on that screen should open the local Popbuster page, not configure Wi-Fi:

```text
http://popbuster.local:8765
```

The screen should also show the current IP address as a fallback, because `.local` discovery can be inconsistent on some networks:

```text
http://192.168.x.x:8765
```

This assumes the Pi is already connected to the same Wi-Fi network as the phone or laptop. V1 gift units can be preconfigured; a future Setup Tape can handle Wi-Fi provisioning or a temporary `Popbuster Setup` access point if needed. QR codes are useful for opening Popbuster pages, but they do not teach the Pi Wi-Fi credentials unless the Pi has a separate way to receive them.

## Media Library

Popbuster's media library lives in YAML files under `assets/library/`. These files are the source of truth for future tapes, menus, and filter-based playback.

```text
assets/library/videos.yml
assets/library/tapes.yml
assets/library/people.yml
assets/library/locations.yml
assets/library/occasions.yml
assets/library/pets.yml
```

`videos.yml` contains the actual clips. Add one record per edited clip:

```yaml
videos:
  - id: christmas_1995_lake_oswego_papa_betty_buddy
    tape_id: rinaldi_popenuck_1996
    title: Christmas 1995 at Lake Oswego
    media_type: home_video
    collection: Family Movies
    recapture: false
    date: 1995-12-25
    year: 1995
    people: [papa, betty]
    pets: [buddy]
    locations: [lake_oswego_house]
    occasions: [christmas]
    tags: [vhs, digitized]
    duration: 00:00:03
    file: videos/home_videos/rinaldi_popenuck_1996/christmas_1995_lake_oswego_papa_betty_buddy.mp4
```

Use stable lowercase ids with underscores for people, pets, locations, occasions, and tags. The lookup files provide display names for menus:

```yaml
people:
  papa: Papa
```

Use `unknown` when you cannot identify a value and `miscellaneous` when the value is known but not specific enough to deserve its own category yet. Locations and occasions both include those defaults.

`date` and `year` are optional. Add them when the recording or surrounding context makes them trustworthy; omit them when the clip is undated. Undated clips still play and appear in people/place/occasion filters, but they do not appear in the Year filter.

`tape_id` is optional and links a clip back to a source tape in `tapes.yml`. `recapture` is optional and defaults to `false`; set it to `true` when the clip is usable but should be tried again because of tracking, sync drift, audio, or other capture problems.

`tapes.yml` can define physical VHS source tapes or future curated playback tapes. A tape without `filters` is a physical/source tape: it preserves the real tape label and derives its clips from `videos.yml` records with a matching `tape_id`:

```yaml
tapes:
  - id: rinaldi_popenuck_1996
    title: Rinaldi Popenuck 1996
    rfid_uids: []
    tape_name: |-
      RINALDI POPENUCK
      1996 -
```

Curated tapes use filters over `videos.yml`:

```yaml
tapes:
  - id: christmas
    title: Christmas Tape
    rfid_uids:
      - 88:04:79:E9
      - 04:AB:CD:EF
    filters:
      media_type: [home_video]
      occasions: [christmas]
```

A personalized present tape is simply a curated tape that filters on its
recipient. It is still a real, RFID-tagged physical VHS object, but it plays a
collection rather than one original recording:

```yaml
tapes:
  - id: caroline_collection
    title: Caroline's Home Movies
    rfid_uids:
      - 88:04:79:E9
    filters:
      people: [caroline]
```

The videos retain their original `tape_id`; Popbuster gathers every locally
available clip tagged `caroline` into the collection queue. Add an
`assets/images/caroline_collection.jpg` label image if the collection should
have its own tape-label artwork in the home menu.

`rfid_uids` connects unmodified physical tags to a tape. Read each one with `sudo scripts/probe-rc522`, then add it to that tape's UID list. This lets every sister's physical copy of the same tape use its own immutable UID. Popbuster never writes to or reads tag memory.

`rfid_payload` was used only by an early test-fob experiment. It is no longer
supported; remove any old `rfid_payload` entry when editing that tape record.

After editing the library, validate it from the project root:

```bash
scripts/validate-library
```

Validation fails on duplicate IDs, missing video files, bad people/location/occasion/pet references, unknown tape filter fields, and tape filters that resolve to zero available videos.

## Video

For current development, the simulated DSI and HDMI windows mirror the same feed. At application startup, Popbuster plays `assets/videos/app_start.mp4` before the text boot/loading sequence when the opening jingle setting is on. If that file is missing or the setting is off, the app skips directly to the text boot sequence. After the text boot sequence, Popbuster opens the home menu.

For UI iteration, skip the appliance startup sequence and open the home menu immediately:

```bash
python -m popbuster --skip-startup --open-menu
```

The same behavior can be enabled with `POPBUSTER_SKIP_STARTUP=1` and `POPBUSTER_OPEN_MENU=1`, which is useful for temporary Pi run scripts without changing persisted appliance settings.

Source-tape labels can use image art from `assets/images/<tape_id>.jpg`. When no photographed spine exists, Popbuster uses `assets/images/default.png` and renders the tape's `tape_name` into its blank label area (two lines maximum). The app uses `SansPopenuck-Regular.otf` for this generated handwriting and sizes each label to fill that area without overflow.

Pi playback is most reliable with 800x480 H.264 MP4 files. The app decodes videos with QtMultimedia, then renders decoded frames into normal Qt image widgets instead of using `QVideoWidget`; this has been more reliable on the Pi DSI/Wayland path. Normalize generated or captured clips before adding them:

```bash
scripts/transcode-video input.mov assets/videos/home_videos/example_clip.mp4
```

To cut a Popbuster-ready clip from a full VHS capture, provide the input capture, start time, stop time, and output path:

```bash
scripts/cut-clip captures/vhs_01_full.mkv 00:12:15 00:14:45 assets/videos/home_videos/1995/christmas/papa_betty_buddy.mp4
```

The script creates the output folder, trims the selected segment between those bounds, and normalizes the result to Popbuster's 800x480 H.264/AAC playback format. Keep the full tape capture untouched as the archive master.

For a full tape, make a CSV in Numbers and export it as CSV. Required columns are `id`, `title`, `start`, and `stop`; optional columns are `date`, `year`, `people`, `pets`, `locations`, `occasions`, `recapture`, `tape_id`, and `skip`. Use `|` between multiple people, pets, locations, or occasions:

```csv
id,title,start,stop,date,people,locations,occasions
april_21_1991,"April 21, 1991, Albany",01:57:01,01:58:29,1991-04-21,john|dad,albany,miscellaneous
```

The batch importer accepts the library key or its displayed label for
`people`, `pets`, `locations`, and `occasions`, without caring about case. For
example, `John|Gillian|Grandpa Walter` is normalized to `john|gillian|walter`.
This makes spreadsheet auto-capitalization harmless. Values that are not yet
in the corresponding library YAML file cause the batch to list every missing
value, grouped by the YAML file that needs updating, before it creates clips or
edits the library.

Then cut and catalog the batch:

```bash
scripts/cut-clip-batch popenucks_december_1991_summer_1993
```

The batch script defaults to the iMovie-ready MP4 when present, then falls
back to the original MKV. Its expected per-tape SSD layout is:

```text
/Volumes/2TB Ex SSD/<tape_id>/<tape_id>.mkv
/Volumes/2TB Ex SSD/<tape_id>/<tape_id>.mp4
/Volumes/2TB Ex SSD/<tape_id>/<tape_id>.csv
```

It writes each clip to `assets/videos/home_videos/<tape_id>/<id>.mp4`, computes duration from the start/stop times, appends records to `assets/library/videos.yml`, and runs `scripts/validate-library`. Use `--dry-run` to preview the cut commands and YAML without writing files.

If a batch is interrupted, resume it without re-encoding completed files or
duplicating clip records that already made it into `videos.yml`:

```bash
scripts/cut-clip-batch <tape_id> --resume
```

`--resume` is intentionally explicit: without it, an existing output or clip
record remains an error so a normal batch cannot silently reuse an old or
mismatched clip.

If the files do not use the tape id as their name, pass them explicitly:

```bash
scripts/cut-clip-batch popenucks_december_1991_summer_1993 --input "/Volumes/2TB Ex SSD/raw/capture.mkv" --csv "/Volumes/2TB Ex SSD/raw/clips.csv"
```

### Prepare iMovie Review Copies

The raw tape captures on the external SSD are Matroska (`.mkv`) files. iMovie
does not import that container even when the video and audio streams are
otherwise compatible. Prepare lossless iMovie review copies before making the
clip CSV:

```bash
scripts/prepare-imovie-copies --dry-run
scripts/prepare-imovie-copies
```

For each top-level `.mkv` without a matching folder, the script creates a
same-named folder and remuxes the recording to `<folder>/<name>.mp4`. It never
alters or moves the original top-level `.mkv`. Existing folders are skipped, so
it is safe to rerun while you work through the library.

Suggested clip paths:

```text
assets/videos/home_videos/<tape_id>/<clip_id>.mp4
```

For example:

```text
assets/videos/home_videos/rinaldi_popenuck_1996/july_4_1996.mp4
assets/videos/home_videos/popenucks_december_1991_summer_1993/april_21_1991.mp4
```

## Commercials

Future AI-generated Barbie-style commercials should be treated as local video assets, separate from tapes and bumpers. This slice reserves `assets/commercials/` for that content and persists a config flag:

```json
{
  "commercials_enabled": true,
  "opening_jingle_enabled": true
}
```

The current prototype does not insert commercials into playback yet. The setting is exposed now so the later playback planner can skip commercial reels when the flag is off.

## Font

The prototype registers `assets/fonts/Modeseven-L3n5.ttf` at startup and uses it at regular weight for the appliance UI. If the font file is missing or cannot be loaded, Qt falls back to the platform monospace font.

## Controls

Popbuster is designed around five physical controls: `Up`, `Down`, `Left`, `Right`, and a center `Primary` button.

| Physical control | Appliance behavior |
| --- | --- |
| `Up` / `Down` | Move through menus; adjust playback volume in 5% steps while playing; move pause-menu selection while paused |
| `Left` | Move from the home result column back to filters, close menus, tap to restart/previous clip, or hold to scrub backward during playback or pause |
| `Right` | Move from home filters to the result column, tap to skip to the next clip, or hold to scrub forward during playback or pause |
| `Primary` | Activate the selected menu row; pause during playback; activate pause-menu actions while paused |
| Hold `Primary` | Eject the current tape/queue |

### Front-panel buttons

The final front panel can use six normally-open momentary switches. Wire one
terminal of every switch to a shared Pi ground bus and the other terminal to
the assigned GPIO. Popbuster enables each input's internal pull-up, so no
external button resistors are required.

| Button | GPIO | Physical pin |
| --- | --- | ---: |
| Up | GPIO5 | 29 |
| Down | GPIO6 | 31 |
| Left | GPIO12 | 32 |
| Right | GPIO13 | 33 |
| Select | GPIO16 | 36 |
| Menu | GPIO26 | 37 |

`Select` behaves as `Primary`: hold it for 1.2 seconds to eject. From Home,
`Menu` opens Settings; press it again there to return Home. During playback it
opens the pause controls, resumes playback from normal pause controls, returns
from Chapters to pause controls, and closes Wi-Fi setup. The adapter uses the
standard Linux GPIO character-device interface
through `gpiod`; install the Pi-only dependency after deploying:

```sh
scripts/install-pi-buttons
```

Settings includes `Power off`. Select it before unplugging the TV, then wait
until the display/backlight is dark. Plugging the TV back in starts it again.
On each Pi, grant the kiosk account its narrowly scoped clean-power and restart
permission once after deploying:

```sh
scripts/install-pi-poweroff
```

For desktop development, focus either Popbuster window and use:

| Key | Action |
| --- | --- |
| `I` or `1` | Insert the first available tape |
| `H` | Show the HDMI restart prompt for screenshots/testing |
| `M`, `Space`, or `Return` | Primary button |
| `Up` / `Down` | Move menu selection; adjust playback volume while playing; move pause-menu selection while paused |
| `Right` | Move to the home result column; tap next clip or hold to scrub forward with a time indicator during playback; in settings, change selected setting immediately |
| `Left` | Move back to home filters or close menus; tap restart/previous clip or hold to scrub backward with a time indicator during playback; in settings, change selected setting immediately |
| `E`, `Backspace`, or `Escape` | Primary-button hold / eject |
| `Q` | Quit |

The home menu starts with semi-expanded filter categories in this order: People, Places, Occasions, Years, Pets. A semi-expanded category shows six values plus `More`; selecting `More` fully expands that category, and selecting the category header collapses or restores it. People and Pets are multi-select; Places, Occasions, and Years are single-select. Multi-select filters are intersections, so selecting John and Gillian shows videos containing both John and Gillian. The right column always starts with `Play all clips` when clips match the current filter state, then lists source tapes with at least one matching clip. Selecting `Play all clips` plays every matching clip; selecting a tape plays only matching clips from that tape. When filters match nothing, the right column shows `Clear filters`.

On the pause screen, `Chapters` browses the current playback queue. In that chapter browser, `Left` goes back, `Right` opens chapter metadata, `Primary` jumps to the highlighted clip, and held arrows intentionally do nothing because the video preview is not visible there.

Videos can include an optional integer `order` field in `assets/library/videos.yml`. Playback uses that value first, then falls back to the YAML file order for clips without an explicit order.

### Future IR Mapping

The five-button remote maps to the same `InputAction` values that the keyboard uses today. The current bundled NEC remote uses the directional pad and Enter, with Enter held for 1.2 seconds to eject.

The Pi receiver uses GPIO17 (physical pin 11):

```text
receiver Sig -> GPIO17
receiver V+  -> 3.3V (physical pin 1)
receiver GND -> GND (physical pin 6)
```

Enable the receiver once in `/boot/firmware/config.txt`, then reboot:

```text
dtoverlay=gpio-ir,gpio_pin=17
```

After deploying Popbuster, install the persistent kernel keymap:

```sh
scripts/install-pi-ir-remote
```

This locates the `gpio_ir_recv` device at boot, enables NEC decoding, and maps the learned scancodes in [popbuster-nec.keymap](support/ir/popbuster-nec.keymap). [remote-mapping.example.yml](support/ir/remote-mapping.example.yml) remains the starting point for a different remote.

### RC522 RFID Probe

The RC522 reader uses SPI0. For a read-only bench test, wire `SDA/SS`, `SCK`, `MOSI`, `MISO`, and `RST` to GPIO8, GPIO11, GPIO10, GPIO9, and GPIO25 respectively. Use 3.3V power and leave `IRQ` disconnected.

Enable SPI, reboot, install the system SPI package, then run the probe with a card or fob presented to the reader:

```sh
sudo raspi-config nonint do_spi 0
sudo reboot

sudo apt install python3-spidev
cd ~/popbuster
sudo scripts/probe-rc522
```

The probe reports the RC522 version register, UID, and tag type. It assumes `/dev/spidev0.0` and reset GPIO25. Override either with `--bus`, `--device`, or `--reset-pin` when experimenting with different wiring.

For a distance or placement test, keep the reader running with timestamped output:

```bash
sudo scripts/probe-rc522 --watch
```

It reports each successful scan every 0.25 seconds while a tag is in range. Use `--interval 0.5` for fewer repeated readings, and press `Ctrl+C` to stop.

After deploying the application, install the small boot service that holds RC522 `RST` (GPIO25) high before the kiosk session starts:

```sh
cd ~/popbuster
scripts/install-pi-rc522
sudo reboot
```

The application detects `/dev/spidev0.0` automatically. macOS development remains unchanged when no reader is present. A presented tag is only acted on once; remove it before presenting it again. Popbuster identifies a tape solely by its immutable UID, so the small tape stickers need no writes or separate NFC adapter.

### MAX98357A Internal Audio

The internal mono amplifier uses the Pi's I2S pins: `BCLK` on GPIO18 (physical pin 12), `LRC` on GPIO19 (pin 35), and `DIN` on GPIO21 (pin 40). Wire `VIN` to 5V and `GND` to Pi ground. With the amplifier's `SD_MODE` pin left unconnected, add this to `/boot/firmware/config.txt` and reboot:

```ini
dtoverlay=max98357a,no-sdmode
```

Raspberry Pi OS exposes it as the `MAX98357A` ALSA card. Confirm the card with `aplay -l`, then test it directly with `speaker-test -D hw:2,0 -c 2 -t wav` (the card number may differ on a different Pi). PipeWire should select its `Built-in Audio Stereo` sink as the default. Check with `wpctl status` and set its system volume with:

```sh
wpctl set-volume @DEFAULT_AUDIO_SINK@ 1.0
```

Popbuster begins at full application volume, remembers remote volume changes in 5% steps, and sets its selected PipeWire sink to a full system level when starting or changing outputs. A 4 Ohm, 3W passive full-range speaker is the recommended match for the 5V MAX98357A configuration.

## Implementation Plan

1. Create a plain Python package with minimal dependencies.
2. Define hardware-facing protocols before writing adapters.
3. Implement a small appliance controller with states: boot, idle, bumper, playing, paused.
4. Implement a Qt desktop adapter with two windows.
5. Load the YAML media library and resolve local video paths.
6. Save resume positions in `~/.popbuster/resume_positions.json`.
7. Document setup, controls, and future hardware replacement points.

Future milestones can add GPIO status LED/microswitch adapters, systemd unit files, Pi display routing, package download/cache logic, and Google Drive-backed delivery checks when the appliance has Wi-Fi available.

## Living Todo

This is the shared working list for Popbuster. Keep it practical and revise it whenever the project vision changes.

### Near-Term Playability

- [x] Test the current Pi build with real synced home-video clips.
- [ ] Tune the menu flow after using it on the 4.3-inch display.
- [x] Replace the older `Tapes`, `Video filters`, `Settings` menu with the new home/filter/result layout.
- [x] Add clearer now-playing status: clip title, tape/filter title, and position in queue.
- [x] Add on-screen pause state or a subtle paused indicator.
- [x] Use `Left` tap for restart/previous, with hold for backward scrubbing.
- [x] Open the home menu after startup; use `Play all clips` as the broad playback action.

### Screen Design Inventory

- [x] Design Boot / Startup.
- [x] Design Home / Main Menu.
- [ ] Design Tape Browser.
- [ ] Design Filter Browser.
- [ ] Design Playback.
- [x] Design first-pass Pause / Scrub Overlay from `docs/design/pause-menu-north-star.png`.
- [ ] Design Memory Assist TV Screen.
- [ ] Design Memory Assist Web UI.
- [ ] Design Settings.
- [ ] Add a Settings QR code that opens the family Google Drive library on a phone.
- [ ] Design End Of Queue.
- [ ] Design Error / Support.

### Tape And Filter UX

- [ ] Finalize what physical RFID tapes represent: source VHS tapes, curated filter tapes, special mode tapes, or a mix.
- [ ] Add curated tape definitions for useful gift-ready collections.
- [ ] Add an expand affordance to the right of the selected tape/filter that reveals all available tape metadata.
- [x] Add a UI path for selecting multiple filters before playback.
- [ ] Add an advanced pause/menu flow for sister-entered metadata: tag missing people, places, occasions, pets, or notes on the current clip.
- [ ] Add a local-only Memory Assist server for metadata submissions from a phone/laptop on the same Wi-Fi, opened by QR code from the TV.
- [ ] Add better empty states for tapes or filters with no available local videos.
- [ ] Decide how recapture-needed clips should appear in the app, if at all.

### Playback Planning

- [ ] Add optional commercial insertion between clips when `commercials_enabled` is on.
- [ ] Decide where commercials live in metadata and whether they can be filtered or tape-specific.
- [x] Add support for a PHV bumper before a tape/filter queue without replaying it between every clip.
- [x] Use per-clip resume positions.
- [ ] Add a clean end-of-queue treatment after playback returns to the home menu.

### Capture And Catalog Workflow

- [ ] Keep clipping and cataloging VHS captures into `assets/library/videos.yml`.
- [ ] Add a helper to create `/Volumes/2TB Ex SSD/<tape_id>/` with starter CSV/tape metadata.
- [x] Establish `unknown` and `miscellaneous` metadata conventions for places and occasions.
- [ ] Add enough curated metadata to make People, Places, Occasion, Year, and Pets filters feel worthwhile.
- [ ] Decide whether real home-video files remain ignored in Git long term or move to a separate package/storage workflow.

### Raspberry Pi Appliance Setup

- [ ] Set a DHCP reservation for the prototype Pi or otherwise make it easier to find on the network.
- [ ] Add SSH/deploy troubleshooting notes for stale `.local` names and changing IP addresses.
- [x] Add a fast preflight to `scripts/deploy-pi` so SSH failures time out quickly with a helpful message.
- [ ] Add automatic delivery-service checks after a successful Wi-Fi connection and when a locally unavailable tape is scanned.
- [x] Design the V1 Wi-Fi story for gift units: a local `Popbuster Setup` access point and phone-first setup page.
- [x] Add a `scripts/pi-doctor` command to report kiosk, Python, hardware services, update setup, and Popbuster library status.
- [ ] Keep Plymouth on the stable spinner unless a custom splash becomes reliable.
- [ ] Revisit app-owned startup polish: static frame/loop, app-start video, then boot messages.
- [ ] Fix the minor Boot / Startup handoff bug.

### Hardware Integration

- [x] Use an RC522 reader behind the hardware-neutral tape adapter interface.
- [x] Support UID-only RFID tape matching for tiny NFC/RFID stickers that should not be written.
- [x] Map the current five-button remote actions to controller commands.
- [ ] Add GPIO button support behind the existing input interface.
- [ ] Add microswitch support for tape fully-inserted detection.
- [ ] Add status LED behavior for booting, idle, loading, playing, error, and update states.
- [x] Use a MAX98357A I2S amp with a PipeWire-selected internal speaker sink.

### Update And Package Delivery

- [x] Choose Google Drive as the canonical remote library and human-shareable archive.
- [x] Decide that units use individual revocable delivery-service tokens rather than broad Google Drive credentials.
- [ ] Define the delivery-service manifest, device registration, and acknowledgement format.
- [x] Define a local checksum-verified package format for catalog and future video drops.
- [x] Add the controller flow for locally unavailable tape UIDs: connect Wi-Fi, refresh, then retry the RFID lookup.
- [ ] Implement the Drive-backed delivery adapter for that controller flow.
- [ ] Add a friendly support/error screen for missing videos or failed downloads.
- [ ] Record successful device download acknowledgements through the delivery service.

### Gift-Unit Prep

- [ ] Document the fresh-flash setup process for each sister's unit.
- [ ] Decide per-unit hostnames, usernames, Wi-Fi setup, and credentials handling.
- [ ] Create a repeatable final SD-card preparation checklist.
- [ ] Decide which tapes ship with V1 and which are future gifts/updates.
- [ ] Add a final acceptance checklist: boot, menu, tape playback, filters, audio, shutdown/recovery.
