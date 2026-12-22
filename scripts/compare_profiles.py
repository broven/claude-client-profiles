#!/usr/bin/env python3
"""Compare captured platform profiles for a release version, emit
cross-platform-diff.md (and version-diff.md vs previous archived version),
and update profiles/claude-code-cli/latest.json.
"""

import argparse
import json
import os
import re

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


def build_cross_platform_markdown(version: str, profiles: dict[str, dict]) -> str:
    plats = sorted(profiles.keys())
    lines = [
        f"# Claude Code CLI `{version}` — Cross-Platform Wire Profile Comparison",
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

    lines.extend(["", "## 3. Primary Scenario (`cli_oauth_sonnet_stream`) HTTP Header & Body Diff", ""])
    base_msg = _first_message(profiles[base_p], "cli_oauth_sonnet_stream")
    base_order = (base_msg or {}).get("http", {}).get("header_order", [])
    base_hdrs = _headers_map(base_msg)
    base_betas = (base_msg or {}).get("body_shape", {}).get("anthropic_beta_ordered", [])
    base_keys = (base_msg or {}).get("body_shape", {}).get("top_level_key_order", [])

    order_same = True
    betas_same = True
    keys_same = True
    hdr_val_diffs = []

    for p in plats[1:]:
        msg = _first_message(profiles[p], "cli_oauth_sonnet_stream")
        cur_order = (msg or {}).get("http", {}).get("header_order", [])
        cur_hdrs = _headers_map(msg)
        cur_betas = (msg or {}).get("body_shape", {}).get("anthropic_beta_ordered", [])
        cur_keys = (msg or {}).get("body_shape", {}).get("top_level_key_order", [])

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


def build_version_diff_markdown(prev_ver: str, cur_ver: str, prev_profile: dict, cur_profile: dict, plat: str) -> str:
    lines = [
        f"# Claude Code CLI `{prev_ver}` → `{cur_ver}` (`{plat}`) Diff",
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

    lines.extend(["", "## Primary Scenario (`cli_oauth_sonnet_stream`)", ""])
    pm = _first_message(prev_profile, "cli_oauth_sonnet_stream") or {}
    cm = _first_message(cur_profile, "cli_oauth_sonnet_stream") or {}

    p_order = pm.get("http", {}).get("header_order", [])
    c_order = cm.get("http", {}).get("header_order", [])
    if p_order != c_order:
        lines.append(f"- Header order changed: `{p_order}` → `{c_order}`")
    else:
        lines.append("- Header order unchanged.")

    p_betas = pm.get("body_shape", {}).get("anthropic_beta_ordered", [])
    c_betas = cm.get("body_shape", {}).get("anthropic_beta_ordered", [])
    if p_betas != c_betas:
        lines.append(f"- `anthropic-beta` changed:")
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

    lines.append("")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare platform profiles and update latest.json")
    parser.add_argument("--profiles-root", default="profiles/claude-code-cli", help="Root dir of CLI profiles")
    parser.add_argument("--version", required=True, help="Release version directory to process")
    args = parser.parse_args()

    ver_dir = os.path.join(args.profiles_root, args.version)
    if not os.path.isdir(ver_dir):
        raise SystemExit(f"version directory not found: {ver_dir}")

    profiles: dict[str, dict] = {}
    for name in sorted(os.listdir(ver_dir)):
        if not name.endswith(".json"):
            continue
        plat = name[:-5]
        with open(os.path.join(ver_dir, name), "r", encoding="utf-8") as f:
            profiles[plat] = json.load(f)

    if not profiles:
        raise SystemExit(f"no platform JSON files found in {ver_dir}")

    md = build_cross_platform_markdown(args.version, profiles)
    diff_path = os.path.join(ver_dir, "cross-platform-diff.md")
    with open(diff_path, "w", encoding="utf-8") as f:
        f.write(md)

    # Compute version-over-version diff against previous archived version if present
    all_versions = sorted(
        [
            d for d in os.listdir(args.profiles_root)
            if os.path.isdir(os.path.join(args.profiles_root, d)) and re.match(r"^\d+\.\d+\.\d+", d)
        ],
        key=_semver_key,
    )
    prev_versions = [v for v in all_versions if _semver_key(v) < _semver_key(args.version)]
    if prev_versions:
        prev_ver = prev_versions[-1]
        ref_plat = "darwin-arm64" if "darwin-arm64" in profiles else sorted(profiles.keys())[0]
        prev_file = os.path.join(args.profiles_root, prev_ver, f"{ref_plat}.json")
        if os.path.exists(prev_file):
            with open(prev_file, "r", encoding="utf-8") as f:
                prev_profile = json.load(f)
            vdiff = build_version_diff_markdown(prev_ver, args.version, prev_profile, profiles[ref_plat], ref_plat)
            with open(os.path.join(ver_dir, "version-diff.md"), "w", encoding="utf-8") as f:
                f.write(vdiff)

    latest_ver = all_versions[-1] if all_versions else args.version
    latest_dir = os.path.join(args.profiles_root, latest_ver)
    latest_plats = sorted(n[:-5] for n in os.listdir(latest_dir) if n.endswith(".json"))
    latest_index = {
        "schema_version": 1,
        "client": "claude-code-cli",
        "latest_version": latest_ver,
        "platforms": {p: f"profiles/claude-code-cli/{latest_ver}/{p}.json" for p in latest_plats},
        "cross_platform_diff": f"profiles/claude-code-cli/{latest_ver}/cross-platform-diff.md",
        "archived_versions": all_versions,
    }
    with open(os.path.join(args.profiles_root, "latest.json"), "w", encoding="utf-8") as f:
        json.dump(latest_index, f, indent=2)
        f.write("\n")

    print(f"Wrote {diff_path} and updated latest.json (latest={latest_ver}, platforms={latest_plats})")


if __name__ == "__main__":
    main()
