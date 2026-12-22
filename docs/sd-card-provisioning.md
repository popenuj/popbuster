# PopBuster SD Card Provisioning

This is the clean-card process for a Raspberry Pi 5 PopBuster gift unit. It
provisions the appliance, hardware services, and private GitHub update key.

Use a unique hostname for every unit, such as `popbuster-caroline`. Do not
clone a finished card: that duplicates its SSH identity and GitHub deploy key.

## 1. Flash The Card

In Raspberry Pi Imager:

1. Choose **Raspberry Pi 5** and **Raspberry Pi OS with desktop (64-bit)**.
2. Before writing, set:
   - A unique `popbuster-<name>` hostname.
   - Username `johnp` and a known temporary service password.
   - SSH with password authentication.
   - Home Wi-Fi temporarily for setup and update testing.
   - The recipient's timezone.
3. Write, verify, eject, and label the card.

The Imager app version does not need to match earlier units. Use the same
current Raspberry Pi OS choice and OS upgrade on every card in this run.

## 2. Update Raspberry Pi OS

Boot the Pi, wait for it to join the temporary network, then connect from the
Mac:

```bash
ssh johnp@popbuster-caroline.local
```

If `.local` discovery is unreliable, use the Pi's IP address instead. On the
Pi, run:

```bash
sudo apt update
sudo apt full-upgrade -y
sudo apt install -y git python3-venv labwc x11-apps wlr-randr pulseaudio-utils ir-keytable python3-spidev plymouth plymouth-themes
sudo raspi-config nonint do_spi 0
```

## 3. Configure Hardware Overlays

Edit the boot configuration:

```bash
sudo nano /boot/firmware/config.txt
```

Keep existing settings unless changed here. Ensure there is one global
`dtoverlay=vc4-kms-v3d` and `max_framebuffers=2`, plus these PopBuster lines:

```ini
dtparam=spi=on
display_auto_detect=0

dtoverlay=vc4-kms-v3d
max_framebuffers=2

[cm5]
dtoverlay=dwc2,dr_mode=host

[pi5]
dtoverlay=nospi10
dtoverlay=vc4-kms-dsi-waveshare-800x480,dsi0,disable_touch
dtoverlay=gpio-ir,gpio_pin=17
dtoverlay=max98357a,no-sdmode

[all]
```

Do not duplicate overlay lines. The stock `[cm4]` section may remain unchanged.
Then reboot:

```bash
sudo reboot
```

## 4. Wire The Pi Header

The following table is the current hardware source of truth. The visual
reference below is useful for orienting the 40-pin header; its button table is
not used because it predates the Menu move to GPIO26.

![PopBuster Pi peripheral and header reference](hardware/popbuster-pi-wiring-reference.png)

### Front Buttons

Each button connects its signal leg to the listed GPIO and its other leg to the
shared button ground bus. The software enables the Pi's internal pull-ups; do
not connect the button signals to 3.3V or 5V.

| Button | BCM GPIO | Physical pin |
| --- | --- | --- |
| Up | GPIO5 | 29 |
| Down | GPIO6 | 31 |
| Left | GPIO12 | 32 |
| Right | GPIO13 | 33 |
| Select | GPIO16 | 36 |
| Menu | GPIO26 | 37 |

Do not use GPIO20 / physical pin 38 for Menu. It is I2S data-in for the
MAX98357A audio path.

### IR Receiver

| Module pin | Pi connection |
| --- | --- |
| `S` / `SIG` | GPIO17, physical pin 11 |
| `+` / `VCC` | 3.3V, physical pin 1 |
| `-` / `GND` | Ground, physical pin 6 |

### RC522 RFID Reader

| Module pin | Pi connection |
| --- | --- |
| `SDA` / `SS` | GPIO8, physical pin 24 |
| `SCK` | GPIO11, physical pin 23 |
| `MOSI` | GPIO10, physical pin 19 |
| `MISO` | GPIO9, physical pin 21 |
| `RST` | GPIO25, physical pin 22 |
| `3.3V` | 3.3V, physical pin 17 |
| `GND` | Ground, physical pin 9 |
| `IRQ` | Leave unconnected |

### MAX98357A Amplifier And Speaker

| Module pin | Pi connection |
| --- | --- |
| `BCLK` | GPIO18, physical pin 12 |
| `LRC` | GPIO19, physical pin 35 |
| `DIN` | GPIO21, physical pin 40 |
| `VIN` | 5V, physical pin 2 |
| `GND` | Ground, physical pin 14 |
| `SD_MODE` | Leave unconnected |
| `GAIN` | Leave unconnected |

Connect the speaker's red wire to the amplifier `+` terminal and black wire to
the `-` terminal. No GAIN resistor is used in the shipping configuration.

Any physical Pi ground pin is electrically common, so the listed grounds are
convenient assignments rather than exclusive ones.

## 5. Deploy And Install PopBuster

From the Mac:

```bash
cd ~/Documents/Popbuster
PI_HOST=popbuster-caroline.local scripts/deploy-pi
```

Use the Pi's IP address in `PI_HOST` if its `.local` name is not resolving.

On the Pi:

```bash
cd ~/popbuster
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e .

scripts/install-pi-console-hide
scripts/install-pi-plymouth
scripts/install-pi-rc522
scripts/install-pi-ir-remote
scripts/install-pi-buttons
scripts/install-pi-poweroff
scripts/install-pi-kiosk
```

## 6. Configure GitHub Updates

```bash
cd ~/popbuster
scripts/install-pi-github-updater
```

The first run prints a unique public key. In the private GitHub repository,
open **Settings > Deploy keys > Add deploy key**. Name it for the unit, paste
the complete printed key including `ssh-ed25519` and its trailing comment, and
leave **Allow write access** unchecked.

Run the installer again:

```bash
scripts/install-pi-github-updater
```

This resets the Pi to the `release` branch and clears tracked changes from the
local deployment. It preserves local videos, saved settings, and viewing
progress.

## 7. Verify The Unit

```bash
sudo reboot
```

After it returns:

```bash
cd ~/popbuster
scripts/pi-doctor
git status --short
git log -1 --oneline
```

`pi-doctor` should show no failures and `git status --short` should be empty.
Test startup, audio, all six buttons, remote, RFID recognition, playback,
clean power-off, and HDMI when applicable.

To test a real GitHub update, push a later commit to `release`, reboot the Pi
while temporary home Wi-Fi is still saved, and confirm the latest Git log
matches that release. Avoid `scripts/deploy-pi` after this stage: it creates
tracked changes that intentionally cause automatic updates to skip. If needed
for debugging, reconcile afterward:

```bash
git fetch origin
git reset --hard origin/release
```

## 8. Recipient Wi-Fi And Final Shipping Step

Recipients choose **Settings > Wi-Fi setup** on the TV. Their phone joins the
displayed `PopBuster Setup XXXX` network with its one-time password, then opens
`10.42.0.1:8080` to choose their household Wi-Fi and enter its password.

The phone cannot receive a final result once the Pi leaves the temporary setup
network. A successful TV connection shows:

```text
WI-FI CONNECTED

RESTARTING TV TO CHECK FOR UPDATES.
```

The TV then checks the GitHub `release` branch during startup.

After all testing, remove temporary home Wi-Fi before shipping. List profiles
first and use the exact profile name; it may be `netplan-wlan0-TP-Link_C218`
rather than the SSID alone.

```bash
nmcli connection show
sudo nmcli connection delete "Exact profile name"
```

Run this as the final SSH command when connected by Wi-Fi: the session ends
immediately. The recipient can then use the TV's Wi-Fi Setup flow.
