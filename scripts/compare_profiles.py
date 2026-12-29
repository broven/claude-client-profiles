#!/usr/bin/env python3
"""Compare captured platform profiles for a release version, emit
cross-platform-diff.md (and version-diff.md vs previous archived version),
update profiles/<client>/latest.json, and regenerate profiles/runtime-manifest.json.
"""

import argparse
import json
import os
import re
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import offline_capture as oc  # noqa: E402

CLIENT_DEFAULTS = {
    "claude-code-cli": {
        "title": "Claude Code CLI",
        "primary_scenario": "cli_interactive_sonnet_stream",
        "fallback_primary_scenarios": ["cli_oauth_sonnet_stream"],
    },
    "claude-agent-sdk-ts": {
        "title": "Claude Agent SDK (TypeScript)",
        "primary_scenario": "sdk_ts_query_sonnet",
    },
    "claude-agent-sdk-py": {
        "title": "Claude Agent SDK (Python)",
        "primary_scenario": "sdk_py_query_sonnet",
    },
    "claude-desktop": {
        "title": "Claude Desktop (Embedded CCD)",
        "primary_scenario": "desktop_ccd_1p",
    },
}

CUSTOM_ENDPOINT_SCENARIOS = ("cli_interactive_custom_base_url", "cli_oauth_custom_base_url")

TLS_COMPARE_FIELDS = [
    "tls_version",
    "ja3",
    "ja3_hash",
    "ja4",
    "ja4_r",
    "cipher_suites",
    "extensions",
    "extension_names",
    "curves",
    "curve_names",
    "key_share_groups",
    "signature_algorithms_hex",
    "signature_algorithm_names",
    "supported_versions",
    "alpn_offered",
    "grease_present",
    "padding_len",
]

# Known static/transport/telemetry headers that do not indicate a structural
# breaking change when introduced or reordered across adjacent patch releases.
KNOWN_SAFE_HEADERS = {
    "accept",
    "accept-encoding",
    "anthropic-beta",
    "anthropic-client-platform",
    "anthropic-client-version",
    "anthropic-dangerous-direct-browser-access",
    "anthropic-version",
    "authorization",
    "connection",
    "content-length",
    "content-type",
    "host",
    "user-agent",
    "x-api-key",
    "x-app",
    "x-claude-code-agent-id",
    "x-claude-code-agent-type",
    "x-claude-code-prev-tool-durations",
    "x-claude-code-prompt-id",
    "x-claude-code-request-class",
    "x-claude-code-sandy-plover",
    "x-claude-code-session-id",
    "x-client-request-id",
    "x-claude-1p-request-class",
    "x-stainless-arch",
    "x-stainless-lang",
    "x-stainless-os",
    "x-stainless-package-version",
    "x-stainless-retry-count",
    "x-stainless-runtime",
    "x-stainless-runtime-version",
    "x-stainless-timeout",
}

DYNAMIC_HEADER_KEYS = {
    "authorization", "x-api-key", "cookie", "content-length", "host", "user-agent",
    "x-stainless-os", "x-stainless-arch", "x-stainless-package-version",
    "x-stainless-runtime-version", "x-stainless-runtime", "x-stainless-lang",
    "x-stainless-retry-count", "x-stainless-timeout", "anthropic-beta",
    "anthropic-client-version", "x-claude-code-session-id", "x-claude-code-prompt-id",
    "x-client-request-id", "x-claude-code-agent-id", "x-claude-code-prev-tool-durations",
}

KNOWN_OPTIONAL_BODY_KEYS = {
    "context_management",
    "diagnostics",
    "max_tokens",
    "messages",
    "metadata",
    "model",
    "output_config",
    "stream",
    "system",
    "thinking",
    "tool_choice",
    "tools",
}

SAFE_SUPPLEMENT_HEADER_KEYS = (
    "x-claude-code-request-class",
)


def _semver_key(v: str) -> tuple:
    parts = re.findall(r"\d+", v)
    return tuple(int(p) for p in parts) if parts else (0,)


def _first_message(profile: dict, scenario_id: str) -> dict | None:
    sc = profile.get("scenarios", {}).get(scenario_id)
    if not sc:
        return None
    msgs = sc.get("messages", [])
    return msgs[0] if msgs else None


def _headers_map(msg: dict | None) -> dict[str, str]:
    if not msg:
        return {}
    return {k: v for k, v in msg.get("http", {}).get("request_headers", [])}


def _headers_map_lower(msg: dict | None) -> dict[str, str]:
    if not msg:
        return {}
    return {k.lower(): v for k, v in msg.get("http", {}).get("request_headers", [])}


def _extract_billing_header(body_shape: dict) -> dict | None:
    if not body_shape:
        return None
    direct = body_shape.get("billing_header")
    if isinstance(direct, dict):
        return direct
    sys_info = body_shape.get("system")
    if isinstance(sys_info, dict):
        if isinstance(sys_info.get("billing_header"), dict):
            return sys_info["billing_header"]
        for blk in sys_info.get("blocks") or []:
            if isinstance(blk, dict) and blk.get("is_billing_header") and isinstance(blk.get("billing_header"), dict):
                return blk["billing_header"]
    return None


def _pick_primary_scenario(profiles: dict[str, dict], preferred: str | None,
                           fallbacks: list[str] | None = None) -> str:
    for candidate in ([preferred] if preferred else []) + list(fallbacks or []):
        for pr in profiles.values():
            if candidate in pr.get("scenarios", {}):
                return candidate
    for pr in profiles.values():
        keys = list(pr.get("scenarios", {}).keys())
        if keys:
            return keys[0]
    return preferred or "cli_oauth_sonnet_stream"


def _is_platform_json(filename: str) -> bool:
    return filename.endswith(".json") and filename != "inventory.json"


def extract_profile_builtin_tools(profile: dict) -> list[str]:
    """Return sorted unique built-in tool names recorded in a platform profile."""
    if not isinstance(profile, dict):
        return []
    top = profile.get("builtin_tool_names")
    if isinstance(top, list):
        return sorted({name.strip() for name in top if oc.is_builtin_tool_name(name)})
    return oc.summarize_builtin_tools(profile.get("scenarios") or {})


def _profile_messages(profile: dict):
    scenarios = profile.get("scenarios") or {}
    for scenario in sorted(scenarios):
        entry = scenarios[scenario]
        if not isinstance(entry, dict):
            continue
        for msg in entry.get("messages") or []:
            if isinstance(msg, dict):
                yield msg


def extract_profile_deferred_tools(profile: dict) -> list[str]:
    top = profile.get("deferred_tool_names")
    if isinstance(top, list):
        return sorted({name.strip() for name in top if oc.is_builtin_tool_name(name)})
    found = set()
    for msg in _profile_messages(profile):
        tools = (msg.get("body_shape") or {}).get("tools") or {}
        names = tools.get("deferred_tool_names")
        if isinstance(names, list):
            found.update(name.strip() for name in names if oc.is_builtin_tool_name(name))
    return sorted(found)


def _merge_tool_schemas(sources) -> dict[str, dict]:
    merged = {}
    for source in sources:
        if not isinstance(source, dict):
            continue
        valid_schemas = ((name, schema) for name, schema in source.items()
                         if oc.is_builtin_tool_name(name) and isinstance(schema, dict))
        for name, schema in sorted(valid_schemas):
            entry = merged.setdefault(name.strip(), {})
            for field in ("top_keys", "input_properties", "required"):
                values = schema.get(field)
                valid = {v for v in values if isinstance(v, str)} if isinstance(values, list) else set()
                entry[field] = sorted(set(entry.get(field) or []) | valid)
            type_value = schema.get("type")
            if isinstance(type_value, str) and type_value and not entry.get("type"):
                entry["type"] = type_value
    return {name: merged[name] for name in sorted(merged)}


