#!/home/BryceL/kiosk-venv/bin/python3
import requests
import time
import json
import hashlib
import os
import subprocess
import socket
import threading
from selenium import webdriver
from selenium.common.exceptions import WebDriverException
from datetime import datetime, timezone

os.environ['GPIOZERO_PIN_FACTORY'] = 'lgpio'
os.environ["DISPLAY"] = ":0"

from gpiozero import Button

import rrkiosk
from rrkiosk import api, tokendir, status, sysinfo
from rrkiosk import log as rrlog
import cursor
import pairing_page

subprocess.run(["xset", "s", "off"])
subprocess.run(["xset", "-dpms"])
subprocess.run(["xset", "s", "noblank"])
cursor.hide()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE_DIR)

DEFAULT_URL = "https://rrdev.brycelongacre.com/kiosk/"
LEGACY_STATUS_URL = "https://rrdev.brycelongacre.com/kioskstatus/"
HEARTBEAT_INTERVAL = 60      # seconds, token mode
LEGACY_INTERVAL = 10         # seconds, old /kioskstatus/ polling
STATUS_CHECK_INTERVAL = 10   # seconds between display/status checks
PAIRED_SCREEN_SECONDS = 5

PRIMARY_DISPLAY = "HDMI-1"
SECONDARY_DISPLAY = "HDMI-2"
SCREEN2_OFF = "Not Connected"     # Resolution2 value that disables screen 2
SCREEN2_OFF_VALUES = ("not connected", "none", "off", "disabled")


# ---------------------------------------------------------------------------
# Device status
# ---------------------------------------------------------------------------
# Lasting problems (DISPLAY_MISSING, DISPLAY_CONFIG_FAILED, BROWSER_FAILED) go
# through rrkiosk.status: logged once when they start, and once as
# STATUS_CLEARED / STATUS_OK when they end.


# ---------------------------------------------------------------------------
# Device identity
# ---------------------------------------------------------------------------

def get_device_model():
    try:
        with open("/proc/device-tree/model", "r") as f:
            return f.read().strip().rstrip("\x00")
    except FileNotFoundError:
        return None

def generate_short_id(prefix="K"):
    serial = None
    with open("/proc/cpuinfo", "r") as f:
        for line in f:
            if line.startswith("Serial"):
                serial = line.strip().split(":")[1].strip()
                break

    if not serial:
        raise RuntimeError("Could not read Pi serial number")

    # Hash and shorten to 4 digits
    h = hashlib.sha1(serial.encode()).hexdigest()
    short_num = int(h, 16) % 10000
    return f"{prefix}-{short_num:04d}"

def get_or_create_device_id():
    if os.path.exists(DEVICE_ID_FILE):
        with open(DEVICE_ID_FILE, "r") as f:
            return f.read().strip()
    else:
        deviceID = generate_short_id()
        with open(DEVICE_ID_FILE, "w") as f:
            f.write(deviceID)
        return deviceID

def get_customer_id():
    """Legacy USER_ID. Only used until the device is paired."""
    if os.path.exists(CUSTOMER_ID_FILE):
        with open(CUSTOMER_ID_FILE, "r") as f:
            return f.read().strip()
    return "0"

def get_version():
    if os.path.exists("version.txt"):
        with open("version.txt", "r") as f:
            return f.read().strip()
    else:
        return "0.0.0"

def get_local_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return ""
    finally:
        s.close()

# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

SettingsParsed = {}
_last_printed = {}

def CheckSettings(setting, default):
    if SettingsParsed and setting in SettingsParsed and SettingsParsed[setting] != "":
        value = SettingsParsed[setting]
    else:
        value = default
    if _last_printed.get(setting) != value:
        print(f"{setting}: ", value)
        _last_printed[setting] = value
    return value


def screen2_enabled():
    """False when Resolution2 is "Not Connected" (the default)."""
    value = CheckSettings("Resolution2", SCREEN2_OFF)
    return str(value).strip().lower() not in SCREEN2_OFF_VALUES


