#!/usr/bin/env python3
"""Unit tests for deferred tool and built-in tool schema extraction."""

import json
import os
import sys
import unittest

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

import capture_cli  # noqa: E402
import offline_capture as oc  # noqa: E402


class DeferredToolTests(unittest.TestCase):
    def test_system_reminder_toolsearch_format(self):
        text = (
            "Earlier context.\n"
            "<system-reminder>\n"
            "The following deferred tools are now available via ToolSearch. "
            "Use ToolSearch with query \"select:<name>[,<name>...]\" to load tool schemas before calling them:\n"
            "CronCreate\n"
            "CronDelete\n"
            "mcp__local__ping\n"
            "EnterWorktree\n"
            "\n"
            "Some prose sentence with spaces should not be captured.\n"
            "</system-reminder>\n"
        )
        obj = {"messages": [{"role": "user", "content": [{"type": "text", "text": text}]}]}
        self.assertEqual(
            oc.extract_deferred_tool_names(obj),
            ["CronCreate", "CronDelete", "EnterWorktree"],
        )

    def test_available_deferred_tools_tag_format(self):
        text = (
            "<available-deferred-tools>\n"
            "ExitWorktree\n"
            "NotebookEdit\n"
            "mcp__skip__me\n"
            "</available-deferred-tools>"
        )
        obj = {"messages": [{"role": "user", "content": text}]}
        self.assertEqual(
            oc.extract_deferred_tool_names(obj),
            ["ExitWorktree", "NotebookEdit"],
        )

    def test_mixed_blocks_and_deduplication(self):
        text = (
            "<system-reminder>\n"
            "The following deferred tools are now available via ToolSearch:\n"
            "CronCreate\n"
            "Read\n"
            "</system-reminder>\n"
            "<available-deferred-tools>\n"
            "Read\n"
            "WebFetch\n"
            "mcp__x__y\n"
            "</available-deferred-tools>"
        )
        obj = {"messages": [
            {"role": "user", "content": [{"type": "text", "text": text}]},
            {"role": "user", "content": [{"type": "text", "text": "<system-reminder>No tools here.</system-reminder>"}]},
        ]}
        self.assertEqual(oc.extract_deferred_tool_names(obj), ["CronCreate", "Read", "WebFetch"])

    def test_no_deferred_tools_returns_empty(self):
        obj = {
            "messages": [
                {"role": "user", "content": [{"type": "text", "text": "Say OK"}]},
                {"role": "assistant", "content": "Done"},
            ],
        }
        self.assertEqual(oc.extract_deferred_tool_names(obj), [])
        self.assertEqual(oc.extract_deferred_tool_names({}), [])
        self.assertEqual(oc.extract_deferred_tool_names("not-a-dict"), [])

    def test_blank_line_stops_deferred_list_before_prose_headings(self):
        text = (
            "<system-reminder>\n"
            "The following deferred tools are available:\n"
            "CronCreate\n"
            "\n"
            "IMPORTANT\n"
            "Do not call them before loading the schema.\n"
            "</system-reminder>"
        )
        obj = {"messages": [{"role": "user", "content": [{"type": "text", "text": text}]}]}
        self.assertEqual(oc.extract_deferred_tool_names(obj), ["CronCreate"])

        # Mentions of deferred tools without a list-introducing colon must not capture words
        prose_only = (
            "<system-reminder>\n"
            "Note about deferred tool behavior.\n"
            "IMPORTANT\n"
            "</system-reminder>"
        )
        self.assertEqual(
            oc.extract_deferred_tool_names({"messages": [{"role": "user", "content": prose_only}]}),
            [],
        )


class BuiltinToolSchemaTests(unittest.TestCase):
    def test_extract_schemas_and_filtering(self):
        tools = [
            {
                "name": "Read",
                "type": "custom",
                "description": "big text",
                "input_schema": {
                    "type": "object",
                    "properties": {"file_path": {"type": "string"}, "offset": {"type": "integer"}},
                    "required": ["file_path"],
                },
            },
            {
                "name": "WebSearch",
                "type": "web_search_20250305",
                "max_uses": 5,
            },
            {
                "name": "mcp__local__tool",
                "input_schema": {"type": "object", "properties": {"x": {}}, "required": ["x"]},
            },
            {
                "name": "Bash",
                "input_schema": {"type": "object", "properties": {"command": {}}},
            },
            "not-a-dict",
        ]
        out = oc.extract_builtin_tool_schemas(tools)
        self.assertEqual(list(out.keys()), ["Bash", "Read", "WebSearch"])
        self.assertNotIn("mcp__local__tool", out)

        self.assertEqual(out["Read"]["top_keys"], ["description", "input_schema", "name", "type"])
        self.assertEqual(out["Read"]["input_properties"], ["file_path", "offset"])
        self.assertEqual(out["Read"]["required"], ["file_path"])
        self.assertEqual(out["Read"]["type"], "custom")

        self.assertEqual(out["WebSearch"]["type"], "web_search_20250305")
        self.assertEqual(out["WebSearch"]["input_properties"], [])
        self.assertEqual(out["WebSearch"]["required"], [])

        self.assertEqual(out["Bash"]["input_properties"], ["command"])
        self.assertEqual(out["Bash"]["required"], [])
        self.assertNotIn("type", out["Bash"])

    def test_duplicate_names_merge_fields(self):
        tools = [
            {
                "name": "Read",
                "input_schema": {"properties": {"file_path": {}}, "required": ["file_path"]},
            },
            {
                "name": "Read",
                "type": "custom",
                "input_schema": {"properties": {"offset": {}}, "required": ["offset", "file_path"]},
            },
        ]
        out = oc.extract_builtin_tool_schemas(tools)
        self.assertEqual(out["Read"]["top_keys"], ["input_schema", "name", "type"])
        self.assertEqual(out["Read"]["input_properties"], ["file_path", "offset"])
        self.assertEqual(out["Read"]["required"], ["file_path", "offset"])
        self.assertEqual(out["Read"]["type"], "custom")


