"""Fixed macOS application, isolated profile and live workspace checks."""

import json
import os
import re
import signal
import subprocess
import tempfile
import time
from pathlib import Path

from .journal import Stop, private_directory

APP = Path("/Applications/Visual Studio Code.app")
CLI = APP / "Contents/Resources/app/bin/code"
REQUIREMENT = ('anchor apple generic and identifier "com.microsoft.VSCode" and '
               'certificate leaf[subject.OU] = "UBF8T346G9"')
SETTINGS = {
    "window.title": "FRIDAY [${rootPath}]",
    "window.restoreWindows": "none",
    "workbench.startupEditor": "none",
    "telemetry.telemetryLevel": "off",
    "extensions.autoCheckUpdates": False,
    "extensions.autoUpdate": "off",
    "update.mode": "none",
}


def verified(status: str, root: Path, home: Path) -> bool:
    """Accept a live process row and its workspace stats, never the Process Argv line."""
    paths = {str(root)}
    if root.is_relative_to(home):
        paths.add("~/" + str(root.relative_to(home)))
    for path in paths:
        title = re.escape(f"(FRIDAY [{path}])")
        live = rf"^[ \t]*[\d.]+[ \t]+[\d.]+[ \t]+\d+[ \t]+window \[\d+\] {title}[ \t]*$"
        stats = rf"^\|  Window {title}\n\|    Folder \({re.escape(root.name)}\):"
        if re.search(live, status, re.M) and re.search(stats, status, re.M):
            return True
    return False


class VSCode:
    def __init__(self, home: Path, username: str, directory: Path):
        self.home = home
        self.profile = directory / "vscode"
        # Exclude inherited shell startup, remote CLI, Node and extension hooks.
        self.env = {"HOME": str(home), "USER": username, "LANG": "en_US.UTF-8",
                    "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"}

    def _call(self, argv, guard):
        # Temporary output avoids pipe stalls and is never copied to the audit log.
        with tempfile.TemporaryFile(dir=self.profile.parent) as output:
            guard()
            process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=output,
                                       stderr=subprocess.DEVNULL, cwd=self.home, env=self.env,
                                       start_new_session=True)
            try:
                while process.poll() is None:
                    guard()
                    time.sleep(0.05)
                guard()
                output.seek(0)
                return process.returncode, output.read(512 * 1024).decode("utf-8", "replace")
            finally:
                if process.poll() is None:
                    # Status can spawn diagnostic helpers. Stop only the new session we
                    # created. During launch the editor itself may already be running.
                    if "--new-window" in argv:
                        process.kill()
                    else:
                        try:
                            os.killpg(process.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                    process.wait(timeout=1)

    def preflight(self, guard):
        if not CLI.is_file() or CLI.resolve() != CLI or not os.access(CLI, os.X_OK):
            raise Stop("failed", "VS Code is missing or unavailable in /Applications")
        code, _ = self._call(
            ["/usr/bin/codesign", "--verify", "--strict", "-R=" + REQUIREMENT, str(APP)], guard
        )
        if code:
            raise Stop("denied", "VS Code signature or publisher check failed")
        self._profile(create=False)

    def _profile(self, *, create):
        if not create and not os.path.lexists(self.profile):
            return
        private_directory(self.profile)
        user = self.profile / "User"
        if not create and not os.path.lexists(user):
            return
        private_directory(user)
        settings = user / "settings.json"
        if not settings.exists() and not settings.is_symlink():
            if not create:
                return
            with settings.open("x", encoding="utf-8") as out:
                json.dump(SETTINGS, out, indent=2)
        if settings.is_symlink() or not settings.is_file() or settings.stat().st_size > 8192:
            raise Stop("denied", "Unsafe FRIDAY editor settings file")
        try:
            current = json.loads(settings.read_text(encoding="utf-8"))
        except (ValueError, RecursionError):
            raise Stop("denied", "Unreadable FRIDAY editor settings") from None
        if current != SETTINGS:
            raise Stop("denied", "Unexpected FRIDAY editor settings. Review the isolated profile")

    def _command(self):
        return [str(CLI), "--user-data-dir", str(self.profile), "--disable-extensions"]

    def launch(self, root, guard):
        self._profile(create=True)
        code, _ = self._call([*self._command(), "--new-window", str(root)], guard)
        if code:
            raise Stop("failed", f"VS Code launcher exited with code {code}")

    def verify(self, root, guard):
        while True:
            guard()
            code, status = self._call([*self._command(), "--status"], guard)
            if code == 0 and verified(status, root, self.home):
                return True
            time.sleep(0.25)
