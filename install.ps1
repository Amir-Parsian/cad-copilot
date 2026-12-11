# CAD Copilot installer for Windows. Installs for the current user only; needs no administrator rights.
#
#   powershell -ExecutionPolicy ByPass -c "irm https://raw.githubusercontent.com/Amir-Parsian/cad-copilot/main/install.ps1 | iex"
#
# It installs CAD Copilot with pipx or uv if you have one, otherwise into a private virtual environment
# (or, without venv/pip, as plain files run by your Python), puts `cad-copilot` on your PATH, adds
# "CAD Copilot" to the Start menu, then looks for FreeCAD and offers to install it if it is missing.
# Running it again upgrades in place.
#
# Settings, all optional (environment variables):
#   CAD_COPILOT_SPEC             what to install: a PyPI requirement (default: cad-copilot), a wheel file,
#                                a folder with the source, or a URL
#   CAD_COPILOT_METHOD           pipx, uv, venv or files (default: the first of pipx, uv, venv, files that works)
#   CAD_COPILOT_PYTHON           the Python to use (default: py -3, python 3.8+, else FreeCAD's own Python)
#   CAD_COPILOT_HOME             folder for the private environment (default: %LOCALAPPDATA%\cad-copilot\app)
#   CAD_COPILOT_BIN_DIR          folder for the launcher (default: %USERPROFILE%\.local\bin)
#   CAD_COPILOT_INSTALL_FREECAD  yes, no or ask (default: ask)
#   CAD_COPILOT_NO_MODIFY_PATH   set to 1 to leave your PATH alone

$ErrorActionPreference = 'Stop'

function Install-CadCopilot {
    # Native programs report through exit codes; Windows PowerShell 5.1 would turn their stderr into
    # terminating errors under 'Stop'. Real failures below are thrown explicitly.
    $ErrorActionPreference = 'Continue'
    $RepoUrl = 'https://github.com/Amir-Parsian/cad-copilot'
    $Marker = 'rem added by the CAD Copilot installer'

    function Say([string]$Text) { Write-Host $Text }
    function Step([string]$Text) { Write-Host ''; Write-Host "==> $Text" -ForegroundColor Cyan }
    function Warn([string]$Text) { Write-Warning $Text }
    function Have([string]$Name) { [bool](Get-Command $Name -ErrorAction SilentlyContinue) }

    function Test-Python([string]$Exe) {
        if (-not $Exe) { return $false }
        try {
            & $Exe -c 'import sys; sys.exit(sys.version_info < (3, 8))' *> $null
            return ($LASTEXITCODE -eq 0)
        } catch { return $false }
    }

    function Find-Python {
        if ($env:CAD_COPILOT_PYTHON) {
            if (-not (Test-Python $env:CAD_COPILOT_PYTHON)) { throw "CAD_COPILOT_PYTHON=$($env:CAD_COPILOT_PYTHON) is not a Python 3.8 or newer" }
            return $env:CAD_COPILOT_PYTHON
        }
        if (Have 'py') {
            try {
                $exe = & py -3 -c 'import sys; print(sys.executable)' 2> $null
                if ($LASTEXITCODE -eq 0 -and (Test-Python $exe)) { return $exe.Trim() }
            } catch { }
        }
        foreach ($name in 'python', 'python3') {
            $cmd = Get-Command $name -ErrorAction SilentlyContinue
            # The Microsoft Store's "python" alias opens the Store instead of running: Test-Python rejects it.
            if ($cmd -and (Test-Python $cmd.Source)) { return $cmd.Source }
        }
        # FreeCAD bundles a Python; the app is standard library only, so that one is enough.
        $places = @("$env:LOCALAPPDATA\Programs\FreeCAD*\bin\python.exe", "$env:ProgramFiles\FreeCAD*\bin\python.exe")
        foreach ($exe in (Get-Item $places -ErrorAction SilentlyContinue | Sort-Object FullName -Descending)) {
            if (Test-Python $exe.FullName) { Say "Using FreeCAD's own Python: $($exe.FullName)"; return $exe.FullName }
        }
        return $null
    }

    function Invoke-Native([string]$Exe, [string[]]$Arguments) {
        & $Exe @Arguments | Out-Host
        return $LASTEXITCODE
    }

    # ---- the ways to install -------------------------------------------------------------------

    function Install-Pipx([string]$Spec) {
        $a = @('install', '--force')
        if ($Python) { $a += @('--python', $Python) }
        Invoke-Native 'pipx' ($a + $Spec)
    }

    function Install-Uv([string]$Spec) {
        $a = @('tool', 'install', '--force')
        if ($Python) { $a += @('--python', $Python) }
        Invoke-Native 'uv' ($a + $Spec)
    }

    function Install-Venv([string]$Spec) {
        $venv = Join-Path $AppHome 'venv'
        $vpy = Join-Path $venv 'Scripts\python.exe'
        if (-not (Test-Python $vpy)) {
            if (Test-Path $venv) { Remove-Item -Recurse -Force $venv }
            & $Python -m venv $venv *> $null
            if ($LASTEXITCODE -ne 0) { if (Test-Path $venv) { Remove-Item -Recurse -Force $venv }; return 3 }
        }
        Invoke-Native $vpy @('-m', 'pip', 'install', '--upgrade', '--disable-pip-version-check', '--quiet', $Spec)
    }

    # The package is pure Python and needs only the standard library, so its files can simply be unpacked.
    function Install-Files([string]$Spec) {
        $code = @'
import hashlib, io, json, os, shutil, sys, urllib.request, zipfile

spec, lib = sys.argv[1], sys.argv[2]
if " @ " in spec:
    spec = spec.split(" @ ", 1)[1].strip()


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "cad-copilot-installer"})
    with urllib.request.urlopen(req, timeout=300) as resp:
        return resp.read()


