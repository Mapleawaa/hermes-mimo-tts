"""Shared test harness for the ``mimo-tts`` Hermes plugin.

The plugin lives in a directory whose name contains a hyphen (``mimo-tts/``), so
it cannot be imported with a normal ``import`` statement.  :func:`load_plugin`
loads ``mimo-tts/__init__.py`` through ``importlib`` with
``submodule_search_locations`` pointing at that directory, which makes the
package's relative imports (``from . import client``) work.

Hermes is not installed in the test environment.  Before the plugin is loaded
this module injects minimal stand-ins for the two Hermes integration surfaces the
plugin declares in SPEC §3/§7:

* ``agent.tts_provider.TTSProvider`` — the provider base class;
* ``agent.secret_scope.get_secret`` — the documented secret reader.

Everything here is standard library only.  Tests must never touch the real
``~/.hermes`` directory: :class:`PluginTestCase` points both
``HERMES_MIMO_TTS_DATA_DIR`` and ``HERMES_HOME`` at a fresh temporary directory
and removes the MiMo API-key environment variables.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

PLUGIN_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = PLUGIN_DIR.parent
PLUGIN_PACKAGE = "mimo_tts_pkg"
PLUGIN_ID = "mimo-tts"
ENV_DATA_DIR = "HERMES_MIMO_TTS_DATA_DIR"
ENV_HOME = "HERMES_HOME"
API_KEY_ENV_VARS = ("MIMO_API_KEY", "XIAOMI_API_KEY")

PROVIDER_NAME = "mimo"
PROVIDER_DISPLAY_NAME = "Xiaomi MiMo TTS"
STREAM_SAMPLE_RATE = 24000

#: Names Hermes already ships; a plugin provider must never shadow one of them.
BUILTIN_PROVIDER_NAMES = frozenset(
    {
        "edge",
        "elevenlabs",
        "openai",
        "minimax",
        "xai",
        "mistral",
        "gemini",
        "neutts",
        "kittentts",
        "piper",
        "deepinfra",
    }
)

DEFAULT_MODEL = "mimo-v2.5-tts"
VOICEDESIGN_MODEL = "mimo-v2.5-tts-voicedesign"
VOICECLONE_MODEL = "mimo-v2.5-tts-voiceclone"
DEFAULT_BASE_URL = "https://api.xiaomimimo.com/v1"

PRESET_VOICES = ("冰糖", "茉莉", "苏打", "白桦", "Mia", "Chloe", "Milo", "Dean")
MODELS = (DEFAULT_MODEL, VOICEDESIGN_MODEL, VOICECLONE_MODEL)

_loaded: dict[str, Any] = {}


# ---------------------------------------------------------------------------
# Hermes stubs (installed before the plugin is imported)
# ---------------------------------------------------------------------------
class _StubTTSProvider:
    """Minimal ``agent.tts_provider.TTSProvider`` stand-in.

    Mirrors the attribute surface documented in SPEC §7.  The real base class
    lives in Hermes; tests only need the plugin to be able to subclass it and
    for ``FakeCtx.register_tts_provider`` to type-check against it.
    """

    name = ""
    display_name = ""
    voice_compatible = False
    streams_pcm = False
    stream_sample_rate = STREAM_SAMPLE_RATE

    def is_available(self) -> bool:  # pragma: no cover - overridden by plugin
        return True

    def list_voices(self) -> list[dict]:  # pragma: no cover
        return []

    def list_models(self) -> list[dict]:  # pragma: no cover
        return []

    def get_setup_schema(self) -> dict:  # pragma: no cover
        return {}

    def synthesize(self, text: str, output_path: str, **kwargs: Any) -> str:
        raise NotImplementedError

    def stream(self, text: str, **kwargs: Any):
        raise NotImplementedError

    def warm(self) -> None:  # pragma: no cover
        return None

    def release(self) -> None:  # pragma: no cover
        return None


#: Environment fallback used by the ``agent.secret_scope`` stub.
_SECRET_ENV_FALLBACK = True


def install_agent_stubs() -> None:
    """Inject the minimal Hermes modules the plugin imports at import time.

    Idempotent: loading several test modules reuses the same stubs.
    """

    agent_mod = sys.modules.get("agent")
    if agent_mod is None:
        agent_mod = types.ModuleType("agent")
        agent_mod.__path__ = []  # type: ignore[attr-defined]  # mark as package
        agent_mod.__doc__ = "stub package injected by tests/mimo_harness.py"
        sys.modules["agent"] = agent_mod

    tts_mod = sys.modules.get("agent.tts_provider")
    if tts_mod is None:
        tts_mod = types.ModuleType("agent.tts_provider")
        tts_mod.TTSProvider = _StubTTSProvider
        tts_mod.__doc__ = "stub TTSProvider base injected by tests/mimo_harness.py"
        sys.modules["agent.tts_provider"] = tts_mod
        setattr(agent_mod, "tts_provider", tts_mod)

    secret_mod = sys.modules.get("agent.secret_scope")
    if secret_mod is None:
        secret_mod = types.ModuleType("agent.secret_scope")

        def get_secret(name: str, default: Any = None) -> Any:
            if _SECRET_ENV_FALLBACK:
                return os.environ.get(str(name), default)
            return default

        secret_mod.get_secret = get_secret
        secret_mod.__doc__ = "stub get_secret injected by tests/mimo_harness.py"
        sys.modules["agent.secret_scope"] = secret_mod
        setattr(agent_mod, "secret_scope", secret_mod)


def get_tts_provider_base() -> type:
    """The stub base class the plugin was asked to subclass (SPEC §7)."""

    install_agent_stubs()
    return _StubTTSProvider


def _silence_package_logger() -> None:
    import logging

    if os.environ.get("MIMO_TEST_LOGS"):
        return
    pkg_logger = logging.getLogger(PLUGIN_PACKAGE)
    pkg_logger.addHandler(logging.NullHandler())
    pkg_logger.propagate = False
    pkg_logger.setLevel(logging.CRITICAL + 1)


def load_plugin() -> Any:
    """Load the plugin package and return the top-level module.

    Raises a clear ``RuntimeError`` when the implementation is not there yet so a
    partially delivered repository fails loudly instead of silently skipping.
    """

    cached = _loaded.get(PLUGIN_PACKAGE)
    if cached is not None:
        return cached
    init = PLUGIN_DIR / "__init__.py"
    if not init.is_file():
        raise RuntimeError(
            f"plugin entrypoint not found: {init} (implementation missing?)"
        )
    install_agent_stubs()
    _silence_package_logger()
    spec = importlib.util.spec_from_file_location(
        PLUGIN_PACKAGE,
        str(init),
        submodule_search_locations=[str(PLUGIN_DIR)],
    )
    if spec is None or spec.loader is None:  # pragma: no cover - defensive
        raise RuntimeError(f"cannot build import spec for {init}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[PLUGIN_PACKAGE] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(PLUGIN_PACKAGE, None)
        raise
    _loaded[PLUGIN_PACKAGE] = module
    return module


def module(name: str) -> Any:
    """Import and return one submodule of the plugin package."""

    load_plugin()
    return importlib.import_module(f"{PLUGIN_PACKAGE}.{name}")


def plugin_available() -> bool:
    return (PLUGIN_DIR / "__init__.py").is_file()


def plugin_modules() -> list[str]:
    """Names of the plugin's top-level Python modules (``paths`, ``client``…)."""

    return sorted(path.stem for path in PLUGIN_DIR.glob("*.py"))