def wanted_screen_count(connected):
    """Browser windows to run: 2 only if screen 2 is enabled and plugged in."""
    if screen2_enabled() and len(connected) >= 2:
        return 2
    return 1


def configure_displays(connected):
    """
    Reads display settings and applies resolution, rotation, and display
    mode for both screens in a single xrandr command.

    Screen 2 is switched off when Resolution2 is "Not Connected" or when
    nothing is plugged into it, so screen 1 is still configured.

    Keeps track of the last DisplayMode it applied. Returns True when the
    mode loaded from settings differs from the last one applied (e.g.
    Duplicate -> Extend), otherwise False.
    """
    resolution1 = CheckSettings("Resolution", "1920x1080")
    rotation1 = CheckSettings("ScreenRotation", "normal")
    rotation2 = CheckSettings("ScreenRotation2", "normal")
    display_mode = CheckSettings("DisplayMode", "Extend")

    if display_mode not in ("Extend", "Duplicate"):
        print(f"Invalid DisplayMode '{display_mode}'. Use 'Extend' or 'Duplicate'.")
        status.set("DISPLAY_CONFIG_FAILED",
                   msg=f"Invalid DisplayMode '{display_mode}'",
                   error="invalid_display_mode", key="DisplayMode",
                   value=display_mode)
        return False

    # Screen 1 arguments
    command = [
        "xrandr",
        "--output", PRIMARY_DISPLAY,
        "--mode", resolution1,
        "--rotate", rotation1,
    ]

    # Screen 2 arguments depend on the display mode
    if not screen2_enabled() or SECONDARY_DISPLAY not in connected:
        command += ["--output", SECONDARY_DISPLAY, "--off"]
        screen2 = "off"
    elif display_mode == "Duplicate":
        # Mirror screen 1. Use screen 1's resolution and rotation so the
        # clone matches exactly -- mismatched modes cause scaling/panning.
        command += [
            "--output", SECONDARY_DISPLAY,
            "--mode", resolution1,
            "--rotate", rotation1,
            "--same-as", PRIMARY_DISPLAY,
        ]
        screen2 = f"{resolution1}/{rotation1}"
    else:   # Extend
        resolution2 = CheckSettings("Resolution2", SCREEN2_OFF)
        command += [
            "--output", SECONDARY_DISPLAY,
            "--mode", resolution2,
            "--rotate", rotation2,
            "--right-of", PRIMARY_DISPLAY,
        ]
        screen2 = f"{resolution2}/{rotation2}"

    try:
        subprocess.run(command, check=True)
        print(f"Displays configured: {display_mode} mode, "
              f"{PRIMARY_DISPLAY} {resolution1}/{rotation1}, "
              f"{SECONDARY_DISPLAY} {screen2}")
        status.clear("DISPLAY_CONFIG_FAILED")
    except (subprocess.CalledProcessError, OSError) as e:
        print(f"Failed to configure displays: {e}")
        status.set("DISPLAY_CONFIG_FAILED", msg="xrandr failed",
                   error=type(e).__name__, reason=str(e)[:200],
                   mode=display_mode)
        return False

    # Compare against the last mode this function applied
    mode_changed = (
        configure_displays.last_mode is not None
        and configure_displays.last_mode != display_mode
    )
    configure_displays.last_mode = display_mode

    return mode_changed

configure_displays.last_mode = None


def get_connected_outputs():
    """Connected output names, or None if xrandr could not be queried."""
    try:
        result = subprocess.check_output(["xrandr"]).decode()
    except (subprocess.CalledProcessError, OSError) as e:
        print(f"Could not query displays: {e}")
        return None

    connected = []
    for line in result.splitlines():
        if " connected" in line:
            name = line.split()[0]
            connected.append(name)

    return connected


