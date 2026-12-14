"""``mimo_speech`` tool handler.

Deliberately thin: it resolves the effective configuration, asks the provider for
audio, writes it under the plugin data dir, and returns the envelope Hermes needs
to deliver a voice message. It never raises — tool handlers must always return a
JSON string.

The ``[[audio_as_voice]]\nMEDIA:<path>`` media tag is the same protocol the
built-in ``text_to_speech`` tool uses, so delivery (Telegram voice bubbles,
Discord attachments, CLI file paths) behaves identically.
"""

from __future__ import annotations

import json
import logging
import time

from . import paths

logger = logging.getLogger(__name__)


def _error(message: str, **extra) -> str:
    payload = {"success": False, "error": str(message)[:1000], "provider": "mimo"}
    payload.update({key: value for key, value in extra.items() if value is not None})
    return json.dumps(payload, ensure_ascii=False)


def _media_tag(file_path: str, voice_compatible: bool) -> str:
    tag = f"MEDIA:{file_path}"
    return f"[[audio_as_voice]]\n{tag}" if voice_compatible else tag


def mimo_speech(plugin, args: dict, **kwargs) -> str:
    """Synthesize one utterance and return a delivery envelope as JSON."""

    try:
        args = args if isinstance(args, dict) else {}
        text = str(args.get("text") or "").strip()
        if not text:
            return _error("text is required")
        config = plugin.config
        if not config.enabled:
            return _error("mimo-tts plugin is disabled (plugins.enabled / tts.mimo.enabled)")
        if not config.api_key():
            return _error(
                "MIMO_API_KEY is not set. Create a key at https://platform.xiaomimimo.com "
                "and add it to ~/.hermes/.env, or set tts.mimo.api_key."
            )

        started = time.monotonic()
        requested_model = str(args.get("model") or config.model)
        requested_fmt = str(config.format or "mp3").lower()
        suffix = {"mp3": "mp3", "wav": "wav", "pcm16": "wav"}.get(requested_fmt, "mp3")
        output = args.get("output_path")
        file_path = str(output) if isinstance(output, str) and output.strip() else str(
            paths.audio_path(suffix)
        )

        provider = plugin.provider
        file_path = provider.synthesize(
            text,
            file_path,
            voice=args.get("voice") or None,
            model=requested_model,
            format=requested_fmt,
            emotion=args.get("emotion") or "",
            voice_design=args.get("voice_design") or None,
            voice_sample=args.get("voice_sample") or None,
            style_tags=args.get("style_tags"),
        )
        voice_compatible = bool(getattr(provider, "voice_compatible", False))
        meta = getattr(provider, "last_meta", {}) or {}
        return json.dumps(
            {
                "success": True,
                "file_path": file_path,
                "media_tag": _media_tag(file_path, voice_compatible),
                "voice_compatible": voice_compatible,
                "provider": "mimo",
                "model": meta.get("model") or requested_model,
                "voice": meta.get("voice") or "",
                "emotion": meta.get("emotion") or args.get("emotion") or "",
                "style_tags": meta.get("style_tags") or [],
                "format": meta.get("format") or requested_fmt,
                "chars": meta.get("chars") or len(text),
                "seconds": _estimate_seconds(meta, config),
                "bytes": meta.get("bytes") or 0,
                "elapsed_ms": meta.get("elapsed_ms")
                or int((time.monotonic() - started) * 1000),
            },
            ensure_ascii=False,
        )
    except Exception as exc:  # noqa: BLE001 - tool handlers must answer with JSON
        logger.warning("mimo_speech failed", exc_info=True)
        status = getattr(exc, "status_code", None)
        kind = getattr(exc, "kind", None)
        return _error(str(exc), status_code=status, error_kind=kind)


def _estimate_seconds(meta: dict, config) -> float:
    """Rough spoken duration: MiMo outputs 24 kHz int16 mono PCM.

    ``pcm_bytes / 48000`` is exact for a PCM payload. The wrapper reports the raw
    PCM length separately because the file on disk carries a 44-byte WAV header.
    For real MP3/WAV payloads we fall back to a characters-per-second estimate
    (Chinese ≈ 4.5 chars/s, English ≈ 14 chars/s — a weighted 5 chars/s is close
    enough for a UI hint).
    """

    try:
        pcm_bytes = int(meta.get("pcm_bytes") or 0)
        if pcm_bytes > 0:
            return round(pcm_bytes / (24000 * 2), 2)
        fmt = str(meta.get("requested_format") or meta.get("format") or config.format or "mp3").lower()
        size = int(meta.get("bytes") or 0)
        if fmt in ("pcm16", "pcm") and size > 0:
            return round(size / (24000 * 2), 2)
        chars = int(meta.get("chars") or 0)
        if chars > 0:
            return round(chars / 5.0, 2)
    except Exception:  # noqa: BLE001 - an estimate must never fail a call
        pass
    return 0.0


def mimo_status(plugin) -> dict:
    """Shared by ``/mimo`` and the CLI: a JSON-safe status snapshot."""

    config = plugin.config
    try:
        provider = plugin.provider
        meta = getattr(provider, "last_meta", {}) or {}
    except Exception:  # noqa: BLE001
        meta = {}
    return {
        "enabled": config.enabled,
        "available": bool(config.api_key()),
        "api_key_env": "MIMO_API_KEY" if config.api_key() else "",
        "model": config.model,
        "voice": config.voice,
        "format": config.format,
        "emotion": config.emotion,
        "style_tags": config.style_tags,
        "max_text_length": config.max_text_length,
        "voice_compatible": config.voice_compatible,
        "streams_pcm": config.streams_pcm,
        "base_url": config.base_url,
        "tts_provider": plugin.configured_provider(),
        "audio_dir": str(paths.audio_dir()),
        "last": meta,
    }
