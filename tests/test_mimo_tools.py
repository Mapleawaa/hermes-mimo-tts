"""``mimo_speech`` tool tests — SPEC §8 (``tools.py`` / ``schemas.py``).

The tool handler must always answer with a JSON string, never raise, and produce
the ``[[audio_as_voice]]\nMEDIA:<path>`` envelope Hermes uses to deliver a voice
message.
"""

import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mimo_harness as harness  # noqa: E402

KEY = "tool-test-key"

ENVELOPE_KEYS = {
    "success", "file_path", "media_tag", "voice_compatible", "provider", "model",
    "voice", "emotion", "style_tags", "format", "chars", "seconds", "bytes",
}


class ToolTestCase(harness.PluginTestCase):
    def tools_module(self):
        return harness.module("tools")

    def build(self, responses=None, *, overrides=None, handler=None):
        transport = harness.FakeTransport(responses, handler=handler)
        plugin = self.make_runtime_plugin(
            {"api_key": KEY, **(overrides or {})}, transport=transport)
        return plugin, transport

    def call(self, plugin, args):
        payload = self.tools_module().mimo_speech(plugin, args)
        self.assertIsInstance(payload, str)
        return json.loads(payload)


class SchemaTests(harness.PluginTestCase):
    def setUp(self):
        super().setUp()
        self.schema = harness.module("schemas").MIMO_SPEECH

    def test_schema_identity(self):
        self.assertEqual(self.schema["name"], "mimo_speech")
        self.assertIsInstance(self.schema["description"], str)
        self.assertIn("voice", self.schema["description"].lower())

    def test_parameters_shape(self):
        parameters = self.schema["parameters"]
        self.assertEqual(parameters["type"], "object")
        self.assertEqual(parameters["required"], ["text"])
        properties = parameters["properties"]
        for key in ("text", "emotion", "style_tags", "voice", "model",
                    "voice_design", "voice_sample"):
            self.assertIn(key, properties, key)

    def test_all_properties_are_documented(self):
        for name, spec in self.schema["parameters"]["properties"].items():
            self.assertIn("description", spec, name)
            self.assertTrue(spec["description"].strip(), name)

    def test_style_tags_is_an_array_of_strings(self):
        spec = self.schema["parameters"]["properties"]["style_tags"]
        self.assertEqual(spec["type"], "array")
        self.assertEqual(spec["items"]["type"], "string")

    def test_model_enum_lists_the_three_models(self):
        enum = self.schema["parameters"]["properties"]["model"].get("enum")
        self.assertIsNotNone(enum)
        self.assertEqual(list(enum), list(harness.MODELS))