def check_displays(connected):
    """Record whether every screen the settings expect is plugged in."""
    needed = 2 if screen2_enabled() else 1
    if len(connected) < needed:
        status.set("DISPLAY_MISSING",
                   msg=f"Expected {needed} screens, {len(connected)} connected",
                   expected=needed, connected=list(connected))
    else:
        status.clear("DISPLAY_MISSING")


def set_settings(new_settings, source):
    """
    Replace SettingsParsed. Returns True when they changed.

    Heartbeat changes are logged by rrkiosk-client (SETTINGS_CHANGED); only
    the legacy /kioskstatus/ path, which the client doesn't see, logs here,
    in the same shape: changed keys, values only for non-secret keys.
    """
    global SettingsParsed
    if not isinstance(new_settings, dict):
        print(f"Ignoring settings from {source}: not an object")
        return False
    old = SettingsParsed or {}
    changed = sorted(k for k in {**old, **new_settings}
                     if old.get(k) != new_settings.get(k)
                     or (k in old) != (k in new_settings))
    SettingsParsed = new_settings
    if changed and source != "heartbeat":
        rrlog.event("SETTINGS_CHANGED", source=source, changed=changed,
                    values={k: new_settings.get(k) for k in changed
                            if not rrlog.is_secret_setting(k)})
    return bool(changed)


def legacy_push_status():
    """
    Old /kioskstatus/ call, used only while the device has no token but still
    has a legacy customer ID. Stops for good once the device is paired.
    """
    params = {
        "type": TYPE,
        "fw": DEVICE_FW,
        "hw": DEVICE_HW,
        "deviceID": DEVICE_ID,
        "userID": USER_ID,
        "ip": LOCAL_IP,
        "timestamp": datetime.now(timezone.utc).timestamp(),
    }
    try:
        response = requests.get(LEGACY_STATUS_URL, params=params,
                                timeout=api.TIMEOUT)
        print(f"Legacy PushStatus: {response.status_code}")
        if response.status_code == 410:
            print("Legacy URL refused (410): this device must be paired")
            return
        set_settings(json.loads(response.text), "legacy")
    except (requests.RequestException, ValueError) as e:
        print(f"Legacy GET status error: {type(e).__name__}")


# ---------------------------------------------------------------------------
# Pairing (background thread)
# ---------------------------------------------------------------------------

class Pairing:
    def __init__(self):
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.thread = None
        self.code = None
        self.expires_at = 0
        self.message = ""
        self.paired_account = None
        self.version = 0

    def ensure_running(self):
        if self.thread and self.thread.is_alive():
            return
        self.stop.clear()
        with self.lock:
            self.code = None
            self.paired_account = None
            self.version += 1
        self.thread = threading.Thread(target=self._run, daemon=True,
                                       name="Pairing")
        self.thread.start()

    def set_message(self, message):
        with self.lock:
            self.message = message
            self.version += 1

    def _run(self):
        try:
            for state in api.pair(self.stop):
                with self.lock:
                    kind = state[0]
                    if kind == "code":
                        self.code, self.expires_at = state[1], state[2]
                        self.message = ""
                        print(f"PAIRING CODE: {self.code}  "
                              f"(pair at {pairing_page.PAIR_URL_TEXT})")
                    elif kind == "error":
                        self.code = None
                        self.message = "Cannot reach server, retrying"
                        print(f"Pairing: {state[1]}; retry in {state[2]:.0f}s")
                    elif kind == "paired":
                        self.code = None
                        self.paired_account = state[1] or "your account"
                        print(f"Paired to {self.paired_account} "
                              f"(token {api.token_prefix()}...)")
                    self.version += 1
        except Exception as e:     # never let pairing kill the presenter
            print(f"Pairing thread error: {type(e).__name__}: {e}")

    def snapshot(self):
        with self.lock:
            return {
                "code": self.code,
                "expires_at": self.expires_at,
                "message": self.message,
                "paired_account": self.paired_account,
                "version": self.version,
            }

    def consume_paired(self):
        with self.lock:
            account, self.paired_account = self.paired_account, None
            return account