class BodyShapeAndSummaryTests(unittest.TestCase):
    def test_extract_body_shape_end_to_end(self):
        text = (
            "<system-reminder>\n"
            "The following deferred tools are now available via ToolSearch:\n"
            "CronCreate\n"
            "mcp__x__y\n"
            "</system-reminder>"
        )
        body = json.dumps({
            "model": "claude-sonnet-4-6",
            "messages": [{"role": "user", "content": [{"type": "text", "text": text}]}],
            "tools": [
                {
                    "name": "Read",
                    "input_schema": {"properties": {"file_path": {}}, "required": ["file_path"]},
                },
                {"name": "WebSearch", "type": "web_search_20250305"},
            ],
        }).encode("utf-8")
        shape = oc.extract_body_shape(body, [])
        tools_info = shape["tools"]
        self.assertEqual(tools_info["deferred_tool_names"], ["CronCreate"])
        self.assertEqual(sorted(tools_info["builtin_tool_schemas"].keys()), ["Read", "WebSearch"])
        self.assertEqual(tools_info["builtin_tool_schemas"]["Read"]["required"], ["file_path"])
        self.assertEqual(
            tools_info["builtin_tool_schemas"]["WebSearch"]["type"],
            "web_search_20250305",
        )

    def test_summarize_across_scenarios(self):
        scenarios = {
            "a": {
                "messages": [{
                    "body_shape": {
                        "tools": {
                            "deferred_tool_names": ["CronCreate", "Read"],
                            "builtin_tool_schemas": {
                                "Read": {
                                    "top_keys": ["name", "input_schema"],
                                    "input_properties": ["file_path"],
                                    "required": ["file_path"],
                                },
                                "mcp__skip__x": {
                                    "top_keys": ["name"],
                                    "input_properties": [],
                                    "required": [],
                                },
                            },
                        },
                    },
                }],
            },
            "b": {
                "messages": [{
                    "body_shape": {
                        "tools": {
                            "deferred_tool_names": ["Read", "WebFetch", "mcp__skip__y"],
                            "builtin_tool_schemas": {
                                "Read": {
                                    "top_keys": ["name", "type"],
                                    "input_properties": ["offset"],
                                    "required": ["offset", "file_path"],
                                    "type": "custom",
                                },
                                "WebSearch": {
                                    "top_keys": ["name", "type"],
                                    "input_properties": [],
                                    "required": [],
                                    "type": "web_search_20250305",
                                },
                            },
                        },
                    },
                }],
            },
            "no_tools": {"messages": [{"body_shape": {"tools": {"count": 0}}}]},
        }
        self.assertEqual(
            oc.summarize_deferred_tools(scenarios),
            ["CronCreate", "Read", "WebFetch"],
        )
        schemas = oc.summarize_builtin_tool_schemas(scenarios)
        self.assertEqual(list(schemas.keys()), ["Read", "WebSearch"])
        self.assertEqual(schemas["Read"]["top_keys"], ["input_schema", "name", "type"])
        self.assertEqual(schemas["Read"]["input_properties"], ["file_path", "offset"])
        self.assertEqual(schemas["Read"]["required"], ["file_path", "offset"])
        self.assertEqual(schemas["Read"]["type"], "custom")
        self.assertEqual(schemas["WebSearch"]["type"], "web_search_20250305")


class CaptureCliScenarioTests(unittest.TestCase):
    def test_build_scenarios_includes_all_tools(self):
        scenarios = capture_cli.build_scenarios("2.1.357")
        by_id = {s["id"]: s for s in scenarios}
        self.assertIn("cli_oauth_all_tools", by_id)
        all_tools = by_id["cli_oauth_all_tools"]
        base = by_id["cli_oauth_sonnet_stream"]
        self.assertEqual(all_tools["args"], base["args"])
        self.assertEqual(all_tools["env"]["ENABLE_TOOL_SEARCH"], "false")
        self.assertEqual(all_tools["env"]["CLAUDE_CODE_OAUTH_TOKEN"], base["env"]["CLAUDE_CODE_OAUTH_TOKEN"])
        self.assertEqual(all_tools["env"]["CLAUDE_CODE_ENTRYPOINT"], base["env"]["CLAUDE_CODE_ENTRYPOINT"])


if __name__ == "__main__":
    unittest.main()
