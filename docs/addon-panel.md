# The FreeCAD panel: projects, ribbon, properties and search

The add-on's panel in FreeCAD has the same helpers as the desktop app: its projects, the command
ribbon, a properties list and Ctrl+K search. This page explains how each one works. The
[README](../README.md#inside-freecad-the-add-on) covers installing and setting up the panel.

## Projects

The add-on uses the desktop app's projects folder: `$CAD_COPILOT_DATA` if it is set, else
`~/.local/share/cad-copilot/projects` (`%LOCALAPPDATA%\cad-copilot\projects` on Windows). Each project is
a folder with `project.json`, `model.FCStd`, `conversation.json` and `files/`.

- **Open a project…** (in the **Projects** menu on the panel's project line, or in **☰**) lists the
  projects, newest first. Opening one opens its `model.FCStd` as a FreeCAD document, makes it active
  and loads its conversation into the panel. If the document is already open, the panel switches to
  it.
- **New project from this document…** asks for a name and saves the active document as the new
  project's `model.FCStd`. The conversation you had about the document goes with it.
- **Save project** saves the model and the conversation now. You rarely need it: the add-on saves both
  after every copilot turn, and the model after every ribbon command. When you close a project document, the add-on
  saves its conversation as well. It doesn't save the model then, because FreeCAD has already asked
  you whether to.
- A project file you open with **File → Open** is recognised as the project and gets its
  conversation.

**One conversation per document.** When you switch documents (tab, tree or **Projects**), the panel
switches to that document's conversation. Documents that are not in a project share one
conversation, as before. The copilot is told which project it is working in.
The desktop app can read the saved conversation: it shows the same messages, and you can continue
there.

**Locks.** A project that is open in a program has a `.lock.json` file in its folder (program,
process id, computer, time). The add-on removes its lock when you close the project's document; the
desktop app removes its locks when it stops. A
lock left by a program that crashed on this computer is ignored.

- If the desktop app has the project open, the add-on says so (which program, its process and since
  when) and asks before opening it in FreeCAD. You can still open it, but the two
  programs would overwrite each other's saves.
- If a project document opened with **File → Open** is locked by the desktop app, the panel opens it
  but warns you in the chat and doesn't save it as a project.
- While the add-on has a project open, the desktop app's requests that need its model are refused
  (HTTP 423) with a message that the project is open in FreeCAD and should be closed there first.

## Ribbon

The ribbon under the project line shows the commands for what you have selected in FreeCAD's 3D
view or tree. It shows the same commands as the desktop app's ribbon, without the view buttons:

| Selection | Commands |
|---|---|
| Edges of one part | Fillet, Chamfer |
| Faces of one part | Hole (one flat face: at the point you clicked, or its centre), Shell (the faces become openings) |
| A sketch | Extrude, Pocket (Pocket for sketches in a Body) |
| Anything | Material, Colour, Mass (solids), Delete, Measure (one or two things), Ask copilot |

**Ask copilot** offers requests about the selection, such as "Fillet these edges with the largest
radius that still works.", and writes the one you pick into the message box.

Commands that need values open a small dialog. It checks the values before running and remembers
them for next time. A command that can't apply to the selection is greyed out, and its tooltip says
why. Each command runs the same tool as the desktop app's button, with the same checks, as one
undo step named "Copilot: <tool>" in FreeCAD's **Edit → Undo**. At its next turn the copilot is told which ribbon commands you ran, so it knows what changed.

The command definitions and checks are in `cad_copilot/scene/ribbon.py`. The desktop app's
`POST …/command` runs through the same `prepare_command` and `execute_command`.
`web/static/ribbon.js` still builds the page's ribbon. `tests/test_ribbon.py` checks that its commands,
fields, defaults and messages match the Python module.

## Properties

**Properties** under the ribbon is a collapsed, read-only list of the selection's properties, built
by `scene/properties.py` like the desktop app's panel: the object's type, placement, dimensions,
and so on, or the measurements of a selected face or edge. Values set by an expression are
shown in italic. Click the header to open or close it. The add-on remembers whether it was open, and
computes nothing while it is closed.

## Search

**Ctrl+K** anywhere in FreeCAD (or the magnifier button, or **Tools → Copilot search (Ctrl+K)…**)
opens a search box. It searches:

- the ribbon commands for the current selection,
- things to ask the copilot (the desktop app's feature catalogue, `web/features.py`),
- the desktop app's projects,
- the objects in the active document (picking one selects it).

Matching forgives typos ("filet" finds Fillet) and word order. It uses the desktop app's matcher, which
`cad_copilot/web/search.py` ports from `web/static/search.js`. `tests/test_search.py` runs both on the
same queries (with Node.js, when it is installed) and checks that they rank the same.
Items you chose recently come first. If nothing matches, Enter writes your text into the message box.

Ctrl+K is an application shortcut set by the panel. It isn't listed in FreeCAD's
**Tools → Customize → Keyboard**, and it doesn't work while another dialog is open.

## Settings kept in FreeCAD

The ribbon's remembered values, the Properties open state and recent search items are stored in
FreeCAD's parameters under `BaseApp/Preferences/Mod/CadCopilot` (`RibbonValues`, `PropertiesOpen`,
`SearchRecent`).