def clear_plugin_singleton() -> None:
    """Reset the module-level runtime singleton some plugins keep in ``plugin``."""

    try:
        plugin_mod = module("plugin")
    except Exception:  # noqa: BLE001 - plugin not importable yet
        return
    for attribute in ("_PLUGIN", "_plugin", "PLUGIN"):
        if hasattr(plugin_mod, attribute):
            try:
                setattr(plugin_mod, attribute, None)
            except Exception:  # noqa: BLE001
                pass


def clear_global_slot() -> None:
    """Drop any pending instruction from the process-wide ``emotion.SLOT``.

    The plugin deliberately keeps one slot per process (the middleware and the
    provider must agree on it), so tests must not leak values into each other.
    """

    try:
        emotion_mod = module("emotion")
    except Exception:  # noqa: BLE001 - plugin not importable yet
        return
    slot = getattr(emotion_mod, "SLOT", None)
    cls = getattr(slot, "clear", None) if slot is not None else None
    if callable(cls):
        try:
            cls()
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------------------
# Fake Hermes context
# ---------------------------------------------------------------------------
class FakeCtx:
    """Minimal stand-in for Hermes' plugin context.

    Records every registration so tests can assert what the plugin exposed and
    invoke the registered callbacks the way Hermes would.
    """

    def __init__(
        self,
        config: Mapping[str, Any] | None = None,
        *,
        secrets: Mapping[str, str] | None = None,
        with_middleware: bool = True,
        with_tts_provider: bool = True,
    ):
        self.config: dict[str, Any] = _deep_copy_dict(config or {})
        self.secrets: dict[str, str] = dict(secrets or {})
        self.hooks: dict[str, list[Any]] = {}
        self.commands: dict[str, dict[str, Any]] = {}
        self.cli_commands: dict[str, dict[str, Any]] = {}
        self.tools: dict[str, dict[str, Any]] = {}
        self.middleware: dict[str, Any] = {}
        self.tts_providers: list[Any] = []
        self.registered_hook_order: list[str] = []
        self.errors: list[str] = []
        self.secret_requests: list[str] = []
        self._with_middleware = bool(with_middleware)
        self._with_tts_provider = bool(with_tts_provider)

    # -- config / secrets --------------------------------------------------
    def get_config(self, path: str, default: Any = None) -> Any:
        parts = [part for part in str(path).split(".") if part]
        current: Any = self.config
        for part in parts:
            if isinstance(current, Mapping) and part in current:
                current = current[part]
            else:
                return default
        return default if current is None else current

    def get_secret(self, name: str, default: Any = None) -> Any:
        self.secret_requests.append(str(name))
        if str(name) in self.secrets:
            return self.secrets[str(name)]
        return os.environ.get(str(name), default)

    # -- registration ------------------------------------------------------
    def register_hook(self, name: str, callback: Any = None, **kwargs: Any) -> Any:
        callback = callback or kwargs.get("callback") or kwargs.get("handler")
        if not callable(callback):
            self.errors.append(f"register_hook({name!r}) without callable")
            return None
        self.hooks.setdefault(str(name), []).append(callback)
        self.registered_hook_order.append(str(name))
        return callback

    def register_command(
        self,
        name: str | None = None,
        handler: Any = None,
        description: str | None = None,
        **kwargs: Any,
    ) -> None:
        name = name or kwargs.get("name")
        handler = handler or kwargs.get("handler") or kwargs.get("callback")
        description = description or kwargs.get("description")
        if name is None or not callable(handler):
            self.errors.append(f"register_command({name!r}) invalid")
            return
        self.commands[str(name)] = {"handler": handler, "description": description}

    def register_cli_command(self, *args: Any, **kwargs: Any) -> None:
        if args:
            positional = list(args)
            name = str(positional[0])
            rest = positional[1:]
        else:
            name = str(kwargs.get("name") or "")
            rest = []
        record = {
            "name": name,
            "help": kwargs.get("help") or (rest[0] if rest else None),
            "setup_fn": kwargs.get("setup_fn"),
            "handler_fn": kwargs.get("handler_fn") or kwargs.get("handler"),
            "args": rest,
            "kwargs": dict(kwargs),
        }
        if not name:
            self.errors.append("register_cli_command without name")
            return
        self.cli_commands[name] = record

    def register_tool(
        self,
        name: str | None = None,
        toolset: str | None = None,
        schema: Mapping[str, Any] | None = None,
        handler: Any = None,
        **kwargs: Any,
    ) -> None:
        name = name or kwargs.get("name")
        toolset = toolset or kwargs.get("toolset")
        schema = schema or kwargs.get("schema")
        handler = handler or kwargs.get("handler") or kwargs.get("callback")
        if name is None or not callable(handler):
            self.errors.append(f"register_tool({name!r}) invalid")
            return
        self.tools[str(name)] = {
            "toolset": toolset,
            "schema": schema,
            "handler": handler,
            "description": kwargs.get("description"),
            "check_fn": kwargs.get("check_fn"),
        }

    def register_middleware(self, kind: str, callback: Any = None, **kwargs: Any) -> Any:
        callback = callback or kwargs.get("callback") or kwargs.get("fn")
        if not callable(callback):
            self.errors.append(f"register_middleware({kind!r}) without callable")
            return None
        self.middleware[str(kind)] = callback
        return callback

    def register_tts_provider(self, provider: Any = None, **kwargs: Any) -> Any:
        """Record a TTS provider; type-check against the Hermes base class."""

        provider = provider or kwargs.get("provider")
        if isinstance(provider, _StubTTSProvider):
            self.tts_providers.append(provider)
            return provider
        # Duck-typing fallback so a plugin that cannot subclass (missing
        # ``agent.tts_provider``) is still observable, but flag suspicious
        # registrations in ``errors``.
        if provider is not None and isinstance(
            getattr(provider, "name", None), str
        ) and callable(getattr(provider, "synthesize", None)):
            self.errors.append(
                f"register_tts_provider({provider!r}) is not a TTSProvider subclass"
            )
            self.tts_providers.append(provider)
            return provider
        self.errors.append(f"register_tts_provider({provider!r}) invalid")
        return None

    # -- invocation --------------------------------------------------------
    def invoke_middleware(self, kind: str, **payload: Any) -> Any:
        callback = self.middleware.get(kind)
        if callback is None:
            return None
        return callback(**payload)

    def invoke_tool_request(self, **payload: Any) -> Any:
        return self.invoke_middleware("tool_request", **payload)

    def invoke_hook(self, name: str, **payload: Any) -> list[Any]:
        results = []
        for callback in self.hooks.get(name, []):
            results.append(callback(**payload))
        return results

    def invoke_hook_values(self, name: str, **payload: Any) -> list[Any]:
        return [value for value in self.invoke_hook(name, **payload) if value is not None]

    def command(self, name: str) -> Any:
        return self.commands[name]["handler"]

    def tool(self, name: str) -> Any:
        return self.tools[name]["handler"]

    def call_tool(self, name: str, args: Mapping[str, Any] | None = None) -> Any:
        return self.tools[name]["handler"](dict(args or {}))

    def hook_names(self) -> set[str]:
        return set(self.hooks)

    def provider(self) -> Any:
        if not self.tts_providers:
            raise AssertionError("plugin registered no TTS provider")
        return self.tts_providers[-1]


