"""Web app: create projects, upload CAD files, chat with the copilot and download the changed model.

Run it with FreeCAD's Python (FreeCAD does the CAD work on the server)::

    CAD_COPILOT_ARGS='serve --open' freecadcmd -c "import cad_copilot.cli as c; c.main()"
    FREECAD_LIB=/usr/lib/freecad/lib python -m cad_copilot serve

Layers: ``store`` (projects on disk, no FreeCAD), ``service`` (documents, agents and chat turns;
all FreeCAD work on one thread) and ``server`` (HTTP + the single-page UI in ``static/``, whose 3D
view, ``viewer.js``, draws the triangles from :mod:`cad_copilot.scene`).
"""
