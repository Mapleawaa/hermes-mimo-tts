# SPEC — `mimo-tts` Hermes 插件（实现契约）

> 本文件是实现契约。`mimo-tts/` 下的代码、`tests/` 下 `test_mimo_*` 测试、`docs/MIMO-TTS.md`
> 都必须与本文一致。若需偏离，先改本文再改代码。
>
> 上一轮 `token-billing` 插件在生产环境（Hermes v0.22.2）踩过的坑，本轮直接规避：
> ① 清单必须声明 `provides_middleware`，且**不要**写 `manifest_version`；
> ② 只使用清单/校验器认识的字段；③ 插件只依赖标准库；④ 所有 hook/中间件 fail-open；
> ⑤ 部署后用 `hermes plugins validate` + 真实调用验证。

## 1. 目标（用户需求）

Hermes 内置 TTS（Edge / OpenAI / ElevenLabs / MiniMax …）要么付费、要么音色一般。小米
MiMo-V2.5-TTS 系列**限时免费**，但它的接口不是标准的 `/v1/audio/speech`，而是
**OpenAI 兼容的 `/v1/chat/completions` + `audio` 参数**（WAV/MP3/PCM16 base64 回包）。

本插件做「音频桥接层」：

1. **TTS Provider 桥接**：注册一个 `TTSProvider`（名字 `mimo`），把 Hermes 的
   `synthesize()` / `stream()` 契约翻译成 MiMo 的 chat-completions 调用。用户把
   `tts.provider` 设成 `mimo` 后，所有既有语音能力（`text_to_speech` 工具、回复自动语音、
   语音模式流式播放、网关 voice bubble）都改走小米免费接口。
2. **情感 / 风格控制**：「模型明确说下一句话想发语音时，通过描述词控制情感」。MiMo 的
   自然语言风格指令放在 `role: user` 的消息里，音频标签 `(风格)`/`[标签]` 放在
   `role: assistant` 的正文里。Hermes 的 `text_to_speech(instructions=...)` **不会**转发给
   Python 插件 provider，因此插件用 `tool_request` 中间件把它截获，见 §6。
3. **音色能力**：预置音色（冰糖/茉莉/苏打/白桦/Mia/Chloe/Milo/Dean）、文本设计音色
   （`mimo-v2.5-tts-voicedesign`）、音频样本复刻（`mimo-v2.5-tts-voiceclone`）。
4. **显式发语音工具** `mimo_speech`：让模型在「这一句我想发语音」时主动调用，直接指定
   `emotion` 描述、`voice`、`style_tags`、`voice_design`、`voice_sample`。

非目标：不重写 Hermes 的 TTS 调度、不做 STT、不代理其他供应商、不联网校验余额。

## 2. 交付目录结构

本插件自包含在 `mimo-tts/` 一个目录里（代码、清单、文档、契约、测试、脚本同目录）。
拷整个目录到 `~/.hermes/plugins/` 即可；Hermes 只读 `plugin.yaml` 与 `__init__.py`，
`tests/`、`scripts/`、`docs/` 不影响加载。

```
mimo-tts/
├── plugin.yaml
├── __init__.py                # register(ctx)
├── paths.py                   # 数据/缓存目录
├── config.py                  # 配置读取与默认值
├── client.py                  # MiMo HTTP 客户端（urllib，含流式 SSE）
├── prompt.py                  # 情感/风格/标签拼装
├── provider.py                # TTSProvider 实现
├── emotion.py                 # instructions 截获槽（thread-local + session 兜底）
├── voices.py                  # 预置音色与模型目录
├── tools.py / schemas.py      # mimo_speech 工具
├── commands.py                # /mimo 斜杠命令
├── plugin.py                  # 运行时装配 + 中间件 + hook
├── SPEC.md                    # 本文件（实现契约）
├── README.md / README.en.md   # 插件主文档
├── docs/
│   └── MIMO-TTS.md            # 安装、配置、情感控制、音色、排障
├── tests/
│   ├── mimo_harness.py        # importlib 加载器（包名 mimo_tts_pkg）
│   └── test_mimo_*.py         # 9 个测试模块
└── scripts/
    └── smoke_test.py          # 端到端：假 HTTP → 真 provider → 真工具 → 校验音频
```

