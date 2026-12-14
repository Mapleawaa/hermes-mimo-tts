"""TTS provider tests — SPEC §7 (``provider.py``).

The provider is always built with an injected ``MimoClient`` that talks to a
``FakeTransport``; nothing here touches the network or ``~/.hermes``.
"""

import os
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mimo_harness as harness  # noqa: E402

KEY = "provider-test-key"


class ProviderTestCase(harness.PluginTestCase):
    def provider_module(self):
        return harness.module("provider")

    def build(self, transport, *, overrides=None):
        return self.make_provider(transport, overrides={"api_key": KEY, **(overrides or {})})

    def build_client_and_provider(self, transport, *, overrides=None):
        config = self.make_config({"api_key": KEY, **(overrides or {})})
        client = self.make_client(transport, config=config)
        provider = harness.make_provider(config, client=client)
        self._plugins.append(provider)
        return client, provider

    def sse_transport(self, chunks, **kwargs):
        return harness.FakeTransport([harness.sse_response(chunks, **kwargs)])


class IdentityTests(ProviderTestCase):
    def test_name_and_display_name(self):
        provider = self.build(harness.FakeTransport([]))
        self.assertEqual(provider.name, "mimo")
        self.assertEqual(provider.name, harness.PROVIDER_NAME)
        self.assertEqual(provider.display_name, harness.PROVIDER_DISPLAY_NAME)

    def test_name_is_not_a_hermes_builtin(self):
        provider = self.build(harness.FakeTransport([]))
        self.assertNotIn(provider.name.lower(), harness.BUILTIN_PROVIDER_NAMES)

    def test_stream_sample_rate_is_24khz(self):
        self.assertEqual(self.build(harness.FakeTransport([])).stream_sample_rate,
                         harness.STREAM_SAMPLE_RATE)

    def test_provider_is_a_tts_provider_subclass(self):
        provider = self.build(harness.FakeTransport([]))
        self.assertIsInstance(provider, harness.get_tts_provider_base())

    def test_config_flags_can_be_disabled(self):
        provider = self.build(harness.FakeTransport([]),
                              overrides={"streams_pcm": False,
                                         "voice_compatible": False})
        self.assertIs(provider.streams_pcm, False)
        self.assertIs(provider.voice_compatible, False)
        self.assertIsNone(provider.stream_sample_rate)

    def test_config_flags_default_to_enabled(self):
        provider = self.build(harness.FakeTransport([]))
        self.assertIs(provider.streams_pcm, True)
        self.assertIs(provider.voice_compatible, True)


class AvailabilityTests(ProviderTestCase):
    def test_available_with_an_explicit_key(self):
        self.assertTrue(self.build(harness.FakeTransport([])).is_available())

    def test_available_from_the_environment(self):
        os.environ["MIMO_API_KEY"] = "env-key"
        provider = self.make_provider(harness.FakeTransport([]), overrides={})
        self.assertTrue(provider.is_available())

    def test_unavailable_without_a_key(self):
        provider = self.make_provider(harness.FakeTransport([]), overrides={})
        self.assertFalse(provider.is_available())

    def test_unavailable_when_disabled(self):
        provider = self.build(harness.FakeTransport([]),
                              overrides={"enabled": False})
        self.assertFalse(provider.is_available())

    def test_availability_never_raises_and_never_calls_the_transport(self):
        transport = harness.FakeTransport([])
        provider = self.build(transport)
        self.assertIsInstance(provider.is_available(), bool)
        self.assertEqual(transport.count, 0)

    def test_broken_config_object_does_not_raise(self):
        provider = self.provider_module().MimoTTSProvider(object())
        self.assertFalse(provider.is_available())