class FakeCtxNoMiddleware(FakeCtx):
    """A Hermes build without the middleware registry (older releases)."""

    register_middleware = None  # type: ignore[assignment]


class FakeCtxNoTTSProvider(FakeCtx):
    """A Hermes build without ``register_tts_provider`` (older releases)."""

    register_tts_provider = None  # type: ignore[assignment]


def make_ctx(
    config: Mapping[str, Any] | None = None,
    *,
    secrets: Mapping[str, str] | None = None,
    with_middleware: bool = True,
    with_tts_provider: bool = True,
) -> FakeCtx:
    if with_middleware and with_tts_provider:
        return FakeCtx(config, secrets=secrets)
    if not with_middleware:
        ctx = FakeCtxNoMiddleware(config, secrets=secrets)
        if not with_tts_provider:
            ctx.register_tts_provider = None  # type: ignore[assignment]
        return ctx
    return FakeCtxNoTTSProvider(config, secrets=secrets)


def _deep_copy_dict(value: Mapping[str, Any]) -> dict:
    import copy

    return copy.deepcopy(dict(value))


# ---------------------------------------------------------------------------
# Fake transport (SPEC §5 injection point)
# ---------------------------------------------------------------------------
class FakeTransport:
    """Stand-in for ``urllib`` used through ``MimoClient(transport=...)``.

    The client calls ``transport(url, headers, body_bytes, timeout)`` and expects
    ``(status, body_bytes)`` back.  Responses are consumed in order; each entry
    may be:

    * ``(status, body_bytes)`` / ``(status, str)`` tuple;
    * ``bytes`` / ``str`` (treated as a 200 body);
    * ``dict`` / ``list`` (encoded as JSON, status 200);
    * an ``Exception`` instance (raised, simulating a network error);
    * a callable ``(url, headers, body, timeout) -> tuple``.
    """

    def __init__(
        self,
        responses: Iterable[Any] | None = None,
        *,
        handler: Any = None,
        repeat_last: bool = False,
    ):
        self.responses: list[Any] = list(responses or [])
        self.handler = handler
        self.repeat_last = repeat_last
        self.calls: list[dict[str, Any]] = []

    # -- recording ---------------------------------------------------------
    @property
    def count(self) -> int:
        return len(self.calls)

    @property
    def last(self) -> dict[str, Any]:
        if not self.calls:
            raise AssertionError("transport was never called")
        return self.calls[-1]

    @property
    def last_body(self) -> bytes:
        return self.last["body"]

    def last_json(self) -> Any:
        return json.loads(self.last_body.decode("utf-8"))

    def bodies(self) -> list[Any]:
        return [json.loads(call["body"].decode("utf-8")) for call in self.calls]

    def enqueue(self, response: Any) -> None:
        self.responses.append(response)

    def reset(self) -> None:
        self.calls.clear()
        self.responses.clear()

    # -- transport protocol ------------------------------------------------
    def __call__(
        self,
        url: str,
        headers: Mapping[str, Any],
        body_bytes: bytes,
        timeout: Any,
    ) -> tuple[int, bytes]:
        self.calls.append(
            {
                "url": str(url),
                "headers": dict(headers),
                "body": bytes(body_bytes),
                "timeout": timeout,
            }
        )
        if self.handler is not None:
            return _normalize_response(self.handler(url, headers, body_bytes, timeout))
        if not self.responses:
            raise AssertionError(
                f"FakeTransport exhausted after {len(self.calls)} call(s); "
                f"url={url!r}"
            )
        response = self.responses.pop(0) if not self.repeat_last else self.responses[0]
        if isinstance(response, BaseException):
            raise response
        return _normalize_response(response)


