# Claude Code CLI `2.1.358` — Cross-Platform Wire Profile Comparison

Platforms captured: `darwin-arm64`, `linux-x64`, `win32-x64`

## 1. Binary & Runtime Metadata

| Platform | Bun Version | Build Date | Runner OS | Binary SHA-256 (prefix) |
| --- | --- | --- | --- | --- |
| `darwin-arm64` | `1.5.0` | `2026-12-24T02:07:36Z` | `Darwin 25.6.0 (arm64)` | `82c0947e258f` |
| `linux-x64` | `1.5.0` | `2026-12-24T02:07:36Z` | `Linux 7.0.0-1024-azure (x86_64)` | `b4867406bbf4` |
| `win32-x64` | `1.5.0` | `2026-12-24T02:07:36Z` | `Windows 2025Server (AMD64)` | `3aa9da6362ba` |

## 2. TLS `ClientHello` Comparison

| Platform | TLS | JA3 Hash | JA4 | Curves | Leading SigAlgs | ALPN | GREASE |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `darwin-arm64` | `1.3` | `1523504b38f0fae0d881d4b6554aac1b` | `t13d1713h1_5b57614c22b0_cede769a2fb3` | `X25519MLKEM768, x25519, secp256r1, secp384r1` | `mldsa65, mldsa87, mldsa44, ecdsa_secp256r1_sha256` | `http/1.1` | `False` |
| `linux-x64` | `1.3` | `1523504b38f0fae0d881d4b6554aac1b` | `t13d1713h1_5b57614c22b0_cede769a2fb3` | `X25519MLKEM768, x25519, secp256r1, secp384r1` | `mldsa65, mldsa87, mldsa44, ecdsa_secp256r1_sha256` | `http/1.1` | `False` |
| `win32-x64` | `1.3` | `1523504b38f0fae0d881d4b6554aac1b` | `t13d1713h1_5b57614c22b0_cede769a2fb3` | `X25519MLKEM768, x25519, secp256r1, secp384r1` | `mldsa65, mldsa87, mldsa44, ecdsa_secp256r1_sha256` | `http/1.1` | `False` |

**Result:** TLS `ClientHello` is **100% identical** across all 3 platforms (same JA3, JA4, cipher suites, extensions, curves, key shares, signature algorithms, and ALPN).

## 3. Primary Scenario (`cli_interactive_sonnet_stream`) HTTP Header & Body Diff

- `anthropic-beta` order differs on `win32-x64`:
  - `darwin-arm64`: `['claude-code-20250219', 'oauth-2025-04-20', 'interleaved-thinking-2025-05-14', 'context-management-2025-06-27', 'prompt-caching-scope-2026-01-05', 'tool-provenance-2026-10-26', 'thinking-token-count-2026-05-13', 'advanced-tool-use-2025-11-20', 'effort-2025-11-24', 'thinking-binding-controls-2026-08-01', 'thinking-display-updates-2026-08-18', 'extended-cache-ttl-2025-04-11', 'cache-diagnosis-2026-04-07']`
  - `win32-x64`: `['claude-code-20250219', 'oauth-2025-04-20', 'interleaved-thinking-2025-05-14', 'context-management-2025-06-27', 'prompt-caching-scope-2026-01-05', 'tool-provenance-2026-10-26', 'thinking-token-count-2026-05-13', 'advanced-tool-use-2025-11-20', 'effort-2025-11-24', 'thinking-binding-controls-2026-08-01', 'extended-cache-ttl-2025-04-11', 'cache-diagnosis-2026-04-07']`
- Built-in `tools` differs on `win32-x64` (vs `darwin-arm64`):
  - extra on `win32-x64`: `['Glob', 'Grep']`
  - missing on `win32-x64`: `['AskUserQuestion', 'EnterPlanMode', 'ExitPlanMode', 'McpTaskCheck']`
- Wire header order & casing: **identical** across all platforms (`26` headers).
- JSON body top-level key order: **identical** across all platforms (`['model', 'messages', 'system', 'tools', 'metadata', 'max_tokens', 'thinking', 'context_management', 'output_config', 'diagnostics', 'stream']`).

### Header Value Differences Across Platforms

