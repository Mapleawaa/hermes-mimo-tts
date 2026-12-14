"""Tool schema for ``mimo_speech``.

The description is the model's only guide for *when* to speak instead of writing,
so it names the user-facing triggers explicitly (the user asked for voice/audio,
or the assistant decided the next message should be spoken) and documents the two
independent style levers MiMo exposes.
"""

from __future__ import annotations

MIMO_SPEECH = {
    "name": "mimo_speech",
    "description": (
        "Speak text out loud with Xiaomi MiMo TTS (free) and return a playable audio "
        "file that the chat platform delivers as a voice message. Use it when the user "
        "asks for a voice/audio answer (\"用语音说\"、\"发条语音\"、\"念给我听\") or when you "
        "decide the next reply should be spoken. `emotion` is a natural-language acting "
        "direction — tone, mood, pace, character — e.g. '温柔但疲惫，语速偏慢', "
        "'兴奋地上扬语调，像刚中奖'. `style_tags` are MiMo style words placed at the very "
        "start of the audio (开心/悲伤/温柔/高冷/粤语/东北话/唱歌 …). Inline audio tags "
        "like （叹气） or [笑声] inside `text` are honoured verbatim. Pick `voice` from the "
        "preset list; use `model` + `voice_design` to design a voice from a description, "
        "or `model` + `voice_sample` to clone a local mp3/wav sample."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "text": {
                "type": "string",
                "description": "Exact words to speak (Chinese or English). Keep it natural for speech; "
                               "markdown is stripped by Hermes before synthesis.",
            },
            "emotion": {
                "type": "string",
                "description": "Natural-language delivery direction: tone, mood, pace, character, "
                               "or a full director-style brief. Optional.",
            },
            "style_tags": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Leading MiMo style tags, e.g. ['温柔'], ['开心'], ['粤语']. "
                               "Merged with any tag already at the start of `text`.",
            },
            "voice": {
                "type": "string",
                "description": "Preset voice id: mimo_default, 冰糖, 茉莉, 苏打, 白桦, Mia, Chloe, Milo, Dean.",
            },
            "model": {
                "type": "string",
                "enum": ["mimo-v2.5-tts", "mimo-v2.5-tts-voicedesign", "mimo-v2.5-tts-voiceclone"],
                "description": "mimo-v2.5-tts (preset voices, default), -voicedesign (describe a voice), "
                               "-voiceclone (clone a sample).",
            },
            "voice_design": {
                "type": "string",
                "description": "Voice description for the -voicedesign model, e.g. "
                               "'二十多岁的年轻女性，嗓音温柔带一点疲惫'. Required for that model.",
            },
            "voice_sample": {
                "type": "string",
                "description": "Local absolute path to an mp3/wav sample for the -voiceclone model.",
            },
        },
        "required": ["text"],
    },
}
