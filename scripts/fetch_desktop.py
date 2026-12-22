#!/usr/bin/env python3
"""Fetch official Claude Desktop static release metadata and inspect app.asar
headlessly (macOS .zip and Windows .nupkg).

Reads only public static release artifacts from downloads.claude.ai. Never calls
any Anthropic API, login, or telemetry endpoint, and never launches the GUI app.
"""

import argparse
import hashlib
import json
import os
import plistlib
import re
import struct
import tempfile
import urllib.request
import zipfile

DARWIN_FEED_URL = "https://downloads.claude.ai/releases/darwin/universal/RELEASES.json"
WIN32_FEED_URL = "https://downloads.claude.ai/releases/win32/x64/RELEASES"
WIN32_BASE_URL = "https://downloads.claude.ai/releases/win32/x64"
USER_AGENT = "claude-client-profiles/1.0"


def http_get(url: str, timeout: int = 30) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def download_file(url: str, dest: str) -> dict:
    h256 = hashlib.sha256()
    h1 = hashlib.sha1()
    total = 0
    tmp = dest + ".part"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=300) as resp, open(tmp, "wb") as f:
        while True:
            block = resp.read(1 << 20)
            if not block:
                break
            f.write(block)
            h256.update(block)
            h1.update(block)
            total += len(block)
    os.replace(tmp, dest)
    return {
        "sha256": h256.hexdigest(),
        "sha1": h1.hexdigest().upper(),
        "size": total,
    }


def fetch_darwin_feed() -> dict:
    data = json.loads(http_get(DARWIN_FEED_URL).decode("utf-8"))
    cur = data.get("currentRelease")
    releases = data.get("releases") or []
    entry = None
    for r in releases:
        if r.get("version") == cur:
            entry = r
            break
    if entry is None and releases:
        entry = releases[-1]
    upd = (entry or {}).get("updateTo") or {}
    return {
        "version": cur or (entry or {}).get("version"),
        "pub_date": upd.get("pub_date"),
        "url": upd.get("url"),
    }


def fetch_win32_feed() -> list[dict]:
    raw = http_get(WIN32_FEED_URL).decode("utf-8-sig")
    entries = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) < 3:
            continue
        sha1, fname, size_s = parts[0].upper(), parts[1], parts[2]
        m = re.match(r"^AnthropicClaude-(\d+\.\d+\.\d+)-full\.nupkg$", fname)
        if m:
            entries.append({
                "version": m.group(1),
                "sha1": sha1,
                "filename": fname,
                "size": int(size_s),
                "url": f"{WIN32_BASE_URL}/{fname}",
            })
    return entries


def _semver_key(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v)) if v else (0,)


def read_asar_index(asar_path: str) -> tuple[dict, int]:
    with open(asar_path, "rb") as f:
        hdr = f.read(16)
        if len(hdr) < 16:
            raise ValueError("Invalid asar header")
        json_size = struct.unpack("<I", hdr[12:16])[0]
        raw_json = f.read(json_size).decode("utf-8")
        data_offset = 8 + struct.unpack("<I", hdr[4:8])[0]
    return json.loads(raw_json), data_offset


def read_asar_entry(asar_path: str, index: dict, data_offset: int, rel_path: str) -> bytes | None:
    node = index
    for part in rel_path.split("/"):
        node = node.get("files", {}).get(part)
        if node is None:
            return None
    if "offset" not in node or "size" not in node:
        return None
    with open(asar_path, "rb") as f:
        f.seek(data_offset + int(node["offset"]))
        return f.read(int(node["size"]))


def list_asar_files(index: dict, prefix: str = "") -> list[str]:
    out = []
    for name, node in index.get("files", {}).items():
        path = f"{prefix}/{name}" if prefix else name
        if "files" in node:
            out.extend(list_asar_files(node, path))
        else:
            out.append(path)
    return out


