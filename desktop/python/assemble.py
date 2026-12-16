import csv
import hashlib
import io
import json
import tarfile
import zipfile
from pathlib import Path, PurePosixPath

root = Path(__file__).resolve().parent
dl = root / "downloads"
inputs = json.loads((root / "sources.lock.json").read_bytes())
for n, rec in inputs.items():
    if hashlib.sha256((dl / n).read_bytes()).hexdigest() != rec["sha256"]:
        raise ValueError("SHA256 mismatch " + n)


def put(base, rel, data, exe=False):
    rel = PurePosixPath(rel)
    if rel.is_absolute() or ".." in rel.parts:
        raise ValueError(rel)
    out = base / rel
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        raise RuntimeError(f"Duplicate output {rel}")
    out.write_bytes(data)
    out.chmod(0o755 if exe else 0o644)


def omit(s):
    p = PurePosixPath(s)
    return (
        bool(set(p.parts) & {"__pycache__", "tests", "test", "benchmarks", "demos", "_pytest"})
        or p.suffix in {".pyc", ".pyo"}
        or p.name.startswith(
            ("_test", "_ctypes_test", "xxlimited", "_xxsubinterpreters_test", "_xxtest", "_tkinter")
        )
    )


def interpreter(src, base, mac, lib):
    with tarfile.open(src, "r:gz") as f:
        for member in f:
            if not member.isfile():
                continue
            s = PurePosixPath(member.name).relative_to("python").as_posix()
            if omit(s):
                continue
            if s.startswith(lib + "/"):
                first = s.removeprefix(lib + "/").split("/", 1)[0]
                if first in {
                    "site-packages",
                    "idlelib",
                    "ensurepip",
                    "tkinter",
                    "turtledemo",
                    "turtle.py",
                    "venv",
                    "__phello__",
                    "__hello__.py",
                    "lib2to3",
                } or first.startswith("config-"):
                    continue
            elif mac:
                if s == "bin/python3.12":
                    s = "bin/python3"
                else:
                    continue  # executable is statically linked against CPython
            elif s.startswith("DLLs/"):
                if PurePosixPath(s).name.startswith(("tk86", "tcl86")):
                    continue
            elif s not in {
                "LICENSE.txt",
                "python.exe",
                "pythonw.exe",
                "python3.dll",
                "python312.dll",
                "vcruntime140.dll",
                "vcruntime140_1.dll",
            }:
                continue
            put(
                base,
                s,
                f.extractfile(member).read(),
                s.endswith((".so", ".dylib", ".exe")) or s == "bin/python3",
            )


def wheel(src, packages):
    with zipfile.ZipFile(src) as archive:
        installed = set()
        record = None
        for member in archive.infolist():
            if member.is_dir():
                continue
            n = member.filename
            if ".data/" in n:
                raise ValueError("This wheel requires .data mapping: " + src.name)
            if (
                omit(n)
                or PurePosixPath(n).name in {"test_cases.py", "conftest.py"}
                or "_tests." in n
                or n.startswith(
                    ("numpy/_pyinstaller/", "numpy/testing/print_coercion_tables.py", "PIL/_imagingtk.")
                )
            ):
                continue
            if n.startswith("numpy/") and (
                "/include/" in n
                or "/f2py/" in n
                or "/_examples/" in n
                or n.endswith((".pxd", ".pyx", ".pxi", ".h", ".c", ".a", ".lib"))
            ):
                if not "license" in n.lower():
                    continue
            if n.endswith(".dist-info/RECORD"):
                record = n
                continue
            put(packages, n, archive.read(member), n.endswith((".so", ".dylib")))
            installed.add(n)
        rows = list(csv.reader(io.StringIO(archive.read(record).decode())))
        out = io.StringIO()
        installed.add(record)
        csv.writer(out).writerows(r for r in rows if r[0] in installed)
        put(packages, record, out.getvalue().encode())


def licenses(src, base):
    with tarfile.open(src, "r:gz") as f:
        for member in f:
            if not member.isfile():
                continue
            p = PurePosixPath(member.name)
            if len(p.parts) != 2 or not p.name.startswith("LICENSE"):
                continue
            # License appendix from the build system, including notices for optional components.
            put(base, "licenses/astral/" + p.name, f.extractfile(member).read())


for osname in ["mac", "win"]:
    mac = osname == "mac"
    base = root / osname
    if base.exists():
        raise FileExistsError("Run in a clean build directory: " + str(base))
    lib = "lib/python3.12" if mac else "Lib"
    packages = base / lib / "site-packages"
    packages.mkdir(parents=True)
    selected = {k: v for k, v in inputs.items() if osname in v["dest"]}
    for n in selected:
        if n.startswith("cpython-"):
            interpreter(dl / n, base, mac, lib)
        elif n.endswith(".whl"):
            wheel(dl / n, packages)
        else:
            licenses(dl / n, base)
    if (
        not list(packages.glob("PIL/_imaging.*"))
        or not list(packages.glob("numpy/_core/_multiarray_umath.*"))
        or not list(packages.glob("pydantic_core/_pydantic_core.*"))
    ):
        raise RuntimeError("native extensions missing")
    if len(list(packages.glob("*.dist-info/licenses/LICENSE*"))) != 8:
        raise RuntimeError("wheel licenses missing")
    if not (base / lib / "LICENSE.txt" if mac else base / "LICENSE.txt").is_file():
        raise RuntimeError("Python license missing")
    put(base, "licenses/sources.json", (json.dumps(selected, indent=2) + "\n").encode())
    put(
        base,
        "licenses/README.txt",
        (
            "Bundled CPython 3.12.16 for openDEO. See "
            + ("lib/python3.12/LICENSE.txt" if mac else "LICENSE.txt")
            + " and "
            + lib
            + "/site-packages/*.dist-info/licenses/ for the terms of Python and its wheels.\n"
            "The astral/ folder reproduces build-system notices, including optional components that may be absent.\n"
            "sources.json pins unmodified upstream downloads. This redistributable runtime omits developer tools, tests, GUI modules, the unused embedding library and bytecode. Wheel inventories reflect the included files.\n"
        ).encode(),
    )
    print(osname, "runtime files", sum(p.is_file() for p in base.rglob("*")), flush=True)
