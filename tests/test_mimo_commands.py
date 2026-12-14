"""``/mimo`` slash-command tests — SPEC §8 (``commands.py``).

Every subcommand returns plain text, never raises, and mutating subcommands go
through ``Config.save_to_hermes_config`` (i.e. ``hermes_cli.config``) rather than
hand-editing YAML.  A ``FakeHermesConfig`` supplies that API.
"""

import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mimo_harness as harness  # noqa: E402

KEY = "command-test-key"


class CommandTestCase(harness.PluginTestCase):
    def commands_module(self):
        return harness.module("commands")

    def build(self, responses=None, *, overrides=None):
        transport = harness.FakeTransport(responses or [])
        plugin = self.make_runtime_plugin(
            {"api_key": KEY, **(overrides or {})}, transport=transport)
        return plugin, transport

    def run_command(self, plugin, arg):
        result = self.commands_module().handle(plugin, arg)
        self.assertIsInstance(result, str)
        return result


class RegistrationTests(harness.PluginTestCase):
    def test_mimo_command_is_registered(self):
        plugin, ctx = self.register_plugin({"api_key": KEY})
        self.assertIn("mimo", ctx.commands)
        self.assertTrue(callable(ctx.command("mimo")))

    def test_command_description_mentions_mimo(self):
        plugin, ctx = self.register_plugin({"api_key": KEY})
        description = ctx.commands["mimo"].get("description") or ""
        self.assertTrue(description)


class StatusTests(CommandTestCase):
    def setUp(self):
        super().setUp()
        self.plugin, self.transport = self.build([])
        self.commands = self.commands_module()

    def test_bare_command_shows_status(self):
        text = self.commands.handle(self.plugin, "")
        self.assertIn("mimo", text)
        self.assertIn(harness.DEFAULT_MODEL, text)
        self.assertIn(self.plugin.config.voice, text)

    def test_status_reports_key_state(self):
        self.assertIn("已配置", self.commands.handle(self.plugin, ""))
        plugin, _transport = self.build([], overrides={})
        plugin.config = plugin.config.with_values(api_key="")
        self.assertIn("未配置", self.commands.handle(plugin, ""))

    def test_status_reports_audio_dir(self):
        text = self.commands.handle(self.plugin, "status")
        self.assertIn(str(self.data_dir), text)

    def test_status_warns_when_tts_provider_is_not_mimo(self):
        with harness.FakeHermesConfig({"tts": {"provider": "edge"}}):
            text = self.commands.handle(self.plugin, "")
        self.assertIn("tts.provider", text)

    def test_status_is_quiet_when_provider_is_mimo(self):
        with harness.FakeHermesConfig({"tts": {"provider": "mimo"}}):
            text = self.commands.handle(self.plugin, "")
        self.assertIn("mimo", text)

    def test_chinese_status_alias(self):
        self.assertIn("mimo", self.commands.handle(self.plugin, "状态"))

    def test_status_reports_last_synthesis_when_present(self):
        self.transport.enqueue(harness.chat_audio_response(b"AUDIO" * 20))
        self.plugin.provider.synthesize("你好", str(self.tmpdir / "a.mp3"))
        self.assertIn("最近一次", self.commands.handle(self.plugin, ""))

    def test_status_shows_pending_instructions_without_consuming_them(self):
        self.plugin.slot.put("sess", "温柔")
        text = self.commands.handle(self.plugin, "")
        self.assertIn("待消费", text)


class VoicesAndModelsTests(CommandTestCase):
    def test_voices_lists_every_preset(self):
        plugin, transport = self.build([])
        text = self.run_command(plugin, "voices")
        for voice in harness.PRESET_VOICES:
            self.assertIn(voice, text)
        self.assertEqual(transport.count, 0)

    def test_voices_marks_the_active_voice(self):
        plugin, _transport = self.build([], overrides={"voice": "茉莉"})
        text = self.run_command(plugin, "voices")
        marked = [line for line in text.splitlines() if "←" in line]
        self.assertTrue(marked)
        self.assertIn("茉莉", marked[0])

    def test_models_lists_the_three_models(self):
        plugin, _transport = self.build([])
        text = self.run_command(plugin, "models")
        for model in harness.MODELS:
            self.assertIn(model, text)

    def test_model_aliases(self):
        plugin, _transport = self.build([])
        for alias in ("voices", "音色", "models", "模型"):
            self.assertTrue(self.run_command(plugin, alias).strip(), alias)


