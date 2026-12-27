"""Check the packaged bytes without loading the installed plugin or changing trust."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import runtime_status

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "scripts/build_codex_plugin.py"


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

    def check(self, expected):
        result = self.run_cli("--check-installed", expected=expected)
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
