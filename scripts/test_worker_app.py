"""Exercise only the signed verification build and its own direct children on macOS."""

import os
from pathlib import Path
import select
import signal
import subprocess
import time

APP = Path(__file__).resolve().parents[1] / "build/verification/FRIDAY.app"
BINARY = APP / "Contents/MacOS/FRIDAY"
BOOT = APP / "Contents/Resources/worker_bootstrap.py"


def check(condition, detail):
    if not condition:
        raise RuntimeError(detail)


def gone(pid):
    for _ in range(100):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.03)
    raise RuntimeError("Test worker still present after shutdown")


class Trial:
    def __enter__(self):
        self.log = bytearray()
        self.workers = set()
        self.app = subprocess.Popen([BINARY], cwd="/", stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        return self

    def event(self, name, timeout=10):
        target = ("FRIDAY worker · " + name + "\n").encode()
        end = time.monotonic() + timeout
        while target not in self.log:
            left = end - time.monotonic()
            check(left > 0 and select.select([self.app.stderr], [], [], left)[0],
                  f"Timed out awaiting {name}")
            data = os.read(self.app.stderr.fileno(), 8192)
            check(data, f"App exited before {name}")
            self.log.extend(data)
        del self.log[:self.log.index(target) + len(target)]

    def children(self):
        check(self.app.poll() is None, "App exited prematurely")
        output = subprocess.run(["/usr/bin/pgrep", "-P", str(self.app.pid)], capture_output=True,
                                text=True, timeout=2)
        check(output.returncode in (0, 1), "Could not enumerate test children")
        return [int(pid) for pid in output.stdout.split()]

    def worker(self):
        children = self.children()
        check(len(children) == 1, "Expected exactly one worker")
        pid = children[0]
        command = subprocess.check_output(["/bin/ps", "-p", str(pid), "-o", "command="],
                                          text=True, timeout=2)
        check(command.strip().endswith(f" -I -S -B {BOOT}"), "Unexpected worker identity")
        self.workers.add(pid)
        return pid

    def ready(self):
        self.event("Ready")
        return self.worker()

    def quit(self, *, clean=True):
        self.app.terminate()  # the normal AppKit SIGTERM path
        self.event("Clean shutdown" if clean else "Unclean shutdown")
        check(self.app.wait(timeout=6) == 0, "Nonzero app exit")

    def __exit__(self, *_):
        if self.app.poll() is None:
            self.app.terminate()
            try:
                self.app.wait(timeout=7)
            except subprocess.TimeoutExpired:
                self.app.kill()
                self.app.wait(timeout=3)
        self.app.stderr.close()
        for pid in self.workers:
            gone(pid)


def main():
    subprocess.run(["/usr/bin/codesign", "--verify", "--strict",
                    '-R=identifier "local.ai-rd.friday"', APP], check=True)
    for index in range(2):
        with Trial() as trial:
            pid = trial.ready()
            time.sleep(4.4 if index == 0 else 0.1)
            check(trial.worker() == pid, "Worker unexpectedly replaced")
            trial.quit()
    print("PASS two launches, persistent worker, clean quits")

    with Trial() as trial:
        for index in range(3):
            pid = trial.ready()
            os.kill(pid, signal.SIGKILL)
            trial.event("Disconnected")
            gone(pid)
            if index < 2:
                trial.event("Restarting")
        trial.event("Restart limit reached")
        time.sleep(2.5)
        check(not trial.children(), "Restart budget exceeded")
        trial.quit()
    print("PASS crashes, two recoveries, bounded retries")

    with Trial() as trial:
        pid = trial.ready()
        os.kill(pid, signal.SIGSTOP)
        trial.event("Timed out")
        gone(pid)
        check(trial.ready() != pid, "Hung worker reused")
        trial.quit()
    print("PASS frozen worker deadline, replacement and cleanup")

    with Trial() as trial:
        pid = trial.ready()
        os.kill(pid, signal.SIGSTOP)
        trial.quit(clean=False)
    print("PASS quit with a frozen worker")

    with Trial() as trial:
        trial.ready()
        trial.app.kill()
        trial.app.wait(timeout=3)
    print("PASS parent loss and worker exit on EOF; all observed test workers gone")


if __name__ == "__main__":
    main()
