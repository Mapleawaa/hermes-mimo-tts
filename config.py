"""Configuration for the MiMo TTS bridge.

Two config surfaces are read, in priority order:

1. ``tts.mimo`` — the section Hermes' own TTS dispatcher reads for a provider
   named ``mimo``.  This is what users normally edit, and the plugin also *writes*
   it through ``/mimo set``.
2. ``plugins.entries.mimo-tts.settings`` — the per-plugin settings namespace, so
   the Desktop plugin page and scripted setups work too.

Hermes' dispatcher only routes ``text_to_speech`` to a plugin provider when
``tts.provider: mimo``, so the plugin never needs to touch that key itself; it
does warn when the two disagree, because that is the #1 "plugin is installed but
nothing happens" support case.
"""

from __future__ import annotations

import copy
import logging
from typing import Any, Callable, Mapping

logger = logging.getLogger(__name__)

DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "api_key": "",
    "base_url": "https://api.xiaomimimo.com/v1",
    "model": "mimo-v2.5-tts",
    "voice": "mimo_default",
    "format": "mp3",
    "max_text_length": 800,
    "timeout": 120,
    "retries": 1,
    "emotion": "",
    "style_tags": [],
    "voice_design": "",
    "voice_sample": "",
    "optimize_text_preview": False,
    "voice_compatible": True,
    "streams_pcm": True,
    "log_requests": False,
}

# Keys ``/mimo set`` may write. Anything not listed is rejected instead of being
# silently persisted into the user's config.yaml.
SETTABLE_KEYS = frozenset({
    "enabled", "api_key", "base_url", "model", "voice", "format", "max_text_length",
    "timeout", "retries", "emotion", "style_tags", "voice_design", "voice_sample",
    "optimize_text_preview", "voice_compatible", "streams_pcm", "log_requests",
})

ENV_KEYS = ("MIMO_API_KEY", "XIAOMI_API_KEY")
DEFAULT_ENV_KEY = "MIMO_API_KEY"

# Roots the runtime refuses to address through ``ctx.get_config`` (see
# ``hermes_cli/plugins_state.py``). Our own ``model`` key collides with one, so it
# is only ever read from ``tts.mimo``.
_RESERVED_SETTING_ROOTS = frozenset({"model", "plugins", "security", "settings"})

MODELS = ("mimo-v2.5-tts", "mimo-v2.5-tts-voicedesign", "mimo-v2.5-tts-voiceclone")
VALID_FORMATS = ("mp3", "wav", "pcm16")


def deep_merge(base: Mapping[str, Any], override: Mapping[str, Any] | None) -> dict:
    result = copy.deepcopy(dict(base))
    if not isinstance(override, Mapping):
        return result
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("1", "true", "yes", "on", "y"):
            return True
        if lowered in ("0", "false", "no", "off", "n"):
            return False
    if isinstance(value, (int, float)):
        return bool(value)
    return default


def _as_int(value: Any, default: int, *, minimum: int | None = None) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    if minimum is not None and number < minimum:
        return default
    return number