# ---------------------------------------------------------------------------
# Browser
# ---------------------------------------------------------------------------

def make_options(x_offset):
    options = webdriver.ChromeOptions()
    options.add_argument("--kiosk")
    options.add_argument(f"--window-position={x_offset},0")
    options.add_argument("--window-size=1920,1080")
    options.add_argument("start-maximized")
    options.add_argument("--deny-permission-prompts")
    options.add_argument("disable-infobars")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument("--allow-file-access-from-files")
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_experimental_option("useAutomationExtension", False)
    return options


def hide_cursor(driver):
    try:
        driver.execute_script("document.body.style.cursor = 'none';")
    except WebDriverException:
        pass


def load_url(driver, url, screen):
    try:
        driver.get(url)
        hide_cursor(driver)
        rrlog.event("PAGE_LOADED", screen=screen, url=url)
        return True
    except WebDriverException as e:
        # One record per load attempt: a page is only reloaded when its URL
        # changes or the reload button is pressed, so this can't repeat.
        print(f"Screen {screen}: could not load {url}: {type(e).__name__}")
        rrlog.event("PAGE_FAILED", msg=f"Screen {screen} could not load its page",
                    screen=screen, url=url, error=type(e).__name__)
        return False


def show_local(driver, url):
    try:
        driver.get(url)
    except WebDriverException as e:
        print(f"Could not show local page: {type(e).__name__}")


class Screens:
    """Tracks what each browser window is showing."""

    def __init__(self, drivers):
        self.drivers = drivers
        self.mode = None            # "present" | "pairing" | "message"
        self.urls = [None] * len(drivers)
        self.page_version = None
        self.overlay_version = None

    def set_screen_count(self, count):
        """Open or close browser windows so there is one per active screen."""
        changed = False
        while len(self.drivers) < count:
            screen = len(self.drivers) + 1
            print(f"Open browser for screen {screen}")
            try:
                driver = webdriver.Chrome(
                    options=make_options(1920 * (screen - 1)))
            except WebDriverException as e:
                print(f"Could not open browser for screen {screen}: "
                      f"{type(e).__name__}")
                status.set("BROWSER_FAILED",
                           msg=f"Browser for screen {screen} could not open",
                           screen=screen, error=type(e).__name__)
                break
            status.clear("BROWSER_FAILED")
            self.drivers.append(driver)
            self.urls.append(None)
            changed = True
        while len(self.drivers) > max(count, 1):
            screen = len(self.drivers)
            print(f"Close browser for screen {screen}")
            driver = self.drivers.pop()
            self.urls.pop()
            try:
                driver.quit()
            except WebDriverException:
                pass
            changed = True
        if len(self.drivers) >= count:
            status.clear("BROWSER_FAILED")    # no longer wanted, or open now
        if changed:
            self.page_version = None    # redraw pairing/message pages on all
            self.focus()

    def desired_urls(self):
        url1 = CheckSettings("PresenterUrl", DEFAULT_URL)
        url2 = CheckSettings("PresenterUrl2", DEFAULT_URL)
        if CheckSettings("DisplayMode", "Extend") == "Duplicate":
            url2 = url1
        return [url1, url2]

    def present(self, force=False):
        urls = self.desired_urls()
        for i, driver in enumerate(self.drivers):
            if force or self.mode != "present" or urls[i] != self.urls[i]:
                if self.mode == "present" and urls[i] != self.urls[i]:
                    print(f"New url - Browser Reload Screen {i + 1}")
                load_url(driver, urls[i], i + 1)
                self.urls[i] = urls[i]
        if self.mode != "present":
            self.overlay_version = None
        self.mode = "present"
        self.page_version = None

    def show_page(self, build_url, version):
        """build_url() writes the page and returns its URL; only called on change."""
        if self.mode == "pairing" and self.page_version == version:
            return
        url = build_url()
        for driver in self.drivers:
            show_local(driver, url)
        self.mode = "pairing"
        self.page_version = version
        self.urls = [None] * len(self.drivers)

    def show_message(self, title, detail=""):
        key = ("msg", title, detail)
        if self.mode == "message" and self.page_version == key:
            return
        url = pairing_page.write_message_page(title, detail)
        for driver in self.drivers:
            show_local(driver, url)
        self.mode = "message"
        self.page_version = key
        self.urls = [None] * len(self.drivers)

    def update_overlay(self, snap):
        if self.mode != "present" or not snap["code"]:
            return
        for driver in self.drivers:
            try:
                present = driver.execute_script(
                    pairing_page.overlay_present_script())
                if not present or self.overlay_version != snap["version"]:
                    driver.execute_script(pairing_page.overlay_script(
                        snap["code"], snap["expires_at"]))
            except WebDriverException:
                pass
        self.overlay_version = snap["version"]

    def remove_overlay(self):
        for driver in self.drivers:
            try:
                driver.execute_script(pairing_page.remove_overlay_script())
            except WebDriverException:
                pass
        self.overlay_version = None

    def focus(self):
        try:
            self.drivers[0].switch_to.window(self.drivers[0].window_handles[-1])
        except WebDriverException:
            pass


