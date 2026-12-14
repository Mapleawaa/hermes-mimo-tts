"""MiMo preset voices and model catalogue.

Values are exactly the ids the API accepts (``audio.voice``). Chinese voices use
their Chinese names; the API treats them as opaque strings.
"""

from __future__ import annotations

VOICES: tuple[dict, ...] = (
    {"id": "mimo_default", "display": "MiMo 默认", "language": "auto", "gender": None,
     "note": "中国集群默认冰糖，其他集群默认 Mia"},
    {"id": "冰糖", "display": "冰糖", "language": "zh", "gender": "female"},
    {"id": "茉莉", "display": "茉莉", "language": "zh", "gender": "female"},
    {"id": "苏打", "display": "苏打", "language": "zh", "gender": "male"},
    {"id": "白桦", "display": "白桦", "language": "zh", "gender": "male"},
    {"id": "Mia", "display": "Mia", "language": "en", "gender": "female"},
    {"id": "Chloe", "display": "Chloe", "language": "en", "gender": "female"},
    {"id": "Milo", "display": "Milo", "language": "en", "gender": "male"},
    {"id": "Dean", "display": "Dean", "language": "en", "gender": "male"},
)

VOICE_IDS: tuple[str, ...] = tuple(entry["id"] for entry in VOICES)

MODELS: tuple[dict, ...] = (
    {
        "id": "mimo-v2.5-tts",
        "display": "MiMo v2.5 TTS",
        "languages": ["zh", "en"],
        "capabilities": ["preset_voices", "style_tags", "streaming"],
        "max_text_length": 800,
    },
    {
        "id": "mimo-v2.5-tts-voicedesign",
        "display": "MiMo v2.5 TTS · 文本设计音色",
        "languages": ["zh", "en"],
        "capabilities": ["voice_design", "optimize_text_preview"],
        "max_text_length": 800,
    },
    {
        "id": "mimo-v2.5-tts-voiceclone",
        "display": "MiMo v2.5 TTS · 音色复刻",
        "languages": ["zh", "en"],
        "capabilities": ["voice_clone"],
        "max_text_length": 800,
    },
)


def find_voice(voice_id: str) -> dict | None:
    key = str(voice_id or "").strip().casefold()
    for entry in VOICES:
        if entry["id"].casefold() == key or str(entry.get("display", "")).casefold() == key:
            return dict(entry)
    return None


def is_known_voice(voice_id: str) -> bool:
    return find_voice(voice_id) is not None
