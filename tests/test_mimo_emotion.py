"""Instruction-slot tests — SPEC §6 (``emotion.py``).

``EmotionSlot`` carries ``text_to_speech(instructions=...)`` from the
``tool_request`` middleware to the next synthesis.  The contract is:
thread-local first, then a TTL-bounded per-session map, single-use consumption,
and fail-open under any argument abuse.
"""

import os
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mimo_harness as harness  # noqa: E402


class SlotBasicsTests(harness.PluginTestCase):
    def test_put_then_take_returns_the_value(self):
        slot = self.make_slot()
        slot.put("sess-1", "温柔但疲惫")
        self.assertEqual(slot.take("sess-1"), "温柔但疲惫")

    def test_take_is_single_use(self):
        slot = self.make_slot()
        slot.put("s", "低沉")
        self.assertEqual(slot.take("s"), "低沉")
        self.assertEqual(slot.take("s"), "")

    def test_take_without_a_value_returns_empty_string(self):
        slot = self.make_slot()
        self.assertEqual(slot.take(), "")
        self.assertEqual(slot.take("nope"), "")

    def test_put_strips_and_ignores_blank_values(self):
        slot = self.make_slot()
        slot.put("s", "  温柔  ")
        self.assertEqual(slot.take("s"), "温柔")
        slot.put("s", "   ")
        self.assertEqual(slot.take("s"), "")

    def test_long_instructions_are_bounded(self):
        slot = self.make_slot()
        slot.put("s", "x" * 5000)
        self.assertLessEqual(len(slot.take("s")), 500)

    def test_peek_does_not_consume(self):
        slot = self.make_slot()
        slot.put("s", "温柔")
        self.assertEqual(slot.peek("s"), "温柔")
        self.assertEqual(slot.peek("s"), "温柔")
        self.assertEqual(slot.take("s"), "温柔")
        self.assertEqual(slot.peek("s"), "")

    def test_clear_drops_pending_values(self):
        slot = self.make_slot()
        slot.put("s", "温柔")
        slot.clear()
        self.assertEqual(slot.take("s"), "")

    def test_clear_for_one_session_only(self):
        slot = self.make_slot()
        slot.put("a", "甲")
        slot.put("b", "乙")
        slot.clear("a")
        self.assertEqual(slot.take("a"), "")
        # ``b`` was stored but ``take("a")`` pops only the thread slot, so peek
        # at ``b`` through a different thread to avoid the thread-local hit.
        self.assertEqual(slot.peek("b"), "乙")

    def test_pending_reports_state_without_consuming(self):
        slot = self.make_slot()
        self.assertEqual(slot.pending(), {"thread": False, "sessions": {}})
        slot.put("s", "温柔")
        pending = slot.pending()
        self.assertTrue(pending["thread"])
        self.assertIn("s", pending["sessions"])
        self.assertEqual(pending["sessions"]["s"], 2)
        self.assertEqual(slot.peek("s"), "温柔")

    def test_none_session_id_still_uses_the_thread_slot(self):
        slot = self.make_slot()
        slot.put(None, "温柔")
        self.assertEqual(slot.take(None), "温柔")
        self.assertEqual(slot.take(), "")


class SlotSessionFallbackTests(harness.PluginTestCase):
    def test_value_put_on_one_thread_is_visible_from_another(self):
        slot = self.make_slot()
        slot.put("sess-1", "温柔")
        seen = {}

        def worker():
            seen["value"] = slot.take("sess-1")

        thread = threading.Thread(target=worker)
        thread.start()
        thread.join()
        self.assertEqual(seen["value"], "温柔")

    def test_session_value_is_consumed_once(self):
        slot = self.make_slot()
        slot.put("sess-1", "温柔")
        results = []

        def worker():
            results.append(slot.take("sess-1"))

        for _ in range(2):
            thread = threading.Thread(target=worker)
            thread.start()
            thread.join()
        self.assertEqual(results, ["温柔", ""])

    def test_take_without_session_consumes_the_newest_session_value(self):
        slot = self.make_slot()
        slot.put("sess-1", "甲")
        slot.put("sess-2", "乙")
        seen = {}

        def worker():
            seen["value"] = slot.take()

        thread = threading.Thread(target=worker)
        thread.start()
        thread.join()
        self.assertEqual(seen["value"], "乙")

    def test_unknown_session_does_not_leak_another_sessions_value(self):
        slot = self.make_slot()
        slot.put("sess-1", "甲")
        seen = {}

        def worker():
            seen["value"] = slot.take("other-session")

        thread = threading.Thread(target=worker)
        thread.start()
        thread.join()
        self.assertEqual(seen["value"], "")
        # The original value survived.
        self.assertEqual(slot.peek("sess-1"), "甲")

    def test_thread_value_wins_over_session_map(self):
        slot = self.make_slot()
        slot.put("sess-1", "thread-value")
        self.assertEqual(slot.take("sess-1"), "thread-value")
        self.assertEqual(slot.peek("sess-1"), "")

    def test_many_sessions_are_bounded(self):
        slot = self.make_slot(max_sessions=4)
        for index in range(10):
            slot.put(f"sess-{index}", f"value-{index}")
        pending = slot.pending()
        self.assertLessEqual(len(pending["sessions"]), 4)


