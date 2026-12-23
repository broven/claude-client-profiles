#!/usr/bin/env python3
"""Run 100% air-gapped wire-profile capture for Claude Agent SDK (TS & Python).

Zero requests ever leave 127.0.0.1. Captures TLS ClientHello, exact HTTP/1.1
wire header order/casing, anthropic-beta, billing header, and JSON body shape
emitted by official `@anthropic-ai/claude-agent-sdk` (npm) and
`claude-agent-sdk` (PyPI).
"""

import argparse
import glob
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import tempfile

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

import offline_capture as oc  # noqa: E402

FAKE_OAUTH_TOKEN = "sk-ant-oat01-offline-mock-token-0000000000000000"
FAKE_API_KEY = "sk-ant-api03-offline-mock-key-0000000000000000"


def sha256_file(path: str, chunk: int = 1 << 20) -> str | None:
    if not path or not os.path.isfile(path):
        return None
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def detect_bundled_binary_meta(binary_path: str | None) -> dict:
    meta = {
        "name": os.path.basename(binary_path) if binary_path else None,
        "sha256": None,
        "size": None,
        "version_output": None,
        "bun_version": None,
    }
    if not binary_path or not os.path.isfile(binary_path):
        return meta
    meta["sha256"] = sha256_file(binary_path)
    meta["size"] = os.path.getsize(binary_path)
    try:
        out = subprocess.run(
            [binary_path, "--version"],
            capture_output=True,
            timeout=15,
            check=False,
        )
        ver_txt = out.stdout.decode("utf-8", "replace").strip()
        if ver_txt:
            meta["version_output"] = ver_txt
    except Exception:
        pass
    try:
        with open(binary_path, "rb") as f:
            data = f.read()
        for pat in (rb"Bun/(\d+\.\d+\.\d+)", rb"Bun v(\d+\.\d+\.\d+)", rb"bun-(\d+\.\d+\.\d+)"):
            m = re.search(pat, data)
            if m:
                meta["bun_version"] = m.group(1).decode("ascii")
                break
    except OSError:
        pass
    return meta


def find_ts_bundled_binary(sdk_dir: str) -> str | None:
    candidates = glob.glob(os.path.join(sdk_dir, "node_modules", "@anthropic-ai", "claude-agent-sdk-*", "claude*"))
    candidates += glob.glob(os.path.join(sdk_dir, "node_modules", "@anthropic-ai", "claude-agent-sdk", "vendor", "*", "claude*"))
    for p in sorted(candidates):
        base = os.path.basename(p).lower()
        if base in ("claude", "claude.exe") and os.path.isfile(p):
            return os.path.abspath(p)
    return None


def find_py_bundled_binary(py_bin: str) -> tuple[str | None, str, str]:
    code = (
        "import importlib.metadata, sys, glob, os, claude_agent_sdk; "
        "b = [p for p in glob.glob(os.path.join(os.path.dirname(claude_agent_sdk.__file__), '_bundled', 'claude*')) "
        "if os.path.basename(p).lower() in ('claude', 'claude.exe') and os.path.isfile(p)]; "
        "print(importlib.metadata.version('claude-agent-sdk')); "
        "print(sys.version.split()[0]); "
        "print(os.path.abspath(b[0]) if b else '')"
    )
    p = subprocess.run([py_bin, "-c", code], capture_output=True, timeout=15, check=True)
    lines = p.stdout.decode("utf-8", "replace").strip().splitlines()
    sdk_ver = lines[0].strip() if len(lines) >= 1 else "unknown"
    py_ver = lines[1].strip() if len(lines) >= 2 else platform.python_version()
    bin_path = lines[2].strip() if len(lines) >= 3 and lines[2].strip() else None
    return bin_path, sdk_ver, py_ver


def detect_ts_sdk_info(sdk_dir: str, node_bin: str) -> tuple[str, str]:
    pkg_json = os.path.join(sdk_dir, "node_modules", "@anthropic-ai", "claude-agent-sdk", "package.json")
    sdk_ver = "unknown"
    if os.path.isfile(pkg_json):
        with open(pkg_json, "r", encoding="utf-8") as f:
            sdk_ver = json.load(f).get("version", "unknown")
    node_ver = "unknown"
    try:
        out = subprocess.run([node_bin, "--version"], capture_output=True, timeout=10, check=False)
        node_ver = out.stdout.decode("utf-8", "replace").strip()
    except Exception:
        pass
    return sdk_ver, node_ver


