"""Control a fresh local Chrome through inherited pipes. No debug socket or existing tabs."""

import json
import os
import re
import select
import signal
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .journal import Stop

APPLICATIONS = (Path("/Applications"), Path.home() / "Applications")
REQUIREMENT = ('anchor apple generic and identifier "com.google.Chrome" and '
               'certificate leaf[subject.OU] = "EQHXZ8M8AV"')
DESTINATION = re.compile(
    r"https://www\.youtube\.com/(?:"
    r"results\?search_query=%40[a-z0-9._-]{3,30}&sp=EgIQAg%253D%253D&hl=en|"
    r"@[a-z0-9._-]{3,30}/videos|watch\?v=[A-Za-z0-9_-]{11})"
)


def same_document(url, expected):
    # A fresh desktop YouTube tab can reload once to apply its theme.
    if not expected:
        return False
    suffix = "&themeRefresh=1" if "?" in expected else "?themeRefresh=1"
    return url in (expected, expected + suffix)


def installed():
    """Enumerate known application bundles without trusting PATH or launching them."""
    for directory in APPLICATIONS:
        for name in ("Google Chrome", "Safari", "Firefox"):
            bundle = directory / (name + ".app")
            if bundle.is_dir():
                yield name, bundle


def discover(guard):
    guard()
    app = next((path for name, path in installed() if name == "Google Chrome"), None)
    if app is None:
        raise Stop("failed", "Google Chrome is required for playback. Check 'friday browsers'")
    binary = app / "Contents/MacOS/Google Chrome"
    if not binary.is_file() or binary.resolve() != binary or not os.access(binary, os.X_OK):
        raise Stop("denied", "Invalid or linked Chrome installation")
    with subprocess.Popen(["/usr/bin/codesign", "--verify", "--deep", "-R=" + REQUIREMENT, app],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as check:
        try:
            while check.poll() is None:
                guard()
                try:
                    check.wait(timeout=0.05)
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if check.poll() is None:
                check.kill()
    guard()
    if check.returncode:
        raise Stop("denied", "Chrome signature or publisher verification failed")
    return binary


# Chrome reads fd 3 and writes fd 4. Remap only in the child before exec.
_PIPE = """
import os, sys
os.dup2(0, 3)
os.dup2(1, 4)
os.dup2(2, 0)
os.dup2(2, 1)
os.execv(sys.argv[1], sys.argv[1:])
"""


class Page:
    def __init__(self, process, guard):
        self.process, self.guard = process, guard
        self.buffer = bytearray()
        self.sequence = 0
        self.session = None
        self.destination = None
        self.frame = None
        os.set_blocking(process.stdin.fileno(), False)
        os.set_blocking(process.stdout.fileno(), False)

    def _send(self, method, params):
        self.sequence += 1
        packet = dict(id=self.sequence, method=method, params=params)
        if self.session:
            packet["sessionId"] = self.session
        payload = json.dumps(packet).encode() + b"\0"
        fd = self.process.stdin.fileno()
        while payload:
            self.guard()
            if select.select([], [fd], [], 0.05)[1]:
                payload = payload[os.write(fd, payload):]
        return self.sequence

    def _receive(self):
        fd = self.process.stdout.fileno()
        while True:
            self.guard()
            end = self.buffer.find(0)
            if end >= 0:
                raw = self.buffer[:end]
                del self.buffer[:end+1]
                return json.loads(raw)
            if len(self.buffer) > 2**20:
                raise Stop("failed", "Oversized Chrome reply")
            if select.select([fd], [], [], 0.05)[0]:
                data = os.read(fd, 65536)
                if not data:
                    raise Stop("canceled", "The controlled browser closed")
                self.buffer.extend(data)

    def call(self, method, **params):
        request = self._send(method, params)
        while True:
            event = self._receive()
            if event.get("method") == "Fetch.requestPaused":
                item = event["params"]
                if item["frameId"] == self.frame and (
                    not same_document(item["request"]["url"], self.destination)
                    or item["request"]["method"] != "GET"
                ):
                    raise Stop("denied", "Unexpected browser navigation or consent redirect. Stopped")
                self._send("Fetch.continueRequest", {"requestId": item["requestId"]})
            if event.get("id") == request:
                if "error" in event:
                    raise Stop("failed", "Chrome could not complete the browser operation")
                return event["result"]

    def attach(self):
        self.call("Browser.setDownloadBehavior", behavior="deny")
        pages = [t for t in self.call("Target.getTargets")["targetInfos"]
                 if t["type"] == "page" and t["url"] == "about:blank"]
        if len(pages) != 1:
            raise Stop("failed", "Expected a single empty Chrome tab")
        self.session = self.call("Target.attachToTarget", targetId=pages[0]["targetId"],
                                 flatten=True)["sessionId"]
        self.frame = self.call("Page.getFrameTree")["frameTree"]["frame"]["id"]
        self.call("Fetch.enable", patterns=[{"resourceType": "Document", "requestStage": "Request"}])

    def navigate(self, url):
        if not DESTINATION.fullmatch(url):
            raise Stop("denied", "Not an approved YouTube destination")
        self.destination = url
        result = self.call("Page.navigate", url=url)
        if result.get("errorText"):
            raise Stop("failed", "Page unavailable. Check connectivity or try again later")

    def evaluate(self, expression, *, gesture=False):
        # Check the origin inside the same script as the DOM read or play request.
        script = "location.origin==='https://www.youtube.com' ? (" + expression + ") : undefined"
        result = self.call("Runtime.evaluate", expression=script,
                           returnByValue=True, userGesture=gesture)
        if "exceptionDetails" in result or "value" not in result["result"]:
            raise Stop("failed", "The browser page could not be verified")
        return result["result"]["value"]


@contextmanager
def browser(directory, guard, *, headless=False):
    binary = discover(guard)
    with tempfile.TemporaryDirectory(dir=directory) as profile:
        flags = ["--remote-debugging-pipe", "--user-data-dir=" + profile, "--no-first-run",
                 "--no-default-browser-check", "--disable-extensions", "--disable-sync",
                 "--disable-background-networking", "--disable-notifications",
                 "--autoplay-policy=user-gesture-required", "--lang=en-US"]
        if headless:
            flags.extend(["--headless", "--mute-audio"])
        guard()
        with subprocess.Popen(
            [sys.executable, "-I", "-S", "-c", _PIPE, binary, *flags, "about:blank"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            start_new_session=True, cwd=profile,
            env={"HOME": str(Path.home()), "PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8"},
        ) as process:
            try:
                page = Page(process, guard)
                page.attach()
                yield page
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        try:
                            os.killpg(process.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        process.wait(timeout=1)
