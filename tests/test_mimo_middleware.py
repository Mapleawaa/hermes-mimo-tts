"""``tool_request`` middleware tests — SPEC §8 (``plugin.MimoTtsPlugin``).

Hermes forwards ``text_to_speech(instructions=...)`` only to its built-in OpenAI
backend, so a plugin ``TTSProvider`` never sees the style direction.  The plugin
captures it in a ``tool_request`` middleware; this module pins that contract:

* only ``tool_name == "text_to_speech"`` is inspected;
* only a non-empty string ``instructions`` is stored;
* the middleware always returns ``None`` (it observes, never rewrites);
* the captured direction reaches the very next synthesis' ``user`` message.
"""

import os
import sys
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mimo_harness as harness  # noqa: E402

KEY = "middleware-test-key"


class MiddlewareTestCase(harness.PluginTestCase):
    def registered(self, config=None):
        plugin, ctx = self.register_plugin(config or {"api_key": KEY})
        return plugin, ctx

    def middleware(self, ctx):
        return ctx.middleware["tool_request"]


class RegistrationTests(MiddlewareTestCase):
    def test_tool_request_is_registered(self):
        _plugin, ctx = self.registered()
        self.assertEqual(list(ctx.middleware), ["tool_request"])
        self.assertTrue(callable(ctx.middleware["tool_request"]))

    def test_tool_execution_is_not_registered(self):
        _plugin, ctx = self.registered()
        self.assertNotIn("tool_execution", ctx.middleware)
        self.assertNotIn("llm_request", ctx.middleware)

    def test_registered_callback_is_the_plugin_method(self):
        plugin, ctx = self.registered()
        callback = self.middleware(ctx)
        self.assertIs(callback.__self__, plugin)
        self.assertEqual(callback.__name__, "on_tool_request")

    def test_ctx_without_middleware_surface_still_registers_the_rest(self):
        plugin, ctx = self.register_plugin({"api_key": KEY}, ctx=harness.make_ctx(
            {"api_key": KEY}, with_middleware=False))
        self.assertEqual(ctx.middleware, {})
        self.assertIn("mimo_speech", ctx.tools)
        self.assertIn("mimo", ctx.commands)
        self.assertTrue(ctx.tts_providers)
        self.assertEqual(ctx.errors, [])

    def test_registration_survives_a_broken_middleware_registry(self):
        ctx = harness.make_ctx({"api_key": KEY})

        def broken(kind, callback=None, **kwargs):
            raise RuntimeError("middleware registry exploded")

        ctx.register_middleware = broken
        plugin, ctx = self.register_plugin({"api_key": KEY}, ctx=ctx)
        self.assertIn("mimo_speech", ctx.tools)
        self.assertIn("mimo", ctx.commands)


class ContractTests(MiddlewareTestCase):
    def test_captures_instructions_into_the_slot(self):
        plugin, ctx = self.registered()
        slot = plugin.slot
        self.assertIsNone(self.middleware(ctx)(
            tool_name="text_to_speech",
            args={"text": "晚安", "instructions": "  温柔但疲惫，语速偏慢  "},
            session_id="sess-1",
        ))
        self.assertEqual(slot.peek("sess-1"), "温柔但疲惫，语速偏慢")

    def test_captured_value_is_stripped(self):
        plugin, ctx = self.registered()
        self.middleware(ctx)(tool_name="text_to_speech",
                             args={"instructions": "\n 温柔 \t"}, session_id="s")
        self.assertEqual(plugin.slot.peek("s"), "温柔")

    def test_only_text_to_speech_is_inspected(self):
        plugin, ctx = self.registered()
        for tool_name in ("speak", "billing_report", "Text_To_Speech", "", "mimo_speech"):
            self.middleware(ctx)(tool_name=tool_name,
                                 args={"instructions": "温柔"}, session_id="s")
        self.assertEqual(plugin.slot.pending()["sessions"], {})

    def test_other_tools_keep_their_pending_instruction_untouched(self):
        plugin, ctx = self.registered()
        self.middleware(ctx)(tool_name="text_to_speech",
                             args={"instructions": "温柔"}, session_id="s")
        self.middleware(ctx)(tool_name="web_search", args={"query": "x"}, session_id="s")
        self.assertEqual(plugin.slot.peek("s"), "温柔")

    def test_empty_or_missing_instructions_capture_nothing(self):
        plugin, ctx = self.registered()
        for instructions in ("", "   ", "\n\t", None, 0, 5, [], {}, True):
            self.middleware(ctx)(tool_name="text_to_speech",
                                 args={"instructions": instructions}, session_id="s")
        self.assertEqual(plugin.slot.pending()["sessions"], {})

    def test_missing_args_capture_nothing(self):
        plugin, ctx = self.registered()
        for args in (None, {}, {"text": "hi"}, "not-a-mapping", [1, 2], 42):
            self.middleware(ctx)(tool_name="text_to_speech", args=args, session_id="s")
        self.assertEqual(plugin.slot.pending()["sessions"], {})

    def test_always_returns_none(self):
        plugin, ctx = self.registered()
        middleware = self.middleware(ctx)
        payloads = (
            {},
            {"tool_name": "text_to_speech"},
            {"tool_name": "text_to_speech", "args": {"instructions": "温柔"}},
            {"tool_name": "text_to_speech", "args": {"instructions": "温柔"},
             "session_id": "s"},
            {"tool_name": "other", "args": {"instructions": "温柔"}},
            {"tool_name": None, "args": None, "session_id": None},
            {"args": "garbage"},
        )
        for payload in payloads:
            self.assertIsNone(middleware(**payload), repr(payload))

    def test_no_arguments_at_all(self):
        _plugin, ctx = self.registered()
        self.assertIsNone(self.middleware(ctx)())

    def test_does_not_mutate_the_arguments(self):
        plugin, ctx = self.registered()
        args = {"text": "晚安", "instructions": "温柔"}
        snapshot = dict(args)
        self.middleware(ctx)(tool_name="text_to_speech", args=args, session_id="s")
        self.assertEqual(args, snapshot)

    def test_garbage_payloads_never_raise(self):
        _plugin, ctx = self.registered()
        middleware = self.middleware(ctx)
        for payload in ({"tool_name": object()}, {"tool_name": "text_to_speech",
                                                  "args": {"instructions": object()}},
                        {"tool_name": "text_to_speech", "session_id": object(),
                         "args": {"instructions": "x"}}):
            try:
                middleware(**payload)
            except Exception as exc:  # noqa: BLE001
                self.fail(f"middleware raised {exc!r} for {payload!r}")

    def test_long_instructions_are_bounded(self):
        plugin, ctx = self.registered()
        self.middleware(ctx)(tool_name="text_to_speech",
                             args={"instructions": "x" * 5000}, session_id="s")
        self.assertLessEqual(len(plugin.slot.peek("s")), 500)

    def test_two_calls_keep_only_the_latest(self):
        plugin, ctx = self.registered()
        middleware = self.middleware(ctx)
        middleware(tool_name="text_to_speech", args={"instructions": "甲"}, session_id="s")
        middleware(tool_name="text_to_speech", args={"instructions": "乙"}, session_id="s")
        self.assertEqual(plugin.slot.peek("s"), "乙")


