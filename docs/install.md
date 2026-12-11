# Installing CAD Copilot

CAD Copilot is a Python package that needs nothing but the Python standard library, plus FreeCAD as its
CAD engine. Everything below installs for the current user only and never needs administrator rights.

## The one-line installers

Linux and macOS:

```bash
curl -LsSf https://raw.githubusercontent.com/Amir-Parsian/cad-copilot/main/install.sh | sh
```

Windows (PowerShell):

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://raw.githubusercontent.com/Amir-Parsian/cad-copilot/main/install.ps1 | iex"
```

What they do, in order:

1. **Find a Python 3.8 or newer**: `$CAD_COPILOT_PYTHON`, then `python3`/`python` (`py -3` on Windows),
   then the Python inside a FreeCAD installation. With uv, no Python is needed: uv brings its own.
2. **Install CAD Copilot** the first way that works:
   - `pipx install cad-copilot` if pipx is installed;
   - `uv tool install cad-copilot` if uv is installed;
   - a private virtual environment in `~/.local/share/cad-copilot/app/venv`
     (`%LOCALAPPDATA%\cad-copilot\app\venv`);
   - without `venv`/`pip` (Debian and Ubuntu leave them out of the default Python): the package's files,
     downloaded from PyPI and checked against PyPI's SHA-256 digest, unpacked into
     `~/.local/share/cad-copilot/app/lib` and run by that Python. This also works with FreeCAD's Python.

   Until a release is on PyPI, a failed PyPI install falls back to the source on GitHub
   (`main.zip` of this repository).
3. **Put `cad-copilot` on your PATH**: pipx and uv use their own folder; otherwise the launchers
   `cad-copilot` and `cad-copilot-app` go to `~/.local/bin` (`%USERPROFILE%\.local\bin`). If that folder
   is not on your PATH, it is added to `~/.profile` (and `~/.bashrc`, `~/.zshrc` if you have them; on
   macOS `~/.zshrc` is created) or to your user PATH on Windows. On Windows, "CAD Copilot" is also added
   to the Start menu.
4. **Look for FreeCAD** (`cad-copilot install-freecad --status`). If none is found and you are at a
   terminal, it shows what it would download and asks. Yes installs FreeCAD:
   - Linux: `cad-copilot install-freecad` (the official AppImage, see below);
   - macOS: `brew install --cask freecad` if you have Homebrew, else `cad-copilot install-freecad`;
   - Windows: `winget install FreeCAD.FreeCAD` if you have winget, else `cad-copilot install-freecad`.

   Without a terminal (for example in a script), nothing is asked and FreeCAD is not installed unless
   `CAD_COPILOT_INSTALL_FREECAD=yes`.

Running an installer again upgrades CAD Copilot in place; it does not add PATH lines twice, and it never
replaces a `cad-copilot` launcher it did not write. The script is read completely before anything runs,
so a download cut short does nothing.

### Options

Set these environment variables before the command (for `curl ... | sh`, put them in front of `sh`:
`curl -LsSf .../install.sh | CAD_COPILOT_INSTALL_FREECAD=no sh`):

| Variable | Meaning |
|---|---|
| `CAD_COPILOT_SPEC` | what to install: a PyPI requirement (default `cad-copilot`, or for example `cad-copilot==0.2.0`), a wheel file, a source folder or a URL |
| `CAD_COPILOT_METHOD` | `pipx`, `uv`, `venv` or `files`; several, separated by spaces, are tried in order |
| `CAD_COPILOT_PYTHON` | the Python to use |
| `CAD_COPILOT_HOME` | folder for the private environment (default `~/.local/share/cad-copilot/app`) |
| `CAD_COPILOT_BIN_DIR` | folder for the launchers (default `~/.local/bin`) |
| `CAD_COPILOT_INSTALL_FREECAD` | `yes`, `no` or `ask` (default: ask at a terminal, otherwise no) |
| `CAD_COPILOT_NO_MODIFY_PATH` | `1` leaves your shell's startup files (or your Windows PATH) alone |

## pipx, uv or pip

```bash
pipx install cad-copilot          # or: uv tool install cad-copilot
pipx install "cad-copilot[window]"   # with pywebview, for a native window instead of a browser app window
pip install cad-copilot           # into an environment of your choice
```

Upgrade with `pipx upgrade cad-copilot` or `uv tool upgrade cad-copilot` (or run the installer again).

## FreeCAD: `cad-copilot install-freecad`

```bash
cad-copilot install-freecad             # the latest stable release
cad-copilot install-freecad --dry-run   # only say what would be downloaded, and where
cad-copilot install-freecad --status    # is a FreeCAD found? (exit status 0 or 1)
cad-copilot install-freecad --if-missing --version 1.0.2
```

It asks GitHub for FreeCAD's latest stable release (`api.github.com/repos/FreeCAD/FreeCAD/releases/latest`;
weekly builds and release candidates are skipped), picks the file for this computer and checks the
download against the size and SHA-256 digest GitHub lists for it. Then:

| System | File | Installed to |
|---|---|---|
| Linux (x86_64, aarch64) | `FreeCAD_<version>-Linux-<arch>.AppImage` | `~/.local/share/cad-copilot/freecad/` (`$XDG_DATA_HOME`); unpacked there into a folder when the computer cannot mount AppImages (no FUSE, as in most containers), or with `--extract` |
| macOS (Apple silicon, Intel) | `FreeCAD_<version>-macOS<N>-<arch>.dmg`, the build for the newest macOS yours runs | `~/Applications/FreeCAD <version>.app` |
| Windows | `FreeCAD_<version>-Windows-x86_64-installer.exe` | run silently for the current user only (`/S /CurrentUser`), normally into `%LOCALAPPDATA%\Programs` |

The desktop app looks in all of these places. If you start `cad-copilot` in a terminal and no FreeCAD
is found, it offers this download itself and then carries on; without a terminal (a desktop shortcut)
its message names the command. A FreeCAD release is several hundred MB; GitHub allows 60 anonymous API
requests an hour, which is plenty for this.

## Uninstalling

- pipx: `pipx uninstall cad-copilot`; uv: `uv tool uninstall cad-copilot`.
- The installer's own environment: delete `~/.local/share/cad-copilot/app` and the launchers
  `~/.local/bin/cad-copilot` and `cad-copilot-app` (on Windows `%LOCALAPPDATA%\cad-copilot\app`,
  `%USERPROFILE%\.local\bin\cad-copilot.cmd` and `cad-copilot-app.cmd`, and the Start menu entry), and
  the line marked `# added by the CAD Copilot installer` in your shell's startup files.
- FreeCAD installed by `cad-copilot install-freecad`: `~/.local/share/cad-copilot/freecad` on Linux,
  `~/Applications/FreeCAD <version>.app` on macOS, Settings → Apps on Windows.
- Your settings (`~/.config/cad-copilot`) and projects (`~/.local/share/cad-copilot/projects`) are kept
  unless you delete them.

## The benchmark

`cad-copilot bench` needs the task files in `bench/`, which are not part of the package: run it from a
clone of this repository (see [benchmark.md](benchmark.md)).
