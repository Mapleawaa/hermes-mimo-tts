"""MiMo client protocol tests — SPEC §5 (``client.py``).

Every test drives the client through an injected ``FakeTransport``
(``transport(url, headers, body_bytes, timeout) -> (status, bytes)``), so the
suite never opens a socket.  Retry backoff uses an injected ``FakeSleep``.
"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mimo_harness as harness  # noqa: E402

KEY = "unit-test-key"


class ClientTestCase(harness.PluginTestCase):
    def setup_client(self, transport, *, overrides=None, sleep=None):
        config = self.make_config({"api_key": KEY, **(overrides or {})})
        return self.make_client(transport, config=config, sleep=sleep)

    def client_module(self):
        return harness.module("client")


class RequestShapeTests(ClientTestCase):
    def test_posts_to_chat_completions_under_base_url(self):
        transport = harness.FakeTransport([harness.chat_audio_response(b"audio")])
        client = self.setup_client(transport)
        client.synthesize("你好")
        self.assertEqual(transport.last["url"],
                         f"{harness.DEFAULT_BASE_URL}/chat/completions")

    def test_custom_base_url_is_used_and_trailing_slash_removed(self):
        transport = harness.FakeTransport([harness.chat_audio_response(b"audio")])
        client = self.setup_client(
            transport, overrides={"base_url": "https://example.test/v9/"})
        client.synthesize("hi")
        self.assertEqual(transport.last["url"], "https://example.test/v9/chat/completions")

    def test_bearer_auth_and_json_headers(self):
        transport = harness.FakeTransport([harness.chat_audio_response(b"audio")])
        self.setup_client(transport).synthesize("hi")
        headers = transport.last["headers"]
        self.assertEqual(headers["Authorization"], f"Bearer {KEY}")
        self.assertEqual(headers["Content-Type"], "application/json")

    def test_timeout_is_forwarded_from_config(self):
        transport = harness.FakeTransport([harness.chat_audio_response(b"audio")])
        self.setup_client(transport, overrides={"timeout": 7}).synthesize("hi")
        self.assertEqual(transport.last["timeout"], 7.0)

    def test_body_has_model_messages_audio_and_stream(self):
        transport = harness.FakeTransport([harness.chat_audio_response(b"audio")])
        self.setup_client(transport).synthesize("你好", emotion="温柔", voice="冰糖")
        body = transport.last_json()
        self.assertEqual(body["model"], harness.DEFAULT_MODEL)
        self.assertIs(body["stream"], False)
        self.assertEqual(body["audio"]["format"], "mp3")
        self.assertEqual(body["audio"]["voice"], "冰糖")
        self.assertEqual(body["messages"][0], {"role": "user", "content": "温柔"})
        self.assertEqual(body["messages"][1], {"role": "assistant", "content": "你好"})

    def test_emotion_omitted_means_no_user_message(self):
        transport = harness.FakeTransport([harness.chat_audio_response(b"audio")])
        self.setup_client(transport).synthesize("你好")
        roles = [message["role"] for message in transport.last_json()["messages"]]
        self.assertEqual(roles, ["assistant"])

    def test_style_tags_prefix_the_assistant_content(self):
        transport = harness.FakeTransport([harness.chat_audio_response(b"audio")])
        self.setup_client(transport).synthesize("你好", style_tags=["开心"])
        body = transport.last_json()
        self.assertEqual(body["messages"][-1]["content"], "（开心）你好")

    def test_config_emotion_default_is_used(self):
        transport = harness.FakeTransport([harness.chat_audio_response(b"audio")])
        self.setup_client(transport, overrides={"emotion": "低落"}).synthesize("hi")
        body = transport.last_json()
        self.assertEqual(body["messages"][0]["content"], "低落")

    def test_request_body_is_utf8_json_bytes(self):
        transport = harness.FakeTransport([harness.chat_audio_response(b"audio")])
        self.setup_client(transport).synthesize("你好")
        raw = transport.last_body
        self.assertIsInstance(raw, bytes)
        self.assertIn("你好".encode("utf-8"), raw)


class ResponseDecodeTests(ClientTestCase):
    def test_base64_audio_is_decoded(self):
        transport = harness.FakeTransport([harness.chat_audio_response(b"\x00\x01binary")])
        self.assertEqual(self.setup_client(transport).synthesize("hi"), b"\x00\x01binary")

    def test_whitespace_in_base64_is_tolerated(self):
        encoded = harness.b64(b"payload")
        spaced = "\n".join([encoded[:4], "  ", encoded[4:]])
        transport = harness.FakeTransport([harness.chat_audio_response(spaced)])
        self.assertEqual(self.setup_client(transport).synthesize("hi"), b"payload")

    def test_data_uri_prefix_is_tolerated(self):
        data = "data:audio/mp3;base64," + harness.b64(b"abc")
        transport = harness.FakeTransport([harness.chat_audio_response(data)])
        self.assertEqual(self.setup_client(transport).synthesize("hi"), b"abc")

    def test_missing_audio_data_raises(self):
        client_mod = self.client_module()
        for payload in (
            {"choices": [{"message": {"content": "hi"}}]},
            {"choices": [{"message": {"audio": {"format": "mp3"}}}]},
            {"choices": [{"message": {"audio": {"data": ""}}}]},
            {"choices": [{"message": {}}]},
        ):
            transport = harness.FakeTransport(
                [(200, json.dumps(payload).encode("utf-8"))])
            client = self.setup_client(transport)
            with self.assertRaises(client_mod.MimoError) as ctx:
                client.synthesize("hi")
            self.assertIn("audio", str(ctx.exception).lower())

    def test_missing_choices_raises(self):
        client_mod = self.client_module()
        for payload in ({}, {"choices": []}, {"choices": "nope"}, []):
            transport = harness.FakeTransport(
                [(200, json.dumps(payload).encode("utf-8"))])
            with self.assertRaises(client_mod.MimoError):
                self.setup_client(transport).synthesize("hi")

    def test_non_json_response_raises(self):
        client_mod = self.client_module()
        transport = harness.FakeTransport([(200, b"<html>not json</html>")])
        with self.assertRaises(client_mod.MimoError):
            self.setup_client(transport).synthesize("hi")

    def test_invalid_base64_raises(self):
        client_mod = self.client_module()
        transport = harness.FakeTransport([harness.chat_audio_response("!!!not base64!!!")])
        with self.assertRaises(client_mod.MimoError):
            self.setup_client(transport).synthesize("hi")

    def test_empty_text_raises_without_transport_call(self):
        client_mod = self.client_module()
        transport = harness.FakeTransport([])
        with self.assertRaises(client_mod.MimoError):
            self.setup_client(transport).synthesize("   ")
        self.assertEqual(transport.count, 0)


class ErrorAndRetryTests(ClientTestCase):
    def test_401_is_not_retried(self):
        client_mod = self.client_module()
        transport = harness.FakeTransport([harness.error_response("bad key", status=401)])
        sleep = harness.FakeSleep()
        client = self.setup_client(transport, sleep=sleep)
        with self.assertRaises(client_mod.MimoError) as ctx:
            client.synthesize("hi")
        self.assertEqual(transport.count, 1)
        self.assertEqual(sleep.delays, [])
        self.assertEqual(ctx.exception.status_code, 401)
        self.assertFalse(ctx.exception.retryable)

    def test_4xx_is_not_retried_and_message_contains_status_and_server_message(self):
        client_mod = self.client_module()
        transport = harness.FakeTransport(
            [harness.error_response("model does not exist", status=400)])
        sleep = harness.FakeSleep()
        with self.assertRaises(client_mod.MimoError) as ctx:
            self.setup_client(transport, sleep=sleep).synthesize("hi")
        self.assertEqual(transport.count, 1)
        self.assertEqual(sleep.delays, [])
        message = str(ctx.exception)
        self.assertIn("400", message)
        self.assertIn("model does not exist", message)

    def test_error_message_is_truncated(self):
        client_mod = self.client_module()
        transport = harness.FakeTransport(
            [harness.error_response("x" * 2000, status=400)])
        with self.assertRaises(client_mod.MimoError) as ctx:
            self.setup_client(transport).synthesize("hi")
        self.assertLessEqual(len(str(ctx.exception)), 600)

    def test_500_is_retried_once_then_succeeds(self):
        transport = harness.FakeTransport(
            [(500, b'{"error": {"message": "boom"}}'),
             harness.chat_audio_response(b"recovered")])
        sleep = harness.FakeSleep()
        audio = self.setup_client(transport, sleep=sleep).synthesize("hi")
        self.assertEqual(audio, b"recovered")
        self.assertEqual(transport.count, 2)
        self.assertEqual(sleep.delays, [0.5])

    def test_500_twice_raises_after_exhausting_retries(self):
        client_mod = self.client_module()
        transport = harness.FakeTransport([(500, b"e"), (500, b"e")])
        sleep = harness.FakeSleep()
        with self.assertRaises(client_mod.MimoError) as ctx:
            self.setup_client(transport, sleep=sleep).synthesize("hi")
        self.assertEqual(transport.count, 2)  # retries=1 -> 2 attempts
        self.assertEqual(sleep.delays, [0.5])
        self.assertEqual(ctx.exception.status_code, 500)
        self.assertTrue(ctx.exception.retryable)

    def test_429_is_retried(self):
        transport = harness.FakeTransport(
            [(429, b'{"error": {"message": "slow down"}}'),
             harness.chat_audio_response(b"ok")])
        sleep = harness.FakeSleep()
        self.assertEqual(self.setup_client(transport, sleep=sleep).synthesize("hi"), b"ok")
        self.assertEqual(sleep.delays, [0.5])

    def test_retries_zero_means_single_attempt(self):
        client_mod = self.client_module()
        transport = harness.FakeTransport([(500, b"e")])
        sleep = harness.FakeSleep()
        with self.assertRaises(client_mod.MimoError):
            self.setup_client(
                transport, overrides={"retries": 0}, sleep=sleep).synthesize("hi")
        self.assertEqual(transport.count, 1)
        self.assertEqual(sleep.delays, [])

    def test_backoff_is_exponential(self):
        client_mod = self.client_module()
        transport = harness.FakeTransport([(503, b"e")] * 4)
        sleep = harness.FakeSleep()
        with self.assertRaises(client_mod.MimoError):
            self.setup_client(
                transport, overrides={"retries": 3}, sleep=sleep).synthesize("hi")
        self.assertEqual(transport.count, 4)
        self.assertEqual([delay for delay in sleep.delays], [0.5, 1.0, 2.0])

    def test_network_error_is_wrapped_and_retried(self):
        client_mod = self.client_module()
        transport = harness.FakeTransport([TimeoutError("timed out"),
                                           harness.chat_audio_response(b"ok")])
        sleep = harness.FakeSleep()
        audio = self.setup_client(transport, sleep=sleep).synthesize("hi")
        self.assertEqual(audio, b"ok")
        self.assertEqual(transport.count, 2)

    def test_network_error_exhausting_retries_raises_mimo_error(self):
        client_mod = self.client_module()
        transport = harness.FakeTransport([TimeoutError("timed out"),
                                           TimeoutError("timed out")])
        with self.assertRaises(client_mod.MimoError) as ctx:
            self.setup_client(transport).synthesize("hi")
        self.assertIn("timed out", str(ctx.exception))
        self.assertTrue(ctx.exception.retryable)
        self.assertEqual(transport.count, 2)

    def test_missing_key_raises_without_network(self):
        client_mod = self.client_module()
        transport = harness.FakeTransport([])
        client = self.make_client(transport, config=self.make_config())
        with self.assertRaises(client_mod.MimoError) as ctx:
            client.synthesize("hi")
        self.assertEqual(transport.count, 0)
        self.assertFalse(ctx.exception.retryable)
        self.assertIn("MIMO_API_KEY", str(ctx.exception))

    def test_xiaomi_api_key_is_the_fallback_env_name(self):
        os.environ.pop("MIMO_API_KEY", None)
        os.environ["XIAOMI_API_KEY"] = "fallback-key"
        try:
            transport = harness.FakeTransport([harness.chat_audio_response(b"ok")])
            self.make_client(transport, config=self.make_config()).synthesize("hi")
            self.assertEqual(transport.last["headers"]["Authorization"],
                             "Bearer fallback-key")
        finally:
            os.environ.pop("XIAOMI_API_KEY", None)

    def test_mimo_api_key_wins_over_xiaomi_api_key(self):
        os.environ["MIMO_API_KEY"] = "primary-key"
        os.environ["XIAOMI_API_KEY"] = "fallback-key"
        try:
            transport = harness.FakeTransport([harness.chat_audio_response(b"ok")])
            self.make_client(transport, config=self.make_config()).synthesize("hi")
            self.assertEqual(transport.last["headers"]["Authorization"],
                             "Bearer primary-key")
        finally:
            os.environ.pop("MIMO_API_KEY", None)
            os.environ.pop("XIAOMI_API_KEY", None)


class VoiceModelPayloadTests(ClientTestCase):
    def test_voicedesign_omits_the_voice_field(self):
        transport = harness.FakeTransport([harness.chat_audio_response(b"ok")])
        client = self.setup_client(transport)
        client.synthesize("hi", model=harness.VOICEDESIGN_MODEL,
                          voice="冰糖", voice_design="二十多岁的年轻女性")
        body = transport.last_json()
        self.assertEqual(body["model"], harness.VOICEDESIGN_MODEL)
        self.assertNotIn("voice", body["audio"])
        self.assertEqual(body["messages"][0]["content"], "二十多岁的年轻女性")

    def test_voicedesign_carries_optimize_text_preview(self):
        transport = harness.FakeTransport([harness.chat_audio_response(b"ok")])
        client = self.setup_client(transport)
        client.synthesize("hi", model=harness.VOICEDESIGN_MODEL,
                          optimize_text_preview=True)
        self.assertIs(transport.last_json()["audio"]["optimize_text_preview"], True)

    def test_voiceclone_uses_a_data_uri_for_mp3_samples(self):
        sample = self.tmpdir / "sample.mp3"
        sample.write_bytes(b"MP3SAMPLE")
        transport = harness.FakeTransport([harness.chat_audio_response(b"ok")])
        self.setup_client(transport).synthesize(
            "hi", model=harness.VOICECLONE_MODEL, voice_sample=str(sample))
        voice = transport.last_json()["audio"]["voice"]
        self.assertTrue(voice.startswith("data:audio/mpeg;base64,"))
        self.assertEqual(voice.split(",", 1)[1], harness.b64(b"MP3SAMPLE"))

    def test_voiceclone_uses_a_data_uri_for_wav_samples(self):
        sample = self.tmpdir / "sample.wav"
        sample.write_bytes(harness.wav_bytes(b"\x00" * 8))
        transport = harness.FakeTransport([harness.chat_audio_response(b"ok")])
        self.setup_client(transport).synthesize(
            "hi", model=harness.VOICECLONE_MODEL, voice_sample=str(sample))
        voice = transport.last_json()["audio"]["voice"]
        self.assertTrue(voice.startswith("data:audio/wav;base64,"))

    def test_voiceclone_missing_sample_raises(self):
        client_mod = self.client_module()
        transport = harness.FakeTransport([])
        with self.assertRaises(client_mod.MimoError):
            self.setup_client(transport).synthesize(
                "hi", model=harness.VOICECLONE_MODEL,
                voice_sample=str(self.tmpdir / "missing.mp3"))
        self.assertEqual(transport.count, 0)

    def test_preset_voice_is_passed_through(self):
        transport = harness.FakeTransport([harness.chat_audio_response(b"ok")])
        self.setup_client(transport).synthesize("hi", voice="茉莉")
        self.assertEqual(transport.last_json()["audio"]["voice"], "茉莉")

    def test_explicit_voice_overrides_nothing_else(self):
        # ``voice=None`` means "let the provider decide"; the provider always
        # resolves ``tts.mimo.voice`` before calling the client (see
        # test_mimo_provider), so the field may be absent at this layer.
        transport = harness.FakeTransport([harness.chat_audio_response(b"ok")])
        self.setup_client(transport).synthesize("hi", voice=None)
        self.assertNotIn("voice", transport.last_json()["audio"])

    def test_list_voices_returns_the_preset_catalogue_without_network(self):
        transport = harness.FakeTransport([])
        voices = self.setup_client(transport).list_voices()
        self.assertEqual(transport.count, 0)
        ids = [voice["id"] for voice in voices]
        for voice_id in harness.PRESET_VOICES:
            self.assertIn(voice_id, ids)
        self.assertTrue(all("id" in voice for voice in voices))


class StreamingTests(ClientTestCase):
    def _sse_client(self, chunks, **kwargs):
        body = harness.sse_response(chunks)
        transport = harness.FakeTransport([body])
        client = self.setup_client(transport, **kwargs)
        return client, transport

    def test_stream_requests_pcm16_and_stream_true(self):
        client, transport = self._sse_client([harness.sse_stream_chunk(b"\x01\x00")])
        list(client.stream_pcm("hi"))
        body = transport.last_json()
        self.assertIs(body["stream"], True)
        self.assertEqual(body["audio"]["format"], "pcm16")
        self.assertEqual(transport.last["headers"].get("Accept"), "text/event-stream")

    def test_stream_yields_decoded_pcm_chunks_in_order(self):
        chunks = [
            harness.sse_stream_chunk(b"\x01\x00"),
            harness.sse_stream_chunk(b"\x02\x00"),
            harness.sse_stream_chunk(b"\x03\x00"),
        ]
        client, _transport = self._sse_client(chunks)
        self.assertEqual(list(client.stream_pcm("hi")),
                         [b"\x01\x00", b"\x02\x00", b"\x03\x00"])

    def test_empty_choices_heartbeat_is_ignored(self):
        chunks = [
            harness.sse_stream_chunk(b"\x01\x00"),
            harness.sse_stream_chunk(None, with_choices=False),
            {"choices": []},
            harness.sse_stream_chunk(b"\x02\x00"),
        ]
        client, _transport = self._sse_client(chunks)
        self.assertEqual(list(client.stream_pcm("hi")), [b"\x01\x00", b"\x02\x00"])

    def test_done_marker_terminates_parsing(self):
        chunks = [harness.sse_stream_chunk(b"\x01\x00")]
        client, _transport = self._sse_client(chunks, )
        self.assertEqual(list(client.stream_pcm("hi")), [b"\x01\x00"])

    def test_delta_without_audio_is_skipped(self):
        chunks = [
            {"choices": [{"delta": {"role": "assistant"}}]},
            harness.sse_stream_chunk(b"\x05\x00"),
        ]
        client, _transport = self._sse_client(chunks)
        self.assertEqual(list(client.stream_pcm("hi")), [b"\x05\x00"])

    def test_message_form_is_accepted_in_streams(self):
        # Some servers answer a stream with a single non-streaming message payload.
        chunks = [{"choices": [{"message": {"audio": {"data": harness.b64(b"\x09\x00")}}}]}]
        client, _transport = self._sse_client(chunks)
        self.assertEqual(list(client.stream_pcm("hi")), [b"\x09\x00"])

    def test_malformed_json_lines_are_skipped(self):
        body = (
            'data: {"choices": [{"delta": {"audio": {"data": "%s"}}}]}\n\n'
            "data: {this is not json}\n\n"
            "data: [DONE]\n\n"
        ) % harness.b64(b"\x0b\x00")
        transport = harness.FakeTransport([(200, body.encode("utf-8"))])
        client = self.setup_client(transport)
        self.assertEqual(list(client.stream_pcm("hi")), [b"\x0b\x00"])

    def test_crlf_and_event_lines_are_tolerated(self):
        payload = harness.sse_stream_chunk(b"\x0c\x00")
        body = ("event: message\r\n"
                f"data: {json.dumps(payload)}\r\n\r\n"
                "data: [DONE]\r\n\r\n")
        transport = harness.FakeTransport([(200, body.encode("utf-8"))])
        self.assertEqual(list(self.setup_client(transport).stream_pcm("hi")),
                         [b"\x0c\x00"])

    def test_an_event_split_across_several_data_lines_is_skipped_not_fatal(self):
        # A single JSON payload continued on a second ``data:`` line is legal SSE
        # but not something MiMo emits. The parser must survive it (dropping the
        # event) rather than hand truncated bytes to the caller.
        payload = json.dumps(harness.sse_stream_chunk(b"\x0d\x00"))
        halfway = len(payload) // 2
        body = (f"data: {payload[:halfway]}\n"
                f"data: {payload[halfway:]}\n\n"
                "data: [DONE]\n\n")
        transport = harness.FakeTransport([(200, body.encode("utf-8"))])
        self.assertEqual(list(self.setup_client(transport).stream_pcm("hi")), [])

    def test_empty_stream_body_yields_nothing(self):
        transport = harness.FakeTransport([(200, b"")])
        client = self.setup_client(transport)
        self.assertEqual(list(client.stream_pcm("hi")), [])

    def test_stream_reuses_the_injected_transport_via_clone(self):
        transport = harness.sse_transport([harness.sse_stream_chunk(b"\x01\x00")])
        client = self.setup_client(transport)
        clone = client.clone()
        self.assertIs(clone.transport, transport)
        self.assertEqual(clone.api_key, client.api_key)

    def test_stream_empty_text_raises(self):
        client_mod = self.client_module()
        transport = harness.FakeTransport([])
        client = self.setup_client(transport)
        with self.assertRaises(client_mod.MimoError):
            list(client.stream_pcm("   "))
        self.assertEqual(transport.count, 0)

    def test_stream_http_error_raises(self):
        client_mod = self.client_module()
        transport = harness.FakeTransport([harness.error_response("nope", status=401)])
        client = self.setup_client(transport)
        with self.assertRaises(client_mod.MimoError):
            list(client.stream_pcm("hi"))


class IterSseAudioTests(unittest.TestCase):
    """The raw SSE parser must tolerate the shapes MiMo actually emits."""

    def setUp(self):
        self.client_mod = harness.module("client")

    def test_comment_and_blank_lines_are_ignored(self):
        payload = (
            ": keep-alive\n\n"
            'data: {"choices": [{"delta": {"audio": {"data": "%s"}}}]}\n\n'
        ) % harness.b64(b"\x02\x00")
        self.assertEqual(list(self.client_mod.iter_sse_audio(payload.encode())),
                         [b"\x02\x00"])

    def test_data_line_without_space_is_accepted(self):
        payload = 'data:{"choices":[{"delta":{"audio":{"data":"%s"}}}]}\n\n' % harness.b64(
            b"\x03\x00")
        self.assertEqual(list(self.client_mod.iter_sse_audio(payload.encode())),
                         [b"\x03\x00"])

    def test_chunks_split_over_multiple_lines(self):
        payload = "".join(
            'data: {"choices": [{"delta": {"audio": {"data": "%s"}}}]}\n\n'
            % harness.b64(bytes([index, 0]))
            for index in range(4)
        )
        self.assertEqual(len(list(self.client_mod.iter_sse_audio(payload.encode()))), 4)

    def test_done_marker_alone_yields_nothing(self):
        self.assertEqual(list(self.client_mod.iter_sse_audio(b"data: [DONE]\n\n")), [])

    def test_garbage_input_does_not_raise(self):
        for raw in (b"", b"\xff\xfe garbage", b"data: \n\n", b"data: 123\n\n",
                    b"data: null\n\n", b"data: []\n\n"):
            self.assertEqual(list(self.client_mod.iter_sse_audio(raw)), [], repr(raw))


class DecodeHelperTests(unittest.TestCase):
    def setUp(self):
        self.client_mod = harness.module("client")

    def test_whitespace_is_stripped(self):
        encoded = harness.b64(b"payload")
        spaced = f"  {encoded[:4]}\n\t{encoded[4:]}  "
        self.assertEqual(self.client_mod.decode_b64_audio(spaced), b"payload")

    def test_invalid_payloads_raise(self):
        for value in (None, "", "   ", 123, b"bytes"):
            with self.assertRaises(self.client_mod.MimoError, msg=repr(value)):
                self.client_mod.decode_b64_audio(value)


class WavHelperTests(unittest.TestCase):
    def setUp(self):
        self.client_mod = harness.module("client")

    def test_wrap_pcm_as_wav_produces_a_canonical_header(self):
        pcm = harness.pcm_bytes(16)
        wav = self.client_mod.wrap_pcm_as_wav(pcm)
        info = harness.parse_wav(wav)
        self.assertEqual(info["total"], 44 + len(pcm))
        self.assertEqual(info["data_size"], len(pcm))
        self.assertEqual(info["pcm"], pcm)
        self.assertEqual(info["sample_rate"], harness.STREAM_SAMPLE_RATE)
        self.assertEqual(info["channels"], 1)
        self.assertEqual(info["bits"], 16)

    def test_wrap_roundtrips_with_the_harness_parser(self):
        pcm = harness.pcm_bytes(7, value=0x7F)
        self.assertEqual(harness.parse_wav(self.client_mod.wrap_pcm_as_wav(pcm))["pcm"], pcm)


if __name__ == "__main__":
    unittest.main(verbosity=2)