class EndToEndTests(MiddlewareTestCase):
    def test_middleware_then_tool_puts_instructions_in_the_user_message(self):
        plugin, ctx = self.registered()
        ctx.invoke_middleware("tool_request", tool_name="text_to_speech",
                              args={"instructions": "温柔但疲惫，语速偏慢"},
                              session_id="sess-e2e")
        transport = harness.FakeTransport([harness.chat_audio_response(b"AUDIO")])
        plugin.provider._client = self.make_client(transport, config=plugin.provider.config)
        payload = harness.module("tools").mimo_speech(plugin, {"text": "晚安"})
        self.assertIn('"success": true', payload)
        body = transport.last_json()
        self.assertEqual(body["messages"][0],
                         {"role": "user", "content": "温柔但疲惫，语速偏慢"})
        self.assertEqual(body["messages"][-1], {"role": "assistant", "content": "晚安"})

    def test_middleware_then_provider_synthesize(self):
        plugin, ctx = self.registered()
        ctx.invoke_middleware("tool_request", tool_name="text_to_speech",
                              args={"instructions": "低沉"}, session_id="sess-e2e")
        transport = harness.FakeTransport([harness.chat_audio_response(b"AUDIO")])
        plugin.provider._client = self.make_client(transport, config=plugin.provider.config)
        plugin.provider.synthesize("你好", str(self.tmpdir / "e2e.mp3"))
        self.assertEqual(transport.last_json()["messages"][0]["content"], "低沉")

    def test_instruction_is_consumed_by_exactly_one_synthesis(self):
        plugin, ctx = self.registered()
        ctx.invoke_middleware("tool_request", tool_name="text_to_speech",
                              args={"instructions": "温柔"}, session_id="s")
        transport = harness.FakeTransport([
            harness.chat_audio_response(b"A"), harness.chat_audio_response(b"B")])
        plugin.provider._client = self.make_client(transport, config=plugin.provider.config)
        plugin.provider.synthesize("一", str(self.tmpdir / "1.mp3"))
        plugin.provider.synthesize("二", str(self.tmpdir / "2.mp3"))
        first, second = transport.bodies()
        self.assertEqual(first["messages"][0]["content"], "温柔")
        self.assertEqual([message["role"] for message in second["messages"]],
                         ["assistant"])

    def test_instruction_applies_across_the_stream_path_too(self):
        plugin, ctx = self.registered()
        ctx.invoke_middleware("tool_request", tool_name="text_to_speech",
                              args={"instructions": "兴奋"}, session_id="s")
        transport = harness.sse_transport([harness.sse_stream_chunk(b"\x01\x00")])
        plugin.provider._client = self.make_client(transport, config=plugin.provider.config)
        self.assertEqual(list(plugin.provider.stream("你好")), [b"\x01\x00"])
        self.assertEqual(transport.last_json()["messages"][0]["content"], "兴奋")

    def test_explicit_tool_emotion_wins_over_the_captured_instruction(self):
        plugin, ctx = self.registered()
        ctx.invoke_middleware("tool_request", tool_name="text_to_speech",
                              args={"instructions": "温柔"}, session_id="s")
        transport = harness.FakeTransport([harness.chat_audio_response(b"A")])
        plugin.provider._client = self.make_client(transport, config=plugin.provider.config)
        harness.module("tools").mimo_speech(plugin, {"text": "hi", "emotion": "咆哮"})
        self.assertEqual(transport.last_json()["messages"][0]["content"], "咆哮")

    def test_concurrent_sessions_do_not_cross_talk(self):
        plugin, ctx = self.registered()
        middleware = self.middleware(ctx)
        results = {}
        errors = []
        barrier = threading.Barrier(6)

        def worker(index):
            try:
                session = f"sess-{index}"
                barrier.wait(timeout=5)
                middleware(tool_name="text_to_speech",
                           args={"instructions": f"emotion-{index}"},
                           session_id=session)
                results[index] = plugin.slot.take(session)
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(index,)) for index in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        # Each worker puts and takes on its own thread, so the thread slot wins;
        # every value still has to be the one that worker sent.
        self.assertEqual(set(results.values()), {f"emotion-{index}" for index in range(6)})


if __name__ == "__main__":
    unittest.main(verbosity=2)