def capture_command_scenario(
    cmd: list[str],
    cwd: str,
    cert_dir: str,
    name: str,
    extra_env: dict | None = None,
    timeout: int = 45,
) -> dict:
    srv = oc.OfflineCaptureServer(cert_dir=cert_dir).start()
    home_dir = tempfile.mkdtemp(prefix="cc-sdk-offline-home-")
    try:
        env = oc.make_isolated_env(
            srv.port,
            srv.ca_cert,
            home_dir=home_dir,
            extra_env=extra_env,
            use_proxy=True,
            use_base_url=False,
        )
        try:
            proc = oc.run_isolated(cmd, env=env, cwd=cwd, timeout=timeout)
            rc = proc.returncode
            timed_out = False
            stderr_tail = proc.stderr.decode("utf-8", "replace")[-400:]
        except subprocess.TimeoutExpired as exc:
            rc = -1
            timed_out = True
            stderr_tail = (exc.stderr or b"").decode("utf-8", "replace")[-400:]

        records = list(srv.records)
        messages_reqs = [
            r for r in records
            if r.get("http", {}).get("path", "").startswith("/v1/messages")
        ]
        other_paths = sorted({
            f"{r.get('tls', {}).get('sni') or r.get('connect_target')}:{r.get('http', {}).get('path', '')}"
            for r in records
            if not r.get("http", {}).get("path", "").startswith("/v1/messages")
        })
        result = {
            "scenario": name,
            "returncode": rc,
            "timed_out": timed_out,
            "messages_count": len(messages_reqs),
            "messages": messages_reqs,
            "other_endpoints_seen": other_paths,
        }
        if not messages_reqs and stderr_tail:
            result["stderr_tail"] = stderr_tail
        return result
    finally:
        srv.stop()
        try:
            import shutil
            shutil.rmtree(home_dir, ignore_errors=True)
        except Exception:
            pass


def build_ts_probes(sdk_dir: str) -> list[dict]:
    probes = [
        (
            "sdk_ts_query_sonnet",
            {
                "model": "claude-sonnet-4-6",
                "maxTurns": 1,
                "permissionMode": "bypassPermissions",
                "allowDangerouslySkipPermissions": True,
                "persistSession": False,
            },
            {"CLAUDE_CODE_OAUTH_TOKEN": FAKE_OAUTH_TOKEN},
        ),
        (
            "sdk_ts_query_haiku_no_tools",
            {
                "model": "claude-haiku-4-5-20251001",
                "maxTurns": 1,
                "tools": [],
                "permissionMode": "bypassPermissions",
                "allowDangerouslySkipPermissions": True,
                "persistSession": False,
            },
            {"CLAUDE_CODE_OAUTH_TOKEN": FAKE_OAUTH_TOKEN},
        ),
        (
            "sdk_ts_query_apikey",
            {
                "model": "claude-sonnet-4-6",
                "maxTurns": 1,
                "permissionMode": "bypassPermissions",
                "allowDangerouslySkipPermissions": True,
                "persistSession": False,
            },
            {"ANTHROPIC_API_KEY": FAKE_API_KEY, "CLAUDE_CODE_OAUTH_TOKEN": None},
        ),
    ]
    _, sonnet_options, sonnet_env = probes[0]
    probes.insert(1, (
        "sdk_ts_query_all_tools", sonnet_options,
        {**sonnet_env, "ENABLE_TOOL_SEARCH": "false"},
    ))
    out = []
    for sc_id, opts, env in probes:
        script_path = os.path.join(sdk_dir, f"probe_{sc_id}.mjs")
        with open(script_path, "w", encoding="utf-8") as f:
            f.write(
                'import { query } from "@anthropic-ai/claude-agent-sdk";\n'
                f'const q = query({{ prompt: "Say OK", options: {json.dumps(opts)} }});\n'
                'for await (const msg of q) {\n'
                '  if (msg.type === "result") break;\n'
                '}\n'
            )
        out.append({"id": sc_id, "script": script_path, "env": env})
    return out


def build_py_probes(work_dir: str) -> list[dict]:
    probes = [
        (
            "sdk_py_query_sonnet",
            'ClaudeAgentOptions(model="claude-sonnet-4-6", max_turns=1, permission_mode="bypassPermissions")',
            {"CLAUDE_CODE_OAUTH_TOKEN": FAKE_OAUTH_TOKEN},
        ),
        (
            "sdk_py_query_haiku_no_tools",
            'ClaudeAgentOptions(model="claude-haiku-4-5-20251001", max_turns=1, tools=[], permission_mode="bypassPermissions")',
            {"CLAUDE_CODE_OAUTH_TOKEN": FAKE_OAUTH_TOKEN},
        ),
        (
            "sdk_py_query_apikey",
            'ClaudeAgentOptions(model="claude-sonnet-4-6", max_turns=1, permission_mode="bypassPermissions")',
            {"ANTHROPIC_API_KEY": FAKE_API_KEY, "CLAUDE_CODE_OAUTH_TOKEN": None},
        ),
    ]
    _, sonnet_options, sonnet_env = probes[0]
    probes.insert(1, (
        "sdk_py_query_all_tools", sonnet_options,
        {**sonnet_env, "ENABLE_TOOL_SEARCH": "false"},
    ))
    out = []
    for sc_id, opts_expr, env in probes:
        script_path = os.path.join(work_dir, f"probe_{sc_id}.py")
        with open(script_path, "w", encoding="utf-8") as f:
            f.write(
                "import asyncio\n"
                "from claude_agent_sdk import query, ClaudeAgentOptions\n"
                "async def main():\n"
                f"    opts = {opts_expr}\n"
                '    async for _ in query(prompt="Say OK", options=opts):\n'
                "        pass\n"
                "asyncio.run(main())\n"
            )
        out.append({"id": sc_id, "script": script_path, "env": env})
    return out


