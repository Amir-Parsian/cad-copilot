"""Find a FreeCAD installation to use as the engine.

An :class:`Engine` is a command that runs a Python script inside FreeCAD
without its GUI. Three kinds of installation give one:

* FreeCAD's command-line program (``freecadcmd``, ``FreeCADCmd.exe``): ``freecadcmd script.py``;
* FreeCAD's GUI program or an AppImage, in console mode: ``FreeCAD -c script.py``;
* a Python that can ``import FreeCAD`` (conda, distribution packages): ``python script.py``.

:func:`candidates` lists what it finds, best first. Nothing is started here:
the launcher tries the candidates in order and keeps the first that works.
"""

from __future__ import annotations

import glob
import importlib.util
import os
import re
import sys
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

ENV_VAR = "OPENFILLET_FREECAD"
DOWNLOAD_URL = "https://www.freecad.org/downloads.php"
INSTALL_COMMAND = "openfillet install-freecad"

# Names on PATH: the command-line program first, then the GUI program (run with -c).
CMD_NAMES = ("freecadcmd", "FreeCADCmd", "freecad-cmd", "freecadcmd-daily", "freecad.cmd")
GUI_NAMES = ("freecad", "FreeCAD", "freecad-daily")

# Inside an installation folder, a macOS .app bundle or an unpacked AppImage.
_IN_FOLDER = (
    "Contents/Resources/bin/freecadcmd", "Contents/MacOS/FreeCADCmd", "bin/FreeCADCmd.exe", "bin/freecadcmd",
    "bin/FreeCADCmd", "FreeCADCmd.exe", "freecadcmd", "usr/bin/freecadcmd",
    "Contents/MacOS/FreeCAD", "bin/FreeCAD.exe", "bin/freecad", "bin/FreeCAD", "usr/bin/freecad",
)
_MODULE_FILES = ("FreeCAD.so", "FreeCAD.pyd")


@dataclass
class Engine:
    command: List[str]  # the script to run is appended
    label: str  # the program or folder, for messages
    source: str  # how it was found
    env: Dict[str, str] = field(default_factory=dict)

    def to_json(self) -> Dict[str, object]:
        return {"command": self.command, "label": self.label, "env": self.env}

    @classmethod
    def from_json(cls, data: object) -> Optional["Engine"]:
        if not isinstance(data, dict):
            return None
        command, env = data.get("command"), data.get("env") or {}
        if (not isinstance(command, list) or not command or not all(isinstance(c, str) for c in command)
                or not isinstance(env, dict) or not all(isinstance(v, str) for v in env.values())):
            return None
        return cls(list(command), str(data.get("label") or command[0]), "used last time", dict(env))


def _is_program(path: str) -> bool:
    return os.path.isfile(path) and os.access(path, os.X_OK)


def _as_on_disk(path: str) -> str:
    """``path`` with its last name spelled as its folder lists it. A disk that ignores case (macOS,
    Windows) answers to ``FreeCADCmd`` for a file called ``freecadcmd``; the program is shown, remembered
    and compared under the name it has."""
    folder, name = os.path.split(path)
    try:
        names = os.listdir(folder)
    except OSError:
        return path
    if name in names:
        return path
    alike = [n for n in names if n.lower() == name.lower()]
    return os.path.join(folder, alike[0]) if len(alike) == 1 else path


def _for_program(path: str, source: str) -> Engine:
    name = os.path.basename(path).lower()
    stem = name[:-4] if name.endswith(".exe") else name
    if stem.startswith("python"):
        return Engine([path], path, source)
    if "cmd" in stem and not stem.endswith(".appimage"):
        return Engine([path], path, source)
    return Engine([path, "-c"], path, source)  # the GUI program (or an AppImage) in console mode


def from_path(path: str, source: str) -> List[Engine]:
    """Engines for a path the user named: a FreeCAD program, an AppImage, a macOS app bundle, an
    installation folder, or the folder that holds FreeCAD's Python module."""
    path = _as_on_disk(os.path.abspath(os.path.expanduser(path)))
    if os.path.isdir(path):
        out = [_for_program(_as_on_disk(p), source)
               for p in (os.path.join(path, *rel.split("/")) for rel in _IN_FOLDER) if _is_program(p)]
        app_run = os.path.join(path, "AppRun")  # an extracted AppImage: AppRun sets up FreeCAD's environment
        if _is_program(app_run) and _is_program(os.path.join(path, "usr", "bin", "freecadcmd")):
            out.insert(0, Engine([app_run, "freecadcmd"], path, source))
        for sub in ("", "lib", os.path.join("usr", "lib")):
            folder = os.path.join(path, sub) if sub else path
            if any(os.path.isfile(os.path.join(folder, n)) for n in _MODULE_FILES) and sys.executable:
                out.append(Engine([sys.executable], folder, source, {"FREECAD_LIB": folder}))
        return _unique(out)
    if not os.path.isfile(path):
        return []
    out = []
    if "cmd" not in os.path.basename(path).lower():  # FreeCAD.exe given: prefer FreeCADCmd.exe beside it
        folder = os.path.dirname(path)
        for name in ("FreeCADCmd.exe", "FreeCADCmd", "freecadcmd"):
            sibling = os.path.join(folder, name)
            if _is_program(sibling) and not os.path.samefile(sibling, path):
                out.append(_for_program(_as_on_disk(sibling), source))
                break
    out.append(_for_program(path, source))
    return out