插件目录名含连字符 → 内部模块**必须**用相对导入；测试用 importlib 以合法包名加载。

## 3. Hermes 接口约定（生产版 v0.22.2 实测）

- `plugin.yaml`：扁平布局 `~/.hermes/plugins/mimo-tts/plugin.yaml`；`plugins.enabled` 启用。
- `__init__.py` 导出 `register(ctx)`；`register()` 崩溃只会禁用本插件。
- **`ctx.register_tts_provider(provider)`**：`provider.name` 必须**不是**内置名
  （`edge/elevenlabs/openai/minimax/xai/mistral/gemini/neutts/kittentts/piper/deepinfra`），
  且不能与 `tts.providers.<name>: type: command` 同名——否则内置/命令 provider 优先。
  我们用 `mimo`。
- 分发链（`tools/tts_tool.py`）：`text_to_speech` → 文本清洗 `prepare_spoken_text` →
  按 `max_text_length` 分块 → `_text_to_speech_single` → 命令 provider？→ 插件 provider
  （`synthesize(text, path, format=..., voice=, model=, speed=)`）→ 内置。
  **注意：`instructions` 不会传给插件 provider**（只在 OpenAI 内置分支使用）。
- 插件 provider 的 `synthesize()` 抛异常 → Hermes 包成 `{success:false}` 错误信封。
- `voice_compatible = True` → Hermes 会把非 `.ogg` 输出用 ffmpeg 转成 Ogg/Opus，
  以 Telegram voice bubble 形式投递；`streams_pcm = True` + `stream_sample_rate = 24000`
  → 语音模式的流式播放走 `stream(text, format="pcm")`，**可被并发调用**（最多 3 句预取），
  必须线程安全。
- `check_tts_requirements()` 会调 `is_available()`；它必须**不联网、不抛异常**（每次列工具都跑）。
- 清单字段（`_KNOWN_MANIFEST_FIELDS`）：可用 `name/version/description/author/license/
  homepage/tags/provides_tools/provides_hooks/provides_middleware/config_schema/optional_env/
  requires_hermes/python_runtime`。**不要写 `manifest_version`**（v2 会让未知字段告警升级为
  WARNING），也不要写任何不认识的键。
- `hermes plugins validate <dir>` 会比对 **tools / hooks / middleware** 的「已注册 vs 已声明」：
  `provides_middleware` 必须与 `register_middleware()` 的 kind 完全一致。
- 中间件签名：`llm_request/tool_request` 返回 `{"request"/"args": {...}}`；
  `tool_request` 在审批/执行之前拿到 `tool_name`、`args`、`session_id`、`task_id`。
- 秘密读取：`from agent.secret_scope import get_secret`（公开接口），env 名 `MIMO_API_KEY`
  （小米文档）或 `XIAOMI_API_KEY`（Hermes 自家小米 provider 用这个）。不要读 `.env`。
- 数据目录：`plugins.plugin_storage.plugin_data_dir("mimo-tts")`，
  回退 `$HERMES_HOME/plugin-data/mimo-tts`；测试用 `HERMES_MIMO_TTS_DATA_DIR` 覆盖。
  **不写安装目录**（`hermes plugins update/remove` 会删）。

## 4. 配置契约（`config.py`）

配置位于 `~/.hermes/config.yaml` 的 `tts.mimo`（Hermes 的 TTS 分发读 `tts.<provider>.*`，
`tts.provider: mimo` 才能真正路由；同时支持 `plugins.entries.mimo-tts.settings` 作为插件私有配置）。

