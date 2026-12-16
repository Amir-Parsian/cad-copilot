"""The package on PyPI: what the wheel must hold for ``pip install openfillet`` to give a working app.

The wheel check builds a wheel with hatchling when it is installed, or checks the wheel named by
``$OPENFILLET_WHEEL`` (the release workflow sets it); otherwise it is skipped.
"""

import glob
import os
import re
import subprocess
import sys
import zipfile

import pytest

import openfillet

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGE = os.path.join(ROOT, "openfillet")


def pyproject():
    with open(os.path.join(ROOT, "pyproject.toml"), encoding="utf-8") as fh:
        return fh.read()


def package_files():
    """Every file of the package the app may need at run time, as paths inside the wheel."""
    out = set()
    for folder, dirs, files in os.walk(PACKAGE):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for name in files:
            if not name.endswith((".pyc", ".pyo")):
                out.add(os.path.relpath(os.path.join(folder, name), ROOT).replace(os.sep, "/"))
    return out


def tracked(paths):
    """Only the files git knows (a developer's stray files are not expected in a wheel)."""
    try:
        listed = subprocess.run(["git", "ls-files", "openfillet"], cwd=ROOT, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, universal_newlines=True, check=True).stdout.split()
    except (OSError, subprocess.CalledProcessError):
        return paths
    return paths & set(listed) if listed else paths


def test_version_and_entry_points_agree():
    text = pyproject()
    assert re.search(r'^version = "%s"$' % re.escape(openfillet.__version__), text, re.M), \
        "pyproject.toml and openfillet.__version__ disagree"
    assert 'openfillet = "openfillet.cli:main"' in text
    assert 'openfillet-app = "openfillet.desktop.launcher:main"' in text
    assert re.search(r"^dependencies = \[\]", text, re.M), "the app runs on the standard library alone"
    # the wheel takes the whole package folder, so new static files, icons and data need no listing
    assert 'packages = ["openfillet"]' in text and "only-include" not in text


def test_the_web_page_loads_only_files_that_exist():
    with open(os.path.join(PACKAGE, "web", "static", "index.html"), encoding="utf-8") as fh:
        page = fh.read()
    for name in re.findall(r'(?:src|href)="/static/([^"?#]+)"', page):
        assert os.path.isfile(os.path.join(PACKAGE, "web", "static", name)), name


def built_wheel(tmp_path):
    named = os.environ.get("OPENFILLET_WHEEL")
    if named:
        found = glob.glob(named)
        assert len(found) == 1, "OPENFILLET_WHEEL matches %r" % found
        return found[0]
    pytest.importorskip("hatchling")
    pytest.importorskip("hatch_fancy_pypi_readme")
    out = str(tmp_path / "dist")
    subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation", "-q", "-w", out,
                    ROOT], check=True)
    return glob.glob(os.path.join(out, "*.whl"))[0]


def test_the_wheel_holds_everything_the_app_needs(tmp_path):
    wheel = built_wheel(tmp_path)
    with zipfile.ZipFile(wheel) as zf:
        names = set(zf.namelist())
        info = [n for n in names if n.endswith(".dist-info/METADATA")]
        metadata = zf.read(info[0]).decode("utf-8")
        entry_points = zf.read(info[0].replace("METADATA", "entry_points.txt")).decode("utf-8")
    missing = sorted(tracked(package_files()) - names)
    assert not missing, "left out of the wheel: %s" % missing
    assert not [n for n in names if "__pycache__" in n or n.endswith(".pyc")]
    assert not [n for n in names if not n.startswith(("openfillet/", "openfillet-"))], "files outside the package"
    for must in ("openfillet/web/static/index.html", "openfillet/web/static/app.js",
                 "openfillet/resources/icons/copilot.svg", "openfillet/desktop/engine_boot.py",
                 # the built-in benchmark suite: "openfillet bench" works after a plain pip install
                 "openfillet/bench/suite/checks.py", "openfillet/bench/suite/tasks/box-basic.json",
                 "openfillet/bench/suite/solutions/box-basic.py", "openfillet/bench/suite/fixtures/block.step"):
        assert must in names
    assert "Version: %s" % openfillet.__version__ in metadata and "License-Expression: MIT" in metadata
    assert "Requires-Python: >=3.8" in metadata
    assert "](docs/" not in metadata, "relative links would be broken on PyPI"
    assert "openfillet = openfillet.cli:main" in entry_points
    assert "openfillet-app = openfillet.desktop.launcher:main" in entry_points