def _normalize_response(response: Any) -> tuple[int, bytes]:
    if isinstance(response, tuple):
        status, body = response
        return int(status), _as_bytes(body)
    if isinstance(response, (dict, list)):
        return 200, json.dumps(response, ensure_ascii=False).encode("utf-8")
    return 200, _as_bytes(response)


def _as_bytes(value: Any) -> bytes:
    if isinstance(value, bytes):
        return value
    if isinstance(value, bytearray):
        return bytes(value)
    if isinstance(value, str):
        return value.encode("utf-8")
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


#: Marker body used by the audio-format helpers below.
def b64(data: bytes | str) -> str:
    import base64

    if isinstance(data, str):
        data = data.encode("utf-8")
    return base64.b64encode(data).decode("ascii")


def chat_audio_response(
    audio: bytes | str,
    *,
    fmt: str = "mp3",
    extra: Mapping[str, Any] | None = None,
) -> dict:
    """A well-formed MiMo chat-completions response carrying base64 audio."""

    message: dict[str, Any] = {"role": "assistant", "content": ""}
    message["audio"] = {"data": b64(audio) if isinstance(audio, bytes) else audio, "format": fmt}
    response: dict[str, Any] = {"choices": [{"message": message}]}
    if extra:
        response.update(extra)
    return response


def chat_text_response(text: str = "hi") -> dict:
    return {"choices": [{"message": {"role": "assistant", "content": text}}]}


def error_response(
    message: str = "bad request",
    *,
    status: int = 400,
    error_type: str | None = None,
) -> tuple[int, bytes]:
    payload: dict[str, Any] = {"error": {"message": message}}
    if error_type is not None:
        payload["error"]["type"] = error_type
    return status, json.dumps(payload, ensure_ascii=False).encode("utf-8")


def sse_line(payload: Any) -> str:
    """One ``data:`` line of an SSE stream."""

    if isinstance(payload, (dict, list)):
        payload = json.dumps(payload, ensure_ascii=False)
    return f"data: {payload}\n\n"


def sse_stream_chunk(
    audio: bytes | None,
    *,
    fmt: str = "pcm16",
    with_choices: bool = True,
) -> dict:
    """One streaming chunk as produced by MiMo (``choices[0].delta.audio.data``)."""

    if not with_choices:
        return {"choices": []}
    delta: dict[str, Any] = {"role": "assistant"}
    if audio is not None:
        delta["audio"] = {"data": b64(audio), "format": fmt}
    return {"choices": [{"delta": delta}]}


