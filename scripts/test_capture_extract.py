#!/usr/bin/env python3
"""Unit tests for deferred tool and built-in tool schema extraction."""

import json
import os
import sys
import tempfile
import unittest

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

import capture_cli  # noqa: E402
import capture_desktop  # noqa: E402
import capture_sdk  # noqa: E402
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

    def test_interactive_scenarios_and_tls_priority(self):
        scenarios = capture_cli.build_scenarios("2.1.357")
        ids = ["cli_interactive_sonnet_stream", "cli_interactive_all_tools"]
        self.assertEqual([s["id"] for s in scenarios[:2]], ids)
        for scenario in scenarios[:2]:
            with self.subTest(scenario=scenario["id"]):
                self.assertTrue(scenario["use_pty"])
                self.assertNotIn("-p", scenario["args"])
                self.assertEqual(scenario["args"], ["--model", "claude-sonnet-4-6", "Say OK"])
                self.assertEqual(scenario["env"]["CLAUDE_CODE_ENTRYPOINT"], "cli")
                self.assertEqual(scenario["env"]["CLAUDE_CODE_OAUTH_TOKEN"], capture_cli.FAKE_OAUTH_TOKEN)
        self.assertEqual(scenarios[1]["env"]["ENABLE_TOOL_SEARCH"], "false")
        results = {name: {"messages": [{"tls": {"ja4": name},
                                       "captured": {"tls_handshake_ok": True}}]}
                   for name in ("cli_oauth_sonnet_stream", ids[0])}
        self.assertEqual(capture_cli.summarize_tls(results), {"ja4": ids[0]})

    def test_interactive_custom_base_url_scenario(self):
        scenarios = capture_cli.build_scenarios("2.1.357")
        scenario = scenarios[2]
        self.assertEqual(scenario["id"], "cli_interactive_custom_base_url")
        self.assertEqual(scenario["args"], ["--model", "claude-sonnet-4-6", "Say OK"])
        self.assertNotIn("-p", scenario["args"])
        self.assertEqual(scenario["env"], {
            "CLAUDE_CODE_OAUTH_TOKEN": capture_cli.FAKE_OAUTH_TOKEN,
            "CLAUDE_CODE_ENTRYPOINT": "cli",
        })
        self.assertTrue(scenario["use_pty"])
        self.assertTrue(scenario["use_base_url"])
        self.assertFalse(scenario["use_proxy"])
        legacy = next(s for s in scenarios if s["id"] == "cli_oauth_custom_base_url")
        self.assertIn("-p", legacy["args"])
        self.assertFalse(legacy.get("use_pty", False))

    def test_desktop_and_sdk_all_tools_match_sonnet(self):
        desktop = {s["id"]: s for s in capture_desktop.build_desktop_scenarios("1.0.0", "0.3.357")}
        expanded = dict(desktop["desktop_ccd_1p_all_tools"])
        self.assertEqual(expanded.pop("id"), "desktop_ccd_1p_all_tools")
        expanded["env"] = dict(expanded["env"])
        self.assertEqual(expanded["env"].pop("ENABLE_TOOL_SEARCH"), "false")
        self.assertEqual(expanded, {k: v for k, v in desktop["desktop_ccd_1p"].items() if k != "id"})
        with tempfile.TemporaryDirectory() as work_dir:
            for language, builder in (("ts", capture_sdk.build_ts_probes), ("py", capture_sdk.build_py_probes)):
                with self.subTest(language=language):
                    probes = {s["id"]: s for s in builder(work_dir)}
                    base = probes[f"sdk_{language}_query_sonnet"]
                    all_tools = probes[f"sdk_{language}_query_all_tools"]
                    self.assertEqual(all_tools["env"], {**base["env"], "ENABLE_TOOL_SEARCH": "false"})
                    with open(base["script"], encoding="utf-8") as f:
                        base_script = f.read()
                    with open(all_tools["script"], encoding="utf-8") as f:
                        self.assertEqual(f.read(), base_script)


@unittest.skipIf(os.name == "nt", "POSIX PTY contract")
class PtyCaptureTests(unittest.TestCase):
    def test_real_pty_capture_and_bounded_shutdown(self):
        setup = (
            "import json, os, signal, socket, time, urllib.parse; "
            "assert all(os.isatty(fd) for fd in (0, 1, 2)); "
            "home = os.environ['HOME']; assert home == os.path.realpath(home) == os.getcwd(); "
            "config = json.load(open(os.path.join(home, '.claude.json'))); "
            "assert config['theme'] == 'dark'; "
            "assert config['projects'][home]['hasTrustDialogAccepted']; "
            "assert config['projects'][home]['hasCompletedProjectOnboarding']; "
            "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
        )
        request = (
            "os.write(1, b'x' * 131072); "
            "proxy = urllib.parse.urlsplit(os.environ['HTTP_PROXY']); "
            "s = socket.create_connection((proxy.hostname, proxy.port)); "
            "s.sendall(b'POST /v1/messages HTTP/1.1\\r\\nHost: localhost\\r\\nContent-Length: 2\\r\\n\\r\\n{}'); "
            "assert b'200 OK' in s.recv(4096); s.close(); "
        )
        with tempfile.TemporaryDirectory() as cert_dir:
            for mode, action, timed_out, count in (
                ("capture", request + "time.sleep(30)", False, 1),
                ("timeout", "time.sleep(30)", True, 0),
                ("exit", "os.write(2, b'early exit'); raise SystemExit(7)", False, 0),
            ):
                with self.subTest(mode=mode):
                    result = oc.capture_scenario(sys.executable, cert_dir, mode, ["-c", setup + action],
                                                 use_pty=True, timeout=1)
                    self.assertEqual(result["pty_mode"], "posix_pty")
                    self.assertEqual(result["timed_out"], timed_out)
                    self.assertEqual(result["messages_count"], count)
                    if mode == "capture":
                        self.assertLess(result["returncode"], 0)
                        self.assertEqual(result["messages"][0]["http"]["path"], "/v1/messages")
                    if mode == "exit":
                        self.assertEqual(result["returncode"], 7)
                        self.assertIn("early exit", result["stderr_tail"])


if __name__ == "__main__":
    unittest.main()