class SuccessEnvelopeTests(ToolTestCase):
    def test_success_envelope_has_every_documented_key(self):
        plugin, transport = self.build([harness.chat_audio_response(b"AUDIO" * 10)])
        payload = self.call(plugin, {"text": "你好"})
        self.assertIs(payload["success"], True)
        self.assertTrue(ENVELOPE_KEYS.issubset(payload.keys()),
                        sorted(ENVELOPE_KEYS - set(payload)))
        self.assertEqual(payload["provider"], "mimo")

    def test_file_path_is_absolute_inside_the_plugin_data_dir(self):
        plugin, transport = self.build([harness.chat_audio_response(b"AUDIO")])
        payload = self.call(plugin, {"text": "你好"})
        path = Path(payload["file_path"])
        self.assertTrue(path.is_absolute())
        self.assertTrue(path.is_file())
        self.assertEqual(path.read_bytes(), b"AUDIO")
        self.assertTrue(str(path).startswith(str(self.data_dir)), str(path))

    def test_media_tag_shape(self):
        plugin, transport = self.build([harness.chat_audio_response(b"AUDIO")])
        payload = self.call(plugin, {"text": "你好"})
        lines = payload["media_tag"].splitlines()
        self.assertEqual(lines[0], "[[audio_as_voice]]")
        self.assertEqual(lines[1], f"MEDIA:{payload['file_path']}")
        self.assertIs(payload["voice_compatible"], True)

    def test_media_tag_without_voice_bubble_when_disabled(self):
        transport = harness.FakeTransport([harness.chat_audio_response(b"AUDIO")])
        plugin = harness.make_runtime_plugin(
            self.make_config({"api_key": KEY, "voice_compatible": False}),
            transport=transport,
        )
        payload = self.call(plugin, {"text": "你好"})
        self.assertIs(payload["voice_compatible"], False)
        self.assertEqual(payload["media_tag"], f"MEDIA:{payload['file_path']}")

    def test_echoes_emotion_tags_and_voice(self):
        plugin, transport = self.build([harness.chat_audio_response(b"A")])
        payload = self.call(plugin, {"text": "你好", "emotion": "开心到飞起",
                                     "style_tags": ["温柔"], "voice": "冰糖"})
        self.assertEqual(payload["emotion"], "开心到飞起")
        self.assertEqual(payload["style_tags"], ["温柔"])
        self.assertEqual(payload["voice"], "冰糖")
        body = transport.last_json()
        self.assertEqual(body["messages"][0], {"role": "user", "content": "开心到飞起"})
        self.assertEqual(body["messages"][-1]["content"], "（温柔）你好")
        self.assertEqual(body["audio"]["voice"], "冰糖")

    def test_seconds_and_bytes_are_numeric(self):
        plugin, transport = self.build([harness.chat_audio_response(b"A" * 4800)])
        payload = self.call(plugin, {"text": "你好世界"})
        self.assertIsInstance(payload["seconds"], float)
        self.assertGreaterEqual(payload["seconds"], 0.0)
        self.assertEqual(payload["bytes"], 4800)
        self.assertEqual(payload["chars"], 4)

    def test_seconds_is_exact_for_a_pcm_payload(self):
        pcm = harness.pcm_bytes(12000)  # 12000 samples @24kHz = 0.5 s
        plugin, transport = self.build(
            [harness.chat_audio_response(pcm)], overrides={"format": "pcm16"})
        payload = self.call(plugin, {"text": "你好"})
        self.assertEqual(payload["seconds"], 0.5)

    def test_pcm16_output_is_a_wav_container(self):
        # SPEC §7/§8: the tool never hands out bare PCM; the envelope reports
        # ``format: wav`` and ``bytes`` is the on-disk size (PCM + 44-byte header),
        # while ``seconds`` is derived from the raw PCM length.
        pcm = harness.pcm_bytes(12000)
        plugin, transport = self.build(
            [harness.chat_audio_response(pcm)], overrides={"format": "pcm16"})
        payload = self.call(plugin, {"text": "你好"})
        self.assertTrue(payload["file_path"].endswith(".wav"), payload["file_path"])
        self.assertEqual(payload["format"], "wav")
        self.assertEqual(payload["bytes"], 44 + len(pcm))
        self.assertEqual(payload["seconds"], 0.5)
        self.assertEqual(Path(payload["file_path"]).stat().st_size, 44 + len(pcm))
        info = harness.parse_wav(Path(payload["file_path"]).read_bytes())
        self.assertEqual(info["pcm"], pcm)
        self.assertEqual(info["data_size"], len(pcm))
        self.assertTrue(payload["media_tag"].endswith(payload["file_path"]))

    def test_seconds_falls_back_to_chars_for_mp3(self):
        plugin, transport = self.build([harness.chat_audio_response(b"M" * 5000)])
        payload = self.call(plugin, {"text": "一二三四五六七八九十"})  # 10 chars
        self.assertEqual(payload["seconds"], 2.0)  # chars / 5.0
        self.assertEqual(payload["bytes"], 5000)

    def test_default_output_name_is_unique_per_call(self):
        plugin, transport = self.build(
            [harness.chat_audio_response(b"odd")], handler=lambda *args: (
                200, json.dumps(harness.chat_audio_response(b"odd")).encode()))
        names = {self.call(plugin, {"text": "hi"})["file_path"] for _ in range(3)}
        self.assertEqual(len(names), 3)

    def test_explicit_output_path_is_honoured(self):
        plugin, transport = self.build(
            [harness.chat_audio_response(b"A"), harness.chat_audio_response(b"B")])
        target = self.tmpdir / "custom" / "out.mp3"
        payload = self.call(plugin, {"text": "hi", "output_path": str(target)})
        self.assertEqual(payload["file_path"], str(target))
        self.assertTrue(target.is_file())

    def test_format_follows_config(self):
        plugin, transport = self.build(
            [harness.chat_audio_response(b"X" * 44)], overrides={"format": "wav"})
        payload = self.call(plugin, {"text": "hi"})
        self.assertEqual(transport.last_json()["audio"]["format"], "wav")
        self.assertTrue(payload["file_path"].endswith(".wav"))


class RoutingTests(ToolTestCase):
    def test_voicedesign_routes_the_description(self):
        plugin, transport = self.build([harness.chat_audio_response(b"A")])
        payload = self.call(plugin, {"text": "hi",
                                     "model": harness.VOICEDESIGN_MODEL,
                                     "voice_design": "二十多岁的年轻女性"})
        self.assertIs(payload["success"], True)
        self.assertEqual(payload["model"], harness.VOICEDESIGN_MODEL)
        body = transport.last_json()
        self.assertNotIn("voice", body["audio"])
        self.assertEqual(body["messages"][0]["content"], "二十多岁的年轻女性")

    def test_voiceclone_routes_the_sample(self):
        sample = self.tmpdir / "sample.mp3"
        sample.write_bytes(b"SAMPLESAMPLESAMPLE")
        plugin, transport = self.build([harness.chat_audio_response(b"A")])
        payload = self.call(plugin, {"text": "hi",
                                     "model": harness.VOICECLONE_MODEL,
                                     "voice_sample": str(sample)})
        self.assertIs(payload["success"], True)
        voice = transport.last_json()["audio"]["voice"]
        self.assertTrue(voice.startswith("data:audio/mpeg;base64,"))

    def test_config_voice_design_is_used_when_the_tool_omits_it(self):
        plugin, transport = self.build(
            [harness.chat_audio_response(b"A")],
            overrides={"model": harness.VOICEDESIGN_MODEL,
                       "voice_design": "醇厚的男中音"})
        self.call(plugin, {"text": "hi"})
        self.assertEqual(transport.last_json()["messages"][0]["content"], "醇厚的男中音")

    def test_model_argument_overrides_config(self):
        plugin, transport = self.build([harness.chat_audio_response(b"A")])
        payload = self.call(plugin, {"text": "hi", "model": harness.VOICEDESIGN_MODEL})
        self.assertEqual(payload["model"], harness.VOICEDESIGN_MODEL)