class SlotTtlTests(harness.PluginTestCase):
    def test_session_entry_expires(self):
        clock = harness.FakeClock()
        slot = self.make_slot(ttl=10, clock=clock.monotonic)
        slot.put("s", "温柔")
        self.assertEqual(slot.peek("s"), "温柔")
        clock.advance(11)
        seen = {}

        def worker():
            seen["value"] = slot.take("s")

        thread = threading.Thread(target=worker)
        thread.start()
        thread.join()
        self.assertEqual(seen["value"], "")

    def test_peek_drops_an_expired_entry(self):
        clock = harness.FakeClock()
        slot = self.make_slot(ttl=5, clock=clock.monotonic)
        slot.put("s", "温柔")
        clock.advance(6)
        self.assertEqual(slot.peek("s"), "")

    def test_pending_ignores_expired_entries(self):
        clock = harness.FakeClock()
        slot = self.make_slot(ttl=5, clock=clock.monotonic)
        slot.put("s", "温柔")
        clock.advance(6)
        self.assertEqual(slot.pending()["sessions"], {})

    def test_value_within_ttl_survives(self):
        clock = harness.FakeClock()
        slot = self.make_slot(ttl=10, clock=clock.monotonic)
        slot.put("s", "温柔")
        clock.advance(9)
        self.assertEqual(slot.peek("s"), "温柔")

    def test_per_call_ttl_overrides_the_default(self):
        clock = harness.FakeClock()
        slot = self.make_slot(ttl=600, clock=clock.monotonic)
        slot.put("s", "温柔", ttl=2)
        clock.advance(3)
        self.assertEqual(slot.peek("s"), "")
        seen = {}

        def worker():
            seen["value"] = slot.take("s")

        thread = threading.Thread(target=worker)
        thread.start()
        thread.join()
        self.assertEqual(seen["value"], "")

    def test_thread_slot_also_honours_the_per_call_ttl(self):
        clock = harness.FakeClock()
        slot = self.make_slot(ttl=600, clock=clock.monotonic)
        slot.put(None, "温柔", ttl=1)
        clock.advance(2)
        self.assertEqual(slot.take(), "")

    def test_default_ttl_is_ten_minutes(self):
        self.assertEqual(harness.module("emotion").DEFAULT_TTL_SECONDS, 600)


class SlotConcurrencyTests(harness.PluginTestCase):
    def test_eight_threads_do_not_cross_talk(self):
        slot = self.make_slot()
        results = {}
        errors = []
        barrier = threading.Barrier(8)

        def worker(index):
            try:
                barrier.wait(timeout=5)
                value = f"emotion-{index}"
                slot.put(f"sess-{index}", value)
                results[index] = slot.take(f"sess-{index}")
            except Exception as exc:  # noqa: BLE001 - reported below
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(index,)) for index in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(results, {index: f"emotion-{index}" for index in range(8)})

    def test_repeated_thread_local_put_take_is_isolated(self):
        slot = self.make_slot()
        errors = []

        def worker(index):
            try:
                for _ in range(10):
                    slot.put(None, f"v{index}")
                    self.assertEqual(slot.take(), f"v{index}")
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(index,)) for index in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])


class SlotFailOpenTests(harness.PluginTestCase):
    def test_garbage_arguments_never_raise(self):
        slot = self.make_slot()
        for session_id in (None, "", 0, [], {}, object()):
            slot.put(session_id, "温柔")
            self.assertIsInstance(slot.take(session_id), str)
            self.assertIsInstance(slot.peek(session_id), str)
            self.assertIsInstance(slot.pending(), dict)
            slot.clear(session_id)
        for text in (None, "", 0, [], {}, object(), b"bytes"):
            slot.put("s", text)
            self.assertIsInstance(slot.take("s"), str)

    def test_all_four_methods_are_total_with_a_broken_clock(self):
        # SPEC §6: ``take``/``peek``/``pending``/``clear`` are all fail-open, with
        # ``/mimo status`` (which calls ``pending``) rendering even then.
        slot = self.make_slot()
        slot.put("s", "温柔")

        def broken_clock():
            raise RuntimeError("boom")

        slot._clock = broken_clock  # noqa: SLF001 - simulate a failing clock
        self.assertEqual(slot.peek("s"), "")
        self.assertEqual(slot.pending(), {"thread": False, "sessions": {}})
        self.assertIsInstance(slot.take("s"), str)
        slot.clear()
        self.assertIsInstance(slot.pending(), dict)

    def test_put_survives_a_broken_clock(self):
        # ``put`` must not raise either; a half-failed put may still leave the
        # thread value behind, which is fine as long as nothing propagates.
        def broken_clock():
            raise RuntimeError("boom")

        slot = self.make_slot(clock=broken_clock)
        slot.put("s", "温柔")  # must not raise
        self.assertIsInstance(slot.peek("s"), str)
        self.assertIsInstance(slot.take("s"), str)

    def test_take_and_peek_are_total_for_every_session_shape(self):
        def broken_clock():
            raise RuntimeError("boom")

        slot = self.make_slot(clock=broken_clock)
        for session_id in (None, "", "s", 0, []):
            self.assertIsInstance(slot.take(session_id), str, repr(session_id))
            self.assertIsInstance(slot.peek(session_id), str, repr(session_id))

    def test_pending_is_total_with_a_poisoned_session_entry(self):
        # A stored entry whose lifetime is not a number must not break the
        # diagnostics call either.
        slot = self.make_slot()
        slot._sessions["bad"] = ("value", 0.0, object())  # noqa: SLF001
        self.assertIsInstance(slot.pending(), dict)


class ProcessWideSlotTests(harness.PluginTestCase):
    def test_package_exposes_a_process_wide_slot(self):
        emotion_mod = harness.module("emotion")
        self.assertIsInstance(emotion_mod.SLOT, emotion_mod.EmotionSlot)

    def test_default_ttl_constant_matches_spec(self):
        emotion_mod = harness.module("emotion")
        self.assertEqual(emotion_mod.EmotionSlot()._ttl, 600.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
