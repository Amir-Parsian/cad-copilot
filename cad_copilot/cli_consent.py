"""Consent for remote model services on the command line (``chat``, ``models``, ``bench``, ``consent``).

Headless runs have no dialog, so they consent in one of three ways:

* ``--allow-remote``: for this run only, for the services of the profiles the run uses (the CLI prints
  what is sent to standard error). Benchmark worker processes inherit it through
  ``CAD_COPILOT_ALLOW_REMOTE``.
* ``cad-copilot consent --grant PROFILE``: once, kept in ``consent.json`` next to the settings file
  (the same permission the app and the add-on record), after a y/N question unless ``--yes``.
* answering the y/N question ``chat`` and ``models`` ask on an interactive terminal.

``cad-copilot consent`` lists the allowed services; ``--revoke`` withdraws one.
"""

from __future__ import annotations

import sys
from typing import Any, Iterable, List, Optional

from .llm import consent


def add_allow_flag(parser: Any) -> None:
    parser.add_argument("--allow-remote", action="store_true",
                        help="allow sending data to the profile's model service for this run only (needed once "
                             "per service when it is not on this computer and not allowed yet; see "
                             "'cad-copilot consent')")


def _interactive() -> bool:
    try:
        return sys.stdin.isatty() and sys.stderr.isatty()
    except (AttributeError, ValueError):
        return False


def require(profiles: Iterable[Any], allow_remote: bool, ask: bool = True) -> Optional[int]:
    """Make sure every profile's service may be used. Returns an exit status when one may not."""
    for profile in profiles:
        if not consent.profile_needs_consent(profile):
            continue
        info = consent.profile_question(profile)
        if allow_remote:
            consent.allow_for_process([info["url"]])
            print("Sending data to %s for this run (--allow-remote). It receives:\n%s"
                  % (info["host"], "\n".join("  - " + d for d in info["data"])), file=sys.stderr)
            continue
        if ask and _interactive():
            print(consent.question_text(info), file=sys.stderr)
            try:
                answer = input("Allow %s? [y/N] " % info["host"]).strip().lower()
            except EOFError:
                answer = ""
            if answer in ("y", "yes"):
                consent.store().grant(info["url"], info.get("label", ""))
                continue
        print("Nothing was sent: CAD Copilot needs your permission before it sends data to %s (%s).\n"
              "Run 'cad-copilot consent --grant \"%s\"' once, or add --allow-remote to allow it for this run."
              % (info["host"], profile.name, profile.name), file=sys.stderr)
        return 2
    return None


def worker_environment(env: dict) -> dict:
    """Pass the services allowed for this run on to benchmark worker processes."""
    allowed: List[str] = sorted(consent.store().session)
    if allowed:
        env[consent.ALLOW_ENV] = " ".join(allowed)
    return env


def cmd_consent(args: Any) -> int:
    from .config import load_settings

    settings = load_settings(args.config)
    s = consent.configure(args.config)
    if args.grant:
        profile = settings.get_profile(args.grant)
        if profile is None:
            print("unknown profile %r; see 'cad-copilot profiles'" % args.grant, file=sys.stderr)
            return 2
        if not profile.is_remote:
            print("%s runs on this computer (%s); it needs no permission." % (profile.name, profile.service_url))
            return 0
        info = consent.profile_question(profile)
        print(consent.question_text(info))
        if not args.yes:
            try:
                if input("Allow %s? [y/N] " % info["host"]).strip().lower() not in ("y", "yes"):
                    print("Not allowed.")
                    return 1
            except EOFError:
                print("Not allowed (no answer; use --yes to allow without the question).")
                return 1
        print("Allowed %s (kept in %s)." % (s.grant(info["url"], profile.name), s.path))
        return 0
    if args.revoke:
        profile = settings.get_profile(args.revoke)
        service = consent.origin(profile.service_url) if profile is not None else args.revoke
        print("Withdrawn: %s" % service if s.revoke(service) else "%s was not allowed." % service)
        return 0
    entries = s.entries()
    print("Model services CAD Copilot may send data to (%s):" % s.path)
    for e in entries:
        print("  %s  %s%s" % (e["service"], e["label"], "" if e["current"] else "  (will ask again: what is sent changed)"))
    if not entries:
        print("  none yet")
    print("Profiles:")
    for p in settings.profiles:
        state = "local" if not p.is_remote else ("allowed" if consent.allowed(p.service_url) else "not allowed")
        print("  %-24s %-40s %s" % (p.name, consent.origin(p.service_url) or p.service_url, state))
    return 0


def add_parser(sub: Any) -> None:
    p = sub.add_parser("consent", help="list, allow or withdraw the model services CAD Copilot may send data to",
                       description="CAD Copilot sends nothing to a model service outside this computer until you "
                                   "allow it. The app and the FreeCAD add-on ask in a dialog; this command does "
                                   "the same for headless use. Without options it lists the allowed services.")
    p.add_argument("--grant", metavar="PROFILE", help="allow the service of this profile (asks y/N first)")
    p.add_argument("--revoke", metavar="PROFILE_OR_URL", help="withdraw the permission for this profile's service")
    p.add_argument("--yes", action="store_true", help="with --grant: allow without the y/N question")
    p.set_defaults(func=cmd_consent)