```python
DEFAULTS = {
  "enabled": True,
  "api_key": "",                    # 空 = 依次尝试 MIMO_API_KEY / XIAOMI_API_KEY
  "base_url": "https://api.xiaomimimo.com/v1",
  "model": "mimo-v2.5-tts",         # mimo-v2.5-tts | -voicedesign | -voiceclone
  "voice": "mimo_default",
  "format": "mp3",                  # mp3 | wav | pcm16
  "max_text_length": 800,           # 单次请求最大字符，Hermes 会据此分块
  "timeout": 120,                   # 秒
  "retries": 1,                     # 5xx / 网络错误重试次数
  "emotion": "",                    # 默认情感描述（user 消息）
  "style_tags": [],                 # 默认开头风格标签，如 ["温柔"]
  "voice_design": "",               # voicedesign 模型的音色描述
  "voice_sample": "",               # voiceclone 用的本地 mp3/wav 路径
  "optimize_text_preview": False,   # 仅 voicedesign
  "voice_compatible": True,         # 允许网关转 Opus voice bubble
  "streams_pcm": True,              # 语音模式流式
  "log_requests": False,            # DEBUG 日志里是否打印请求体摘要
}
```

- `class Config`：`Config(data)`；`.get("path", default)` 点路径；`.section` 属性；
  `.api_key()` 解析（config → env，两个变量名）；`.resolved_model()`、`.resolved_voice()`。
- `build_config(get_config=None, overrides=None, config=None) -> Config`：
  逐项读取 `tts.mimo`（若 `ctx.get_config` 可用再叠加 `plugins.entries.mimo-tts.settings`），
  深合并到 DEFAULTS；读取异常一律吞掉用默认值。
- `Config.save_to_hermes_config(**changes) -> bool`：供 `/mimo set` 用；**必须**通过
  `hermes_cli.config` 的读写 API（`load_config`/`save_config`），失败返回 False 并记日志；
  绝不手写 YAML。

## 5. MiMo 协议契约（`client.py`）

**请求**（非流式）：`POST {base_url}/chat/completions`
头：`Authorization: Bearer <key>`，`Content-Type: application/json`
体：
```json
{
  "model": "mimo-v2.5-tts",
  "messages": [
    {"role": "user",      "content": "<情感/风格描述，可空>"},
    {"role": "assistant", "content": "<待合成文本>"}
  ],
  "audio": {"format": "mp3", "voice": "冰糖"},
  "stream": false
}
```
- `assistant.content` 必须非空（`voicedesign` + `optimize_text_preview=true` 时可省）。
- `audio.voice`：`mimo-v2.5-tts` 用预置音色 id；`-voiceclone` 用
  `data:audio/mpeg;base64,<b64>` 或 `data:audio/wav;base64,<b64>`；
  `-voicedesign` **不支持**该字段（必须省略）。
- 响应：`choices[0].message.audio.data`（base64）→ 解码写盘。
- 流式：`"stream": true`，`audio.format="pcm16"`；每个 chunk
  `choices[0].delta.audio.data`（base64，int16 mono 24kHz）；空 `choices` 的 chunk 忽略。

客户端实现（**标准库 only**）：
```python
class MimoError(Exception): status_code: int|None; retryable: bool
class MimoClient:
    def __init__(self, config, *, transport=None)   # transport 便于测试注入
    def synthesize(self, text, *, emotion="", voice=None, model=None, fmt="mp3",
                   style_tags=None, voice_design=None, voice_sample=None,
                   optimize_text_preview=None) -> bytes
    def stream_pcm(self, text, **kwargs) -> Iterator[bytes]   # 裸 int16 LE 24kHz
    def list_voices(self) -> list[dict]
```
- `request()` 统一：`json.dumps` → `urllib.request.Request` → 读回 → `json.loads`；
  超时用 `timeout`；`retries` 只对网络错误/5xx/429 生效，指数退避 `0.5 * 2**n` 秒（测试用
  `sleep=lambda s: None` 注入）。
