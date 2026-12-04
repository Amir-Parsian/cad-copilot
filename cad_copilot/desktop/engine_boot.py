"""Started by FreeCAD (``freecadcmd engine_boot.py``) to run CAD Copilot as the desktop app's engine.

FreeCAD runs this file as a script in its own Python, so nothing may depend on
how the file is named or imported. The desktop app passes everything through
the environment: ``CAD_COPILOT_ROOT`` (the folder that holds the
``cad_copilot`` package) and ``CAD_COPILOT_ENGINE_ARGS`` (the command line as
a JSON list). Without the latter this file does nothing.
"""

import json
import os
import sys


def _run() -> int:
    root = os.environ.get("CAD_COPILOT_ROOT")
    if root and root not in sys.path:
        sys.path.insert(0, root)
    try:
        from cad_copilot.cli import main

        return int(main(json.loads(os.environ["CAD_COPILOT_ENGINE_ARGS"])) or 0)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
    except KeyboardInterrupt:
        return 130
    except BaseException:
        import traceback

        traceback.print_exc()
        return 1


if "CAD_COPILOT_ENGINE_ARGS" in os.environ:
    _code = _run()
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.flush()
        except Exception:
            pass
    # Leave at once: after a script, freecadcmd would otherwise wait at its interactive prompt.
    os._exit(_code)
