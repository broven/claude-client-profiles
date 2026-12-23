# Claude Agent SDK (Python) `0.2.202` → `0.2.204` (`linux-x64`) Diff

## TLS `ClientHello`

No TLS `ClientHello` changes.

## Primary Scenario (`sdk_py_query_sonnet`)

- Header order unchanged.
- `anthropic-beta` unchanged.
- Body top-level keys unchanged.
- Built-in `tools` changed:
  - `tools_removed`: `[]`
  - `tools_added`: `['CronCreate', 'CronDelete', 'CronList', 'EnterWorktree', 'ExitWorktree', 'Monitor', 'NotebookEdit', 'SendMessage', 'TaskCreate', 'TaskGet', 'TaskList', 'TaskStop', 'TaskUpdate', 'WebSearch']`
  - full new set (26): `['Agent', 'Bash', 'CronCreate', 'CronDelete', 'CronList', 'DeferredToolPlaceholder', 'Edit', 'EnterWorktree', 'ExitWorktree', 'ListAgents', 'Monitor', 'NotebookEdit', 'Read', 'ReportFindings', 'ScheduleWakeup', 'SendMessage', 'Skill', 'TaskCreate', 'TaskGet', 'TaskList', 'TaskStop', 'TaskUpdate', 'ToolSearch', 'WebSearch', 'Workflow', 'Write']`

## Deferred Built-in Tools

- `deferred_tools_added`: `['CronCreate', 'CronDelete', 'CronList', 'EnterWorktree', 'ExitWorktree', 'Monitor', 'NotebookEdit', 'SendMessage', 'TaskCreate', 'TaskGet', 'TaskList', 'TaskStop', 'TaskUpdate', 'WebFetch', 'WebSearch']`

## Secondary Scenarios & Other Endpoints

- `secondary_scenarios.sdk_py_query_all_tools`: `None` -> `{}`