def extract_asar_signals(asar_path: str) -> dict:
    signals = {
        "embedded_ccd_versions": [],
        "sdk_wrapper_versions": [],
        "client_headers": [],
        "betas": [],
        "entrypoints": [],
        "main_process_v1_messages_present": False,
        "squirrel_update_template_found": False,
    }
    if not asar_path or not os.path.exists(asar_path):
        return signals

    idx, off = read_asar_index(asar_path)
    build_js = [p for p in list_asar_files(idx) if p.startswith(".vite/build/") and p.endswith(".js")]

    ccd_vers: set[str] = set()
    sdk_vers: set[str] = set()
    hdrs: set[str] = set()
    betas: set[str] = set()
    eps: set[str] = set()

    re_ccd = re.compile(rb'claude-code-releases/(\d+\.\d+\.\d+)|"claudeCodeVersion"\s*:\s*"(\d+\.\d+\.\d+)"')
    re_sdk = re.compile(
        rb'sdkWrapperVersion["\']?\s*[:=]\s*["\'](\d+\.\d+\.\d+)["\']'
        rb'|CLAUDE_AGENT_SDK_VERSION[^"\']*["\'](\d+\.\d+\.\d+)["\']'
    )
    re_hdr = re.compile(rb"(anthropic-client-[a-z0-9-]+|x-claude-code-[a-z0-9-]+|x-claude-1p-[a-z0-9-]+)")
    re_beta = re.compile(rb"([a-z][a-z0-9-]{2,48}-202[4-9]-\d{2}-\d{2}|claude-code-20250219)")
    re_ep = re.compile(rb'CLAUDE_CODE_ENTRYPOINT["\']?\s*[:=]\s*["\']([a-z0-9_-]+)["\']')

    for rel in build_js:
        data = read_asar_entry(asar_path, idx, off, rel)
        if not data:
            continue
        for m in re_ccd.finditer(data):
            ccd_vers.add((m.group(1) or m.group(2)).decode("ascii"))
        for m in re_sdk.finditer(data):
            sdk_vers.add((m.group(1) or m.group(2)).decode("ascii"))
        for m in re_hdr.finditer(data):
            hdrs.add(m.group(1).decode("ascii"))
        for m in re_beta.finditer(data):
            betas.add(m.group(1).decode("ascii"))
        for m in re_ep.finditer(data):
            eps.add(m.group(1).decode("ascii"))
        if b"/v1/messages" in data and b"anthropic-version" in data:
            signals["main_process_v1_messages_present"] = True
        if b"/squirrel/update" in data:
            signals["squirrel_update_template_found"] = True

    signals["embedded_ccd_versions"] = sorted(ccd_vers, key=_semver_key)
    signals["sdk_wrapper_versions"] = sorted(sdk_vers, key=_semver_key)
    signals["client_headers"] = sorted(hdrs)
    signals["betas"] = sorted(betas)
    signals["entrypoints"] = sorted(eps)
    return signals


def scan_stream_for_runtime(stream) -> dict:
    info = {"electron": None, "chromium": None, "node": None}
    chunk_size = 4 << 20
    overlap = 256
    prev = b""
    re_el = re.compile(rb"Electron/(\d+\.\d+\.\d+)")
    re_chr = re.compile(rb"Chrome/(\d+\.\d+\.\d+\.\d+)")
    re_node = re.compile(rb"https://nodejs\.org/download/release/v(\d+\.\d+\.\d+)/")
    while True:
        buf = stream.read(chunk_size)
        if not buf:
            break
        win = prev + buf
        if info["electron"] is None:
            m = re_el.search(win)
            if m:
                info["electron"] = m.group(1).decode("ascii")
        if info["chromium"] is None:
            m = re_chr.search(win)
            if m:
                info["chromium"] = m.group(1).decode("ascii")
        if info["node"] is None:
            m = re_node.search(win)
            if m:
                info["node"] = m.group(1).decode("ascii")
        if info["electron"] and info["chromium"] and info["node"]:
            break
        prev = buf[-overlap:]
    return info


