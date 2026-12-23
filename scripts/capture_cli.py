#!/usr/bin/env python3
"""Run the full 100% offline Claude Code CLI scenario matrix on the current OS
and emit a deterministic platform profile JSON.
"""

import argparse
import json
import os
import platform
import re
import sys
import tempfile

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
import offline_capture as oc  # noqa: E402

FAKE_OAUTH_TOKEN = "sk-ant-oat01-offline-fake-token-0000000000000000"
FAKE_API_KEY = "sk-ant-api03-offline-fake-key-0000000000000000"
# Valid 1x1 transparent PNG
PNG_1X1_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk"
    "+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


def _make_tool_turn_handler(tool_name="Read", tool_input=None):
    """Return a synthetic tool_use on turn 1 so turn 2 / subagent / aux requests fire."""
    if tool_input is None:
        tool_input = {"file_path": "/tmp/nonexistent-offline-probe.txt"}

    def handler(req, turn):
        path = req["path"].split("?", 1)[0]
        if req["method"].upper() != "POST" or path != "/v1/messages":
            return None
        if turn != 1:
            return None
        model = "claude-sonnet-4-6"
        try:
            obj = json.loads(req["body"].decode("utf-8"))
            model = obj.get("model") or model
            if not obj.get("stream"):
                return None
        except Exception:
            return None
        events = [
            ("message_start", {
                "type": "message_start",
                "message": {
                    "id": "msg_offline_turn1",
                    "type": "message",
                    "role": "assistant",
                    "model": model,
                    "content": [],
                    "stop_reason": None,
                    "stop_sequence": None,
                    "usage": {"input_tokens": 20, "output_tokens": 1},
                },
            }),
            ("content_block_start", {
                "type": "content_block_start",
                "index": 0,
                "content_block": {
                    "type": "tool_use",
                    "id": "toolu_offline_01",
                    "name": tool_name,
                    "input": {},
                },
            }),
            ("content_block_delta", {
                "type": "content_block_delta",
                "index": 0,
                "delta": {
                    "type": "input_json_delta",
                    "partial_json": json.dumps(tool_input),
                },
            }),
            ("content_block_stop", {"type": "content_block_stop", "index": 0}),
            ("message_delta", {
                "type": "message_delta",
                "delta": {"stop_reason": "tool_use", "stop_sequence": None},
                "usage": {"output_tokens": 15},
            }),
            ("message_stop", {"type": "message_stop"}),
        ]
        sse = "".join(f"event: {ev}\ndata: {json.dumps(data)}\n\n" for ev, data in events).encode()
        return oc.http_response(200, "text/event-stream; charset=utf-8", sse)

    return handler


def _stream_json_stdin(text="Say OK") -> bytes:
    msg = {"type": "user", "message": {"role": "user", "content": text}}
    return (json.dumps(msg) + "\n").encode("utf-8")


def detect_binary_meta(binary_path: str) -> dict:
    ver_out = "unknown"
    bun_ver = "unknown"
    try:
        proc = oc.run_isolated([binary_path, "--version"], env=dict(os.environ), timeout=15)
        ver_out = proc.stdout.decode("utf-8", "replace").strip()
    except Exception as exc:
        ver_out = f"error:{exc}"
    try:
        with open(binary_path, "rb") as f:
            data = f.read()
        m = re.search(rb"Bun v?(\d+\.\d+\.\d+(?:\+[0-9a-f]+)?)", data)
        if not m:
            m = re.search(rb"(1\.\d+\.\d+\+[0-9a-f]{9})", data)
        if m:
            bun_ver = m.group(1).decode("ascii", "replace")
    except Exception:
        pass
    return {"version_output": ver_out, "bun_version": bun_ver}


