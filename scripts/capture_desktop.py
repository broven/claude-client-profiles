#!/usr/bin/env python3
"""Run 100% air-gapped wire-profile capture for Claude Desktop embedded CCD.

Reads Desktop app version & SDK wrapper version from inventory.json (produced
by fetch_desktop.py), executes the official Desktop CCD spawn configurations
against the loopback-only offline capture proxy, and emits a normalized
per-platform profile JSON.
"""

import argparse
import json
import os
import platform
import sys
import tempfile

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

import capture_cli as ccli  # noqa: E402
import offline_capture as oc  # noqa: E402

FAKE_OAUTH_TOKEN = "sk-ant-oat01-qejnqwx-vujt-rnjwa-4919168081412299"


def _stream_json_stdin(prompt: str) -> bytes:
    msg = {
        "type": "user",
        "message": {
            "role": "user",
            "content": [{"type": "text", "text": prompt}],
        },
    }
    return (json.dumps(msg) + "\n").encode("utf-8")


def build_desktop_scenarios(app_version: str, sdk_version: str) -> list[dict]:
    scenarios = [
        {
            "id": "desktop_ccd_1p",
            "args": [
                "--output-format", "stream-json", "--verbose",
                "--input-format", "stream-json",
                "--model", "claude-sonnet-4-6",
            ],
            "env": {
                "CLAUDE_CODE_OAUTH_TOKEN": FAKE_OAUTH_TOKEN,
                "CLAUDE_CODE_ENTRYPOINT": "claude-desktop",
                "CLAUDE_CODE_DESKTOP_APP_VERSION": app_version,
                "CLAUDE_AGENT_SDK_VERSION": sdk_version,
                "CLAUDE_CODE_ENABLE_ASK_USER_QUESTION_TOOL": "true",
                "CLAUDE_CODE_EMIT_TOOL_USE_SUMMARIES": "false",
                "CLAUDE_CODE_DISABLE_TERMINAL_TITLE": "1",
                "CLAUDE_CODE_SIMPLE": "0",
                "API_TIMEOUT_MS": "900000",
            },
            "stdin_data": _stream_json_stdin("Say OK"),
        },
        {
            "id": "desktop_ccd_3p",
            "args": [
                "--output-format", "stream-json", "--verbose",
                "--input-format", "stream-json",
                "--model", "claude-sonnet-4-6",
            ],
            "env": {
                "CLAUDE_CODE_OAUTH_TOKEN": FAKE_OAUTH_TOKEN,
                "CLAUDE_CODE_ENTRYPOINT": "claude-desktop-3p",
                "CLAUDE_AGENT_SDK_VERSION": sdk_version,
                "CLAUDE_CODE_ATTRIBUTION_HEADER": "1",
                "CLAUDE_CODE_UPFRONT_TOOLS": "Monitor",
                "CLAUDE_CODE_DISABLE_SHIP": "1",
                "API_TIMEOUT_MS": "900000",
            },
            "stdin_data": _stream_json_stdin("Say OK"),
        },
        {
            "id": "desktop_cowork_local_agent",
            "args": [
                "--output-format", "stream-json", "--verbose",
                "--input-format", "stream-json",
                "--model", "claude-sonnet-4-6",
            ],
            "env": {
                "CLAUDE_CODE_OAUTH_TOKEN": FAKE_OAUTH_TOKEN,
                "CLAUDE_CODE_ENTRYPOINT": "local-agent",
                "CLAUDE_AGENT_SDK_VERSION": sdk_version,
                "CLAUDE_CODE_IS_COWORK": "1",
                "CLAUDE_CODE_PROMPT_CACHE_TTL": "1h",
                "ENABLE_PROMPT_CACHING_1H": "1",
                "ANTHROPIC_CUSTOM_HEADERS": (
                    "anthropic-client-platform: desktop_app\n"
                    f"anthropic-client-version: {app_version}"
                ),
            },
            "stdin_data": _stream_json_stdin("Say OK"),
        },
        {
            "id": "desktop_oneshot_side_query",
            "args": [
                "--output-format", "stream-json", "--verbose",
                "--input-format", "stream-json",
                "--model", "claude-haiku-4-5-20251001",
                "--tools", "",
            ],
            "env": {
                "CLAUDE_CODE_OAUTH_TOKEN": FAKE_OAUTH_TOKEN,
                "CLAUDE_CODE_ENTRYPOINT": "local-agent",
                "CLAUDE_AGENT_SDK_VERSION": sdk_version,
                "ANTHROPIC_BETAS": "claude-code-side-query-2026-09-29",
                "CLAUDE_CODE_DISABLE_ATTACHMENTS": "1",
                "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
                "CLAUDE_CODE_HARBOR_KITE": "0",
                "CLAUDE_CODE_TAGS": "artifact_sample",
            },
            "stdin_data": _stream_json_stdin("Say OK"),
        },
        {
            "id": "desktop_title_gen_cli",
            "args": [
                "-p", "Name this session",
                "--model", "claude-haiku-4-5-20251001",
                "--system-prompt", "You write short session titles.",
                "--tools", "",
                "--output-format", "json",
                "--setting-sources=",
            ],
            "env": {
                "CLAUDE_CODE_OAUTH_TOKEN": FAKE_OAUTH_TOKEN,
                "CLAUDE_CODE_ENTRYPOINT": "claude-desktop",
                "CLAUDE_CODE_DESKTOP_APP_VERSION": app_version,
                "CLAUDE_CODE_DISABLE_ATTACHMENTS": "1",
                "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
            },
        },
    ]
    primary = scenarios[0]
    scenarios.insert(1, {
        **primary,
        "id": "desktop_ccd_1p_all_tools",
        "env": {**primary["env"], "ENABLE_TOOL_SEARCH": "false"},
    })
    return scenarios


