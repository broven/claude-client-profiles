#!/usr/bin/env python3
"""Unit tests for offline_capture.py and compare_profiles.py."""

import os
import socket
import ssl
import sys
import tempfile
import unittest

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

import compare_profiles as cp  # noqa: E402
import offline_capture as oc  # noqa: E402


class OfflineCaptureTests(unittest.TestCase):
    def test_normalize_header_value(self):
        self.assertEqual(
            oc.normalize_header_value("Authorization", "Bearer sk-ant-oat01-secret"),
            "Bearer <redacted:sk-ant-oat01>",
        )
        self.assertEqual(
            oc.normalize_header_value("X-Claude-Code-Session-Id", "11111111-2222-4333-8444-555555555555"),
            "<uuid>",
        )
        self.assertEqual(
            oc.normalize_header_value("Host", "127.0.0.1:54321"),
            "127.0.0.1:<port>",
        )
        self.assertEqual(
            oc.normalize_header_value("x-claude-code-prev-tool-durations", "Read=14ms,Bash=201ms"),
            "Read=<ms>,Bash=<ms>",
        )
        self.assertEqual(
            oc.normalize_header_value("x-claude-code-prev-tool-durations", "Read=4,WebSearch=13"),
            "Read=<ms>,WebSearch=<ms>",
        )

    def test_parse_billing_header(self):
        bh = oc.parse_billing_header(
            "x-anthropic-billing-header: cc_version=2.1.355.a1b; cc_entrypoint=cli; cch=deadb;"
        )
        self.assertIsNotNone(bh)
        self.assertEqual(bh["param_order"], ["cc_version", "cc_entrypoint", "cch"])
        self.assertEqual(bh["cc_version_shape"], "2.1.355.<fp>")
        self.assertEqual(bh["cc_entrypoint"], "cli")
        self.assertEqual(bh["cch_len"], 5)

    def test_loopback_connect_and_tls_capture(self):
        with tempfile.TemporaryDirectory() as td:
            srv = oc.OfflineCaptureServer(cert_dir=td).start()
            try:
                raw = socket.create_connection(("127.0.0.1", srv.port), timeout=5)
                raw.sendall(b"CONNECT api.anthropic.com:443 HTTP/1.1\r\nHost: api.anthropic.com:443\r\n\r\n")
                resp = raw.recv(4096)
                self.assertIn(b"200 Connection Established", resp)

                ctx = ssl.create_default_context(cafile=srv.ca_cert)
                ctx.set_alpn_protocols(["http/1.1"])
                with ctx.wrap_socket(raw, server_hostname="api.anthropic.com") as tls_sock:
                    body = b'{"model":"claude-sonnet-4-6","max_tokens":16,"messages":[{"role":"user","content":"hi"}]}'
                    req = (
                        b"POST /v1/messages HTTP/1.1\r\n"
                        b"Host: api.anthropic.com\r\n"
                        b"Authorization: Bearer sk-ant-oat01-test-token\r\n"
                        b"anthropic-beta: claude-code-20250219,oauth-2025-04-20\r\n"
                        b"Content-Type: application/json\r\n"
                        + f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
                        + body
                    )
                    tls_sock.sendall(req)
                    reply = tls_sock.recv(8192)
                    self.assertIn(b"200 OK", reply)
            finally:
                srv.stop()

            self.assertEqual(len(srv.records), 1)
            rec = srv.records[0]
            self.assertTrue(rec["captured"]["tls"])
            self.assertTrue(rec["captured"]["tls_handshake_ok"])
            self.assertTrue(rec["captured"]["http"])
            self.assertEqual(rec["tls"]["sni"], "api.anthropic.com")
            self.assertTrue(rec["tls"]["ja4"])
            self.assertEqual(
                rec["http"]["header_order"],
                ["Host", "Authorization", "anthropic-beta", "Content-Type", "Content-Length"],
            )
            self.assertEqual(
                rec["body_shape"]["top_level_key_order"],
                ["model", "max_tokens", "messages"],
            )

    def test_cross_platform_comparison(self):
        p1 = {
            "binary": {"bun_version": "1.5.0", "sha256": "aaa111"},
            "build_date": "2026-12-22",
            "runner": {"system": "Darwin", "release": "24.0", "machine": "arm64"},
            "canonical_tls": {
                "tls_version": "1.3", "ja3": "x", "ja3_hash": "h1", "ja4": "j1", "ja4_r": "jr1",
                "cipher_suites": [4865], "extensions": [0], "extension_names": ["server_name"],
                "curves": [4588], "curve_names": ["X25519MLKEM768"], "key_share_groups": [4588],
                "signature_algorithms_hex": ["0x0905"], "signature_algorithm_names": ["mldsa65"],
                "supported_versions": [772], "alpn_offered": ["http/1.1"],
                "grease_present": False, "padding_len": None,
            },
            "scenarios": {
                "cli_oauth_sonnet_stream": {
                    "returncode": 0, "messages_count": 1,
                    "messages": [{
                        "http": {"header_order": ["User-Agent", "X-Stainless-OS"], "request_headers": [["User-Agent", "claude-cli/2.1.355"], ["X-Stainless-OS", "MacOS"]]},
                        "body_shape": {"anthropic_beta_ordered": ["a"], "top_level_key_order": ["model"]},
                    }],
                },
            },
        }
        p2 = {
            **p1,
            "runner": {"system": "Windows", "release": "10", "machine": "AMD64"},
            "scenarios": {
                "cli_oauth_sonnet_stream": {
                    "returncode": 0, "messages_count": 1,
                    "messages": [{
                        "http": {"header_order": ["User-Agent", "X-Stainless-OS"], "request_headers": [["User-Agent", "claude-cli/2.1.355"], ["X-Stainless-OS", "Windows"]]},
                        "body_shape": {"anthropic_beta_ordered": ["a"], "top_level_key_order": ["model"]},
                    }],
                },
            },
        }
        md = cp.build_cross_platform_markdown("2.1.355", {"darwin-arm64": p1, "win32-x64": p2})
        self.assertIn("100% identical", md)
        self.assertIn("X-Stainless-OS", md)

        inv = {
            "app_version": "19.39161.7",
            "pub_date": "2026-12-21T05:34:22.490Z",
            "primary_ccd_version": "2.1.354",
            "runtime": {"electron": "45.7.0", "chromium": "156.0.8078.129", "node": "24.23.0"},
            "asar_signals": {"embedded_ccd_versions": [], "sdk_wrapper_versions": ["0.3.354"], "entrypoints": ["local-agent"], "client_headers": ["anthropic-client-platform"]},
        }
        dmd = cp.build_cross_platform_markdown(
            "19.39161.7", {"darwin-arm64": p1, "win32-x64": p2}, client="claude-desktop", inventory=inv
        )
        self.assertIn("Claude Desktop (Embedded CCD)", dmd)
        self.assertIn("45.7.0", dmd)
        self.assertIn("2.1.354", dmd)

    def test_two_tier_breaking_boundary_detection(self):
        base = {
            "metadata_user_id_format": "legacy_user_account_session",
            "metadata_user_id_keys": [],
            "billing_header": {"param_order": ["cc_version", "cc_entrypoint", "cch"], "has_cch": True, "cch_len": 5},
            "header_order": ["Accept", "Authorization", "User-Agent", "X-Stainless-OS"],
            "top_level_key_order": ["model", "messages", "system", "stream"],
        }
        v_break_uid = {
            **base,
            "metadata_user_id_format": "json_string",
            "metadata_user_id_keys": ["device_id", "account_uuid", "session_id"],
        }
        v_safe_patch = {
            **v_break_uid,
            "header_order": ["Accept", "Authorization", "User-Agent", "X-Stainless-OS", "x-claude-code-request-class"],
            "top_level_key_order": ["model", "messages", "system", "diagnostics", "stream"],
        }
        v_needs_review = {
            **v_safe_patch,
            "header_order": v_safe_patch["header_order"] + ["x-claude-code-foo"],
            "top_level_key_order": v_safe_patch["top_level_key_order"] + ["experimental_envelope"],
        }
        v_break_billing = {
            **v_needs_review,
            "billing_header": {
                "param_order": ["cc_version", "cc_entrypoint", "cch", "cc_sig_v2"],
                "has_cch": True,
                "cch_len": 8,
            },
        }

        # 1) metadata.user_id format change raises derived_min_compatible_version
        r1 = cp.detect_version_boundaries({"2.1.77": base, "2.1.78": v_break_uid, "2.1.79": v_safe_patch})
        self.assertEqual(r1["derived_min_compatible_version"], "2.1.78")
        self.assertEqual(len(r1["breaking_boundaries"]), 1)
        self.assertEqual(r1["breaking_boundaries"][0]["kind"], "metadata_user_id_format_changed")
        self.assertEqual(r1["breaking_candidates"], [])

        # 2) unknown header & unknown body key go to needs_review without raising derived_min
        r2 = cp.detect_version_boundaries({"2.1.78": v_break_uid, "2.1.79": v_safe_patch, "2.1.80": v_needs_review})
        self.assertIsNone(r2["derived_min_compatible_version"])
        self.assertEqual(r2["breaking_boundaries"], [])
        self.assertEqual(len(r2["breaking_candidates"]), 2)
        kinds = {c["kind"] for c in r2["breaking_candidates"]}
        self.assertEqual(kinds, {"unknown_headers_added", "unknown_body_keys_added"})

        # 3) billing header new param + cch_len change raises derived_min
        r3 = cp.detect_version_boundaries({"2.1.80": v_needs_review, "2.1.81": v_break_billing})
        self.assertEqual(r3["derived_min_compatible_version"], "2.1.81")
        b_kinds = {b["kind"] for b in r3["breaking_boundaries"]}
        self.assertEqual(b_kinds, {"billing_cch_format_changed", "billing_header_params_added"})


if __name__ == "__main__":
    unittest.main()