class CatalogueTests(ProviderTestCase):
    def test_list_voices_has_the_nine_presets(self):
        voices = self.build(harness.FakeTransport([])).list_voices()
        ids = [voice.get("id") for voice in voices]
        self.assertEqual(len(voices), len(harness.PRESET_VOICES) + 1)  # + mimo_default
        for voice_id in ("mimo_default", *harness.PRESET_VOICES):
            self.assertIn(voice_id, ids)

    def test_list_voices_entries_have_id_and_display(self):
        for voice in self.build(harness.FakeTransport([])).list_voices():
            self.assertIn("id", voice)
            self.assertIn("display", voice)

    def test_list_voices_returns_copies(self):
        provider = self.build(harness.FakeTransport([]))
        first = provider.list_voices()
        first[0]["id"] = "mutated"
        self.assertNotEqual(provider.list_voices()[0]["id"], "mutated")

    def test_list_models_has_the_three_models(self):
        models = self.build(harness.FakeTransport([])).list_models()
        ids = [model.get("id") for model in models]
        self.assertEqual(ids, list(harness.MODELS))

    def test_model_entries_describe_capabilities(self):
        for model in self.build(harness.FakeTransport([])).list_models():
            self.assertTrue(model.get("capabilities"), model)

    def test_setup_schema_shape(self):
        schema = self.build(harness.FakeTransport([])).get_setup_schema()
        self.assertIsInstance(schema, dict)
        self.assertEqual(schema["name"], harness.PROVIDER_DISPLAY_NAME)
        self.assertIsInstance(schema.get("badge"), str)
        self.assertIsInstance(schema.get("tag"), str)
        env_vars = schema["env_vars"]
        self.assertIsInstance(env_vars, list)
        self.assertTrue(env_vars)
        keys = {entry["key"] for entry in env_vars}
        self.assertIn("MIMO_API_KEY", keys)
        for entry in env_vars:
            self.assertIsInstance(entry.get("prompt"), str)
            self.assertIn("url", entry)

    def test_default_voice_and_model_come_from_config(self):
        provider = self.build(harness.FakeTransport([]),
                              overrides={"voice": "茉莉", "model": "mimo-v2.5-tts-voicedesign"})
        self.assertEqual(provider.default_voice(), "茉莉")
        self.assertEqual(provider.default_model(), "mimo-v2.5-tts-voicedesign")