def extract_profile_tool_schemas(profile: dict) -> dict[str, dict]:
    top = profile.get("builtin_tool_schemas")
    if isinstance(top, dict):
        return _merge_tool_schemas([top])
    sources = [
        ((msg.get("body_shape") or {}).get("tools") or {}).get("builtin_tool_schemas")
        for msg in _profile_messages(profile)
    ]
    return _merge_tool_schemas(sources)


def extract_static_headers(msg: dict | None) -> dict[str, str]:
    headers = _headers_map_lower(msg)
    return {
        name: value for name, value in sorted(headers.items())
        if name not in DYNAMIC_HEADER_KEYS and isinstance(value, str)
        and not (value.startswith("<") and value.endswith(">"))
    }


def extract_system_shape(body_shape: dict) -> dict | None:
    sys_info = body_shape.get("system")
    if not isinstance(sys_info, dict):
        return None
    if sys_info.get("type") == "string":
        return {"type": "string", "block_count": 1, "prefix": sys_info.get("prefix")}
    if sys_info.get("type") != "array":
        return None
    blocks = []
    for blk in sys_info.get("blocks") or []:
        blk = blk if isinstance(blk, dict) else {}
        billing = bool(blk.get("is_billing_header"))
        compact = {
            "is_billing_header": billing,
            "keys": list(blk.get("keys") or []),
            "cache_control": blk.get("cache_control"),
        }
        if not billing:
            compact["text_prefix"] = blk.get("text_prefix")
        blocks.append(compact)
    return {"type": "array", "block_count": len(blocks), "blocks": blocks}


def extract_nested_body_shapes(body_shape: dict) -> dict:
    return {
        "thinking": body_shape.get("thinking"),
        "output_config": body_shape.get("output_config"),
        "context_management_edits": list((body_shape.get("context_management") or {}).get("edit_types") or []),
        "diagnostics_keys": sorted((body_shape.get("diagnostics") or {}).get("keys") or []),
    }


def extract_custom_endpoint_profile(profile: dict, scenarios=CUSTOM_ENDPOINT_SCENARIOS) -> dict | None:
    for scenario_id in scenarios:
        scenario = (profile.get("scenarios") or {}).get(scenario_id) or {}
        for msg in scenario.get("messages") or []:
            http = msg.get("http") or {}
            if (http.get("path") or "").split("?", 1)[0] != "/v1/messages":
                continue
            body = msg.get("body_shape") or {}
            md = body.get("metadata") or {}
            return {
                "scenario": scenario_id,
                "header_order": http.get("header_order") or [],
                "anthropic_beta_ordered": body.get("anthropic_beta_ordered") or [],
                "static_headers": extract_static_headers(msg),
                "billing_header": _extract_billing_header(body),
                "metadata_user_id_format": md.get("user_id_format"),
                "metadata_user_id_keys": md.get("user_id_key_order") or [],
                "system_shape": extract_system_shape(body),
                "nested_body_shapes": extract_nested_body_shapes(body),
                "top_level_key_order": body.get("top_level_key_order") or [],
            }
    return None


def _select_custom_endpoint_profile(profiles: dict[str, dict], ref_plat: str) -> dict | None:
    """Pick the highest-priority custom_endpoint scenario available across platforms,
    preferring ref_plat when tied so partial platform backfills never downgrade the scenario."""
    order = [ref_plat] + [p for p in sorted(profiles.keys()) if p != ref_plat]
    for scenario_id in CUSTOM_ENDPOINT_SCENARIOS:
        for plat in order:
            entry = extract_custom_endpoint_profile(profiles[plat], scenarios=(scenario_id,))
            if entry is not None:
                return entry
    return None


def extract_secondary_scenarios(
    profile: dict,
    primary_scenario: str,
    canonical_headers: list[str],
    canonical_betas: list[str],
    canonical_body_keys: list[str],
) -> dict[str, dict]:
    out = {}
    canonical_headers_lower = {h.lower() for h in canonical_headers}
    for name, scenario in sorted((profile.get("scenarios") or {}).items()):
        if name == primary_scenario or not isinstance(scenario, dict):
            continue
        msgs = scenario.get("messages") or []
        if not msgs:
            continue
        headers, betas, keys = set(), set(), set()
        diagnostics = {}
        for msg in msgs:
            body = msg.get("body_shape") or {}
            headers.update(h.lower() for h in (msg.get("http") or {}).get("header_order") or [])
            headers.update(_headers_map_lower(msg))
            betas.update(body.get("anthropic_beta_ordered") or [])
            keys.update(body.get("top_level_key_order") or [])
            field_types = (body.get("diagnostics") or {}).get("field_types") or {}
            diagnostics.update({k: v for k, v in field_types.items() if v != "NoneType"})
        signals = {
            "extra_headers": sorted(headers - canonical_headers_lower),
            "extra_betas": sorted(betas - set(canonical_betas)),
            "extra_body_keys": sorted(keys - set(canonical_body_keys)),
            "diagnostics_non_null_types": dict(sorted(diagnostics.items())),
        }
        # Keep every captured scenario (even as {}) so 0 <-> N signal transitions are detectable
        # without confusing an uncaptured scenario with a captured scenario that has no extras.
        out[name] = {k: v for k, v in signals.items() if v}
    return out


def extract_other_endpoints(profiles: dict[str, dict]) -> list[str]:
    found = set()
    for profile in profiles.values():
        sources = [profile] + list((profile.get("scenarios") or {}).values())
        for source in sources:
            if isinstance(source, dict):
                found.update(path for path in source.get("other_endpoints_seen") or []
                             if isinstance(path, str) and path.strip())
    return sorted(found)


def diff_tool_schemas(prev_schemas: dict | None, cur_schemas: dict | None) -> dict:
    prev = prev_schemas if isinstance(prev_schemas, dict) else {}
    cur = cur_schemas if isinstance(cur_schemas, dict) else {}
    diff = {f"{label}_{direction}": []
            for label in ("params", "top_keys", "required") for direction in ("added", "removed")}
    for name in sorted(prev.keys() & cur.keys()):
        if not isinstance(prev[name], dict) or not isinstance(cur[name], dict):
            continue
        for field, label in (("input_properties", "params"), ("top_keys", "top_keys"), ("required", "required")):
            p_values = set(prev[name].get(field) or [])
            c_values = set(cur[name].get(field) or [])
            diff[f"{label}_added"].extend(f"{name}.{v}" for v in sorted(c_values - p_values))
            diff[f"{label}_removed"].extend(f"{name}.{v}" for v in sorted(p_values - c_values))
    return {key: sorted(values) for key, values in diff.items()}


def diff_builtin_tools(
    prev_tools: list[str] | None,
    cur_tools: list[str] | None,
) -> dict[str, list[str]]:
    """Compute sorted tools_added and tools_removed between two built-in tool lists."""
    prev_set = {name.strip() for name in (prev_tools or []) if oc.is_builtin_tool_name(name)}
    cur_set = {name.strip() for name in (cur_tools or []) if oc.is_builtin_tool_name(name)}
    return {
        "tools_added": sorted(cur_set - prev_set),
        "tools_removed": sorted(prev_set - cur_set),
    }


