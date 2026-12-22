#!/usr/bin/env python3
"""Download and SHA-256 verify official Claude Code CLI release binaries.

Reads only public static release artifacts from downloads.claude.ai. Never calls
any Anthropic API, login, or telemetry endpoint.
"""

import argparse
import hashlib
import json
import os
import platform
import stat
import sys
import urllib.error
import urllib.request

BASE_URL = "https://downloads.claude.ai/claude-code-releases"
USER_AGENT = "claude-client-profiles/1.0"


def http_get(url: str, timeout: int = 30) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def resolve_latest_version() -> str:
    return http_get(f"{BASE_URL}/latest").decode("utf-8").strip()


def fetch_manifest(version: str) -> dict:
    try:
        return json.loads(http_get(f"{BASE_URL}/{version}/manifest.json"))
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"manifest not found for version {version!r} (HTTP {exc.code})")


def detect_platform() -> str:
    sys_name = platform.system().lower()
    machine = platform.machine().lower()
    if machine in ("arm64", "aarch64"):
        arch = "arm64"
    elif machine in ("x86_64", "amd64"):
        arch = "x64"
    else:
        raise SystemExit(f"unsupported architecture: {machine}")

    if sys_name == "darwin":
        return f"darwin-{arch}"
    if sys_name == "linux":
        return f"linux-{arch}"
    if sys_name == "windows":
        return f"win32-{arch}"
    raise SystemExit(f"unsupported OS: {sys_name}")


def sha256_file(path: str, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def download_verified(url: str, dest: str, want_sha: str, want_size: int | None) -> tuple[str, int]:
    h = hashlib.sha256()
    total = 0
    tmp = dest + ".part"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=120) as resp, open(tmp, "wb") as f:
        while True:
            block = resp.read(1 << 20)
            if not block:
                break
            f.write(block)
            h.update(block)
            total += len(block)
    got_sha = h.hexdigest()
    if got_sha != want_sha or (want_size is not None and total != want_size):
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise SystemExit(
            f"checksum/size mismatch for {url}: got sha={got_sha} size={total}, "
            f"want sha={want_sha} size={want_size}"
        )
    os.replace(tmp, dest)
    if os.name != "nt":
        st = os.stat(dest)
        os.chmod(dest, st.st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return got_sha, total


def cmd_latest(_args: argparse.Namespace) -> None:
    print(resolve_latest_version())


def cmd_download(args: argparse.Namespace) -> None:
    version = args.version
    if not version or version == "latest":
        version = resolve_latest_version()
    plat = args.platform or detect_platform()
    manifest = fetch_manifest(version)
    platforms = manifest.get("platforms", {})
    if plat not in platforms:
        raise SystemExit(f"version {version} has no platform {plat!r}; available: {sorted(platforms)}")

    entry = platforms[plat]
    want_sha = entry["checksum"]
    want_size = entry.get("size")
    binary_name = entry.get("binary", "claude.exe" if plat.startswith("win32-") else "claude")

    os.makedirs(args.out_dir, exist_ok=True)
    dest = os.path.join(args.out_dir, binary_name)

    if os.path.exists(dest) and not args.force and sha256_file(dest) == want_sha:
        got_sha = want_sha
        got_size = os.path.getsize(dest)
    else:
        url = f"{BASE_URL}/{version}/{plat}/{binary_name}"
        got_sha, got_size = download_verified(url, dest, want_sha, want_size)

    meta = {
        "version": version,
        "platform": plat,
        "build_date": manifest.get("buildDate"),
        "binary_name": binary_name,
        "binary_path": os.path.abspath(dest),
        "binary_sha256": got_sha,
        "binary_size": got_size,
    }
    meta_path = os.path.join(args.out_dir, "release-meta.json")
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)
        f.write("\n")
    print(json.dumps(meta, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch official Claude Code CLI release binaries")
    sub = parser.add_subparsers(dest="command", required=True)

    p_latest = sub.add_parser("latest", help="Print latest published version string")
    p_latest.set_defaults(func=cmd_latest)

    p_dl = sub.add_parser("download", help="Download and verify a release binary")
    p_dl.add_argument("--version", default="latest", help="Release version or 'latest'")
    p_dl.add_argument("--platform", default="", help="Platform key (default: auto-detect)")
    p_dl.add_argument("--out-dir", required=True, help="Output directory for binary and release-meta.json")
    p_dl.add_argument("--force", action="store_true", help="Re-download even if verified file exists")
    p_dl.set_defaults(func=cmd_download)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
