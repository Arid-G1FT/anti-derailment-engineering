"""Check the packaged bytes without loading the installed plugin or changing trust."""
from contextlib import redirect_stdout
import hashlib
from io import StringIO
import json
import os
from pathlib import Path
import runpy
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import runtime_status

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "scripts/build_codex_plugin.py"
WINDOWS_SCRIPT = ROOT / "scripts/build_windows_review.py"
CODEX_MODULE = "skill/scripts/owner-review.node"
CODEX_WRAPPER = "skill/scripts/windows_review.py"


def pe_header(machine):
    return b"MZ".ljust(60, b"\0") + (64).to_bytes(4, "little") + b"PE\0\0" + machine


class CheckInstallTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.home = base / "private-home"
        self.env = {**os.environ, "CODEX_HOME": str(self.home), "PYTHONUTF8": "1"}
        self.market = base / "market"
        self.run_cli("--output", self.market, expected=0)
        self.source = self.market / "ctx-guard"
        manifest = json.loads((self.source / ".codex-plugin/plugin.json").read_text("utf-8"))
        self.assertEqual(manifest["version"], runtime_status.VERSION)
        self.cache = self.home / "plugins/cache/context-sentinel-local/ctx-guard" / manifest["version"]

    def run_cli(self, *args, expected):
        p = subprocess.run([sys.executable, "-B", SCRIPT, *args], env=self.env,
                           capture_output=True, encoding="utf-8", timeout=15)
        self.assertEqual(p.returncode, expected, p.stderr)
        return p.stdout

    def test_windows_package_rejects_non_x64_before_writing_either_plugin(self):
        package = runpy.run_path(str(WINDOWS_SCRIPT))["package"]
        # Inert header only. Do not load or execute a native component.
        binary = self.market.parent / "header.bin"
        for machine in (b"\x4c\x01", b"\x64\xaa", b""):
            with self.subTest(machine=machine), patch.object(sys, "path", sys.path[:]):
                binary.write_bytes(pe_header(machine))
                output = self.market.parent / ("unsupported-" + machine.hex())
                output.mkdir()
                with self.assertRaises(ValueError):
                    package(output, binary)
                self.assertEqual(list(output.iterdir()), [])

    def build_windows_packages(self):
        output = self.market.parent / "windows-packages"
        output.mkdir()
        module = output / "inert-x64.node"
        # A valid machine header followed by inert bytes, without an executable image.
        module.write_bytes(pe_header(b"\x64\x86") + b"inert test module")
        package = runpy.run_path(str(WINDOWS_SCRIPT))["package"]
        with patch.object(sys, "path", sys.path[:]), redirect_stdout(StringIO()) as stdout:
            package(output, module)
        return output, module, json.loads(stdout.getvalue().splitlines()[-1])

    def test_windows_packages_distribute_the_bound_components(self):
        output, module, report = self.build_windows_packages()
        market = output / "codex-marketplace"
        codex = market / "ctx-guard"
        dsh = output / "dsh-plugin"
        dsh_source = ROOT / "dsh-plugin"
        dsh_module = "lib/owner-review.node"
        dsh_wrapper = "lib/windows-review.js"

        payload = module.read_bytes()
        digest = hashlib.sha256(payload).hexdigest()
        self.assertEqual((codex / CODEX_MODULE).read_bytes(), payload)
        self.assertEqual((dsh / dsh_module).read_bytes(), payload)
        self.assertEqual(report, {"dsh": str(dsh), "module_sha256": digest})
        self.assertEqual(list(self.source.rglob("*.node")), [])
        marker = b"unbuilt-owner-review"
        for path, source in ((codex / CODEX_WRAPPER, self.source / CODEX_WRAPPER),
                             (dsh / dsh_wrapper, dsh_source / dsh_wrapper)):
            with self.subTest(wrapper=path.name):
                unbound = source.read_bytes()
                self.assertIn(marker, unbound)
                self.assertEqual(path.read_bytes(), unbound.replace(marker, digest.encode("ascii")))

        ordinary_files = json.loads((dsh_source / "package.json").read_text("utf-8"))["files"]
        packaged_files = json.loads((dsh / "package.json").read_text("utf-8"))["files"]
        self.assertNotIn(dsh_module, ordinary_files)
        self.assertEqual(packaged_files, ordinary_files + [dsh_module])
        self.assertEqual({p.relative_to(dsh).as_posix() for p in dsh.rglob("*") if p.is_file()},
                         {*packaged_files, "package.json"})

        catalog = json.loads((market / ".agents/plugins/marketplace.json").read_text("utf-8"))
        self.assertEqual(catalog["plugins"][0]["source"], {"source": "local", "path": "./ctx-guard"})
        hooks = json.loads((codex / "hooks/hooks.json").read_text("utf-8"))["hooks"]
        prompt = hooks["UserPromptSubmit"][0]["hooks"][0]
        self.assertTrue(prompt["commandWindows"].startswith("python -I -B -S "))
        self.assertIn("codex_hook.py", prompt["commandWindows"])
        self.assertEqual(prompt["timeout"], 135)
        self.assertEqual(hooks["Interrupt"], [{"hooks": [{**prompt, "timeout": 3}]}])

    def test_windows_reference_rejects_component_and_wrapper_mismatches(self):
        output, module, report = self.build_windows_packages()
        shutil.copytree(output / "codex-marketplace/ctx-guard", self.cache)
        reference = ("--windows-reference", module)
        self.assertIn("与当前源码一致", self.check(0, *reference))

        payload = module.read_bytes()
        wrong_payload = payload[:-1] + b"!"
        digest = report["module_sha256"].encode("ascii")
        wrong_digest = hashlib.sha256(wrong_payload).hexdigest().encode("ascii")
        wrapper = (self.cache / CODEX_WRAPPER).read_bytes()
        for relative, original, changed in (
            (CODEX_MODULE, payload, wrong_payload),
            (CODEX_WRAPPER, wrapper, wrapper.replace(digest, wrong_digest)),
        ):
            with self.subTest(relative=relative):
                self.assertNotEqual(changed, original)
                path = self.cache / relative
                path.write_bytes(changed)
                try:
                    self.assertIn(relative, self.check(1, *reference))
                    self.assertEqual(path.read_bytes(), changed)
                finally:
                    path.write_bytes(original)
        self.assertIn("与当前源码一致", self.check(0, *reference))

    def check(self, expected, *args):
        result = self.run_cli("--check-installed", *args, expected=expected)
        self.assertNotIn("private-home", result)
        self.assertNotIn("PRIVATE_CONTENT", result)
        return result

    def test_absent_then_matching_files_are_separate_from_hook_status(self):
        self.assertIn("未找到", self.check(1))
        self.assertFalse(self.home.exists())
        shutil.copytree(self.source, self.cache)
        result = self.check(0)
        self.assertIn("与当前源码一致", result)
        self.assertIn("guard status", result)
        self.assertIn("未验证", result)
        self.assertFalse((self.home / "config.toml").exists())

    def test_trust_record_count_matches_the_packaged_hook_list(self):
        windows = self.market.parent / "windows"
        runpy.run_path(str(SCRIPT))["build"](windows, b"inert test module")
        self.home.mkdir()
        self.home.joinpath("config.toml").write_text(
            '[hooks.state."ctx-guard@context-sentinel-local:hooks/hooks.json:interrupt:0:0"]\n'
            'trusted_hash = "record"\n', encoding="utf-8")
        for root, count, total in ((self.source, 0, 6), (windows / "ctx-guard", 1, 7)):
            with self.subTest(total=total):
                runtime = runpy.run_path(str(root / "skill/scripts/runtime_status.py"))
                info = runtime["inspect_runtime"]({}, home=self.home)
                self.assertEqual(info["trustRecords"], count)
                self.assertIn(f"本机信任记录 {count}/{total}", runtime["describe_runtime"](info))

    def test_same_version_old_code_and_missing_runtime_do_not_pass(self):
        shutil.copytree(self.source, self.cache)
        hook = self.cache / "skill/scripts/codex_hook.py"
        payload = b'raise Exception("PRIVATE_CONTENT")'
        hook.write_bytes(payload)
        result = self.check(1)
        self.assertIn("codex_hook.py", result)
        self.assertIn("核对", result)
        self.assertEqual(hook.read_bytes(), payload)
        shutil.copyfile(self.source / "skill/scripts/codex_hook.py", hook)
        (self.cache / "skill/scripts/final-check/task-card.js").unlink()
        self.assertIn("final-check/task-card.js", self.check(1))

    def test_check_mode_cannot_overwrite_a_market(self):
        self.run_cli("--check-installed", "--output", self.market, expected=2)
        self.assertFalse(self.home.exists())

    def test_cache_lookup_does_not_follow_links_or_expose_inaccessible_paths(self):
        check = runpy.run_path(str(SCRIPT))["check_installed"]
        with patch.object(Path, "is_dir", side_effect=PermissionError("private-home")), \
                patch.object(Path, "lstat", side_effect=PermissionError("private-home")), \
                patch("builtins.print") as output:
            self.assertEqual(check(self.home), 1)
            self.assertNotIn("private-home", str(output.call_args))

    def test_redirected_output_is_utf8_without_requiring_chinese_system_encoding(self):
        self.env.update(PYTHONUTF8="0", PYTHONIOENCODING="cp1252")
        self.assertIn("未找到", self.check(1))

    def test_linked_cache_stops_at_first_link(self):
        matches = runpy.run_path(str(SCRIPT))["matches_cache"]
        for mode, attributes in [(stat.S_IFLNK, 0), (stat.S_IFDIR, stat.FILE_ATTRIBUTE_REPARSE_POINT)]:
            with self.subTest(mode=mode), patch.object(Path, "lstat") as metadata:
                metadata.return_value.st_mode = mode
                metadata.return_value.st_file_attributes = attributes
                self.assertFalse(matches(self.home, Path("plugins/cache/test"), b""))
                metadata.assert_called_once()