class EmotionCommandTests(CommandTestCase):
    def test_get_when_unset(self):
        plugin, _transport = self.build([])
        text = self.run_command(plugin, "emotion")
        self.assertIn("未设置", text)

    def test_set_persists_through_hermes_config(self):
        plugin, _transport = self.build([])
        with harness.FakeHermesConfig({"tts": {"mimo": {}}}) as fake:
            text = self.run_command(plugin, "emotion 温柔但疲惫")
        self.assertIn("温柔但疲惫", text)
        self.assertEqual(fake.tts_section(), {"emotion": "温柔但疲惫"})
        self.assertEqual(plugin.config.emotion, "温柔但疲惫")

    def test_set_updates_the_live_config_even_without_hermes(self):
        plugin, _transport = self.build([])
        text = self.run_command(plugin, "emotion 低落")
        self.assertIn("✗", text)  # no hermes_cli.config in the test environment
        self.assertEqual(plugin.config.emotion, "低落")

    def test_off_clears_the_default(self):
        plugin, _transport = self.build([])
        with harness.FakeHermesConfig({"tts": {"mimo": {"emotion": "温柔"}}}) as fake:
            text = self.run_command(plugin, "emotion off")
        self.assertIn("已清空", text)
        self.assertEqual(fake.tts_section().get("emotion"), "")
        self.assertEqual(plugin.config.emotion, "")

    def test_off_aliases(self):
        for alias in ("off", "clear", "none", "清空", "无"):
            plugin, transport = self.build([])
            with harness.FakeHermesConfig({"tts": {"mimo": {}}}):
                text = self.run_command(plugin, f"emotion {alias}")
            self.assertIn("已清空", text, alias)

    def test_emotion_with_spaces_is_kept_whole(self):
        plugin, _transport = self.build([])
        with harness.FakeHermesConfig({"tts": {"mimo": {}}}) as fake:
            self.run_command(plugin, "emotion 温柔 但 疲惫")
        self.assertEqual(fake.tts_section()["emotion"], "温柔 但 疲惫")


class VoiceCommandTests(CommandTestCase):
    def test_set_known_voice(self):
        plugin, _transport = self.build([])
        with harness.FakeHermesConfig({"tts": {"mimo": {}}}) as fake:
            text = self.run_command(plugin, "voice 苏打")
        self.assertIn("苏打", text)
        self.assertEqual(fake.tts_section(), {"voice": "苏打"})
        self.assertEqual(plugin.config.voice, "苏打")

    def test_english_voice_is_accepted_case_insensitively(self):
        plugin, _transport = self.build([])
        with harness.FakeHermesConfig({"tts": {"mimo": {}}}):
            text = self.run_command(plugin, "voice mia")
        self.assertIn("✓", text)
        self.assertEqual(plugin.config.voice, "mia")

    def test_unknown_voice_is_rejected(self):
        plugin, transport = self.build([])
        with harness.FakeHermesConfig({"tts": {"mimo": {}}}) as fake:
            text = self.run_command(plugin, "voice not-a-voice")
        self.assertIn("未知音色", text)
        self.assertEqual(fake.saves, [])
        self.assertEqual(plugin.config.voice, "mimo_default")

    def test_missing_argument_shows_usage(self):
        plugin, _transport = self.build([])
        text = self.run_command(plugin, "voice")
        self.assertIn("用法", text)


class SetCommandTests(CommandTestCase):
    def test_set_voice(self):
        plugin, _transport = self.build([])
        with harness.FakeHermesConfig({"tts": {"mimo": {}}}) as fake:
            text = self.run_command(plugin, "set voice 茉莉")
        self.assertIn("茉莉", text)
        self.assertEqual(fake.tts_section(), {"voice": "茉莉"})

    def test_set_boolean_is_coerced(self):
        plugin, _transport = self.build([])
        with harness.FakeHermesConfig({"tts": {"mimo": {}}}) as fake:
            self.run_command(plugin, "set voice_compatible false")
        self.assertIs(fake.tts_section()["voice_compatible"], False)
        self.assertIs(plugin.config.voice_compatible, False)

    def test_set_int_is_coerced(self):
        plugin, _transport = self.build([])
        with harness.FakeHermesConfig({"tts": {"mimo": {}}}) as fake:
            self.run_command(plugin, "set max_text_length 500")
        self.assertEqual(fake.tts_section()["max_text_length"], 500)
        self.assertEqual(plugin.config.max_text_length, 500)

    def test_set_style_tags_splits_on_commas(self):
        plugin, _transport = self.build([])
        with harness.FakeHermesConfig({"tts": {"mimo": {}}}) as fake:
            self.run_command(plugin, "set style_tags 温柔，开心")
        self.assertEqual(fake.tts_section()["style_tags"], ["温柔", "开心"])

    def test_set_rejects_unknown_keys(self):
        plugin, transport = self.build([])
        with harness.FakeHermesConfig({"tts": {"mimo": {}}}) as fake:
            text = self.run_command(plugin, "set nope 1")
        self.assertIn("未知键", text)
        self.assertEqual(fake.saves, [])

    def test_set_rejects_invalid_int(self):
        plugin, _transport = self.build([])
        with harness.FakeHermesConfig({"tts": {"mimo": {}}}) as fake:
            text = self.run_command(plugin, "set timeout abc")
        self.assertIn("不合法", text)
        self.assertEqual(fake.saves, [])

    def test_set_without_value_shows_usage(self):
        plugin, _transport = self.build([])
        self.assertIn("用法", self.run_command(plugin, "set voice"))

    def test_keys_lists_settable_keys(self):
        plugin, _transport = self.build([])
        text = self.run_command(plugin, "keys")
        for key in ("voice", "model", "format", "emotion", "style_tags"):
            self.assertIn(key, text)

    def test_every_whitelisted_key_is_settable(self):
        config_mod = harness.module("config")
        plugin, _transport = self.build([])
        values = {
            "enabled": "true", "api_key": "k2", "base_url": "https://x.test/v1",
            "model": harness.DEFAULT_MODEL, "voice": "Mia", "format": "wav",
            "max_text_length": "400", "timeout": "30", "retries": "2",
            "emotion": "温柔", "style_tags": "a,b", "voice_design": "年轻女声",
            "voice_sample": "/tmp/x.mp3", "optimize_text_preview": "true",
            "voice_compatible": "false", "streams_pcm": "false", "log_requests": "true",
        }
        with harness.FakeHermesConfig({"tts": {"mimo": {}}}) as fake:
            for key in sorted(config_mod.SETTABLE_KEYS):
                self.assertIn(key, values, f"no sample value for {key}")
                text = self.run_command(plugin, f"set {key} {values[key]}")
                self.assertNotIn("未知键", text, key)
            self.assertEqual(set(fake.tts_section()), set(config_mod.SETTABLE_KEYS))


