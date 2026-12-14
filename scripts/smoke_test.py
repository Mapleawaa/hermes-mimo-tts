#!/usr/bin/env python3
"""End-to-end smoke test for the ``mimo-tts`` plugin — no network, no Hermes.

Simulates a complete plugin lifecycle with a fake Hermes context and a fake MiMo
HTTP transport:

  1. load the plugin package, build it, register every surface
  2. capture ``text_to_speech(instructions=...)`` through the tool_request
     middleware and prove it lands in the MiMo ``user`` message
  3. synthesize through the TTS provider (single chunk + multi-chunk WAV assembly)
  4. call the ``mimo_speech`` tool with emotion + style tags, check the envelope
  5. exercise every ``/mimo`` subcommand
  6. stream PCM through the streaming provider path, in parallel

Exit code 0 = every check passed. Run from the plugin directory::

    python scripts/smoke_test.py
"""

from __future__ import annotations

import base64
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import threading
import traceback
from pathlib import Path

PLUGIN_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = PLUGIN_DIR.parent
PACKAGE = "mimo_tts_smoke"

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    CHECKS.append((name, bool(ok), detail))
    mark = "ok  " if ok else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail else ""))
    return ok


def section(title: str) -> None:
    print(f"\n{title}")


def load_plugin():
    init = PLUGIN_DIR / "__init__.py"
    spec = importlib.util.spec_from_file_location(
        PACKAGE, str(init), submodule_search_locations=[str(PLUGIN_DIR)],
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[PACKAGE] = module
    spec.loader.exec_module(module)
    return module


class FakeCtx:
    def __init__(self, settings: dict | None = None):
        self.settings = settings or {}
        self.tts_provider = None
        self.tools: dict = {}
        self.commands: dict = {}
        self.middleware: dict = {}
        self.errors: list[str] = []

    def register_tts_provider(self, provider):
        self.tts_provider = provider

    def register_tool(self, **kwargs):
        self.tools[kwargs["name"]] = kwargs

    def register_command(self, name, handler, description=""):
        self.commands[name] = handler

    def register_middleware(self, kind, callback):
        self.middleware[kind] = callback

    def get_config(self, path, default=None):
        current = self.settings
        for part in path.split("."):
            if not isinstance(current, dict) or part not in current:
                return default
            current = current[part]
        return current


class FakeTransport:
    """Records every request and answers with deterministic fake audio."""

    def __init__(self, fmt_bytes: dict[str, bytes] | None = None):
        self.calls: list[dict] = []
        self.formats = fmt_bytes or {"pcm16": b"\x00\x01" * 240, "mp3": b"ID3FAKEMP3"}

    def __call__(self, url, headers, body, timeout):
        payload = json.loads(body.decode("utf-8"))
        self.calls.append({"url": url, "headers": dict(headers), "body": payload})
        fmt = (payload.get("audio") or {}).get("format") or "mp3"
        audio = self.formats.get(fmt, self.formats["mp3"])
        if payload.get("stream"):
            chunks = [audio[i:i + 96] for i in range(0, len(audio), 96)] or [b""]
            lines = []
            for chunk in chunks:
                event = {"choices": [{"delta": {"audio": {"data": base64.b64encode(chunk).decode()}}}]}
                lines.append(f"data: {json.dumps(event)}\n\n")
            lines.append("data: [DONE]\n\n")
            return 200, "".join(lines).encode("utf-8")
        response = {"choices": [{"message": {"audio": {"data": base64.b64encode(audio).decode()}}}]}
        return 200, json.dumps(response).encode("utf-8")


def wav_info(payload: bytes) -> tuple[bool, int, int]:
    """(is_valid_wav, declared_data_bytes, actual_pcm_bytes)."""

    if len(payload) < 44 or payload[:4] != b"RIFF" or payload[8:12] != b"WAVE":
        return False, 0, 0
    declared = int.from_bytes(payload[40:44], "little")
    return True, declared, len(payload) - 44


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="mimo-smoke-"))
    os.environ["HERMES_MIMO_TTS_DATA_DIR"] = str(tmp)
    try:
        print("=" * 78)
        print("mimo-tts smoke test")
        print("=" * 78)

        section("[1/7] Load and register")
        package = load_plugin()
        check("plugin package imports", bool(getattr(package, "register", None)))
        from importlib import import_module

        plugin_mod = import_module(f"{PACKAGE}.plugin")
        client_mod = import_module(f"{PACKAGE}.client")
        provider_mod = import_module(f"{PACKAGE}.provider")

        ctx = FakeCtx({"voice": "mimo_default"})
        # Config is injected explicitly: a fake context cannot provide the real
        # ``tts.mimo`` section (that is read from Hermes' config.yaml).
        plugin = plugin_mod.MimoTtsPlugin(ctx, config={"api_key": "smoke-key"})
        transport = FakeTransport()
        plugin._provider = provider_mod.MimoTTSProvider(
            plugin.config,
            client=client_mod.MimoClient(plugin.config, transport=transport),
            slot=plugin.slot,
        )
        plugin.register(ctx)
        check("tts provider registered", isinstance(ctx.tts_provider, provider_mod.MimoTTSProvider))
        check("provider name is 'mimo'", ctx.tts_provider.name == "mimo", ctx.tts_provider.name)
        check("mimo_speech tool registered", "mimo_speech" in ctx.tools)
        check("/mimo command registered", "mimo" in ctx.commands)
        check("tool_request middleware registered", "tool_request" in ctx.middleware)
        check("provider reports available with a key", ctx.tts_provider.is_available())
        check("voice_compatible on by default", ctx.tts_provider.voice_compatible is True)
        check("streams_pcm at 24 kHz", ctx.tts_provider.streams_pcm is True
              and ctx.tts_provider.stream_sample_rate == 24000)

        section("[2/7] text_to_speech(instructions=…) capture")
        ctx.middleware["tool_request"](
            tool_name="text_to_speech",
            args={"text": "晚安", "instructions": "温柔但疲惫，语速偏慢"},
            session_id="sess-smoke",
        )
        out_path = tmp / "provider_single.mp3"
        written = ctx.tts_provider.synthesize("晚安", str(out_path), format="mp3")
        body = transport.calls[-1]["body"]
        messages = body["messages"]
        check("synthesis wrote a file", Path(written).is_file() and Path(written).stat().st_size > 0,
              f"{Path(written).stat().st_size} bytes")
        check("instructions became the user message",
              messages[0] == {"role": "user", "content": "温柔但疲惫，语速偏慢"}, str(messages[0]))
        check("spoken text is the assistant message",
              messages[1] == {"role": "assistant", "content": "晚安"}, str(messages[1]))
        ctx.middleware["tool_request"](tool_name="text_to_speech", args={"text": "x"}, session_id="s")
        check("empty instructions capture nothing", plugin.slot.take("s") == "")

        section("[3/7] MiMo request shape")
        check("endpoint is chat/completions",
              transport.calls[-1]["url"].endswith("/chat/completions"), transport.calls[-1]["url"])
        check("Bearer auth header",
              transport.calls[-1]["headers"]["Authorization"] == "Bearer smoke-key")
        check("model defaults to mimo-v2.5-tts", body["model"] == "mimo-v2.5-tts", body["model"])
        check("audio.voice passes through", body["audio"]["voice"] == "mimo_default",
              json.dumps(body["audio"]))

        section("[4/7] Long text is assembled into a valid WAV")
        long_text = "这是第一句。" * 260  # > max_text_length * 1
        wav_path = tmp / "provider_long.mp3"
        written_long = ctx.tts_provider.synthesize(long_text, str(wav_path), format="mp3")
        raw = Path(written_long).read_bytes()
        valid, declared, actual = wav_info(raw)
        check("multi-chunk output is a real WAV", valid, str(raw[:12]))
        check("WAV data length matches payload", declared == actual, f"{declared} vs {actual}")
        check("multi-chunk result renames to .wav", str(written_long).endswith(".wav"), str(written_long))
        chunk_calls = [c for c in transport.calls if (c["body"]["audio"] or {}).get("format") == "pcm16"]
        check("each chunk requested pcm16", len(chunk_calls) >= 2, f"{len(chunk_calls)} chunk requests")

        section("[5/7] mimo_speech tool")
        tool_handler = ctx.tools["mimo_speech"]["handler"]
        payload = json.loads(tool_handler({
            "text": "我拿到录取通知书啦！",
            "emotion": "亢奋、难以置信，语速偏快",
            "style_tags": ["开心"],
            "voice": "冰糖",
        }))
        check("tool returns success", payload.get("success") is True, str(payload.get("error")))
        check("tool returns a playable path", Path(payload["file_path"]).is_file(), payload["file_path"])
        check("tool media tag asks for a voice bubble",
              payload["media_tag"].startswith("[[audio_as_voice]]"), payload["media_tag"].splitlines()[0])
        check("tool echoes the emotion", "亢奋" in payload["emotion"], payload["emotion"])
        check("tool echoes the voice", payload["voice"] == "冰糖", str(payload["voice"]))
        last = transport.calls[-1]["body"]["messages"]
        check("style tag lands at the start of the spoken text",
              last[-1]["content"].startswith("（开心）"), last[-1]["content"][:40])
        check("emotion lands in the user message", "亢奋" in last[0]["content"], last[0]["content"][:40])
        bad = json.loads(tool_handler({"text": "   "}))
        check("empty text returns a JSON error", bad.get("success") is False, bad.get("error", ""))

        section("[6/7] Streaming PCM")
        streamed = b"".join(ctx.tts_provider.stream("你好", format="pcm"))
        check("stream yields PCM bytes", len(streamed) > 0, f"{len(streamed)} bytes")
        stream_call = transport.calls[-1]["body"]
        check("stream requests pcm16", stream_call["audio"]["format"] == "pcm16")
        check("stream sets stream=true", stream_call.get("stream") is True)

        results: list[int] = []
        lock = threading.Lock()

        def worker() -> None:
            total = sum(len(chunk) for chunk in ctx.tts_provider.stream("并发", format="pcm"))
            with lock:
                results.append(total)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        check("stream is thread-safe (8 concurrent calls)", len(results) == 8 and all(results),
              f"{len(results)} results")

        section("[7/7] /mimo commands")
        handler = ctx.commands["mimo"]
        for command in ("", "voices", "models", "emotion", "emotion 温柔一点", "voice 冰糖",
                        "set format wav", "keys", "test 你好", "help", "definitely-not-a-command"):
            text = handler(command)
            check(f"/mimo {command or '(status)'}", isinstance(text, str) and bool(text.strip()))
        check("emotion command persisted to the live config", plugin.config.emotion == "温柔一点",
              plugin.config.emotion)
        check("voice command persisted to the live config", plugin.config.voice == "冰糖",
              plugin.config.voice)
        check("set format wav persisted", plugin.config.format == "wav", plugin.config.format)
        status = json.loads(json.dumps(plugin.status(), ensure_ascii=False))
        check("status reports the key as configured", status["available"] is True)
        check("audio files stay under the plugin data dir",
              str(tmp) in status["audio_dir"], status["audio_dir"])

        failed = [name for name, ok, _detail in CHECKS if not ok]
        print("\n" + "=" * 78)
        if failed:
            print(f"SMOKE TEST FAILED — {len(failed)}/{len(CHECKS)} checks failed: {failed}")
            return 1
        print(f"SMOKE TEST PASSED — {len(CHECKS)} checks")
        return 0
    except Exception:
        traceback.print_exc()
        print("\nSMOKE TEST CRASHED")
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    raise SystemExit(main())
