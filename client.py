"""Minimal, dependency-free MiMo (Xiaomi) speech client.

MiMo exposes speech synthesis through an **OpenAI-compatible chat completions**
endpoint with an extra ``audio`` parameter, not through ``/v1/audio/speech``:

    POST https://api.xiaomimimo.com/v1/chat/completions
    {"model": "mimo-v2.5-tts", "messages": [...],
     "audio": {"format": "mp3", "voice": "冰糖"}, "stream": false}

The response carries base64 audio in ``choices[0].message.audio.data``; in
streaming mode each chunk carries a slice in ``choices[0].delta.audio.data``.

Only the standard library is used, and the HTTP call is funneled through a
pluggable ``transport`` so tests never touch the network.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Iterator, Mapping

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://api.xiaomimimo.com/v1"
STREAM_SAMPLE_RATE = 24000
STREAM_CHANNELS = 1
STREAM_SAMPLE_WIDTH = 2

# (url, headers, body_bytes, timeout) -> (status, response_bytes)
Transport = Callable[[str, Mapping[str, str], bytes, float], "tuple[int, bytes]"]

RETRYABLE_STATUS = frozenset({408, 409, 425, 429, 500, 502, 503, 504})


class MimoError(Exception):
    """Any failure talking to MiMo. ``retryable`` marks transient conditions."""

    def __init__(self, message: str, *, status_code: int | None = None,
                 retryable: bool = False, body: str = ""):
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable
        self.body = body

    @property
    def kind(self) -> str:
        if self.status_code == 401:
            return "auth"
        if self.status_code == 403:
            return "forbidden"
        if self.status_code == 404:
            return "not_found"
        if self.status_code == 413:
            return "too_large"
        if self.status_code == 429:
            return "rate_limited"
        if self.status_code and self.status_code >= 500:
            return "server"
        if self.status_code:
            return "http"
        return "network"


def _default_transport(url: str, headers: Mapping[str, str], body: bytes,
                       timeout: float) -> tuple[int, bytes]:
    request = urllib.request.Request(url, data=body, headers=dict(headers), method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(getattr(response, "status", 200) or 200), response.read()
    except urllib.error.HTTPError as exc:  # 4xx/5xx still carry a readable body
        try:
            payload = exc.read()
        except Exception:  # noqa: BLE001
            payload = b""
        return int(exc.code or 0), payload


def _extract_error_message(raw: bytes, status: int) -> str:
    text = (raw or b"").decode("utf-8", errors="replace").strip()
    if text:
        try:
            payload = json.loads(text)
        except (TypeError, ValueError):
            payload = None
        if isinstance(payload, dict):
            error = payload.get("error")
            if isinstance(error, dict):
                message = error.get("message") or error.get("code") or ""
                if message:
                    return str(message)[:500]
            if isinstance(error, str) and error.strip():
                return error.strip()[:500]
            message = payload.get("message") or payload.get("detail")
            if isinstance(message, str) and message.strip():
                return message.strip()[:500]
        return text[:500]
    return f"HTTP {status}"


def decode_b64_audio(data: Any) -> bytes:
    """Decode a base64 audio payload, tolerating whitespace and data-URI prefixes."""

    if not isinstance(data, str) or not data.strip():
        raise MimoError("response has no audio data")
    text = data.strip()
    if text.startswith("data:") and ";base64," in text:
        text = text.split(";base64,", 1)[1]
    text = "".join(text.split())
    try:
        return base64.b64decode(text, validate=False)
    except (binascii.Error, ValueError) as exc:
        raise MimoError(f"audio data is not valid base64: {exc}") from exc


def data_uri_for_sample(path: str) -> str:
    """``data:audio/<type>;base64,...`` for a local mp3/wav sample (voice clone)."""

    from pathlib import Path

    sample = Path(str(path or "")).expanduser()
    if not sample.is_file():
        raise MimoError(f"voice sample not found: {path}", retryable=False)
    suffix = sample.suffix.lower().lstrip(".")
    if suffix not in ("mp3", "wav"):
        raise MimoError(f"voice sample must be mp3 or wav, got .{suffix}")
    mime = "audio/mpeg" if suffix == "mp3" else "audio/wav"
    try:
        payload = sample.read_bytes()
    except OSError as exc:
        raise MimoError(f"cannot read voice sample {path}: {exc}") from exc
    if not payload:
        raise MimoError(f"voice sample is empty: {path}")
    return f"data:{mime};base64,{base64.b64encode(payload).decode('ascii')}"


class MimoClient:
    """Thin MiMo chat-completions TTS client."""

    def __init__(
        self,
        config,
        *,
        transport: Transport | None = None,
        sleep: Callable[[float], None] | None = None,
        api_key: str | None = None,
    ):
        self.config = config
        self._default_transport_used = transport is None
        self.transport = transport or _default_transport
        self._sleep = sleep or time.sleep
        self._api_key_override = api_key

    # -- helpers -----------------------------------------------------------
    def clone(self) -> "MimoClient":
        """A new client sharing the injected transport/sleep but no mutable state.

        The streaming path needs one client per concurrent sentence; cloning keeps
        the transport (and therefore test seams and connection reuse) while
        guaranteeing no retry/header state is shared between threads.
        """

        return MimoClient(
            self.config,
            transport=None if self._default_transport_used else self.transport,
            sleep=self._sleep,
            api_key=self._api_key_override,
        )

    @property
    def api_key(self) -> str:
        if self._api_key_override is not None:
            return str(self._api_key_override).strip()
        getter = getattr(self.config, "api_key", None)
        return getter() if callable(getter) else ""

    @property
    def base_url(self) -> str:
        return str(getattr(self.config, "base_url", DEFAULT_BASE_URL) or DEFAULT_BASE_URL).rstrip("/")

    @property
    def timeout(self) -> float:
        try:
            return max(1.0, float(getattr(self.config, "timeout", 120)))
        except (TypeError, ValueError):
            return 120.0

    @property
    def retries(self) -> int:
        try:
            return max(0, int(getattr(self.config, "retries", 1)))
        except (TypeError, ValueError):
            return 1

    def _headers(self) -> dict[str, str]:
        key = self.api_key
        if not key:
            raise MimoError(
                "MIMO_API_KEY is not set (or XIAOMI_API_KEY). Get a key at "
                "https://platform.xiaomimimo.com and put it in ~/.hermes/.env",
                retryable=False,
            )
        return {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "hermes-mimo-tts/1.0",
        }

    def _audio_payload(self, model: str, voice: str | None, fmt: str,
                       *, voice_sample: str | None, voice_design: str | None,
                       optimize_text_preview: bool | None) -> dict:
        audio: dict[str, Any] = {"format": fmt}
        if model.endswith("-voicedesign"):
            # The docs are explicit: this model does not accept a voice id, and
            # the voice comes from the user-message description instead.
            if optimize_text_preview is not None:
                audio["optimize_text_preview"] = bool(optimize_text_preview)
            return audio
        if model.endswith("-voiceclone"):
            sample = voice_sample or voice or ""
            audio["voice"] = data_uri_for_sample(sample)
            return audio
        if voice:
            audio["voice"] = voice
        return audio

    def build_request(
        self,
        text: str,
        *,
        emotion: str = "",
        voice: str | None = None,
        model: str | None = None,
        fmt: str = "mp3",
        style_tags=None,
        voice_design: str | None = None,
        voice_sample: str | None = None,
        optimize_text_preview: bool | None = None,
        stream: bool = False,
    ) -> dict:
        from . import prompt as prompt_mod

        resolved_model = str(model or getattr(self.config, "model", "mimo-v2.5-tts"))
        direction = prompt_mod.build_emotion(
            voice_design if resolved_model.endswith("-voicedesign") else "",
            emotion,
            getattr(self.config, "emotion", ""),
        )
        tags = style_tags if style_tags is not None else getattr(self.config, "style_tags", [])
        messages = prompt_mod.build_messages(
            text, emotion=direction, style_tags=tags, model=resolved_model,
        )
        return {
            "model": resolved_model,
            "messages": messages,
            "audio": self._audio_payload(
                resolved_model, voice, fmt, voice_sample=voice_sample,
                voice_design=voice_design, optimize_text_preview=optimize_text_preview,
            ),
            "stream": bool(stream),
        }

    # -- request -----------------------------------------------------------
    def _post(self, body: Mapping[str, Any], *, stream: bool = False) -> bytes:
        url = f"{self.base_url}/chat/completions"
        headers = self._headers()
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        if getattr(self.config, "log_requests", False):
            preview = dict(body)
            messages = preview.get("messages")
            if isinstance(messages, list):
                preview["messages"] = [
                    {**message, "content": (str(message.get("content"))[:120] + "…")
                     if len(str(message.get("content") or "")) > 120
                     else message.get("content")}
                    for message in messages if isinstance(message, Mapping)
                ]
            logger.debug("MiMo request: %s", json.dumps(preview, ensure_ascii=False)[:800])
        if stream:
            headers = {**headers, "Accept": "text/event-stream"}

        attempts = self.retries + 1
        last: MimoError | None = None
        for attempt in range(attempts):
            try:
                status, raw = self.transport(url, headers, payload, self.timeout)
            except MimoError:
                raise
            except Exception as exc:  # noqa: BLE001 - network layer varies by platform
                last = MimoError(f"request to MiMo failed: {exc}", retryable=True)
                if attempt + 1 < attempts:
                    self._sleep(0.5 * (2 ** attempt))
                    continue
                raise last from exc
            status = int(status or 0)
            if 200 <= status < 300:
                return raw or b""
            message = _extract_error_message(raw, status)
            last = MimoError(
                f"MiMo HTTP {status}: {message}",
                status_code=status,
                retryable=status in RETRYABLE_STATUS,
                body=(raw or b"")[:2000].decode("utf-8", errors="replace"),
            )
            if last.retryable and attempt + 1 < attempts:
                self._sleep(0.5 * (2 ** attempt))
                continue
            raise last
        raise last or MimoError("MiMo request failed")

    def synthesize(
        self,
        text: str,
        *,
        emotion: str = "",
        voice: str | None = None,
        model: str | None = None,
        fmt: str = "mp3",
        style_tags=None,
        voice_design: str | None = None,
        voice_sample: str | None = None,
        optimize_text_preview: bool | None = None,
    ) -> bytes:
        if not str(text or "").strip():
            raise MimoError("text is empty", retryable=False)
        body = self.build_request(
            text, emotion=emotion, voice=voice, model=model, fmt=fmt,
            style_tags=style_tags, voice_design=voice_design,
            voice_sample=voice_sample, optimize_text_preview=optimize_text_preview,
        )
        raw = self._post(body)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise MimoError(f"MiMo returned non-JSON response: {raw[:200]!r}") from exc
        choices = payload.get("choices") if isinstance(payload, dict) else None
        if not isinstance(choices, list) or not choices:
            raise MimoError("MiMo response has no choices")
        message = choices[0].get("message") if isinstance(choices[0], Mapping) else None
        audio = message.get("audio") if isinstance(message, Mapping) else None
        if not isinstance(audio, Mapping) or not audio.get("data"):
            raise MimoError("MiMo response has no audio data")
        return decode_b64_audio(audio.get("data"))

    def stream_pcm(
        self,
        text: str,
        *,
        emotion: str = "",
        voice: str | None = None,
        model: str | None = None,
        style_tags=None,
        voice_design: str | None = None,
        voice_sample: str | None = None,
        optimize_text_preview: bool | None = None,
    ) -> Iterator[bytes]:
        """Yield raw int16-LE mono PCM chunks at 24 kHz."""

        if not str(text or "").strip():
            raise MimoError("text is empty", retryable=False)
        body = self.build_request(
            text, emotion=emotion, voice=voice, model=model, fmt="pcm16",
            style_tags=style_tags, voice_design=voice_design,
            voice_sample=voice_sample, optimize_text_preview=optimize_text_preview,
            stream=True,
        )
        raw = self._post(body, stream=True)
        for data in iter_sse_audio(raw):
            yield data

    def list_voices(self) -> list[dict]:
        from .voices import VOICES

        return [dict(entry) for entry in VOICES]


def iter_sse_audio(raw: bytes) -> Iterator[bytes]:
    """Parse an SSE body from a MiMo streaming response into PCM byte chunks.

    Tolerates: ``data:`` lines with/without a space, multi-line events, empty
    ``choices`` heartbeats, JSON that is not an audio chunk, and ``[DONE]``.
    """

    text = (raw or b"").decode("utf-8", errors="replace")
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith(":"):
            continue
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if not payload or payload == "[DONE]":
            continue
        try:
            event = json.loads(payload)
        except (TypeError, ValueError):
            logger.debug("ignoring malformed SSE payload: %r", payload[:120])
            continue
        for chunk in _audio_from_event(event):
            yield chunk


def _audio_from_event(event: Any) -> Iterator[bytes]:
    if not isinstance(event, Mapping):
        return
    choices = event.get("choices")
    if not isinstance(choices, list):
        return
    for choice in choices:
        if not isinstance(choice, Mapping):
            continue
        delta = choice.get("delta")
        if not isinstance(delta, Mapping):
            # Some servers answer a stream with a single non-streaming message.
            delta = choice.get("message")
        if not isinstance(delta, Mapping):
            continue
        audio = delta.get("audio")
        data = audio.get("data") if isinstance(audio, Mapping) else None
        if data:
            try:
                yield decode_b64_audio(data)
            except MimoError:
                logger.debug("dropping undecodable audio chunk", exc_info=True)


def wrap_pcm_as_wav(pcm: bytes, *, sample_rate: int = STREAM_SAMPLE_RATE,
                    channels: int = STREAM_CHANNELS,
                    sample_width: int = STREAM_SAMPLE_WIDTH) -> bytes:
    """Prepend a canonical 44-byte WAV header to raw PCM."""

    import struct

    data = bytes(pcm or b"")
    byte_rate = sample_rate * channels * sample_width
    block_align = channels * sample_width
    header = b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVE"
    header += b"fmt " + struct.pack(
        "<IHHIIHH", 16, 1, channels, sample_rate, byte_rate, block_align,
        sample_width * 8,
    )
    header += b"data" + struct.pack("<I", len(data))
    return header + data
