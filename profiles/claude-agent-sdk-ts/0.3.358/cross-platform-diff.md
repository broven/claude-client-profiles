# Claude Agent SDK (TypeScript) `0.3.358` — Cross-Platform Wire Profile Comparison

Platforms captured: `darwin-arm64`, `linux-x64`, `win32-x64`

## 1. Binary & Runtime Metadata

| Platform | Bun Version | Build Date | Runner OS | Binary SHA-256 (prefix) |
| --- | --- | --- | --- | --- |
| `darwin-arm64` | `1.5.0` | `None` | `Darwin 25.6.0 (arm64)` | `82c0947e258f` |
| `linux-x64` | `1.5.0` | `None` | `Linux 7.0.0-1024-azure (x86_64)` | `b4867406bbf4` |
| `win32-x64` | `1.5.0` | `None` | `Windows 2025Server (AMD64)` | `3aa9da6362ba` |

## 2. TLS `ClientHello` Comparison

| Platform | TLS | JA3 Hash | JA4 | Curves | Leading SigAlgs | ALPN | GREASE |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `darwin-arm64` | `1.3` | `1523504b38f0fae0d881d4b6554aac1b` | `t13d1713h1_5b57614c22b0_cede769a2fb3` | `X25519MLKEM768, x25519, secp256r1, secp384r1` | `mldsa65, mldsa87, mldsa44, ecdsa_secp256r1_sha256` | `http/1.1` | `False` |
| `linux-x64` | `1.3` | `1523504b38f0fae0d881d4b6554aac1b` | `t13d1713h1_5b57614c22b0_cede769a2fb3` | `X25519MLKEM768, x25519, secp256r1, secp384r1` | `mldsa65, mldsa87, mldsa44, ecdsa_secp256r1_sha256` | `http/1.1` | `False` |
| `win32-x64` | `1.3` | `1523504b38f0fae0d881d4b6554aac1b` | `t13d1713h1_5b57614c22b0_cede769a2fb3` | `X25519MLKEM768, x25519, secp256r1, secp384r1` | `mldsa65, mldsa87, mldsa44, ecdsa_secp256r1_sha256` | `http/1.1` | `False` |

**Result:** TLS `ClientHello` is **100% identical** across all 3 platforms (same JA3, JA4, cipher suites, extensions, curves, key shares, signature algorithms, and ALPN).

## 3. Primary Scenario (`sdk_ts_query_sonnet`) HTTP Header & Body Diff

- Built-in `tools` differs on `win32-x64` (vs `darwin-arm64`):
  - extra on `win32-x64`: `['Glob', 'Grep']`
- Wire header order & casing: **identical** across all platforms (`26` headers).
- `anthropic-beta` ordered list: **identical** across all platforms (`13` betas).
- JSON body top-level key order: **identical** across all platforms (`['model', 'messages', 'system', 'tools', 'metadata', 'max_tokens', 'thinking', 'context_management', 'output_config', 'diagnostics', 'stream']`).

### Header Value Differences Across Platforms

| Platform (vs `darwin-arm64`) | Header | `darwin-arm64` | Platform Value |
| --- | --- | --- | --- |
| `linux-x64` | `X-Stainless-Arch` | `arm64` | `x64` |
| `linux-x64` | `X-Stainless-OS` | `MacOS` | `Linux` |
| `win32-x64` | `X-Stainless-Arch` | `arm64` | `x64` |
| `win32-x64` | `X-Stainless-OS` | `MacOS` | `Windows` |

## 4. Scenario Capture Coverage

| Scenario | `darwin-arm64` | `linux-x64` | `win32-x64` |
| --- | --- | --- | --- |
| `sdk_ts_query_all_tools` | 1 msgs (rc=0) | 1 msgs (rc=0) | 1 msgs (rc=0) |
| `sdk_ts_query_apikey` | 1 msgs (rc=0) | 1 msgs (rc=0) | 1 msgs (rc=0) |
| `sdk_ts_query_haiku_no_tools` | 1 msgs (rc=0) | 1 msgs (rc=0) | 1 msgs (rc=0) |
| `sdk_ts_query_sonnet` | 1 msgs (rc=0) | 1 msgs (rc=0) | 1 msgs (rc=0) |
