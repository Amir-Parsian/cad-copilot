"""MCP server: the CAD tools for MCP clients (Claude Desktop, Claude Code, Cursor, IDE agents, ...).

* :mod:`.server`  - the protocol (:class:`~.server.McpServer`), the stdio transport and the headless
  ``cad-copilot mcp`` runner.
* :mod:`.http`    - a Streamable HTTP endpoint, used by the FreeCAD GUI to let clients drive the open
  FreeCAD window.
* :mod:`.connect` - the connection file the GUI writes, and the stdio relay behind
  ``cad-copilot mcp --connect`` for clients that only launch stdio servers.

Standard library only; FreeCAD is imported lazily, so everything here can be unit-tested without it.
"""

from .server import McpServer, serve_stdio

__all__ = ["McpServer", "serve_stdio"]