- 4xx 不重试；错误信息包含 HTTP status 与服务端 `error.message`（截断 500 字符）。
- 响应里没有 `audio.data` → 抛 `MimoError("response has no audio data")`。
- base64 解码容错：去掉空白；`validate=False` 时失败抛错。
- **不发真实网络请求**的测试路径：`transport` 可注入 `(url, headers, body_bytes, timeout) -> (status, bytes)`。

## 6. 情感 / 风格控制契约（`prompt.py` + `emotion.py`）

MiMo 两种控制方式，插件都要支持：

1. **自然语言控制**（`role: user`）：`emotion` 参数，或 `text_to_speech(instructions=...)`
   截获来的描述，或 `tts.mimo.emotion` 配置默认值。优先级：
   `emotion 参数` > `截获的 instructions` > `config.emotion`。
2. **标签控制**（`role: assistant` 正文）：`style_tags` 会规范成开头 `（标签1 标签2）`
   （全角括号，MiMo 文档推荐格式）；正文里已有的 `(...)`/`（...）`/`[...]` 标签**原样保留**，
   插件不解析、不改写、不删除。

`prompt.py`：
```python
STYLE_TAG_RE = re.compile(r"^\s*[（(\[]([^）)\]]{1,80})[）)\]]\s*")
def normalize_style_tags(tags) -> list[str]          # 去空、去重、保序、去括号/非法字符
def build_assistant_text(text, style_tags=None) -> str
def build_emotion(*candidates) -> str                # 首个非空 strip；截断 500 字符
def build_messages(text, *, emotion="", style_tags=None) -> list[dict]
def split_text(text, limit) -> list[str]             # 句末切分，超长硬切，不丢字符
```

- `build_assistant_text`：已有开头标签且 `style_tags` 为空 → 原样返回（用户自己写的标签优先）；
  两者都有 → 合并进同一对括号（`(A B)`），不叠加两对括号。
- `build_emotion` 只在非空时产出 `user` 消息；为空时**完全省略** user 消息（除 voicedesign）。
- `split_text` 保证 `"".join(chunks) == text`（除了空白归一化），单块不超 `limit`。

`emotion.py`（截获 Hermes 未转发的 `instructions`）：
```python
class EmotionSlot:
    def __init__(self, *, ttl: float = 600.0, clock=None, max_sessions: int = 64)
    def put(self, session_id: str, text: str, *, ttl: float | None = None) -> None  # None = 用实例默认
    def take(self, session_id: str | None = None) -> str      # 取走并清空（一次消费）
    def peek(self, session_id: str | None = None) -> str      # 不消费，过期返回 ""
    def clear(self, session_id: str | None = None) -> None
    def pending(self) -> dict                                 # {"thread": bool, "sessions": {sid: len}}
```
- 每条记录保存自己的 `lifetime`，`put(..., ttl=5)` 只影响该条；线程槽同样带 `expires_at`。
- 用 `threading.local()` 存「当前线程最近一次 instructions」+ 一个有界 dict 存
  `session_id -> (text, monotonic_ts, lifetime)`，`take` 优先线程槽，其次 session 槽（TTL 内）。
- 线程槽必须**只有**在 `tool_request` 中间件里写、在 `synthesize/stream` 里读，
  且读取后立即清空（一个 instructions 只影响紧邻的那一次合成）。
- **线程槽优先是刻意的**：`put(None, text)` 只写线程槽，因此另一个线程
  `take("some-session")` 取不到它（session 槽只在 put 时带 session_id 才写）。
- **全部方法 fail-open**：`take()` / `peek()` / `pending()` / `clear()` 在任何异常
  （包括注入的 clock 抛错）下都返回空值而不是向外抛——`/mimo status` 必须永远能渲染。
  唯一约定「单次消费」的是 `take`。

