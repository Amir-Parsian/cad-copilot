"""``cad-copilot install-freecad`` and the app's offer to get FreeCAD: no network, nothing big downloaded."""

import hashlib
import io
import os
import shutil
import subprocess

import pytest

from cad_copilot import cli
from cad_copilot.desktop import freecad, install_freecad, launcher
from cad_copilot.desktop.install_freecad import Asset, InstallError, Release, Target

posix_only = pytest.mark.skipif(os.name == "nt", reason="uses executable scripts")

# The files of FreeCAD's releases, named as FreeCAD's release scripts name them
# (package/bundle/*/create_bundle.sh at tag 26.3), and as 1.0.2 named them.
NAMES_26 = [
    "FreeCAD_26.3-Linux-aarch64.AppImage", "FreeCAD_26.3-Linux-aarch64.AppImage.zsync",
    "FreeCAD_26.3-Linux-x86_64.AppImage", "FreeCAD_26.3-Linux-x86_64.AppImage.zsync",
    "FreeCAD_26.3-macOS10-x86_64.dmg", "FreeCAD_26.3-macOS11-arm64.dmg", "FreeCAD_26.3-macOS15-arm64.dmg",
    "FreeCAD_26.3-Windows-x86_64.7z", "FreeCAD_26.3-Windows-x86_64-installer.exe", "freecad_source_26.3.tar.gz",
]
NAMES_10 = [
    "FreeCAD_1.0.2-conda-Linux-aarch64-py311.AppImage", "FreeCAD_1.0.2-conda-Linux-x86_64-py311.AppImage",
    "FreeCAD_1.0.2-conda-Linux-x86_64-py311.AppImage-SHA256.txt", "FreeCAD_1.0.2-conda-macOS-arm64-py311.dmg",
    "FreeCAD_1.0.2-conda-macOS-x86_64-py311.dmg", "FreeCAD_1.0.2-conda-Windows-x86_64-installer-1.exe",
    "FreeCAD_1.0.2-conda-Windows-x86_64-py311.7z",
]


def assets(names):
    return [Asset(n, "https://github.com/FreeCAD/FreeCAD/releases/download/x/" + n, 100) for n in names]


@pytest.mark.parametrize("target, expected_26, expected_10", [
    (Target("linux", "x86_64"), "FreeCAD_26.3-Linux-x86_64.AppImage", "FreeCAD_1.0.2-conda-Linux-x86_64-py311.AppImage"),
    (Target("linux", "aarch64"), "FreeCAD_26.3-Linux-aarch64.AppImage",
     "FreeCAD_1.0.2-conda-Linux-aarch64-py311.AppImage"),
    (Target("darwin", "arm64", 15), "FreeCAD_26.3-macOS15-arm64.dmg", "FreeCAD_1.0.2-conda-macOS-arm64-py311.dmg"),
    (Target("darwin", "arm64", 14), "FreeCAD_26.3-macOS11-arm64.dmg", "FreeCAD_1.0.2-conda-macOS-arm64-py311.dmg"),
    (Target("darwin", "x86_64", 13), "FreeCAD_26.3-macOS10-x86_64.dmg", "FreeCAD_1.0.2-conda-macOS-x86_64-py311.dmg"),
    (Target("windows", "x86_64"), "FreeCAD_26.3-Windows-x86_64-installer.exe",
     "FreeCAD_1.0.2-conda-Windows-x86_64-installer-1.exe"),
    (Target("windows", "arm64"), "FreeCAD_26.3-Windows-x86_64-installer.exe",
     "FreeCAD_1.0.2-conda-Windows-x86_64-installer-1.exe"),  # runs emulated
])
def test_the_right_file_for_each_computer(target, expected_26, expected_10):
    assert install_freecad.pick_asset(assets(NAMES_26), target).name == expected_26
    assert install_freecad.pick_asset(assets(NAMES_10), target).name == expected_10


def test_no_file_for_this_computer():
    assert install_freecad.pick_asset(assets(NAMES_26), Target("linux", "riscv64")) is None
    assert install_freecad.pick_asset(assets(NAMES_26), Target("darwin", "arm64", 10)) is None
    with pytest.raises(InstallError, match="no download for Linux riscv64"):
        install_freecad.choose(Release("26.3", "https://page", assets(NAMES_26)), Target("linux", "riscv64"))


