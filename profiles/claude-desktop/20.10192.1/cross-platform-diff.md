# Claude Desktop (Embedded CCD) `20.10192.1` — Cross-Platform Wire Profile Comparison

Platforms captured: `darwin-arm64`, `win32-x64`

## 1. Binary & Runtime Metadata

| Platform | Bun Version | Build Date | Runner OS | Binary SHA-256 (prefix) |
| --- | --- | --- | --- | --- |
| `darwin-arm64` | `1.5.0` | `2026-12-29T21:19:27.427Z` | `Darwin 25.6.0 (arm64)` | `82c0947e258f` |
| `win32-x64` | `1.5.0` | `2026-12-29T21:19:27.427Z` | `Windows 2025Server (AMD64)` | `3aa9da6362ba` |

### Desktop Package Inventory (`app.asar`)

- App version: `20.10192.1` (pub_date: `2026-12-29T21:19:27.427Z`)
- Electron / Chromium / Node: `45.8.2` / `156.0.8078.159` / `24.24.0`
- Embedded CCD version(s): `[]` (captured: `2.1.358`)
- SDK wrapper version(s): `['0.3.358']`
- Entrypoints referenced: `['desktop_only', 'local-agent']`
- Client headers referenced: `['anthropic-client-app', 'anthropic-client-capabilities', 'anthropic-client-device-class', 'anthropic-client-device-link-intent', 'anthropic-client-feature', 'anthropic-client-os-platform', 'anthropic-client-os-version', 'anthropic-client-platform', 'anthropic-client-request-reason', 'anthropic-client-timezone', 'anthropic-client-total-memory-gb', 'anthropic-client-version', 'x-claude-code-managed-settings-checksum', 'x-claude-code-session-id', 'x-claude-code-signature', 'x-claude-code-upload-lane']`

## 2. TLS `ClientHello` Comparison

| Platform | TLS | JA3 Hash | JA4 | Curves | Leading SigAlgs | ALPN | GREASE |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `darwin-arm64` | `1.3` | `1523504b38f0fae0d881d4b6554aac1b` | `t13d1713h1_5b57614c22b0_cede769a2fb3` | `X25519MLKEM768, x25519, secp256r1, secp384r1` | `mldsa65, mldsa87, mldsa44, ecdsa_secp256r1_sha256` | `http/1.1` | `False` |
| `win32-x64` | `1.3` | `1523504b38f0fae0d881d4b6554aac1b` | `t13d1713h1_5b57614c22b0_cede769a2fb3` | `X25519MLKEM768, x25519, secp256r1, secp384r1` | `mldsa65, mldsa87, mldsa44, ecdsa_secp256r1_sha256` | `http/1.1` | `False` |

**Result:** TLS `ClientHello` is **100% identical** across all 2 platforms (same JA3, JA4, cipher suites, extensions, curves, key shares, signature algorithms, and ALPN).

## 3. Primary Scenario (`desktop_ccd_1p`) HTTP Header & Body Diff

- Wire header order & casing: **identical** across all platforms (`28` headers).
- `anthropic-beta` ordered list: **identical** across all platforms (`13` betas).
- JSON body top-level key order: **identical** across all platforms (`['model', 'messages', 'system', 'tools', 'metadata', 'max_tokens', 'thinking', 'context_management', 'output_config', 'diagnostics', 'stream']`).
- Built-in `tools`: **identical** across all platforms (`30` tools).

### Header Value Differences Across Platforms

| Platform (vs `darwin-arm64`) | Header | `darwin-arm64` | Platform Value |
| --- | --- | --- | --- |
| `win32-x64` | `X-Stainless-Arch` | `arm64` | `x64` |
| `win32-x64` | `X-Stainless-OS` | `MacOS` | `Windows` |

## 4. Scenario Capture Coverage

| Scenario | `darwin-arm64` | `win32-x64` |
| --- | --- | --- |
| `desktop_ccd_1p` | 1 msgs (rc=0) | 1 msgs (rc=0) |
| `desktop_ccd_1p_all_tools` | 1 msgs (rc=0) | 1 msgs (rc=0) |
| `desktop_ccd_3p` | 1 msgs (rc=0) | 1 msgs (rc=0) |
| `desktop_cowork_local_agent` | 1 msgs (rc=0) | 1 msgs (rc=0) |
| `desktop_oneshot_side_query` | 1 msgs (rc=0) | 1 msgs (rc=0) |
| `desktop_title_gen_cli` | 1 msgs (rc=0) | 1 msgs (rc=0) |
