"""``/mimo`` slash command.

Text-only output (the handler's return value goes straight into the chat), never
raises, and every mutating subcommand goes through ``plugin.save_settings`` so the
plugin never hand-edits ``config.yaml``.
"""

from __future__ import annotations

import json
import logging

from . import paths, voices
from .config import SETTABLE_KEYS

logger = logging.getLogger(__name__)

COMMAND_NAME = "mimo"

HELP_TEXT = """\
/mimo — 小米 MiMo 语音合成（免费）

用法：
  /mimo                     查看当前状态（key、模型、音色、情感、输出目录）
  /mimo voices              预置音色列表
  /mimo models              三个模型与能力
  /mimo emotion [文本|off]  查看 / 设置 / 清空默认情感描述
  /mimo voice <id>          设置默认音色（如 冰糖、Mia）
  /mimo set <键> <值>       写入 tts.mimo.<键>（白名单键见下）
  /mimo keys                可 set 的键
  /mimo test [文本]         用当前配置合成一条语音，返回 MEDIA 路径
  /mimo help                本帮助

情感控制三种方式：
  1) text_to_speech 的 instructions 参数（插件用 tool_request 中间件截获）
  2) mimo_speech 工具的 emotion / style_tags 参数
  3) tts.mimo.emotion 默认值

文档：docs/MIMO-TTS.md"""


def _status_lines(plugin) -> list[str]:
    config = plugin.config
    key = config.api_key()
    provider = plugin.configured_provider()
    lines = [
        "🎙️ mimo-tts 状态",
        "─" * 40,
        f"启用：{'是' if config.enabled else '否'}；API Key：{'已配置' if key else '未配置'}"
        "（MIMO_API_KEY / XIAOMI_API_KEY）",
        f"模型：{config.model}；音色：{config.voice}；格式：{config.format}",
        f"默认情感：{config.emotion or '（未设置）'}",
        f"默认风格标签：{'、'.join(config.style_tags) or '（无）'}",
        f"单次上限：{config.max_text_length} 字；超时 {config.timeout}s；重试 {config.retries}",
        f"语音气泡：{'开' if config.voice_compatible else '关'}；流式 PCM："
        f"{'开' if config.streams_pcm else '关'}（24kHz int16 mono）",
        f"Base URL：{config.base_url}",
        f"tts.provider：{provider or '（未设置）'}"
        + ("" if provider == "mimo" else "  ⚠️ 需要设为 mimo，text_to_speech 才会走本插件"),
        f"音频目录：{paths.audio_dir()}",
    ]
    try:
        meta = getattr(plugin.provider, "last_meta", {}) or {}
    except Exception:  # noqa: BLE001
        meta = {}
    if meta:
        lines.append(
            f"最近一次：{meta.get('model')} · {meta.get('voice') or '-'} · "
            f"{meta.get('chars')} 字 · {meta.get('bytes')} 字节 · {meta.get('elapsed_ms')} ms"
        )
    pending = plugin.slot.pending()
    if pending.get("thread") or pending.get("sessions"):
        lines.append(f"待消费的情感指令：{json.dumps(pending, ensure_ascii=False)}")
    lines.append("输入 /mimo help 查看全部命令。")
    return lines


def _voices_text(plugin) -> str:
    config = plugin.config
    lines = ["🗣️ 预置音色（mimo-v2.5-tts）", "─" * 46]
    for entry in voices.VOICES:
        marker = "←" if str(entry["id"]).casefold() == str(config.voice).casefold() else " "
        lang = entry.get("language") or "auto"
        gender = {"female": "女", "male": "男"}.get(entry.get("gender") or "", "-")
        lines.append(f"  {marker} {entry['id']:<12} {lang:<5} {gender:<2} {entry.get('note') or ''}".rstrip())
    lines.append("─" * 46)
    lines.append("切换：/mimo voice <id>  或  tts.mimo.voice: <id>")
    return "\n".join(lines)


def _models_text(plugin) -> str:
    config = plugin.config
    lines = ["🧠 MiMo 语音模型", "─" * 46]
    for model in voices.MODELS:
        marker = "←" if model["id"] == config.model else " "
        caps = "、".join(model.get("capabilities") or [])
        lines.append(f"  {marker} {model['id']:<28} {caps}")
    lines.append("─" * 46)
    lines.append("voicedesign 不支持 voice 字段；voiceclone 需要 voice_sample 指向本地 mp3/wav。")
    return "\n".join(lines)


