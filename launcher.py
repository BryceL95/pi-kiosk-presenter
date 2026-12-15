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

FETCH_ATTEMPTS = 6           # wait up to ~1 minute for the network at boot
FETCH_RETRY_SECONDS = 10
PRESERVE_FILES = ["customerID.txt"]   # tracked, but written by install.sh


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


def current_branch():
    """The checked-out branch (main, stable, ...), or None if detached."""
    result = git("rev-parse", "--abbrev-ref", "HEAD")
    branch = result.stdout.strip()
    if result.returncode != 0 or branch in ("", "HEAD"):
        return None
    return branch


def fetch_branch(branch):
    """
    Fetch origin/<branch>, retrying while the network comes up at boot.
    The explicit refspec also works in a single-branch clone.
    """
    refspec = f"+refs/heads/{branch}:refs/remotes/origin/{branch}"
    for attempt in range(1, FETCH_ATTEMPTS + 1):
        if git("fetch", "origin", refspec).returncode == 0:
            return True
        if attempt < FETCH_ATTEMPTS:
            print(f"Fetch failed (attempt {attempt}/{FETCH_ATTEMPTS}); "
                  f"retrying in {FETCH_RETRY_SECONDS}s")
            time.sleep(FETCH_RETRY_SECONDS)
    return False


def move_to(target):
    """
    Make the working tree match commit `target`, keeping the files this
    device writes itself (customerID.txt). Fast-forwards when it can;
    otherwise (local commits, a merge from the wrong branch, or edited
    tracked files) resets to the target. The old commit stays in the reflog.
    """
    kept = {}
    for name in PRESERVE_FILES:
        path = os.path.join(BASE_DIR, name)
        if os.path.exists(path):
            with open(path, "rb") as f:
                kept[path] = f.read()

    ok = git("merge", "--ff-only", target).returncode == 0
    if not ok:
        print("Cannot fast-forward; resetting to the remote branch")
        ok = git("reset", "--hard", target).returncode == 0

    for path, data in kept.items():
        with open(path, "wb") as f:
            f.write(data)
    return ok


def update_repo():
    """
    Update to the latest commit of the branch this device is on: a device
    on main follows origin/main, a device on stable follows origin/stable.
    Switch a device with `git checkout <branch>` over SSH.

    Also fetches the pinned rrkiosk-client submodule. If it can't be
    fetched, go back to the previous commit so the kiosk keeps running the
    last version that worked.
    """
    branch = current_branch()
    if not branch:
        print("Not on a branch (detached HEAD); skipping update")
        update_submodules()
        return

    print(f"Checking for updates on {branch} branch...")

    old_head = git("rev-parse", "HEAD").stdout.strip()
    launcher_before = file_hash(LAUNCHER)

    if not fetch_branch(branch):
        print(f"Could not reach origin/{branch}; starting with what is on disk")
    else:
        target = git("rev-parse", f"origin/{branch}").stdout.strip()
        if target == old_head:
            print(f"Already up to date ({old_head[:8]})")
        elif move_to(target):
            print(f"Updated {old_head[:8]} -> {target[:8]}")
        else:
            print("Update failed; starting with what is on disk")

    if not update_submodules():
        new_head = git("rev-parse", "HEAD").stdout.strip()
        if old_head and new_head != old_head:
            print(f"Shared client (rrkiosk/) unavailable; rolling back to {old_head[:8]}")
            if move_to(old_head):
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