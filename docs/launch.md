# Launch: repository metadata, release checklist and the name

Everything here is prepared for the repository owner. Nothing in this file has been applied: no command
below has been run, no setting changed, nothing published.

- [Repository metadata](#repository-metadata): description, website, topics and the `gh api` commands
- [Social preview](#social-preview)
- [Release checklist](#release-checklist)
- [Screenshots](#screenshots): how the README images are made and refreshed
- [The demo film](#the-demo-film): how `docs/demo/cad-copilot-demo.mp4` is made, and where to post it
- [The name](#the-name-cad-copilot-and-adam-cad-copilot): the collision with "Adam CAD Copilot", other
  similar names, five alternatives and a recommendation

## Repository metadata

The repository has no description, website or topics yet. Proposed:

**Description** (GitHub allows up to 350 characters; this is 215):

> AI copilot for mechanical CAD: describe a part in plain language and it builds real, editable geometry
> in FreeCAD. Desktop app, FreeCAD add-on, MCP server and CLI. Bring your own model: Claude, GPT, Gemini or
> local.

**Website**: none until there is something better than the README. After the first PyPI release, use the
PyPI page, `https://pypi.org/project/cad-copilot/`, which shows the install command and the version. (If
the project gets a documentation site or its own domain later, point it there.)

**Topics** (20, GitHub's maximum): `freecad`, `cad`, `ai`, `llm`, `copilot`, `ai-agent`,
`mechanical-engineering`, `3d-modeling`, `parametric-design`, `cad-automation`, `engineering-drawings`,
`techdraw`, `step`, `mcp`, `model-context-protocol`, `claude`, `openai`, `gemini`, `ollama`, `python`.

Commands, for the owner to run once (they change the live repository):

```bash
gh api -X PATCH repos/Amir-Parsian/cad-copilot \
  -f description='AI copilot for mechanical CAD: describe a part in plain language and it builds real, editable geometry in FreeCAD. Desktop app, FreeCAD add-on, MCP server and CLI. Bring your own model: Claude, GPT, Gemini or local.'

# after the package is on PyPI:
gh api -X PATCH repos/Amir-Parsian/cad-copilot -f homepage='https://pypi.org/project/cad-copilot/'

gh api -X PUT repos/Amir-Parsian/cad-copilot/topics --input - <<'EOF'
{"names": ["freecad", "cad", "ai", "llm", "copilot", "ai-agent", "mechanical-engineering", "3d-modeling",
           "parametric-design", "cad-automation", "engineering-drawings", "techdraw", "step", "mcp",
           "model-context-protocol", "claude", "openai", "gemini", "ollama", "python"]}
EOF

# check
gh api repos/Amir-Parsian/cad-copilot --jq '{description, homepage, topics}'
```

If the project is renamed (see [The name](#the-name-cad-copilot-and-adam-cad-copilot)), rename first,
because the description and topics carry over but `copilot` may no longer fit as a topic.

## Social preview

[`docs/images/social-preview.png`](images/social-preview.png) is 1280 × 640 (GitHub's recommended size,
under its 1 MB limit), made by the screenshot script from the real hero screenshot. GitHub has no API for
it: upload it in **Settings → General → Social preview → Edit → Upload an image**. Re-upload after
regenerating the screenshots.

## Release checklist

For 0.1.0, the first public release. Versions are in three places: `pyproject.toml`,
`cad_copilot/__init__.py` (`__version__`) and `package.xml` (`<version>` and `<date>`, which the FreeCAD
Addon Manager shows). They already say 0.1.0.

1. **Merge** the launch work and let CI pass on `main` (unit tests on Python 3.8 to 3.13, the FreeCAD
   1.0 and latest jobs with the benchmark replay, the MCP Inspector check and the GUI smoke test).
2. **Screenshots**: if the UI changed since they were made, regenerate them (see [Screenshots](#screenshots)),
   look at every image, and commit them. Upload the new social preview.
3. **Changelog**: in [`CHANGELOG.md`](../CHANGELOG.md), add what was merged since it was written to the 0.1.0
   section, replace "Unreleased" in the `[0.1.0]` heading with the release date, and leave an empty
   `[Unreleased]` section on top. Set `<date>` in `package.xml` to the same date.
4. **Release notes**: check [`docs/release-notes-0.1.0.md`](release-notes-0.1.0.md) against what is merged
   (the install lines depend on whether the PyPI release is ready) and remove its leading comment.
5. **PyPI**: the release workflow that builds the wheel and sdist and publishes them to PyPI is being added
   by the PyPI-packaging work (a separate change; see that workflow's header for its trigger and setup).
   Before the first tag, register the project on PyPI as a *pending trusted publisher* for this repository
   and that workflow, so no API token is needed. Optionally publish to TestPyPI first and
   `pip install --index-url https://test.pypi.org/simple/ cad-copilot` in a clean virtual environment.
6. **Tag** on the merged `main`:

   ```bash
   git switch main && git pull
   git tag -a v0.1.0 -m "CAD Copilot 0.1.0"
   git push origin v0.1.0
   ```

7. **GitHub release** (unless the release workflow creates it):

   ```bash
   gh release create v0.1.0 --title "CAD Copilot 0.1.0" --notes-file docs/release-notes-0.1.0.md --verify-tag
   ```

8. **Check the published package** in a clean environment: `pip install cad-copilot`, `cad-copilot --version`,
   `cad-copilot --check` with FreeCAD installed, and the add-on install from the Addon Manager's custom
   repository.
9. **Repository metadata**: run the commands under [Repository metadata](#repository-metadata), add the
   website once PyPI has the package, and uncomment the PyPI badge at the top of the README.
10. **The FreeCAD name**: the README and the demo film name FreeCAD as the engine, in plain text and without
    its logo, and the README says that CAD Copilot is not affiliated with or endorsed by the FreeCAD
    project. Check freecad.org (and the FreeCAD Project Association) for a trademark or branding policy, which
    could not be reached from the environment these documents were written in, and follow it.
11. **Optional, the owner's call**: list the add-on in FreeCAD's Addon Manager index (a pull request to
    [FreeCAD/FreeCAD-addons](https://github.com/FreeCAD/FreeCAD-addons)), and announce it (FreeCAD forum,
    r/FreeCAD, Show HN). Benchmark results from real models make a stronger announcement than claims; the
    **Benchmark** workflow produces them with the repository's API keys.

## Screenshots

The README images in [`docs/images/`](images/) are screenshots of the real app, not mock-ups.
[`tools/screenshots/make_screenshots.py`](../tools/screenshots/make_screenshots.py) starts the app's engine
the way the desktop app does (FreeCAD running `cad-copilot serve --managed`), drives the page in Chromium
with Playwright at device scale factor 2 (a new project, two requests, edges and a face picked with the
mouse, the ribbon's Fillet form, search), renders the drawing PDF that FreeCAD exported in that
conversation, runs the add-on's chat panel inside FreeCAD's own window under Xvfb, and writes palette PNGs,
an animated WebP and the social preview.

Only the model is scripted: [`tools/screenshots/demo_model.py`](../tools/screenshots/demo_model.py) answers
the two requests with fixed tool calls over the OpenAI-compatible protocol (reusing
`tests/scripted_model.py`), so no API key is needed and the images are reproducible. The tool calls are
real and FreeCAD builds the geometry; the token counts in the images are the scripted server's estimates.
The profile is named "Scripted demo" in the screenshots for that reason, and the README says so under
the hero image. `tests/freecad/test_readme_demo_freecad.py` runs the same conversation in CI, so a tool
change that breaks the demo fails there.

To refresh the images after UI changes (needs FreeCAD with its GUI, `xvfb-run`, Node.js with Playwright's
Chromium, Pillow and `pdftoppm`):

```bash
python3 tools/screenshots/make_screenshots.py                 # FreeCAD found as the desktop app finds it
python3 tools/screenshots/make_screenshots.py --freecad /path/to/freecadcmd --keep /tmp/shots
```

Look at every image before committing. They are kept small (palette PNGs, 30 to 200 KB each; the
animation about 220 KB); keep it that way.

## The demo film

[`docs/demo/cad-copilot-demo.mp4`](demo/cad-copilot-demo.mp4) (1920 × 1080, 1 min 48 s, about 7 MB, no
sound) is the one to post in an announcement, on the release page or in a talk;
[`docs/demo/poster.png`](demo/poster.png) is its preview image, and the README shows it linked to the
film. It tells one story in six captioned steps:

1. one sentence becomes a pillow block for a 6204 bearing (base, bolt holes, housing, seat, bore, grey
   cast iron, 2.10 kg), built tool call by tool call;
2. "the shaft is 30 mm now": the copilot changes the seat, bore and housing in place to fit a 6206;
3. the user runs the ribbon's **Machinability** check (no model call): two sharp inside corners an end
   mill cannot cut, shown in orange on the part;
4. the user picks those two edges in the 3D view (orbiting to reach the hidden one), fillets them with the
   ribbon and checks again: ready to mill;
5. the copilot makes an A3 drawing with a section through the bore, dimensions and hole callouts, which
   opens in the preview;
6. the part is cut open with the section plane, turned around and downloaded as STEP.

Like the screenshots, only the model is scripted:
[`tools/demo/showcase_model.py`](../tools/demo/showcase_model.py) answers the three requests with fixed
tool calls over the OpenAI-compatible protocol. Everything else is the real app with a real FreeCAD,
driven by [`tools/demo/record.js`](../tools/demo/record.js) the way a person would use it: every click,
drag and key press is a real one. The recorder keeps the browser's own screencast, and
[`tools/demo/make_demo.py`](../tools/demo/make_demo.py) composes the film: the window on a plain
background, the mouse pointer and its clicks drawn from the recorded positions (a headless browser draws
no pointer), a caption per step, a title card that says the replies are scripted, and an end card. Waiting
for FreeCAD and long typing play 1.3 to 3 times faster; nothing is cut.

Before composing, `make_demo.py` checks what the page said along the way (the check found the two
corners, the fillet made it pass, the drawing's files and the STEP download exist), so a take where
something went wrong is not written. `tests/freecad/test_showcase_demo_freecad.py` runs the same
conversation and ribbon commands in CI.

To record it again after UI changes (needs FreeCAD, Node.js with Playwright's Chromium, Pillow and
`ffmpeg` with libx264; about four minutes):

```bash
python3 tools/demo/make_demo.py --rehearse                 # every step once, fast, no film (30 s)
python3 tools/demo/make_demo.py --keep /tmp/demo-take      # record and compose into docs/demo
python3 tools/demo/make_demo.py --compose /tmp/demo-take   # compose again from a kept take
```

Watch the whole film before committing it.

**Playing it on GitHub.** GitHub does not play a video file that is committed to the repository inside
the README: the README shows the poster, and the link opens the file's page, where it can be downloaded.
For a player inline in the README, the owner can drag the MP4 into the README editor on github.com (it is
uploaded as a `user-attachments` link) and put that link on a line of its own in place of the poster. The
same upload works in a release's notes and in issues.

## The name: "CAD Copilot" and "Adam CAD Copilot"

### The collision

"Adam CAD Copilot" is a commercial product of Adam, a Y Combinator-backed startup: an AI copilot for
mechanical and hardware engineers that runs inside Onshape and Autodesk Fusion, uses the current model and
selected geometry as context and edits feature trees. It is listed on Product Hunt, in the Autodesk App
Store (as a Fusion add-in) and in the Onshape App Store, and Adam also publishes an open-source AI CAD
project (CADAM). Searching for "CAD copilot" returns Adam's product first.

It is the same category as this project (an AI copilot that drives a parametric CAD program with selection
as context), so the names are not just similar, they describe overlapping products. Search results, app
store listings and word of mouth would mix them up, and Adam has the head start in search and press.

"Copilot" is also crowded in CAD and outside it:

- Siemens markets an AI copilot in Designcenter / NX; IMSI ships "TurboCAD Copilot"; Backflip AI launched an
  "AI copilot for CAD" (scan/mesh to parametric CAD, also as a Fusion add-in); Neural Concept announced an
  "AI Design Copilot".
- Microsoft uses "Copilot" as a product brand (Microsoft Copilot, GitHub Copilot). Whether that matters for
  an open-source project's name is a trademark question for the owner, not something checked here.

Among open-source FreeCAD AI projects the names are descriptive and close to each other: "FreeCAD AI"
(ghbalf/freecad-ai, and a "FreeCAD AI" add-on from the mcp-freecad project), `cadpilot` on PyPI (a FreeCAD
add-on), several "freecad-mcp" servers. "CAD Copilot" is a description rather than a name, which is why it
collides.

### Candidates and what could be checked here

Checked on 2026-12-11. PyPI: `https://pypi.org/pypi/<name>/json` (404 = no project of that name; PyPI may
still refuse a name that is too close to an existing one). GitHub: the search API for accounts with exactly
that login and repositories with the name in their name. Domains and trademarks could not be checked from
here.

| Name | PyPI | GitHub account | GitHub repositories with the name | Notes |
|---|---|---|---|---|
| **OpenFillet** | free | none found | none | A CAD operation everyone in the field knows, plus "open". Short, searchable, no AI-CAD clash found. Narrow literal meaning (one feature; also a fish fillet). |
| **Shapewright** | free | none found | 4, all small (largest 8 stars, no description) | "-wright" = maker (shipwright). Reads as a product name; says "makes shapes" without "AI" or "CAD". |
| **FettleCAD** | free | none found | none | Fettling is finishing cast and machined parts. Distinctive, but the word is unknown to many, especially outside the UK. |
| **GussetCAD** | free (`gusset` alone is taken) | none found | none | A gusset is a reinforcing plate: concrete and mechanical. Two-word feel, and "-CAD" names are common in this space. |
| **Cadwright** | free | an account named `cadwright` exists | 1 (no description) | Clear meaning; the taken account means a different org name on GitHub. |

Rejected after checking: **Partwright** (an active repository `kemper/partwright`, "AI Powered modeling in
your browser"), **TalkCAD** (`outerreaches/talkcad`, "Conversational CAD: an LLM agent writes parametric
OpenSCAD"), **CADPilot** (taken on PyPI by a FreeCAD AI add-on), **SayCAD** (a conversational CAD repo),
**CADMate** (a 2026 research system for CAD assemblies), **FreeCAD Copilot** (suggests an official FreeCAD
project; FreeCAD's name is the FreeCAD project's).

### Recommendation

Rename before the first public release, because now it costs least: nothing is on PyPI, the add-on is not
in the Addon Manager index, and there are no users' settings folders to migrate. After 0.1.0 a rename means
a new PyPI project, a moved settings folder (`<FreeCAD user data>/cad_copilot/`) and a renamed add-on.

First choice: **OpenFillet**: free on PyPI and GitHub as far as could be checked, no AI-CAD product of that
name found, and it is recognisably CAD. Second: **Shapewright**, if a broader, less literal name is
preferred. Either can keep the current phrase as a tagline ("OpenFillet, an AI CAD copilot for FreeCAD"),
which keeps the search value of the words without claiming them as a name.

Before deciding, the owner should check (not possible from here):

- trademark registers for the chosen name in software and CAD (USPTO, EUIPO, WIPO Global Brand Database),
  and get advice if the project may become commercial;
- the domains (`openfillet.com`/`.dev`/`.org` or the equivalent) and social handles;
- PyPI once more on the day, and reserve the name by publishing the release (or a placeholder through the
  release workflow) promptly.

What a rename touches, for whoever does it: the distribution name in `pyproject.toml`, the import package
`cad_copilot` (or keep it and change only the distribution and display names), the `cad-copilot` and
`cad-copilot-app` commands, `package.xml` and `InitGui.py` (the add-on and workbench names), the settings
and data folder names in `cad_copilot/config.py` (with a fallback that reads the old folder), the app's
title in `cad_copilot/web/static/index.html`, the MCP server name, the README, the docs and these launch
assets (regenerate the screenshots), and the GitHub repository (GitHub redirects the old URL). This
document does not rename anything; all other work assumes the package stays `cad-copilot`.

### Sources

Found by web search on 2026-12-11 (the pages themselves could not be opened from this environment, so the
summaries above rely on the search results' descriptions):

- Adam CAD Copilot: [adam.new/copilot](https://adam.new/copilot),
  [Product Hunt](https://www.producthunt.com/products/adam-cad-copilot),
  [Onshape blog](https://www.onshape.com/en/blog/adam-ai-app-store-cad-co-pilot),
  [Autodesk App Store](https://marketplace.autodesk.com/apps/ada81435-7335-4dcc-913f-30936f9ae0a1),
  [Y Combinator](https://www.ycombinator.com/companies/adam),
  [CADAM write-up](https://gipyeong-lee.github.io/2026/06/22/Launch-HN-Adam-YC-W25-Open-Source-AI-CAD.en/)
- Other "copilot" CAD products: [Siemens Designcenter AI](https://www.siemens.com/en-us/products/designcenter/cad-software/ai/),
  [TurboCAD Copilot](https://help.imsidesign.com/docs/turbocad-2026-user-guide/copilot/),
  [Backflip AI](https://www.tctmagazine.com/backflip-ai-launches-ai-copilot-for-cad/),
  [Neural Concept AI Design Copilot](https://www.designnews.com/artificial-intelligence/ai-tools-for-engineers-ai-design-copilot)
- Open-source FreeCAD AI projects: [ghbalf/freecad-ai](https://github.com/ghbalf/freecad-ai),
  [cadpilot on PyPI](https://pypi.org/project/cadpilot/), [neka-nat freecad-mcp](https://mcpservers.org/de/servers/github-com-neka-nat-freecad-mcp),
  [Robust MCP Bridge](https://wiki.freecad.org/Robust_MCP_Bridge_Workbench)