def summarize_tls(scenarios: dict) -> dict | None:
    for sc in scenarios.values():
        for msg in sc.get("messages", []):
            tls = msg.get("tls")
            if tls and tls.get("ja4"):
                return tls
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description="Capture Claude Agent SDK (TS/Python) offline wire profiles")
    parser.add_argument("--sdk", required=True, choices=["ts", "py"], help="SDK language to capture")
    parser.add_argument("--sdk-dir", default="", help="Directory with node_modules/@anthropic-ai/claude-agent-sdk (for ts)")
    parser.add_argument("--node-bin", default="node", help="Node binary path (for ts)")
    parser.add_argument("--python-bin", default=sys.executable, help="Python binary with claude_agent_sdk installed (for py)")
    parser.add_argument("--platform", default="", help="Platform key (e.g. darwin-arm64, linux-x64, win32-x64)")
    parser.add_argument("--version", default="", help="Explicit SDK version override")
    parser.add_argument("--out", default="", help="Output JSON profile path")
    parser.add_argument("--print-bundled-binary", action="store_true", help="Print bundled claude binary path and exit")
    args = parser.parse_args()

    if args.sdk == "ts":
        if not args.sdk_dir:
            raise SystemExit("--sdk-dir is required when --sdk=ts")
        sdk_dir = os.path.abspath(args.sdk_dir)
        bundled_bin = find_ts_bundled_binary(sdk_dir)
        if args.print_bundled_binary:
            print(bundled_bin or "")
            return
        sdk_ver_detected, runtime_ver = detect_ts_sdk_info(sdk_dir, args.node_bin)
        client_slug = "claude-agent-sdk-ts"
        package_name = "@anthropic-ai/claude-agent-sdk"
        primary_id = "sdk_ts_query_sonnet"
    else:
        py_bin = os.path.abspath(args.python_bin) if os.path.sep in args.python_bin else args.python_bin
        bundled_bin, sdk_ver_detected, runtime_ver = find_py_bundled_binary(py_bin)
        if args.print_bundled_binary:
            print(bundled_bin or "")
            return
        client_slug = "claude-agent-sdk-py"
        package_name = "claude-agent-sdk"
        primary_id = "sdk_py_query_sonnet"

    if not args.out:
        raise SystemExit("--out is required")

    version = args.version or sdk_ver_detected
    plat = args.platform or f"{platform.system().lower()}-{platform.machine().lower()}"
    bin_meta = detect_bundled_binary_meta(bundled_bin)

    results: dict = {}
    with tempfile.TemporaryDirectory(prefix="cc-sdk-work-") as work_dir:
        if args.sdk == "ts":
            probes = build_ts_probes(sdk_dir)
            runner_bin = args.node_bin
            run_cwd = sdk_dir
        else:
            probes = build_py_probes(work_dir)
            runner_bin = py_bin
            run_cwd = work_dir

        for sc in probes:
            sys.stderr.write(f"[capture] {client_slug} {plat} {version} :: {sc['id']} ...\n")
            sys.stderr.flush()
            res = capture_command_scenario(
                cmd=[runner_bin, sc["script"]],
                cwd=run_cwd,
                cert_dir=work_dir,
                name=sc["id"],
                extra_env=sc["env"],
            )
            results[sc["id"]] = res
            sys.stderr.write(
                f"          -> rc={res['returncode']} messages={res['messages_count']} "
                f"timed_out={res['timed_out']}\n"
            )
            sys.stderr.flush()

    canonical_tls = summarize_tls(results)
    builtin_tool_names = oc.summarize_builtin_tools(results)
    deferred_tool_names = oc.summarize_deferred_tools(results)
    builtin_tool_schemas = oc.summarize_builtin_tool_schemas(results)
    profile = {
        "schema_version": 1,
        "client": client_slug,
        "package": package_name,
        "version": version,
        "platform": plat,
        "build_date": None,
        "sdk_runtime": {
            "language": "typescript" if args.sdk == "ts" else "python",
            "runtime_version": runtime_ver,
        },
        "binary": bin_meta,
        "runner": {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            "python": platform.python_version(),
        },
        "canonical_tls": canonical_tls,
        "builtin_tool_names": builtin_tool_names,
        "deferred_tool_names": deferred_tool_names,
        "builtin_tool_schemas": builtin_tool_schemas,
        "scenarios": results,
    }

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(profile, f, indent=2, ensure_ascii=False)
        f.write("\n")

    primary = results.get(primary_id)
    if primary is not None and primary.get("messages_count", 0) == 0:
        sys.stderr.write(
            f"ERROR: primary scenario {primary_id} captured 0 /v1/messages requests: "
            f"{primary.get('stderr_tail', '')}\n"
        )
        sys.exit(1)
    if canonical_tls is None:
        sys.stderr.write("ERROR: failed to capture canonical TLS ClientHello\n")
        sys.exit(1)


if __name__ == "__main__":
    main()
