# Claude Code CLI `2.1.357` → `2.1.358` (`darwin-arm64`) Diff

## TLS `ClientHello`

No TLS `ClientHello` changes.

## Primary Scenario (`cli_interactive_sonnet_stream`)

- Header order unchanged.
- `anthropic-beta` unchanged.
- Body top-level keys unchanged.
- Built-in `tools` unchanged (31 tools).

## Secondary Scenarios & Other Endpoints

- `secondary_scenarios.cli_interactive_custom_base_url`: `None` -> `{'extra_betas': ['afk-mode-2026-01-31', 'dangerous-tool-use-2026-09-03'], 'extra_body_keys': ['safeguards']}`

## Custom Endpoint Profile (ANTHROPIC_BASE_URL)

- `anthropic_beta_ordered_added: ['afk-mode-2026-01-31', 'dangerous-tool-use-2026-09-03', 'thinking-display-updates-2026-08-18']`
- `top_level_key_order_added: ['safeguards']`
- `system_shape.block[1].text_prefix: You are a Claude agent, built on Anthropic's Claude Agent SDK. -> You are Claude Code, Anthropic's official CLI for Claude.`
