"""MiMo ``TTSProvider`` implementation.

Hermes routes ``text_to_speech`` to this class when ``tts.provider: mimo``. The
contract (``agent/tts_provider.py``) is small but has three sharp edges this
module is written around:

* ``is_available()`` runs on every tool listing — it must not do network I/O and
  must not raise;
* ``synthesize()`` must write a *real* container to ``output_path`` (the path's
  extension is what Hermes and the chat platform trust);
* ``stream()`` may run concurrently for consecutive sentences, so it must not
  share mutable state.

The import of ``agent.tts_provider`` is guarded so the package stays importable
(and testable) outside a Hermes runtime.
"""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from typing import Any, Iterator

logger = logging.getLogger(__name__)

PROVIDER_NAME = "mimo"
STREAM_SAMPLE_RATE = 24000

try:  # pragma: no cover - the real Hermes runtime always provides this
    from agent.tts_provider import TTSProvider as _TTSProviderBase

    PROVIDER_BASE_AVAILABLE = True
except Exception:  # noqa: BLE001 - keep the plugin importable in tests / plain Python
    PROVIDER_BASE_AVAILABLE = False

    class _TTSProviderBase:  # type: ignore[no-redef]
        """Fallback with the same surface Hermes would supply."""

        streams_pcm = False
        stream_sample_rate = None

        @property
        def name(self) -> str:  # pragma: no cover - abstract in Hermes
            raise NotImplementedError

        @property
        def display_name(self) -> str:
            return self.name

        def is_available(self) -> bool:
            return True

        def list_voices(self) -> list[dict]:
            return []

        def list_models(self) -> list[dict]:
            return []

        def default_voice(self):
            voices = self.list_voices()
            return voices[0].get("id") if voices else None

        def default_model(self):
            models = self.list_models()
            return models[0].get("id") if models else None

        def get_setup_schema(self) -> dict:
            return {"name": self.display_name, "badge": "", "tag": "", "env_vars": []}

        def synthesize(self, text, output_path, **kwargs) -> str:  # pragma: no cover
            raise NotImplementedError

        def stream(self, text, **kwargs) -> Iterator[bytes]:  # pragma: no cover
            raise NotImplementedError

        def warm(self) -> None:
            return None

        def release(self) -> None:
            return None

        @property
        def voice_compatible(self) -> bool:
            return False


def _extension_for(fmt: str, output_path: str) -> str:
    """Pick the container to write for ``fmt`` (honours the caller's suffix)."""

    suffix = Path(str(output_path or "")).suffix.lower().lstrip(".")
    if fmt == "wav":
        return "wav"
    if fmt == "pcm16":
        return "wav" if suffix in ("wav", "pcm", "") else "pcm"
    # mp3 (default): keep .mp3, but never write MP3 bytes into a .wav path.
    return "mp3" if suffix in ("mp3", "") else suffix