class SynthesizeTests(ProviderTestCase):
    def test_writes_the_decoded_bytes_to_the_given_path(self):
        payload = b"ID3" + bytes(range(32))
        transport = harness.FakeTransport([harness.chat_audio_response(payload)])
        provider = self.build(transport)
        target = self.tmpdir / "out" / "speech.mp3"
        returned = provider.synthesize("你好", str(target))
        self.assertEqual(returned, str(target))
        self.assertTrue(target.is_file())
        self.assertEqual(target.read_bytes(), payload)

    def test_creates_missing_parent_directories(self):
        transport = harness.FakeTransport([harness.chat_audio_response(b"x")])
        target = self.tmpdir / "deep" / "nested" / "dir" / "a.mp3"
        self.build(transport).synthesize("hi", str(target))
        self.assertTrue(target.is_file())

    def test_empty_text_raises_value_error_without_a_request(self):
        transport = harness.FakeTransport([])
        provider = self.build(transport)
        for text in ("", "   ", "\n\t", None):
            with self.assertRaises(ValueError, msg=repr(text)):
                provider.synthesize(text, str(self.tmpdir / "x.mp3"))
        self.assertEqual(transport.count, 0)

    def test_mimo_error_propagates(self):
        client_mod = harness.module("client")
        transport = harness.FakeTransport([harness.error_response("no key", status=401)])
        with self.assertRaises(client_mod.MimoError):
            self.build(transport).synthesize("hi", str(self.tmpdir / "x.mp3"))

    def test_single_chunk_uses_one_request_in_the_requested_format(self):
        transport = harness.FakeTransport([harness.chat_audio_response(b"MP3")])
        provider = self.build(transport)
        provider.synthesize("hello", str(self.tmpdir / "a.mp3"), format="mp3")
        self.assertEqual(transport.count, 1)
        self.assertEqual(transport.last_json()["audio"]["format"], "mp3")

    def test_explicit_voice_and_emotion_reach_the_request(self):
        transport = harness.FakeTransport([harness.chat_audio_response(b"MP3")])
        provider = self.build(transport)
        provider.synthesize("hi", str(self.tmpdir / "a.mp3"),
                            voice="冰糖", emotion="温柔但疲惫")
        body = transport.last_json()
        self.assertEqual(body["audio"]["voice"], "冰糖")
        self.assertEqual(body["messages"][0], {"role": "user", "content": "温柔但疲惫"})

    def test_config_voice_is_resolved_when_caller_omits_it(self):
        transport = harness.FakeTransport([harness.chat_audio_response(b"MP3")])
        self.build(transport, overrides={"voice": "Mia"}).synthesize(
            "hi", str(self.tmpdir / "a.mp3"))
        self.assertEqual(transport.last_json()["audio"]["voice"], "Mia")

    def test_voicedesign_drops_the_voice_and_uses_the_design_text(self):
        transport = harness.FakeTransport([harness.chat_audio_response(b"MP3")])
        provider = self.build(transport, overrides={"voice": "冰糖"})
        provider.synthesize("hi", str(self.tmpdir / "a.mp3"),
                            model=harness.VOICEDESIGN_MODEL,
                            voice_design="二十多岁的年轻女性")
        body = transport.last_json()
        self.assertNotIn("voice", body["audio"])
        self.assertEqual(body["messages"][0]["content"], "二十多岁的年轻女性")

    def test_voiceclone_uses_the_local_sample(self):
        sample = self.tmpdir / "sample.mp3"
        sample.write_bytes(b"SAMPLE")
        transport = harness.FakeTransport([harness.chat_audio_response(b"MP3")])
        self.build(transport).synthesize(
            "hi", str(self.tmpdir / "a.mp3"),
            model=harness.VOICECLONE_MODEL, voice_sample=str(sample))
        self.assertTrue(transport.last_json()["audio"]["voice"].startswith("data:audio/"))

    def test_last_meta_reports_a_content_free_summary(self):
        transport = harness.FakeTransport([harness.chat_audio_response(b"1234")])
        provider = self.build(transport)
        provider.synthesize("秘密正文", str(self.tmpdir / "a.mp3"), emotion="温柔")
        meta = provider.last_meta
        self.assertEqual(meta["model"], harness.DEFAULT_MODEL)
        self.assertEqual(meta["voice"], "mimo_default")
        self.assertEqual(meta["format"], "mp3")
        self.assertEqual(meta["requested_format"], "mp3")
        self.assertEqual(meta["chars"], 4)
        self.assertEqual(meta["bytes"], 4)
        self.assertEqual(meta["pcm_bytes"], 0)  # an MP3 payload is already a container
        self.assertEqual(meta["emotion_chars"], 2)
        self.assertNotIn("秘密正文", repr(meta))


