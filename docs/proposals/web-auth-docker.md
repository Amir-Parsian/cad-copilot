# Login, multi-user projects and a Docker image for the web app

**Branch:** `feature/web-auth-docker` · **Area:** web app, packaging, CI · **Size:** large (suggested
as 3 PRs: auth, multi-user, Docker) · **Related:** `feature/project-version-history`

## Problem

The README says it plainly: "The server has no login. ... Anyone who can reach it can use your API
keys, read the projects and (after the approval prompt) run Python on the server." Today:

- To use the app with a team, you need your own authenticating reverse proxy in front of it
  (`--host 0.0.0.0` plus `--allow-host`).
- Every visitor sees every project. There are no owners.
- `run_python`, which executes code on the server, can be approved by anyone who can open the page.
- Deploying it means installing FreeCAD and starting `freecadcmd` with `CAD_COPILOT_ARGS` by hand.
  There's no container image.

## Goal

The web app can be hosted safely for a small team: built-in login (or a trusted proxy), per-user
projects, a server-side policy for `run_python`, and a one-command Docker deployment.

## Proposed design

### PR 1: authentication (standard library only)

- `serve --auth none|password|users|proxy`:
  - `none`: today's behaviour. It's the default only on loopback. With `--host` other than loopback,
    `serve` refuses to start unless `--insecure-no-auth` is also given.
  - `password`: one shared password (from the environment or a file), for very small teams.
  - `users`: a users file (`users.json` next to the config) with PBKDF2-SHA256 hashes
    (`hashlib.pbkdf2_hmac`, random salt, at least 600,000 iterations). Manage it with
    `cad-copilot user add|remove|passwd|list`.
  - `proxy`: trust a user header (`X-Forwarded-User` or `Remote-User`, configurable) **only** from
    `--trusted-proxy` IPs. This works with oauth2-proxy, Authelia, Cloudflare Access and similar.
- Sessions: a `secrets.token_urlsafe(32)` token in a cookie with `HttpOnly`, `SameSite=Strict`,
  `Path=/` and `Secure` when served over HTTPS (or `--cookie-secure`). Keep a server-side session
  table with idle and absolute expiry, and log out by deleting the session.
- Keep the existing CSRF defence (the `X-CAD-Copilot` header) and the Host check
  (`WebApp.host_allowed`).
- Rate-limit failed logins (per IP and per user, exponential backoff). Use a constant-time compare
  (`hmac.compare_digest`).
- A login page (static, same strict CSP) and a logout item in the UI. `/api/health` stays
  unauthenticated and returns only `{"ok": true}`.

### PR 2: multi-user projects

- `owner` and `members` (`{user: role}` with roles `editor` and `viewer`) in `project.json`
  (`Project` in `cad_copilot/web/store.py`). Older projects without an owner belong to an admin (from
  the `--admin` user list).
- Every route checks access, including list, get, files, download, chat, events, stop, undo, reset,
  approve and delete. Viewers can read and download, but can't chat or change anything.
- A share dialog to add members by user name.
- `run_python` policy: `serve --python never|approve|admin` (default `approve` with `--auth none`,
  `never` otherwise). With `never`, `run_python` isn't offered to the model (add it to the disabled
  tools in `_prepare_agent`), and the prompt says so.
- Model profiles stay server-level (from the server's config). Optionally add an allow-list of
  profiles per user. Record token usage per user (from `usage` events) and show it in a simple admin
  view, with optional quotas.
- Concurrency note: all projects share one FreeCAD worker thread (`FreeCADWorker`). For more than a
  handful of active users, a pool of FreeCAD worker processes will be needed. That's out of scope
  here; write it up as a follow-up.

### PR 3: Docker image

- `Dockerfile`: a micromamba base with `freecad` from conda-forge (as in `.github/workflows/ci.yml`),
  plus `calculix` and `gmsh` if `feature/fem-analysis` lands. Copy the add-on, run as a non-root user,
  and use `EXPOSE 8765`, `VOLUME /data`, and `ENV CAD_COPILOT_CONFIG=/config/config.json
  CAD_COPILOT_DATA=/data`.
- Entrypoint: `freecadcmd` with
  `CAD_COPILOT_ARGS="serve --host 0.0.0.0 --data /data --auth users --allow-host $PUBLIC_HOST"`.
  Add a `HEALTHCHECK` on `/api/health`.
- `docker-compose.yml` example with Caddy for automatic HTTPS, and API keys from an env file.
- A GitHub Actions workflow that builds the image on pull requests and pushes it to GHCR on tags
  (multi-arch amd64/arm64 if FreeCAD packages allow).

## Acceptance criteria

- [ ] With `password` or `users`, every `/api/*` route except login and health returns 401 without a
      valid session. Cookie flags are correct. A route-by-route test enumerates `ROUTES` so new routes
      can't skip the check.
- [ ] User A can't list, read, download or change user B's projects. Viewers can't chat or change
      anything.
- [ ] `serve --host 0.0.0.0` without auth refuses to start unless `--insecure-no-auth` is given.
- [ ] With `--python never`, the model never sees `run_python`.
- [ ] `docker run -p 8765:8765 -v data:/data -e ANTHROPIC_API_KEY=... <image>` serves the app. CI
      builds the image and checks `/api/health`.
- [ ] README: a deployment guide (Docker, reverse proxy, auth modes, backups of `/data`).

## Tests

`tests/test_web.py`: login and logout, session expiry, rate limiting, proxy-header trust only from
trusted IPs, per-route authorization for each role, `run_python` policy, and the users CLI. CI job:
build the Docker image and run a smoke test.

## Open questions

- Should users be allowed to store their own API keys? That would need encryption at rest and key
  management, so it's suggested as a later step.

## Project conventions (apply to every PR on this branch)

- `cad_copilot/` uses only the Python standard library, because it runs inside FreeCAD's bundled
  Python. It must keep working on Python 3.8.
- Nothing imports FreeCAD at module import time. Tools reach it through `FreeCADContext`
  (`cad_copilot/tools/fc.py`), so everything except the GUI can be unit-tested with plain Python.
- Tool schemas stay within the portable subset that `cad_copilot/tools/registry.py` enforces (no
  union types, no free-form objects), so every provider accepts them. Tools return compact, factual
  data the model can verify, and raise `ToolError` with a message that tells the model how to fix the
  call.
- Tools that change the document set `mutates=True`: each call becomes one undo step and is rolled
  back automatically if it fails or leaves invalid features. Anything that can cause harm outside the
  document sets `risky=True`, so the user approves it.
- Unit tests go in `tests/` and run without FreeCAD (use `FakeHttp` from `tests/conftest.py` and the
  fakes in `tests/test_web.py`). Integration tests go in `tests/freecad/`; CI runs them on FreeCAD 1.0
  and on the latest release. `python -m pyflakes cad_copilot InitGui.py` must pass.
- Update `README.md` and `docs/architecture.md` for user-visible or architectural changes.
- This file describes the work. In the PR that completes it, delete the file or turn it into user
  documentation.