def _version_key(path: str) -> List[int]:
    return [int(n) for n in re.findall(r"\d+", os.path.basename(path))]


def _newest_first(paths: Iterable[str]) -> List[str]:
    return sorted(paths, key=_version_key, reverse=True)


def downloads_dir(platform: Optional[str] = None, environ: Optional[Mapping[str, str]] = None) -> str:
    """Where ``openfillet install-freecad`` keeps the FreeCAD it downloads (an AppImage on Linux)."""
    environ = os.environ if environ is None else environ
    platform = sys.platform if platform is None else platform
    home = os.path.expanduser("~")
    if platform.startswith("win"):
        base = environ.get("LOCALAPPDATA") or environ.get("APPDATA") or home
    else:
        base = environ.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")
    return os.path.join(base, "openfillet", "freecad")


def _standard_places(platform: str, environ: Mapping[str, str]) -> List[str]:
    """Programs and folders where FreeCAD is usually installed, newest version first."""
    home = os.path.expanduser("~")
    own = downloads_dir(platform, environ)
    former = os.path.join(os.path.dirname(os.path.dirname(own)), "cad-copilot", "freecad")  # before the rename
    places: List[str] = []
    for folder in (own, former):
        places += _newest_first(p for p in glob.glob(os.path.join(folder, "FreeCAD*"))
                                if not p.endswith((".part", ".dmg", ".exe", ".zsync")))
    if platform == "darwin":
        for base in ("/Applications", os.path.join(home, "Applications")):
            places += _newest_first(glob.glob(os.path.join(base, "FreeCAD*.app")))
    elif platform.startswith("win"):
        bases = [environ.get("ProgramFiles"), environ.get("ProgramW6432"), environ.get("ProgramFiles(x86)"),
                 os.path.join(environ.get("LOCALAPPDATA") or "", "Programs"), environ.get("LOCALAPPDATA")]
        for base in bases:
            if base and os.path.isdir(base):
                places += _newest_first(glob.glob(os.path.join(base, "FreeCAD*")))
    else:
        for folder in ("/usr/bin", "/usr/local/bin", "/snap/bin"):
            places += [os.path.join(folder, n) for n in CMD_NAMES + GUI_NAMES]
        places += _newest_first(glob.glob("/opt/[Ff]ree[Cc][Aa][Dd]*"))
        places.append(os.path.join(home, "squashfs-root"))
        images: List[str] = []
        for folder in ("Applications", os.path.join(".local", "bin"), "bin", "Downloads", "Desktop"):
            images += [p for p in glob.glob(os.path.join(home, folder, "*.AppImage"))
                       if "freecad" in os.path.basename(p).lower() and _is_program(p)]
        places += _newest_first(images)
    prefix = environ.get("CONDA_PREFIX")
    if prefix:
        places.append(prefix)
    return places


def _inside(path: str, folder: str) -> bool:
    path, folder = os.path.normcase(os.path.realpath(path)), os.path.normcase(os.path.realpath(folder))
    try:
        return os.path.commonpath([path, folder]) == folder
    except ValueError:  # e.g. on different drives
        return False


def _runnable(engine: Engine, exclude: Sequence[str] = ()) -> bool:
    """Only an absolute path to an existing program runs as FreeCAD (never a bare name or a relative path,
    which the system would look up in the current folder), and nothing inside ``exclude``: the projects
    folder can come from someone else, so a program (or FreeCAD library) in it is never run unasked."""
    program = engine.command[0]
    if not os.path.isabs(program) or not _is_program(program):
        return False
    return not any(_inside(p, folder) for p in [program] + list(engine.env.values()) for folder in exclude if folder)


def _remembered(engine: Engine) -> bool:
    """The engine that worked last time, as stored, has the shape :func:`from_path` gives one: a FreeCAD
    program (with ``-c`` for the GUI program), or a Python pointed at FreeCAD's library folder."""
    program, lib = engine.command[0], engine.env.get("FREECAD_LIB")
    if set(engine.env) - {"FREECAD_LIB"}:
        return False
    if lib is not None:
        return (engine.command == [program] and os.path.isabs(lib)
                and any(os.path.isfile(os.path.join(lib, n)) for n in _MODULE_FILES))
    return engine.command == _for_program(program, "").command


