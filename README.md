# claude-client-profiles

Automated, 100% air-gapped wire-profile archive for official Claude clients across macOS, Linux, and Windows:

- **Claude Code CLI** (`claude-code-cli`): `darwin-arm64`, `linux-x64`, `win32-x64`
- **Claude Agent SDK — TypeScript** (`claude-agent-sdk-ts`, `@anthropic-ai/claude-agent-sdk`): `darwin-arm64`, `linux-x64`, `win32-x64`
- **Claude Agent SDK — Python** (`claude-agent-sdk-py`, `claude-agent-sdk`): `darwin-arm64`, `linux-x64`, `win32-x64`
- **Claude Desktop** (`claude-desktop`, static `app.asar` inventory + embedded CCD 6-scenario capture): `darwin-arm64`, `win32-x64`

Every release is captured inside a loopback-only mock proxy (`127.0.0.1`) with OS-level egress blocking so **zero requests ever reach Anthropic's API, OAuth, or telemetry endpoints**.

## What is captured per release & platform

- **TLS `ClientHello`** (parsed directly from raw bytes before TLS termination):
  - Record length, TLS versions, JA3 / JA3 hash, JA4 / JA4_r
  - Cipher suites (ordered), extensions (ordered), supported groups / curves (including post-quantum `X25519MLKEM768`), key share groups & lengths
  - Signature algorithms (including ML-DSA-65/87/44), ALPN, GREASE, padding
- **HTTP/1.1 wire headers**:
  - Exact wire header order and casing
  - Normalized header values (`Authorization`, `x-api-key`, UUIDs, dynamic ports, and tool durations redacted/normalized)
- **JSON request body structure**:
  - Top-level key order
  - Ordered `anthropic-beta` list
  - `x-anthropic-billing-header` parameter order and format
  - `metadata.user_id` format and key order
  - `thinking`, `output_config`, `context_management`, `tools` (including sorted `builtin_tool_names`, `deferred_tool_names`, and compact `builtin_tool_schemas`), `system` block shape, and `diagnostics` structural shape
- **Desktop static package inventory (`inventory.json`)**:
  - Headless inspection of official macOS `.zip` and Windows `.nupkg` `app.asar` archives (Electron / Chromium / Node versions, SDK wrapper pin, client headers, betas, entrypoints)

## Air-gap guarantee

During capture, only public static release distributions (`downloads.claude.ai`, npm, PyPI) are accessed beforehand to download and verify binaries/packages. During execution:

| Platform | Kernel / OS-level zero-egress isolation |
| --- | --- |
| `darwin-arm64` | macOS Seatbelt (`sandbox-exec`) denying all outbound IP except `localhost` |
| `linux-x64` | Isolated network namespace (`unshare --net`) with only `lo` brought up |
| `win32-x64` | Windows Firewall outbound `Block` rules on all non-loopback IPv4/IPv6 ranges for captured executables |

All scenarios use synthetic placeholder credentials (`sk-ant-oat01-...` / `sk-ant-api03-...`) and a synthetic loopback SSE/JSON responder.

The CLI primary baseline is `cli_interactive_sonnet_stream`, launched without `-p` in a real POSIX PTY under the same kernel isolation. Capture drains terminal output and stops the REPL after the first `/v1/messages` request; intentional termination is not a timeout. Windows falls back to non-PTY `-p` execution and records `pty_mode: fallback_non_pty`. Existing `-p` scenarios remain available, and older archives fall back to `cli_oauth_sonnet_stream` without changing their runtime manifest.

CLI captures track both `direct_oauth` (the primary baseline) and `custom_endpoint` (`ANTHROPIC_BASE_URL`). The custom endpoint uses `cli_interactive_custom_base_url` in a real PTY; older archives fall back to `cli_oauth_custom_base_url`. When captured, both access profiles are recorded in `runtime-manifest.json`, and custom endpoint structural changes appear in version diffs and Tier-2 review candidates without raising the derived minimum compatible version.

CLI (`cli_interactive_all_tools` and `cli_oauth_all_tools`), Desktop (`desktop_ccd_1p_all_tools`), and both SDKs (`sdk_ts_query_all_tools`, `sdk_py_query_all_tools`) also disable tool search with `ENABLE_TOOL_SEARCH=false` to capture the fully expanded tool schemas.

## Repository layout

```text
profiles/
  runtime-manifest.json
  claude-code-cli/
    latest.json
    <version>/
      darwin-arm64.json
      linux-x64.json
      win32-x64.json
      cross-platform-diff.md
      version-diff.md
  claude-agent-sdk-ts/
    latest.json
    <version>/
      darwin-arm64.json
      linux-x64.json
      win32-x64.json
      cross-platform-diff.md
      version-diff.md
  claude-agent-sdk-py/
    latest.json
    <version>/
      darwin-arm64.json
      linux-x64.json
      win32-x64.json
      cross-platform-diff.md
      version-diff.md
  claude-desktop/
    latest.json
    <version>/
      inventory.json
      darwin-arm64.json
      win32-x64.json
      cross-platform-diff.md
      version-diff.md
```

## Triggering captures

All three workflows are triggered on demand via `workflow_dispatch` (skipping platforms already archived unless `force=true`):

```bash
gh workflow run capture-claude-code.yml -f version=latest
gh workflow run capture-agent-sdk.yml -f ts_version=latest -f py_version=latest
gh workflow run capture-claude-desktop.yml -f version=latest
```

## Running locally

```bash
# Unit tests
python3 -m unittest discover -s scripts -p 'test_*.py' -v

# Claude Code CLI
python3 scripts/fetch_release.py download --version latest --out-dir .work/bin
python3 scripts/capture_cli.py --binary .work/bin/claude --release-meta .work/bin/release-meta.json --out .work/profile.json

# Claude Desktop headless inventory + embedded CCD capture
python3 scripts/fetch_desktop.py inventory --version latest --out .work/inventory.json
```
