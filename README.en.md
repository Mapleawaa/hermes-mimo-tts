# mimo-tts — free Xiaomi MiMo speech synthesis for Hermes Agent

> Bridges Xiaomi MiMo-V2.5-TTS (**free for a limited time**) into Hermes as the `mimo` TTS provider, so `text_to_speech`, automatic reply speech, voice-mode streaming and gateway voice bubbles all use Xiaomi's endpoint. Adds emotion / voice control and a `mimo_speech` tool.

- **Plugin id**: `mimo-tts`
- **Install path**: `~/.hermes/plugins/mimo-tts/`
- **Enable with**: `hermes plugins enable mimo-tts`, then set `tts.provider` to `mimo`
- **Settings**: `tts.mimo` in `~/.hermes/config.yaml` (also `plugins.entries.mimo-tts.settings`)
- **Dependencies**: Python standard library only (`urllib`, `json`, `base64`); no third-party packages
- **License**: [MIT](LICENSE)
- **Docs**: [User guide](docs/MIMO-TTS.md) · [Implementation contract](SPEC.md) · [中文](README.md)
- **Official docs**: [MiMo speech synthesis v2.5](https://mimo.mi.com/docs/zh-CN/quick-start/usage-guide/audio/speech-synthesis-v2.5), [API key](https://platform.xiaomimimo.com)

## Why

Hermes ships several TTS backends (Edge / OpenAI / ElevenLabs / MiniMax / Mistral / Gemini / xAI / local Piper and friends); they are either paid or limited. MiMo's speech models are free right now and accept a **natural-language acting direction**, but the API is not the standard `/v1/audio/speech` — it is an **OpenAI-compatible `/v1/chat/completions` with an `audio` parameter** returning base64 audio. That cannot be expressed as a Hermes command provider.

This plugin is the bridge: it translates Hermes' `synthesize()` / `stream()` contract onto MiMo's chat completions, and recovers the `instructions` argument Hermes never forwards to plugin providers so it can be used as the emotion direction.

## Features

- **TTS provider bridge**: registers the `mimo` provider; with `tts.provider: mimo` every existing voice path routes to Xiaomi's free endpoint.
- **Emotion / style control**, three routes: `text_to_speech(instructions=...)` (captured by a `tool_request` middleware), the `emotion` / `style_tags` arguments of the `mimo_speech` tool, or the `tts.mimo.emotion` default.
- **Style tags**: a leading `（开心 温柔）` block plus inline `[笑声]` / `（叹气）` audio tags are passed through verbatim.
- **Three voice sources**: nine preset voices, text-designed voices (`-voicedesign`), and sample cloning (`-voiceclone`).
- **Streaming PCM**: voice mode plays sentence by sentence at 24 kHz int16 mono, compatible with Hermes' `_PluginPCMStreamer`.
- **Playable containers**: multi-chunk text is assembled into a valid WAV (concatenated MP3 frames are rejected by many players); a single-chunk `pcm16` payload also gets a WAV header.
- **`/mimo` command**: status, voice and model tables, emotion, voice switching, whitelisted config writes, and a quick listen.
- **Fail-open**: every hook / middleware / tool / command swallows its own errors, and `is_available()` neither uses the network nor raises.

## Install & enable

```bash
cp -r mimo-tts ~/.hermes/plugins/mimo-tts
hermes plugins enable mimo-tts
hermes plugins validate mimo-tts        # expect "Validation passed"
export MIMO_API_KEY="sk-..."            # or XIAOMI_API_KEY
```

`~/.hermes/config.yaml`:

```yaml
tts:
  provider: mimo            # required: without it nothing routes here
  mimo:
    model: mimo-v2.5-tts
    voice: 冰糖
    emotion: 温柔，语速偏慢   # optional default direction
```

After a restart, `/mimo` shows whether the key, model and voice are ready; `/mimo test 你好` performs a minimal synthesis.

## Commands

| Command | Purpose |
| --- | --- |
| `/mimo` | Status: key, model, voice, emotion, output directory |
| `/mimo voices` / `/mimo models` | Preset voices / models and capabilities |
| `/mimo emotion [text\|off]` | Show, set or clear the default emotion |
| `/mimo voice <id>` | Switch the default voice |
| `/mimo set <key> <value>` | Write `tts.mimo.<key>` (whitelisted keys) |
| `/mimo test [text]` | Synthesize one utterance with the current settings |

## Project layout

This plugin is self-contained in `mimo-tts/` — copy that one directory into `~/.hermes/plugins/`. `tests/`, `scripts/` and `docs/` do not affect loading (Hermes only reads `plugin.yaml` and `__init__.py`).

```text
mimo-tts/
├── plugin.yaml         # manifest (provides_tools / provides_middleware / config_schema / optional_env)
├── __init__.py         # register(ctx) entry point
├── paths.py  config.py  client.py  prompt.py  emotion.py  voices.py
├── provider.py  tools.py  schemas.py  commands.py  plugin.py
├── README.md / README.en.md
├── SPEC.md             # implementation contract (authoritative)
├── docs/MIMO-TTS.md    # full user guide (emotion control, voices, troubleshooting)
├── tests/              # unittest suite (mimo_harness.py + 9 test_mimo_*.py)
└── scripts/smoke_test.py
```

The companion plugin is [`token-billing/`](https://github.com/Mapleawaa/hermes-token-billing/blob/main/README.en.md) (usage and cost tracking); the two are independent and can be enabled together.

## Development & tests

Run from inside the plugin directory (this plugin is self-contained: code, docs, tests and scripts live together):

```bash
cd mimo-tts
python -m unittest discover -s tests -v
python scripts/smoke_test.py
```

Tests load the plugin via `importlib` under the valid package name `mimo_tts_pkg` (the directory has a hyphen, so modules use relative imports), inject fake HTTP responses through `FakeTransport`, never touch `~/.hermes` and never hit the network.

## License

Released under the MIT license. Use, modify and redistribute freely; keep the copyright and license notice.

## Standalone installation

Back up any existing installation before cloning. Keep configuration and runtime data outside the checkout.

~~~sh
git clone https://github.com/Mapleawaa/hermes-mimo-tts.git ~/.hermes/plugins/mimo-tts
hermes plugins enable mimo-tts
~~~

Restart Hermes after enabling the plugin.