# ---------------------------------------------------------------------------
# Start-up
# ---------------------------------------------------------------------------

DEVICE_ID_FILE = "deviceID.txt"
CUSTOMER_ID_FILE = "customerID.txt"
DEVICE_FW = get_version()
TYPE = "presenter"
DEVICE_HW = get_device_model()
DEVICE_ID = get_or_create_device_id()
USER_ID = get_customer_id()
LOCAL_IP = get_local_ip()
TOKEN_FILE = tokendir.choose_token_file(BASE_DIR)

print("DEVICE_FW:", DEVICE_FW)
print("TYPE:", TYPE)
print("DEVICE_HW:", DEVICE_HW)
print("DEVICE_ID:", DEVICE_ID)
print("USER_ID:", USER_ID)
print("LOCAL_IP:", LOCAL_IP)
print("TOKEN_FILE:", TOKEN_FILE)
print("rrkiosk-client:", rrkiosk.__version__)
GIT_INFO = sysinfo.git_info(BASE_DIR)
print("Git: branch={branch} commit={commit} dirty={dirty}".format(**GIT_INFO))

api.configure(DEVICE_ID, TYPE, DEVICE_FW, DEVICE_HW, token_file=TOKEN_FILE,
              settings_cache=os.path.join(BASE_DIR, "settings_cache.json"))
# Writes BOOT (seq 1) with the client's standard keys (including the repo's
# branch, commit and dirty, read from project_dir), plus the Presenter's
# own under data.device. Also logs UPDATE_APPLIED / UPDATE_FAILED left by
# the launcher, and SHUTDOWN on exit.
rrlog.configure(log_dir=os.path.join(BASE_DIR, "logs"),
                project_dir=BASE_DIR,
                boot_device={"screens": get_connected_outputs() or [],
                             "legacy_id": USER_ID not in ("", "0")})
print("Token:", api.token_prefix())
rrlog.LogSender().start()

# Run on cached settings straight away; the first heartbeat replaces them.
cached, _ = api.load_cached_settings()
SettingsParsed = cached

button = Button(17)
reload_requested = threading.Event()
button.when_pressed = reload_requested.set

pairing = Pairing()


def has_legacy_id():
    return USER_ID not in ("", "0")


