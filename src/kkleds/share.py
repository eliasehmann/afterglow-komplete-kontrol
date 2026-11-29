"""Sharing looks and scenes: as a link, or as a file.

A shared item is a small JSON object:

    {"afterglow": 1, "kind": "scene", "name": "Embers", "colors": [...], "motion": "flicker"}
    {"afterglow": 1, "kind": "look",  "name": "My split", "data": {"layers": [...], "buttons": {...}}}

A file holds that JSON as it is. A link carries it, base64url-encoded, after
the "#" of the website's address (…/#share=…): that part of an address never
leaves the browser, so nothing about a look is sent to any server.

Whatever comes in here was written by someone else. check() only lets through
what the engine already knows how to validate; the engine then validates the
colours, layers and buttons themselves before anything is saved or shown.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from typing import Any, Dict

from .errors import EngineError

KINDS = ("scene", "look")
MAX_TOKEN = 100_000  # characters; a fully painted 88-key look is about 5,000
_NOT_NAME = re.compile(r"[^A-Za-z0-9 _.-]+")
NOT_OURS = "That isn't an Afterglow link or file."


def clean_name(name: Any, fallback: str) -> str:
    """A shared name as something safe to use as a file name here."""
    text = _NOT_NAME.sub(" ", str(name or ""))
    text = re.sub(r"\.{2,}", ".", re.sub(r"\s+", " ", text)).strip(" .")
    return text[:60].strip() or fallback


def encode(item: Dict[str, Any]) -> str:
    raw = json.dumps(item, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode(text: Any) -> Dict[str, Any]:
    """A pasted link, the part after '#', a bare token, or the JSON of a file."""
    if isinstance(text, dict):
        return check(text)
    text = str(text or "").strip()
    if len(text) > MAX_TOKEN * 2:
        raise EngineError(NOT_OURS)
    if text.startswith("{"):
        try:
            return check(json.loads(text))
        except ValueError as e:
            raise EngineError(NOT_OURS) from e
    if "share=" in text:
        text = text.split("share=", 1)[1]
    token = re.split(r"[&#\s]", text, maxsplit=1)[0]
    if not token or len(token) > MAX_TOKEN:
        raise EngineError(NOT_OURS)
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        return check(json.loads(raw.decode("utf-8")))
    except (binascii.Error, ValueError) as e:  # ValueError covers bad JSON and bad UTF-8
        raise EngineError(NOT_OURS) from e


def check(item: Any) -> Dict[str, Any]:
    """The shape of a shared item, with a safe name. Its contents are checked by the engine."""
    if not isinstance(item, dict) or item.get("kind") not in KINDS:
        raise EngineError(NOT_OURS)
    kind = item["kind"]
    if kind == "scene":
        colours = item.get("colors")
        if not isinstance(colours, list) or not all(isinstance(c, str) for c in colours):
            raise EngineError(NOT_OURS)
        return {"afterglow": 1, "kind": kind, "name": clean_name(item.get("name"), "Shared scene"),
                "colors": colours, "motion": str(item.get("motion", "flow"))}
    data = item.get("data")
    if not isinstance(data, dict):
        raise EngineError(NOT_OURS)
    body: Dict[str, Any] = {"layers": data.get("layers", [])}
    if data.get("buttons") is not None:
        body["buttons"] = data["buttons"]
    return {"afterglow": 1, "kind": kind, "name": clean_name(item.get("name"), "Shared look"), "data": body}
