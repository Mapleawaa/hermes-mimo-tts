"""Packaging + import-contract tests — SPEC §3/§10 (``plugin.yaml``, stdlib only).

``plugin.yaml`` is parsed with the tiny purpose-built reader in ``mimo_harness``
because PyYAML is a third-party dependency and the whole point of this suite is
that both the plugin and its tests stay stdlib-only.
"""

import ast
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mimo_harness as harness  # noqa: E402

MANIFEST = harness.PLUGIN_DIR / "plugin.yaml"

#: Fields the production Hermes build (v0.22.2) recognises in a manifest.
KNOWN_MANIFEST_FIELDS = frozenset({
    "name", "version", "description", "author", "license", "homepage", "tags",
    "provides_tools", "provides_hooks", "provides_middleware", "config_schema",
    "optional_env", "requires_hermes", "python_runtime",
})


class ManifestTests(unittest.TestCase):
    def setUp(self):
        self.text = harness.read_manifest()

    def test_name_and_version(self):
        self.assertEqual(harness.manifest_scalar(self.text, "name"), harness.PLUGIN_ID)
        version = harness.manifest_scalar(self.text, "version")
        self.assertIsNotNone(version)
        self.assertTrue(version.strip())

    def test_provides_tools_is_exactly_mimo_speech(self):
        self.assertEqual(harness.manifest_list(self.text, "provides_tools"),
                         ["mimo_speech"])

    def test_provides_middleware_is_exactly_tool_request(self):
        self.assertEqual(harness.manifest_list(self.text, "provides_middleware"),
                         ["tool_request"])

    def test_no_hooks_are_declared(self):
        self.assertEqual(harness.manifest_list(self.text, "provides_hooks"), [])

    def test_manifest_omits_manifest_version(self):
        # On the production Hermes build (v0.22.2) bumping to manifest_version 2
        # turns the unknown-field diagnostic into a WARNING on every load.
        self.assertNotIn("manifest_version", self.text)

    def test_every_declared_field_is_known_to_hermes(self):
        declared = []
        for line in self.text.splitlines():
            if line and not line.startswith((" ", "\t", "#", "-")):
                key = line.split(":", 1)[0].strip()
                if key:
                    declared.append(key)
        unknown = sorted(set(declared) - KNOWN_MANIFEST_FIELDS)
        self.assertEqual(unknown, [], f"unknown manifest field(s): {unknown}")

    def test_optional_env_declares_the_api_key(self):
        block = "\n".join(harness.manifest_block(self.text, "optional_env"))
        self.assertIn("MIMO_API_KEY", block)
        self.assertIn("XIAOMI_API_KEY", block)

    def test_config_schema_exposes_every_default(self):
        schema_keys = set(harness.manifest_section_keys(self.text, "config_schema"))
        defaults = set(harness.module("config").DEFAULTS)
        missing = sorted(defaults - schema_keys)
        self.assertEqual(missing, [], f"config_schema is missing {missing}")

    def test_config_schema_declares_the_documented_choices(self):
        block = "\n".join(harness.manifest_block(self.text, "config_schema"))
        for model in harness.MODELS:
            self.assertIn(model, block)
        for fmt in ("mp3", "wav", "pcm16"):
            self.assertIn(fmt, block)

    def test_config_schema_documents_the_voice_field(self):
        # SPEC §4 does not pin the voice catalogue into config_schema (it is a
        # free-form string, since voiceclone takes a local path); the presets are
        # exposed through the provider and ``/mimo voices`` instead.
        block = "\n".join(harness.manifest_block(self.text, "config_schema"))
        self.assertIn("voice:", block)
        self.assertIn("mimo_default", block)

    def test_description_and_tags_are_present(self):
        self.assertTrue(harness.manifest_scalar(self.text, "description"))
        tags = harness.manifest_scalar(self.text, "tags")
        self.assertTrue(tags)
        self.assertIn("tts", tags)


