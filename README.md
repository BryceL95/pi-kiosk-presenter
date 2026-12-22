# pi-kiosk-presenter
A Python script to load a URL in a Chrome browser to act as a presenter screen.

launcher.py auto-runs when the Pi starts. The git repository will be checked for updates. If there are updates, they will be installed. All requirements will be installed. Once installed, presenter.py will run.

## Creating an account
Your Kiosk settings are configured through your browser. Navigate to [rrdev.brycelongacre.com](https://rrdev.brycelongacre.com/login-page) and register an account. It is recommended to use your Race Result customer ID when creating your rrdev customer account. You will need this ID during the software setup.

## Hardware
Recommended hardware: Raspberry Pi 4 or Pi 5.

It is recommended to add the DS3231 Real Time Clock module so the Pi can keep accurate time. This connects directly to the Pi using pins 1, 3, 5, 7, and 9.
[Amazon Link - DS3231](https://www.amazon.com/dp/B08X4H3NBR?ref=ppx_yo2ov_dt_b_fed_asin_title&th=1)

![Image of DS3231](/assets/images/DS3231.jpg)

Optional, a button can be added between GPIO 17 (pin 11 on the Pi) and Ground. This button will reload the browser when pressed.

This [Raspberry Pi 4 Case](https://www.amazon.com/dp/B07Y7W3GFH?ref_=ppx_hzsearch_conn_dt_b_fed_asin_title_2) can be used with the [Kiosk Pi Case.STL](</assets/3D_Files/STL/Kiosk Pi Case.STL>) to add a button to Pi4 easily.

![Pi4 Case Top](/assets/images/CaseTop.png)

## Software Setup
It is recommended to start with the Raspberry Pi OS (32-bit, important!) which you can install on your SD card using the [Pi Imager](https://www.raspberrypi.com/software/) software. This makes it easy to configure your login, WiFi credentials, and setup SSH. Once installed, you can SSH into your Pi to continue the setup.

Clone the repository with its submodule. Make sure to clone the stable branch and not the main one.
```
git clone --recurse-submodules -b stable https://github.com/BryceL95/pi-kiosk-presenter.git
```

Run the following command to install all necessary packages, enable i2C, configure real-time clock, create the virtual environment, and configure auto boot service. The install asks for a legacy Customer ID: press Enter to skip it. It is only needed while the server still accepts the old, pre-pairing URLs.
```
bash pi-kiosk-presenter/install.sh
```

## Updates and branches
Each time the kiosk service starts (at boot or after `sudo systemctl restart kiosk`), `launcher.py` updates the Pi to the latest commit of the branch it is on, then installs the requirements and starts the presenter:

- **stable** is the production branch. A Pi on stable only ever pulls stable.
- **main** is for testing. A Pi on main only ever pulls main.

If the network isn't up yet, the launcher retries for about a minute and then starts with the version already on disk. The Pi follows its branch exactly: local commits or edits to tracked files are replaced by the remote version. `customerID.txt` is kept.

To switch a Pi between branches, SSH in and run:
```
git -C ~/pi-kiosk-presenter fetch origin
git -C ~/pi-kiosk-presenter checkout main      # or: checkout stable
sudo systemctl restart kiosk
```

## Pairing the device to your account
After the reboot, a device that is not yet paired shows an 8-character pairing code (for example `7K4Q-9MXT`) full screen on every connected display, with a countdown.

1. Log in at [rrdev.brycelongacre.com](https://rrdev.brycelongacre.com/), open **Kiosk** and click **Add device**.
2. Type the code, check that the device ID, type and firmware match, and click **Pair**.
3. Within a few seconds the screen shows "Paired to" and your account name, then loads the presentation.

A new code is shown automatically when the old one expires (10 minutes). The code is also printed to the service log (`journalctl -u kiosk -f`). Over SSH, `rrkiosk pair` shows a code in the terminal, and `rrkiosk status` shows whether the device is paired.

The device stores its access token in `/etc/rrkiosk/token` (readable by the kiosk user only). If that folder can't be created, it uses `token` in the project folder. To move a device to another account, click **Disconnect** in the dashboard: at its next heartbeat the device goes back to showing a pairing code.

Devices that were set up with a Customer ID keep presenting on the old URLs until they are paired. Meanwhile they show the pairing code as a small banner in the bottom-right corner of the presentation.

## How to configure kiosk settings
Navigate to [rrdev.brycelongacre.com](https://rrdev.brycelongacre.com/) and log in. Once logged in, select Kiosk form the list of tools. Here you will see a list of all Kiosk devices that have connected to your account. Selecting Settings will open a window where you can change settings for the device. Below is a list of settings and what they do.

| Setting Name      | Description                                                                  |
|-------------------|------------------------------------------------------------------------------|
| Event Name        | Name of the event. Just used as a reference. Not used for anything on the Pi |
| Resolution        | The resolution of screen 1                                                   |
| Presenter URL     | The URL to load on screen 1 of the Pi                                        |
| Screen Rotation   | The rotation of screen 1                                                     |
| Resolution 2      | The resolution of screen 2. `Not Connected` (the default) turns screen 2 off: no second browser and no missing-display warning |
| Presenter URL 2   | The URL to load on screen 2 of the Pi                                        |
| Screen Rotation 2 | The rotation of screen 2                                                     |
| Display Mode      | `Extend` (the default): each screen shows its own URL. `Duplicate`: screen 2 mirrors screen 1 |

![Kiosk Settings](/assets/images/KioskSettings.png)

Note: the Pi checks for new settings every 60 seconds, so a change takes up to a minute to appear. It keeps a local copy of its settings (`settings_cache.json`) and runs on that copy when the server can't be reached.

## Logs
The presenter logs through rrkiosk-client in log format v2: one JSON record per line, with the level (`INFO`, `WARN`, `ERROR`), a category, a code and a `data` object. Records are written to `logs/INFO.txt`, `logs/WARN.txt` and `logs/ERROR.txt`, and sent to the server once the device is paired. Records that couldn't be sent wait in `logs/queue.txt`, which keeps up to 50,000 lines. The format and the code list are in [rrkiosk-client](https://github.com/BryceL95/rrkiosk-client) (`codes.json`, `docs/logging-v2-design.md`).

The device checks its screens and display configuration every 10 seconds, but writes a status record only when something changes. A problem is logged once when it starts, not again while it lasts, and once more when it clears (`STATUS_CLEARED`, or `STATUS_OK` when no problems remain).

Written by the presenter:

| Code | Level | When | `data` |
|---|---|---|---|
| `PAGE_LOADED` | INFO | A presenter URL loaded on a screen | `screen`, `url` |
| `PAGE_FAILED` | WARN | A presenter URL failed to load | `screen`, `url`, `error` |
| `DISPLAY_MISSING` | WARN | Fewer screens connected than the settings expect (two, unless Resolution 2 is `Not Connected`) | `expected`, `connected` |
| `DISPLAY_CONFIG_FAILED` | ERROR | xrandr failed, or DisplayMode is invalid | `error`, plus `reason` or `value` |
| `BROWSER_FAILED` | ERROR | The browser for screen 2 could not be opened | `screen`, `error` |
| `STATUS_OK` | INFO | No problems: at the first check after start-up, and whenever every problem has cleared | `cleared` |
| `STATUS_CLEARED` | INFO | One problem cleared while others remain | `code`, `duration_s` |
| `SETTINGS_CHANGED` | INFO | New settings from the old `/kioskstatus/` URL (unpaired devices only) | `source`, `changed`, `values` |

Written by rrkiosk-client itself:

| Code | When |
|---|---|
| `BOOT` | At start-up, always record 1. Hardware, OS, IP, MAC, paired state, `boot_reason`, the repo's git `branch`, `commit` and `dirty` (local edits on the Pi), and the presenter's connected screens under `data.device` |
| `UPDATE_APPLIED` / `UPDATE_FAILED` | After a boot where the launcher pulled a new version (with the `branch` it is on), or the update failed or was rolled back |
| `SHUTDOWN` | The service stopped |
| `SETTINGS_CHANGED` | The heartbeat brought new settings: the changed keys, and values of keys that aren't secret |
| `PAIRED` | The device was paired, on screen or with `rrkiosk pair` |
| `TOKEN_REVOKED` | The token was rejected (disconnected in the dashboard, or belongs to another device) |
| `SERVER_UNREACHABLE` / `SERVER_RESTORED` | Heartbeats failed for 5 minutes, and when they work again |

API keys and other secret settings are never written to a log record.

## Shared kiosk client (rrkiosk/)
The REST API code shared by all kiosk types (pairing, heartbeat, settings, logs, passings and the `rrkiosk` command) lives in [rrkiosk-client](https://github.com/BryceL95/rrkiosk-client). This repo includes it as a git submodule at `rrkiosk/`, pinned to a release tag.

- On boot, `launcher.py` fetches the pinned version with `git submodule update --init`. If it can't be fetched, the launcher rolls back to the previous commit and keeps running.
- To move to a new shared release: `bash rrkiosk/scripts/bump.sh v1.4.0`, then release the presenter.
- Only release when `rrkiosk/` is on a published release tag with no local changes, so every Pi can fetch the pinned version.
- Don't edit files under `rrkiosk/` here. Change them in rrkiosk-client and release a new tag.
