# Licensed to the .NET Foundation under one or more agreements.
# The .NET Foundation licenses this file to you under the MIT license.

import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile

from superpmi_wasm_native_diffs import REPO, SCRIPTS, sha256, write_json


JIT = "clrjit_universal_wasm_x64.dll"
V8_URL = "https://storage.googleapis.com/chromium-v8/official/canary/v8-win64-dbg-16.0.141.zip"
V8_SHA256 = "92ae00a8d016df1198c76a2f794d4597b144530d50190d65ca9fcbff7eb006a6"
BINARYEN_URL = "https://github.com/WebAssembly/binaryen/releases/download/version_129/binaryen-version_129-x86_64-windows.tar.gz"
BINARYEN_SHA256 = "1405d2f51377859ccf5fcd2c59c0a8c5756373e691ca0eeb5219f646b743e3aa"


def download(url, expected_hash, archive):
    with urllib.request.urlopen(url, timeout=120) as response, archive.open("wb") as stream:
        shutil.copyfileobj(response, stream)
    if sha256(archive) != expected_hash:
        raise ValueError(f"SHA-256 mismatch: {url}")


def stage_tools(payload, scratch):
    v8 = scratch / "v8.zip"
    download(V8_URL, V8_SHA256, v8)
    with zipfile.ZipFile(v8) as archive:
        archive.extractall(payload / "v8", members=[
            name for name in archive.namelist()
            if Path(name).parent == Path(".") and Path(name).suffix in (".exe", ".dll", ".bin", ".dat")
        ])
    if not (payload / "v8" / "d8.exe").is_file():
        raise ValueError("Pinned V8 archive does not contain d8.exe")

    binaryen = scratch / "binaryen.tar.gz"
    download(BINARYEN_URL, BINARYEN_SHA256, binaryen)
    with tarfile.open(binaryen, "r:gz") as archive:
        with archive.extractfile("binaryen-version_129/bin/wasm-dis.exe") as source, (payload / "wasm-dis.exe").open("wb") as dest:
            shutil.copyfileobj(source, dest)


def prepare(args):
    version = args.pack_version
    if not re.fullmatch(r"12\.0\.\d+(?:-[0-9A-Za-z.-]+)?", version):
        raise ValueError(f"Expected an exact .NET 12 package version; got {version!r}")
    env = dict(os.environ, DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE="true")
    env.setdefault("NUGET_PACKAGES", str(REPO / ".packages"))
    artifacts = REPO / "artifacts"
    artifacts.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="wasm-native-diffs-", dir=artifacts) as temp:
        scratch = Path(temp)
        # The fixture needs the SDK pack before MSBuild can evaluate its imports.
        bootstrap = scratch / "SdkPack.csproj"
        bootstrap.write_text(
            '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net12.0</TargetFramework>'
            '<DisableImplicitFrameworkReferences>true</DisableImplicitFrameworkReferences></PropertyGroup>'
            f'<ItemGroup><PackageDownload Include="Microsoft.NET.Sdk.WebAssembly.Pack" Version="[{version}]" />'
            '</ItemGroup></Project>', encoding="utf-8"
        )
        subprocess.run([args.dotnet, "restore", bootstrap, "--configfile", REPO / "NuGet.Config",
                        "-p:ImportDirectoryBuildProps=false", "-p:ImportDirectoryBuildTargets=false"],
                       cwd=REPO, env=env, check=True)
        publish_root = scratch / "publish"
        command = [
            sys.executable, SCRIPTS / "superpmi.py", "wasm-native-diffs", "--publish_only",
            "-spmi_location", publish_root, "-dotnet_path", args.dotnet, "-runtime_pack_version", version,
            "-base_jit_path", args.payload / "base" / "checked" / JIT,
            "-diff_jit_path", args.payload / "diff" / "checked" / JIT,
        ]
        for side in ("base", "diff"):
            for value in os.environ.get(f"WASM_NATIVE_{side.upper()}_JIT_OPTIONS", "").split(";"):
                if value.strip():
                    command.extend([f"-{side}_jit_option", value.strip()])
        code = subprocess.run(command, cwd=REPO, env=env).returncode
        if code:
            for log in publish_root.glob("*/**/publish.log"):
                print(f"{log.parent.name} publish:\n" + "\n".join(log.read_text(encoding="utf-8", errors="replace").splitlines()[-30:]))
            raise RuntimeError(f"Browser/Wasm snapshot preparation exited with {code}")
        report, = publish_root.iterdir()

        payload = args.inputs
        payload.mkdir()
        for side in ("base", "diff"):
            snapshot = payload / side
            (snapshot / "publish").mkdir(parents=True)
            shutil.move(report / side / "publish" / "wwwroot", snapshot / "publish" / "wwwroot")
            for name in ("publish.json", "publish.log", "publish.binlog", "WasmNativeDiffsFixture.symbols"):
                shutil.copyfile(report / side / name, snapshot / name)
        shutil.copyfile(report / "commands.json", payload / "publish-commands.json")
        stage_tools(payload, scratch)
        (payload / "ready").touch()


