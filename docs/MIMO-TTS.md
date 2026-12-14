# 使用指南 — mimo-tts

本页覆盖 `mimo-tts` 的安装、启用、情感控制、音色与排障。它与同为纯标准库实现的 `token-billing`（见 [README](../README.md)）互不干扰，可以同时启用；实现契约见 [SPEC.md](../SPEC.md)。配置速查在[第 7 节](#7-配置速查)，排障在[第 10 节](#10-排障)。

## 1. 它是什么

小米 MiMo-V2.5-TTS 系列目前**限时免费**，但它的接口不是标准的 `/v1/audio/speech`，而是 **OpenAI 兼容的 `/v1/chat/completions` + `audio` 参数**（WAV / MP3 / PCM16 base64 回包）。`mimo-tts` 因此做「音频桥接层」：

- **TTS Provider 桥接**：注册名为 `mimo` 的 provider，把 Hermes 的 `synthesize()` / `stream()` 契约翻译成 MiMo 的 chat-completions 调用。把 `tts.provider` 设成 `mimo` 后，`text_to_speech` 工具、回复自动语音、语音模式流式播放、网关 voice bubble 全部改走小米免费接口。
- **情感 / 风格控制**：MiMo 的自然语言指令放在 `role: user` 消息里，音频标签写在 `role: assistant` 正文里；插件把 Hermes 的 `instructions`、`mimo_speech` 工具参数与配置默认值统一映射到这两条消息。
- **三种音色来源**：预置音色、文本设计（voicedesign）、样本复刻（voiceclone）。
- **显式发语音工具** `mimo_speech`：模型在「这一句想发语音」时直接指定情感、音色、标签与模型。

插件不查余额、不代理其他供应商、不做 STT；免费额度的口径以官方文档为准。官方文档：[语音合成 v2.5 使用指南](https://mimo.mi.com/docs/zh-CN/quick-start/usage-guide/audio/speech-synthesis-v2.5)；API Key 在 [platform.xiaomimimo.com](https://platform.xiaomimimo.com) 申请。

## 2. 安装与启用

插件使用扁平布局，目录名即插件 id：

```bash
mkdir -p ~/.hermes/plugins
cp -r mimo-tts ~/.hermes/plugins/mimo-tts
hermes plugins enable mimo-tts
hermes plugins validate mimo-tts        # 期望 Validation passed
```

Windows（PowerShell）：

```powershell
New-Item -ItemType Directory -Force "$env:USERPROFILE\.hermes\plugins" | Out-Null
Copy-Item -Recurse mimo-tts "$env:USERPROFILE\.hermes\plugins\mimo-tts"
hermes plugins enable mimo-tts
```

插件是 **opt-in** 的：只把目录放进去不会生效，必须 `hermes plugins enable mimo-tts`（等价于在 `plugins.enabled` 里加一项）。然后编辑 `~/.hermes/config.yaml`，把 TTS 路由指向 mimo：

```yaml
plugins:
  enabled:
    - token-billing
    - mimo-tts

tts:
  provider: mimo            # 关键：不设就不会路由到本插件
  mimo:
    model: mimo-v2.5-tts
    voice: 冰糖
    emotion: 温柔，语速偏慢   # 可选：默认情感方向
```

Key 从环境变量读取：`MIMO_API_KEY`，缺失时回退 `XIAOMI_API_KEY`；不建议写进 YAML（配置文件容易被同步）：

```bash
export MIMO_API_KEY="sk-..."
```

```powershell
$env:MIMO_API_KEY = "sk-..."
```

重启 Hermes 后运行 `/mimo` 验证：能看到 key 是否就绪、当前 model / voice / 默认情感 / 输出格式与可用音色即安装成功。

## 3. 模型与音色

| 模型 | 用途 | 关键约束 |
| --- | --- | --- |
| `mimo-v2.5-tts` | 预置音色合成，默认 | `voice` 填音色 id |
| `mimo-v2.5-tts-voicedesign` | 用一段文字描述「设计」音色 | **必须省略** `voice`，改用 `voice_design`；可选 `optimize_text_preview` |
| `mimo-v2.5-tts-voiceclone` | 用本地 mp3 / wav 样本复刻音色 | `voice_sample` 指向本地文件，插件转成 `data:` URI 提交 |

预置音色（`mimo-v2.5-tts` 可用，也是 `list_voices()` 返回的 9 个）：

| 音色 id | 语言 | 说明 |
| --- | --- | --- |
| `mimo_default` | 中文 | 默认音色（`tts.mimo.voice` 的默认值） |
| `冰糖` | 中文 | 预置 |
| `茉莉` | 中文 | 预置 |
| `苏打` | 中文 | 预置 |
| `白桦` | 中文 | 预置 |
| `Mia` | 英文 | 预置 |
| `Chloe` | 英文 | 预置 |
| `Milo` | 英文 | 预置 |
| `Dean` | 英文 | 预置 |

音色的具体听感、适用场景与试听以[官方文档](https://mimo.mi.com/docs/zh-CN/quick-start/usage-guide/audio/speech-synthesis-v2.5)为准；`/mimo voices` 可随时列出当前可用音色。中文音色读中文、英文音色读英文效果最好，混读时以 `emotion` 描述补充语气方向。

## 4. 情感与风格控制

先看协议：MiMo 把风格当成**对话**——自然语言方向放 `user` 消息，待合成正文放 `assistant` 消息：

```json
{
  "messages": [
    {"role": "user", "content": "温柔但疲惫，语速偏慢"},
    {"role": "assistant", "content": "（疲惫）今天有点累，但还撑得住。[叹气]"}
  ]
}
```

`user` 消息为空时整个省略（voicedesign 除外）。三条入口最终都落到这两条消息上：

| 入口 | 写法 | 适用 |
| --- | --- | --- |
| `text_to_speech(instructions=...)` | `text_to_speech(text="...", instructions="温柔但疲惫，语速偏慢")` | 沿用既有工具，模型自己决定发语音 |
| `mimo_speech` 工具 | `text` + `emotion` + `style_tags`（可再带 `voice` / `model` / `voice_design` / `voice_sample`） | 需要同时指定音色、模型或标签 |
| 配置默认值 | `tts.mimo.emotion` / `tts.mimo.style_tags` | 全局统一语气 |

### 4.1 `instructions` 为什么能被截获

Hermes 的 `text_to_speech` 只在 OpenAI 内置分支里使用 `instructions`，**不会**把它转发给插件 provider。插件因此注册 `tool_request` 中间件：在工具执行前观察参数，把非空的 `instructions` 存入一次性槽（线程槽 + `session_id` 会话槽，TTL 600 秒），紧邻的那次 `synthesize()` / `stream()` 取用后立即清空——一句 `instructions` 只影响下一次合成，不会串到后面的句子。中间件**只观察、不改参数**，返回值恒为 `None`，所有异常自行吞掉。

优先级：`mimo_speech` 的 `emotion` 参数 > 截获的 `instructions` > `tts.mimo.emotion`。描述会被截断到 500 字符。

### 4.2 风格标签与音频标签

`style_tags: ["开心", "温柔"]` 会规范化成正文开头的 `（开心 温柔）`（全角括号，MiMo 文档推荐格式）。正文里已有的 `(...)` / `（...）` / `[...]` 标签**原样保留**，插件不解析、不改写、不删除——所以行内音频标签直接写进正文即可：

```text
（开心 温柔）今天天气真好。[笑声]要不要出去走走？
```

规则：正文已有开头标签且 `style_tags` 为空 → 原样返回（用户自己写的标签优先）；两者都有 → 合并进同一对括号，不叠加两对。

## 5. `mimo_speech` 工具

供模型主动发语音，参数 `text` 必填，其余可选：

| 参数 | 说明 |
| --- | --- |
| `text` | 要朗读的原文（中文 / 英文） |
| `emotion` | 自然语言表达方向，如 `温柔但疲惫，语速偏慢` |
| `style_tags` | 开头风格标签数组，如 `["开心", "温柔"]` |
| `voice` | 预置音色 id（列表见[第 3 节](#3-模型与音色)） |
| `model` | `mimo-v2.5-tts`（默认）/ `-voicedesign` / `-voiceclone` |
| `voice_design` | voicedesign 模型的音色描述 |
| `voice_sample` | voiceclone 模型的本地 mp3 / wav 路径 |

返回 JSON 字符串：`{"success": true, "file_path": "...", "media_tag": "[[audio_as_voice]]\nMEDIA:...", "voice_compatible": true, "provider": "mimo", "model": "...", "voice": "...", "emotion": "...", "style_tags": [...], "format": "mp3", "chars": 27, "seconds": 1.8, "bytes": 9610, "elapsed_ms": 42}`；失败返回 `{"success": false, "error": "...", "error_kind": "...", "status_code": ...}`，**绝不抛异常**。`seconds` 是估算值（PCM 载荷精确为 `pcm_bytes / 48000`，其余格式按 5 字/秒估算）。无 key 时工具通过 `check_fn` 对模型隐藏。

## 6. `/mimo` 命令

| 命令 | 作用 |
| --- | --- |
| `/mimo` | 状态：key、model、voice、默认情感、输出格式、可用音色 |
| `/mimo voices` | 预置音色表 |
| `/mimo models` | 三个模型与能力 |
| `/mimo emotion [文本]` | 查看 / 设置默认情感；`/mimo emotion off` 清空 |
| `/mimo voice <id>` | 设置默认音色 |
| `/mimo set <key> <value>` | 写 `tts.mimo.<key>`（仅白名单键，未知键会被拒绝） |
| `/mimo keys` | 列出 `/mimo set` 允许的键 |
| `/mimo test [文本]` | 用当前配置合成一条语音，返回 `MEDIA` 路径 |
| `/mimo help` | 帮助 |

命令全部返回纯文本、永不抛异常。`/mimo set` 走 `hermes_cli.config` 的读写 API（`load_config` / `save_config`），不手写 YAML。

## 7. 配置速查

配置写在 `tts.mimo` 下（Hermes 的 TTS 分发按 `tts.<provider>.*` 读取；同时支持 `plugins.entries.mimo-tts.settings` 作为插件私有配置）。未写的键取默认值，改动后需重启 Hermes 生效。

| 键 | 默认值 | 说明 |
| --- | --- | --- |
| `enabled` | `true` | 插件总开关 |
| `api_key` | `""` | 空 = 依次尝试 `MIMO_API_KEY` / `XIAOMI_API_KEY` |
| `base_url` | `https://api.xiaomimimo.com/v1` | OpenAI 兼容端点前缀，实际请求 `/chat/completions` |
| `model` | `mimo-v2.5-tts` | 三个模型见[第 3 节](#3-模型与音色) |
| `voice` | `mimo_default` | 默认音色 id |
| `format` | `mp3` | `mp3` / `wav` / `pcm16` |
| `max_text_length` | `800` | 单次请求最大字符数；Hermes 据此分块，插件内部再兜底切分 |
| `timeout` | `120` | 单次 HTTP 超时（秒） |
| `retries` | `1` | 5xx / 429 / 网络错误重试次数，指数退避 `0.5 * 2**n` 秒；4xx 不重试 |
| `emotion` | `""` | 默认情感描述（`user` 消息），空 = 不发送 |
| `style_tags` | `[]` | 默认开头风格标签，如 `["温柔"]` |
| `voice_design` | `""` | voicedesign 模型的音色描述 |
| `voice_sample` | `""` | voiceclone 用的本地 mp3 / wav 路径 |
| `optimize_text_preview` | `false` | 仅 voicedesign：是否让服务端优化正文预览 |
| `voice_compatible` | `true` | 允许 Hermes 转 Ogg/Opus 发 voice bubble |
| `streams_pcm` | `true` | 语音模式流式播放（24 kHz int16 PCM） |
| `log_requests` | `false` | DEBUG 日志是否打印请求体摘要（正文截断 120 字符） |

## 8. 输出、投递与流式

- 合成结果落在插件数据目录的 `audio/` 下，文件名形如 `mimo_<UTC时间戳>_<rand>.mp3`（绝对路径）。数据目录默认 `~/.hermes/plugin-data/mimo-tts/`（Windows 未设 `HERMES_HOME` 时为 `%LOCALAPPDATA%\hermes\plugin-data\mimo-tts\`），可用 `HERMES_MIMO_TTS_DATA_DIR` 覆盖；插件**从不写入安装目录** `~/.hermes/plugins/mimo-tts/`。
- 常规情况（正文 ≤ `max_text_length`）单次请求，`mp3` / `wav` 字节原样写盘；`pcm16` 会补上 44 字节 WAV 头并把文件命名为 `.wav`（`synthesize()` 只交付可播放容器，裸 PCM 只由流式接口提供）。文本被切成多块时，每块以 `pcm16` 请求、PCM 拼接后套 44 字节 WAV 头写成单个 WAV（直接拼 MP3 帧会得到很多播放器拒绝的文件，插件不假设系统有音频工具链）。
- 工具与命令返回 `MEDIA:` 路径（工具另带 `[[audio_as_voice]]` 标记），Hermes 据此把音频作为附件投递。
- `voice_compatible: true`（默认）：Hermes 会把非 `.ogg` 输出用 ffmpeg 转成 Ogg/Opus，Telegram 等网关显示真正的 voice bubble；关掉后按普通音频文件发送。
- `streams_pcm: true`（默认）：语音模式的流式播放走 `stream(text, format="pcm")`，裸 int16 LE、24 kHz、单声道 PCM；最多 3 句并发预取，provider 每次调用独立请求、不共享可变状态。
- 音频按时间戳命名不会覆盖，长期使用可定期清理 `<data_dir>/audio/`。

## 9. 与 token-billing 共存

两个插件可以同时启用，互不依赖：

- 配置分区不同：`mimo-tts` 读 `tts.mimo`，`token-billing` 读 `plugins.entries.token-billing.settings`，没有同名键冲突。
- 都是纯标准库实现，不引入第三方包；测试同用 `python -m unittest discover -s tests -v`。
- TTS 合成直接请求 MiMo 的 HTTP 接口，不经过 Hermes 的 LLM provider 请求链，因此不会出现在 billing footer 的 token 统计里。

## 10. 排障

| 现象 | 排查 |
| --- | --- |
| 没有 key | `mimo_speech` 工具对模型隐藏；`text_to_speech` 返回明确的 key 缺失错误，插件不崩。设置 `MIMO_API_KEY` 或 `XIAOMI_API_KEY` 后重启 |
| `401 Unauthorized` | key 错误，或 `base_url` 指向了别的服务（默认 `https://api.xiaomimimo.com/v1`）；确认 key 属于小米开放平台 |
| 文本很长时被截断 / 只合成一部分 | 单次请求受 `max_text_length`（默认 800）限制，Hermes 会先分块，插件再按句子兜底切分；仍报 `413` 说明单次正文过长，调小 `max_text_length` 或分段调用 |
| `response has no audio data` | 模型与 `format` 不匹配（例如 voicedesign 请求了不支持的输出格式），或服务端回了错误结构；先用 `/mimo test` 复现，再核对 `model` / `format` |
| 收到的是文件不是 voice bubble | `voice_compatible` 为 `false`，或系统里没有 `ffmpeg`（Ogg/Opus 转换依赖它） |
| 插件不在 `/mimo` 与工具列表里 | 没有 `hermes plugins enable mimo-tts`，或目录布局不对（应为 `~/.hermes/plugins/mimo-tts/plugin.yaml`）；改完重启 Hermes |
| voicedesign 模型报 400 且提到 `voice` | voicedesign **不支持** `voice` 字段；把 `tts.mimo.voice` 留空并改用 `voice_design`，或调用时显式切到 `mimo-v2.5-tts` |

更多排查入口：`/mimo` 看 key 与配置，`/mimo test 你好` 做最小合成验证，`log_requests: true` 可在 DEBUG 日志里看到请求体摘要（正文截断 120 字符）。

## 11. 开发与测试

```bash
cd mimo-tts
python -m unittest discover -s tests -v
python scripts/smoke_test.py            # 手工端到端：假 HTTP → 真 provider → 真工具
```

- 与 `token-billing` 共用一套测试思路：`tests/mimo_harness.py` 用 `importlib` 以合法包名 `mimo_tts_pkg` 加载插件（目录名含连字符，内部模块用相对导入），`FakeTransport` 注入假 HTTP 响应，不访问 `~/.hermes`、不发真实网络请求。
- 覆盖 prompt 拼装、请求体形状与 base64 解码、流式 SSE、provider 写盘与线程安全、`emotion` 一次性消费、工具 / 命令 / 中间件端到端，以及清单字段审计。
- Windows 控制台默认 cp936，输出中文与 emoji 可能触发 `UnicodeEncodeError`，先 `$env:PYTHONUTF8=1`（或 `chcp 65001`）再跑。