class MimoTTSProvider(_TTSProviderBase):
    """Text-to-speech backend backed by Xiaomi's free MiMo speech models."""

    def __init__(self, config, *, client=None, slot=None):
        self._config = config
        self._client = client
        self._slot = slot
        self._last_meta: dict[str, Any] = {}

    # -- identity ----------------------------------------------------------
    @property
    def name(self) -> str:
        return PROVIDER_NAME

    @property
    def display_name(self) -> str:
        return "Xiaomi MiMo TTS"

    @property
    def config(self):
        return self._config

    @config.setter
    def config(self, value) -> None:
        self._config = value
        self._client = None

    @property
    def slot(self):
        if self._slot is None:
            from .emotion import SLOT

            self._slot = SLOT
        return self._slot

    @property
    def client(self):
        from .client import MimoClient

        if self._client is None:
            self._client = MimoClient(self._config)
        return self._client

    # -- Hermes provider surface ------------------------------------------
    @property
    def streams_pcm(self) -> bool:  # type: ignore[override]
        try:
            return bool(self._config.streams_pcm)
        except Exception:  # noqa: BLE001
            return True

    @property
    def stream_sample_rate(self):  # type: ignore[override]
        return STREAM_SAMPLE_RATE if self.streams_pcm else None

    @property
    def voice_compatible(self) -> bool:  # type: ignore[override]
        try:
            return bool(self._config.voice_compatible)
        except Exception:  # noqa: BLE001
            return True

    def is_available(self) -> bool:
        """Cheap, offline probe: plugin enabled and a key resolvable."""

        try:
            if not self._config.enabled:
                return False
            return bool(self._config.api_key())
        except Exception:  # noqa: BLE001 - the picker calls this on every paint
            logger.debug("is_available() failed", exc_info=True)
            return False

    def list_voices(self) -> list[dict]:
        from .voices import VOICES

        return [dict(entry) for entry in VOICES]

    def list_models(self) -> list[dict]:
        from .voices import MODELS

        return [dict(entry) for entry in MODELS]

    def default_voice(self):
        try:
            return self._config.voice or "mimo_default"
        except Exception:  # noqa: BLE001
            return "mimo_default"

    def default_model(self):
        try:
            return self._config.model
        except Exception:  # noqa: BLE001
            return "mimo-v2.5-tts"

    def get_setup_schema(self) -> dict:
        return {
            "name": self.display_name,
            "badge": "FREE",
            "tag": "小米 MiMo · 限时免费",
            "env_vars": [
                {
                    "key": "MIMO_API_KEY",
                    "prompt": "Xiaomi MiMo API key",
                    "url": "https://platform.xiaomimimo.com",
                }
            ],
        }

    # -- synthesis ---------------------------------------------------------
    def _resolve_for_call(self, *, voice=None, model=None, voice_design=None,
                          voice_sample=None, emotion=None, style_tags=None) -> dict:
        config = self._config
        resolved_model = str(model or config.model)
        resolved_voice = None if resolved_model.endswith("-voicedesign") else (
            str(voice).strip() if isinstance(voice, str) and voice.strip() else config.voice
        )
        captured = ""
        if not (isinstance(emotion, str) and emotion.strip()):
            try:
                captured = self.slot.take(None)
            except Exception:  # noqa: BLE001
                captured = ""
        # The caller's tags win over the configured default; ``None`` means "use
        # the config", an explicit empty list means "no tags for this call".
        if style_tags is None:
            tags = config.style_tags
        else:
            from .prompt import normalize_style_tags

            tags = normalize_style_tags(style_tags)
        return {
            "model": resolved_model,
            "voice": resolved_voice,
            "emotion": captured if captured else (emotion or ""),
            "style_tags": tags,
            "voice_design": voice_design or config.voice_design,
            "voice_sample": voice_sample or config.voice_sample,
            "optimize_text_preview": config.optimize_text_preview,
        }

    def synthesize(
        self,
        text: str,
        output_path: str,
        *,
        voice: str | None = None,
        model: str | None = None,
        speed: float | None = None,
        format: str = "mp3",
        **extra: Any,
    ) -> str:
        from .client import MimoError, wrap_pcm_as_wav
        from .prompt import split_text

        body = str(text or "")
        if not body.strip():
            raise ValueError("MiMo TTS: text is empty")
        started = time.monotonic()
        params = self._resolve_for_call(
            voice=voice, model=model,
            voice_design=extra.get("voice_design"), voice_sample=extra.get("voice_sample"),
            emotion=extra.get("emotion"), style_tags=extra.get("style_tags"),
        )
        client = self.client
        requested = str(format or self._config.format or "mp3").lower()
        if requested not in ("mp3", "wav", "pcm16"):
            requested = self._config.format
        limit = max(1, int(self._config.max_text_length))
        chunks = split_text(body, limit)
        target = str(output_path)
        Path(target).parent.mkdir(parents=True, exist_ok=True)

        audio_bytes: bytes
        written_fmt = requested
        # Raw PCM length when the payload is PCM; drives the exact duration estimate.
        pcm_payload_bytes = 0
        if len(chunks) <= 1:
            audio_bytes = client.synthesize(
                body, emotion=params["emotion"], voice=params["voice"],
                model=params["model"], fmt=requested, style_tags=params["style_tags"],
                voice_design=params["voice_design"], voice_sample=params["voice_sample"],
                optimize_text_preview=params["optimize_text_preview"],
            )
        else:
            # Several chunks: concatenating MP3 frames produces a file many players
            # reject, and there is no audio toolchain we may assume. PCM is the one
            # format that concatenates safely, so every chunk comes back as pcm16 and
            # the result is wrapped in a real WAV container.
            pcm = bytearray()
            for chunk in chunks:
                pcm += client.synthesize(
                    chunk, emotion=params["emotion"], voice=params["voice"],
                    model=params["model"], fmt="pcm16", style_tags=params["style_tags"],
                    voice_design=params["voice_design"], voice_sample=params["voice_sample"],
                    optimize_text_preview=params["optimize_text_preview"],
                )
            pcm_payload_bytes = len(pcm)
            audio_bytes = wrap_pcm_as_wav(bytes(pcm))
            written_fmt = "wav"
            logger.info("MiMo TTS: %d chunks assembled into one WAV", len(chunks))

        # ``synthesize()`` always leaves a *playable container* on disk: raw PCM is
        # only ever handed out by ``stream()``. A ``pcm16`` request is therefore
        # wrapped in a WAV header, and the file is named ``.wav`` so the extension
        # never lies. ``mp3``/``wav`` payloads are already containers — written as-is.
        if written_fmt == "pcm16":
            pcm_payload_bytes = len(audio_bytes)
            audio_bytes = wrap_pcm_as_wav(audio_bytes)
            written_fmt = "wav"

        ext = _extension_for(written_fmt, target)
        if ext and not target.lower().endswith(f".{ext}"):
            # e.g. Hermes asked for .mp3 but the audio is a WAV.
            target = f"{target.rsplit('.', 1)[0]}.{ext}" if "." in Path(target).name else f"{target}.{ext}"
        with open(target, "wb") as handle:
            handle.write(audio_bytes)

        elapsed_ms = int((time.monotonic() - started) * 1000)
        self._last_meta = {
            "model": params["model"],
            "voice": params["voice"] or "",
            "format": written_fmt,
            "requested_format": requested,
            "chars": len(body),
            "chunks": len(chunks),
            "emotion_chars": len(params["emotion"] or ""),
            "style_tags": list(params["style_tags"] or []),
            "bytes": len(audio_bytes),
            # Raw PCM length, when the payload is PCM (0 otherwise). Duration is
            # exact from this even though the file on disk carries a WAV header.
            "pcm_bytes": pcm_payload_bytes,
            "elapsed_ms": elapsed_ms,
        }
        logger.info(
            "MiMo TTS: model=%s voice=%s format=%s chars=%d chunks=%d emotion_chars=%d "
            "tags=%d bytes=%d elapsed_ms=%d",
            params["model"], params["voice"] or "-", written_fmt, len(body), len(chunks),
            len(params["emotion"] or ""), len(params["style_tags"] or []),
            len(audio_bytes), elapsed_ms,
        )
        return target

    def stream(
        self,
        text: str,
        *,
        voice: str | None = None,
        model: str | None = None,
        format: str = "pcm",
        **extra: Any,
    ) -> Iterator[bytes]:
        if str(format or "pcm").lower() not in ("pcm", "pcm16", "s16le", "raw"):
            raise ValueError(f"MiMo TTS streaming only emits pcm16, requested {format!r}")
        body = str(text or "")
        if not body.strip():
            return iter(())
        params = self._resolve_for_call(
            voice=voice, model=model,
            voice_design=extra.get("voice_design"), voice_sample=extra.get("voice_sample"),
            emotion=extra.get("emotion"), style_tags=extra.get("style_tags"),
        )

        def _iterate() -> Iterator[bytes]:
            # A cloned client per call keeps concurrent sentence prefetches
            # isolated while still honouring an injected transport (tests) and
            # any connection settings the user configured.
            client = self.client.clone()
            yield from client.stream_pcm(
                body, emotion=params["emotion"], voice=params["voice"],
                model=params["model"], style_tags=params["style_tags"],
                voice_design=params["voice_design"], voice_sample=params["voice_sample"],
                optimize_text_preview=params["optimize_text_preview"],
            )

        return _iterate()

    # -- lifecycle ---------------------------------------------------------
    def warm(self) -> None:
        return None

    def release(self) -> None:
        return None

    # -- diagnostics -------------------------------------------------------
    @property
    def last_meta(self) -> dict:
        return dict(self._last_meta)


def build_provider(config, *, client=None, slot=None) -> MimoTTSProvider:
    return MimoTTSProvider(config, client=client, slot=slot)


def write_audio_file(path: str, payload: bytes) -> str:
    """Helper used by the tool: mkdir the parent, write, return the path."""

    target = str(path)
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    with open(target, "wb") as handle:
        handle.write(bytes(payload or b""))
    return target


def file_size(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return 0
