"""Runtime assembly: provider registration, tool, command, middleware.

Everything here is fail-open. ``register(ctx)`` is the single entry point Hermes
calls; a raised exception there disables the whole plugin, so each piece is
registered inside its own guard and a missing surface (older Hermes without
``register_tts_provider``, say) only disables that one piece.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Mapping

from . import paths
from .config import Config, build_config, configured_provider
from .emotion import SLOT

logger = logging.getLogger(__name__)

PROVIDER_NAME = "mimo"


def _secret_getter(ctx):
    """Resolve ``get_secret`` from the public secret scope, tolerating absence."""

    try:  # pragma: no cover - provided by the Hermes runtime
        from agent.secret_scope import get_secret

        return get_secret
    except Exception:  # noqa: BLE001
        hook = getattr(ctx, "get_secret", None) if ctx is not None else None
        return hook if callable(hook) else None


class MimoTtsPlugin:
    """Owns the config, provider instance and registration side effects."""

    def __init__(self, ctx=None, *, config: Config | Mapping[str, Any] | None = None,
                 provider=None, slot=None, client=None):
        self.ctx = ctx
        self._secret_getter = _secret_getter(ctx)
        self.config = self._build_config(config, ctx)
        self.slot = slot or SLOT
        self._provider = provider
        self._client = client
        self.registered: dict[str, bool] = {}

    # -- config ------------------------------------------------------------
    def _build_config(self, config, ctx) -> Config:
        if config is not None:
            base = build_config(config=config)
        else:
            getter = getattr(ctx, "get_config", None) if ctx is not None else None
            base = build_config(get_config=getter)
        return Config({**base.to_dict(), "api_key": base.api_key(self._secret_getter)})

    def reload_config(self) -> Config:
        self.config = self._build_config(None, self.ctx)
        if self._provider is not None:
            try:
                self._provider.config = self.config
            except Exception:  # noqa: BLE001
                logger.debug("provider config refresh failed", exc_info=True)
        return self.config

    def save_settings(self, **changes: Any) -> bool:
        """Persist ``tts.mimo.<key>`` through Hermes' config writer.

        Delegates to :meth:`Config.save_to_hermes_config` so the persistence rule
        lives in one place; never hand-edits YAML.
        """

        if not changes:
            return True
        try:
            return bool(self.config.save_to_hermes_config(**changes))
        except Exception:  # noqa: BLE001
            logger.warning("mimo-tts: could not save settings %r", sorted(changes), exc_info=True)
            return False

    # -- provider ----------------------------------------------------------
    @property
    def provider(self):
        if self._provider is None:
            from .provider import build_provider

            self._provider = build_provider(self.config, client=self._client, slot=self.slot)
        return self._provider

    def configured_provider(self) -> str:
        return configured_provider()

    # -- surfaces ----------------------------------------------------------
    def speak(self, text: str, **kwargs) -> str:
        from .tools import mimo_speech

        return mimo_speech(self, {"text": text, **kwargs})

    def on_tool_request(self, **kwargs):
        """``tool_request`` middleware: capture ``text_to_speech(instructions=...)``.

        Hermes forwards ``instructions`` only to its built-in OpenAI backend, so a
        plugin provider never sees the user's style direction. This middleware
        stashes it for the synthesis that follows. It never rewrites arguments —
        returning None means "no change".
        """

        try:
            if str(kwargs.get("tool_name") or "") != "text_to_speech":
                return None
            args = kwargs.get("args")
            if not isinstance(args, Mapping):
                return None
            instructions = args.get("instructions")
            if not isinstance(instructions, str) or not instructions.strip():
                return None
            self.slot.put(kwargs.get("session_id") or "", instructions.strip())
            logger.debug("mimo-tts: captured TTS instructions (%d chars)", len(instructions))
        except Exception:  # noqa: BLE001 - middleware must fail open
            logger.warning("mimo-tts: tool_request middleware failed", exc_info=True)
        return None

    def register(self, ctx) -> None:
        self.ctx = ctx
        self._secret_getter = _secret_getter(ctx)

        register_tts = getattr(ctx, "register_tts_provider", None)
        if callable(register_tts):
            try:
                register_tts(self.provider)
                self.registered["tts_provider"] = True
                logger.info("mimo-tts: registered TTS provider '%s'", PROVIDER_NAME)
            except Exception:  # noqa: BLE001
                logger.warning("mimo-tts: register_tts_provider failed", exc_info=True)
        else:  # pragma: no cover - only on Hermes builds without the plugin TTS surface
            logger.warning("mimo-tts: this Hermes build has no register_tts_provider(); "
                           "text_to_speech will not route here")

        register_tool = getattr(ctx, "register_tool", None)
        if callable(register_tool):
            try:
                from . import schemas
                from .tools import mimo_speech

                register_tool(
                    name="mimo_speech",
                    toolset="tts",
                    schema=schemas.MIMO_SPEECH,
                    handler=lambda args, **kwargs: mimo_speech(self, args, **kwargs),
                    check_fn=self._tool_available,
                    description="Speak text with Xiaomi MiMo TTS (free)",
                    emoji="🗣️",
                )
                self.registered["tool"] = True
            except Exception:  # noqa: BLE001
                logger.warning("mimo-tts: register_tool failed", exc_info=True)

        register_command = getattr(ctx, "register_command", None)
        if callable(register_command):
            try:
                from . import commands

                register_command(
                    commands.COMMAND_NAME,
                    lambda raw: commands.handle(self, raw),
                    description="小米 MiMo 语音合成：状态、音色、情感与试听",
                )
                self.registered["command"] = True
            except Exception:  # noqa: BLE001
                logger.warning("mimo-tts: register_command failed", exc_info=True)

        register_middleware = getattr(ctx, "register_middleware", None)
        if callable(register_middleware):
            try:
                register_middleware("tool_request", self.on_tool_request)
                self.registered["middleware"] = True
            except Exception:  # noqa: BLE001
                logger.warning("mimo-tts: register_middleware failed", exc_info=True)

        try:
            logger.info(
                "mimo-tts 1.0.0 loaded (model=%s voice=%s key=%s audio=%s)",
                self.config.model, self.config.voice,
                "set" if self.config.api_key() else "missing", paths.audio_dir(),
            )
        except Exception:  # noqa: BLE001
            logger.info("mimo-tts 1.0.0 loaded")

    def _tool_available(self) -> bool:
        """``check_fn`` for ``mimo_speech``: hidden when there is no key."""

        try:
            return bool(self.config.enabled and self.config.api_key())
        except Exception:  # noqa: BLE001
            return False

    # -- diagnostics -------------------------------------------------------
    def status(self) -> dict:
        from .tools import mimo_status

        return mimo_status(self)


_PLUGIN: MimoTtsPlugin | None = None


def get_plugin() -> MimoTtsPlugin | None:
    return _PLUGIN


def create_plugin(ctx=None, **kwargs) -> MimoTtsPlugin:
    global _PLUGIN
    plugin = MimoTtsPlugin(ctx, **kwargs)
    _PLUGIN = plugin
    return plugin


def dumps(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False)
