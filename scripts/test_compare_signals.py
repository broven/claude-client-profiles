#!/usr/bin/env python3
"""Public-contract tests for archived profile signal comparison."""

import copy
import os
import sys
import unittest

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

import compare_profiles as cp  # noqa: E402


def message(headers, betas, keys, **body):
    return {
        "http": {"header_order": [h for h, _ in headers], "request_headers": headers},
        "body_shape": {"anthropic_beta_ordered": betas, "top_level_key_order": keys, **body},
    }


def profile(msg, **fields):
    return {"scenarios": {"cli_oauth_sonnet_stream": {"messages": [msg]}}, **fields}


def schema(props, top_keys, required):
    return {"top_keys": top_keys, "input_properties": props, "required": required}


class CompareSignalsTests(unittest.TestCase):
    def test_static_headers(self):
        dynamic = [
            "authorization", "x-api-key", "cookie", "content-length", "host", "user-agent",
            "x-stainless-os", "x-stainless-arch", "x-stainless-package-version",
            "x-stainless-runtime-version", "x-stainless-runtime", "x-stainless-lang",
            "x-stainless-retry-count", "x-stainless-timeout", "anthropic-beta",
            "anthropic-client-version", "x-claude-code-session-id", "x-claude-code-prompt-id",
            "x-client-request-id", "x-claude-code-agent-id", "x-claude-code-prev-tool-durations",
        ]
        static = {
            "Accept": "application/json", "Accept-Encoding": "gzip, deflate",
            "anthropic-dangerous-direct-browser-access": "true", "anthropic-version": "2023-06-01",
            "Connection": "keep-alive", "Content-Type": "application/json", "X-App": "cli",
            "x-claude-code-request-class": "interactive", "x-claude-code-sandy-plover": "enabled",
            "x-claude-1p-request-class": "opaque-static",
            "anthropic-client-platform": "desktop",
        }
        headers = [[h.upper(), "dynamic"] for h in dynamic] + list(static.items())
        headers += [[f"X-Placeholder-{i}", p] for i, p in enumerate(
            ["<uuid>", "<int>", "<hex-id>", "<redacted:token>"])]
        result = cp.extract_static_headers(message(headers, [], []))
        expected = {k.lower(): v for k, v in sorted(static.items(), key=lambda kv: kv[0].lower())}
        self.assertEqual(result, expected)
        self.assertEqual(list(result), sorted(result))
        self.assertEqual(cp.extract_static_headers(None), {})

    def test_deferred_and_schema_extraction(self):
        first = message([], [], [], tools={
            "deferred_tool_names": [" Write ", "Read", "MCP__custom__ping", None, "Read"],
            "builtin_tool_schemas": {"Read": schema(["path"], ["name"], ["path"]),
                                     "mcp__custom__ping": schema(["secret"], [], [])},
        })
        second = message([], [], [], tools={
            "deferred_tool_names": ["Bash"],
            "builtin_tool_schemas": {"Read": {**schema(["offset", "path"], ["input_schema"], []),
                                             "type": "custom"},
                                     "Bash": schema(["command"], ["name"], [])},
        })
        pr = profile(first)
        pr["scenarios"]["secondary"] = {"messages": [second]}
        self.assertEqual(cp.extract_profile_deferred_tools(pr), ["Bash", "Read", "Write"])
        schemas = cp.extract_profile_tool_schemas(pr)
        self.assertEqual(list(schemas), ["Bash", "Read"])
        self.assertEqual(schemas["Read"], {**schema(["offset", "path"], ["input_schema", "name"], ["path"]),
                                           "type": "custom"})
        for top in ([], [" Edit ", "Edit", "mcp__skip__tool"]):
            with self.subTest(top=top):
                self.assertEqual(cp.extract_profile_deferred_tools({**pr, "deferred_tool_names": top}),
                                 [] if not top else ["Edit"])
        self.assertEqual(cp.extract_profile_tool_schemas({**pr, "builtin_tool_schemas": {}}), {})
        self.assertEqual(cp.extract_profile_tool_schemas({**pr, "builtin_tool_schemas": {
            " Write ": schema(["z", "a", "a"], ["name", "name"], ["a"]), "Read": None,
        }}), {"Write": schema(["a", "z"], ["name"], ["a"])})
        self.assertEqual(cp.extract_profile_deferred_tools({}), [])
        self.assertEqual(cp.extract_profile_tool_schemas({}), {})

    def test_system_and_nested_shapes(self):
        cases = [
            ({}, None), ({"system": "legacy"}, None),
            ({"system": {"type": "string", "prefix": "identity"}},
             {"type": "string", "block_count": 1, "prefix": "identity"}),
            ({"system": {"type": "array", "blocks": [
                {"is_billing_header": True, "keys": ["text", "type"], "billing_header": {"has_cch": True}},
                {"keys": ["type", "text", "cache_control"], "text_prefix": "identity",
                 "cache_control": {"type": "ephemeral"}},
            ]}}, {"type": "array", "block_count": 2, "blocks": [
                {"is_billing_header": True, "keys": ["text", "type"], "cache_control": None},
                {"is_billing_header": False, "keys": ["type", "text", "cache_control"],
                 "text_prefix": "identity", "cache_control": {"type": "ephemeral"}},
            ]}),
        ]
        for body, expected in cases:
            with self.subTest(body=body):
                self.assertEqual(cp.extract_system_shape(body), expected)
        body = {"thinking": {"type": "adaptive"}, "output_config": {"effort": "high"},
                "context_management": {"edit_types": ["clear_tool_uses", "clear_thinking"]},
                "diagnostics": {"keys": ["previous_message_id", "cache"]}}
        self.assertEqual(cp.extract_nested_body_shapes(body), {
            "thinking": {"type": "adaptive"}, "output_config": {"effort": "high"},
            "context_management_edits": ["clear_tool_uses", "clear_thinking"],
            "diagnostics_keys": ["cache", "previous_message_id"],
        })
        self.assertEqual(cp.extract_nested_body_shapes({}), {
            "thinking": None, "output_config": None, "context_management_edits": [], "diagnostics_keys": [],
        })

    def test_secondary_scenarios_and_endpoints(self):
        base = message([["Accept", "json"]], ["base"], ["model"])
        first = message([["ACCEPT", "json"], ["X-Extra", "yes"]], ["base", "beta-z"],
                        ["model", "diagnostics"], diagnostics={"field_types": {"null": "NoneType", "z": "str"}})
        second = message([["X-Another", "yes"]], ["beta-a"], ["thinking"],
                         diagnostics={"field_types": {"a": "dict"}})
        pr = {"other_endpoints_seen": ["", "GET /status"], "scenarios": {
            "primary": {"messages": [first], "other_endpoints_seen": ["POST /tokens"]},
            "z-extra": {"messages": [first, second]}, "empty": {"messages": []},
            "same": {"messages": [base]}, "a-extra": {"messages": [second]},
        }}
        result = cp.extract_secondary_scenarios(pr, "primary", ["Accept"], ["base"], ["model"])
        self.assertEqual(list(result), ["a-extra", "same", "z-extra"])
        self.assertEqual(result["same"], {})
        self.assertEqual(result["z-extra"], {
            "extra_headers": ["x-another", "x-extra"], "extra_betas": ["beta-a", "beta-z"],
            "extra_body_keys": ["diagnostics", "thinking"], "diagnostics_non_null_types": {"a": "dict", "z": "str"},
        })
        self.assertEqual(cp.extract_other_endpoints({"first": pr, "second": {
            "scenarios": {"other": {"other_endpoints_seen": ["GET /status", "POST /health", ""]}}},
        }), ["GET /status", "POST /health", "POST /tokens"])
        self.assertEqual(cp.extract_secondary_scenarios({}, "primary", [], [], []), {})

    def test_schema_diff(self):
        before = {"Read": schema(["old", "path"], ["name", "old_key"], ["old"]),
                  "Gone": schema(["x"], [], [])}
        after = {"Read": schema(["new", "path"], ["name", "new_key"], ["path"]),
                 "Added": schema(["y"], [], [])}
        self.assertEqual(cp.diff_tool_schemas(before, after), {
            "params_added": ["Read.new"], "params_removed": ["Read.old"],
            "top_keys_added": ["Read.new_key"], "top_keys_removed": ["Read.old_key"],
            "required_added": ["Read.path"], "required_removed": ["Read.old"],
        })
        self.assertTrue(all(not v for v in cp.diff_tool_schemas(None, after).values()))

    def test_review_boundaries(self):
        cases = [
            ("headers_removed", {"header_order": ["Accept", "X-App"]}, {"header_order": ["accept"]}, ["x-app"]),
            ("static_headers_changed", {"static_headers": {"x-app": "cli"}},
             {"static_headers": {"x-app": "desktop"}}, ["x-app: cli -> desktop"]),
            ("betas_added", {"anthropic_beta_ordered": []}, {"anthropic_beta_ordered": ["new"]}, ["new"]),
            ("betas_removed", {"anthropic_beta_ordered": ["old"]}, {"anthropic_beta_ordered": []}, ["old"]),
            ("billing_header_params_removed", {"billing_header": {"param_order": ["version", "entrypoint"]}},
             {"billing_header": {"param_order": ["version"]}}, ["entrypoint"]),
            ("billing_header_param_order_changed", {"billing_header": {"param_order": ["a", "b"]}},
             {"billing_header": {"param_order": ["b", "a"]}}, ["['a', 'b'] -> ['b', 'a']"]),
            ("system_shape_changed", {"system_shape": {"block_count": 1, "prefix": "old"}},
             {"system_shape": {"block_count": 2, "prefix": "new"}}, None),
            ("nested_body_shape_changed", {"nested_body_shapes": cp.extract_nested_body_shapes({})},
             {"nested_body_shapes": cp.extract_nested_body_shapes({"thinking": {"type": "adaptive"}})}, None),
            ("deferred_tools_removed", {"deferred_tool_names": ["Read", "Write"]},
             {"deferred_tool_names": [], "builtin_tool_names": ["Read"]}, ["Write"]),
            ("tool_schema_params_removed", {"builtin_tool_schemas": {"Read": schema(["old", "path"], ["name", "strict"], [])}},
             {"builtin_tool_schemas": {"Read": schema(["path"], ["name"], [])}}, ["Read.old", "top_key:Read.strict"]),
            ("secondary_scenario_signals_changed", {"secondary_scenarios": {"aux": {
                "extra_headers": ["x-old"], "extra_betas": ["old"]}}}, {"secondary_scenarios": {"aux": {
                    "extra_headers": ["x-new"], "extra_betas": ["new"]}}}, None),
            ("secondary_scenario_signals_changed", {"secondary_scenarios": {"aux": {}}},
             {"secondary_scenarios": {"aux": {"extra_betas": ["aux-feature-2026-12-01"]}}},
             ["aux.extra_betas_added: ['aux-feature-2026-12-01']"]),
            ("secondary_scenario_signals_changed",
             {"secondary_scenarios": {"aux": {"extra_betas": ["aux-feature-2026-12-01"]}}},
             {"secondary_scenarios": {"aux": {}}},
             ["aux.extra_betas_removed: ['aux-feature-2026-12-01']"]),
        ]
        for kind, before, after, items in cases:
            with self.subTest(kind=kind):
                result = cp.detect_version_boundaries({"2.0.1": before, "2.0.2": after})
                self.assertIsNone(result["derived_min_compatible_version"])
                self.assertEqual(result["observed_oldest_compatible_version"], "2.0.1")
                self.assertEqual(result["breaking_boundaries"], [])
                events = result["breaking_candidates"]
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0]["kind"], kind)
                self.assertEqual(events[0]["tier"], "needs_review")
                if items is not None:
                    self.assertEqual(events[0]["items"], items)
                else:
                    self.assertTrue(events[0]["items"])
        system = cp.detect_version_boundaries({"1.0.0": cases[6][1], "1.0.1": cases[6][2]})
        self.assertIn("block_count: 1 -> 2", system["breaking_candidates"][0]["items"])
        self.assertIn("identity_prefix: old -> new", system["breaking_candidates"][0]["items"])
        block_before = {"type": "array", "block_count": 1, "blocks": [{
            "keys": ["type", "text"], "is_billing_header": False, "cache_control": None, "text_prefix": "old"}]}
        block_after = {"type": "array", "block_count": 1, "blocks": [{
            "keys": ["type", "text"], "is_billing_header": False,
            "cache_control": {"type": "ephemeral"}, "text_prefix": "new"}]}
        block_result = cp.detect_version_boundaries({"1.0.0": {"system_shape": block_before},
                                                    "1.0.1": {"system_shape": block_after}})
        self.assertEqual(block_result["breaking_candidates"][0]["items"], [
            "block[0].cache_control: None -> {'type': 'ephemeral'}", "block[0].text_prefix: old -> new"])
        secondary = cp.detect_version_boundaries({"1.0.0": cases[10][1], "1.0.1": cases[10][2]})
        self.assertEqual(secondary["breaking_candidates"][0]["items"], [
            "aux.extra_headers_added: ['x-new']", "aux.extra_headers_removed: ['x-old']",
            "aux.extra_betas_added: ['new']", "aux.extra_betas_removed: ['old']",
        ])
        for key in ("thinking", "output_config", "context_management_edits", "diagnostics_keys"):
            with self.subTest(nested_key=key):
                result = cp.detect_version_boundaries({"1.0.0": {"nested_body_shapes": {key: None}},
                                                       "1.0.1": {"nested_body_shapes": {key: ["new"]}}})
                self.assertEqual(result["breaking_candidates"][0]["items"], [f"{key}: None -> ['new']"])

    def test_absent_signals_and_tool_promotion_do_not_report(self):
        cases = [
            ({}, {}),
            ({"deferred_tool_names": ["Read"]}, {"deferred_tool_names": [], "builtin_tool_names": ["Read"]}),
            ({"builtin_tool_names": ["Edit", "ToolSearch"], "deferred_tool_names": []},
             {"builtin_tool_names": ["ToolSearch"], "deferred_tool_names": ["Edit"]}),
            ({"deferred_tool_names": ["Read"]}, {}),
            ({"anthropic_beta_ordered": ["old"]}, {}),
            ({}, {"anthropic_beta_ordered": ["new"]}),
            ({"anthropic_beta_ordered": None}, {"anthropic_beta_ordered": ["new"]}),
            ({"anthropic_beta_ordered": []}, {"anthropic_beta_ordered": []}),
            ({"static_headers": {"accept": "json"}}, {"static_headers": {"x-app": "cli"}}),
            ({"system_shape": {"block_count": 1}}, {}),
            ({"nested_body_shapes": {"thinking": {"type": "adaptive"}}}, {}),
            ({"builtin_tool_schemas": {"Read": schema(["path"], [], [])}}, {"builtin_tool_schemas": {}}),
            ({"secondary_scenarios": {"old": {"extra_headers": ["x-old"]}}},
             {"secondary_scenarios": {"new": {"extra_headers": ["x-new"]}}}),
            ({"billing_header": {"param_order": ["a"]}}, {"billing_header": {"param_order": []}}),
            ({"tls": {"canonical_ja4": "old", "alpn_offered": ["h2"]}}, {"tls": {}}),
            ({"bun_version": "1.0", "software_triple": {"stainless_package_version": "1.0"}}, {}),
            ({"header_order": ["Accept", "X-App"]}, {"header_order": ["ACCEPT", "x-app"]}),
        ]
        for before, after in cases:
            with self.subTest(before=before, after=after):
                result = cp.detect_version_boundaries({"1.0.0": before, "1.0.1": after})
                self.assertEqual(result["breaking_candidates"], [])
                self.assertEqual(result["runtime_changes"], [])
                self.assertIsNone(result["derived_min_compatible_version"])

    def test_runtime_changes(self):
        before = {"tls": {"canonical_ja4": "old", "alpn_offered": ["h2", "http/1.1"]},
                  "bun_version": "1.0", "software_triple": {"stainless_package_version": "0.1",
                                                             "stainless_runtime_version": "1.0"},
                  "header_order": ["Accept", "X-App"]}
        after = {"tls": {"canonical_ja4": "new", "alpn_offered": ["http/1.1", "h2"]},
                 "bun_version": "1.1", "software_triple": {"stainless_package_version": "0.2",
                                                           "stainless_runtime_version": "1.1"},
                 "header_order": ["x-app", "accept"]}
        result = cp.detect_version_boundaries({"1.0.0": before, "1.0.1": after})
        self.assertEqual({r["kind"] for r in result["runtime_changes"]}, {
            "tls_ja4_changed", "tls_alpn_changed", "bun_version_changed", "stainless_sdk_changed",
            "header_order_reordered",
        })
        self.assertTrue(all(r["tier"] == "runtime_info" and r["items"] for r in result["runtime_changes"]))
        self.assertEqual(result["breaking_candidates"], [])
        self.assertIsNone(result["derived_min_compatible_version"])

    def test_version_markdown(self):
        before_msg = message([["Accept", "json"], ["X-Old", "old"],
                              ["X-Stainless-Package-Version", "0.1"], ["X-Stainless-Runtime-Version", "1.0"]],
                             ["base"], ["model"], system={"type": "string", "prefix": "old"},
                             billing_header={"param_order": ["a", "b"]}, thinking={"type": "enabled"})
        after_msg = message([["Accept", "text"], ["X-New", "new"],
                             ["X-Stainless-Package-Version", "0.2"], ["X-Stainless-Runtime-Version", "1.1"]],
                            ["base"], ["model"], system={"type": "string", "prefix": "new"},
                            billing_header={"param_order": ["b", "a"]}, thinking={"type": "adaptive"},
                            output_config={"effort": "high"}, context_management={"edit_types": ["clear"]},
                            diagnostics={"keys": ["previous_message_id"]})
        before = profile(before_msg, binary={"bun_version": "1.0"}, deferred_tool_names=["Read", "Write"],
                         builtin_tool_schemas={"Read": schema(["old"], ["old_key"], [])})
        after = profile(after_msg, binary={"bun_version": "1.1"}, deferred_tool_names=["Bash"],
                        builtin_tool_names=["Read"], builtin_tool_schemas={"Read": schema(["new"], ["new_key"], [])})
        before["scenarios"]["aux"] = {"messages": [message([["X-Aux-Old", "yes"]], ["old"], ["model"])],
                                     "other_endpoints_seen": ["GET /old"]}
        after["scenarios"]["aux"] = {"messages": [message([["X-Aux-New", "yes"]], ["new"], ["model"])],
                                    "other_endpoints_seen": ["GET /new"]}
        md = cp.build_version_diff_markdown("1.0.0", "1.0.1", before, after, "linux-x64")
        for label in ("bun_version", "X-Stainless-Package-Version", "X-Stainless-Runtime-Version",
                      "headers_added", "headers_removed", "static_headers_changed", "billing_header",
                      "system_shape", "thinking", "output_config", "context_management_edits", "diagnostics_keys",
                      "deferred_tools_removed", "deferred_tools_added", "params_removed", "params_added",
                      "top_keys_removed", "top_keys_added", "secondary_scenarios", "extra_headers",
                      "extra_betas", "other_endpoints_seen"):
            with self.subTest(label=label):
                self.assertIn(label, md)
        self.assertIn("`deferred_tools_removed`: `['Write']`", md)
        self.assertIn("Read.old", md)
        self.assertIn("GET /new", md)
        unchanged = cp.build_version_diff_markdown("1.0.0", "1.0.1", before, copy.deepcopy(before), "linux-x64")
        self.assertNotIn("static_headers_changed", unchanged)
        self.assertNotIn("deferred_tools_removed", unchanged)

        moved_prev = profile(before_msg, builtin_tool_names=["Edit", "ToolSearch"], deferred_tool_names=[])
        moved_cur = profile(before_msg, builtin_tool_names=["ToolSearch"], deferred_tool_names=["Edit"])
        moved_md = cp.build_version_diff_markdown("1.0.0", "1.0.1", moved_prev, moved_cur, "linux-x64")
        self.assertIn("`tools_removed`: `[]`", moved_md)
        self.assertIn("`tools_moved_to_deferred`: `['Edit']`", moved_md)

    def test_real_archive_manifest(self):
        manifest = cp.build_runtime_manifest(os.path.join(SCRIPT_DIR, "..", "profiles"))
        self.assertEqual(set(manifest["clients"]), set(cp.CLIENT_DEFAULTS))
        new_fields = {"static_headers", "system_shape", "nested_body_shapes", "deferred_tool_names",
                      "builtin_tool_schemas", "secondary_scenarios", "other_endpoints_seen"}
        for client, node in manifest["clients"].items():
            with self.subTest(client=client):
                self.assertIn("runtime_changes", node)
                self.assertTrue(node["versions"])
                for entry in node["versions"].values():
                    self.assertTrue(new_fields <= entry.keys())
        versions = manifest["clients"]["claude-code-cli"]["versions"]
        self.assertTrue({"2.1.355", "2.1.357"} <= versions.keys())
        expected_custom_scenarios = {
            "2.1.355": "cli_oauth_custom_base_url",
            "2.1.357": "cli_interactive_custom_base_url",
            "2.1.358": "cli_interactive_custom_base_url",
        }
        for version, expected_sc in expected_custom_scenarios.items():
            if version not in versions:
                continue
            with self.subTest(version=version):
                access = versions[version]["access_profiles"]
                self.assertEqual(access["direct_oauth"]["scenario"], versions[version]["primary_scenario"])
                self.assertEqual(access["custom_endpoint"]["scenario"], expected_sc)
                self.assertTrue(access["custom_endpoint"]["header_order"])
        # 2.1.357 -> 2.1.358 should not emit a false-positive custom_endpoint_profile_changed
        self.assertFalse(any(
            c.get("from_version") == "2.1.357" and c.get("to_version") == "2.1.358"
            and c.get("kind") == "custom_endpoint_profile_changed"
            for c in manifest["clients"]["claude-code-cli"]["breaking_candidates"]
        ))

    def test_cli_primary_scenario_preference_and_legacy_fallback(self):
        preferred = "cli_interactive_sonnet_stream"
        fallback = "cli_oauth_sonnet_stream"
        interactive = message([['X-App', 'cli'], ['x-claude-code-request-class', 'external']], [],
                              ['model', 'thinking', 'metadata'],
                              thinking={"type": "adaptive", "display": "updates"},
                              billing_header={"cc_entrypoint": "cli", "param_order": ["cc_entrypoint"]},
                              metadata={"user_id_format": "json_string", "user_id_key_order": ["cc_entrypoint"]})
        legacy = message([['X-App', 'cli']], [], ['model'],
                         billing_header={"cc_entrypoint": "sdk-cli", "param_order": ["cc_entrypoint"]})
        cases = [
            ({"cli_apikey_firstparty": {"messages": []}, fallback: {"messages": [legacy]},
              preferred: {"messages": [interactive]}}, preferred, "cli", {"type": "adaptive", "display": "updates"}),
            ({"cli_apikey_firstparty": {"messages": []}, fallback: {"messages": [legacy]}},
             fallback, "sdk-cli", None),
        ]
        for scenarios, expected, entrypoint, thinking in cases:
            with self.subTest(expected=expected):
                profiles = {"darwin-arm64": {"scenarios": scenarios}}
                self.assertEqual(cp._pick_primary_scenario(profiles, preferred, [fallback]), expected)
                entry = cp.extract_version_manifest_entry("claude-code-cli", "2.1.357", profiles)
                self.assertEqual(entry["primary_scenario"], expected)
                self.assertEqual(entry["billing_header"]["cc_entrypoint"], entrypoint)
                self.assertEqual(entry["nested_body_shapes"]["thinking"], thinking)
                expected_headers = {"x-app": "cli"}
                if expected == preferred:
                    expected_headers["x-claude-code-request-class"] = "external"
                self.assertEqual(entry["static_headers"], expected_headers)
                self.assertIn(f"Primary Scenario (`{expected}`)",
                              cp.build_version_diff_markdown("2.1.355", "2.1.357", profiles["darwin-arm64"],
                                                             profiles["darwin-arm64"], "darwin-arm64"))
        self.assertEqual(cp._pick_primary_scenario({"linux-x64": {"scenarios": {"first": {}}}}, preferred, [fallback]), "first")

    def test_custom_endpoint_profile_selection(self):
        interactive, legacy = "cli_interactive_custom_base_url", "cli_oauth_custom_base_url"
        msg = message([["Accept", "json"], ["Authorization", "<redacted:token>"]], ["base"], ["model"],
                      metadata={"user_id_format": "json_string", "user_id_key_order": ["device_id"]},
                      billing_header={"param_order": ["cc_entrypoint"], "cc_entrypoint": "cli"},
                      system={"type": "string", "prefix": "identity"}, thinking={"type": "adaptive"})
        msg["http"]["path"] = "/v1/messages?beta=true"
        unrelated = copy.deepcopy(msg)
        unrelated["http"]["path"] = "/v1/messages/count_tokens"
        cases = [
            ({interactive: {"messages": [unrelated, msg]}, legacy: {"messages": [msg]}}, interactive),
            ({legacy: {"messages": [msg]}}, legacy),
            ({interactive: {"messages": []}, legacy: {"messages": [msg]}}, legacy),
            ({interactive: {"messages": [unrelated]}, legacy: {"messages": [msg]}}, legacy),
            ({}, None), ({interactive: {"messages": [unrelated]}}, None),
        ]
        for scenarios, expected in cases:
            with self.subTest(expected=expected, scenarios=list(scenarios)):
                pr = profile(message([], [], []))
                pr["scenarios"].update(scenarios)
                result = cp.extract_custom_endpoint_profile(pr)
                entry = cp.extract_version_manifest_entry("claude-code-cli", "2.1.357", {"darwin-arm64": pr})
                if expected is None:
                    self.assertIsNone(result)
                    self.assertNotIn("access_profiles", entry)
                    continue
                self.assertEqual(result, {
                    "scenario": expected, "header_order": ["Accept", "Authorization"],
                    "anthropic_beta_ordered": ["base"], "static_headers": {"accept": "json"},
                    "billing_header": {"param_order": ["cc_entrypoint"], "cc_entrypoint": "cli"},
                    "metadata_user_id_format": "json_string", "metadata_user_id_keys": ["device_id"],
                    "system_shape": {"type": "string", "block_count": 1, "prefix": "identity"},
                    "nested_body_shapes": {"thinking": {"type": "adaptive"}, "output_config": None,
                                           "context_management_edits": [], "diagnostics_keys": []},
                    "top_level_key_order": ["model"],
                })
                self.assertEqual(entry["access_profiles"], {
                    "direct_oauth": {"scenario": "cli_oauth_sonnet_stream"}, "custom_endpoint": result,
                })
                self.assertEqual(entry["header_order"], [])

    def test_custom_endpoint_review_and_markdown(self):
        base = {"header_order": ["Accept", "X-App"], "anthropic_beta_ordered": ["base"],
                "metadata_user_id_keys": ["device_id"], "top_level_key_order": ["model"],
                "system_shape": {"type": "array", "block_count": 1, "blocks": [{
                    "text_prefix": "identity", "cache_control": None}]}}
        cases = [
            ("header_order", ["Accept", "X-New"], ["header_order_added", "header_order_removed"]),
            ("anthropic_beta_ordered", ["new"], ["anthropic_beta_ordered_added", "anthropic_beta_ordered_removed"]),
            ("metadata_user_id_keys", ["account_id"], ["metadata_user_id_keys_added", "metadata_user_id_keys_removed"]),
            ("top_level_key_order", ["messages"], ["top_level_key_order_added", "top_level_key_order_removed"]),
            ("system_shape", {**base["system_shape"], "block_count": 2,
                              "blocks": [base["system_shape"]["blocks"][0], {}]}, ["system_shape.block_count"]),
            ("system_shape", {**base["system_shape"], "blocks": [{
                "text_prefix": "new", "cache_control": {"type": "ephemeral"}}]},
             ["system_shape.block[0].cache_control", "system_shape.block[0].text_prefix"]),
        ]
        for field, value, labels in cases:
            with self.subTest(field=field, value=value):
                changed = {**base, field: value}
                result = cp.detect_version_boundaries({
                    "2.1.355": {"access_profiles": {"custom_endpoint": base}},
                    "2.1.357": {"access_profiles": {"custom_endpoint": changed}},
                })
                self.assertIsNone(result["derived_min_compatible_version"])
                self.assertEqual(result["breaking_boundaries"], [])
                self.assertEqual(len(result["breaking_candidates"]), 1)
                event = result["breaking_candidates"][0]
                self.assertEqual(event["kind"], "custom_endpoint_profile_changed")
                self.assertEqual(event["tier"], "needs_review")
                for label in labels:
                    self.assertTrue(any(item.startswith(label + ":") for item in event["items"]))
                profiles = []
                for custom in (base, changed):
                    msg = message([], [], [])
                    msg["http"].update(path="/v1/messages", header_order=custom["header_order"])
                    msg["body_shape"].update(
                        anthropic_beta_ordered=custom["anthropic_beta_ordered"],
                        top_level_key_order=custom["top_level_key_order"],
                        metadata={"user_id_key_order": custom["metadata_user_id_keys"]},
                        system={"type": "array", "blocks": custom["system_shape"]["blocks"]})
                    pr = profile(message([], [], []))
                    pr["scenarios"]["cli_oauth_custom_base_url"] = {"messages": [msg]}
                    profiles.append(pr)
                md = cp.build_version_diff_markdown("2.1.355", "2.1.357", *profiles, "darwin-arm64")
                self.assertIn("## Custom Endpoint Profile (ANTHROPIC_BASE_URL)", md)
                for label in labels:
                    self.assertIn(label, md)

    def test_custom_endpoint_missing_and_reordering_do_not_report(self):
        custom = {"header_order": ["Accept", "X-App"], "anthropic_beta_ordered": ["a", "b"],
                  "metadata_user_id_keys": ["device_id", "account_id"], "top_level_key_order": ["model", "messages"]}
        captured = {"access_profiles": {"custom_endpoint": custom}}
        reordered = {"access_profiles": {"custom_endpoint": {
            "header_order": ["x-app", "ACCEPT"], "anthropic_beta_ordered": ["b", "a"],
            "metadata_user_id_keys": ["account_id", "device_id"], "top_level_key_order": ["messages", "model"]}}}
        for before, after in (({}, {}), ({}, captured), (captured, {}), (captured, reordered),
                              ({"access_profiles": {"custom_endpoint": None}}, captured),
                              ({"access_profiles": None}, captured)):
            with self.subTest(before=before, after=after):
                result = cp.detect_version_boundaries({"2.1.355": before, "2.1.357": after})
                self.assertEqual(result["breaking_candidates"], [])
                self.assertIsNone(result["derived_min_compatible_version"])
        msg = message([], [], [])
        msg["http"]["path"] = "/v1/messages"
        pr = profile(msg)
        pr["scenarios"]["cli_oauth_custom_base_url"] = {"messages": [msg]}
        for before, after in ((pr, copy.deepcopy(pr)), (pr, profile(msg)), (profile(msg), pr)):
            md = cp.build_version_diff_markdown("2.1.355", "2.1.357", before, after, "darwin-arm64")
            self.assertNotIn("## Custom Endpoint Profile", md)

    def test_manifest_platform_union(self):
        first = profile(message([["Accept", "json"]], [], ["model"]),
                        deferred_tool_names=["Read"], builtin_tool_schemas={"Read": schema(["path"], ["name"], ["path"])})
        second = profile(message([], [], []), deferred_tool_names=["Write"],
                         builtin_tool_schemas={"Read": schema(["offset"], ["input_schema"], [])})
        second["scenarios"]["aux"] = {"other_endpoints_seen": ["GET /health"]}
        entry = cp.extract_version_manifest_entry("claude-code-cli", "1.0.0", {"darwin-arm64": first, "linux-x64": second})
        self.assertEqual(entry["deferred_tool_names"], ["Read", "Write"])
        self.assertEqual(entry["builtin_tool_schemas"], {"Read": schema(["offset", "path"], ["input_schema", "name"], ["path"])})
        self.assertEqual(entry["static_headers"], {"accept": "json"})
        self.assertEqual(entry["other_endpoints_seen"], ["GET /health"])


    def test_custom_endpoint_prefers_interactive_platform_and_skips_cross_scenario_diff(self):
        interactive, legacy = "cli_interactive_custom_base_url", "cli_oauth_custom_base_url"
        msg_legacy = message([["Accept", "json"]], ["base"], ["model"],
                             system={"type": "array", "blocks": [{"text_prefix": "sdk-prefix", "cache_control": None}]})
        msg_legacy["http"]["path"] = "/v1/messages"
        msg_inter = message([["Accept", "json"]], ["base", "afk-mode-2026-01-31"], ["model", "safeguards"],
                            system={"type": "array", "blocks": [{"text_prefix": "cli-prefix", "cache_control": None}]})
        msg_inter["http"]["path"] = "/v1/messages"

        # When darwin-arm64 only has the legacy scenario while linux-x64 has the interactive one,
        # extract_version_manifest_entry must pick the interactive custom_endpoint scenario.
        darwin_old = profile(message([], [], []))
        darwin_old["scenarios"][legacy] = {"messages": [msg_legacy]}
        linux_new = profile(message([], [], []))
        linux_new["scenarios"][interactive] = {"messages": [msg_inter]}
        linux_new["scenarios"][legacy] = {"messages": [msg_legacy]}

        entry = cp.extract_version_manifest_entry(
            "claude-code-cli", "2.1.357", {"darwin-arm64": darwin_old, "linux-x64": linux_new}
        )
        self.assertEqual(entry["access_profiles"]["custom_endpoint"]["scenario"], interactive)
        self.assertIn("safeguards", entry["access_profiles"]["custom_endpoint"]["top_level_key_order"])

        # Cross-scenario comparisons (legacy vs interactive) must not emit false-positive drift.
        prev_legacy = {"access_profiles": {"custom_endpoint": cp.extract_custom_endpoint_profile(darwin_old)}}
        cur_inter = {"access_profiles": {"custom_endpoint": cp.extract_custom_endpoint_profile(linux_new)}}
        res = cp.detect_version_boundaries({"2.1.357": prev_legacy, "2.1.358": cur_inter})
        self.assertEqual(res["breaking_candidates"], [])

        md = cp.build_version_diff_markdown("2.1.357", "2.1.358", darwin_old, linux_new, "darwin-arm64")
        self.assertNotIn("## Custom Endpoint Profile", md)

if __name__ == "__main__":
    unittest.main()
