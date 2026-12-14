"""Plugin wiring tests — SPEC §3/§4/§7 (``__init__.py``, ``plugin.py``, ``config.py``).

Covers the ``register(ctx)`` entry point, the runtime assembly object, the
documented ``Config`` surface (including ``save_to_hermes_config``) and the
fail-open behaviour required on Hermes builds that lack one of the registration
surfaces.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mimo_harness as harness  # noqa: E402

KEY = "plugin-test-key"


class PackageApiTests(harness.PluginTestCase):
    def test_package_exposes_the_documented_public_api(self):
        pkg = harness.load_plugin()
        for name in ("register", "get_plugin", "MimoTtsPlugin", "Config",
                     "DEFAULTS", "MimoClient", "MimoTTSProvider", "EmotionSlot"):
            self.assertTrue(hasattr(pkg, name), name)
        self.assertTrue(callable(pkg.register))
        self.assertTrue(callable(pkg.get_plugin))

    def test_package_has_a_version(self):
        pkg = harness.load_plugin()
        self.assertIsInstance(pkg.__version__, str)
        self.assertTrue(pkg.__version__.strip())

    def test_all_plugin_modules_import_under_the_package_name(self):
        harness.load_plugin()
        for name in ("paths", "config", "client", "prompt", "provider", "emotion",
                     "tools", "schemas", "commands", "plugin", "voices"):
            self.assertIsNotNone(harness.module(name), name)

    def test_relative_imports_are_used(self):
        # The directory keeps a hyphen in its name, so absolute self-imports can
        # never work: the package must be loaded as ``mimo_tts_pkg``.
        pkg = harness.load_plugin()
        self.assertEqual(pkg.__name__, harness.PLUGIN_PACKAGE)
        self.assertTrue(hasattr(pkg, "__path__"))

    def test_get_plugin_is_none_before_register(self):
        pkg = harness.load_plugin()
        pkg.get_plugin.__globals__  # noqa: B018 - touch for coverage clarity
        plugin_mod = harness.module("plugin")
        previous = plugin_mod._PLUGIN  # noqa: SLF001
        plugin_mod._PLUGIN = None  # noqa: SLF001
        try:
            self.assertIsNone(pkg.get_plugin())
        finally:
            plugin_mod._PLUGIN = previous  # noqa: SLF001

    def test_agent_stub_is_installed_by_the_harness(self):
        # The plugin imports ``agent.tts_provider`` at module import time; the
        # harness must provide it so the import path is exercised for real.
        self.assertIsNotNone(harness.get_tts_provider_base())
        self.assertTrue(harness.module("provider").PROVIDER_BASE_AVAILABLE)


class RegisterTests(harness.PluginTestCase):
    def test_register_registers_every_surface(self):
        plugin, ctx = self.register_plugin({"api_key": KEY})
        self.assertEqual(len(ctx.tts_providers), 1)
        self.assertIn("mimo_speech", ctx.tools)
        self.assertIn("mimo", ctx.commands)
        self.assertIn("tool_request", ctx.middleware)
        self.assertEqual(ctx.errors, [])

    def test_registered_provider_is_the_plugin_provider(self):
        plugin, ctx = self.register_plugin({"api_key": KEY})
        self.assertIs(ctx.tts_providers[0], plugin.provider)
        self.assertEqual(ctx.tts_providers[0].name, "mimo")

    def test_registered_provider_is_a_tts_provider_subclass(self):
        _plugin, ctx = self.register_plugin({"api_key": KEY})
        self.assertIsInstance(ctx.tts_providers[0], harness.get_tts_provider_base())

    def test_get_plugin_returns_the_registered_instance(self):
        plugin, ctx = self.register_plugin({"api_key": KEY})
        self.assertIs(harness.load_plugin().get_plugin(), plugin)

    def test_register_is_idempotent_enough_for_a_second_load(self):
        first, ctx_one = self.register_plugin({"api_key": KEY})
        second, ctx_two = self.register_plugin({"api_key": KEY})
        self.assertIsNot(first, second)
        self.assertEqual(len(ctx_two.tts_providers), 1)
        self.assertIn("mimo_speech", ctx_two.tools)

    def test_config_comes_from_ctx_get_config(self):
        plugin, ctx = self.register_plugin(
            {"voice": "茉莉", "emotion": "温柔", "timeout": 30})
        self.assertEqual(plugin.config.voice, "茉莉")
        self.assertEqual(plugin.config.emotion, "温柔")
        self.assertEqual(plugin.config.timeout, 30)

    def test_config_key_is_folded_in_from_the_environment(self):
        os.environ["MIMO_API_KEY"] = "env-key"
        plugin, ctx = self.register_plugin({})
        self.assertEqual(plugin.config.api_key(), "env-key")
        self.assertTrue(plugin.provider.is_available())

    def test_register_never_raises_without_a_key(self):
        plugin, ctx = self.register_plugin({})
        self.assertIn("mimo_speech", ctx.tools)
        self.assertFalse(plugin.provider.is_available())

    def test_register_survives_register_tts_provider_raising(self):
        ctx = harness.make_ctx({"api_key": KEY})

        def broken(provider):
            raise RuntimeError("provider registry exploded")

        ctx.register_tts_provider = broken
        plugin, ctx = self.register_plugin({"api_key": KEY}, ctx=ctx)
        self.assertIn("mimo_speech", ctx.tools)
        self.assertIn("mimo", ctx.commands)

    def test_register_survives_register_tool_raising(self):
        ctx = harness.make_ctx({"api_key": KEY})

        def broken(**kwargs):
            raise RuntimeError("tool registry exploded")

        ctx.register_tool = broken
        plugin, ctx = self.register_plugin({"api_key": KEY}, ctx=ctx)
        self.assertIn("mimo", ctx.commands)
        self.assertTrue(ctx.tts_providers)

    def test_register_survives_register_command_raising(self):
        ctx = harness.make_ctx({"api_key": KEY})

        def broken(*args, **kwargs):
            raise RuntimeError("command registry exploded")

        ctx.register_command = broken
        plugin, ctx = self.register_plugin({"api_key": KEY}, ctx=ctx)
        self.assertIn("mimo_speech", ctx.tools)
        self.assertTrue(ctx.tts_providers)

    def test_register_on_a_ctx_without_tts_provider_surface(self):
        ctx = harness.make_ctx({"api_key": KEY}, with_tts_provider=False)
        plugin, ctx = self.register_plugin({"api_key": KEY}, ctx=ctx)
        self.assertEqual(ctx.tts_providers, [])
        self.assertIn("mimo_speech", ctx.tools)
        self.assertIn("mimo", ctx.commands)
        self.assertIn("tool_request", ctx.middleware)


class RuntimeAssemblyTests(harness.PluginTestCase):
    def test_status_snapshot_shape(self):
        plugin = self.make_runtime_plugin({"api_key": KEY},
                                          transport=harness.FakeTransport([]))
        status = plugin.status()
        for key in ("enabled", "available", "model", "voice", "format", "emotion",
                    "style_tags", "max_text_length", "voice_compatible",
                    "streams_pcm", "base_url", "audio_dir"):
            self.assertIn(key, status)
        self.assertIs(status["enabled"], True)
        self.assertIs(status["available"], True)
        self.assertEqual(status["model"], harness.DEFAULT_MODEL)
        self.assertTrue(str(status["audio_dir"]).startswith(str(self.data_dir)))

    def test_status_is_available_false_without_a_key(self):
        plugin = self.make_runtime_plugin({}, transport=harness.FakeTransport([]))
        self.assertIs(plugin.status()["available"], False)

    def test_speak_helper_delegates_to_the_tool(self):
        transport = harness.FakeTransport([harness.chat_audio_response(b"A")])
        plugin = self.make_runtime_plugin({"api_key": KEY}, transport=transport)
        payload = plugin.speak("你好")
        self.assertIn('"success": true', payload)

    def test_configured_provider_is_offline_and_returns_a_string(self):
        plugin = self.make_runtime_plugin({"api_key": KEY},
                                          transport=harness.FakeTransport([]))
        self.assertIsInstance(plugin.configured_provider(), str)

    def test_reload_config_refreshes_the_provider(self):
        transport = harness.FakeTransport([])
        plugin = self.make_runtime_plugin({"api_key": KEY, "voice": "冰糖"},
                                          transport=transport)
        self.assertEqual(plugin.provider.voice_compatible, plugin.config.voice_compatible)
        plugin.reload_config()
        self.assertIsInstance(plugin.reload_config().voice, str)

    def test_create_plugin_publishes_the_singleton(self):
        plugin_mod = harness.module("plugin")
        created = plugin_mod.create_plugin(None)
        try:
            self.assertIs(plugin_mod.get_plugin(), created)
            self.assertIs(harness.load_plugin().get_plugin(), created)
        finally:
            plugin_mod._PLUGIN = None  # noqa: SLF001


class ConfigTests(harness.PluginTestCase):
    def config_module(self):
        return harness.module("config")

    def test_defaults_match_the_spec(self):
        defaults = self.config_module().DEFAULTS
        expected = {
            "enabled": True, "api_key": "", "base_url": harness.DEFAULT_BASE_URL,
            "model": harness.DEFAULT_MODEL, "voice": "mimo_default", "format": "mp3",
            "max_text_length": 800, "timeout": 120, "retries": 1, "emotion": "",
            "style_tags": [], "voice_design": "", "voice_sample": "",
            "optimize_text_preview": False, "voice_compatible": True,
            "streams_pcm": True, "log_requests": False,
        }
        for key, value in expected.items():
            self.assertEqual(defaults[key], value, key)

    def test_default_config_values(self):
        config = self.make_config()
        self.assertIs(config.enabled, True)
        self.assertEqual(config.model, harness.DEFAULT_MODEL)
        self.assertEqual(config.voice, "mimo_default")
        self.assertEqual(config.format, "mp3")
        self.assertEqual(config.max_text_length, 800)
        self.assertEqual(config.timeout, 120)
        self.assertEqual(config.retries, 1)
        self.assertEqual(config.emotion, "")
        self.assertEqual(config.style_tags, [])
        self.assertIs(config.voice_compatible, True)
        self.assertIs(config.streams_pcm, True)

    def test_get_supports_dotted_paths(self):
        config = self.make_config()
        self.assertEqual(config.get("model"), harness.DEFAULT_MODEL)
        self.assertEqual(config.get("nope", "fallback"), "fallback")
        self.assertEqual(config.get("nope.deeper", 1), 1)

    def test_overrides_win(self):
        config = self.make_config({"voice": "苏打", "retries": 3})
        self.assertEqual(config.voice, "苏打")
        self.assertEqual(config.retries, 3)

    def test_model_and_format_fall_back_on_invalid_values(self):
        config = self.make_config({"model": "gpt-4o-mini", "format": "ogg"})
        self.assertEqual(config.model, harness.DEFAULT_MODEL)
        self.assertEqual(config.format, "mp3")

    def test_typed_coercion(self):
        config = self.make_config({"enabled": "false", "max_text_length": "0",
                                   "timeout": "abc", "retries": "-2",
                                   "voice_compatible": "no", "streams_pcm": 0})
        self.assertIs(config.enabled, False)
        self.assertEqual(config.max_text_length, 800)  # invalid -> default
        self.assertEqual(config.timeout, 120)
        self.assertEqual(config.retries, 0)
        self.assertIs(config.voice_compatible, False)
        self.assertIs(config.streams_pcm, False)

    def test_style_tags_accept_a_string(self):
        self.assertEqual(self.make_config({"style_tags": "温柔,开心"}).style_tags,
                         ["温柔", "开心"])
        self.assertEqual(self.make_config({"style_tags": "温柔，开心"}).style_tags,
                         ["温柔", "开心"])

    def test_api_key_precedence(self):
        self.assertEqual(self.make_config({"api_key": "cfg"}).api_key(), "cfg")
        os.environ["XIAOMI_API_KEY"] = "xiaomi"
        self.assertEqual(self.make_config().api_key(), "xiaomi")
        os.environ["MIMO_API_KEY"] = "mimo"
        self.assertEqual(self.make_config().api_key(), "mimo")

    def test_api_key_uses_get_secret_when_provided(self):
        seen = []

        def get_secret(name, default=None):
            seen.append(name)
            return "from-secret" if name == "MIMO_API_KEY" else default

        self.assertEqual(self.make_config().api_key(get_secret), "from-secret")
        self.assertIn("MIMO_API_KEY", seen)

    def test_api_key_survives_a_broken_get_secret(self):
        def broken(name, default=None):
            raise RuntimeError("secret scope exploded")

        self.assertEqual(self.make_config().api_key(broken), "")

    def test_with_values_returns_a_new_config(self):
        config = self.make_config()
        updated = config.with_values(voice="Mia")
        self.assertEqual(updated.voice, "Mia")
        self.assertEqual(config.voice, "mimo_default")
        self.assertIsNot(updated, config)

    def test_to_dict_is_a_copy(self):
        config = self.make_config()
        snapshot = config.to_dict()
        snapshot["voice"] = "mutated"
        self.assertEqual(config.voice, "mimo_default")

    def test_build_config_reads_tts_mimo_section(self):
        with harness.FakeHermesConfig(
                {"tts": {"provider": "mimo", "mimo": {"voice": "冰糖", "retries": 4}}}):
            config = self.config_module().build_config()
            provider = self.config_module().configured_provider()
        self.assertEqual(config.voice, "冰糖")
        self.assertEqual(config.retries, 4)
        self.assertEqual(provider, "mimo")

    def test_build_config_reads_plugin_settings_from_ctx(self):
        ctx = harness.FakeCtx({"voice": "茉莉", "timeout": 30, "emotion": "温柔"})
        with harness.FakeHermesConfig({"tts": {"mimo": {"voice": "冰糖", "timeout": 9}}}):
            config = self.config_module().build_config(get_config=ctx.get_config)
        self.assertEqual(config.voice, "茉莉")  # plugin settings win over tts.mimo
        self.assertEqual(config.timeout, 30)
        self.assertEqual(config.emotion, "温柔")

    def test_build_config_without_hermes_uses_defaults(self):
        config = self.config_module().build_config()
        self.assertEqual(config.model, harness.DEFAULT_MODEL)

    def test_build_config_survives_a_raising_get_config(self):
        def broken(*args, **kwargs):
            raise RuntimeError("config exploded")

        config = self.config_module().build_config(get_config=broken)
        self.assertEqual(config.model, harness.DEFAULT_MODEL)

    def test_settable_keys_cover_every_default(self):
        config_mod = self.config_module()
        missing = set(config_mod.DEFAULTS) - set(config_mod.SETTABLE_KEYS)
        self.assertEqual(missing, set())


class PersistenceTests(harness.PluginTestCase):
    def test_save_to_hermes_config_writes_tts_mimo_section(self):
        config = self.make_config()
        with harness.FakeHermesConfig({"tts": {"mimo": {"voice": "old"}}}) as fake:
            self.assertIs(config.save_to_hermes_config(voice="冰糖"), True)
        self.assertEqual(fake.tts_section(), {"voice": "冰糖"})
        self.assertEqual(fake.merge_flags, [True])

    def test_save_preserves_unrelated_config(self):
        config = self.make_config()
        initial = {"tts": {"provider": "mimo", "mimo": {}}, "other": {"x": 1}}
        with harness.FakeHermesConfig(initial) as fake:
            config.save_to_hermes_config(format="wav")
        self.assertEqual(fake.saves[-1]["other"], {"x": 1})
        self.assertEqual(fake.saves[-1]["tts"]["provider"], "mimo")
        self.assertEqual(fake.saves[-1]["tts"]["mimo"], {"format": "wav"})

    def test_save_creates_missing_sections(self):
        config = self.make_config()
        with harness.FakeHermesConfig({}) as fake:
            self.assertIs(config.save_to_hermes_config(voice="Mia"), True)
        self.assertEqual(fake.tts_section(), {"voice": "Mia"})

    def test_save_without_changes_is_a_noop_success(self):
        config = self.make_config()
        with harness.FakeHermesConfig({}) as fake:
            self.assertIs(config.save_to_hermes_config(), True)
        self.assertEqual(fake.saves, [])

    def test_save_returns_false_without_hermes(self):
        self.assertIs(self.make_config().save_to_hermes_config(voice="Mia"), False)

    def test_save_returns_false_when_the_writer_raises(self):
        config = self.make_config()

        class Broken(harness.FakeHermesConfig):
            def save_config(self, current, **kwargs):
                raise RuntimeError("disk full")

        with Broken({}):
            self.assertIs(config.save_to_hermes_config(voice="Mia"), False)

    def test_plugin_save_settings_delegates_to_config(self):
        plugin = self.make_runtime_plugin({"api_key": KEY},
                                          transport=harness.FakeTransport([]))
        calls = []
        plugin.config.save_to_hermes_config = lambda **changes: calls.append(changes) or True
        self.assertIs(plugin.save_settings(voice="冰糖"), True)
        self.assertEqual(calls, [{"voice": "冰糖"}])

    def test_plugin_save_settings_without_changes(self):
        plugin = self.make_runtime_plugin({"api_key": KEY},
                                          transport=harness.FakeTransport([]))
        self.assertIs(plugin.save_settings(), True)


class PathsTests(harness.PluginTestCase):
    def paths_module(self):
        return harness.module("paths")

    def test_data_dir_honours_the_env_override(self):
        self.assertEqual(self.paths_module().data_dir(), self.data_dir)

    def test_audio_dir_is_created_under_the_data_dir(self):
        audio = self.paths_module().audio_dir()
        self.assertTrue(audio.is_dir())
        self.assertEqual(audio.parent, self.data_dir)

    def test_audio_path_names_are_unique_and_prefixed(self):
        paths = []
        for _ in range(5):
            path = self.paths_module().audio_path("mp3")
            paths.append(path)
        self.assertEqual(len(set(paths)), 5)
        for path in paths:
            self.assertTrue(path.name.startswith("mimo_"))
            self.assertEqual(path.suffix, ".mp3")
            self.assertEqual(path.parent, self.paths_module().audio_dir())

    def test_data_dir_never_points_at_the_install_tree(self):
        data_dir = self.paths_module().data_dir()
        self.assertNotEqual(data_dir, harness.PLUGIN_DIR)
        self.assertNotIn("mimo-tts", data_dir.parts)


if __name__ == "__main__":
    unittest.main(verbosity=2)