def _keys_text() -> str:
    lines = ["/mimo set 可写的键：", "  " + "、".join(sorted(SETTABLE_KEYS))]
    lines.append("示例：/mimo set voice 冰糖    /mimo set emotion 温柔但疲惫")
    return "\n".join(lines)


def _coerce(key: str, raw: str):
    if key in ("enabled", "voice_compatible", "streams_pcm", "log_requests",
               "optimize_text_preview"):
        lowered = str(raw).strip().lower()
        if lowered in ("1", "true", "yes", "on", "y", "开"):
            return True
        if lowered in ("0", "false", "no", "off", "n", "关"):
            return False
        raise ValueError(f"{key} 需要布尔值（true/false）")
    if key in ("max_text_length", "timeout", "retries"):
        return int(raw)
    if key == "style_tags":
        return [part.strip() for part in str(raw).replace("，", ",").split(",") if part.strip()]
    return str(raw)


def handle(plugin, raw_args: str) -> str:
    """Slash-command entry point; always returns text."""

    text = str(raw_args or "").strip()
    try:
        if not text or text.lower() in ("status", "状态"):
            return "\n".join(_status_lines(plugin))
        parts = text.split(None, 2)
        head = parts[0].lower()
        rest = parts[1:]

        if head in ("help", "-h", "--help", "?"):
            return HELP_TEXT
        if head in ("voices", "voice-list", "音色"):
            return _voices_text(plugin)
        if head in ("models", "model-list", "模型"):
            return _models_text(plugin)
        if head in ("keys", "键"):
            return _keys_text()
        if head in ("emotion", "情感"):
            value = text[len(parts[0]):].strip()
            if not value:
                config_emotion = plugin.config.emotion
                return (f"当前默认情感：{config_emotion or '（未设置）'}\n"
                        "设置：/mimo emotion 温柔但疲惫，语速偏慢\n清空：/mimo emotion off")
            if value.lower() in ("off", "clear", "none", "清空", "无"):
                ok = plugin.save_settings(emotion="")
                return "✓ 已清空默认情感。" if ok else "✗ 写入 config.yaml 失败，详见日志。"
            ok = plugin.save_settings(emotion=value)
            plugin.config = plugin.config.with_values(emotion=value)
            return (f"✓ 默认情感已设为：{value}" if ok
                    else "✗ 写入 config.yaml 失败；本次会话内仍会使用该值。")
        if head in ("voice", "音色设置"):
            if not rest:
                return "用法：/mimo voice <id>（/mimo voices 查看可选值）"
            candidate = rest[0].strip()
            if not voices.is_known_voice(candidate) and not candidate.startswith("mimo_"):
                return (f"未知音色：{candidate}\n可选：{'、'.join(voices.VOICE_IDS)}")
            ok = plugin.save_settings(voice=candidate)
            plugin.config = plugin.config.with_values(voice=candidate)
            return f"✓ 默认音色已设为 {candidate}" if ok else "✗ 写入 config.yaml 失败，详见日志。"
        if head in ("set", "设置"):
            if len(parts) < 3:
                return "用法：/mimo set <键> <值>\n" + _keys_text()
            key = parts[1].strip()
            value = text.split(None, 2)[2].strip()
            if key not in SETTABLE_KEYS:
                return f"未知键：{key}\n" + _keys_text()
            try:
                coerced = _coerce(key, value)
            except (TypeError, ValueError) as exc:
                return f"✗ 值不合法：{exc}"
            ok = plugin.save_settings(**{key: coerced})
            plugin.config = plugin.config.with_values(**{key: coerced})
            return (f"✓ tts.mimo.{key} = {coerced!r}" if ok
                    else f"✗ 写入 config.yaml 失败；本次会话内 tts.mimo.{key} = {coerced!r}")
        if head in ("test", "试听"):
            body = text[len(parts[0]):].strip() or "你好，我是小米 MiMo 语音合成，这是一条测试语音。"
            payload = json.loads(plugin.speak(body))
            if not payload.get("success"):
                return f"✗ 合成失败：{payload.get('error')}"
            return (f"✓ 合成成功：{payload.get('file_path')}\n"
                    f"{payload.get('media_tag')}")
        return f"未知参数：{text}\n\n{HELP_TEXT}"
    except Exception:  # noqa: BLE001 - a command must never break the session
        logger.warning("/mimo command failed for %r", text, exc_info=True)
        return "执行 /mimo 失败，详情见 ~/.hermes/logs/agent.log"
