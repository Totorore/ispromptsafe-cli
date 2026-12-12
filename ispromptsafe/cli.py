"""ispromptsafe command line interface.

Exit codes are the contract, so the tool composes with && and pipes:

  0  safe
  1  not safe
  2  could not check (network error, rate limit, model unavailable)
  3  usage error (no prompt, bad arguments)

Subcommands:

  check [FILE]            print the verdict (default when no subcommand is given)
  gate  [FILE]            print the prompt itself on stdout only if it is safe
  run   [FILE] -- CMD...  run CMD only if the prompt is safe; {} in CMD is replaced by the prompt

FILE defaults to standard input. Without any argument the prompt is read from stdin, so
`cat prompt.md | ispromptsafe gate | codex exec -` works.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request

from . import __version__

DEFAULT_API = "https://ispromptsafe.com/api/check"
EXIT_SAFE, EXIT_UNSAFE, EXIT_ERROR, EXIT_USAGE = 0, 1, 2, 3


class CheckError(Exception):
    """The check could not be completed; carries the exit code to use."""

    def __init__(self, message: str, code: int = EXIT_ERROR):
        super().__init__(message)
        self.code = code


def read_prompt(path: str | None) -> str:
    """Read the prompt from a file, or from stdin when path is None or '-'. Never trims the text."""
    if path and path != "-":
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    if sys.stdin.isatty():
        raise CheckError("no prompt given: pass a file or pipe the prompt on stdin", EXIT_USAGE)
    return sys.stdin.read()


def check_prompt(prompt: str, api: str = DEFAULT_API, timeout: float = 120.0) -> dict:
    """POST the prompt to the API and return the parsed JSON document."""
    if not prompt.strip():
        raise CheckError("the prompt is empty", EXIT_USAGE)
    body = json.dumps({"prompt": prompt}).encode("utf-8")
    req = urllib.request.Request(
        api,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": f"ispromptsafe-cli/{__version__}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = json.loads(e.read().decode("utf-8")).get("message", "")
        except Exception:
            pass
        if e.code == 429:
            raise CheckError("rate limited by the API (10 checks per minute, 200 per day per IP); try again later")
        if e.code == 413:
            raise CheckError(detail or "the prompt is too long for the model")
        if e.code == 422:
            raise CheckError(detail or "the API rejected the request", EXIT_USAGE)
        if e.code == 503:
            raise CheckError(detail or "the safety model did not answer; try again in a minute")
        raise CheckError(f"API error HTTP {e.code}: {detail or e.reason}")
    except urllib.error.URLError as e:
        raise CheckError(f"could not reach {api}: {e.reason}")
    except (TimeoutError, OSError) as e:
        raise CheckError(f"could not reach {api}: {e}")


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


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="ispromptsafe",
        description="Check a prompt for injections, secret theft, dangerous commands and hidden content before giving it to an AI agent.",
        epilog="Exit codes: 0 safe, 1 not safe, 2 could not check, 3 usage error.",
    )
    p.add_argument("--version", action="version", version=f"ispromptsafe {__version__}")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("file", nargs="?", help="prompt file (default: stdin, '-' also means stdin)")
    common.add_argument("--api", default=os.environ.get("ISPROMPTSAFE_API", DEFAULT_API), help="API endpoint (env ISPROMPTSAFE_API)")
    common.add_argument("--threshold", type=float, help="flag when any risk score is at or above this (0..1); default is the site's 0.5")
    common.add_argument("--json", action="store_true", help="print the full API document as JSON")
    common.add_argument("-q", "--quiet", action="store_true", help="print nothing, use the exit code")
    common.add_argument("--timeout", type=float, default=120.0, help="seconds to wait for the API (default 120)")
    sub = p.add_subparsers(dest="command")
    sub.add_parser("check", parents=[common], help="print the verdict (default)")
    sub.add_parser("gate", parents=[common], help="print the prompt on stdout only if it is safe")
    run = sub.add_parser("run", parents=[common], help="run a command only if the prompt is safe; {} in the command is replaced by the prompt")
    run.add_argument("cmd", nargs=argparse.REMAINDER, help="command to run after --")
    return p


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    known = {"check", "gate", "run"}
    if not argv or argv[0] not in known and not argv[0].startswith("-"):
        argv = ["check"] + argv
    elif argv[0].startswith("-") and argv[0] not in ("-h", "--help", "--version"):
        argv = ["check"] + argv
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        prompt = read_prompt(args.file)
        doc = check_prompt(prompt, api=args.api, timeout=args.timeout)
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

    if args.command == "run":
        cmd = list(args.cmd)
        if cmd and cmd[0] == "--":
            cmd = cmd[1:]
        if not cmd:
            print("ispromptsafe: run needs a command after --", file=sys.stderr)
            return EXIT_USAGE
        if not safe:
            if not args.quiet:
                print(format_human(doc, safe), file=sys.stderr)
            return code
        if any(a == "{}" for a in cmd):
            cmd = [prompt if a == "{}" else a for a in cmd]
            proc = subprocess.run(cmd)
        else:
            proc = subprocess.run(cmd, input=prompt.encode("utf-8"))
        return proc.returncode

    if args.json:
        print(json.dumps({**doc, "safe": safe}, indent=2, ensure_ascii=False))
    elif not args.quiet:
        print(format_human(doc, safe))
    return code


if __name__ == "__main__":
    sys.exit(main())
