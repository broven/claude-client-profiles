# Claude Desktop (Embedded CCD) `19.39161.7` → `19.39161.8` (`darwin-arm64`) Diff

## TLS `ClientHello`

No TLS `ClientHello` changes.

## Primary Scenario (`desktop_ccd_1p`)

- Header order unchanged.
- `anthropic-beta` unchanged.
- Body top-level keys unchanged.
- Built-in `tools` changed:
  - `tools_removed`: `[]`
  - `tools_added`: `['CronCreate', 'CronDelete', 'CronList', 'EnterWorktree', 'ExitWorktree', 'McpTaskCheck', 'NotebookEdit', 'SendMessage', 'TaskCreate', 'TaskGet', 'TaskList', 'TaskStop', 'TaskUpdate', 'WebSearch']`
  - full new set (30): `['Agent', 'Bash', 'CronCreate', 'CronDelete', 'CronList', 'DeferredToolPlaceholder', 'Edit', 'EnterWorktree', 'ExitWorktree', 'Glob', 'Grep', 'ListAgents', 'MarkChapter', 'McpTaskCheck', 'Monitor', 'NotebookEdit', 'Read', 'ReportFindings', 'ScheduleWakeup', 'SendMessage', 'Skill', 'TaskCreate', 'TaskGet', 'TaskList', 'TaskStop', 'TaskUpdate', 'ToolSearch', 'WebSearch', 'Workflow', 'Write']`

## Deferred Built-in Tools

- `deferred_tools_added`: `['CronCreate', 'CronDelete', 'CronList', 'EnterWorktree', 'ExitWorktree', 'Monitor', 'NotebookEdit', 'SendMessage', 'TaskCreate', 'TaskGet', 'TaskList', 'TaskStop', 'TaskUpdate', 'WebSearch']`

## Secondary Scenarios & Other Endpoints

- `secondary_scenarios.desktop_ccd_1p_all_tools`: `None` -> `{}`