def _as_tags(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [part.strip() for part in value.replace("，", ",").split(",") if part.strip()]
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    return []


class Config:
    """Immutable view over the merged settings."""

    def __init__(self, data: Mapping[str, Any] | None = None):
        self._data = deep_merge(DEFAULTS, data)

    # -- generic -----------------------------------------------------------
    def get(self, path: str, default: Any = None) -> Any:
        current: Any = self._data
        for part in str(path).split("."):
            if not isinstance(current, Mapping) or part not in current:
                return default
            current = current[part]
        return default if current is None else current

    def to_dict(self) -> dict:
        return copy.deepcopy(self._data)

    # -- typed -------------------------------------------------------------
    @property
    def enabled(self) -> bool:
        return _as_bool(self._data.get("enabled"), True)

    @property
    def base_url(self) -> str:
        return str(self._data.get("base_url") or DEFAULTS["base_url"]).rstrip("/")

    @property
    def model(self) -> str:
        model = str(self._data.get("model") or DEFAULTS["model"]).strip()
        return model if model in MODELS else DEFAULTS["model"]

    @property
    def voice(self) -> str:
        return str(self._data.get("voice") or DEFAULTS["voice"]).strip()

    @property
    def format(self) -> str:
        fmt = str(self._data.get("format") or DEFAULTS["format"]).strip().lower()
        return fmt if fmt in VALID_FORMATS else DEFAULTS["format"]

    @property
    def max_text_length(self) -> int:
        return _as_int(self._data.get("max_text_length"), DEFAULTS["max_text_length"], minimum=1)

    @property
    def timeout(self) -> int:
        return _as_int(self._data.get("timeout"), DEFAULTS["timeout"], minimum=1)

    @property
    def retries(self) -> int:
        return max(0, _as_int(self._data.get("retries"), DEFAULTS["retries"]))

    @property
    def emotion(self) -> str:
        return str(self._data.get("emotion") or "").strip()

    @property
    def style_tags(self) -> list[str]:
        return _as_tags(self._data.get("style_tags"))

    @property
    def voice_design(self) -> str:
        return str(self._data.get("voice_design") or "").strip()

    @property
    def voice_sample(self) -> str:
        return str(self._data.get("voice_sample") or "").strip()

    @property
    def optimize_text_preview(self) -> bool:
        return _as_bool(self._data.get("optimize_text_preview"), False)

    @property
    def voice_compatible(self) -> bool:
        return _as_bool(self._data.get("voice_compatible"), True)

    @property
    def streams_pcm(self) -> bool:
        return _as_bool(self._data.get("streams_pcm"), True)

    @property
    def log_requests(self) -> bool:
        return _as_bool(self._data.get("log_requests"), False)

    # -- credentials -------------------------------------------------------
    def api_key(self, get_secret: Callable[[str], Any] | None = None) -> str:
        """Explicit config → ``MIMO_API_KEY`` → ``XIAOMI_API_KEY``.

        Reading goes through ``agent.secret_scope.get_secret`` when Hermes provides
        it so profile-scoped credentials work; otherwise ``os.environ``. Never
        touches ``.env`` or ``auth.json`` directly.
        """

        explicit = str(self._data.get("api_key") or "").strip()
        if explicit:
            return explicit
        for name in ENV_KEYS:
            value = ""
            if callable(get_secret):
                try:
                    value = str(get_secret(name) or "").strip()
                except Exception:  # noqa: BLE001 - credential probes must never raise
                    value = ""
            if not value:
                try:
                    import os

                    value = str(os.environ.get(name) or "").strip()
                except Exception:  # noqa: BLE001
                    value = ""
            if value:
                return value
        return ""

    def with_values(self, **changes: Any) -> "Config":
        return Config(deep_merge(self._data, changes))

    # -- persistence -------------------------------------------------------
    def save_to_hermes_config(self, **changes: Any) -> bool:
        """Persist ``tts.mimo.<key>`` through Hermes' config writer.

        The plugin never hand-edits YAML: ``load_config``/``save_config`` own the
        lock, managed-mode refusal and default stripping. Returns False (and logs)
        when Hermes is unavailable, so the caller can fall back to a live reload.
        """

        if not changes:
            return True
        try:  # pragma: no cover - only inside a Hermes runtime
            from hermes_cli.config import load_config, save_config

            current = load_config() or {}
            tts = current.get("tts")
            if not isinstance(tts, dict):
                tts = {}
                current["tts"] = tts
            section = tts.get("mimo")
            if not isinstance(section, dict):
                section = {}
                tts["mimo"] = section
            section.update(changes)
            save_config(current, merge_existing=True)
            logger.info("saved tts.mimo.%s", ", ".join(sorted(changes)))
            return True
        except Exception:  # noqa: BLE001 - a failed save must not break the command
            logger.warning("could not save tts.mimo.%r", sorted(changes), exc_info=True)
            return False


def _read_section(get_config: Callable[..., Any] | None, key: str) -> dict:
    if not callable(get_config):
        return {}
    try:
        value = get_config(key, None)
    except TypeError:
        try:
            value = get_config(key)
        except Exception:  # noqa: BLE001
            logger.debug("get_config(%r) failed", key, exc_info=True)
            return {}
    except Exception:  # noqa: BLE001
        logger.debug("get_config(%r) failed", key, exc_info=True)
        return {}
    return dict(value) if isinstance(value, Mapping) else {}


def _read_plugin_settings(get_config: Callable[..., Any] | None) -> dict:
    """Per-key reads of ``plugins.entries.mimo-tts.settings``.

    ``ctx.get_config`` is already scoped to that namespace, so each known key is
    read individually. Two traps the runtime enforces:

    * the bare path ``"settings"`` is rejected ("Rejected config path ...
      global, cross-plugin, and traversal paths are forbidden");
    * reserved roots (``model`` / ``plugins`` / ``security`` / ``settings``) can
      never be addressed at all, so a key such as our own ``model`` is skipped
      here and comes from ``tts.mimo.model`` instead.
    """

    if not callable(get_config):
        return {}
    settings: dict[str, Any] = {}
    for key, default in DEFAULTS.items():
        if key in _RESERVED_SETTING_ROOTS:
            continue
        try:
            value = get_config(key, None)
        except TypeError:
            try:
                value = get_config(key)
            except Exception:  # noqa: BLE001
                continue
        except Exception:  # noqa: BLE001
            continue
        if value is None or value == default:
            continue
        settings[key] = value
    return settings


def build_config(
    get_config: Callable[..., Any] | None = None,
    overrides: Mapping[str, Any] | None = None,
    config: Config | Mapping[str, Any] | None = None,
) -> Config:
    """Merge defaults ← ``tts.mimo`` ← plugin settings ← overrides."""

    if isinstance(config, Config):
        return config
    if isinstance(config, Mapping):
        return Config(config)

    merged: dict[str, Any] = {}
    tts_section = _read_section_from_hermes()
    if tts_section:
        merged = deep_merge(merged, tts_section)
    plugin_settings = _read_plugin_settings(get_config)
    if plugin_settings:
        merged = deep_merge(merged, plugin_settings)
    if overrides:
        merged = deep_merge(merged, overrides)
    return Config(merged)


def _read_section_from_hermes() -> dict:
    """The ``tts.mimo`` section — what Hermes' dispatcher itself reads."""

    section = load_hermes_tts_config().get("mimo")
    return dict(section) if isinstance(section, Mapping) else {}


def load_hermes_tts_config() -> dict:
    """The whole ``tts`` section from ``config.yaml`` ({} when unavailable)."""

    try:  # pragma: no cover - only inside a Hermes runtime
        from hermes_cli.config import load_config

        return dict((load_config() or {}).get("tts") or {})
    except Exception:  # noqa: BLE001
        logger.debug("could not load tts config", exc_info=True)
        return {}


def configured_provider() -> str:
    """``tts.provider`` as configured (lower-cased), or ``""``."""

    return str(load_hermes_tts_config().get("provider") or "").strip().lower()
