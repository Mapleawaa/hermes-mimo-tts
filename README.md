# mimo-tts — 小米 MiMo 免费语音合成桥接插件

> 把小米 MiMo-V2.5-TTS（**限时免费**）桥接成 Hermes 的 `mimo` TTS provider：`text_to_speech`、回复自动语音、语音模式流式播放、网关 voice bubble 全部走小米接口；额外提供情感 / 音色控制与 `mimo_speech` 工具。

- **插件 id**：`mimo-tts`
- **安装位置**：`~/.hermes/plugins/mimo-tts/`
- **启用方式**：`hermes plugins enable mimo-tts`，并把 `tts.provider` 设为 `mimo`
- **配置位置**：`tts.mimo`（`~/.hermes/config.yaml`），也支持 `plugins.entries.mimo-tts.settings`
- **依赖**：仅 Python 标准库（`urllib` / `json` / `base64`），无第三方包
- **许可**：[MIT](LICENSE)
- **文档**：[使用指南](docs/MIMO-TTS.md) · [实现契约](SPEC.md) · [English](README.en.md)
- **官方文档**：[MiMo 语音合成 v2.5](https://mimo.mi.com/docs/zh-CN/quick-start/usage-guide/audio/speech-synthesis-v2.5)、[API Key](https://platform.xiaomimimo.com)

## 为什么需要它

Hermes 内置的 TTS（Edge / OpenAI / ElevenLabs / MiniMax / Mistral / Gemini / xAI / 本地 Piper 等）要么付费、要么音色一般。MiMo 的语音模型目前免费，而且支持**自然语言情感指令**，但它的接口不是标准的 `/v1/audio/speech`，而是 **OpenAI 兼容的 `/v1/chat/completions` + `audio` 参数**（音频以 base64 回包），因此无法用 Hermes 的「command provider」简单替换。

本插件做音频桥接层：把 Hermes 的 `synthesize()` / `stream()` 契约翻译成 MiMo 的 chat-completions 调用，并把 Hermes 藏起来的 `instructions` 参数抢救回来，喂给 MiMo 当情感方向。

## 功能一览

- **TTS Provider 桥接**：注册 provider `mimo`，`tts.provider: mimo` 后所有既有语音能力改走小米免费接口。
- **情感 / 风格控制**（三条入口）：`text_to_speech(instructions=...)`（用 `tool_request` 中间件截获）、`mimo_speech` 工具的 `emotion` / `style_tags`、`tts.mimo.emotion` 默认值。
- **风格标签**：正文开头的 `（开心 温柔）`、行内 `[笑声]` / `（叹气）` 等音频标签原样透传给 MiMo。
- **三种音色来源**：9 个预置音色、文本设计（`-voicedesign`）、样本复刻（`-voiceclone`）。
- **流式 PCM**：语音模式按句流式播放，24 kHz int16 mono，兼容 Hermes 的 `_PluginPCMStreamer`。
- **可播放容器**：多块文本合成后拼成合法 WAV（直接拼 MP3 帧会得到播放器拒绝的文件）；单块 `pcm16` 也会补 WAV 头。
- **`/mimo` 命令**：状态、音色表、模型表、情感、音色切换、白名单写配置、试听。
- **失败安全**：所有 hook / 中间件 / 工具 / 命令 fail-open，`is_available()` 不联网不抛异常。

## 安装与启用

```bash
cp -r mimo-tts ~/.hermes/plugins/mimo-tts
hermes plugins enable mimo-tts
hermes plugins validate mimo-tts        # 期望 Validation passed
export MIMO_API_KEY="sk-..."            # 或 XIAOMI_API_KEY
```

`~/.hermes/config.yaml`：

```yaml
tts:
  provider: mimo            # 关键：不设就不会路由到本插件
  mimo:
    model: mimo-v2.5-tts
    voice: 冰糖
    emotion: 温柔，语速偏慢   # 可选默认情感
```

重启后 `/mimo` 查看 key / 模型 / 音色是否就绪，`/mimo test 你好` 做最小合成验证。

## 常用命令

| 命令 | 作用 |
| --- | --- |
| `/mimo` | 状态：key、模型、音色、情感、输出目录 |
| `/mimo voices` / `/mimo models` | 预置音色表 / 模型与能力 |
| `/mimo emotion [文本\|off]` | 查看、设置、清空默认情感 |
| `/mimo voice <id>` | 切换默认音色 |
| `/mimo set <键> <值>` | 写 `tts.mimo.<键>`（白名单键） |
| `/mimo test [文本]` | 用当前配置合成一条语音 |

## 项目结构

本插件自包含在 `mimo-tts/` 一个目录里，把整个目录拷到 `~/.hermes/plugins/` 即可；`tests/`、`scripts/`、`docs/` 不会影响 Hermes 加载（它只读 `plugin.yaml` 与 `__init__.py`）。

```text
mimo-tts/
├── plugin.yaml         # 清单（provides_tools / provides_middleware / config_schema / optional_env）
├── __init__.py         # register(ctx) 入口
├── paths.py  config.py  client.py  prompt.py  emotion.py  voices.py
├── provider.py  tools.py  schemas.py  commands.py  plugin.py
├── README.md / README.en.md
├── SPEC.md             # 实现契约（最高优先级）
├── docs/MIMO-TTS.md    # 完整使用指南（情感控制、音色、排障）
├── tests/              # unittest 套件（mimo_harness.py + 9 个 test_mimo_*.py）
└── scripts/smoke_test.py
```

配套的独立插件是 [`token-billing/`](https://github.com/Mapleawaa/hermes-token-billing)（用量与费用统计），两者互不依赖，可同时启用。

## 开发与测试

在插件目录里运行（本插件自包含，测试与本体同目录）：

```bash
cd mimo-tts
python -m unittest discover -s tests -v
python scripts/smoke_test.py
```

测试用 `importlib` 以合法包名 `mimo_tts_pkg` 加载插件（目录名含连字符，内部模块用相对导入），`FakeTransport` 注入假 HTTP 响应，不访问 `~/.hermes`、不发真实网络请求。

## 许可

本项目以 MIT 许可证发布。可自由使用、修改与分发，请保留版权与许可声明。

## 独立安装

Hermes Agent 的小米 MiMo 语音合成插件，支持音色与情感控制。

在 Hermes 所在环境执行以下命令。已有同名目录时先备份配置和本地修改。

~~~sh
git clone https://github.com/Mapleawaa/hermes-mimo-tts.git ~/.hermes/plugins/mimo-tts
hermes plugins enable mimo-tts
~~~

重启 Hermes 后按下文配置验证。更新时在插件目录执行 `git pull --ff-only`。配置文件与运行数据放在插件仓库之外。