def build_scenarios(version: str) -> list[dict]:
    nonexistent_path = (
        r"C:\nonexistent-offline-probe.txt" if os.name == "nt" else "/tmp/nonexistent-offline-probe.txt"
    )
    return [
        {
            "id": "cli_interactive_sonnet_stream",
            "args": ["--model", "claude-sonnet-4-6", "Say OK"],
            "env": {"CLAUDE_CODE_OAUTH_TOKEN": FAKE_OAUTH_TOKEN, "CLAUDE_CODE_ENTRYPOINT": "cli"},
            "use_pty": True,
        },
        {
            "id": "cli_interactive_all_tools",
            "args": ["--model", "claude-sonnet-4-6", "Say OK"],
            "env": {
                "CLAUDE_CODE_OAUTH_TOKEN": FAKE_OAUTH_TOKEN,
                "CLAUDE_CODE_ENTRYPOINT": "cli",
                "ENABLE_TOOL_SEARCH": "false",
            },
            "use_pty": True,
        },
        {
            "id": "cli_interactive_custom_base_url",
            "args": ["--model", "claude-sonnet-4-6", "Say OK"],
            "env": {"CLAUDE_CODE_OAUTH_TOKEN": FAKE_OAUTH_TOKEN, "CLAUDE_CODE_ENTRYPOINT": "cli"},
            "use_proxy": False,
            "use_base_url": True,
            "use_pty": True,
        },
        {
            "id": "cli_oauth_sonnet_stream",
            "args": ["-p", "Say OK", "--model", "claude-sonnet-4-6", "--output-format", "json"],
            "env": {"CLAUDE_CODE_OAUTH_TOKEN": FAKE_OAUTH_TOKEN, "CLAUDE_CODE_ENTRYPOINT": "cli"},
        },
        {
            "id": "cli_oauth_all_tools",
            "args": ["-p", "Say OK", "--model", "claude-sonnet-4-6", "--output-format", "json"],
            "env": {
                "CLAUDE_CODE_OAUTH_TOKEN": FAKE_OAUTH_TOKEN,
                "CLAUDE_CODE_ENTRYPOINT": "cli",
                "ENABLE_TOOL_SEARCH": "false",
            },
        },
        {
            "id": "cli_oauth_opus_thinking_effort",
            "args": [
                "-p", "Say OK", "--model", "claude-opus-4-6",
                "--effort", "high", "--thinking", "adaptive",
                "--output-format", "json",
            ],
            "env": {"CLAUDE_CODE_OAUTH_TOKEN": FAKE_OAUTH_TOKEN, "CLAUDE_CODE_ENTRYPOINT": "cli"},
        },
        {
            "id": "cli_oauth_haiku_no_tools",
            "args": [
                "-p", "Say OK", "--model", "claude-haiku-4-5-20251001",
                "--tools", "", "--output-format", "json", "--setting-sources=",
            ],
            "env": {"CLAUDE_CODE_OAUTH_TOKEN": FAKE_OAUTH_TOKEN, "CLAUDE_CODE_ENTRYPOINT": "cli"},
        },
        {
            "id": "cli_oauth_multiturn_tool",
            "args": [
                "-p", f"Read {nonexistent_path} and say OK",
                "--model", "claude-sonnet-4-6",
                "--permission-mode", "bypassPermissions",
                "--output-format", "json",
            ],
            "env": {"CLAUDE_CODE_OAUTH_TOKEN": FAKE_OAUTH_TOKEN, "CLAUDE_CODE_ENTRYPOINT": "cli"},
            "response_handler": _make_tool_turn_handler("Read", {"file_path": nonexistent_path}),
        },
        {
            "id": "cli_oauth_sdk_stream_json",
            "args": [
                "--output-format", "stream-json", "--verbose",
                "--input-format", "stream-json",
                "--model", "claude-sonnet-4-6",
            ],
            "env": {
                "CLAUDE_CODE_OAUTH_TOKEN": FAKE_OAUTH_TOKEN,
                "CLAUDE_CODE_ENTRYPOINT": "sdk-ts",
                "CLAUDE_AGENT_SDK_VERSION": "0.3.355",
            },
            "stdin_data": _stream_json_stdin("Say OK"),
        },
        {
            "id": "cli_apikey_firstparty",
            "args": ["-p", "Say OK", "--model", "claude-sonnet-4-6", "--output-format", "json"],
            "env": {"ANTHROPIC_API_KEY": FAKE_API_KEY, "CLAUDE_CODE_ENTRYPOINT": "cli"},
        },
        {
            "id": "cli_oauth_custom_base_url",
            "args": ["-p", "Say OK", "--model", "claude-sonnet-4-6", "--output-format", "json"],
            "env": {"CLAUDE_CODE_OAUTH_TOKEN": FAKE_OAUTH_TOKEN, "CLAUDE_CODE_ENTRYPOINT": "cli"},
            "use_proxy": False,
            "use_base_url": True,
        },
        {
            "id": "cli_oauth_1h_cache_thinking_disabled",
            "args": [
                "-p", "Say OK", "--model", "claude-sonnet-4-6",
                "--thinking", "disabled", "--output-format", "json",
            ],
            "env": {
                "CLAUDE_CODE_OAUTH_TOKEN": FAKE_OAUTH_TOKEN,
                "CLAUDE_CODE_ENTRYPOINT": "cli",
                "ENABLE_PROMPT_CACHING_1H": "1",
                "CLAUDE_CODE_PROMPT_CACHE_TTL": "1h",
            },
        },
        {
            "id": "cli_oauth_subagent_blocking",
            "args": [
                "-p", "Spawn a subagent to say OK", "--model", "claude-sonnet-4-6",
                "--permission-mode", "bypassPermissions", "--output-format", "json",
            ],
            "env": {"CLAUDE_CODE_OAUTH_TOKEN": FAKE_OAUTH_TOKEN, "CLAUDE_CODE_ENTRYPOINT": "cli"},
            "response_handler": _make_tool_turn_handler(
                "Agent", {"description": "ping", "prompt": "Say OK", "subagent_type": "general-purpose"}
            ),
        },
        {
            "id": "cli_oauth_websearch_aux",
            "args": [
                "-p", "Search web for example and say OK", "--model", "claude-sonnet-4-6",
                "--allowedTools", "WebSearch", "--permission-mode", "bypassPermissions",
                "--output-format", "json",
            ],
            "env": {"CLAUDE_CODE_OAUTH_TOKEN": FAKE_OAUTH_TOKEN, "CLAUDE_CODE_ENTRYPOINT": "cli"},
            "response_handler": _make_tool_turn_handler("WebSearch", {"query": "example offline probe"}),
        },
        {
            "id": "cli_oauth_compact_and_post",
            "args": [
                "--output-format", "stream-json", "--verbose",
                "--input-format", "stream-json", "--model", "claude-sonnet-4-6",
            ],
            "env": {"CLAUDE_CODE_OAUTH_TOKEN": FAKE_OAUTH_TOKEN, "CLAUDE_CODE_ENTRYPOINT": "cli"},
            "stdin_data": (
                _stream_json_stdin("Remember alpha=1")
                + _stream_json_stdin("/compact")
                + _stream_json_stdin("Say OK after compact")
            ),
        },
        {
            "id": "cli_oauth_context_1m",
            "args": ["-p", "Say OK", "--model", "claude-sonnet-4-6[1m]", "--output-format", "json"],
            "env": {"CLAUDE_CODE_OAUTH_TOKEN": FAKE_OAUTH_TOKEN, "CLAUDE_CODE_ENTRYPOINT": "cli"},
        },
        {
            "id": "cli_oauth_multimodal_image",
            "args": [
                "--output-format", "stream-json", "--verbose",
                "--input-format", "stream-json", "--model", "claude-sonnet-4-6",
            ],
            "env": {"CLAUDE_CODE_OAUTH_TOKEN": FAKE_OAUTH_TOKEN, "CLAUDE_CODE_ENTRYPOINT": "cli"},
            "stdin_data": (json.dumps({
                "type": "user",
                "message": {
                    "role": "user",
                    "content": [
                        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": PNG_1X1_B64}},
                        {"type": "text", "text": "Say OK"},
                    ],
                },
            }) + "\n").encode("utf-8"),
        },
    ]


