"""ispromptsafe command line interface.

Exit codes are the contract, so the tool composes with && and pipes:

  0  safe
  1  not safe
  2  could not check (network error, rate limit, model unavailable)
  3  usage error (no prompt, bad arguments, missing key)

Quick form:

  ispromptsafe prompt.md              check a file
  ispromptsafe clipboard              check what is on the clipboard
  ispromptsafe prompt.md codex        check, then run `codex exec "<prompt>"` only if safe
  ispromptsafe clipboard claude       check the clipboard, then `claude -p "<prompt>"` only if safe

Full control:

  ispromptsafe check [FILE]           print the verdict (FILE defaults to stdin)
  ispromptsafe gate  [FILE]           print the prompt itself on stdout only if it is safe
  ispromptsafe run   [FILE] -- CMD... run CMD only if safe; {} in CMD is replaced by the prompt,
                                      without {} the prompt is piped to CMD's stdin
  ispromptsafe setup                  choose backend: free API, your OpenRouter key, or your TypeSafe key
"""

from __future__ import annotations

import argparse
import getpass
import json
import shutil
import subprocess
import sys

from . import __version__, config
from .backends import CheckError, check_prompt

EXIT_SAFE, EXIT_UNSAFE, EXIT_ERROR, EXIT_USAGE = 0, 1, 2, 3
CLIPBOARD_WORDS = ("clipboard", "paste")

# How the prompt is handed to each target. {} is replaced by the prompt text.
TARGETS = {
    "codex": ["codex", "exec", "{}"],
    "claude": ["claude", "-p", "{}"],
    "gemini": ["gemini", "-p", "{}"],
}

FIRST_RUN_NOTICE = (
    "ispromptsafe: using the free API at ispromptsafe.com. Prompts are stored and analysed there, and the first\n"
    "ispromptsafe: 120 characters of safe prompts are listed publicly. Run `ispromptsafe setup` to use your own key instead.\n"
    "ispromptsafe: (this notice is shown until you run setup)"
)


def read_clipboard() -> str:
    """Return the clipboard text using whatever tool the platform has."""
    candidates = [
        ["pbpaste"],
        ["wl-paste", "--no-newline"],
        ["xclip", "-selection", "clipboard", "-o"],
        ["xsel", "--clipboard", "--output"],
        ["powershell.exe", "-NoProfile", "-Command", "Get-Clipboard"],
    ]
    for cmd in candidates:
        if shutil.which(cmd[0]):
            try:
                out = subprocess.run(cmd, capture_output=True, timeout=10)
            except (OSError, subprocess.SubprocessError):
                continue
            if out.returncode == 0:
                return out.stdout.decode("utf-8", errors="replace")
    raise CheckError("could not read the clipboard: install pbpaste (macOS), wl-paste or xclip (Linux)", EXIT_USAGE)


def read_prompt(path: str | None) -> str:
    """Read the prompt from a file, the clipboard, or stdin. Never trims the text."""
    if path in CLIPBOARD_WORDS:
        return read_clipboard()
    if path and path != "-":
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    if sys.stdin.isatty():
        raise CheckError("no prompt given: pass a file, `clipboard`, or pipe the prompt on stdin", EXIT_USAGE)
    return sys.stdin.read()


def verdict(doc: dict, threshold: float | None) -> bool:
    """True when the prompt is safe. A stricter local threshold re-decides from the risk scores."""
    if threshold is None:
        return bool(doc.get("safe"))
    risks = doc.get("risk") or {}
    return all(float(v) < threshold for v in risks.values())


def format_human(doc: dict, safe: bool) -> str:
    conf = doc.get("confidence")
    sure = f" (JEV is {round(conf * 100)}% sure)" if isinstance(conf, (int, float)) else ""
    lines = ["SAFE" + sure if safe else "NOT SAFE - don't use this prompt" + sure]
    labels = doc.get("labels") or {}
    scores = doc.get("safe_scores") or {}
    for key in list(labels) + [k for k in scores if k not in labels]:  # fixed order, as on the page
        if key in scores:
            lines.append(f"  {labels.get(key, key)}: {round(float(scores[key]) * 100)}%")
    if doc.get("url"):
        lines.append(f"  {doc['url']}")
    return "\n".join(lines)


def run_target(cmd: list[str], prompt: str) -> int:
    if any(a == "{}" for a in cmd):
        proc = subprocess.run([prompt if a == "{}" else a for a in cmd])
    else:
        proc = subprocess.run(cmd, input=prompt.encode("utf-8"))
    return proc.returncode