def sse_response(chunks: Sequence[Any], *, done: bool = True) -> tuple[int, bytes]:
    """Build a complete SSE body from chunk payloads (dicts or raw strings)."""

    body = "".join(sse_line(chunk) for chunk in chunks)
    if done:
        body += "data: [DONE]\n\n"
    return 200, body.encode("utf-8")


def sse_transport(chunks: Sequence[Any], *, done: bool = True) -> "FakeTransport":
    """A ``FakeTransport`` that answers one streaming request with ``chunks``."""

    return FakeTransport([sse_response(chunks, done=done)])


# Speech-shaped payload builders --------------------------------------------
def pcm_bytes(samples: int, *, value: int = 0x01) -> bytes:
    """``samples`` int16-LE mono samples (2 bytes each)."""

    return bytes([value, 0]) * samples


def wav_bytes(pcm: bytes, *, sample_rate: int = 24000, channels: int = 1,
              bits: int = 16) -> bytes:
    """A minimal RIFF/WAVE container around raw PCM (44-byte canonical header)."""

    import struct

    data_size = len(pcm)
    byte_rate = sample_rate * channels * bits // 8
    block_align = channels * bits // 8
    header = b"RIFF" + struct.pack("<I", 36 + data_size) + b"WAVE"
    header += b"fmt " + struct.pack("<IHHIIHH", 16, 1, channels, sample_rate,
                                    byte_rate, block_align, bits)
    header += b"data" + struct.pack("<I", data_size)
    return header + pcm


def parse_wav(data: bytes) -> dict[str, Any]:
    """Parse a canonical 44-byte-header WAV file; raises ``AssertionError`` if bad."""

    import struct

    if len(data) < 44:
        raise AssertionError(f"WAV too short: {len(data)} bytes")
    if data[0:4] != b"RIFF":
        raise AssertionError(f"missing RIFF magic: {data[0:4]!r}")
    if data[8:12] != b"WAVE":
        raise AssertionError(f"missing WAVE magic: {data[8:12]!r}")
    if data[12:16] != b"fmt ":
        raise AssertionError(f"missing fmt chunk: {data[12:16]!r}")
    if data[36:40] != b"data":
        raise AssertionError(f"missing data chunk at offset 36: {data[36:40]!r}")
    riff_size = struct.unpack("<I", data[4:8])[0]
    fmt_size = struct.unpack("<I", data[16:20])[0]
    channels = struct.unpack("<H", data[22:24])[0]
    sample_rate = struct.unpack("<I", data[24:28])[0]
    bits = struct.unpack("<H", data[34:36])[0]
    data_size = struct.unpack("<I", data[40:44])[0]
    return {
        "riff_size": riff_size,
        "fmt_size": fmt_size,
        "channels": channels,
        "sample_rate": sample_rate,
        "bits": bits,
        "data_size": data_size,
        "pcm": data[44:44 + data_size],
        "total": len(data),
    }


# ---------------------------------------------------------------------------
# Fake clock / sleep (retry backoff tests)
# ---------------------------------------------------------------------------
class FakeSleep:
    """Records requested backoff delays instead of sleeping."""

    def __init__(self) -> None:
        self.delays: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.delays.append(float(seconds))

    @property
    def total(self) -> float:
        return sum(self.delays)

    def reset(self) -> None:
        self.delays.clear()