class PackageParityTests(harness.PluginTestCase):
    """The manifest must mirror what ``register(ctx)`` actually registers."""

    def setUp(self):
        super().setUp()
        self.text = harness.read_manifest()
        self.plugin, self.ctx = self.register_plugin({"api_key": "parity-key"})

    def test_declared_tools_match_registration(self):
        self.assertEqual(set(harness.manifest_list(self.text, "provides_tools")),
                         set(self.ctx.tools))

    def test_declared_middleware_matches_registration(self):
        self.assertEqual(set(harness.manifest_list(self.text, "provides_middleware")),
                         set(self.ctx.middleware))

    def test_declared_hooks_match_registration(self):
        self.assertEqual(set(harness.manifest_list(self.text, "provides_hooks")),
                         set(self.ctx.hooks))

    def test_registered_provider_name_is_not_a_builtin(self):
        self.assertEqual(len(self.ctx.tts_providers), 1)
        self.assertEqual(self.ctx.tts_providers[0].name, harness.PROVIDER_NAME)
        self.assertNotIn(self.ctx.tts_providers[0].name,
                         harness.BUILTIN_PROVIDER_NAMES)

    def test_registered_provider_name_is_mimo(self):
        self.assertEqual(self.ctx.tts_providers[0].name, "mimo")

    def test_registered_tool_schema_name_matches_the_tool(self):
        schema = self.ctx.tools["mimo_speech"]["schema"]
        self.assertEqual(schema["name"], "mimo_speech")

    def test_plugin_does_not_write_its_own_manifest(self):
        before = MANIFEST.stat().st_mtime_ns
        harness.load_plugin()
        self.register_plugin({"api_key": "parity-key"})
        self.assertEqual(MANIFEST.stat().st_mtime_ns, before)

    def test_plugin_does_not_write_into_the_install_directory(self):
        before = {path.name for path in harness.PLUGIN_DIR.iterdir()}
        self.register_plugin({"api_key": "parity-key"})
        harness.module("tools").mimo_speech(
            self.make_runtime_plugin({"api_key": "parity-key"},
                                     transport=harness.FakeTransport(
                                         [harness.chat_audio_response(b"A")])),
            {"text": "你好"},
        )
        after = {path.name for path in harness.PLUGIN_DIR.iterdir()}
        self.assertEqual(before, after)


