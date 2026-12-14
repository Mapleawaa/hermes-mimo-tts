"""mimo-tts — Xiaomi MiMo-V2.5-TTS bridge for Hermes Agent.

Why this plugin exists: Hermes ships a handful of TTS backends (Edge, OpenAI,
ElevenLabs, MiniMax, Mistral, Gemini, xAI, local Piper/NeuTTS/KittenTTS). MiMo's
speech models are free for now and take a natural-language *acting direction*
alongside the text, but the API is an OpenAI-compatible **chat completion with an
``audio`` parameter** instead of ``/v1/audio/speech`` — so it cannot be expressed
as a command provider or a simple HTTP swap.

What it adds:

1. a ``TTSProvider`` named ``mimo`` (``ctx.register_tts_provider``), so setting
   ``tts.provider: mimo`` routes the built-in ``text_to_speech`` tool, automatic
   reply speech, voice-mode streaming and gateway voice bubbles to MiMo;
2. the ``mimo_speech`` tool, for when the model decides to answer with its voice
   and wants explicit control over ``emotion`` / ``style_tags`` / cloned voices;
3. a ``tool_request`` middleware that recovers ``text_to_speech(instructions=...)``
   (Hermes only forwards it to its built-in OpenAI backend) and feeds it to MiMo as
   the style direction;
4. ``/mimo`` for status, voice/model/emotion selection and a quick listen.

Everything is standard library only. Docs: ``docs/MIMO-TTS.md``.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

__version__ = "1.0.0"

__all__ = [
    "register",
    "MimoTtsPlugin",
    "get_plugin",
    "Config",
    "DEFAULTS",
    "MimoClient",
    "MimoTTSProvider",
    "EmotionSlot",
]


def register(ctx) -> None:
    """Hermes entry point — called exactly once at plugin load."""

    try:
        from .plugin import create_plugin

        plugin = create_plugin(ctx)
        plugin.register(ctx)
    except Exception:  # noqa: BLE001 - never take the agent down with us
        logger.warning("mimo-tts failed to initialise", exc_info=True)


def get_plugin():
    from .plugin import get_plugin as _get

    return _get()


def __getattr__(name):
    """Lazily expose the public classes (keeps plugin discovery light)."""

    if name == "MimoTtsPlugin":
        from .plugin import MimoTtsPlugin

        return MimoTtsPlugin
    if name == "Config":
        from .config import Config

        return Config
    if name == "DEFAULTS":
        from .config import DEFAULTS

        return DEFAULTS
    if name == "MimoClient":
        from .client import MimoClient

        return MimoClient
    if name == "MimoTTSProvider":
        from .provider import MimoTTSProvider

        return MimoTTSProvider
    if name == "EmotionSlot":
        from .emotion import EmotionSlot

        return EmotionSlot
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
