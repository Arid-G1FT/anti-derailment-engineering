"""Assemble a local Codex marketplace without copying user state or tests."""
import argparse
import json
import os
from pathlib import Path
import stat
import sys

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "codex-plugin"


def package_files():
    """Use the same allowlist and bytes for packaging and offline comparison."""
    for rel in (".codex-plugin/plugin.json", "hooks/hooks.json"):
        yield rel, (PLUGIN / rel).read_bytes()
    for name in ("behavior_check", "guard", "handoff", "handoff_integrity", "codex_hook", "session_state", "shell_writes", "runtime_status",
                 "recovery", "delivery", "context_card", "project_notes", "natural_task", "portable_transfer"):
        rel = f"skill/scripts/{name}.py"
        yield rel, (PLUGIN / rel).read_bytes()
    for name in ("transfer-codex.mjs", "transfer.js", "transfer-witness.js", "transfer-evidence.js", "project-scope.js", "card-host.js", "task-card.js"):
        yield f"skill/scripts/transfer-runtime/{name}", (ROOT / "dsh-plugin/lib" / name).read_bytes()
    yield "skill/scripts/transfer-runtime/package.json", b'{"type":"module"}'
    # Both hosts ship the exact same read-only final delivery decision logic.
    yield "skill/scripts/final-check/package.json", ('{"type":"module"}' + os.linesep).encode()
    for name in ("final-delivery.mjs", "card-host.js", "task-card.js"):
        yield f"skill/scripts/final-check/{name}", (ROOT / "dsh-plugin/lib" / name).read_bytes()


def matches_cache(home, relative, expected):
    # Do not execute cache code, follow links inside the cache or read unbounded files.
    path = home
    try:
        for part in relative.parts:
            path = path / part
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                return False
        if not stat.S_ISREG(info.st_mode) or info.st_size != len(expected):
            return False
        with path.open("rb") as stream:
            return stream.read(len(expected) + 1) == expected
    except OSError:
        return False


def check_installed(home):
    version = json.loads((PLUGIN / ".codex-plugin/plugin.json").read_text(encoding="utf-8"))["version"]
    base = Path("plugins/cache/context-sentinel-local/ctx-guard") / version
    for rel, expected in package_files():
        if not matches_cache(home, base / rel, expected):
            print(f"未找到可核验的 Codex 插件 {version} 缓存。{rel} 缺失、内容不同或无法安全读取。"
                  "请核对当前 Codex 目录、本地市场来源和版本，检查本地改动后再更新。")
            return 1
    print(f"Codex {version} 缓存中随包分发的文件与当前源码一致。未验证启用、信任或运行状态。请审阅 Hook 后新建会话，用 guard status 核对本次响应。")
    return 0


def build(market):
    manifest = json.loads((PLUGIN / ".codex-plugin/plugin.json").read_text(encoding="utf-8"))
    plugin = market / "ctx-guard"
    plugin.mkdir(parents=True, exist_ok=False)
    for rel, payload in package_files():
        (plugin / rel).parent.mkdir(parents=True, exist_ok=True)
        (plugin / rel).write_bytes(payload)
    catalog = {
        "name": "context-sentinel-local",
        "interface": {"displayName": "本地上下文哨兵"},
        "plugins": [{
            "name": manifest["name"],
            "source": {"source": "local", "path": "./ctx-guard"},
            "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
            "category": "Productivity",
        }],
    }
    target = market / ".agents/plugins/marketplace.json"
    target.parent.mkdir(parents=True)
    with target.open("x", encoding="utf-8") as out:
        json.dump(catalog, out, ensure_ascii=False, indent=2)
    print(json.dumps({"marketplace": str(market), "version": manifest["version"]}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--output", type=Path, help="fresh local marketplace directory")
    mode.add_argument("--check-installed", action="store_true", help="compare local Codex cache to this checkout without installing")
    args = parser.parse_args()
    if args.check_installed:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
        try:
            raise SystemExit(check_installed(Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")))
        except (OSError, ValueError, KeyError):
            print("无法读取当前构建所需的源码或插件清单。请在完整仓库中检查。")
            raise SystemExit(1)
    build(args.output or ROOT / "dist/codex-marketplace")