def inspect_darwin_zip(zip_path: str, work_dir: str) -> tuple[dict, dict, str | None]:
    runtime = {"electron": None, "chromium": None, "node": None}
    bundle_id = None
    app_ver = None
    asar_out = os.path.join(work_dir, "darwin-app.asar")
    asar_found = False

    with zipfile.ZipFile(zip_path, "r") as zf:
        names = zf.namelist()
        for n in names:
            if n.endswith("Claude.app/Contents/Info.plist"):
                pl = plistlib.loads(zf.read(n))
                app_ver = pl.get("CFBundleShortVersionString") or pl.get("CFBundleVersion")
                bundle_id = pl.get("CFBundleIdentifier")
            elif n.endswith("Electron Framework.framework/Versions/A/Resources/Info.plist"):
                pl = plistlib.loads(zf.read(n))
                runtime["electron"] = pl.get("CFBundleVersion") or pl.get("CFBundleShortVersionString")
            elif n.endswith("Claude.app/Contents/Resources/app.asar"):
                with zf.open(n) as src, open(asar_out, "wb") as dst:
                    while True:
                        blk = src.read(1 << 20)
                        if not blk:
                            break
                        dst.write(blk)
                asar_found = True

        for n in names:
            if n.endswith("Electron Framework.framework/Versions/A/Electron Framework"):
                with zf.open(n) as src:
                    scanned = scan_stream_for_runtime(src)
                for k, v in scanned.items():
                    if not runtime[k] and v:
                        runtime[k] = v
                break

    signals = extract_asar_signals(asar_out) if asar_found else {}
    return (
        {"app_version": app_ver, "bundle_id": bundle_id, "runtime": runtime},
        signals,
        asar_out if asar_found else None,
    )


def inspect_win32_nupkg(nupkg_path: str, work_dir: str) -> tuple[dict, dict]:
    runtime = {"electron": None, "chromium": None, "node": None}
    asar_out = os.path.join(work_dir, "win32-app.asar")
    asar_found = False

    with zipfile.ZipFile(nupkg_path, "r") as zf:
        names = zf.namelist()
        for n in names:
            low = n.lower()
            if low.endswith("/resources/app.asar"):
                with zf.open(n) as src, open(asar_out, "wb") as dst:
                    while True:
                        blk = src.read(1 << 20)
                        if not blk:
                            break
                        dst.write(blk)
                asar_found = True
            elif low.endswith("/claude.exe"):
                with zf.open(n) as src:
                    runtime = scan_stream_for_runtime(src)

    signals = extract_asar_signals(asar_out) if asar_found else {}
    return {"runtime": runtime}, signals


def cmd_latest(_args: argparse.Namespace) -> None:
    d = fetch_darwin_feed()
    print(d["version"])