def test_this_computer(monkeypatch):
    monkeypatch.setattr(install_freecad.platform_module, "machine", lambda: "AMD64")
    monkeypatch.setattr(install_freecad.sys, "platform", "win32")
    assert install_freecad.this_computer() == Target("windows", "x86_64")
    monkeypatch.setattr(install_freecad.platform_module, "machine", lambda: "arm64")
    monkeypatch.setattr(install_freecad.sys, "platform", "darwin")
    monkeypatch.setattr(install_freecad.platform_module, "mac_ver", lambda: ("14.6.1", ("", "", ""), "arm64"))
    assert install_freecad.this_computer() == Target("darwin", "arm64", 14)
    monkeypatch.setattr(install_freecad.sys, "platform", "linux")
    assert install_freecad.this_computer() == Target("linux", "aarch64")


def test_release_from_github():
    urls = []

    def fetch(url):
        urls.append(url)
        return {"tag_name": "26.3", "html_url": "https://github.com/FreeCAD/FreeCAD/releases/tag/26.3", "assets": [
            {"name": "FreeCAD_26.3-Linux-x86_64.AppImage", "size": 812, "digest": "sha256:" + "AB" * 32,
             "browser_download_url": "https://github.com/FreeCAD/FreeCAD/releases/download/26.3/x.AppImage"},
            {"name": "no-url"}, "junk"]}

    release = install_freecad.fetch_release(fetch=fetch)
    assert urls == [install_freecad.RELEASES_API + "/latest"]
    assert release.tag == "26.3" and len(release.assets) == 1
    assert release.assets[0].sha256 == "ab" * 32 and release.assets[0].size == 812
    install_freecad.fetch_release("1.0.2", fetch=fetch)
    assert urls[-1] == install_freecad.RELEASES_API + "/tags/1.0.2"
    with pytest.raises(InstallError):
        install_freecad.fetch_release(fetch=lambda url: {"message": "Not Found"})


class Response(io.BytesIO):
    pass


def served(data, seen=None):
    def opener(url):
        if seen is not None:
            seen.append(url)
        return Response(data)
    return opener


def test_download_is_checked(tmp_path):
    data = b"FreeCAD" * 1000
    good = Asset("FreeCAD.AppImage", "https://x/FreeCAD.AppImage", len(data), hashlib.sha256(data).hexdigest())
    dest = str(tmp_path / "dl" / "FreeCAD.AppImage")
    seen = []
    assert install_freecad.download(good, dest, served(data, seen)) == dest
    assert open(dest, "rb").read() == data and seen == [good.url]
    install_freecad.download(good, dest, served(data, seen))  # already there: not downloaded again
    assert seen == [good.url]

    for asset, sent, why in (
            (Asset("a", "u", len(data), "00" * 32), data, "damaged"),
            (Asset("b", "u", len(data) + 5), data, "stopped early")):
        with pytest.raises(InstallError, match=why):
            install_freecad.download(asset, str(tmp_path / asset.name), served(sent))
        assert os.listdir(str(tmp_path)) == ["dl"]  # nothing half-done is left

    def broken(url):
        raise OSError("connection reset")
    with pytest.raises(InstallError, match="connection reset"):
        install_freecad.download(Asset("c", "u", 9), str(tmp_path / "c"), broken)


def release_with(name, data):
    return Release("26.3", "https://page", [Asset(name, "https://x/" + name, len(data), hashlib.sha256(data).hexdigest())])


@posix_only
def test_linux_keeps_the_appimage_where_the_app_finds_it(tmp_path, monkeypatch):
    monkeypatch.setattr(freecad, "_importable", lambda: False)
    data = b"#!/bin/sh\nexit 0\n"
    name = "FreeCAD_26.3-Linux-x86_64.AppImage"
    environ = {"XDG_DATA_HOME": str(tmp_path / "share"), "PATH": ""}
    where = install_freecad.install(target=Target("linux", "x86_64"), release=release_with(name, data),
                                    opener=served(data), extract=False, environ=environ)
    assert where == os.path.join(freecad.downloads_dir("linux", environ), name)
    assert os.access(where, os.X_OK)
    found = freecad.candidates(environ=environ, platform="linux")
    assert [where, "-c"] in [e.command for e in found]