class SingleChunkFormatTests(ProviderTestCase):
    """SPEC §7: `synthesize()` always leaves a playable container on disk.

    Raw PCM is only ever handed out by `stream()`; a `pcm16` request is wrapped
    in a WAV header and renamed `.wav`. `mp3`/`wav` payloads are written as-is.
    """

    PCM = harness.pcm_bytes(12000)  # 24000 bytes = 0.5 s at 24 kHz int16 mono

    def _synthesize(self, fmt, filename, payload):
        transport = harness.FakeTransport([harness.chat_audio_response(payload)])
        provider = self.build(transport)
        target = self.tmpdir / filename
        returned = provider.synthesize("hello", str(target), format=fmt)
        return provider, transport, returned, Path(returned).read_bytes()

    def test_single_chunk_pcm16_gets_a_wav_header(self):
        provider, transport, returned, data = self._synthesize(
            "pcm16", "voice.wav", self.PCM)
        self.assertEqual(transport.count, 1)
        self.assertEqual(transport.last_json()["audio"]["format"], "pcm16")
        # A real RIFF/WAVE container, not bare PCM with a .wav name.
        info = harness.parse_wav(data)
        self.assertEqual(info["data_size"], len(self.PCM))
        self.assertEqual(info["pcm"], self.PCM)
        self.assertEqual(info["riff_size"], 36 + len(self.PCM))
        self.assertEqual(info["sample_rate"], harness.STREAM_SAMPLE_RATE)
        self.assertEqual(info["channels"], 1)
        self.assertEqual(info["bits"], 16)
        # The file is exactly header + payload.
        self.assertEqual(len(data), 44 + len(self.PCM))
        self.assertEqual(len(data), os.path.getsize(returned))
        # Meta reports the container, the request and the raw PCM length.
        meta = provider.last_meta
        self.assertEqual(meta["format"], "wav")
        self.assertEqual(meta["requested_format"], "pcm16")
        self.assertEqual(meta["pcm_bytes"], len(self.PCM))
        self.assertEqual(meta["bytes"], 44 + len(self.PCM))

    def test_pcm16_to_pcm_path_is_renamed_to_wav(self):
        provider, transport, returned, data = self._synthesize(
            "pcm16", "voice.pcm", self.PCM)
        self.assertTrue(returned.endswith(".wav"), returned)
        self.assertFalse((self.tmpdir / "voice.pcm").exists())
        self.assertTrue(data.startswith(b"RIFF"), data[:16])
        self.assertEqual(harness.parse_wav(data)["pcm"], self.PCM)

    def test_pcm16_to_mp3_path_is_renamed_to_wav(self):
        provider, transport, returned, data = self._synthesize(
            "pcm16", "voice.mp3", self.PCM)
        self.assertTrue(returned.endswith(".wav"), returned)
        self.assertFalse((self.tmpdir / "voice.mp3").exists())
        self.assertEqual(harness.parse_wav(data)["pcm"], self.PCM)

    def test_pcm16_without_extension_is_renamed_to_wav(self):
        provider, transport, returned, data = self._synthesize(
            "pcm16", "voice", self.PCM)
        self.assertTrue(returned.endswith(".wav"), returned)
        self.assertEqual(harness.parse_wav(data)["pcm"], self.PCM)

    def test_mp3_payload_is_written_verbatim(self):
        payload = b"ID3" + b"\x00" * 97
        provider, transport, returned, data = self._synthesize(
            "mp3", "voice.mp3", payload)
        self.assertTrue(returned.endswith(".mp3"), returned)
        self.assertEqual(data, payload)
        self.assertNotEqual(data[:4], b"RIFF")
        meta = provider.last_meta
        self.assertEqual(meta["format"], "mp3")
        self.assertEqual(meta["requested_format"], "mp3")
        self.assertEqual(meta["pcm_bytes"], 0)
        self.assertEqual(meta["bytes"], len(payload))

    def test_wav_payload_is_written_verbatim(self):
        payload = harness.wav_bytes(self.PCM)
        provider, transport, returned, data = self._synthesize(
            "wav", "voice.wav", payload)
        self.assertTrue(returned.endswith(".wav"), returned)
        self.assertEqual(data, payload)
        meta = provider.last_meta
        self.assertEqual(meta["format"], "wav")
        self.assertEqual(meta["requested_format"], "wav")
        self.assertEqual(meta["pcm_bytes"], 0)  # not double-wrapped

    def test_mp3_payload_never_lands_in_a_wav_file(self):
        # ``_extension_for`` keeps a caller-supplied odd suffix for mp3, so the
        # only guarantee is "MP3 bytes stay MP3 bytes".
        payload = b"ID3FAKEMP3"
        provider, transport, returned, data = self._synthesize(
            "mp3", "voice.bin", payload)
        self.assertEqual(data, payload)
        self.assertEqual(provider.last_meta["format"], "mp3")

    def test_pcm16_payload_is_wrapped_regardless_of_config_format(self):
        # The explicit ``format=`` argument wins over ``tts.mimo.format``.
        transport = harness.FakeTransport([harness.chat_audio_response(self.PCM)])
        provider = self.build(transport, overrides={"format": "mp3"})
        returned = provider.synthesize(
            "hello", str(self.tmpdir / "a.mp3"), format="pcm16")
        self.assertTrue(returned.endswith(".wav"), returned)
        self.assertTrue(Path(returned).read_bytes().startswith(b"RIFF"))

    def test_multi_chunk_pcm_is_still_a_single_wav(self):
        # Both paths must converge on "playable WAV, header counted once".
        transport = harness.FakeTransport(
            [harness.chat_audio_response(harness.pcm_bytes(4)) for _ in range(8)])
        provider = self.build(transport, overrides={"max_text_length": 2})
        returned = provider.synthesize("一二三四五六", str(self.tmpdir / "a.wav"))
        info = harness.parse_wav(Path(returned).read_bytes())
        self.assertGreaterEqual(transport.count, 2)
        assembled = 4 * 2 * transport.count
        self.assertEqual(info["data_size"], assembled)
        self.assertEqual(provider.last_meta["bytes"], 44 + assembled)
        self.assertEqual(provider.last_meta["format"], "wav")
        # Multi-chunk assembly is PCM internally, so the exact duration source is
        # populated here too (Lead decision: fill ``pcm_bytes`` on both paths).
        self.assertEqual(provider.last_meta["pcm_bytes"], assembled)
        self.assertEqual(provider.last_meta["requested_format"], "mp3")