def refresh_settings():
    """
    One settings refresh. Returns the seconds until the next one.
    Token mode: POST /heartbeat. Unpaired with a legacy ID: old /kioskstatus/.
    """
    global LOCAL_IP
    LOCAL_IP = get_local_ip() or LOCAL_IP

    if api.has_token():
        try:
            settings, changed = api.heartbeat(LOCAL_IP)
            if changed:
                set_settings(settings, "heartbeat")
            print("Heartbeat:", "settings changed" if changed else "unchanged")
            return HEARTBEAT_INTERVAL
        except api.DeviceMismatch:
            # rrkiosk-client logs TOKEN_REVOKED (reason device_mismatch).
            print("Token belongs to another device; starting pairing")
            api.clear_token()
            pairing.set_message("Token belongs to another device")
            pairing.ensure_running()
        except api.AuthError as e:
            # rrkiosk-client logs TOKEN_REVOKED (reason unauthorized).
            print(f"Token rejected ({e.code}); starting pairing")
            api.clear_token()
            pairing.ensure_running()
        except api.ApiError as e:
            print(f"Heartbeat failed: {e.status} {e.code}")
            if e.retry_after:
                return max(e.retry_after, 1)
            return HEARTBEAT_INTERVAL
        return 1

    if has_legacy_id():
        legacy_push_status()
        return LEGACY_INTERVAL

    return HEARTBEAT_INTERVAL


def main():
    connected = get_connected_outputs() or []
    print("Connected screens:", connected)

    configure_displays(connected)
    time.sleep(0.5)

    print("Open browser...")
    drivers = [webdriver.Chrome(options=make_options(0))]
    view = Screens(drivers)
    view.set_screen_count(wanted_screen_count(connected))

    if not api.has_token():
        pairing.ensure_running()

    next_refresh = 0.0
    next_status_check = 0.0
    paired_until = 0.0
    was_paired = api.has_token()

    while True:
        now = time.monotonic()

        # Token appeared without our pairing thread (e.g. `rrkiosk pair`).
        # rrkiosk-client logs PAIRED (method cli).
        paired_now = api.has_token()
        if paired_now and not was_paired and not pairing.snapshot()["paired_account"]:
            pairing.stop.set()
            if view.mode == "present":
                view.remove_overlay()
            next_refresh = now
        was_paired = paired_now

        if now >= next_refresh:
            next_refresh = now + refresh_settings()
            if configure_displays(connected):
                view.focus()
            view.set_screen_count(wanted_screen_count(connected))

        # Frequent status check; rrkiosk.status logs only changes.
        if now >= next_status_check:
            next_status_check = now + STATUS_CHECK_INTERVAL
            latest = get_connected_outputs()
            if latest is not None:
                if latest != connected:
                    print("Connected screens changed:", latest)
                    connected = latest
                    if configure_displays(connected):
                        view.focus()
                    view.set_screen_count(wanted_screen_count(connected))
                check_displays(connected)
            # Same problems as now: logs nothing, except STATUS_OK the first
            # time the device is found with none.
            status.report(status.problems())

        # Newly paired: show "Paired to …", fetch settings, then present.
        account = pairing.consume_paired()
        if account and api.has_token():
            # rrkiosk-client logged PAIRED (method screen) when it saved the token.
            if view.mode == "present":
                view.remove_overlay()
            else:
                url = pairing_page.write_paired_page(account)
                for driver in view.drivers:
                    show_local(driver, url)
                view.mode = "message"
                view.page_version = ("paired", account)
                paired_until = now + PAIRED_SCREEN_SECONDS
            next_refresh = 0.0
            continue

        if now < paired_until:
            time.sleep(0.5)
            continue

        if not api.has_token():
            pairing.ensure_running()
            snap = pairing.snapshot()
            if SettingsParsed:
                # Legacy ID or cached settings: keep presenting, show banner.
                view.present()
                view.update_overlay(snap)
            elif snap["code"]:
                view.show_page(
                    lambda: pairing_page.write_code_page(
                        snap["code"], snap["expires_at"], DEVICE_ID,
                        snap["message"]),
                    snap["version"])
            else:
                view.show_message("Waiting for settings",
                                  snap["message"] or "Connecting to server…")
        elif SettingsParsed:
            view.present()
        else:
            view.show_message("Waiting for settings", "Connecting to server…")

        if reload_requested.is_set():
            reload_requested.clear()
            if view.mode == "present":
                print("Manual Browser Reload")
                view.present(force=True)

        time.sleep(1)


if __name__ == "__main__":
    main()
