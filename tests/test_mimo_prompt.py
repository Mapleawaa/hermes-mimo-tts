"""Prompt assembly tests — SPEC §6 (``prompt.py``).

Covers style-tag normalisation (full-width / half-width / square brackets,
duplicates, whitespace), ``build_assistant_text`` merge-vs-passthrough,
``build_emotion`` precedence and the lossless ``split_text`` guarantee.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mimo_harness as harness  # noqa: E402


class NormalizeStyleTagsTests(unittest.TestCase):
    def setUp(self):
        self.prompt = harness.module("prompt")

    def test_plain_list_is_preserved_in_order(self):
        tags = self.prompt.normalize_style_tags(["温柔", "开心", "粤语"])
        self.assertEqual(tags, ["温柔", "开心", "粤语"])

    def test_brackets_are_stripped(self):
        # Users (and the model) write tags with full-width, half-width or square
        # brackets; MiMo wants the bare words.
        tags = self.prompt.normalize_style_tags(["（温柔）", "(开心)", "[粤语]"])
        self.assertEqual(tags, ["温柔", "开心", "粤语"])

    def test_duplicates_are_removed_case_insensitively(self):
        tags = self.prompt.normalize_style_tags(["Mia", "mia", "  Mia  ", "温柔", "温柔"])
        self.assertEqual(tags, ["Mia", "温柔"])

    def test_empty_and_whitespace_entries_are_dropped(self):
        # SPEC §6: 去空 — blank entries must not produce an empty tag block.
        # (A ``None`` *inside* a list is stringified by the implementation; that
        # is not covered here because SPEC does not pin it.)
        self.assertEqual(
            self.prompt.normalize_style_tags(["", "   ", "\t", "温柔"]),
            ["温柔"],
        )

    def test_string_input_is_split_on_common_separators(self):
        self.assertEqual(
            self.prompt.normalize_style_tags("温柔,开心、粤语;唱歌 温柔"),
            ["温柔", "开心", "粤语", "唱歌"],
        )

    def test_internal_whitespace_is_collapsed(self):
        self.assertEqual(self.prompt.normalize_style_tags(["a   b"]), ["a b"])

    def test_tags_are_bounded_in_length(self):
        tags = self.prompt.normalize_style_tags(["x" * 200])
        self.assertEqual(len(tags), 1)
        self.assertLessEqual(len(tags[0]), 80)

    def test_unsupported_types_yield_empty_list(self):
        for value in (None, 42, {"a": 1}, object()):
            self.assertEqual(self.prompt.normalize_style_tags(value), [], repr(value))

    def test_set_input_does_not_crash(self):
        tags = self.prompt.normalize_style_tags({"温柔"})
        self.assertEqual(tags, ["温柔"])


class BuildAssistantTextTests(unittest.TestCase):
    def setUp(self):
        self.prompt = harness.module("prompt")

    def test_no_tags_returns_text_verbatim_including_user_tags(self):
        text = "（叹气）你好呀，今天有点累。"
        self.assertEqual(self.prompt.build_assistant_text(text), text)
        self.assertEqual(self.prompt.build_assistant_text(text, []), text)
        self.assertEqual(self.prompt.build_assistant_text(text, None), text)

    def test_tags_are_prefixed_in_full_width_parentheses(self):
        result = self.prompt.build_assistant_text("你好", ["温柔"])
        self.assertEqual(result, "（温柔）你好")

    def test_multiple_tags_share_one_bracket_pair(self):
        result = self.prompt.build_assistant_text("你好", ["温柔", "开心"])
        self.assertEqual(result, "（温柔 开心）你好")
        self.assertEqual(result.count("（"), 1)
        self.assertEqual(result.count("）"), 1)

    def test_existing_tag_is_merged_with_new_tags(self):
        result = self.prompt.build_assistant_text("（叹气）你好", ["温柔"])
        self.assertEqual(result, "（叹气 温柔）你好")
        # ...and a single tag block, never two.
        self.assertEqual(result.count("（"), 1)

    def test_existing_tag_duplicate_is_not_repeated_on_merge(self):
        result = self.prompt.build_assistant_text("（温柔）你好", ["温柔", "开心"])
        self.assertEqual(result, "（温柔 开心）你好")

    def test_half_width_and_square_leading_tags_are_recognised(self):
        self.assertEqual(self.prompt.build_assistant_text("(叹气)你好", ["温柔"]),
                         "（叹气 温柔）你好")
        self.assertEqual(self.prompt.build_assistant_text("[叹气]你好", ["温柔"]),
                         "（叹气 温柔）你好")

    def test_inline_tags_are_never_rewritten(self):
        body = "你好（叹气）我没事[笑声]"
        result = self.prompt.build_assistant_text(body, ["温柔"])
        self.assertEqual(result, "（温柔）你好（叹气）我没事[笑声]")

    def test_empty_text_with_tags(self):
        self.assertEqual(self.prompt.build_assistant_text("", ["温柔"]), "（温柔）")

    def test_leading_whitespace_before_tag_is_tolerated(self):
        result = self.prompt.build_assistant_text("  （叹气）你好", ["温柔"])
        self.assertEqual(result, "（叹气 温柔）你好")

    def test_blank_tags_do_not_add_brackets(self):
        self.assertEqual(self.prompt.build_assistant_text("你好", ["", "  "]), "你好")


class BuildEmotionTests(unittest.TestCase):
    def setUp(self):
        self.prompt = harness.module("prompt")

    def test_first_non_empty_candidate_wins(self):
        self.assertEqual(self.prompt.build_emotion("", None, "  温柔  ", "ignored"), "温柔")

    def test_all_empty_yields_empty_string(self):
        for candidates in ((), (None,), ("", "   "), (None, "", None)):
            self.assertEqual(self.prompt.build_emotion(*candidates), "")

    def test_result_is_stripped_and_bounded(self):
        self.assertEqual(self.prompt.build_emotion("  温柔但疲惫  "), "温柔但疲惫")
        self.assertEqual(len(self.prompt.build_emotion("x" * 900)), self.prompt.MAX_EMOTION_CHARS)

    def test_non_string_candidates_are_ignored(self):
        self.assertEqual(self.prompt.build_emotion(123, ["x"], "ok"), "ok")


class BuildMessagesTests(unittest.TestCase):
    def setUp(self):
        self.prompt = harness.module("prompt")

    def test_no_emotion_omits_the_user_message(self):
        messages = self.prompt.build_messages("你好")
        self.assertEqual(messages, [{"role": "assistant", "content": "你好"}])

    def test_emotion_becomes_the_user_message(self):
        messages = self.prompt.build_messages("你好", emotion="温柔但疲惫")
        self.assertEqual(messages[0], {"role": "user", "content": "温柔但疲惫"})
        self.assertEqual(messages[1], {"role": "assistant", "content": "你好"})

    def test_style_tags_land_in_the_assistant_message(self):
        messages = self.prompt.build_messages("你好", style_tags=["开心"])
        self.assertEqual(messages[-1]["content"], "（开心）你好")

    def test_voicedesign_always_has_a_user_message(self):
        # For -voicedesign the user message *is* the voice description and is
        # mandatory, even when it happens to be empty.
        messages = self.prompt.build_messages("你好", model=harness.VOICEDESIGN_MODEL)
        self.assertEqual(len(messages), 2)
        self.assertEqual(messages[0]["role"], "user")

    def test_default_model_constant(self):
        messages = self.prompt.build_messages("hi", model=harness.DEFAULT_MODEL)
        self.assertEqual(messages[-1], {"role": "assistant", "content": "hi"})


class SplitTextTests(unittest.TestCase):
    def setUp(self):
        self.prompt = harness.module("prompt")

    def test_short_text_is_one_chunk(self):
        self.assertEqual(self.prompt.split_text("你好", 10), ["你好"])

    def test_empty_text_yields_no_chunks(self):
        self.assertEqual(self.prompt.split_text("", 10), [])
        self.assertEqual(self.prompt.split_text(None, 10), [])

    def test_join_is_lossless_and_limit_respected(self):
        text = "第一句话。第二句话！第三句话？第四句；第五句…" * 30
        limit = 50
        chunks = self.prompt.split_text(text, limit)
        self.assertGreater(len(chunks), 1)
        self.assertEqual("".join(chunks), text)
        self.assertLessEqual(max(len(chunk) for chunk in chunks), limit)
        self.assertTrue(all(chunk for chunk in chunks))

    def test_unbroken_text_is_hard_cut(self):
        text = "a" * 205
        chunks = self.prompt.split_text(text, 50)
        self.assertEqual("".join(chunks), text)
        self.assertEqual([len(chunk) for chunk in chunks], [50, 50, 50, 50, 5])

    def test_sentence_boundaries_are_preferred(self):
        text = "第一句话。" + "第二句话。" * 20
        chunks = self.prompt.split_text(text, 30)
        self.assertTrue(all(len(chunk) <= 30 for chunk in chunks))
        self.assertEqual("".join(chunks), text)
        # At least some chunks end on a sentence terminator rather than mid-word.
        self.assertTrue(any(chunk.endswith("。") for chunk in chunks))

    def test_multiline_text_is_lossless(self):
        text = "\n".join(f"第{index}行内容" for index in range(50))
        chunks = self.prompt.split_text(text, 40)
        self.assertEqual("".join(chunks), text)
        self.assertLessEqual(max(len(chunk) for chunk in chunks), 40)

    def test_invalid_limit_falls_back_to_default(self):
        text = "x" * 900
        chunks = self.prompt.split_text(text, 0)
        self.assertGreater(len(chunks), 1)
        self.assertEqual("".join(chunks), text)
        self.assertLessEqual(max(len(chunk) for chunk in chunks), 800)

    def test_non_integer_limit_falls_back(self):
        chunks = self.prompt.split_text("x" * 900, "not-a-number")
        self.assertEqual("".join(chunks), "x" * 900)


if __name__ == "__main__":
    unittest.main(verbosity=2)
