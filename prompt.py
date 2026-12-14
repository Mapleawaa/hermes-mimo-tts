"""Prompt assembly for MiMo TTS.

MiMo's speech models take a two-message conversation:

* ``role: user``      — an optional natural-language *direction* (tone, mood,
                        character, pacing). Never spoken aloud.
* ``role: assistant`` — the text to speak. Style/audio tags live inline here.

Keeping this in one small module makes the prompt rules testable without any
HTTP, and gives the tool, the provider and the docs a single source of truth.
"""

from __future__ import annotations

import re
from typing import Iterable, Mapping, Sequence

MAX_EMOTION_CHARS = 500
MAX_TAG_CHARS = 40

# A leading style tag: full-width （）, half-width (), or []. MiMo documents all
# three. Only the *start* of the text is inspected — inline tags are passed
# through untouched so the user's own [laughter] / （叹气） markers keep working.
_LEADING_TAG_RE = re.compile(r"^\s*[（(\[]([^）)\]]{1,120})[）)\]]\s*")
_TAG_UNSAFE_RE = re.compile(r"[（()）\[\]\r\n\t]+")
_SENTENCE_END_RE = re.compile(r"(?<=[。！？!?；;…~～\.])(?=\s*[^\s。！？!?；;…~～\.])")


def normalize_style_tags(tags: Iterable[str] | str | None) -> list[str]:
    """Clean, de-duplicate and order-preserve style tags."""

    if tags is None:
        return []
    if isinstance(tags, str):
        items = re.split(r"[,，、;；\s]+", tags)
    elif isinstance(tags, (list, tuple, set)):
        items = [str(item) for item in tags]
    else:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        cleaned = _TAG_UNSAFE_RE.sub(" ", str(item)).strip()
        cleaned = re.sub(r"\s{2,}", " ", cleaned)[:MAX_TAG_CHARS]
        if not cleaned:
            continue
        key = cleaned.casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(cleaned)
    return out


def leading_style_tags(text: str) -> list[str]:
    """Style tags already present at the start of ``text`` (never raises)."""

    if not isinstance(text, str):
        return []
    match = _LEADING_TAG_RE.match(text)
    if not match:
        return []
    return normalize_style_tags(re.split(r"[\s,，、;；]+", match.group(1)))


def strip_leading_style_tag(text: str) -> str:
    if not isinstance(text, str):
        return ""
    match = _LEADING_TAG_RE.match(text)
    return text[match.end():] if match else text


def build_assistant_text(text: str, style_tags: Iterable[str] | str | None = None) -> str:
    """Return the spoken text with exactly one leading style tag block.

    * tags given and text already starts with a tag → merged into one block;
    * tags given and no leading tag → prefixed;
    * no tags → text returned verbatim (the user's own tags win).
    """

    body = str(text or "")
    tags = normalize_style_tags(style_tags)
    if not tags:
        return body
    existing = leading_style_tags(body)
    if existing:
        body = strip_leading_style_tag(body)
        merged = normalize_style_tags([*existing, *tags])
    else:
        merged = tags
    return f"（{' '.join(merged)}）{body}"


def build_emotion(*candidates: str | None) -> str:
    """First non-empty direction, trimmed and bounded; ``""`` when none set."""

    for candidate in candidates:
        if isinstance(candidate, str):
            text = candidate.strip()
            if text:
                return text[:MAX_EMOTION_CHARS]
    return ""


def build_messages(
    text: str,
    *,
    emotion: str = "",
    style_tags: Iterable[str] | str | None = None,
    model: str = "mimo-v2.5-tts",
    include_assistant: bool = True,
) -> list[dict]:
    """Build the MiMo ``messages`` array.

    The ``user`` message is omitted entirely when there is no direction — with the
    exception of ``-voicedesign``, whose user message *is* the voice description
    and is therefore mandatory.
    """

    messages: list[dict] = []
    direction = build_emotion(emotion)
    if model.endswith("-voicedesign"):
        messages.append({"role": "user", "content": direction})
    elif direction:
        messages.append({"role": "user", "content": direction})
    if include_assistant:
        messages.append({"role": "assistant", "content": build_assistant_text(text, style_tags)})
    return messages


def split_text(text: str, limit: int, *, preserve_exact: bool = True) -> list[str]:
    """Split ``text`` into chunks of at most ``limit`` characters.

    Prefers sentence boundaries, then any whitespace, then a hard cut — never
    drops a character, so ``"".join(chunks) == text`` (when ``preserve_exact``).
    """

    body = str(text or "")
    if not body:
        return []
    try:
        size = int(limit)
    except (TypeError, ValueError):
        size = 800
    if size <= 0:
        size = 800
    if len(body) <= size:
        return [body]

    chunks: list[str] = []
    remaining = body
    while len(remaining) > size:
        window = remaining[:size]
        cut = 0
        for match in _SENTENCE_END_RE.finditer(window):
            cut = match.end()
        if not cut:
            cut = window.rfind(" ")
        if not cut:
            cut = window.rfind("\n")
        if cut <= 0:
            cut = size
        chunk = remaining[:cut]
        if preserve_exact or chunk.strip():
            chunks.append(chunk)
        remaining = remaining[cut:]
    if remaining:
        chunks.append(remaining)
    return [chunk for chunk in chunks if chunk]


def describe_messages(messages: Sequence[Mapping]) -> str:
    """Short, content-free summary for logs (never includes the spoken text)."""

    parts = []
    for message in messages:
        role = str(message.get("role") or "?")
        content = message.get("content")
        length = len(content) if isinstance(content, str) else 0
        parts.append(f"{role}:{length}")
    return ",".join(parts)
