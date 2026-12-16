"""Verify built runtimes using Apple Command Line Tools on Apple Silicon."""

import hashlib
import json
import re
import subprocess
from pathlib import Path


def run(*args):
    return subprocess.check_output(list(map(str, args)), text=True)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


for osname in ["mac", "win"]:
    files = sorted(f for f in Path(osname).rglob("*") if f.is_file())
    assert all(not p.is_symlink() for p in files)
    assert all(not any(n in p.parts for n in ("__pycache__", "tests", "test")) for p in files)
    assert all(str(Path.cwd()).encode() not in p.read_bytes() for p in files)
    lock = json.loads(Path(osname, "licenses", "sources.json").read_bytes())
    assert all(sha(Path("downloads") / n) == rec["sha256"] for n, rec in lock.items())
    assert len([p for p in files if ".dist-info/licenses/LICENSE" in p.as_posix()]) == 8
    print(osname, "runtime files", len(files), "size", sum(p.stat().st_size for p in files))
    if osname == "mac":
        native = [p for p in files if p.suffix in {".so", ".dylib"} or p.name == "python3"]
        minvers = []
        for file in native:
            assert "arm64" in run("lipo", "-archs", file).split(), file
            deps = run("otool", "-L", file).splitlines()[1:]
            ids = run("otool", "-D", file).splitlines()[1:] if file.suffix else []
            for row in deps:
                name = row.strip().split(" (")[0]
                if name in ids or name.startswith(("/usr/lib/", "/System/Library/")):
                    continue
                assert (
                    name.startswith("@loader_path/")
                    and (file.parent / name[len("@loader_path/") :]).is_file()
                ), (file, name)
            minvers.extend(re.findall(r"\bminos ([.0-9]+)", run("otool", "-l", file)))
        print(
            "Apple Silicon native files",
            len(native),
            "highest macOS minimum version",
            max(minvers, key=lambda s: tuple(map(int, s.split(".")))),
        )
    else:
        native = [p for p in files if p.suffix in {".pyd", ".dll", ".exe"}]
        shipped = {p.name.lower() for p in native}
        system = set(
            "advapi32.dll bcrypt.dll bcryptprimitives.dll cabinet.dll crypt32.dll gdi32.dll iphlpapi.dll kernel32.dll msi.dll msvcrt.dll ntdll.dll ole32.dll oleaut32.dll propsys.dll psapi.dll rpcrt4.dll user32.dll version.dll winmm.dll ws2_32.dll".split()
        )
        uses = set()
        for file in native:
            table = run("objdump", "-p", file).split("Export Table:")[0]
            assert "file format coff-x86-64" in table, file
            imports = {n.lower() for n in re.findall(r"DLL Name: (\S+)", table)}
            missing = {n for n in imports - system - shipped if not n.startswith("api-ms-win-")}
            assert not missing, (file, missing)
            uses.update(imports)
        print(
            "PE x64 files",
            len(native),
            "of which pyd",
            sum(x.suffix == ".pyd" for x in native),
            "all direct non-system DLL imports present",
            len(uses & shipped),
        )
    marker = Path(osname + ".manifest.sha256")
    summary = "".join(sha(p) + "  " + p.as_posix() + "\n" for p in files)
    if marker.exists():
        assert marker.read_text() == summary, marker
    else:
        marker.write_text(summary)
    print(marker, sha(marker))