class FakeClock:
    """A monotonic clock that only moves when the test says so."""

    def __init__(self, start: float = 1000.0):
        self.now = float(start)

    def monotonic(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += float(seconds)


# ---------------------------------------------------------------------------
# Plugin construction helpers
# ---------------------------------------------------------------------------
def make_config(overrides: Mapping[str, Any] | None = None) -> Any:
    """Build the plugin's ``Config`` from its own defaults + overrides."""

    config_mod = module("config")
    return _build_config(config_mod, overrides or {})


def _build_config(config_mod: Any, overrides: Mapping[str, Any]):
    fn = getattr(config_mod, "build_config", None)
    if fn is None:  # pragma: no cover - contract violation
        raise RuntimeError("config.build_config() missing (SPEC §4)")
    try:
        return fn(overrides=dict(overrides or {}))
    except TypeError:
        return fn(None, dict(overrides or {}))


def _resolve_config(config: Any, overrides: Mapping[str, Any] | None) -> Any:
    """Normalise ``config`` to a plugin ``Config``.

    ``config`` may be ``None``, a plain mapping (treated as overrides, which is
    the most convenient form in tests) or an already-built ``Config``.
    """

    overrides = dict(overrides or {})
    if config is None:
        return make_config(overrides)
    if isinstance(config, Mapping):
        merged = dict(config)
        merged.update(overrides)
        return make_config(merged)
    return config


def make_client(
    config: Any = None,
    transport: Any = None,
    *,
    sleep: Any = None,
    overrides: Mapping[str, Any] | None = None,
) -> Any:
    """Build a ``MimoClient`` wired to a FakeTransport (never touches network)."""

    client_mod = module("client")
    config = _resolve_config(config, overrides)
    kwargs: dict[str, Any] = {"transport": transport}
    if sleep is not None:
        kwargs["sleep"] = sleep
    cls = getattr(client_mod, "MimoClient", None)
    if cls is None:  # pragma: no cover - contract violation
        raise RuntimeError("client.MimoClient missing (SPEC §5)")
    try:
        return cls(config, **kwargs)
    except TypeError:
        # Some implementations take the transport positionally.
        if sleep is not None:
            return cls(config, transport, sleep=sleep)
        return cls(config, transport)


def make_provider(
    config: Any = None,
    transport: Any = None,
    *,
    client: Any = None,
    slot: Any = None,
    overrides: Mapping[str, Any] | None = None,
    sleep: Any = None,
) -> Any:
    """Build a ``MimoTTSProvider``, wiring a fake transport when supplied."""

    provider_mod = module("provider")
    cls = getattr(provider_mod, "MimoTTSProvider", None)
    if cls is None:  # pragma: no cover - contract violation
        raise RuntimeError("provider.MimoTTSProvider missing (SPEC §7)")
    config = _resolve_config(config, overrides)
    if client is None and transport is not None:
        client = make_client(config, transport, sleep=sleep)
    return _construct_flexible(cls, config=config, client=client, slot=slot)


# ---------------------------------------------------------------------------
# Fake Hermes CLI config API (used by /mimo set persistence tests)
# ---------------------------------------------------------------------------
class FakeHermesConfig:
    """Stand-in for ``hermes_cli.config`` (load_config / save_config).

    Installed into ``sys.modules`` only for the duration of a ``with`` block, so
    the plugin's ``save_to_hermes_config`` exercises its real code path without a
    Hermes installation.
    """

    def __init__(self, config: Mapping[str, Any] | None = None):
        self.config: dict[str, Any] = _deep_copy_dict(config or {})
        self.saves: list[dict[str, Any]] = []
        self.merge_flags: list[Any] = []
        self.loads = 0
        self._saved: dict[str, Any] = {}
        self._modules: dict[str, Any] = {}

    # -- hermes_cli.config surface ----------------------------------------
    def load_config(self) -> dict[str, Any]:
        self.loads += 1
        return _deep_copy_dict(self.config)

    def save_config(self, current: Mapping[str, Any], **kwargs: Any) -> bool:
        self.saves.append(_deep_copy_dict(current))
        self.merge_flags.append(kwargs.get("merge_existing"))
        self.config = _deep_copy_dict(current)
        return True

    # -- context manager ---------------------------------------------------
    def __enter__(self) -> "FakeHermesConfig":
        old = {
            name: sys.modules.get(name)
            for name in ("hermes_cli", "hermes_cli.config")
        }
        module = types.ModuleType("hermes_cli")
        module.__path__ = []  # type: ignore[attr-defined]
        config_module = types.ModuleType("hermes_cli.config")
        config_module.load_config = self.load_config
        config_module.save_config = self.save_config
        module.config = config_module
        sys.modules["hermes_cli"] = module
        sys.modules["hermes_cli.config"] = config_module
        self._modules = old
        return self

    def __exit__(self, *exc_info: Any) -> None:
        for name, previous in self._modules.items():
            if previous is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = previous

    # -- assertions helpers ------------------------------------------------
    def tts_section(self, provider: str = "mimo") -> dict[str, Any]:
        if not self.saves:
            raise AssertionError("save_config() was never called")
        return dict((self.saves[-1].get("tts") or {}).get(provider) or {})


def make_slot(**kwargs: Any) -> Any:
    """A fresh ``EmotionSlot`` — the process-wide ``SLOT`` would leak state."""

    emotion_mod = module("emotion")
    cls = getattr(emotion_mod, "EmotionSlot", None)
    if cls is None:  # pragma: no cover - contract violation
        raise RuntimeError("emotion.EmotionSlot missing (SPEC §6)")
    return _construct_flexible(cls, **kwargs)


def make_runtime_plugin(
    config: Any = None,
    *,
    transport: Any = None,
    client: Any = None,
    ctx: FakeCtx | None = None,
    slot: Any = None,
    overrides: Mapping[str, Any] | None = None,
    sleep: Any = None,
) -> Any:
    """Build the plugin's runtime object without going through ``register()``.

    The provider is pre-wired to the fake transport so every synthesis the tool or
    a command triggers stays offline.
    """

    plugin_mod = module("plugin")
    cls = getattr(plugin_mod, "MimoTtsPlugin", None)
    if cls is None:  # pragma: no cover - contract violation
        raise RuntimeError("plugin.MimoTtsPlugin missing (SPEC §3)")
    config = _resolve_config(config, overrides)
    if client is None and transport is not None:
        client = make_client(config, transport, sleep=sleep)
    # Build the plugin first: it re-derives its Config (folding in the resolved
    # API key), so the provider must be constructed from ``plugin.config`` or the
    # two objects disagree about ``voice_compatible``/``streams_pcm``.
    plugin = _construct_flexible(
        cls, ctx=ctx, config=config, provider=None, slot=slot,
    )
    try:
        provider_config = plugin.config
        provider_slot = plugin.slot
    except Exception:  # pragma: no cover - contract violation
        provider_config, provider_slot = config, slot
    if client is not None and hasattr(client, "config"):
        try:
            client.config = provider_config
        except Exception:  # noqa: BLE001 - client may be immutable
            pass
    provider = make_provider(provider_config, client=client, slot=provider_slot)
    try:
        plugin._provider = provider  # noqa: SLF001 - documented attribute
    except Exception:  # pragma: no cover
        pass
    return plugin


def register_plugin(
    data_dir: str | Path | None = None,
    *,
    ctx: FakeCtx | None = None,
    config: Mapping[str, Any] | None = None,
    secrets: Mapping[str, str] | None = None,
    transport: Any = None,
) -> tuple[Any, FakeCtx]:
    """Run the real ``register(ctx)`` entrypoint against a ``FakeCtx``.

    Returns ``(plugin_or_package, ctx)``.  When the plugin publishes a runtime
    singleton (``plugin.get_plugin()``) that object is returned, otherwise the
    package module itself (whose ``register`` may still be useful).
    """

    pkg = load_plugin()
    ctx = ctx or FakeCtx(config or {}, secrets=secrets)
    if config:
        ctx.config = _deep_copy_dict(config)
    pkg.register(ctx)
    plugin = None
    get_plugin = getattr(pkg, "get_plugin", None)
    if callable(get_plugin):
        try:
            plugin = get_plugin()
        except Exception:  # noqa: BLE001
            plugin = None
    return plugin if plugin is not None else pkg, ctx


# ---------------------------------------------------------------------------
# Manifest helpers (purpose-built YAML subset reader: PyYAML is third-party)
# ---------------------------------------------------------------------------
def manifest_path() -> Path:
    return PLUGIN_DIR / "plugin.yaml"


def read_manifest() -> str:
    path = manifest_path()
    if not path.is_file():
        raise unittest.SkipTest(f"plugin manifest missing: {path}")
    return path.read_text(encoding="utf-8")


def manifest_list(text: str, key: str) -> list[str]:
    """Return the ``key:`` block's ``- item`` entries (flat top-level list)."""

    items: list[str] = []
    inside = False
    for line in text.splitlines():
        stripped = line.strip()
        if not inside:
            if stripped.startswith(f"{key}:"):
                inside = True
                # inline form: ``key: [a, b]``
                inline = stripped[len(f"{key}:"):].strip()
                if inline.startswith("[") and inline.endswith("]"):
                    return [
                        part.strip().strip("'\"")
                        for part in inline[1:-1].split(",")
                        if part.strip()
                    ]
            continue
        if stripped.startswith("- "):
            items.append(stripped[2:].strip().strip("'\""))
            continue
        if stripped and not line.startswith((" ", "\t")):
            break
    return items


def manifest_block(text: str, key: str) -> list[str]:
    """Return the raw lines of a top-level ``key:`` mapping block."""

    lines = text.splitlines()
    block: list[str] = []
    inside = False
    for line in lines:
        if not inside:
            if line.startswith(f"{key}:"):
                inside = True
            continue
        if line and not line.startswith((" ", "\t")):
            break
        block.append(line)
    return block


def manifest_scalar(text: str, key: str) -> str | None:
    """Value of a top-level ``key: value`` pair, or ``None`` when absent."""

    for line in text.splitlines():
        if line.startswith(f"{key}:"):
            value = line[len(f"{key}:"):].strip()
            return value.strip("'\"") if value else None
    return None


def manifest_section_keys(text: str, key: str) -> list[str]:
    """Top-level keys declared under a ``key:`` mapping (e.g. config_schema)."""

    keys: list[str] = []
    for line in manifest_block(text, key):
        if not line.strip() or line.startswith("\t"):
            continue
        if line.startswith("  ") and not line.startswith("    "):
            stripped = line.strip()
            if stripped.endswith(":") and " " not in stripped:
                keys.append(stripped[:-1])
    return keys


# ---------------------------------------------------------------------------
# Base test case
# ---------------------------------------------------------------------------
class PluginTestCase(unittest.TestCase):
    """Per-test temp data dir, environment isolation, plugin cleanup."""

    _old_env: dict[str, str | None] = {}
    _tmp: tempfile.TemporaryDirectory | None = None

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="mimo-tts-test-")
        self.tmpdir = Path(self._tmp.name)
        self.data_dir = self.tmpdir / "plugin-data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._old_env = {}
        for name in (ENV_DATA_DIR, ENV_HOME, *API_KEY_ENV_VARS):
            self._old_env[name] = os.environ.pop(name, None)
        os.environ[ENV_DATA_DIR] = str(self.data_dir)
        os.environ[ENV_HOME] = str(self.tmpdir / "hermes-home")
        self._plugins: list[Any] = []
        self._ctxs: list[FakeCtx] = []
        self._clients: list[Any] = []
        self._slots: list[Any] = []
        clear_global_slot()
        self.addCleanup(self._cleanup)

    def _cleanup(self) -> None:
        for client in reversed(self._clients):
            for method in ("close", "shutdown"):
                fn = getattr(client, method, None)
                if callable(fn):
                    try:
                        fn()
                    except Exception:  # noqa: BLE001
                        pass
                    break
        clear_plugin_singleton()
        clear_global_slot()
        for name, value in self._old_env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        if self._tmp is not None:
            self._tmp.cleanup()

    # -- helpers -----------------------------------------------------------
    def set_api_key(self, key: str = "test-mimo-key") -> None:
        os.environ["MIMO_API_KEY"] = key

    def make_config(self, overrides: Mapping[str, Any] | None = None) -> Any:
        return make_config(overrides)

    def make_client(
        self,
        transport: Any = None,
        *,
        sleep: Any = None,
        overrides: Mapping[str, Any] | None = None,
        config: Any = None,
    ) -> Any:
        client = make_client(config, transport, sleep=sleep, overrides=overrides)
        self._clients.append(client)
        return client

    def make_provider(
        self,
        transport: Any = None,
        *,
        overrides: Mapping[str, Any] | None = None,
        config: Any = None,
        client: Any = None,
        slot: Any = None,
        sleep: Any = None,
    ) -> Any:
        """Build a ``MimoTTSProvider`` bound to a fake transport.

        ``config`` may be a ``Config`` or a plain mapping of overrides; the
        position of the two optional arguments is intentionally flexible because
        every test would otherwise have to remember which one comes first.
        """

        if config is not None and isinstance(config, Mapping):
            overrides = {**dict(config), **dict(overrides or {})}
            config = None
        provider = make_provider(
            config, transport, client=client, slot=slot,
            overrides=overrides, sleep=sleep,
        )
        self._plugins.append(provider)
        return provider

    def make_slot(self, **kwargs: Any) -> Any:
        """A fresh ``EmotionSlot`` (never the process-wide ``SLOT``)."""

        slot = make_slot(**kwargs)
        self._slots.append(slot)
        return slot

    def make_runtime_plugin(
        self,
        overrides: Mapping[str, Any] | Any | None = None,
        *,
        transport: Any = None,
        client: Any = None,
        ctx: FakeCtx | None = None,
        slot: Any = None,
        config: Any = None,
    ) -> Any:
        """A ``MimoTtsPlugin`` whose provider talks to a fake transport.

        The first positional argument accepts either a mapping of overrides or an
        already-built ``Config``, so tests can use the form that reads best.
        """

        if config is None and overrides is not None and hasattr(overrides, "to_dict"):
            config, overrides = overrides, None
        plugin = make_runtime_plugin(
            config, transport=transport, client=client, ctx=ctx,
            slot=slot, overrides=overrides,
        )
        self._plugins.append(plugin)
        return plugin

    def register_plugin(
        self,
        config: Mapping[str, Any] | None = None,
        *,
        ctx: FakeCtx | None = None,
        secrets: Mapping[str, str] | None = None,
        transport: Any = None,
    ) -> tuple[Any, FakeCtx]:
        plugin, ctx = register_plugin(
            self.data_dir,
            ctx=ctx,
            config=config,
            secrets=secrets,
            transport=transport,
        )
        self._plugins.append(plugin)
        self._ctxs.append(ctx)
        return plugin, ctx