def from_pypi(name):
    try:
        meta = json.loads(get("https://pypi.org/pypi/%s/json" % name).decode("utf-8"))
    except Exception as exc:
        raise SystemExit("%s could not be found on PyPI: %s" % (name, exc))
    wheels = [u for u in meta["urls"] if u["packagetype"] == "bdist_wheel" and u["filename"].endswith("-none-any.whl")]
    if not wheels:
        raise SystemExit("no wheel of %s on PyPI" % name)
    data = get(wheels[0]["url"])
    if hashlib.sha256(data).hexdigest() != wheels[0]["digests"]["sha256"]:
        raise SystemExit("the download from PyPI is damaged; run the installer again")
    return data


new = lib + ".new"
shutil.rmtree(new, ignore_errors=True)
if os.path.isdir(spec):
    shutil.copytree(os.path.join(spec, "cad_copilot"), os.path.join(new, "cad_copilot"),
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
else:
    if os.path.isfile(spec):
        with open(spec, "rb") as fh:
            data = fh.read()
    elif "://" in spec:
        data = get(spec)
    elif spec.startswith("git+"):
        raise SystemExit("git sources need pip; give a wheel or .zip URL")
    else:
        data = from_pypi(spec.split("==")[0].strip())
    found = 0
    with zipfile.ZipFile(io.BytesIO(data)) as zf:  # a wheel, or a source archive with one top folder
        for name in zf.namelist():
            parts = name.split("/")
            if name.endswith("/") or ".." in parts or "cad_copilot" not in parts[:2] or "__pycache__" in parts:
                continue
            target = os.path.join(new, *parts[parts.index("cad_copilot"):])
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as out:
                out.write(zf.read(name))
            found += 1
    if not found:
        raise SystemExit("%s holds no cad_copilot package" % spec)
shutil.rmtree(lib, ignore_errors=True)
os.rename(new, lib)
'@
        New-Item -ItemType Directory -Force -Path $AppHome | Out-Null
        $script = Join-Path $AppHome 'unpack.py'
        Set-Content -Path $script -Value $code -Encoding ASCII
        Invoke-Native $Python @($script, $Spec, (Join-Path $AppHome 'lib'))
    }

    # ---- launchers, PATH and the Start menu ----------------------------------------------------

    function Write-Shim([string]$Path, [string]$Body) {
        if ((Test-Path $Path) -and -not (Select-String -Path $Path -Pattern $Marker -SimpleMatch -Quiet)) {
            Warn "$Path exists and was not made by this installer; leaving it alone"
            return
        }
        Set-Content -Path $Path -Value "@echo off`r`n$Marker`r`n$Body" -Encoding ASCII
    }

    function Write-Launchers([string]$Method) {
        New-Item -ItemType Directory -Force -Path $BinDir | Out-Null
        if ($Method -eq 'venv') {
            $scripts = Join-Path $AppHome 'venv\Scripts'
            Write-Shim (Join-Path $BinDir 'cad-copilot.cmd') "`"$scripts\cad-copilot.exe`" %*"
            Write-Shim (Join-Path $BinDir 'cad-copilot-app.cmd') "start `"`" `"$scripts\cad-copilot-app.exe`" %*"
            return @{ App = (Join-Path $BinDir 'cad-copilot.cmd'); Gui = "$scripts\cad-copilot-app.exe"; GuiArgs = '' }
        }
        $lib = Join-Path $AppHome 'lib'
        $pythonw = Join-Path (Split-Path $Python) 'pythonw.exe'
        if (-not (Test-Path $pythonw)) { $pythonw = $Python }
        Write-Shim (Join-Path $BinDir 'cad-copilot.cmd') "set `"PYTHONPATH=$lib;%PYTHONPATH%`"`r`n`"$Python`" -m cad_copilot %*"
        Write-Shim (Join-Path $BinDir 'cad-copilot-app.cmd') "set `"PYTHONPATH=$lib;%PYTHONPATH%`"`r`nstart `"`" `"$pythonw`" -m cad_copilot.desktop.launcher %*"
        # a shortcut cannot set PYTHONPATH, so the Start menu entry puts the folder on sys.path itself
        $guiArgs = "-c `"import sys; sys.path.insert(0, r'$lib'); from cad_copilot.desktop.launcher import main; sys.exit(main())`""
        return @{ App = (Join-Path $BinDir 'cad-copilot.cmd'); Gui = $pythonw; GuiArgs = $guiArgs }
    }

    function Add-ToPath([string]$Dir) {
        $user = [Environment]::GetEnvironmentVariable('Path', 'User')
        $parts = @($user -split ';' | Where-Object { $_ })
        if (-not ($env:Path -split ';' | Where-Object { $_ -eq $Dir })) { $env:Path = "$Dir;$env:Path" }
        if ($parts -contains $Dir) { return }
        if ($env:CAD_COPILOT_NO_MODIFY_PATH -eq '1') { Say "Add $Dir to your PATH to start CAD Copilot by name."; return }
        [Environment]::SetEnvironmentVariable('Path', (@($Dir) + $parts) -join ';', 'User')
        Say "Added $Dir to your PATH (new terminals will have it)."
    }

    function Add-StartMenu([string]$Target, [string]$Arguments) {
        if (-not $Target -or -not (Test-Path $Target)) { return }
        try {
            $programs = [Environment]::GetFolderPath('Programs')
            $shell = New-Object -ComObject WScript.Shell
            $link = $shell.CreateShortcut((Join-Path $programs 'CAD Copilot.lnk'))
            $link.TargetPath = $Target
            $link.Arguments = $Arguments
            $link.Description = 'CAD Copilot: an AI CAD copilot with FreeCAD as its engine'
            $link.Save()
            Say 'Added CAD Copilot to the Start menu.'
        } catch { Warn "The Start menu shortcut was not created: $_" }
    }

    # ---- FreeCAD -------------------------------------------------------------------------------

    function Install-FreeCAD([string]$App) {
        $found = & $App install-freecad --status 2> $null
        if ($LASTEXITCODE -eq 0) { Say $found; return }
        $choice = if ($env:CAD_COPILOT_INSTALL_FREECAD) { $env:CAD_COPILOT_INSTALL_FREECAD } else { 'ask' }
        if ($choice -eq 'ask') {
            if ([Environment]::UserInteractive -and -not [Console]::IsInputRedirected) {
                Say 'CAD Copilot uses FreeCAD (free, open source) as its CAD engine, and none was found.'
                if (Have 'winget') {
                    Say 'It can be installed with winget (FreeCAD.FreeCAD).'
                } else {
                    & $App install-freecad --dry-run
                    if ($LASTEXITCODE -ne 0) { Say 'Install FreeCAD later with: cad-copilot install-freecad'; return }
                }
                $answer = Read-Host 'Install FreeCAD now? [Y/n]'
                $choice = if ($answer -match '^(|y|yes)$') { 'yes' } else { 'no' }
            } else { $choice = 'no' }
        }
        if ($choice -ne 'yes') {
            Say 'FreeCAD was not found. Install it later with one command:'
            Say '    cad-copilot install-freecad'
            Say 'or from https://www.freecad.org/downloads.php'
            return
        }
        if (Have 'winget') {
            & winget install --id FreeCAD.FreeCAD --exact --accept-package-agreements --accept-source-agreements
            if ($LASTEXITCODE -eq 0) { return }
            Warn 'winget did not install FreeCAD; downloading the official release instead.'
        }
        & $App install-freecad
        if ($LASTEXITCODE -ne 0) { Warn 'FreeCAD was not installed; run: cad-copilot install-freecad' }
    }

    # ---- main ----------------------------------------------------------------------------------

    $Spec = if ($env:CAD_COPILOT_SPEC) { $env:CAD_COPILOT_SPEC } else { 'cad-copilot' }
    # Until a release is on PyPI, the default falls back to the source on GitHub.
    $Fallback = ''
    if (-not $env:CAD_COPILOT_SPEC) {
        $Fallback = if ($env:CAD_COPILOT_FALLBACK_SPEC) { $env:CAD_COPILOT_FALLBACK_SPEC } else { "cad-copilot @ $RepoUrl/archive/refs/heads/main.zip" }
    }
    $AppHome = if ($env:CAD_COPILOT_HOME) { $env:CAD_COPILOT_HOME } else { Join-Path $env:LOCALAPPDATA 'cad-copilot\app' }
    $BinDir = if ($env:CAD_COPILOT_BIN_DIR) { $env:CAD_COPILOT_BIN_DIR } else { Join-Path $env:USERPROFILE '.local\bin' }

    $Python = Find-Python
    $methods = @()
    if ($env:CAD_COPILOT_METHOD) { $methods = @($env:CAD_COPILOT_METHOD -split '[ ,]+' | Where-Object { $_ }) }
    else {
        if (Have 'pipx') { $methods += 'pipx' }
        if (Have 'uv') { $methods += 'uv' }
        if ($Python) { $methods += @('venv', 'files') }
    }
    if (-not $methods) {
        throw 'No Python 3.8 or newer was found. Install Python (https://www.python.org/downloads/, or: winget install Python.Python.3.12) or uv (https://docs.astral.sh/uv/), or FreeCAD, then run this again.'
    }

    Step "Installing CAD Copilot ($Spec)"
    $launch = $null
    foreach ($method in $methods) {
        if ($method -notin 'pipx', 'uv', 'venv', 'files') { throw 'CAD_COPILOT_METHOD must be pipx, uv, venv or files' }
        if ($method -in 'venv', 'files' -and -not $Python) { Warn "$method needs a Python 3.8 or newer"; continue }
        Say "with $method ..."
        $status = switch ($method) { 'pipx' { Install-Pipx $Spec } 'uv' { Install-Uv $Spec } 'venv' { Install-Venv $Spec } 'files' { Install-Files $Spec } }
        $status = @($status)[-1]
        if ($status -ne 0 -and $status -ne 3 -and $Fallback) {
            Say "$Spec is not available from PyPI here; installing from $RepoUrl instead"
            $spec2 = if ($method -eq 'pipx') { ($Fallback -split ' @ ', 2)[-1] } else { $Fallback }
            $status = switch ($method) { 'pipx' { Install-Pipx $spec2 } 'uv' { Install-Uv $spec2 } 'venv' { Install-Venv $spec2 } 'files' { Install-Files $spec2 } }
            $status = @($status)[-1]
        }
        if ($status -eq 0) {
            switch ($method) {
                'pipx' {
                    $bin = if ($env:PIPX_BIN_DIR) { $env:PIPX_BIN_DIR } else { Join-Path $env:USERPROFILE '.local\bin' }
                    $launch = @{ App = (Join-Path $bin 'cad-copilot.exe'); Gui = (Join-Path $bin 'cad-copilot-app.exe'); GuiArgs = '' }
                }
                'uv' {
                    $bin = (& uv tool dir --bin).Trim()
                    $launch = @{ App = (Join-Path $bin 'cad-copilot.exe'); Gui = (Join-Path $bin 'cad-copilot-app.exe'); GuiArgs = '' }
                }
                default { $launch = Write-Launchers $method }
            }
            Add-ToPath (Split-Path $launch.App)
            break
        }
        Warn "installing with $method did not work; trying the next way"
    }
    if (-not $launch -or -not (Test-Path $launch.App)) { throw "CAD Copilot could not be installed (tried: $($methods -join ', '))" }
    & $launch.App --version
    Add-StartMenu $launch.Gui $launch.GuiArgs

    Step 'Looking for FreeCAD'
    Install-FreeCAD $launch.App

    Step 'Done'
    Say 'Start CAD Copilot from the Start menu, or in a new terminal with:  cad-copilot'
    Say 'On first start, add a model and its API key under Settings.'
}

Install-CadCopilot