## 7. Provider 契约（`provider.py`）

```python
PROVIDER_NAME = "mimo"

class MimoTTSProvider(TTSProvider):      # from agent.tts_provider import TTSProvider
    name -> "mimo"
    display_name -> "Xiaomi MiMo TTS"
    streams_pcm -> bool (config)
    stream_sample_rate -> 24000
    voice_compatible -> bool (config)
    is_available() -> bool               # 有 key 且 enabled；不联网不抛
    list_voices() -> list[dict]          # 9 个预置音色
    list_models() -> list[dict]          # 3 个模型
    get_setup_schema() -> dict           # {name, badge, tag, env_vars:[{key,prompt,url}]}
    synthesize(text, output_path, *, voice=None, model=None, speed=None, format="mp3",
               **extra) -> str
    stream(text, *, voice=None, model=None, format="pcm", **extra) -> Iterator[bytes]
    warm() / release() -> None           # no-op
```
- `synthesize` 步骤：`split_text` 按 `max_text_length` 分块（保险，通常 Hermes 已分）→
  逐块 `client.synthesize` → 拼接 → 写盘 → 返回实际路径。
  - **已实现的分块策略（权威）**：`len(text) > max_text_length` 时按句子切成 N 段，
    **每段都以 `pcm16` 请求**，PCM 拼接后用 44 字节 WAV 头封装，并把输出路径改写成 `.wav`
    （即使调用方传 `.mp3`）——直接拼接 MP3 帧会产生大量播放器拒绝的文件，而插件不允许依赖
    ffmpeg。`synthesize()` 返回**实际写入的路径**（可能被改写），Hermes 用该路径投递，
    其容器嗅探看到的是真正的 WAV。
  - 正常路径（≤ `max_text_length`，99% 情况）：单次请求；`mp3`/`wav` 字节原样写盘，
    `pcm16` **必须**补 44 字节 WAV 头并把扩展名改成 `.wav`（`synthesize()` 只交付可播放容器，
    裸 PCM 只由 `stream()` 提供）。测试可用 limit=100、text=150 断言 2 次 chunk 请求；
    另需断言单块 `pcm16` 的产物以 `RIFF....WAVE` 开头、`data` 长度 == 原始 PCM 长度、
    文件大小 == 44 + PCM 长度。
  - `last_meta` 记录 `format`（落盘格式，`pcm16` 时为 `wav`）、`requested_format`（调用方请求值）、
    `pcm_bytes`（**载荷本身是 PCM 时**的裸长度：单块 `pcm16` 请求与多块拼接两条路径都填真实值，
    因此时长估算对两者都精确；`mp3`/`wav` 原样透传时为 0）、`bytes`（落盘字节数，含 WAV 头）。
- `synthesize` 必须：`os.makedirs(dirname)`；返回**实际写入的路径**（可能不同于入参）；
  空文本抛 `ValueError`；任何 `MimoError` 直接向上抛（Hermes 转错误信封）。
- `stream`：`yield from client.stream_pcm(...)`；线程安全（每次调用用 `client.clone()`，
  clone 共享注入的 transport 但不共享可变状态）；`format` 接受
  `("pcm", "pcm16", "s16le", "raw")` 与空串（空串按 `pcm` 处理），
  其他真实容器名（`mp3`/`wav`/`ogg`/…）抛 `ValueError`——流式接口只产出裸 PCM。
- 所有对 `agent.tts_provider` 的 import 必须放在**模块顶层且带 try/except 降级**：
  若导入失败（纯 Python 环境 / 测试），使用内置的最小 fallback 基类，插件仍可被鸭子类型注册；
  `register()` 只记 warning 并继续注册工具/命令/中间件（其余功能仍可用）。

## 8. 工具 / 命令 / 中间件契约

