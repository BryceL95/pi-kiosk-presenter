import os
import subprocess
import time
import sys
import shutil
import hashlib

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

VENV_PYTHON = os.path.join(BASE_DIR, "venv", "bin", "python")
PRESENTER = os.path.join(BASE_DIR, "presenter.py")
REQUIREMENTS = os.path.join(BASE_DIR, "requirements.txt")
VERSION_FILE = os.path.join(BASE_DIR, "version.txt")


def get_version():
    if not os.path.exists(VERSION_FILE):
        return "unknown"

    with open(VERSION_FILE, "r") as f:
        return f.read().strip()

LAUNCHER = os.path.abspath(__file__)
SHARED_CLIENT = os.path.join(BASE_DIR, "rrkiosk", "__init__.py")
REEXEC_FLAG = "RRKIOSK_LAUNCHER_REEXEC"


def git(*args):
    result = subprocess.run(
        ["git", *args],
        cwd=BASE_DIR,
        capture_output=True,
        text=True
    )
    if result.stdout.strip():
        print(result.stdout.strip())
    if result.returncode != 0 and result.stderr.strip():
        print(result.stderr.strip())
    return result


def file_hash(path):
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except FileNotFoundError:
        return None


def update_submodules():
    """Fetch the pinned rrkiosk-client. True when rrkiosk/ is usable."""
    git("submodule", "sync", "--recursive")
    result = git("submodule", "update", "--init", "--recursive")
    return result.returncode == 0 and os.path.exists(SHARED_CLIENT)


def update_repo():
    """
    Pull the stable branch and the pinned rrkiosk-client submodule.
    If the submodule can't be fetched, go back to the previous commit so the
    kiosk keeps running the last version that worked.
    """
    print("Checking for updates on stable branch...")

    old_head = git("rev-parse", "HEAD").stdout.strip()
    launcher_before = file_hash(LAUNCHER)

    pull = git("pull", "origin", "stable")
    if pull.returncode != 0:
        print("Git pull failed")

    if not update_submodules():
        new_head = git("rev-parse", "HEAD").stdout.strip()
        if old_head and new_head != old_head:
            print(f"Shared client (rrkiosk/) unavailable; rolling back to {old_head[:8]}")
            # --keep preserves local edits such as customerID.txt
            if git("reset", "--keep", old_head).returncode == 0:
                update_submodules()
            else:
                print("Rollback failed; starting with what is on disk")
        else:
            print("Shared client (rrkiosk/) unavailable; starting with what is on disk")

    # The launcher itself changed: run the new one (once) so its update
    # steps apply on this boot.
    if file_hash(LAUNCHER) != launcher_before and not os.environ.get(REEXEC_FLAG):
        print("Launcher updated; restarting it")
        os.environ[REEXEC_FLAG] = "1"
        sys.stdout.flush()
        os.execv(sys.executable, [sys.executable, LAUNCHER])


def install_requirements():
    if os.path.exists(REQUIREMENTS):
        print("Installing requirements...")

        subprocess.run(
            [VENV_PYTHON, "-m", "pip", "install", "-r", REQUIREMENTS],
            cwd=BASE_DIR
        )


def start_presenter():
    print("Starting presenter...")

    # Replace launcher process entirely with presenter using venv Python
    os.execv(
        VENV_PYTHON,
        [VENV_PYTHON, PRESENTER]
    )


def ensure_chromium_installed():
    chromium_exists = (
        shutil.which("chromium") or
        shutil.which("chromium-browser")
    )

    chromedriver_exists = shutil.which("chromedriver")

    if chromium_exists and chromedriver_exists:
        print("Chromium already installed")
        return

    print("Chromium not found. Installing...")

    subprocess.run(
        ["sudo", "apt", "update"],
        check=True
    )

    subprocess.run(
        [
            "sudo",
            "apt",
            "install",
            "-y",
            "chromium",
            "chromium-driver"
        ],
        check=True
    )

    print("Chromium installation complete")

def ensure_token_dir():
    """Create /etc/rrkiosk for the API token (see rrkiosk.tokendir)."""
    try:
        sys.path.insert(0, BASE_DIR)
        from rrkiosk import tokendir
    except ImportError as e:
        print(f"Shared client (rrkiosk/) not importable: {e}")
        return
    tokendir.ensure_token_dir()


def main():
    before = get_version()

    update_repo()

    after = get_version()

    print(f"Version Before: {before}")
    print(f"Version After:  {after}")

    install_requirements()

    ensure_chromium_installed()

    ensure_token_dir()

    time.sleep(1)

    start_presenter()


if __name__ == "__main__":
    main()