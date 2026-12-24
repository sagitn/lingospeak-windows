"""Build a self-contained Windows executable from the public, pinned release tree."""
import argparse
import base64
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import urllib.request
import zipfile

APP = (
    "course_intro.py", "course_ui.py", "desktop.py", "gpu_probe.py", "run_ledger.py",
    "scrcpy_windows.py", "speech_tempo.py", "test.py", "web_admin.py", "wireless.py", "playback/playback_runner.py",
    "web/console.html", "web/console.css", "web/console.js", "web/sky.svg",
)
ROOT = Path(__file__).resolve().parent


def digest(p):
    with p.open("rb") as src:
        h = sha256()
        for chunk in iter(lambda: src.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def components(root, cache):
    for name in sorted(APP):
        p = root / "app" / name
        if p.is_symlink() or not p.resolve().is_relative_to(root.resolve()):
            raise ValueError(name)
        if p.suffix == ".py":
            compile(p.read_bytes(), name, "exec")
        yield "app/" + name, p, "-"
    deps = json.loads((root / "deps.json").read_bytes())
    cache.mkdir(parents=True, exist_ok=True)
    for name, dep in sorted(deps.items()):
        url = dep["url"]
        if not re.fullmatch(r"[\w.+-]+\.(whl|zip)", name) or not url.endswith("/" + name):
            raise ValueError(name)
        if not url.startswith(("https://files.pythonhosted.org/packages/", "https://www.python.org/ftp/python/",
                               "https://github.com/Genymobile/scrcpy/releases/download/")):
            raise ValueError("Unexpected package origin")
        p = cache / name
        if not p.is_file():
            temp = cache / (name + ".part")
            with urllib.request.urlopen(url, timeout=120) as r, temp.open("wb") as dest:
                shutil.copyfileobj(r, dest)
            if digest(temp) != dep["sha256"]:
                raise ValueError(name)
            temp.replace(p)
        if p.is_symlink() or digest(p) != dep["sha256"] or not zipfile.is_zipfile(p):
            raise ValueError(name)
        yield "lib/" + name, p, url


def payload(version, files):
    if not re.fullmatch(r"[1-9]\d*\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)", version):
        raise ValueError("Expected major.minor.patch")
    lines = ["LingoSpeak/1\t" + version]
    lines.extend(f"{digest(p)}\t{p.stat().st_size}\t{name}\t{url}" for name, p, url in files)
    return ("\n".join(lines) + "\n").encode("ascii")


def sign(data, key):
    proc = subprocess.run(["openssl", "dgst", "-sha256", "-sign", key],
                          input=data, capture_output=True, check=True)
    return base64.b64encode(proc.stdout) + b"\n" + data


def compile_stub(root, path):
    csc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    subprocess.run([csc, "/nologo", "/optimize+", "/debug-", "/platform:x64", "/target:winexe",
                    "/codepage:65001", "/r:System.IO.Compression.dll", "/r:System.Windows.Forms.dll",
                    "/r:System.Drawing.dll", "/r:System.Web.Extensions.dll", "/r:Microsoft.CSharp.dll",
                    "/out:" + str(path.resolve()), "Launcher.cs", "Tray.cs", "ReleaseKey.cs"], cwd=root, check=True)


def pack(root, cache, stub, exe, version=None, key=None):
    files = list(components(root, cache))
    if version:
        if not key or key.resolve().is_relative_to(root.resolve()):
            raise ValueError("Specify a signing key outside the release directory")
        index = sign(payload(version, files), key)
        (root / "stable.txt").write_bytes(index)
    else:
        index = (root / "stable.txt").read_bytes()
        version = index.splitlines()[1].decode().split("\t")[1]
        if index.split(b"\n", 1)[1] != payload(version, files):
            raise ValueError("Files do not match the release index")
    if stub.read_bytes()[:2] != b"MZ":
        raise ValueError("Expected a Windows executable")
    temp = exe.with_suffix(".part")
    with temp.open("wb") as dest:
        for p in [stub] + [f[1] for f in files]:
            with p.open("rb") as src:
                shutil.copyfileobj(src, dest)
        dest.write(index)
        dest.write(struct.pack("<I4s", len(index), b"LSW1"))
    temp.replace(exe)
    print(f"{version} · {len(files)} files · {exe.stat().st_size:,} bytes · SHA-256 {digest(exe)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=ROOT / "cache")
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    parser.add_argument("--stub", type=Path, help="Use a precompiled Windows launcher")
    parser.add_argument("--version", help="Sign a new release instead of rebuilding a published version")
    parser.add_argument("--key", type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    launcher = args.stub or args.out / "stub.exe"
    if not args.stub:
        compile_stub(ROOT, launcher)
    pack(ROOT, args.cache, launcher, args.out / "LingoSpeak.exe", args.version, args.key)