| Platform (vs `darwin-arm64`) | Header | `darwin-arm64` | Platform Value |
| --- | --- | --- | --- |
| `linux-x64` | `X-Stainless-Arch` | `arm64` | `x64` |
| `linux-x64` | `X-Stainless-OS` | `MacOS` | `Linux` |
| `win32-x64` | `anthropic-beta` | `claude-code-20250219,oauth-2025-04-20,interleaved-thinking-2025-05-14,context-management-2025-06-27,prompt-caching-scope-2026-01-05,tool-provenance-2026-10-26,thinking-token-count-2026-05-13,advanced-tool-use-2025-11-20,effort-2025-11-24,thinking-binding-controls-2026-08-01,thinking-display-updates-2026-08-18,extended-cache-ttl-2025-04-11,cache-diagnosis-2026-04-07` | `claude-code-20250219,oauth-2025-04-20,interleaved-thinking-2025-05-14,context-management-2025-06-27,prompt-caching-scope-2026-01-05,tool-provenance-2026-10-26,thinking-token-count-2026-05-13,advanced-tool-use-2025-11-20,effort-2025-11-24,thinking-binding-controls-2026-08-01,extended-cache-ttl-2025-04-11,cache-diagnosis-2026-04-07` |
| `win32-x64` | `User-Agent` | `claude-cli/2.1.358 (external, cli)` | `claude-cli/2.1.358 (external, sdk-cli)` |
| `win32-x64` | `X-Stainless-Arch` | `arm64` | `x64` |
| `win32-x64` | `X-Stainless-OS` | `MacOS` | `Windows` |

## 4. Scenario Capture Coverage

| Scenario | `darwin-arm64` | `linux-x64` | `win32-x64` |
| --- | --- | --- | --- |
| `cli_apikey_firstparty` | 1 msgs (rc=0) | 1 msgs (rc=0) | 1 msgs (rc=0) |
| `cli_interactive_all_tools` | 1 msgs (rc=-9) | 1 msgs (rc=143) | 1 msgs (rc=0) |
| `cli_interactive_custom_base_url` | 1 msgs (rc=-9) | 1 msgs (rc=143) | 1 msgs (rc=0) |
| `cli_interactive_sonnet_stream` | 1 msgs (rc=-9) | 1 msgs (rc=143) | 1 msgs (rc=0) |
| `cli_oauth_1h_cache_thinking_disabled` | 1 msgs (rc=0) | 1 msgs (rc=0) | 1 msgs (rc=0) |
| `cli_oauth_all_tools` | 1 msgs (rc=0) | 1 msgs (rc=0) | 1 msgs (rc=0) |
| `cli_oauth_compact_and_post` | 4 msgs (rc=0) | 4 msgs (rc=0) | 4 msgs (rc=0) |
| `cli_oauth_context_1m` | 1 msgs (rc=0) | 1 msgs (rc=0) | 1 msgs (rc=0) |
| `cli_oauth_custom_base_url` | 1 msgs (rc=0) | 1 msgs (rc=0) | 1 msgs (rc=0) |
| `cli_oauth_haiku_no_tools` | 1 msgs (rc=0) | 1 msgs (rc=0) | 1 msgs (rc=0) |
| `cli_oauth_multimodal_image` | 1 msgs (rc=0) | 1 msgs (rc=0) | 1 msgs (rc=0) |
| `cli_oauth_multiturn_tool` | 2 msgs (rc=0) | 2 msgs (rc=0) | 2 msgs (rc=0) |
| `cli_oauth_opus_thinking_effort` | 1 msgs (rc=0) | 1 msgs (rc=0) | 1 msgs (rc=0) |
| `cli_oauth_sdk_stream_json` | 1 msgs (rc=0) | 1 msgs (rc=0) | 1 msgs (rc=0) |
| `cli_oauth_sonnet_stream` | 1 msgs (rc=0) | 1 msgs (rc=0) | 1 msgs (rc=0) |
| `cli_oauth_subagent_blocking` | 4 msgs (rc=0) | 4 msgs (rc=0) | 4 msgs (rc=0) |
| `cli_oauth_websearch_aux` | 3 msgs (rc=0) | 3 msgs (rc=0) | 3 msgs (rc=0) |