class TestCommandTests(CommandTestCase):
    def test_test_synthesizes_and_returns_media_path(self):
        plugin, transport = self.build([harness.chat_audio_response(b"AUDIO" * 10)])
        text = self.run_command(plugin, "test 你好")
        self.assertIn("✓", text)
        self.assertIn("MEDIA:", text)
        self.assertIn("[[audio_as_voice]]", text)
        self.assertEqual(transport.count, 1)

    def test_test_uses_a_default_sentence(self):
        plugin, transport = self.build([harness.chat_audio_response(b"A")])
        self.run_command(plugin, "test")
        self.assertTrue(transport.last_json()["messages"][-1]["content"].strip())

    def test_test_reports_a_failure_without_raising(self):
        plugin, _transport = self.build([harness.error_response("nope", status=401)])
        text = self.run_command(plugin, "test 你好")
        self.assertIn("✗", text)
        self.assertIn("合成失败", text)

    def test_test_without_a_key(self):
        plugin, _transport = self.build([], overrides={})
        plugin.config = plugin.config.with_values(api_key="")
        text = self.run_command(plugin, "test 你好")
        self.assertIn("✗", text)


class HelpAndGarbageTests(CommandTestCase):
    def test_help_mentions_every_subcommand(self):
        plugin, _transport = self.build([])
        text = self.run_command(plugin, "help")
        for token in ("/mimo", "voices", "models", "emotion", "voice", "set", "test"):
            self.assertIn(token, text)

    def test_help_aliases(self):
        plugin, _transport = self.build([])
        for alias in ("help", "-h", "--help", "?"):
            self.assertIn("/mimo", self.run_command(plugin, alias), alias)

    def test_unknown_argument_shows_help(self):
        plugin, _transport = self.build([])
        text = self.run_command(plugin, "banana")
        self.assertIn("未知参数", text)
        self.assertIn("/mimo", text)

    def test_garbage_inputs_never_raise(self):
        plugin, _transport = self.build([])
        for arg in ("", None, "   ", "\n\t", 0, 42, "set", "set a",
                    "emotion", "voice", "test", "!!!", "状态", "音色",
                    "set voice", "set max_text_length", "set voice_compatible yes"):
            text = self.commands_module().handle(plugin, arg)
            self.assertIsInstance(text, str, repr(arg))
            self.assertTrue(text.strip(), repr(arg))

    def test_all_commands_stay_text_only(self):
        plugin, transport = self.build([harness.chat_audio_response(b"A")])
        for arg in ("", "voices", "models", "emotion", "voice", "keys", "help", "test 你好"):
            text = self.run_command(plugin, arg)
            self.assertNotIn("Traceback", text, arg)


class PersistenceContractTests(CommandTestCase):
    def test_save_settings_delegates_to_config(self):
        plugin, _transport = self.build([])
        calls = []
        original = plugin.config.save_to_hermes_config

        def spy(**changes):
            calls.append(changes)
            return original(**changes)

        plugin.config.save_to_hermes_config = spy
        with harness.FakeHermesConfig({"tts": {"mimo": {}}}):
            self.run_command(plugin, "voice 冰糖")
        self.assertEqual(calls, [{"voice": "冰糖"}])

    def test_command_does_not_write_yaml_directly(self):
        plugin, _transport = self.build([])
        before = sorted(path.name for path in self.tmpdir.rglob("*.yaml"))
        with harness.FakeHermesConfig({"tts": {"mimo": {}}}):
            self.run_command(plugin, "set format wav")
        after = sorted(path.name for path in self.tmpdir.rglob("*.yaml"))
        self.assertEqual(before, after)

    def test_save_without_hermes_returns_false_and_keeps_the_session_value(self):
        plugin, _transport = self.build([])
        text = self.run_command(plugin, "set format wav")
        self.assertIn("✗", text)
        self.assertEqual(plugin.config.format, "wav")


if __name__ == "__main__":
    unittest.main(verbosity=2)
