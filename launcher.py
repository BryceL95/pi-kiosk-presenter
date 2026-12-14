import os
import subprocess
import time
import sys
import shutil
import getpass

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

def update_repo():
    print("Checking for updates on stable branch...")

    result = subprocess.run(
        ["git", "pull", "origin", "stable"],
        cwd=BASE_DIR,
        capture_output=True,
        text=True
    )

    print(result.stdout)

    if result.returncode != 0:
        print("Git pull failed:")
        print(result.stderr)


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

TOKEN_DIR = "/etc/rrkiosk"


def ensure_token_dir():
    """
    Create /etc/rrkiosk (mode 700, owned by this user) for the API token.
    Devices updated with git pull never re-run install.sh, so do it here.
    If it fails, presenter.py falls back to a token file in the project folder.
    """
    if os.path.isdir(TOKEN_DIR) and os.access(TOKEN_DIR, os.W_OK):
        return

    user = getpass.getuser()
    result = subprocess.run(
        ["sudo", "-n", "install", "-d", "-m", "700", "-o", user, TOKEN_DIR],
        capture_output=True,
        text=True
    )
    if result.returncode == 0:
        print(f"Created {TOKEN_DIR}")
    else:
        print(f"Could not create {TOKEN_DIR}; using project folder for token")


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