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
        "primary_scenario": "cli_oauth_sonnet_stream",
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


def _pick_primary_scenario(profiles: dict[str, dict], preferred: str | None) -> str:
    if preferred:
        for pr in profiles.values():
            if preferred in pr.get("scenarios", {}):
                return preferred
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
    primary = _pick_primary_scenario(profiles, primary_scenario or meta["primary_scenario"])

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
    primary = _pick_primary_scenario({plat: cur_profile}, primary_scenario or meta["primary_scenario"])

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
    t_diff = diff_builtin_tools(p_tools, c_tools)
    if t_diff["tools_added"] or t_diff["tools_removed"]:
        lines.append("- Built-in `tools` changed:")
        lines.append(f"  - `tools_removed`: `{t_diff['tools_removed']}`")
        lines.append(f"  - `tools_added`: `{t_diff['tools_added']}`")
        lines.append(f"  - full new set ({len(c_tools)}): `{c_tools}`")
    else:
        lines.append(f"- Built-in `tools` unchanged ({len(c_tools)} tools).")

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
    primary = _pick_primary_scenario(profiles, meta["primary_scenario"])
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
        "platforms": plat_entries,
    }
    if inventory:
        entry["desktop_ccd_version"] = ref_prof.get("ccd_version") or inventory.get("primary_ccd_version")
        entry["desktop_runtime"] = inventory.get("runtime")
    return entry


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
    """
    ordered = sorted(versions_map.keys(), key=_semver_key)
    auto_breaking: list[dict] = []
    candidates: list[dict] = []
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

        # Tier 2c: removed built-in tools
        p_tools = prev.get("builtin_tool_names")
        c_tools = cur.get("builtin_tool_names")
        if isinstance(p_tools, list) and isinstance(c_tools, list) and p_tools:
            t_diff = diff_builtin_tools(p_tools, c_tools)
            if t_diff["tools_removed"]:
                candidates.append({
                    "from_version": prev_v,
                    "to_version": cur_v,
                    "tier": "needs_review",
                    "kind": "builtin_tools_removed",
                    "items": t_diff["tools_removed"],
                })

    return {
        "derived_min_compatible_version": derived_min,
        "observed_oldest_compatible_version": derived_min or (ordered[0] if ordered else None),
        "breaking_boundaries": auto_breaking,
        "breaking_candidates": candidates,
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