def run(args):
    inputs = args.inputs
    args.upload.mkdir(parents=True, exist_ok=True)
    result = args.upload / "WasmNativeDiffs.json"
    if not (inputs / "ready").is_file():
        error = "Browser/Wasm native diff inputs were not staged. Check the CI preparation step."
        print(error, file=sys.stderr)
        write_json(result, {"schema_version": 1, "status": "incomplete", "error": error})
        return

    with tempfile.TemporaryDirectory(prefix="wasm-native-diffs-", dir=args.work) as temp:
        code = subprocess.run([
            sys.executable, SCRIPTS / "superpmi.py", "wasm-native-diffs",
            "-spmi_location", temp, "-v8_path", inputs / "v8" / "d8.exe", "-wasm_dis_path", inputs / "wasm-dis.exe",
            "-base_publish", inputs / "base", "-diff_publish", inputs / "diff",
        ]).returncode
        reports = list(Path(temp).iterdir())
        if not reports or not (reports[0] / "result.json").is_file():
            error = f"Browser/Wasm native diff exited with {code} without writing a report."
            print(error, file=sys.stderr)
            write_json(result, {"schema_version": 1, "status": "incomplete", "error": error})
            return
        report, = reports
        shutil.copyfile(report / "result.json", result)
        shutil.copyfile(inputs / "publish-commands.json", report / "publish-commands.json")
        for side in ("base", "diff"):
            for name in ("publish.json", "publish.log", "publish.binlog", "WasmNativeDiffsFixture.symbols"):
                shutil.copyfile(inputs / side / name, report / side / name)
        shutil.make_archive(str(args.upload / "WasmNativeDiffs"), "zip", report)
        if code:
            print("Browser/Wasm native diff was incomplete; see WasmNativeDiffs.zip.", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description="Stage and run the informational Browser/Wasm native diff work item")
    modes = parser.add_subparsers(dest="mode", required=True)
    prepare_parser = modes.add_parser("prepare")
    prepare_parser.add_argument("--payload", type=Path, required=True, help="SuperPMI correlation payload containing the JIT pair")
    prepare_parser.add_argument("--inputs", type=Path, required=True, help="Output directory for the dedicated Helix work-item payload")
    prepare_parser.add_argument("--dotnet", type=Path, required=True)
    prepare_parser.add_argument("--pack-version", required=True)
    run_parser = modes.add_parser("run")
    run_parser.add_argument("--inputs", type=Path, required=True)
    run_parser.add_argument("--upload", type=Path, required=True)
    run_parser.add_argument("--work", type=Path, required=True)
    args = parser.parse_args()
    if args.mode == "prepare":
        prepare(args)
    else:
        run(args)


if __name__ == "__main__":
    main()