class MultiChunkAssemblyTests(ProviderTestCase):
    def _multi(self, limit=100, text=None):
        text = text if text is not None else "第一句话。" * 60  # > limit
        transport = harness.FakeTransport(
            [harness.chat_audio_response(harness.pcm_bytes(4, value=index + 1))
             for index in range(64)])
        provider = self.build(transport, overrides={"max_text_length": limit})
        return provider, transport, text

    def test_text_just_over_the_limit_becomes_two_chunk_requests(self):
        # Lead-confirmed behaviour: split whenever len(text) > max_text_length.
        text = "句" * 150
        transport = harness.FakeTransport(
            [harness.chat_audio_response(harness.pcm_bytes(2)) for _ in range(8)])
        provider = self.build(transport, overrides={"max_text_length": 100})
        provider.synthesize(text, str(self.tmpdir / "a.mp3"))
        self.assertEqual(transport.count, 2)
        self.assertTrue(all(body["audio"]["format"] == "pcm16"
                            for body in transport.bodies()))

    def test_every_chunk_is_requested_as_pcm16(self):
        provider, transport, text = self._multi()
        provider.synthesize(text, str(self.tmpdir / "a.mp3"))
        self.assertGreaterEqual(transport.count, 2)
        self.assertTrue(all(body["audio"]["format"] == "pcm16"
                            for body in transport.bodies()))

    def test_output_is_a_valid_wav_containing_the_concatenated_pcm(self):
        provider, transport, text = self._multi()
        returned = provider.synthesize(text, str(self.tmpdir / "long.mp3"))
        self.assertEqual(returned, str(self.tmpdir / "long.wav"))
        info = harness.parse_wav(Path(returned).read_bytes())
        expected_pcm = b"".join(
            harness.pcm_bytes(4, value=index + 1) for index in range(transport.count))
        self.assertEqual(info["pcm"], expected_pcm)
        self.assertEqual(info["data_size"], len(expected_pcm))
        self.assertEqual(info["riff_size"], 36 + len(expected_pcm))
        self.assertEqual(info["sample_rate"], harness.STREAM_SAMPLE_RATE)
        self.assertEqual(info["channels"], 1)
        self.assertEqual(info["bits"], 16)

    def test_mp3_target_is_rewritten_to_wav(self):
        provider, transport, text = self._multi()
        returned = provider.synthesize(text, str(self.tmpdir / "voice.mp3"))
        self.assertTrue(returned.endswith(".wav"), returned)
        self.assertTrue(os.path.isfile(returned))
        size = os.path.getsize(returned)
        self.assertEqual(harness.parse_wav(Path(returned).read_bytes())["total"], size)

    def test_wav_target_keeps_its_extension(self):
        provider, transport, text = self._multi()
        returned = provider.synthesize(text, str(self.tmpdir / "voice.wav"))
        self.assertTrue(returned.endswith(".wav"), returned)

    def test_meta_reports_the_assembled_format_and_chunk_count(self):
        provider, transport, text = self._multi()
        provider.synthesize(text, str(self.tmpdir / "long.mp3"))
        meta = provider.last_meta
        self.assertEqual(meta["format"], "wav")
        self.assertEqual(meta["chunks"], transport.count)
        self.assertEqual(meta["chars"], len(text))

    def test_lossless_split_total_characters(self):
        text = "第一句话。" * 60
        provider, transport, _text = self._multi()
        provider.synthesize(text, str(self.tmpdir / "long.mp3"))
        total = sum(len(request["messages"][-1]["content"]) for request in transport.bodies())
        # Every character survives; style tags may add brackets, so strip them.
        normalised = sum(
            len(request["messages"][-1]["content"].replace("（", "").replace("）", ""))
            for request in transport.bodies())
        self.assertGreaterEqual(total, len(text))
        self.assertGreaterEqual(normalised, len(text) - 2)