def build_cross_platform_markdown(
    version: str,
    profiles: dict[str, dict],
    client: str = "claude-code-cli",
    primary_scenario: str | None = None,
    inventory: dict | None = None,
) -> str:
    meta = CLIENT_DEFAULTS.get(client, {"title": client, "primary_scenario": None})
    title = meta["title"]
    primary = _pick_primary_scenario(profiles, primary_scenario or meta["primary_scenario"],
                                     meta.get("fallback_primary_scenarios"))

    plats = sorted(profiles.keys())
    lines = [
        f"# {title} `{version}` — Cross-Platform Wire Profile Comparison",
        "",
        f"Platforms captured: {', '.join(f'`{p}`' for p in plats)}",
        "",
        "## 1. Binary & Runtime Metadata",
        "",
        "| Platform | Bun Version | Build Date | Runner OS | Binary SHA-256 (prefix) |",
        "| --- | --- | --- | --- | --- |",
    ]
    for p in plats:
        pr = profiles[p]
        b = pr.get("binary", {})
        r = pr.get("runner", {})
        sha = (b.get("sha256") or "")[:12]
        lines.append(
            f"| `{p}` | `{b.get('bun_version', '?')}` | `{pr.get('build_date', '?')}` | "
            f"`{r.get('system', '?')} {r.get('release', '')} ({r.get('machine', '?')})` | `{sha}` |"
        )

    if inventory:
        rt = inventory.get("runtime", {})
        sig = inventory.get("asar_signals", {})
        lines.extend([
            "",
            "### Desktop Package Inventory (`app.asar`)",
            "",
            f"- App version: `{inventory.get('app_version')}` (pub_date: `{inventory.get('pub_date')}`)",
            f"- Electron / Chromium / Node: `{rt.get('electron')}` / `{rt.get('chromium')}` / `{rt.get('node')}`",
            f"- Embedded CCD version(s): `{sig.get('embedded_ccd_versions', [])}` (captured: `{inventory.get('primary_ccd_version')}`)",
            f"- SDK wrapper version(s): `{sig.get('sdk_wrapper_versions', [])}`",
            f"- Entrypoints referenced: `{sig.get('entrypoints', [])}`",
            f"- Client headers referenced: `{sig.get('client_headers', [])}`",
        ])

    lines.extend(["", "## 2. TLS `ClientHello` Comparison", ""])
    lines.append("| Platform | TLS | JA3 Hash | JA4 | Curves | Leading SigAlgs | ALPN | GREASE |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for p in plats:
        tls = profiles[p].get("canonical_tls") or {}
        curves = ", ".join(tls.get("curve_names") or [])
        sigs = ", ".join((tls.get("signature_algorithm_names") or [])[:4])
        alpn = ", ".join(tls.get("alpn_offered") or [])
        lines.append(
            f"| `{p}` | `{tls.get('tls_version')}` | `{tls.get('ja3_hash')}` | `{tls.get('ja4')}` | "
            f"`{curves}` | `{sigs}` | `{alpn}` | `{tls.get('grease_present')}` |"
        )

    lines.append("")
    base_p = plats[0]
    base_tls = profiles[base_p].get("canonical_tls") or {}
    tls_diffs = []
    for p in plats[1:]:
        cur_tls = profiles[p].get("canonical_tls") or {}
        for field in TLS_COMPARE_FIELDS:
            if base_tls.get(field) != cur_tls.get(field):
                tls_diffs.append((p, field, base_tls.get(field), cur_tls.get(field)))

    if not tls_diffs:
        lines.append(
            f"**Result:** TLS `ClientHello` is **100% identical** across all {len(plats)} platforms "
            f"(same JA3, JA4, cipher suites, extensions, curves, key shares, signature algorithms, and ALPN)."
        )
    else:
        lines.append("**TLS differences detected:**")
        lines.append("")
        lines.append(f"| Platform (vs `{base_p}`) | Field | `{base_p}` | Platform Value |")
        lines.append("| --- | --- | --- | --- |")
        for p, field, bv, cv in tls_diffs:
            lines.append(f"| `{p}` | `{field}` | `{bv}` | `{cv}` |")

    lines.extend(["", f"## 3. Primary Scenario (`{primary}`) HTTP Header & Body Diff", ""])
    base_msg = _first_message(profiles[base_p], primary)
    base_order = (base_msg or {}).get("http", {}).get("header_order", [])
    base_hdrs = _headers_map(base_msg)
    base_betas = (base_msg or {}).get("body_shape", {}).get("anthropic_beta_ordered", [])
    base_keys = (base_msg or {}).get("body_shape", {}).get("top_level_key_order", [])
    base_tools = extract_profile_builtin_tools(profiles[base_p])

    order_same = True
    betas_same = True
    keys_same = True
    tools_same = True
    hdr_val_diffs = []

    for p in plats[1:]:
        msg = _first_message(profiles[p], primary)
        cur_order = (msg or {}).get("http", {}).get("header_order", [])
        cur_hdrs = _headers_map(msg)
        cur_betas = (msg or {}).get("body_shape", {}).get("anthropic_beta_ordered", [])
        cur_keys = (msg or {}).get("body_shape", {}).get("top_level_key_order", [])
        cur_tools = extract_profile_builtin_tools(profiles[p])

        if cur_order != base_order:
            order_same = False
            lines.append(f"- Header order differs on `{p}`:")
            lines.append(f"  - `{base_p}`: `{base_order}`")
            lines.append(f"  - `{p}`: `{cur_order}`")
        if cur_betas != base_betas:
            betas_same = False
            lines.append(f"- `anthropic-beta` order differs on `{p}`:")
            lines.append(f"  - `{base_p}`: `{base_betas}`")
            lines.append(f"  - `{p}`: `{cur_betas}`")
        if cur_keys != base_keys:
            keys_same = False
            lines.append(f"- Body top-level key order differs on `{p}`:")
            lines.append(f"  - `{base_p}`: `{base_keys}`")
            lines.append(f"  - `{p}`: `{cur_keys}`")
        if cur_tools != base_tools:
            tools_same = False
            td = diff_builtin_tools(base_tools, cur_tools)
            lines.append(f"- Built-in `tools` differs on `{p}` (vs `{base_p}`):")
            if td["tools_added"]:
                lines.append(f"  - extra on `{p}`: `{td['tools_added']}`")
            if td["tools_removed"]:
                lines.append(f"  - missing on `{p}`: `{td['tools_removed']}`")

        all_k = sorted(set(base_hdrs.keys()) | set(cur_hdrs.keys()), key=str.lower)
        for k in all_k:
            if base_hdrs.get(k) != cur_hdrs.get(k):
                hdr_val_diffs.append((p, k, base_hdrs.get(k), cur_hdrs.get(k)))

    if order_same:
        lines.append(f"- Wire header order & casing: **identical** across all platforms (`{len(base_order)}` headers).")
    if betas_same:
        lines.append(f"- `anthropic-beta` ordered list: **identical** across all platforms (`{len(base_betas)}` betas).")
    if keys_same:
        lines.append(f"- JSON body top-level key order: **identical** across all platforms (`{base_keys}`).")
    if tools_same:
        lines.append(f"- Built-in `tools`: **identical** across all platforms (`{len(base_tools)}` tools).")

    if hdr_val_diffs:
        lines.extend(["", "### Header Value Differences Across Platforms", ""])
        lines.append(f"| Platform (vs `{base_p}`) | Header | `{base_p}` | Platform Value |")
        lines.append("| --- | --- | --- | --- |")
        for p, k, bv, cv in hdr_val_diffs:
            lines.append(f"| `{p}` | `{k}` | `{bv}` | `{cv}` |")

    lines.extend(["", "## 4. Scenario Capture Coverage", ""])
    all_scenarios = sorted({sc for pr in profiles.values() for sc in pr.get("scenarios", {}).keys()})
    lines.append("| Scenario | " + " | ".join(f"`{p}`" for p in plats) + " |")
    lines.append("| --- | " + " | ".join("---" for _ in plats) + " |")
    for sc in all_scenarios:
        cells = []
        for p in plats:
            entry = profiles[p].get("scenarios", {}).get(sc)
            if not entry:
                cells.append("missing")
            else:
                cnt = entry.get("messages_count", 0)
                rc = entry.get("returncode")
                cells.append(f"{cnt} msgs (rc={rc})")
        lines.append(f"| `{sc}` | " + " | ".join(cells) + " |")

    lines.append("")
    return "\n".join(lines)


def _runtime_version_diff(prev_profile: dict, cur_profile: dict, p_headers: dict, c_headers: dict) -> list[str]:
    runtime = []
    p_bun, c_bun = (prev_profile.get("binary") or {}).get("bun_version"), (cur_profile.get("binary") or {}).get("bun_version")
    if p_bun and c_bun and p_bun != c_bun:
        runtime.append(f"- `bun_version`: `{p_bun}` -> `{c_bun}`")
    for key, label in (("x-stainless-package-version", "X-Stainless-Package-Version"),
                       ("x-stainless-runtime-version", "X-Stainless-Runtime-Version")):
        old, new = p_headers.get(key), c_headers.get(key)
        if old and new and old != new:
            runtime.append(f"- `{label}`: `{old}` -> `{new}`")
    return runtime


def _billing_structure(bh: dict | None) -> dict | None:
    if not isinstance(bh, dict):
        return None
    return {k: v for k, v in bh.items() if k != "cc_version_shape"}


def _body_version_diff(p_body: dict, c_body: dict) -> list[str]:
    body = []
    for field, old, new in (
        ("billing_header", _billing_structure(_extract_billing_header(p_body)), _billing_structure(_extract_billing_header(c_body))),
        ("system_shape", extract_system_shape(p_body), extract_system_shape(c_body)),
    ):
        if isinstance(old, dict) and isinstance(new, dict) and old != new:
            body.append(f"- `{field}`: `{old}` -> `{new}`")
    for item in _changed_fields(extract_nested_body_shapes(p_body), extract_nested_body_shapes(c_body),
                                ("thinking", "output_config", "context_management_edits", "diagnostics_keys")):
        body.append(f"- `nested_body_shapes.{item}`")
    return body


def _secondary_version_diff(prev_profile: dict, cur_profile: dict, primary: str,
                            p_order: list[str], c_order: list[str], p_body: dict, c_body: dict) -> list[str]:
    p_secondary = extract_secondary_scenarios(prev_profile, primary, p_order,
                                             p_body.get("anthropic_beta_ordered") or [], p_body.get("top_level_key_order") or [])
    c_secondary = extract_secondary_scenarios(cur_profile, primary, c_order,
                                             c_body.get("anthropic_beta_ordered") or [], c_body.get("top_level_key_order") or [])
    secondary = [f"- `secondary_scenarios.{item}`" for item in _secondary_signal_changes(
        p_secondary, c_secondary, ("extra_headers", "extra_betas", "extra_body_keys"))]
    for name in sorted(p_secondary.keys() | c_secondary.keys()):
        if name not in p_secondary or name not in c_secondary:
            secondary.append(f"- `secondary_scenarios.{name}`: `{p_secondary.get(name)}` -> `{c_secondary.get(name)}`")
            continue
        old = p_secondary[name].get("diagnostics_non_null_types")
        new = c_secondary[name].get("diagnostics_non_null_types")
        if old != new:
            secondary.append(f"- `secondary_scenarios.{name}.diagnostics_non_null_types`: `{old}` -> `{new}`")
    p_endpoints, c_endpoints = extract_other_endpoints({"previous": prev_profile}), extract_other_endpoints({"current": cur_profile})
    if p_endpoints != c_endpoints:
        secondary.append(f"- `other_endpoints_seen`: `{p_endpoints}` -> `{c_endpoints}`")
    return secondary


def _additional_version_diff(
    prev_profile: dict,
    cur_profile: dict,
    primary: str,
    prev_msg: dict,
    cur_msg: dict,
) -> list[str]:
    p_order = (prev_msg.get("http") or {}).get("header_order") or []
    c_order = (cur_msg.get("http") or {}).get("header_order") or []
    p_body, c_body = prev_msg.get("body_shape") or {}, cur_msg.get("body_shape") or {}
    p_names, c_names = {h.lower() for h in p_order}, {h.lower() for h in c_order}
    http = []
    for kind, items in (("headers_added", sorted(c_names - p_names)), ("headers_removed", sorted(p_names - c_names)),
                        ("static_headers_changed", _static_header_changes(
                            extract_static_headers(prev_msg), extract_static_headers(cur_msg)))):
        if items:
            http.append(f"- `{kind}`: `{items}`")
    p_deferred = set(extract_profile_deferred_tools(prev_profile))
    c_deferred = set(extract_profile_deferred_tools(cur_profile))
    deferred = []
    for kind, items in (("deferred_tools_removed", sorted(p_deferred - c_deferred - set(extract_profile_builtin_tools(cur_profile)))),
                        ("deferred_tools_added", sorted(c_deferred - p_deferred))):
        if items:
            deferred.append(f"- `{kind}`: `{items}`")
    schemas = diff_tool_schemas(extract_profile_tool_schemas(prev_profile), extract_profile_tool_schemas(cur_profile))
    sections = [
        ("Runtime", _runtime_version_diff(prev_profile, cur_profile, _headers_map_lower(prev_msg), _headers_map_lower(cur_msg))),
        ("HTTP Header Signals", http),
        ("Billing, System & Nested Body Shapes", _body_version_diff(p_body, c_body)),
        ("Deferred Built-in Tools", deferred),
        ("Built-in Tool Schemas", [f"- `{kind}`: `{items}`" for kind, items in schemas.items() if items]),
        ("Secondary Scenarios & Other Endpoints", _secondary_version_diff(
            prev_profile, cur_profile, primary, p_order, c_order, p_body, c_body)),
    ]
    lines = []
    for title, content in sections:
        if content:
            lines.extend(["", f"## {title}", "", *content])
    return lines


def build_version_diff_markdown(
    prev_ver: str,
    cur_ver: str,
    prev_profile: dict,
    cur_profile: dict,
    plat: str,
    client: str = "claude-code-cli",
    primary_scenario: str | None = None,
) -> str:
    meta = CLIENT_DEFAULTS.get(client, {"title": client, "primary_scenario": None})
    title = meta["title"]
    primary = _pick_primary_scenario({plat: cur_profile}, primary_scenario or meta["primary_scenario"],
                                     meta.get("fallback_primary_scenarios"))

    lines = [
        f"# {title} `{prev_ver}` → `{cur_ver}` (`{plat}`) Diff",
        "",
    ]
    prev_tls = prev_profile.get("canonical_tls") or {}
    cur_tls = cur_profile.get("canonical_tls") or {}
    tls_changes = [
        (f, prev_tls.get(f), cur_tls.get(f))
        for f in TLS_COMPARE_FIELDS
        if prev_tls.get(f) != cur_tls.get(f)
    ]
    lines.append("## TLS `ClientHello`")
    lines.append("")
    if not tls_changes:
        lines.append("No TLS `ClientHello` changes.")
    else:
        lines.append(f"| Field | `{prev_ver}` | `{cur_ver}` |")
        lines.append("| --- | --- | --- |")
        for f, pv, cv in tls_changes:
            lines.append(f"| `{f}` | `{pv}` | `{cv}` |")

    lines.extend(["", f"## Primary Scenario (`{primary}`)", ""])
    pm = _first_message(prev_profile, primary) or {}
    cm = _first_message(cur_profile, primary) or {}

    p_order = pm.get("http", {}).get("header_order", [])
    c_order = cm.get("http", {}).get("header_order", [])
    if p_order != c_order:
        lines.append(f"- Header order changed: `{p_order}` → `{c_order}`")
    else:
        lines.append("- Header order unchanged.")

    p_betas = pm.get("body_shape", {}).get("anthropic_beta_ordered", [])
    c_betas = cm.get("body_shape", {}).get("anthropic_beta_ordered", [])
    if p_betas != c_betas:
        lines.append("- `anthropic-beta` changed:")
        lines.append(f"  - removed: `{[b for b in p_betas if b not in c_betas]}`")
        lines.append(f"  - added: `{[b for b in c_betas if b not in p_betas]}`")
        lines.append(f"  - full new order: `{c_betas}`")
    else:
        lines.append("- `anthropic-beta` unchanged.")

    p_keys = pm.get("body_shape", {}).get("top_level_key_order", [])
    c_keys = cm.get("body_shape", {}).get("top_level_key_order", [])
    if p_keys != c_keys:
        lines.append(f"- Body top-level keys changed: `{p_keys}` → `{c_keys}`")
    else:
        lines.append("- Body top-level keys unchanged.")

    p_tools = extract_profile_builtin_tools(prev_profile)
    c_tools = extract_profile_builtin_tools(cur_profile)
    c_deferred_set = set(extract_profile_deferred_tools(cur_profile))
    t_diff = diff_builtin_tools(p_tools, c_tools)
    moved_to_deferred = sorted(t for t in t_diff["tools_removed"] if t in c_deferred_set)
    effective_removed = sorted(t for t in t_diff["tools_removed"] if t not in c_deferred_set)
    if t_diff["tools_added"] or effective_removed or moved_to_deferred:
        lines.append("- Built-in `tools` changed:")
        lines.append(f"  - `tools_removed`: `{effective_removed}`")
        lines.append(f"  - `tools_added`: `{t_diff['tools_added']}`")
        if moved_to_deferred:
            lines.append(f"  - `tools_moved_to_deferred`: `{moved_to_deferred}`")
        lines.append(f"  - full new set ({len(c_tools)}): `{c_tools}`")
    else:
        lines.append(f"- Built-in `tools` unchanged ({len(c_tools)} tools).")

    lines.extend(_additional_version_diff(prev_profile, cur_profile, primary, pm, cm))
    custom_changes = _custom_endpoint_profile_changes(
        extract_custom_endpoint_profile(prev_profile), extract_custom_endpoint_profile(cur_profile))
    if custom_changes:
        lines.extend(["", "## Custom Endpoint Profile (ANTHROPIC_BASE_URL)", "",
                      *[f"- `{item}`" for item in custom_changes]])
    lines.append("")
    return "\n".join(lines)


def _extract_ua_version(ua: str | None) -> str | None:
    if not ua:
        return None
    m = re.match(r"^claude-cli/(\d+\.\d+\.\d+)", ua.strip())
    return m.group(1) if m else None


def extract_version_manifest_entry(
    client: str,
    version: str,
    profiles: dict[str, dict],
    inventory: dict | None = None,
) -> dict:
    """Build compact runtime-manifest entry for a single archived client version."""
    meta = CLIENT_DEFAULTS.get(client, {"title": client, "primary_scenario": None})
    primary = _pick_primary_scenario(profiles, meta["primary_scenario"], meta.get("fallback_primary_scenarios"))
    plats = sorted(profiles.keys())
    ref_plat = "darwin-arm64" if "darwin-arm64" in profiles else plats[0]
    ref_prof = profiles[ref_plat]
    ref_msg = _first_message(ref_prof, primary) or {}
    ref_hdrs_l = _headers_map_lower(ref_msg)
    ref_order = ref_msg.get("http", {}).get("header_order", [])
    ref_body = ref_msg.get("body_shape", {})
    ref_betas = ref_body.get("anthropic_beta_ordered", [])
    ref_tls = ref_prof.get("canonical_tls") or {}

    # Check cross-platform TLS identity
    ja4_set = {(profiles[p].get("canonical_tls") or {}).get("ja4") for p in plats}
    ja3_set = {(profiles[p].get("canonical_tls") or {}).get("ja3_hash") for p in plats}
    tls_all_identical = (len(ja4_set) == 1 and len(ja3_set) == 1)

    safe_supp = {}
    for hk in SAFE_SUPPLEMENT_HEADER_KEYS:
        if hk in ref_hdrs_l and ref_hdrs_l[hk]:
            safe_supp[hk] = ref_hdrs_l[hk]

    safe_cond_betas = []
    for b in ref_betas:
        if b.startswith("thinking-binding-controls-"):
            safe_cond_betas.append({"beta": b, "when": "thinking_enabled"})

    md = ref_body.get("metadata") or {}
    billing = _extract_billing_header(ref_body)

    plat_entries = {}
    version_tools: set[str] = set()
    for p in plats:
        pr = profiles[p]
        version_tools.update(extract_profile_builtin_tools(pr))
        pm = _first_message(pr, primary) or {}
        ph_l = _headers_map_lower(pm)
        ptls = pr.get("canonical_tls") or {}
        p_order = pm.get("http", {}).get("header_order", [])
        plat_entry = {
            "ja4": ptls.get("ja4"),
            "ja3_hash": ptls.get("ja3_hash"),
            "bun_version": (pr.get("binary") or {}).get("bun_version"),
            "stainless_os": ph_l.get("x-stainless-os"),
            "stainless_arch": ph_l.get("x-stainless-arch"),
            "header_order_matches_canonical": (p_order == ref_order),
        }
        if p_order != ref_order:
            plat_entry["header_order"] = p_order
        plat_entries[p] = plat_entry

    entry = {
        "build_date": ref_prof.get("build_date"),
        "bun_version": (ref_prof.get("binary") or {}).get("bun_version"),
        "primary_scenario": primary,
        "software_triple": {
            "user_agent_version": _extract_ua_version(ref_hdrs_l.get("user-agent")) or version,
            "user_agent_sample": ref_hdrs_l.get("user-agent"),
            "stainless_package_version": ref_hdrs_l.get("x-stainless-package-version"),
            "stainless_runtime_version": ref_hdrs_l.get("x-stainless-runtime-version"),
            "stainless_runtime": ref_hdrs_l.get("x-stainless-runtime"),
            "stainless_lang": ref_hdrs_l.get("x-stainless-lang"),
            "stainless_timeout": ref_hdrs_l.get("x-stainless-timeout"),
        },
        "tls": {
            "all_platforms_identical": tls_all_identical,
            "canonical_ja4": ref_tls.get("ja4"),
            "canonical_ja3_hash": ref_tls.get("ja3_hash"),
            "alpn_offered": ref_tls.get("alpn_offered") or [],
        },
        "header_order": ref_order,
        "anthropic_beta_ordered": ref_betas,
        "safe_supplement_headers": safe_supp,
        "safe_conditional_betas": safe_cond_betas,
        "billing_header": billing,
        "metadata_user_id_format": md.get("user_id_format"),
        "metadata_user_id_keys": md.get("user_id_key_order") or [],
        "top_level_key_order": ref_body.get("top_level_key_order") or [],
        "builtin_tool_names": sorted(version_tools),
        "static_headers": extract_static_headers(ref_msg),
        "system_shape": extract_system_shape(ref_body),
        "nested_body_shapes": extract_nested_body_shapes(ref_body),
        "deferred_tool_names": sorted({name for pr in profiles.values() for name in extract_profile_deferred_tools(pr)}),
        "builtin_tool_schemas": _merge_tool_schemas(extract_profile_tool_schemas(profiles[p]) for p in plats),
        "secondary_scenarios": extract_secondary_scenarios(
            ref_prof, primary, ref_order, ref_betas, ref_body.get("top_level_key_order") or []),
        "other_endpoints_seen": extract_other_endpoints(profiles),
        "platforms": plat_entries,
    }
    custom_ep = _select_custom_endpoint_profile(profiles, ref_plat)
    if custom_ep is not None:
        entry["access_profiles"] = {
            "direct_oauth": {"scenario": primary},
            "custom_endpoint": custom_ep,
        }
    if inventory:
        entry["desktop_ccd_version"] = ref_prof.get("ccd_version") or inventory.get("primary_ccd_version")
        entry["desktop_runtime"] = inventory.get("runtime")
    return entry


def _changed_fields(prev: dict, cur: dict, fields) -> list[str]:
    return [f"{field}: {prev.get(field)} -> {cur.get(field)}"
            for field in fields if prev.get(field) != cur.get(field)]


def _static_header_changes(prev: dict, cur: dict) -> list[str]:
    return _changed_fields(prev, cur, sorted(prev.keys() & cur.keys()))


def _system_shape_changes(prev: dict, cur: dict) -> list[str]:
    changes = _changed_fields(prev, cur, ("type", "block_count"))
    if prev.get("prefix") != cur.get("prefix"):
        changes.append(f"identity_prefix: {prev.get('prefix')} -> {cur.get('prefix')}")
    p_blocks, c_blocks = prev.get("blocks") or [], cur.get("blocks") or []
    for i in range(max(len(p_blocks), len(c_blocks))):
        p_block = p_blocks[i] if i < len(p_blocks) else {}
        c_block = c_blocks[i] if i < len(c_blocks) else {}
        for item in _changed_fields(p_block, c_block, ("is_billing_header", "keys", "cache_control", "text_prefix")):
            changes.append(f"block[{i}].{item}")
    return changes


def _secondary_signal_changes(prev: dict, cur: dict, fields) -> list[str]:
    changes = []
    for name in sorted(prev.keys() & cur.keys()):
        if not isinstance(prev[name], dict) or not isinstance(cur[name], dict):
            continue
        for field in fields:
            p_values, c_values = set(prev[name].get(field) or []), set(cur[name].get(field) or [])
            for direction, values in (("added", c_values - p_values), ("removed", p_values - c_values)):
                if values:
                    changes.append(f"{name}.{field}_{direction}: {sorted(values)}")
    return changes


def _custom_endpoint_profile_changes(prev: dict | None, cur: dict | None) -> list[str]:
    if not isinstance(prev, dict) or not isinstance(cur, dict):
        return []
    p_sc, c_sc = prev.get("scenario"), cur.get("scenario")
    if p_sc and c_sc and p_sc != c_sc:
        return []
    changes = []
    for field in ("header_order", "anthropic_beta_ordered", "metadata_user_id_keys", "top_level_key_order"):
        p_values, c_values = set(prev.get(field) or []), set(cur.get(field) or [])
        if field == "header_order":
            p_values, c_values = {h.lower() for h in p_values}, {h.lower() for h in c_values}
        for direction, values in (("added", c_values - p_values), ("removed", p_values - c_values)):
            if values:
                changes.append(f"{field}_{direction}: {sorted(values)}")
    p_system, c_system = prev.get("system_shape") or {}, cur.get("system_shape") or {}
    for item in _changed_fields(p_system, c_system, ("block_count", "prefix")):
        changes.append(f"system_shape.{item}")
    p_blocks, c_blocks = p_system.get("blocks") or [], c_system.get("blocks") or []
    for i in range(max(len(p_blocks), len(c_blocks))):
        p_block = p_blocks[i] if i < len(p_blocks) else {}
        c_block = c_blocks[i] if i < len(c_blocks) else {}
        for item in _changed_fields(p_block, c_block, ("cache_control", "text_prefix")):
            changes.append(f"system_shape.block[{i}].{item}")
    return changes


def _review_signal_changes(prev: dict, cur: dict) -> dict[str, list[str]]:
    changes = {}
    p_order, c_order = prev.get("header_order"), cur.get("header_order")
    if isinstance(p_order, list) and isinstance(c_order, list):
        changes["headers_removed"] = sorted({h.lower() for h in p_order} - {h.lower() for h in c_order})
    p_static, c_static = prev.get("static_headers"), cur.get("static_headers")
    if isinstance(p_static, dict) and isinstance(c_static, dict):
        changes["static_headers_changed"] = _static_header_changes(p_static, c_static)
    p_betas, c_betas = prev.get("anthropic_beta_ordered"), cur.get("anthropic_beta_ordered")
    if isinstance(p_betas, list) and isinstance(c_betas, list) and (p_betas or c_betas):
        changes["betas_added"] = sorted(set(c_betas) - set(p_betas))
        changes["betas_removed"] = sorted(set(p_betas) - set(c_betas))
    p_bh, c_bh = prev.get("billing_header"), cur.get("billing_header")
    if isinstance(p_bh, dict) and isinstance(c_bh, dict):
        p_params, c_params = p_bh.get("param_order"), c_bh.get("param_order")
        if isinstance(p_params, list) and isinstance(c_params, list) and p_params and c_params:
            changes["billing_header_params_removed"] = sorted(set(p_params) - set(c_params))
            if set(p_params) == set(c_params) and p_params != c_params:
                changes["billing_header_param_order_changed"] = [f"{p_params} -> {c_params}"]
    for field, kind, compare in (
        ("system_shape", "system_shape_changed", _system_shape_changes),
        ("nested_body_shapes", "nested_body_shape_changed", lambda p, c: _changed_fields(
            p, c, ("thinking", "output_config", "context_management_edits", "diagnostics_keys"))),
        ("secondary_scenarios", "secondary_scenario_signals_changed", lambda p, c: _secondary_signal_changes(
            p, c, ("extra_headers", "extra_betas"))),
    ):
        p_value, c_value = prev.get(field), cur.get(field)
        if isinstance(p_value, dict) and isinstance(c_value, dict) and p_value != c_value:
            changes[kind] = compare(p_value, c_value)
    p_deferred, c_deferred = prev.get("deferred_tool_names"), cur.get("deferred_tool_names")
    if isinstance(p_deferred, list) and isinstance(c_deferred, list) and p_deferred:
        upfront = cur.get("builtin_tool_names") or []
        changes["deferred_tools_removed"] = sorted(set(p_deferred) - set(c_deferred) - set(upfront))
    p_schemas, c_schemas = prev.get("builtin_tool_schemas"), cur.get("builtin_tool_schemas")
    if isinstance(p_schemas, dict) and isinstance(c_schemas, dict) and p_schemas and c_schemas:
        diff = diff_tool_schemas(p_schemas, c_schemas)
        changes["tool_schema_params_removed"] = sorted(
            diff["params_removed"] + [f"top_key:{key}" for key in diff["top_keys_removed"]])
    p_access, c_access = prev.get("access_profiles"), cur.get("access_profiles")
    if isinstance(p_access, dict) and isinstance(c_access, dict):
        changes["custom_endpoint_profile_changed"] = _custom_endpoint_profile_changes(
            p_access.get("custom_endpoint"), c_access.get("custom_endpoint"))
    return {kind: items for kind, items in changes.items() if items}


def _runtime_signal_changes(prev: dict, cur: dict) -> dict[str, list[str]]:
    changes = {}
    p_tls, c_tls = prev.get("tls") or {}, cur.get("tls") or {}
    p_ja4, c_ja4 = p_tls.get("canonical_ja4"), c_tls.get("canonical_ja4")
    if p_ja4 and c_ja4 and p_ja4 != c_ja4:
        changes["tls_ja4_changed"] = [f"canonical_ja4: {p_ja4} -> {c_ja4}"]
    p_alpn, c_alpn = p_tls.get("alpn_offered"), c_tls.get("alpn_offered")
    if isinstance(p_alpn, list) and isinstance(c_alpn, list) and p_alpn and c_alpn and p_alpn != c_alpn:
        changes["tls_alpn_changed"] = [f"alpn_offered: {p_alpn} -> {c_alpn}"]
    p_bun, c_bun = prev.get("bun_version"), cur.get("bun_version")
    if p_bun and c_bun and p_bun != c_bun:
        changes["bun_version_changed"] = [f"bun_version: {p_bun} -> {c_bun}"]
    p_sdk, c_sdk = prev.get("software_triple"), cur.get("software_triple")
    if isinstance(p_sdk, dict) and isinstance(c_sdk, dict):
        fields = [field for field in ("stainless_package_version", "stainless_runtime_version")
                  if p_sdk.get(field) and c_sdk.get(field)]
        changes["stainless_sdk_changed"] = _changed_fields(p_sdk, c_sdk, fields)
    p_order, c_order = prev.get("header_order"), cur.get("header_order")
    if isinstance(p_order, list) and isinstance(c_order, list) and p_order and c_order:
        p_lower, c_lower = [h.lower() for h in p_order], [h.lower() for h in c_order]
        if set(p_lower) == set(c_lower) and p_lower != c_lower:
            changes["header_order_reordered"] = [f"{p_order} -> {c_order}"]
    return {kind: items for kind, items in changes.items() if items}


def detect_version_boundaries(versions_map: dict[str, dict]) -> dict:
    """Two-tier breaking-boundary detector across adjacent archived versions.

    Tier 1 (`auto_breaking`): deterministic structural breaks that raise
      `derived_min_compatible_version`:
      - `metadata.user_id` format enum change (e.g. legacy -> json_string) or
        new required key added to `metadata_user_id_keys` (excluding `cc_entrypoint`).
      - `x-anthropic-billing-header` structure change: `has_cch` flip, `cch_len`
        change, or newly introduced billing parameter key.
    Tier 2 (`needs_review`): appended to `breaking_candidates` without raising
      `derived_min_compatible_version` so operators/bots can either allowlist or
      explicitly mark as breaking:
      - Unregistered new HTTP header not in `KNOWN_SAFE_HEADERS`.
      - Unregistered new top-level JSON body key not in `KNOWN_OPTIONAL_BODY_KEYS`.
      - Removed built-in tool name(s) in `builtin_tool_names` between consecutive
        archived versions.
      - Removed headers, changed static values/betas, billing parameter removals
        or reordering, system/nested body shapes, deferred tool removals, schema
        removals, and secondary scenario header/beta changes.
    Runtime/TLS changes are informational and never raise the derived minimum.
    Missing optional signal fields are not evidence of a removal.
    """
    ordered = sorted(versions_map.keys(), key=_semver_key)
    auto_breaking: list[dict] = []
    candidates: list[dict] = []
    runtime_changes: list[dict] = []
    derived_min: str | None = None

    for prev_v, cur_v in zip(ordered, ordered[1:]):
        prev = versions_map[prev_v]
        cur = versions_map[cur_v]

        # Tier 1a: metadata.user_id format / required keys
        p_fmt = prev.get("metadata_user_id_format")
        c_fmt = cur.get("metadata_user_id_format")
        if p_fmt and c_fmt and p_fmt != c_fmt:
            auto_breaking.append({
                "from_version": prev_v,
                "to_version": cur_v,
                "tier": "auto_breaking",
                "kind": "metadata_user_id_format_changed",
                "detail": f"{p_fmt} -> {c_fmt}",
            })
            derived_min = cur_v

        p_u_keys = {k for k in (prev.get("metadata_user_id_keys") or []) if k != "cc_entrypoint"}
        c_u_keys = {k for k in (cur.get("metadata_user_id_keys") or []) if k != "cc_entrypoint"}
        added_u_keys = sorted(c_u_keys - p_u_keys)
        if p_u_keys and added_u_keys:
            auto_breaking.append({
                "from_version": prev_v,
                "to_version": cur_v,
                "tier": "auto_breaking",
                "kind": "metadata_user_id_keys_added",
                "detail": f"added keys: {added_u_keys}",
            })
            derived_min = cur_v

        # Tier 1b: billing header / cch structure
        p_bh = prev.get("billing_header")
        c_bh = cur.get("billing_header")
        if isinstance(p_bh, dict) and isinstance(c_bh, dict):
            if p_bh.get("has_cch") != c_bh.get("has_cch") or p_bh.get("cch_len") != c_bh.get("cch_len"):
                auto_breaking.append({
                    "from_version": prev_v,
                    "to_version": cur_v,
                    "tier": "auto_breaking",
                    "kind": "billing_cch_format_changed",
                    "detail": (
                        f"has_cch {p_bh.get('has_cch')}->{c_bh.get('has_cch')}, "
                        f"cch_len {p_bh.get('cch_len')}->{c_bh.get('cch_len')}"
                    ),
                })
                derived_min = cur_v
            p_params = set(p_bh.get("param_order") or [])
            c_params = set(c_bh.get("param_order") or [])
            added_params = sorted(c_params - p_params)
            if added_params:
                auto_breaking.append({
                    "from_version": prev_v,
                    "to_version": cur_v,
                    "tier": "auto_breaking",
                    "kind": "billing_header_params_added",
                    "detail": f"added params: {added_params}",
                })
                derived_min = cur_v

        # Tier 2a: unregistered new HTTP header
        p_hdrs = {h.lower() for h in (prev.get("header_order") or [])}
        c_hdrs = {h.lower() for h in (cur.get("header_order") or [])}
        new_unknown_hdrs = sorted((c_hdrs - p_hdrs) - KNOWN_SAFE_HEADERS)
        if new_unknown_hdrs:
            candidates.append({
                "from_version": prev_v,
                "to_version": cur_v,
                "tier": "needs_review",
                "kind": "unknown_headers_added",
                "items": new_unknown_hdrs,
            })

        # Tier 2b: unregistered new top-level JSON key
        p_keys = set(prev.get("top_level_key_order") or [])
        c_keys = set(cur.get("top_level_key_order") or [])
        new_unknown_keys = sorted((c_keys - p_keys) - KNOWN_OPTIONAL_BODY_KEYS)
        if new_unknown_keys:
            candidates.append({
                "from_version": prev_v,
                "to_version": cur_v,
                "tier": "needs_review",
                "kind": "unknown_body_keys_added",
                "items": new_unknown_keys,
            })

        # Tier 2c: removed built-in tools (excluding tools still available as deferred tools)
        p_tools = prev.get("builtin_tool_names")
        c_tools = cur.get("builtin_tool_names")
        if isinstance(p_tools, list) and isinstance(c_tools, list) and p_tools:
            c_deferred = cur.get("deferred_tool_names") or []
            c_available = list(c_tools) + (c_deferred if isinstance(c_deferred, list) else [])
            t_diff = diff_builtin_tools(p_tools, c_available)
            if t_diff["tools_removed"]:
                candidates.append({
                    "from_version": prev_v,
                    "to_version": cur_v,
                    "tier": "needs_review",
                    "kind": "builtin_tools_removed",
                    "items": t_diff["tools_removed"],
                })

        for events, tier, signals in (
            (candidates, "needs_review", _review_signal_changes(prev, cur)),
            (runtime_changes, "runtime_info", _runtime_signal_changes(prev, cur)),
        ):
            for kind, items in signals.items():
                events.append({
                    "from_version": prev_v,
                    "to_version": cur_v,
                    "tier": tier,
                    "kind": kind,
                    "items": items,
                })

    return {
        "derived_min_compatible_version": derived_min,
        "observed_oldest_compatible_version": derived_min or (ordered[0] if ordered else None),
        "breaking_boundaries": auto_breaking,
        "breaking_candidates": candidates,
        "runtime_changes": runtime_changes,
    }


def build_runtime_manifest(profiles_base_dir: str = "profiles") -> dict:
    """Scan all archived clients under profiles/ and build runtime-manifest.json."""
    clients_out: dict[str, dict] = {}
    if os.path.isdir(profiles_base_dir):
        client_dirs = sorted(
            d for d in os.listdir(profiles_base_dir)
            if os.path.isdir(os.path.join(profiles_base_dir, d))
        )
    else:
        client_dirs = []

    for client in client_dirs:
        cdir = os.path.join(profiles_base_dir, client)
        ver_names = sorted(
            [
                d for d in os.listdir(cdir)
                if os.path.isdir(os.path.join(cdir, d)) and re.match(r"^\d+\.\d+\.\d+", d)
            ],
            key=_semver_key,
        )
        versions_map: dict[str, dict] = {}
        for ver in ver_names:
            vdir = os.path.join(cdir, ver)
            profs: dict[str, dict] = {}
            for fn in sorted(os.listdir(vdir)):
                if not _is_platform_json(fn):
                    continue
                with open(os.path.join(vdir, fn), "r", encoding="utf-8") as f:
                    profs[fn[:-5]] = json.load(f)
            if not profs:
                continue
            inv = None
            inv_path = os.path.join(vdir, "inventory.json")
            if os.path.exists(inv_path):
                with open(inv_path, "r", encoding="utf-8") as f:
                    inv = json.load(f)
            versions_map[ver] = extract_version_manifest_entry(client, ver, profs, inventory=inv)

        if not versions_map:
            continue

        boundary = detect_version_boundaries(versions_map)
        clients_out[client] = {
            "latest_version": ver_names[-1],
            "derived_min_compatible_version": boundary["derived_min_compatible_version"],
            "observed_oldest_compatible_version": boundary["observed_oldest_compatible_version"],
            "breaking_boundaries": boundary["breaking_boundaries"],
            "breaking_candidates": boundary["breaking_candidates"],
            "runtime_changes": boundary["runtime_changes"],
            "versions": versions_map,
        }

    return {
        "schema_version": 1,
        "clients": clients_out,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare platform profiles, update latest.json and runtime-manifest.json")
    parser.add_argument("--client", default="claude-code-cli", help="Client slug (default: claude-code-cli)")
    parser.add_argument("--profiles-root", default="", help="Root dir of client profiles (default: profiles/<client>)")
    parser.add_argument("--profiles-base", default="profiles", help="Base profiles directory for runtime-manifest.json")
    parser.add_argument("--primary-scenario", default="", help="Override primary scenario ID for header/body diff")
    parser.add_argument("--version", default="", help="Release version directory to process")
    parser.add_argument("--manifest-only", action="store_true", help="Only regenerate profiles/runtime-manifest.json")
    args = parser.parse_args()

    if not args.manifest_only:
        if not args.version:
            raise SystemExit("--version is required unless --manifest-only is set")
        profiles_root = args.profiles_root or os.path.join(args.profiles_base, args.client)
        ver_dir = os.path.join(profiles_root, args.version)
        if not os.path.isdir(ver_dir):
            raise SystemExit(f"version directory not found: {ver_dir}")

        inventory = None
        inv_path = os.path.join(ver_dir, "inventory.json")
        if os.path.exists(inv_path):
            with open(inv_path, "r", encoding="utf-8") as f:
                inventory = json.load(f)

        profiles: dict[str, dict] = {}
        for name in sorted(os.listdir(ver_dir)):
            if not _is_platform_json(name):
                continue
            plat = name[:-5]
            with open(os.path.join(ver_dir, name), "r", encoding="utf-8") as f:
                profiles[plat] = json.load(f)

        if not profiles:
            raise SystemExit(f"no platform JSON files found in {ver_dir}")

        primary_override = args.primary_scenario or None
        md = build_cross_platform_markdown(
            args.version,
            profiles,
            client=args.client,
            primary_scenario=primary_override,
            inventory=inventory,
        )
        diff_path = os.path.join(ver_dir, "cross-platform-diff.md")
        with open(diff_path, "w", encoding="utf-8") as f:
            f.write(md)

        all_versions = sorted(
            [
                d for d in os.listdir(profiles_root)
                if os.path.isdir(os.path.join(profiles_root, d)) and re.match(r"^\d+\.\d+\.\d+", d)
            ],
            key=_semver_key,
        )
        prev_versions = [v for v in all_versions if _semver_key(v) < _semver_key(args.version)]
        if prev_versions:
            prev_ver = prev_versions[-1]
            ref_plat = "darwin-arm64" if "darwin-arm64" in profiles else sorted(profiles.keys())[0]
            prev_file = os.path.join(profiles_root, prev_ver, f"{ref_plat}.json")
            if os.path.exists(prev_file):
                with open(prev_file, "r", encoding="utf-8") as f:
                    prev_profile = json.load(f)
                vdiff = build_version_diff_markdown(
                    prev_ver,
                    args.version,
                    prev_profile,
                    profiles[ref_plat],
                    ref_plat,
                    client=args.client,
                    primary_scenario=primary_override,
                )
                with open(os.path.join(ver_dir, "version-diff.md"), "w", encoding="utf-8") as f:
                    f.write(vdiff)

        latest_ver = all_versions[-1] if all_versions else args.version
        latest_dir = os.path.join(profiles_root, latest_ver)
        latest_plats = sorted(n[:-5] for n in os.listdir(latest_dir) if _is_platform_json(n))
        rel_root = profiles_root.replace(os.sep, "/")
        latest_index = {
            "schema_version": 1,
            "client": args.client,
            "latest_version": latest_ver,
            "platforms": {p: f"{rel_root}/{latest_ver}/{p}.json" for p in latest_plats},
            "cross_platform_diff": f"{rel_root}/{latest_ver}/cross-platform-diff.md",
            "archived_versions": all_versions,
        }
        if os.path.exists(os.path.join(latest_dir, "inventory.json")):
            latest_index["inventory"] = f"{rel_root}/{latest_ver}/inventory.json"

        with open(os.path.join(profiles_root, "latest.json"), "w", encoding="utf-8") as f:
            json.dump(latest_index, f, indent=2)
            f.write("\n")

        print(
            f"Wrote {diff_path} and updated {profiles_root}/latest.json "
            f"(client={args.client}, latest={latest_ver}, platforms={latest_plats})"
        )

    manifest = build_runtime_manifest(args.profiles_base)
    manifest_path = os.path.join(args.profiles_base, "runtime-manifest.json")
    os.makedirs(args.profiles_base, exist_ok=True)
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print(f"Wrote {manifest_path} (clients={sorted(manifest['clients'].keys())})")


if __name__ == "__main__":
    main()