### 工具 `mimo_speech`
```python
schema = {
  "name": "mimo_speech",
  "description": "Send a spoken voice reply using Xiaomi MiMo TTS (free). Use when the "
                 "user asked for a voice/audio answer or when you decide to answer with "
                 "your voice. `emotion` is a natural-language style direction …",
  "parameters": {"type": "object", "properties": {
      "text": {"type": "string", "description": "The exact words to speak (Chinese/English)."},
      "emotion": {"type": "string", "description": "Natural-language delivery direction: "
                  "tone, mood, pace, character … e.g. '温柔但疲惫，语速偏慢'."},
      "style_tags": {"type": "array", "items": {"type": "string"},
                     "description": "Leading style tags such as 开心/温柔/粤语/唱歌."},
      "voice": {"type": "string", "description": "Preset voice id (冰糖/茉莉/苏打/白桦/Mia/Chloe/Milo/Dean/mimo_default)."},
      "model": {"type": "string", "description": "mimo-v2.5-tts (default) | -voicedesign | -voiceclone."},
      "voice_design": {"type": "string", "description": "Voice description for the voicedesign model."},
      "voice_sample": {"type": "string", "description": "Local mp3/wav path to clone for the voiceclone model."}
  }, "required": ["text"]}
}
```
handler 返回 JSON 字符串：
```json
{"success": true, "file_path": "...", "media_tag": "[[audio_as_voice]]\nMEDIA:...",
 "voice_compatible": true, "provider": "mimo", "model": "...", "voice": "...",
 "emotion": "...", "style_tags": [...], "format": "mp3",
 "chars": 27, "seconds": 1.8, "bytes": 9610, "elapsed_ms": 42}
```
- `seconds` 是**估算值**：PCM 载荷按 `pcm_bytes / 48000` 精确计算（来自 `last_meta["pcm_bytes"]`，
  与落盘时补的 WAV 头无关），其余格式按 `chars / 5.0` 估算（中文 ≈4.5 字/秒、英文 ≈14 字符/秒），
  保留 2 位小数，未知为 `0.0`。
- `model` 参数原样透传（schema 的 `enum` 是唯一校验；运行时不做二次枚举校验）。
- 输出目录：`<plugin data>/audio/`，文件名 `mimo_<UTC YYYYmmdd_HHMMSS_微秒>_<6位hex>.<ext>`
  （绝对路径；多块合成时扩展名为 `.wav`）。
- 失败返回 `{"success": false, "error": "...", "error_kind": ..., "status_code": ...}`，
  **绝不抛异常**（多余键是诊断信息，允许存在）。
- 工具注册带 `check_fn=plugin._tool_available`（`enabled` 且有 key 时才可用；无 key 时对模型隐藏）。

### 斜杠命令 `/mimo`
```
/mimo                     状态：key、model、voice、情感默认值、输出格式、可用音色
/mimo voices              预置音色表
/mimo models              三个模型与能力
/mimo emotion [文本]       查看/设置默认情感（`/mimo emotion off` 清空）
/mimo voice <id>           设置默认音色
/mimo set <key> <value>    写 tts.mimo.<key>（白名单键）
/mimo test [文本]          用当前配置合成一条语音，返回 MEDIA 路径
/mimo help
```
全部返回纯文本，永不抛异常。

### `tool_request` 中间件
```python
def on_tool_request(**kwargs) -> dict | None:
    if kwargs.get("tool_name") != "text_to_speech": return None
    args = kwargs.get("args") or {}
    instructions = args.get("instructions")
    if isinstance(instructions, str) and instructions.strip():
        slots.put(kwargs.get("session_id") or "", instructions.strip())
    return None            # 只观察，不改参数
```
- 只注册 `tool_request`，**不**注册 `tool_execution`（无必要）。
- `provides_middleware: [tool_request]`。

### Hook
- 无 hook 需要；`provides_hooks` 省略。

## 9. 报告/日志

- 每次合成写一行 `logger.info`：`model/voice/format/chars/emotion_len/style_tags/elapsed_ms/bytes`
  **不包含**待合成正文（隐私）。
