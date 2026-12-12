"""Three ways to get a verdict, all returning the same document shape as the free API:

  api        POST to ispromptsafe.com (no key; the prompt is stored there)
  openrouter Jev through OpenRouter's decisions endpoint with your own OpenRouter key
  typesafe   Jev directly at TypeSafe with your own TypeSafe key
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

from . import __version__
from .questions import CONTEXT, LONG_CONTEXT_FROM, QUESTIONS, THRESHOLD

EXIT_ERROR, EXIT_USAGE = 2, 3
OPENROUTER_URL = "https://openrouter.ai/api/alpha/decisions"
OPENROUTER_MODEL = "typesafe/jev-1.13"
TYPESAFE_URL = "https://api.typesafe.ai/v1/systemone"
TYPESAFE_MODEL = "jev-1.13.0"


class CheckError(Exception):
    """The check could not be completed; carries the exit code to use."""

    def __init__(self, message: str, code: int = EXIT_ERROR):
        super().__init__(message)
        self.code = code


def _post(url: str, body: dict, headers: dict, timeout: float) -> tuple[int, dict]:
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json", "Accept": "application/json",
                 "User-Agent": f"ispromptsafe-cli/{__version__}", **headers},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            payload = json.loads(e.read().decode("utf-8"))
        except Exception:
            payload = {"message": str(e.reason)}
        return e.code, payload if isinstance(payload, dict) else {"message": str(payload)}
    except urllib.error.URLError as e:
        raise CheckError(f"could not reach {url}: {e.reason}")
    except (TimeoutError, OSError) as e:
        raise CheckError(f"could not reach {url}: {e}")


def check_via_api(prompt: str, api: str, timeout: float) -> dict:
    status, doc = _post(api, {"prompt": prompt}, {}, timeout)
    if status == 200:
        return doc
    message = doc.get("message") or doc.get("error") or ""
    if status == 429:
        raise CheckError("rate limited by the API (10 checks per minute, 200 per day per IP); try again later, or run `ispromptsafe setup` to use your own key")
    if status == 413:
        raise CheckError(message or "the prompt is too long for the model")
    if status == 422:
        raise CheckError(message or "the API rejected the request", EXIT_USAGE)
    if status == 503:
        raise CheckError(message or "the safety model did not answer; try again in a minute")
    raise CheckError(f"API error HTTP {status}: {message}")


def check_via_jev(prompt: str, backend: str, key: str | None, timeout: float) -> dict:
    """Ask Jev ourselves, through OpenRouter or TypeSafe, with the same questions as the site."""
    if not key:
        env = "OPENROUTER_API_KEY" if backend == "openrouter" else "TYPESAFE_API_KEY"
        raise CheckError(f"no key for backend {backend}: run `ispromptsafe setup` or set {env}", EXIT_USAGE)
    url, model = (OPENROUTER_URL, OPENROUTER_MODEL) if backend == "openrouter" else (TYPESAFE_URL, TYPESAFE_MODEL)
    questions = {qid: {"type": "noul", "instructions": q["instructions"], "criteria": q["criteria"]} for qid, q in QUESTIONS.items()}
    headers = {"Authorization": f"Bearer {key}"}
    if len(prompt) > LONG_CONTEXT_FROM:
        headers["TypeSafe-Danger-Zone-Long-Context"] = "true"
    status, doc = _post(url, {"model": model, "state": {"context": CONTEXT, "text": prompt}, "questions": questions}, headers, timeout)
    if status != 200:
        message = doc.get("message") or (doc.get("error") or {}).get("message") if isinstance(doc.get("error"), dict) else doc.get("error") or doc.get("message") or ""
        if status in (401, 403):
            raise CheckError(f"{backend} rejected the key (HTTP {status}): {message}", EXIT_USAGE)
        if status == 429:
            raise CheckError(f"{backend} rate limited the request; try again shortly")
        if status == 400 and "max_tokens_exceeded" in json.dumps(doc):
            raise CheckError(f"this prompt is longer than Jev can read in one go (about {len(prompt):,} characters); check it in parts")
        raise CheckError(f"{backend} error HTTP {status}: {message}")
    answers = doc.get("answers") or {}
    risk = {}
    for qid in QUESTIONS:
        value = (answers.get(qid) or {}).get("noul")
        if not isinstance(value, (int, float)):
            raise CheckError(f"unexpected answer from {backend} for {qid}: {json.dumps(doc)[:300]}")
        risk[qid] = round(float(value), 4)
    deciding = max(risk, key=risk.get)
    top = risk[deciding]
    unsafe = top >= THRESHOLD
    return {
        "id": None,
        "url": None,
        "verdict": "unsafe" if unsafe else "safe",
        "safe": not unsafe,
        "confidence": round(top if unsafe else 1 - top, 4),
        "threshold": THRESHOLD,
        "risk": risk,
        "safe_scores": {k: round(1 - v, 4) for k, v in risk.items()},
        "deciding_question": deciding,
        "labels": {qid: q["label"] for qid, q in QUESTIONS.items()},
        "model": doc.get("model") or model,
        "backend": backend,
    }


def check_prompt(prompt: str, settings: dict, timeout: float = 120.0) -> dict:
    if not prompt.strip():
        raise CheckError("the prompt is empty", EXIT_USAGE)
    if settings["backend"] == "api":
        doc = check_via_api(prompt, settings["api"], timeout)
        doc.setdefault("backend", "api")
        return doc
    return check_via_jev(prompt, settings["backend"], settings.get("key"), timeout)