class ErrorEnvelopeTests(ToolTestCase):
    def test_empty_text_is_a_json_error(self):
        plugin, transport = self.build([])
        for args in ({}, {"text": ""}, {"text": "   "}, None, "not-a-dict", [1, 2]):
            payload = self.call(plugin, args)
            self.assertIs(payload["success"], False, repr(args))
            self.assertIn("error", payload)
            self.assertEqual(payload["provider"], "mimo")
        self.assertEqual(transport.count, 0)

    def test_missing_key_is_a_clear_error(self):
        transport = harness.FakeTransport([])
        plugin = self.make_runtime_plugin({}, transport=transport)
        payload = self.call(plugin, {"text": "hi"})
        self.assertIs(payload["success"], False)
        self.assertIn("MIMO_API_KEY", payload["error"])
        self.assertEqual(transport.count, 0)

    def test_disabled_plugin_is_a_clear_error(self):
        transport = harness.FakeTransport([])
        plugin = self.make_runtime_plugin(
            {"api_key": KEY, "enabled": False}, transport=transport)
        payload = self.call(plugin, {"text": "hi"})
        self.assertIs(payload["success"], False)
        self.assertIn("disabled", payload["error"].lower())
        self.assertEqual(transport.count, 0)

    def test_upstream_error_becomes_a_json_error_with_status(self):
        plugin, transport = self.build(
            [harness.error_response("boom", status=400)])
        payload = self.call(plugin, {"text": "hi"})
        self.assertIs(payload["success"], False)
        self.assertEqual(payload["status_code"], 400)
        self.assertIn("boom", payload["error"])

    def test_no_audio_response_becomes_a_json_error(self):
        plugin, transport = self.build([harness.chat_text_response("just text")])
        payload = self.call(plugin, {"text": "hi"})
        self.assertIs(payload["success"], False)
        self.assertIn("audio", payload["error"].lower())

    def test_missing_voice_sample_becomes_a_json_error(self):
        plugin, transport = self.build([])
        payload = self.call(plugin, {"text": "hi", "model": harness.VOICECLONE_MODEL,
                                     "voice_sample": str(self.tmpdir / "nope.mp3")})
        self.assertIs(payload["success"], False)
        self.assertIn("sample", payload["error"].lower())
        self.assertEqual(transport.count, 0)

    def test_handler_never_raises_for_garbage_arguments(self):
        plugin, transport = self.build([harness.chat_audio_response(b"A")])
        for args in ({}, {"text": 42}, {"text": "hi", "style_tags": object()},
                     {"text": "hi", "emotion": ["a", "b"]},
                     {"text": "hi", "voice": 5}, {"text": "hi", "model": None},
                     {"text": "hi", "voice_design": {}}, {"text": "hi", "voice_sample": 7}):
            payload = self.call(plugin, args)
            self.assertIn("success", payload, repr(args))

    def test_error_payload_has_no_file_path(self):
        plugin, transport = self.build([])
        payload = self.call(plugin, {})
        self.assertNotIn("file_path", payload)
        # ``seconds``/``bytes`` only describe a real synthesis.
        self.assertNotIn("seconds", payload)
        self.assertNotIn("media_tag", payload)


class RegistrationCheckTests(ToolTestCase):
    def test_tool_is_registered_with_check_fn(self):
        plugin, ctx = self.register_plugin({"api_key": KEY})
        self.assertIn("mimo_speech", ctx.tools)
        record = ctx.tools["mimo_speech"]
        self.assertIs(record["schema"]["name"], "mimo_speech")
        self.assertTrue(callable(record["check_fn"]))

    def test_check_fn_hides_the_tool_without_a_key(self):
        plugin, ctx = self.register_plugin({})
        self.assertFalse(ctx.tools["mimo_speech"]["check_fn"]())

    def test_check_fn_shows_the_tool_with_a_key(self):
        plugin, ctx = self.register_plugin({"api_key": KEY})
        self.assertTrue(ctx.tools["mimo_speech"]["check_fn"]())

    def test_registered_handler_is_callable_with_a_dict(self):
        plugin, ctx = self.register_plugin({"api_key": KEY})
        # Route the plugin's provider at a fake transport to keep it offline.
        plugin.provider._client = self.make_client(
            harness.FakeTransport([harness.chat_audio_response(b"A")]),
            config=plugin.provider.config)
        payload = json.loads(ctx.call_tool("mimo_speech", {"text": "你好"}))
        self.assertIs(payload["success"], True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