def main() -> None:
    parser = argparse.ArgumentParser(description="Capture Claude Desktop embedded CCD offline wire profiles")
    parser.add_argument("--binary", required=True, help="Path to verified native CCD binary")
    parser.add_argument("--inventory", required=True, help="Path to Desktop inventory.json from fetch_desktop.py")
    parser.add_argument("--release-meta", default="", help="Optional release-meta.json from fetch_release.py")
    parser.add_argument("--platform", default="", help="Platform key (e.g. darwin-arm64, win32-x64)")
    parser.add_argument("--out", required=True, help="Output JSON profile path")
    args = parser.parse_args()

    binary_path = os.path.abspath(args.binary)
    with open(args.inventory, "r", encoding="utf-8") as f:
        inv = json.load(f)

    rel_meta: dict = {}
    if args.release_meta and os.path.exists(args.release_meta):
        with open(args.release_meta, "r", encoding="utf-8") as f:
            rel_meta = json.load(f)

    app_version = inv.get("app_version") or "unknown"
    ccd_version = rel_meta.get("version") or inv.get("primary_ccd_version") or "unknown"
    sdk_version = inv.get("primary_sdk_version") or f"0.3.{ccd_version.split('.')[-1]}"
    plat = args.platform or rel_meta.get("platform") or f"{platform.system().lower()}-{platform.machine().lower()}"
    bin_meta = ccli.detect_binary_meta(binary_path)

    scenarios = build_desktop_scenarios(app_version, sdk_version)
    results: dict = {}
    with tempfile.TemporaryDirectory(prefix="cc-desktop-ca-") as cert_dir:
        for sc in scenarios:
            sys.stderr.write(f"[capture] claude-desktop {plat} app={app_version} ccd={ccd_version} :: {sc['id']} ...\n")
            sys.stderr.flush()
            res = oc.capture_scenario(
                binary_path=binary_path,
                cert_dir=cert_dir,
                name=sc["id"],
                cli_args=sc["args"],
                extra_env=sc.get("env"),
                stdin_data=sc.get("stdin_data"),
                use_proxy=True,
                use_base_url=False,
                seed_version=ccd_version,
            )
            results[sc["id"]] = res
            sys.stderr.write(
                f"          -> rc={res['returncode']} messages={res['messages_count']} "
                f"timed_out={res['timed_out']}\n"
            )
            sys.stderr.flush()

    canonical_tls = ccli.summarize_tls(results)
    builtin_tool_names = oc.summarize_builtin_tools(results)
    deferred_tool_names = oc.summarize_deferred_tools(results)
    builtin_tool_schemas = oc.summarize_builtin_tool_schemas(results)
    profile = {
        "schema_version": 1,
        "client": "claude-desktop",
        "version": app_version,
        "ccd_version": ccd_version,
        "sdk_wrapper_version": sdk_version,
        "platform": plat,
        "build_date": inv.get("pub_date") or rel_meta.get("build_date"),
        "desktop_runtime": inv.get("runtime"),
        "binary": {
            "name": rel_meta.get("binary_name", os.path.basename(binary_path)),
            "sha256": rel_meta.get("binary_sha256"),
            "size": rel_meta.get("binary_size"),
            "version_output": bin_meta["version_output"],
            "bun_version": bin_meta["bun_version"],
        },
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

    primary = results.get("desktop_ccd_1p")
    if primary is not None and primary.get("messages_count", 0) == 0:
        sys.stderr.write(
            f"ERROR: primary scenario desktop_ccd_1p captured 0 /v1/messages requests: "
            f"{primary.get('stderr_tail', '')}\n"
        )
        sys.exit(1)
    if canonical_tls is None:
        sys.stderr.write("ERROR: failed to capture canonical TLS ClientHello\n")
        sys.exit(1)


if __name__ == "__main__":
    main()
