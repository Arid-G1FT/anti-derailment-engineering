"""Build the Windows review module in a fresh location from a Visual C++ developer shell."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "scripts" / "windows"


def compile_module(folder, headers):
    if sys.platform != "win32" or not (headers / "node_api.h").is_file():
        raise SystemExit("Use a Windows developer shell and specify the Node-API include directory.")
    compiler = shutil.which("cl.exe")
    if not compiler:
        raise SystemExit("Use a Visual C++ developer shell with the Windows 10 or 11 SDK.")
    folder.mkdir(parents=True, exist_ok=False)
    binary = folder / "owner-review.node"
    subprocess.run([compiler, "/nologo", "/std:c++20", "/utf-8", "/permissive-", "/EHsc", "/W3",
                    "/O1", "/LD", "/MT", "/guard:cf", "/D_WIN32_WINNT=0x0A00", "/DUNICODE", "/D_UNICODE",
                    "/I" + str(headers.resolve(strict=True)), SOURCES / "owner_review.cpp", SOURCES / "node_api.cpp",
                    "windowsapp.lib", "user32.lib", "gdi32.lib", "/link", "/DYNAMICBASE", "/NXCOMPAT",
                    "/MACHINE:X64", "/OUT:" + binary.name], cwd=folder, check=True, stdin=subprocess.DEVNULL)
    return binary


def package(output, module):
    # Keep native builds separate from both the repository and ordinary source packages.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from build_codex_plugin import build, bind_review

    payload = module.read_bytes()
    offset = int.from_bytes(payload[60:64], "little")
    if (not payload.startswith(b"MZ") or len(payload) > 2_000_000 or offset < 64
            or payload[offset:offset + 6] != b"PE\0\0\x64\x86"):
        raise ValueError("Expected a Windows x64 owner component")
    build(output / "codex-marketplace", payload)
    source = ROOT / "dsh-plugin"
    destination = output / "dsh-plugin"
    destination.mkdir()
    manifest = json.loads((source / "package.json").read_text(encoding="utf-8"))
    for name in manifest["files"]:
        path = destination / name
        if not path.resolve().is_relative_to(destination.resolve()):
            raise ValueError("Unexpected package path")
        path.parent.mkdir(parents=True, exist_ok=True)
        data = (source / name).read_bytes()
        if name == "lib/windows-review.js":
            data = bind_review(data, payload)
        with path.open("xb") as f:
            f.write(data)
    native = "lib/owner-review.node"
    manifest["files"].append(native)
    with (destination / native).open("xb") as f:
        f.write(payload)
    with (destination / "package.json").open("x", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    print(json.dumps({"dsh": str(destination), "module_sha256": hashlib.sha256(payload).hexdigest()}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--node-include", type=Path, required=True, help="directory containing node_api.h")
    parser.add_argument("--output", type=Path, required=True, help="new directory for both Windows packages")
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    package(output, compile_module(output / "build", args.node_include))