class StdlibOnlyTests(unittest.TestCase):
    """SPEC §3: the plugin must not depend on any third-party package."""

    #: Hermes' own modules, imported behind try/except and optional at runtime.
    HERMES_MODULES = frozenset({"agent", "plugins", "hermes_cli"})

    def _audit(self, path: Path) -> list[str]:
        allowed = set(getattr(sys, "stdlib_module_names", ()))
        local = {module.stem for module in harness.PLUGIN_DIR.glob("*.py")}
        offenders: list[str] = []
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    if root not in allowed and root not in local | self.HERMES_MODULES:
                        offenders.append(f"{path.name}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                if node.level and node.level > 0:
                    continue  # relative import within the package
                root = (node.module or "").split(".")[0]
                if not root:
                    continue
                if root not in allowed and root not in local | self.HERMES_MODULES:
                    offenders.append(f"{path.name}: from {node.module} import ...")
        return offenders

    def test_plugin_modules_import_only_stdlib(self):
        offenders: list[str] = []
        for path in sorted(harness.PLUGIN_DIR.glob("*.py")):
            offenders.extend(self._audit(path))
        self.assertEqual(offenders, [], "\n".join(offenders))

    def test_harness_imports_only_stdlib(self):
        path = Path(__file__).resolve().parent / "mimo_harness.py"
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        allowed = set(getattr(sys, "stdlib_module_names", ()))
        offenders = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    if root not in allowed:
                        offenders.append(alias.name)
            elif isinstance(node, ast.ImportFrom) and not node.level:
                root = (node.module or "").split(".")[0]
                if root and root not in allowed:
                    offenders.append(node.module)
        self.assertEqual(offenders, [])

    def test_test_modules_import_only_stdlib(self):
        allowed = set(getattr(sys, "stdlib_module_names", ()))
        harness_modules = {"mimo_harness"}
        offenders = []
        for path in sorted(Path(__file__).resolve().parent.glob("test_mimo_*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        root = alias.name.split(".")[0]
                        if root not in allowed and root not in harness_modules:
                            offenders.append(f"{path.name}: import {alias.name}")
                elif isinstance(node, ast.ImportFrom) and not node.level:
                    root = (node.module or "").split(".")[0]
                    if root and root not in allowed and root not in harness_modules:
                        offenders.append(f"{path.name}: from {node.module}")
        self.assertEqual(offenders, [], "\n".join(offenders))

    def test_no_third_party_import_anywhere_in_the_plugin(self):
        forbidden = ("requests", "httpx", "aiohttp", "yaml", "pydantic", "numpy",
                     "pytest", "pydub", "openai", "pydantic_settings")
        offenders = []
        for path in sorted(harness.PLUGIN_DIR.glob("*.py")):
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(path))
            importlib_names = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    importlib_names.update(alias.name.split(".")[0] for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and not node.level:
                    importlib_names.add((node.module or "").split(".")[0])
            for name in forbidden:
                if name in importlib_names:
                    offenders.append(f"{path.name}: {name}")
        self.assertEqual(offenders, [])


class HarnessContractTests(unittest.TestCase):
    """The harness itself must enforce the shape SPEC §10 asks for."""

    def test_fake_ctx_records_every_registration_surface(self):
        ctx = harness.FakeCtx({"a": {"b": 1}}, secrets={"MIMO_API_KEY": "ctx-key"})
        self.assertEqual(ctx.get_config("a.b"), 1)
        self.assertEqual(ctx.get_config("a.c", "dflt"), "dflt")
        self.assertEqual(ctx.get_secret("MIMO_API_KEY"), "ctx-key")
        self.assertEqual(ctx.secret_requests, ["MIMO_API_KEY"])

        def handler(*args, **kwargs):
            return None

        ctx.register_hook("pre_llm_call", handler)
        ctx.register_command("x", handler, description="d")
        ctx.register_tool(name="t", toolset="tts", schema={"name": "t"}, handler=handler)
        ctx.register_middleware("tool_request", handler)
        self.assertIn("pre_llm_call", ctx.hooks)
        self.assertIn("x", ctx.commands)
        self.assertIn("t", ctx.tools)
        self.assertIn("tool_request", ctx.middleware)
        self.assertEqual(ctx.errors, [])

    def test_fake_ctx_rejects_a_non_tts_provider(self):
        ctx = harness.FakeCtx()

        class NotAProvider:
            name = "fake"
            def synthesize(self, *args, **kwargs):
                return ""

        ctx.register_tts_provider(NotAProvider())
        self.assertTrue(any("not a TTSProvider" in error for error in ctx.errors),
                        ctx.errors)

    def test_fake_ctx_accepts_a_tts_provider(self):
        ctx = harness.FakeCtx()
        ctx.register_tts_provider(harness.get_tts_provider_base()())
        self.assertEqual(len(ctx.tts_providers), 1)
        self.assertEqual(ctx.errors, [])

    def test_fake_transport_records_requests_and_bodies(self):
        transport = harness.FakeTransport([harness.chat_audio_response(b"A")])
        client = harness.make_client(harness.make_config({"api_key": "k"}), transport)
        client.synthesize("你好")
        self.assertEqual(transport.count, 1)
        self.assertIsInstance(transport.last_body, bytes)
        self.assertEqual(transport.last_json()["model"], harness.DEFAULT_MODEL)
        self.assertEqual(len(transport.bodies()), 1)
        self.assertTrue(transport.last["url"].endswith("/chat/completions"))
        self.assertIsInstance(transport.last["timeout"], float)

    def test_fake_transport_raises_when_exhausted(self):
        transport = harness.FakeTransport([])
        with self.assertRaises(AssertionError):
            transport("https://x.test", {}, b"{}", 1.0)

    def test_fake_transport_can_simulate_a_network_error(self):
        transport = harness.FakeTransport([ConnectionError("unreachable")])
        with self.assertRaises(ConnectionError):
            transport("https://x.test", {}, b"{}", 1.0)


class NoHermesStubsTests(harness.PluginTestCase):
    """SPEC §7: importing ``agent.tts_provider`` must degrade gracefully.

    Outside a Hermes runtime (or in an older build) the import fails. The plugin
    has to keep working: everything except the provider base class is unaffected
    and ``register()`` still wires the tool, command and middleware.
    """

    PACKAGE = "mimo_tts_noagent_pkg"

    def _import_without_agent(self):
        """Load the plugin while ``agent``/``agent.tts_provider`` are absent.

        Returns ``{module_name: module}`` for the package and its eagerly-needed
        submodules; the Hermes stubs are restored afterwards so the rest of the
        suite is unaffected.
        """

        import importlib
        import importlib.util

        saved = {
            name: sys.modules.pop(name)
            for name in list(sys.modules)
            if name == "agent" or name.startswith("agent.")
        }
        self.addCleanup(self._cleanup_package)
        try:
            spec = importlib.util.spec_from_file_location(
                self.PACKAGE,
                str(harness.PLUGIN_DIR / "__init__.py"),
                submodule_search_locations=[str(harness.PLUGIN_DIR)],
            )
            module = importlib.util.module_from_spec(spec)
            sys.modules[self.PACKAGE] = module
            spec.loader.exec_module(module)
            loaded = {"": module}
            for name in ("provider", "client", "config", "plugin", "tools"):
                loaded[name] = importlib.import_module(f"{self.PACKAGE}.{name}")
        finally:
            sys.modules.update(saved)
        return loaded

    def _cleanup_package(self):
        for name in list(sys.modules):
            if name == self.PACKAGE or name.startswith(f"{self.PACKAGE}."):
                sys.modules.pop(name, None)
        harness.install_agent_stubs()

    def test_plugin_imports_without_the_tts_provider_base(self):
        loaded = self._import_without_agent()
        self.assertTrue(callable(loaded[""].register))
        self.assertIs(loaded["provider"].PROVIDER_BASE_AVAILABLE, False)

    def test_register_still_wires_every_surface_without_the_base(self):
        loaded = self._import_without_agent()
        ctx = harness.FakeCtx({"api_key": "no-agent-key"})
        loaded[""].register(ctx)
        self.assertIn("mimo_speech", ctx.tools)
        self.assertIn("mimo", ctx.commands)
        self.assertIn("tool_request", ctx.middleware)
        # The provider comes from the plugin's own fallback base class, so
        # FakeCtx cannot type-check it against the harness stub; it is still
        # registered (duck-typed) and that is the only flagged item.
        self.assertEqual(len(ctx.tts_providers), 1)
        self.assertEqual(ctx.tts_providers[0].name, "mimo")
        self.assertEqual(len(ctx.errors), 1)
        self.assertIn("not a TTSProvider subclass", ctx.errors[0])

    def test_fallback_provider_still_synthesizes(self):
        loaded = self._import_without_agent()
        config = loaded["config"].build_config(overrides={"api_key": "k"})
        transport = harness.FakeTransport([harness.chat_audio_response(b"FALLBACK")])
        provider = loaded["provider"].MimoTTSProvider(
            config, client=loaded["client"].MimoClient(config, transport=transport))
        target = self.tmpdir / "fallback.mp3"
        provider.synthesize("你好", str(target))
        self.assertEqual(target.read_bytes(), b"FALLBACK")
        self.assertEqual(provider.name, "mimo")

    def test_harness_stub_restores_itself(self):
        self._import_without_agent()
        harness.install_agent_stubs()
        self.assertIn("agent.tts_provider", sys.modules)
        self.assertTrue(harness.get_tts_provider_base())


class NoNetworkTests(harness.PluginTestCase):
    def test_client_never_imports_a_network_stack_at_module_import(self):
        harness.module("client")
        # urllib is the stdlib transport; there must be no requests/httpx path.
        source = (harness.PLUGIN_DIR / "client.py").read_text(encoding="utf-8")
        self.assertIn("urllib", source)
        self.assertNotIn("import requests", source)
        self.assertNotIn("import httpx", source)

    def test_the_harness_always_injects_a_transport(self):
        # A canary: if any code path fell through to the real transport the
        # plugin would attempt DNS. The construction helper must always inject.
        transport = harness.FakeTransport([harness.chat_audio_response(b"A")])
        client = harness.make_client(harness.make_config({"api_key": "k"}), transport)
        self.assertIs(client.transport, transport)
        client.synthesize("hi")
        self.assertEqual(transport.count, 1)

    def test_data_dir_stays_inside_the_temp_directory(self):
        paths_mod = harness.module("paths")
        resolved = Path(paths_mod.data_dir()).resolve()
        self.assertTrue(str(resolved).startswith(str(self.tmpdir.resolve())))
        env = os.environ.get(harness.ENV_DATA_DIR)
        self.assertIsNotNone(env)
        self.assertEqual(resolved, Path(env).resolve())

    def test_data_dir_is_not_the_install_tree(self):
        paths_mod = harness.module("paths")
        self.assertNotEqual(Path(paths_mod.data_dir()).resolve(),
                            harness.PLUGIN_DIR.resolve())

    def test_a_call_without_a_key_never_touches_the_network(self):
        transport = harness.FakeTransport([])
        client = harness.make_client(harness.make_config(), transport)
        with self.assertRaises(harness.module("client").MimoError):
            client.synthesize("hi")
        self.assertEqual(transport.count, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