@posix_only
def test_linux_without_fuse_unpacks_the_appimage(tmp_path, monkeypatch):
    monkeypatch.setattr(freecad, "_importable", lambda: False)
    monkeypatch.setattr(install_freecad, "can_mount_appimages", lambda: False)
    name = "FreeCAD_26.3-Linux-x86_64.AppImage"
    environ = {"XDG_DATA_HOME": str(tmp_path / "share"), "PATH": ""}
    calls = []

    def run(cmd, cwd=None, **kw):  # what --appimage-extract does
        calls.append(cmd)
        assert cmd[1:] == ["--appimage-extract"]
        for rel in ("AppRun", "usr/bin/freecadcmd", "usr/bin/freecad"):
            path = os.path.join(cwd, "squashfs-root", rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as fh:
                fh.write("#!/bin/sh\n")
            os.chmod(path, 0o755)
        return subprocess.CompletedProcess(cmd, 0, None, b"")

    where = install_freecad.install(target=Target("linux", "x86_64"), release=release_with(name, b"image"),
                                    opener=served(b"image"), run=run, environ=environ)
    folder = os.path.join(freecad.downloads_dir("linux", environ), "FreeCAD_26.3-Linux-x86_64")
    assert where == folder and os.listdir(os.path.dirname(folder)) == ["FreeCAD_26.3-Linux-x86_64"]
    found = [e for e in freecad.candidates(environ=environ, platform="linux") if e.command[0].startswith(folder)]
    # AppRun sets up the AppImage's environment, then runs freecadcmd
    assert found[0].command == [os.path.join(folder, "AppRun"), "freecadcmd"]
    assert [os.path.join(folder, "usr", "bin", "freecadcmd")] in [e.command for e in found]

    # again: nothing to do
    assert install_freecad.install(target=Target("linux", "x86_64"), release=release_with(name, b"image"),
                                   opener=served(b"never"), run=run, environ=environ) == folder
    assert len(calls) == 1


@posix_only
def test_macos_copies_the_app_to_the_users_applications(tmp_path):
    calls = []

    def run(cmd, **kw):
        calls.append(cmd[:2])
        if cmd[:2] == ["hdiutil", "attach"]:
            mount = cmd[cmd.index("-mountpoint") + 1]
            os.makedirs(os.path.join(mount, "FreeCAD.app", "Contents", "Resources", "bin"))
            os.symlink("/Applications", os.path.join(mount, "Applications"))
        elif cmd[0] == "ditto":
            shutil.copytree(cmd[1], cmd[2], symlinks=True)
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    home = str(tmp_path / "home")
    where = install_freecad.install(target=Target("darwin", "arm64", 15), home=home,
                                    release=release_with("FreeCAD_26.3-macOS15-arm64.dmg", b"dmg"),
                                    opener=served(b"dmg"), run=run, folder=str(tmp_path / "dl"), environ={})
    assert where == os.path.join(home, "Applications", "FreeCAD 26.3.app")
    assert os.path.isdir(os.path.join(where, "Contents", "Resources", "bin"))
    assert calls == [["hdiutil", "attach"], ["ditto", calls[1][1]], ["hdiutil", "detach"]]
    assert os.listdir(str(tmp_path / "dl")) == []  # the disk image is removed
    assert sorted(os.listdir(os.path.join(home, "Applications"))) == ["FreeCAD 26.3.app"]


def test_windows_runs_the_installer_for_this_user_without_elevation(tmp_path):
    seen = {}

    def run(cmd, env=None, **kw):
        seen["cmd"], seen["env"] = cmd, env
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    environ = {"LOCALAPPDATA": str(tmp_path / "local")}
    name = "FreeCAD_26.3-Windows-x86_64-installer.exe"
    where = install_freecad.install(target=Target("windows", "x86_64"), release=release_with(name, b"MZ"),
                                    opener=served(b"MZ"), run=run, environ=environ)
    installer = os.path.join(str(tmp_path / "local"), "cad-copilot", "freecad", name)
    assert seen["cmd"] == [installer, "/S", "/CurrentUser"] and seen["env"]["__COMPAT_LAYER"] == "RunAsInvoker"
    assert where == os.path.join(str(tmp_path / "local"), "Programs") and not os.path.exists(installer)

    def failing(cmd, env=None, **kw):
        return subprocess.CompletedProcess(cmd, 2, b"", b"")
    with pytest.raises(InstallError, match="exit code 2"):
        install_freecad.install(target=Target("windows", "x86_64"), release=release_with(name, b"MZ"),
                                opener=served(b"MZ"), run=failing, environ=environ)


def test_dry_run_downloads_nothing(tmp_path, capsys):
    def opener(url):
        raise AssertionError("downloaded")
    name = "FreeCAD_26.3-Linux-x86_64.AppImage"
    assert install_freecad.install(target=Target("linux", "x86_64"), release=release_with(name, b"x"),
                                   opener=opener, dry_run=True, folder=str(tmp_path), extract=False) is None
    out = capsys.readouterr().out
    assert "FreeCAD 26.3 for Linux x86_64: " + name in out and str(tmp_path) in out
    assert os.listdir(str(tmp_path)) == []


def test_the_command(monkeypatch, capsys):
    found = []
    monkeypatch.setattr(install_freecad, "found_engines", lambda: list(found))
    installs = []
    monkeypatch.setattr(install_freecad, "install", lambda *a: installs.append(a) or "/x/FreeCAD")

    assert cli.main(["install-freecad", "--status"]) == 1
    assert "not found" in capsys.readouterr().out
    assert cli.main(["install-freecad", "--if-missing", "--version", "1.0.2", "--extract"]) == 0
    assert installs == [("1.0.2", None, True, False)]
    assert "FreeCAD is installed: /x/FreeCAD" in capsys.readouterr().out

    found.append(freecad.Engine(["/usr/bin/freecadcmd"], "/usr/bin/freecadcmd", "on PATH"))
    assert cli.main(["install-freecad", "--status"]) == 0
    assert cli.main(["install-freecad", "--if-missing"]) == 0
    assert len(installs) == 1  # already there: nothing installed
    assert "FreeCAD found: /usr/bin/freecadcmd (on PATH)" in capsys.readouterr().out

    def fails(*a):
        raise InstallError("GitHub is down")
    monkeypatch.setattr(install_freecad, "install", fails)
    assert cli.main(["install-freecad"]) == 2
    assert "GitHub is down" in capsys.readouterr().err
    assert cli._default_to_app(["install-freecad"]) == ["install-freecad"]


def test_without_freecad_the_message_names_the_one_command():
    text = freecad.not_found_message(environ={})
    assert freecad.INSTALL_COMMAND in text and freecad.DOWNLOAD_URL in text


def test_the_app_offers_to_install_freecad_in_a_terminal(tmp_path, monkeypatch, capsys):
    engines = []
    monkeypatch.setattr(freecad, "candidates", lambda explicit=None, remembered=None, exclude=(): list(engines))
    monkeypatch.delenv(freecad.ENV_VAR, raising=False)
    release = Release("26.3", "https://page", assets(NAMES_26))
    monkeypatch.setattr(install_freecad, "fetch_release", lambda *a: release)
    monkeypatch.setattr(install_freecad, "this_computer", lambda: Target("linux", "x86_64"))
    installed = []

    def install(target=None, release=None):
        installed.append((target, release.tag))
    monkeypatch.setattr(install_freecad, "install", install)
    args = ["--config", str(tmp_path / "c.json"), "--data", str(tmp_path / "p"), "--window", "none"]

    # no terminal (a desktop shortcut, CI): no question, the message says what to do
    monkeypatch.setattr(launcher, "_interactive", lambda: False)
    assert launcher.main(args) == 2 and not installed
    assert freecad.INSTALL_COMMAND in capsys.readouterr().err

    # in a terminal: asked, with what would be downloaded
    monkeypatch.setattr(launcher, "_interactive", lambda: True)
    questions = []
    assert not launcher.offer_freecad_install(ask=lambda q: questions.append(q) or "n") and not installed
    assert "FreeCAD 26.3, FreeCAD_26.3-Linux-x86_64.AppImage (0 MB)" in questions[0]
    assert launcher.offer_freecad_install(ask=lambda q: "") and installed == [(Target("linux", "x86_64"), "26.3")]

    # ... and then the app goes on with the FreeCAD it installed
    monkeypatch.setattr(launcher, "offer_freecad_install", lambda: engines.append("new") or True)
    started = []
    monkeypatch.setattr(launcher, "start_engine", lambda found, *a, **kw: started.append(found) or (None, []))
    assert launcher.main(args) == 2 and started == [["new"]]
    # --check and --freecad never ask
    engines.clear()
    monkeypatch.setattr(launcher, "offer_freecad_install", lambda: pytest.fail("asked"))
    assert launcher.main(args + ["--check"]) == 2
    assert launcher.main(args + ["--freecad", str(tmp_path / "nowhere")]) == 2


def test_offer_reports_github_problems(monkeypatch, capsys):
    monkeypatch.setattr(launcher, "_interactive", lambda: True)
    monkeypatch.delenv(freecad.ENV_VAR, raising=False)

    def down(*a):
        raise InstallError("Could not reach GitHub")
    monkeypatch.setattr(install_freecad, "fetch_release", down)
    assert not launcher.offer_freecad_install(ask=lambda q: pytest.fail("asked"))
    assert "Could not reach GitHub" in capsys.readouterr().out