def cmd_inventory(args: argparse.Namespace) -> None:
    darwin_feed = fetch_darwin_feed()
    win_entries = fetch_win32_feed()

    target_ver = args.version
    if not target_ver or target_ver == "latest":
        target_ver = darwin_feed["version"]

    win_entry = None
    for e in win_entries:
        if e["version"] == target_ver:
            win_entry = e
            break
    if win_entry is None and win_entries:
        win_entry = win_entries[-1]

    with tempfile.TemporaryDirectory(prefix="cc-desktop-fetch-") as td:
        darwin_pkg = None
        darwin_meta: dict = {}
        darwin_signals: dict = {}
        if darwin_feed.get("url") and darwin_feed.get("version") == target_ver:
            zpath = os.path.join(td, "Claude-darwin.zip")
            dl = download_file(darwin_feed["url"], zpath)
            darwin_pkg = {
                "version": darwin_feed["version"],
                "sha256": dl["sha256"],
                "size": dl["size"],
            }
            darwin_meta, darwin_signals, _ = inspect_darwin_zip(zpath, td)

        win_pkg = None
        win_meta: dict = {}
        win_signals: dict = {}
        if win_entry is not None and not args.skip_win32:
            npath = os.path.join(td, win_entry["filename"])
            dl = download_file(win_entry["url"], npath)
            if dl["sha1"] != win_entry["sha1"] or dl["size"] != win_entry["size"]:
                raise SystemExit(
                    f"win32 nupkg checksum/size mismatch: got sha1={dl['sha1']} size={dl['size']}, "
                    f"want sha1={win_entry['sha1']} size={win_entry['size']}"
                )
            win_pkg = {
                "version": win_entry["version"],
                "filename": win_entry["filename"],
                "sha1": dl["sha1"],
                "sha256": dl["sha256"],
                "size": dl["size"],
            }
            win_meta, win_signals = inspect_win32_nupkg(npath, td)

    runtime = darwin_meta.get("runtime") or win_meta.get("runtime") or {}
    signals = darwin_signals or win_signals or {}
    ccd_vers = signals.get("embedded_ccd_versions") or []
    sdk_vers = signals.get("sdk_wrapper_versions") or []
    primary_sdk = sdk_vers[-1] if sdk_vers else None

    primary_ccd = ccd_vers[-1] if ccd_vers else None
    ccd_source = "asar_pin" if primary_ccd else None
    if not primary_ccd and primary_sdk:
        m = re.match(r"^0\.3\.(\d+)$", primary_sdk)
        if m:
            candidate = f"2.1.{m.group(1)}"
            try:
                http_get(f"https://downloads.claude.ai/claude-code-releases/{candidate}/manifest.json", timeout=15)
                primary_ccd = candidate
                ccd_source = "sdk_wrapper_paired"
            except Exception:
                pass

    # Compare darwin vs win32 app.asar signals if both inspected
    cross_pkg_signals_identical = None
    if darwin_signals and win_signals:
        cross_pkg_signals_identical = (darwin_signals == win_signals)

    inventory = {
        "schema_version": 1,
        "client": "claude-desktop",
        "app_version": darwin_meta.get("app_version") or target_ver,
        "bundle_id": darwin_meta.get("bundle_id"),
        "pub_date": darwin_feed.get("pub_date"),
        "packages": {
            "darwin-universal": darwin_pkg,
            "win32-x64": win_pkg,
        },
        "runtime": runtime,
        "primary_ccd_version": primary_ccd,
        "ccd_version_source": ccd_source,
        "primary_sdk_version": primary_sdk,
        "asar_signals": signals,
        "darwin_vs_win32_asar_signals_identical": cross_pkg_signals_identical,
        "electron_main_v1_messages_profile": {
            "network_stack": f"Electron {runtime.get('electron')} / Chromium {runtime.get('chromium')} session.fetch",
            "alpn_expected": ["h2", "http/1.1"],
            "headers": [
                "anthropic-version: 2023-06-01",
                "content-type: application/json",
                "x-api-key OR authorization: Bearer <token>",
                "anthropic-beta: oauth-2025-04-20 (when sk-ant-oat*)",
            ],
            "custom_user_agent": False,
            "x_app_header": False,
            "call_sites": [
                "connection_probe (max_tokens=1)",
                "title-gen (completeOneShot)",
                "chrome_find (completeOneShot)",
                "count_tokens",
            ],
        },
    }

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(inventory, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print(json.dumps({
        "app_version": inventory["app_version"],
        "primary_ccd_version": inventory["primary_ccd_version"],
        "primary_sdk_version": inventory["primary_sdk_version"],
        "runtime": runtime,
        "darwin_vs_win32_asar_signals_identical": cross_pkg_signals_identical,
    }, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch Claude Desktop release metadata and inspect app.asar")
    sub = parser.add_subparsers(dest="command", required=True)

    p_latest = sub.add_parser("latest", help="Print latest published Claude Desktop version")
    p_latest.set_defaults(func=cmd_latest)

    p_inv = sub.add_parser("inventory", help="Download static packages and write inventory.json")
    p_inv.add_argument("--version", default="latest", help="Desktop version or 'latest'")
    p_inv.add_argument("--out", required=True, help="Output inventory.json path")
    p_inv.add_argument("--skip-win32", action="store_true", help="Skip downloading Windows .nupkg")
    p_inv.set_defaults(func=cmd_inventory)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
