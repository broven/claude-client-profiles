# claude-client-profiles

Automated, 100% air-gapped archive of official Claude client outbound wire profiles across macOS (`darwin-arm64`), Linux (`linux-x64`), and Windows (`win32-x64`).

Each archived release records:

- **TLS `ClientHello` fingerprint**: TLS version, JA3 / JA4 / JA4_r, cipher suites, extensions & order, supported groups (curves), key share groups & lengths, signature algorithms (including post-quantum ML-DSA codepoints), ALPN, GREASE, padding.
- **HTTP/1.1 wire framing**: exact header casing, wire order, redacted/normalized values, ordered `anthropic-beta` values.
- **JSON request body structural shape**: top-level key order, `system` / billing header parameter order, `metadata.user_id` format and key order, `thinking`, `output_config`, `diagnostics`, `context_management`, `tools`, `tool_choice`, `messages` shapes.
- **Cross-platform & cross-version diff reports**: `cross-platform-diff.md` and `version-diff.md`.

## Air-Gap Guarantee

Zero requests are ever sent to Anthropic API, OAuth, or telemetry endpoints during capture:

1. Only static public release binaries are downloaded and SHA-256 verified against `downloads.claude.ai/claude-code-releases/<version>/manifest.json`.
2. During capture, all traffic routes to an in-process loopback (`127.0.0.1`) HTTP CONNECT + TLS-terminating mock responder that never opens outbound sockets.
3. Kernel-level egress isolation is enforced on all three platforms:
   - **macOS (`macos-15`)**: Seatbelt `sandbox-exec` denying all non-localhost outbound IP connections.
   - **Linux (`ubuntu-latest`)**: `unshare --net` loopback-only network namespace (no external interfaces).
   - **Windows (`windows-latest`)**: Windows Firewall outbound block rules for `claude.exe` on all non-loopback IPv4/IPv6 ranges.

## Directory Layout

```text
profiles/
  claude-code-cli/
    latest.json
    <version>/
      darwin-arm64.json
      linux-x64.json
      win32-x64.json
      cross-platform-diff.md
      version-diff.md
```

## Triggering a Capture

- **Automatic**: Daily check (`03:17 UTC`) resolves the latest release version and runs the 3-OS capture matrix only when a new version is not yet archived.
- **Manual**: Trigger the `Capture Claude Code CLI Wire Profiles` workflow via `workflow_dispatch` with `version` (`latest` or an explicit version such as `2.1.355`) and optional `force: true`.
