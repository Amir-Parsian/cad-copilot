"""CAD Copilot - an AI CAD assistant with FreeCAD as its engine.

It runs as a desktop app of its own (FreeCAD in the background, without its
GUI), as an add-on inside FreeCAD, as a web server, from the command line and
as an MCP server. The package is split into layers that only depend downwards:

* ``cad_copilot.llm``    - provider-neutral chat/tool-use layer (Anthropic,
  OpenAI-compatible servers, Google Gemini) built on the Python standard
  library only, so it runs inside FreeCAD's bundled interpreter.
* ``cad_copilot.tools``  - the CAD tool registry and the FreeCAD tool set.
* ``cad_copilot.agent``  - the agent loop, prompts and document context.
* ``cad_copilot.gui``    - the Qt chat panel that lives inside FreeCAD.
* ``cad_copilot.web``    - the app's interface and its server: projects, CAD
  uploads and downloads, the 3D view, settings.
* ``cad_copilot.desktop`` - the desktop app: finds FreeCAD, runs it as the
  engine in the background and shows the interface in a window.
* ``cad_copilot.mcp``    - the MCP server, so MCP clients can use the CAD tools.
* ``cad_copilot.cli``    - a headless runner (FreeCADCmd / plain Python).

Nothing in this module imports FreeCAD, so the package can be imported (and
unit-tested) outside FreeCAD.
"""

import os

__version__ = "0.1.0a1"

PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
RESOURCES_DIR = os.path.join(PACKAGE_DIR, "resources")
ICON_PATH = os.path.join(RESOURCES_DIR, "icons", "copilot.svg")