def _construct_flexible(cls: Any, **kwargs: Any) -> Any:
    """Instantiate ``cls`` passing only the keyword arguments it accepts."""

    import inspect

    try:
        signature = inspect.signature(cls)
    except (TypeError, ValueError):  # pragma: no cover - builtins only
        return cls(**kwargs)
    accepted = {
        name
        for name, parameter in signature.parameters.items()
        if parameter.kind
        in (parameter.POSITIONAL_OR_KEYWORD, parameter.KEYWORD_ONLY)
    }
    if any(
        parameter.kind is parameter.VAR_KEYWORD
        for parameter in signature.parameters.values()
    ):
        accepted = set(kwargs)
    filtered = {key: value for key, value in kwargs.items() if key in accepted}
    return cls(**filtered)


__all__ = [
    "API_KEY_ENV_VARS",
    "BUILTIN_PROVIDER_NAMES",
    "DEFAULT_BASE_URL",
    "DEFAULT_MODEL",
    "ENV_DATA_DIR",
    "ENV_HOME",
    "FakeClock",
    "FakeCtx",
    "FakeCtxNoMiddleware",
    "FakeCtxNoTTSProvider",
    "FakeHermesConfig",
    "FakeSleep",
    "FakeTransport",
    "MODELS",
    "PLUGIN_DIR",
    "PLUGIN_ID",
    "PLUGIN_PACKAGE",
    "PRESET_VOICES",
    "PROVIDER_DISPLAY_NAME",
    "PROVIDER_NAME",
    "PluginTestCase",
    "REPO_ROOT",
    "STREAM_SAMPLE_RATE",
    "VOICECLONE_MODEL",
    "VOICEDESIGN_MODEL",
    "b64",
    "chat_audio_response",
    "chat_text_response",
    "clear_plugin_singleton",
    "clear_global_slot",
    "error_response",
    "get_tts_provider_base",
    "install_agent_stubs",
    "load_plugin",
    "make_client",
    "make_config",
    "make_ctx",
    "make_provider",
    "make_runtime_plugin",
    "make_slot",
    "manifest_block",
    "manifest_list",
    "manifest_path",
    "manifest_scalar",
    "manifest_section_keys",
    "module",
    "parse_wav",
    "pcm_bytes",
    "plugin_available",
    "plugin_modules",
    "read_manifest",
    "register_plugin",
    "sse_line",
    "sse_response",
    "sse_stream_chunk",
    "sse_transport",
    "wav_bytes",
]
