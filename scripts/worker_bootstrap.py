"""Sealed into the native app. Load only the source bytes pinned at build time."""

import hashlib
import importlib.abc
import importlib.util
import json
import os
from pathlib import Path
import stat
import sys


BASE = Path("/Library/Frameworks/Python.framework/Versions/3.14")
MARKER = ".venv/lib/python3.14/site-packages/__editable__.ai_rd-0.2.0.pth"
MODULES = (
    "ai_rd", "ai_rd.analysis", "friday", "friday.executor", "friday.ipc",
    "friday.journal", "friday.memory", "friday.native_actions", "friday.native_chat", "friday.planning", "friday.recall",
    "friday.vscode", "friday.workflow", "friday.worker",
)


def require(valid):
    if not valid:
        raise ValueError("Worker validation failed")


def checked(path, *, folder=False):
    info = path.lstat()
    require(path == path.resolve() and info.st_uid == os.getuid() and not info.st_mode & 0o022)
    if folder:
        require(stat.S_ISDIR(info.st_mode))
    else:
        require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= 1_048_576)
    return path


def environment(root):
    flags = sys.flags
    require(flags.isolated and flags.no_site and flags.no_user_site and flags.safe_path
            and flags.dont_write_bytecode and flags.ignore_environment)
    require(sys.version_info[:2] == (3, 14) and Path(sys.prefix) == root / ".venv"
            and Path(sys.base_prefix) == BASE and Path(sys.executable) == root / ".venv/bin/python"
            and Path(sys.executable).resolve() == BASE / "bin/python3.14")
    require(os.getcwd() == "/" and os.environ.get("PATH") == "/usr/bin:/bin")
    require(not any(k.startswith(("PYTHON", "DYLD_")) for k in os.environ))
    require(sys.path == [str(BASE / "lib" / suffix) for suffix in
                         ("python314.zip", "python3.14", "python3.14/lib-dynload")])
    require("site" not in sys.modules and all(importlib.util.find_spec(p) is None
                                             for p in ("friday", "ai_rd")))


def snapshot(root):
    paths = [".venv/pyvenv.cfg", MARKER]
    for name in MODULES:
        paths.append("src/" + name.replace(".", "/") + (".py" if "." in name else "/__init__.py"))
    checked(root, folder=True)
    checked(root / ".venv/bin", folder=True)
    sources = {}
    for relative in paths:
        path = root / relative
        for parent in path.parents:
            if parent == root:
                break
            checked(parent, folder=True)
        sources[relative] = checked(path).read_bytes()
    require(sources[MARKER].decode().splitlines() == [str(root / "src")])
    manifest = {"root": str(root), "identity": "friday.worker/v1", "files": {
        relative: hashlib.sha256(data).hexdigest() for relative, data in sources.items()
    }}
    return manifest, sources


def runtime_digest():
    with (BASE / "Python").open("rb") as runtime:
        return hashlib.file_digest(runtime, "sha256").hexdigest()


class PinnedSources(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Never consult a checkout __pycache__, .pth, extra package or native module."""

    def __init__(self, root, sources):
        self.entries = {}
        for relative, data in sources.items():
            if relative.startswith("src/"):
                name = relative[4:-3].replace("/", ".").removesuffix(".__init__")
                self.entries[name] = (root / relative, data)

    def find_spec(self, fullname, path=None, target=None):
        if fullname.split(".")[0] not in ("ai_rd", "friday"):
            return None
        if fullname not in self.entries:
            raise ImportError("Unregistered FRIDAY module")
        filename, _ = self.entries[fullname]
        return importlib.util.spec_from_file_location(
            fullname, filename, loader=self,
            submodule_search_locations=[] if filename.name == "__init__.py" else None,
        )

    def exec_module(self, module):
        filename, data = self.entries[module.__name__]
        require(Path(module.__file__) == filename)
        exec(compile(data, str(filename), "exec", dont_inherit=True), module.__dict__)


def main():
    here = checked(Path(__file__))
    if sys.argv[1:] == ["--manifest"]:
        require(here.parent.name == "scripts")
        root = here.parents[1]
        environment(root)
        print(json.dumps(snapshot(root)[0] | {"runtime": runtime_digest()}, sort_keys=True))
        return 0
    require(len(sys.argv) == 1 and here.parent.name == "Resources")
    expected = json.loads(checked(here.with_name("worker.json")).read_bytes())
    root = Path(expected["root"])
    environment(root)
    manifest, sources = snapshot(root)
    require(expected == manifest | {"runtime": runtime_digest()})
    finder = PinnedSources(root, sources)
    sys.meta_path.insert(0, finder)
    from friday import worker
    require(all(sys.modules[name].__loader__ is finder for name in MODULES))
    helper = checked(here.parents[1] / "Helpers/FridayLaunch")
    return worker.main(root, helper, hashlib.sha256(helper.read_bytes()).hexdigest())


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        # No environment details, paths, IPC contents or tracebacks on either pipe.
        raise SystemExit(3) from None