- `log_requests: true` 时额外 DEBUG 打印请求体（正文截断 120 字符）。

## 10. 测试契约（`tests/mimo_harness.py` + `test_mimo_*.py`，纯 stdlib、无网络）

- `mimo_harness.load_plugin()`：importlib 以包名 `mimo_tts_pkg` 加载 `mimo-tts/__init__.py`。
- `FakeCtx`：记录 `register_tts_provider/register_tool/register_command/register_hook/
  register_middleware/get_config/get_secret`；`register_tts_provider` 校验类型。
- `FakeTransport`：按 URL/body 返回预设响应；记录调用次数与请求体，用于断言协议字段。
- 覆盖范围（至少）：
  - `prompt`：标签规范化（全角/半角/方括号/重复/空白）、`build_assistant_text` 合并与透传、
    `build_emotion` 优先级、`split_text` 无损且不超限。
  - `client`：请求体形状（model/messages/audio/stream）、`Bearer` 头、base64 解码、
    无 `audio.data` 报错、4xx 不重试、5xx 重试一次、超时错误包装、流式 SSE 解析
    （含空 choices chunk、跨行 data、`[DONE]`）、voiceclone 的 data URI、voicedesign 省略 voice。
  - `provider`：`is_available` 无 key/有 key、`synthesize` 写盘且内容等于解码字节、
    空文本抛错、多块 PCM 合并 + WAV 头合法（44 字节头 `RIFF`/`WAVE`/`fmt`/`data`）、
    **单块 `pcm16` 也必须补 WAV 头**（`data` 长度 == PCM 长度、文件 == 44 + PCM）、
    `stream` 产出裸 PCM 且线程安全（并发 8 线程各 10 次）、`list_voices/list_models/
    get_setup_schema` 形状、配置关闭时 `streams_pcm/voice_compatible` 生效。
  - `emotion`：put/take 一次消费、session 兜底、TTL 过期、per-call `ttl=`、线程槽优先、
    `peek`/`pending`/`clear` 在 clock 抛错时仍返回空值、并发多线程互不串。
  - `tools`：`mimo_speech` 返回 JSON（成功/失败/无 key）、`media_tag` 形状、
    `voice_sample`/`voice_design` 路由、garbage 参数不抛。
  - `commands`：`/mimo`、`voices`、`models`、`emotion`、`voice`、`set`、`test`、`help`、
    未知参数不抛；`set` 白名单拒绝未知键。
  - `middleware`：只对 `text_to_speech` 且含非空 instructions 动作；返回值恒为 None；
    与 provider 串联后确实影响 user 消息（端到端）。
  - `packaging`：`plugin.yaml` 的 `provides_tools == ["mimo_speech"]`、
    `provides_middleware == ["tool_request"]`、**不含** `manifest_version`、
    `provider.name == "mimo"` 非内置名、AST 审计仅 stdlib 导入。
- 运行：`python -m unittest discover -s tests -v`（工作目录仓库根）；不得访问 `~/.hermes`。

## 11. 部署验收（生产机 Hermes-Agent）

1. 上传 → `~/.hermes/plugins/mimo-tts/`；`hermes plugins enable mimo-tts`。
2. `hermes plugins validate mimo-tts` 必须 **Validation passed**（含 declared middleware）。
3. `~/.hermes/config.yaml`：`tts: {provider: mimo, mimo: {...}}`（key 用 `MIMO_API_KEY`）。
4. 无 key 时：`text_to_speech` 返回明确的 key 缺失错误，插件不崩。
5. 有 key 时：`hermes chat --query "用 mimo_speech 说一句：你好，我是小米"` → 返回 MEDIA 路径，
   文件可解码（`ffprobe`/`file` 校验 mp3）。
6. 情感验证：同一句话 + 不同 `emotion` 产出不同时长/波形（至少文件不同）。
