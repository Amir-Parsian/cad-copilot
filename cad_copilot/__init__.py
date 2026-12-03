"""CAD Copilot - an AI assistant harness for FreeCAD.

The package is split into layers that only depend downwards:

* ``cad_copilot.llm``    - provider-neutral chat/tool-use layer (Anthropic,
  OpenAI-compatible servers, Google Gemini) built on the Python standard
  library only, so it runs inside FreeCAD's bundled interpreter.
* ``cad_copilot.tools``  - the CAD tool registry and the FreeCAD tool set.
* ``cad_copilot.agent``  - the agent loop, prompts and document context.
* ``cad_copilot.gui``    - the Qt chat panel that lives inside FreeCAD.
* ``cad_copilot.web``    - the web app: projects, CAD uploads and downloads.
* ``cad_copilot.mcp``    - the MCP server, so MCP clients can use the CAD tools.
* ``cad_copilot.cli``    - a headless runner (FreeCADCmd / plain Python).

Nothing in this module imports FreeCAD, so the package can be imported (and
unit-tested) outside FreeCAD.
"""

import os

__version__ = "0.1.0"

PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
RESOURCES_DIR = os.path.join(PACKAGE_DIR, "resources")
ICON_PATH = os.path.join(RESOURCES_DIR, "icons", "copilot.svg")