def do_setup(args) -> int:
    cfg = config.load()
    backend, key = args.backend, args.key
    if not backend:
        if not sys.stdin.isatty():
            print("ispromptsafe: setup needs a terminal, or --backend and --key", file=sys.stderr)
            return EXIT_USAGE
        print("How should ispromptsafe check prompts?\n")
        print("  1) Free API at ispromptsafe.com. No key. Prompts are stored and analysed there,")
        print("     and the first 120 characters of safe prompts are listed publicly.")
        print("  2) Your own OpenRouter key. The prompt goes to OpenRouter and TypeSafe only,")
        print("     nothing is stored by us. About 0.00002 USD per check.")
        print("  3) Your own TypeSafe key. Same as 2, straight to TypeSafe.\n")
        choice = input("Choice [1]: ").strip() or "1"
        backend = {"1": "api", "2": "openrouter", "3": "typesafe"}.get(choice)
        if not backend:
            print("ispromptsafe: pick 1, 2 or 3", file=sys.stderr)
            return EXIT_USAGE
    if backend != "api" and not key:
        if not sys.stdin.isatty():
            print("ispromptsafe: pass --key with --backend openrouter|typesafe", file=sys.stderr)
            return EXIT_USAGE
        key = getpass.getpass(f"{backend} API key (not echoed): ").strip()
        if not key:
            print("ispromptsafe: no key entered", file=sys.stderr)
            return EXIT_USAGE
    cfg["backend"] = backend
    if backend == "openrouter":
        cfg["openrouter_key"] = key
    elif backend == "typesafe":
        cfg["typesafe_key"] = key
    path = config.save(cfg)
    print(f"Saved: backend {backend}, config {path}")
    return EXIT_SAFE


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="ispromptsafe",
        description="Check a prompt for injections, secret theft, dangerous commands and hidden content before giving it to an AI agent.",
        epilog="Quick form: `ispromptsafe prompt.md`, `ispromptsafe clipboard codex`. Exit codes: 0 safe, 1 not safe, 2 could not check, 3 usage error.",
    )
    p.add_argument("--version", action="version", version=f"ispromptsafe {__version__}")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("file", nargs="?", help="prompt file, `clipboard`, or '-' for stdin (default: stdin)")
    common.add_argument("--backend", choices=config.BACKENDS, help="api (free), openrouter or typesafe (env ISPROMPTSAFE_BACKEND)")
    common.add_argument("--key", help="API key for openrouter/typesafe (env OPENROUTER_API_KEY / TYPESAFE_API_KEY)")
    common.add_argument("--api", help="endpoint of the free API (env ISPROMPTSAFE_API)")
    common.add_argument("--threshold", type=float, help="flag when any risk score is at or above this (0..1); default is the site's 0.5")
    common.add_argument("--json", action="store_true", help="print the full result as JSON")
    common.add_argument("-q", "--quiet", action="store_true", help="print nothing, use the exit code")
    common.add_argument("--timeout", type=float, default=120.0, help="seconds to wait for an answer (default 120)")
    sub = p.add_subparsers(dest="command")
    chk = sub.add_parser("check", parents=[common], help="print the verdict (default)")
    chk.add_argument("target", nargs="?", choices=sorted(TARGETS), help="hand the prompt to this tool if it is safe")
    sub.add_parser("gate", parents=[common], help="print the prompt on stdout only if it is safe")
    run = sub.add_parser("run", parents=[common], help="run a command only if the prompt is safe; {} in the command is replaced by the prompt")
    run.add_argument("cmd", nargs=argparse.REMAINDER, help="command to run after --")
    setup = sub.add_parser("setup", help="choose how prompts are checked: free API or your own key")
    setup.add_argument("--backend", choices=config.BACKENDS)
    setup.add_argument("--key")
    return p


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    known = {"check", "gate", "run", "setup"}
    if not argv or (argv[0] not in known and argv[0] not in ("-h", "--help", "--version")):
        argv = ["check"] + argv
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "setup":
        return do_setup(args)

    try:
        settings = config.resolve(args.backend, args.key)
        if args.api:
            settings["api"] = args.api
        if settings["backend"] == "api" and not settings["configured"] and not args.quiet:
            print(FIRST_RUN_NOTICE, file=sys.stderr)
        prompt = read_prompt(args.file)
        doc = check_prompt(prompt, settings, timeout=args.timeout)
    except ValueError as e:
        print(f"ispromptsafe: {e}", file=sys.stderr)
        return EXIT_USAGE
    except CheckError as e:
        if not getattr(args, "quiet", False):
            print(f"ispromptsafe: {e}", file=sys.stderr)
        return e.code

    safe = verdict(doc, args.threshold)
    code = EXIT_SAFE if safe else EXIT_UNSAFE

    if args.command == "gate":
        if safe:
            sys.stdout.write(prompt)
            sys.stdout.flush()
        elif not args.quiet:
            print(format_human(doc, safe), file=sys.stderr)
        return code

    cmd: list[str] | None = None
    if args.command == "run":
        cmd = list(args.cmd)
        if cmd and cmd[0] == "--":
            cmd = cmd[1:]
        if not cmd:
            print("ispromptsafe: run needs a command after --", file=sys.stderr)
            return EXIT_USAGE
    elif getattr(args, "target", None):
        cmd = TARGETS[args.target]

    if cmd is not None:
        if not safe:
            if not args.quiet:
                print(format_human(doc, safe), file=sys.stderr)
            return code
        if not args.quiet:
            print(format_human(doc, safe), file=sys.stderr)
        return run_target(cmd, prompt)

    if args.json:
        print(json.dumps({**doc, "safe": safe}, indent=2, ensure_ascii=False))
    elif not args.quiet:
        print(format_human(doc, safe))
    return code


if __name__ == "__main__":
    sys.exit(main())