def summarize_tls(scenarios_out: dict) -> dict | None:
    """Extract canonical TLS fingerprint from the first successful first-party CONNECT /v1/messages request."""
    for sc_id in ("cli_interactive_sonnet_stream", "cli_oauth_sonnet_stream",
                  "cli_oauth_opus_thinking_effort", "cli_apikey_firstparty"):
        sc = scenarios_out.get(sc_id)
        if not sc:
            continue
        for msg in sc.get("messages", []):
            tls = msg.get("tls")
            if tls and msg.get("captured", {}).get("tls_handshake_ok") and tls.get("ja4"):
                return tls
    for sc in scenarios_out.values():
        for msg in sc.get("messages", []):
            tls = msg.get("tls")
            if tls and tls.get("ja4"):
                return tls
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description="Capture offline Claude Code CLI wire profile")
    parser.add_argument("--binary", required=True, help="Path to verified native Claude Code binary")
    parser.add_argument("--release-meta", default="", help="Optional release-meta.json from fetch_release.py")
    parser.add_argument("--platform", default="", help="Platform key (e.g. darwin-arm64, linux-x64, win32-x64)")
    parser.add_argument("--version", default="", help="Version string (overrides release-meta.json)")
    parser.add_argument("--out", required=True, help="Output JSON profile path")
    parser.add_argument("--only", default="", help="Optional comma-separated scenario IDs to run")
    args = parser.parse_args()

    binary_path = os.path.abspath(args.binary)
    meta: dict = {}
    if args.release_meta and os.path.exists(args.release_meta):
        with open(args.release_meta, "r", encoding="utf-8") as f:
            meta = json.load(f)

    version = args.version or meta.get("version") or "unknown"
    plat = args.platform or meta.get("platform") or f"{platform.system().lower()}-{platform.machine().lower()}"
    bin_meta = detect_binary_meta(binary_path)

    only_set = {x.strip() for x in args.only.split(",") if x.strip()} if args.only else None
    scenarios = build_scenarios(version)
    if only_set:
        scenarios = [s for s in scenarios if s["id"] in only_set]

    results: dict = {}
    with tempfile.TemporaryDirectory(prefix="cc-offline-ca-") as cert_dir:
        for sc in scenarios:
            sys.stderr.write(f"[capture] {plat} {version} :: {sc['id']} ...\n")
            sys.stderr.flush()
            res = oc.capture_scenario(
                binary_path=args.binary,
                cert_dir=cert_dir,
                name=sc["id"],
                cli_args=sc["args"],
                extra_env=sc.get("env"),
                stdin_data=sc.get("stdin_data"),
                use_proxy=sc.get("use_proxy", True),
                use_base_url=sc.get("use_base_url", False),
                response_handler=sc.get("response_handler"),
                seed_version=version,
                use_pty=sc.get("use_pty", False),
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
        "client": "claude-code-cli",
        "version": version,
        "platform": plat,
        "build_date": meta.get("build_date"),
        "binary": {
            "name": meta.get("binary_name", os.path.basename(args.binary)),
            "sha256": meta.get("binary_sha256"),
            "size": meta.get("binary_size"),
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

    for primary_id in ("cli_interactive_sonnet_stream", "cli_oauth_sonnet_stream"):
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
