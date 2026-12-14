"""Filesystem locations for the MiMo TTS plugin.

Audio is written outside the plugin install tree: ``hermes plugins update`` /
``remove`` replace that directory, so user-visible artifacts must live under the
per-plugin data root.
"""

from __future__ import annotations

import logging
import os
import tempfile
from pathlib import Path

logger = logging.getLogger(__name__)

PLUGIN_ID = "mimo-tts"
ENV_DATA_DIR = "HERMES_MIMO_TTS_DATA_DIR"

_hermes_plugin_data_dir = None


def _resolve_plugin_data_dir():
    global _hermes_plugin_data_dir
    if _hermes_plugin_data_dir is not None:
        return _hermes_plugin_data_dir
    try:  # pragma: no cover - only available inside a Hermes runtime
        from plugins.plugin_storage import plugin_data_dir as _pdd  # type: ignore

        _hermes_plugin_data_dir = _pdd
    except Exception:  # noqa: BLE001 - optional integration, plugin stays importable
        _hermes_plugin_data_dir = False
    return _hermes_plugin_data_dir


def hermes_home() -> Path:
    override = os.environ.get("HERMES_HOME", "").strip()
    if override:
        return Path(override).expanduser()
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if os.name == "nt" and local:
        return Path(local) / "hermes"
    return Path.home() / ".hermes"


def data_dir() -> Path:
    """Resolution: env override → Hermes helper → ``<HERMES_HOME>/plugin-data/<id>``."""

    override = os.environ.get(ENV_DATA_DIR, "").strip()
    if override:
        path = Path(override).expanduser()
    else:
        helper = _resolve_plugin_data_dir()
        if helper:
            try:  # pragma: no cover - only available inside Hermes
                path = Path(helper(PLUGIN_ID))
            except Exception:  # noqa: BLE001
                logger.debug("plugin_data_dir() failed; falling back", exc_info=True)
                path = hermes_home() / "plugin-data" / PLUGIN_ID
        else:
            path = hermes_home() / "plugin-data" / PLUGIN_ID
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        logger.warning("cannot create plugin data dir %s", path, exc_info=True)
    return path


def audio_dir() -> Path:
    path = data_dir() / "audio"
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        logger.warning("cannot create audio dir %s", path, exc_info=True)
    return path


def audio_path(suffix: str = "mp3") -> Path:
    """Unique output path under the audio dir (``mimo_<utc>_<rand>.<suffix>``)."""

    from datetime import datetime, timezone
    import secrets

    stem = f"mimo_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S_%f')}_{secrets.token_hex(3)}"
    return audio_dir() / f"{stem}.{suffix.lstrip('.') or 'mp3'}"


def temp_dir() -> Path:
    """Scratch directory for multi-chunk assembly (inside the data dir)."""

    path = data_dir() / "tmp"
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        logger.warning("cannot create temp dir %s; using system temp", path, exc_info=True)
        return Path(tempfile.mkdtemp(prefix="mimo-tts-"))
    return path