def _which(name: str, path: Optional[str], environ: Mapping[str, str], exclude: Sequence[str]) -> Optional[str]:
    """``shutil.which`` over the absolute folders on PATH only, and none inside ``exclude``: an empty or
    relative entry (and, on Windows, the current folder that ``shutil.which`` searches first) would find a
    program in whatever folder the app happens to be started from."""
    names = [name]
    if os.name == "nt":
        exts = [e for e in (environ.get("PATHEXT") or ".COM;.EXE;.BAT;.CMD").split(os.pathsep) if e]
        if not any(name.lower().endswith(e.lower()) for e in exts):
            names = [name + e for e in exts]
    for folder in (path or "").split(os.pathsep):
        if not folder or not os.path.isabs(folder) or any(_inside(folder, f) for f in exclude if f):
            continue
        for n in names:
            program = os.path.join(folder, n)
            if _is_program(program):
                return _as_on_disk(program)
    return None


def candidates(explicit: Optional[str] = None, remembered: Optional[Engine] = None,
               environ: Optional[Mapping[str, str]] = None, platform: Optional[str] = None,
               exclude: Sequence[str] = ()) -> List[Engine]:
    """Every FreeCAD found, in the order to try. ``explicit`` (the --freecad option) or
    ``$OPENFILLET_FREECAD`` narrow the search to that path alone. Nothing found inside a folder
    in ``exclude`` (the projects folder) is used, and only absolute paths to existing programs are."""
    environ = os.environ if environ is None else environ
    platform = sys.platform if platform is None else platform
    if explicit:
        return [e for e in from_path(explicit, "--freecad") if _runnable(e)]
    if environ.get(ENV_VAR):
        return [e for e in from_path(environ[ENV_VAR], "$" + ENV_VAR) if _runnable(e)]

    found: List[Engine] = []
    if remembered is not None and _remembered(remembered):
        found.append(remembered)
    path = environ.get("PATH")
    for names, how in ((CMD_NAMES, "on PATH"), (GUI_NAMES, "on PATH")):
        for name in names:
            program = _which(name, path, environ, exclude)
            if program:
                found.append(_for_program(program, how))
    # this Python can import FreeCAD (a conda environment, a distribution's python3 package)
    lib = environ.get("FREECAD_LIB") or environ.get("FREECAD_PATH")
    if lib and os.path.isdir(lib):
        found += from_path(lib, "$FREECAD_LIB")
    elif sys.executable and _importable():
        found.append(Engine([sys.executable], sys.executable, "this Python can import FreeCAD"))
    for place in _standard_places(platform, environ):
        found += from_path(place, "standard location")
    return _unique([e for e in found if _runnable(e, exclude)])


def _importable() -> bool:
    try:
        return importlib.util.find_spec("FreeCAD") is not None
    except (ImportError, ValueError):
        return False


def _same_file_key(program: str) -> Any:
    """What tells one program file from another. On a file system that ignores case (macOS, Windows)
    ``freecadcmd`` and ``FreeCADCmd`` are found as two names of one file."""
    if os.path.sep not in program:
        return program
    try:
        st = os.stat(program)
        if st.st_ino:
            return (st.st_dev, st.st_ino)
    except OSError:
        pass
    return os.path.normcase(os.path.realpath(program))


def _unique(engines: Sequence[Engine]) -> List[Engine]:
    seen, out = set(), []
    for e in engines:
        key = (_same_file_key(e.command[0]), tuple(e.command[1:]), tuple(sorted(e.env.items())))
        if key not in seen:
            seen.add(key)
            out.append(e)
    return out


def not_found_message(explicit: Optional[str] = None, environ: Optional[Mapping[str, str]] = None) -> str:
    environ = os.environ if environ is None else environ
    named = explicit or environ.get(ENV_VAR)
    if named:
        return ("No FreeCAD was found at %s.\nGive the FreeCAD program (freecadcmd, FreeCADCmd.exe, FreeCAD or an "
                "AppImage), its installation folder, or the macOS app bundle." % named)
    return ("OpenFillet uses FreeCAD as its CAD engine, and no FreeCAD installation was found.\n"
            "Get it with one command, which downloads FreeCAD's official release for this computer and\n"
            "installs it for you alone (no administrator rights needed):\n"
            "    %s\n"
            "or install FreeCAD (1.0 or newer is best) yourself from %s, then start OpenFillet again.\n"
            "If FreeCAD is installed in an unusual place, say where:\n"
            "    openfillet --freecad /path/to/FreeCAD\n"
            "or set the environment variable %s to that path." % (INSTALL_COMMAND, DOWNLOAD_URL, ENV_VAR))