class StreamTests(ProviderTestCase):
    def test_stream_yields_raw_pcm(self):
        transport = harness.sse_transport([
            harness.sse_stream_chunk(b"\x01\x00"),
            harness.sse_stream_chunk(b"\x02\x00"),
        ])
        provider = self.build(transport)
        self.assertEqual(list(provider.stream("你好")), [b"\x01\x00", b"\x02\x00"])

    def test_stream_requests_pcm16_with_stream_true(self):
        transport = harness.sse_transport([harness.sse_stream_chunk(b"\x00\x00")])
        list(self.build(transport).stream("hi"))
        body = transport.last_json()
        self.assertIs(body["stream"], True)
        self.assertEqual(body["audio"]["format"], "pcm16")

    def test_accepted_pcm_format_aliases(self):
        for fmt in ("pcm", "pcm16", "s16le"):
            transport = harness.sse_transport([harness.sse_stream_chunk(b"\x00\x00")])
            chunks = list(self.build(transport).stream("hi", format=fmt))
            self.assertTrue(chunks, fmt)

    def test_unsupported_format_raises_value_error(self):
        provider = self.build(harness.FakeTransport([]))
        for fmt in ("mp3", "wav", "ogg", "s16be", "flac"):
            with self.assertRaises(ValueError, msg=repr(fmt)):
                list(provider.stream("hi", format=fmt))
        # No request was attempted for a rejected format.
        self.assertEqual(provider.client.transport.count, 0)

    def test_empty_text_yields_no_chunks(self):
        transport = harness.FakeTransport([])
        self.assertEqual(list(self.build(transport).stream("   ")), [])
        self.assertEqual(transport.count, 0)

    def test_stream_uses_the_injected_client_transport(self):
        transport = harness.sse_transport([harness.sse_stream_chunk(b"\x07\x00")])
        provider = self.build(transport)
        self.assertEqual(list(provider.stream("hi")), [b"\x07\x00"])
        self.assertEqual(transport.count, 1)

    def test_stream_is_thread_safe_for_eight_concurrent_callers(self):
        """SPEC §10: 8 threads x 10 streaming calls, no cross-talk, no errors."""

        counter = {"value": 0}
        lock = threading.Lock()

        def handler(url, headers, body, timeout):
            with lock:
                index = counter["value"]
                counter["value"] += 1
            payload = bytes([index % 251, index // 251])
            return harness.sse_response([
                harness.sse_stream_chunk(payload),
                harness.sse_stream_chunk(None, with_choices=False),
                harness.sse_stream_chunk(payload),
            ])

        transport = harness.FakeTransport(handler=handler)
        provider = self.build(transport)
        results = []
        errors = []
        results_lock = threading.Lock()

        def worker():
            try:
                for _ in range(10):
                    data = b"".join(provider.stream("并发句子", format="pcm"))
                    with results_lock:
                        results.append(data)
            except Exception as exc:  # noqa: BLE001 - reported as a failure
                with results_lock:
                    errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 80)
        self.assertEqual(transport.count, 80)
        for data in results:
            self.assertEqual(len(data), 4)  # two 2-byte chunks per call

    def test_concurrent_streams_do_not_share_client_state(self):
        # Every stream clones the client, so each request is independent even when
        # the caller's client object is shared.
        transport = harness.FakeTransport(handler=lambda *args: harness.sse_response(
            [harness.sse_stream_chunk(b"\x01\x00")]))
        provider = self.build(transport)
        outputs = []

        def worker():
            outputs.append(b"".join(provider.stream("hi")))

        threads = [threading.Thread(target=worker) for _ in range(10)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(outputs, [b"\x01\x00"] * 10)

    def test_stream_clones_a_client_with_the_injected_transport(self):
        transport = harness.sse_transport([harness.sse_stream_chunk(b"\x00\x00")])
        provider = self.build(transport)
        clone = provider.client.clone()
        self.assertIs(clone.transport, transport)
        self.assertIsNot(clone, provider.client)


class SlotIntegrationTests(ProviderTestCase):
    def test_captured_instructions_become_the_user_message(self):
        slot = self.make_slot()
        config = self.make_config({"api_key": KEY})
        transport = harness.FakeTransport([harness.chat_audio_response(b"OK")])
        provider = harness.make_provider(
            config, client=self.make_client(transport, config=config), slot=slot)
        self._plugins.append(provider)
        slot.put("sess-1", "温柔但疲惫，语速偏慢")
        provider.synthesize("晚安", str(self.tmpdir / "a.mp3"))
        self.assertEqual(transport.last_json()["messages"][0],
                         {"role": "user", "content": "温柔但疲惫，语速偏慢"})

    def test_captured_instructions_are_single_use(self):
        slot = self.make_slot()
        config = self.make_config({"api_key": KEY})
        transport = harness.FakeTransport(
            [harness.chat_audio_response(b"OK"), harness.chat_audio_response(b"OK")])
        provider = harness.make_provider(
            config, client=self.make_client(transport, config=config), slot=slot)
        self._plugins.append(provider)
        slot.put("s", "低落")
        provider.synthesize("一", str(self.tmpdir / "1.mp3"))
        provider.synthesize("二", str(self.tmpdir / "2.mp3"))
        first, second = transport.bodies()
        self.assertEqual(first["messages"][0], {"role": "user", "content": "低落"})
        # The second synthesis must not see the consumed instruction: with no
        # direction the user message is omitted entirely (SPEC §6).
        self.assertEqual([message["role"] for message in second["messages"]],
                         ["assistant"])

    def test_explicit_emotion_wins_over_the_captured_slot(self):
        slot = self.make_slot()
        config = self.make_config({"api_key": KEY})
        transport = harness.FakeTransport([harness.chat_audio_response(b"OK")])
        provider = harness.make_provider(
            config, client=self.make_client(transport, config=config), slot=slot)
        self._plugins.append(provider)
        slot.put("s", "低落")
        provider.synthesize("hi", str(self.tmpdir / "a.mp3"), emotion="咆哮")
        self.assertEqual(transport.last_json()["messages"][0]["content"], "咆哮")

    def test_captured_slot_survives_a_cross_thread_call(self):
        slot = self.make_slot()
        config = self.make_config({"api_key": KEY})
        transport = harness.FakeTransport([harness.chat_audio_response(b"OK")])
        provider = harness.make_provider(
            config, client=self.make_client(transport, config=config), slot=slot)
        self._plugins.append(provider)
        slot.put("sess-x", "温柔")

        errors = []

        def worker():
            try:
                provider.synthesize("hi", str(self.tmpdir / "thread.mp3"))
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        thread = threading.Thread(target=worker)
        thread.start()
        thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(transport.last_json()["messages"][0]["content"], "温柔")


if __name__ == "__main__":
    unittest.main(verbosity=2)
