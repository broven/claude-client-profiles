#!/usr/bin/env python3
"""100% air-gapped cross-platform TLS + HTTP/1.1 wire capture engine.

Captures outbound TLS ClientHello fingerprints, exact HTTP/1.1 wire header
casing and order, and JSON request body shapes from official Claude clients
against a loopback-only mock proxy + synthetic responder.

Isolation guarantees:
  1. Mock proxy binds strictly to 127.0.0.1:<ephemeral-port> and NEVER dials
     any external network host.
  2. On macOS, child processes execute inside Seatbelt `sandbox-exec` denying
     all non-localhost network-outbound connections at the kernel level.
  3. On Linux, captures run inside an isolated loopback-only network namespace
     (`unshare --net`) when invoked by CI, with zero non-loopback interfaces.
  4. On Windows, the CI workflow installs a kernel-level Windows Firewall
     outbound block rule for the target executable covering all non-loopback
     IPv4/IPv6 ranges during capture.
"""

import gzip
import hashlib
import json
import os
import platform
import re
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import zlib

GREASE = {
    0x0A0A, 0x1A1A, 0x2A2A, 0x3A3A, 0x4A4A, 0x5A5A, 0x6A6A, 0x7A7A,
    0x8A8A, 0x9A9A, 0xAAAA, 0xBABA, 0xCACA, 0xDADA, 0xEAEA, 0xFAFA,
}

JA4_TLS = {
    0x0304: "13", 0x0303: "12", 0x0302: "11", 0x0301: "10", 0x0300: "s3", 0x0002: "s2",
}

EXT_NAMES = {
    0: "server_name",
    5: "status_request",
    10: "supported_groups",
    11: "ec_point_formats",
    13: "signature_algorithms",
    16: "alpn",
    18: "signed_certificate_timestamp",
    21: "padding",
    22: "encrypt_then_mac",
    23: "extended_master_secret",
    27: "compress_certificate",
    28: "record_size_limit",
    35: "session_ticket",
    41: "pre_shared_key",
    43: "supported_versions",
    44: "cookie",
    45: "psk_key_exchange_modes",
    49: "post_handshake_auth",
    50: "signature_algorithms_cert",
    51: "key_share",
    17513: "application_settings_old",
    17613: "application_settings",
    65037: "encrypted_client_hello",
    65281: "renegotiation_info",
}

CURVE_NAMES = {
    23: "secp256r1",
    24: "secp384r1",
    25: "secp521r1",
    29: "x25519",
    30: "x448",
    4588: "X25519MLKEM768",
    25497: "X25519Kyber768Draft00",
}

SIG_ALG_NAMES = {
    0x0403: "ecdsa_secp256r1_sha256",
    0x0503: "ecdsa_secp384r1_sha384",
    0x0603: "ecdsa_secp521r1_sha512",
    0x0804: "rsa_pss_rsae_sha256",
    0x0805: "rsa_pss_rsae_sha384",
    0x0806: "rsa_pss_rsae_sha512",
    0x0807: "ed25519",
    0x0401: "rsa_pkcs1_sha256",
    0x0501: "rsa_pkcs1_sha384",
    0x0601: "rsa_pkcs1_sha512",
    0x0201: "rsa_pkcs1_sha1",
    0x0904: "mldsa44",
    0x0905: "mldsa65",
    0x0906: "mldsa87",
}

MACOS_SANDBOX_PROFILE = (
    '(version 1)'
    '(allow default)'
    '(deny network-outbound (remote ip "*:*"))'
    '(allow network-outbound (remote ip "localhost:*"))'
)

UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)

CUSTOM_TOOL_PREFIXES = (
    "mcp__",
)


def is_builtin_tool_name(name: object) -> bool:
    """Return True if name is a non-empty built-in tool name (excluding MCP/custom tools)."""
    if not isinstance(name, str):
        return False
    stripped = name.strip()
    if not stripped:
        return False
    low = stripped.lower()
    return not any(low.startswith(prefix) for prefix in CUSTOM_TOOL_PREFIXES)


def extract_builtin_tool_names(tools: object) -> list[str]:
    """Extract sorted unique built-in tool names from a /v1/messages tools array."""
    if not isinstance(tools, list):
        return []
    found: set[str] = set()
    for t in tools:
        if not isinstance(t, dict):
            continue
        name = t.get("name")
        if is_builtin_tool_name(name):
            found.add(name.strip())
    return sorted(found)


def summarize_builtin_tools(scenarios_out: object) -> list[str]:
    """Collect sorted unique built-in tool names across all /v1/messages records in scenarios."""
    if not isinstance(scenarios_out, dict):
        return []
    found: set[str] = set()
    for sc in scenarios_out.values():
        if not isinstance(sc, dict):
            continue
        for msg in sc.get("messages") or []:
            if not isinstance(msg, dict):
                continue
            tools_info = (msg.get("body_shape") or {}).get("tools")
            if not isinstance(tools_info, dict):
                continue
            raw_names = tools_info.get("builtin_tool_names")
            if not isinstance(raw_names, list):
                raw_names = tools_info.get("names")
            if not isinstance(raw_names, list):
                continue
            for name in raw_names:
                if is_builtin_tool_name(name):
                    found.add(name.strip())
    return sorted(found)


DEFERRED_TOOL_LINE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_:-]*$")


def _collect_deferred_from_block(text: str, explicit_tag: bool) -> set[str]:
    found: set[str] = set()
    lines = text.splitlines()
    if explicit_tag:
        for line in lines:
            s = line.strip()
            if s and DEFERRED_TOOL_LINE_RE.match(s) and is_builtin_tool_name(s):
                found.add(s)
        return found
    in_section = False
    for line in lines:
        s = line.strip()
        if not in_section:
            if "deferred tool" in s.lower() and s.endswith(":"):
                in_section = True
            continue
        if not s:
            if found:
                break
            continue
        if DEFERRED_TOOL_LINE_RE.match(s):
            if is_builtin_tool_name(s):
                found.add(s)
            continue
        break
    return found


def extract_deferred_tool_names(obj: object) -> list[str]:
    """Extract deferred built-in tool names announced in request message or system text blocks."""
    if not isinstance(obj, dict):
        return []
    texts: list[str] = []
    sys_val = obj.get("system")
    if isinstance(sys_val, str):
        texts.append(sys_val)
    elif isinstance(sys_val, list):
        for block in sys_val:
            if isinstance(block, dict) and isinstance(block.get("text"), str):
                texts.append(block["text"])
    messages = obj.get("messages")
    if isinstance(messages, list):
        for msg in messages:
            if not isinstance(msg, dict):
                continue
            content = msg.get("content")
            if isinstance(content, str):
                texts.append(content)
            elif isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and isinstance(block.get("text"), str):
                        texts.append(block["text"])
    found: set[str] = set()
    for text in texts:
        for m in re.finditer(
            r"<available-deferred-tools>(.*?)</available-deferred-tools>",
            text,
            flags=re.DOTALL,
        ):
            found |= _collect_deferred_from_block(m.group(1), explicit_tag=True)
        for m in re.finditer(r"<system-reminder>(.*?)</system-reminder>", text, flags=re.DOTALL):
            found |= _collect_deferred_from_block(m.group(1), explicit_tag=False)
    return sorted(found)


def summarize_deferred_tools(scenarios_out: object) -> list[str]:
    """Collect sorted unique deferred built-in tool names across all scenarios."""
    if not isinstance(scenarios_out, dict):
        return []
    found: set[str] = set()
    for sc in scenarios_out.values():
        if not isinstance(sc, dict):
            continue
        for msg in sc.get("messages") or []:
            if not isinstance(msg, dict):
                continue
            tools_info = (msg.get("body_shape") or {}).get("tools")
            if not isinstance(tools_info, dict):
                continue
            raw = tools_info.get("deferred_tool_names")
            if not isinstance(raw, list):
                continue
            for name in raw:
                if is_builtin_tool_name(name):
                    found.add(name.strip())
    return sorted(found)


def _merge_schema_fields(entry: dict, top_keys: object, input_props: object, required: object, type_val: object) -> None:
    existing_top = set(entry.get("top_keys") or [])
    if isinstance(top_keys, list):
        existing_top |= {k for k in top_keys if isinstance(k, str)}
    entry["top_keys"] = sorted(existing_top)

    existing_props = set(entry.get("input_properties") or [])
    if isinstance(input_props, list):
        existing_props |= {k for k in input_props if isinstance(k, str)}
    entry["input_properties"] = sorted(existing_props)

    existing_req = set(entry.get("required") or [])
    if isinstance(required, list):
        existing_req |= {r for r in required if isinstance(r, str)}
    entry["required"] = sorted(existing_req)

    if isinstance(type_val, str) and type_val and not entry.get("type"):
        entry["type"] = type_val


def extract_builtin_tool_schemas(tools: object) -> dict[str, dict]:
    """Extract compact schema summaries for built-in tools from a tools array."""
    if not isinstance(tools, list):
        return {}
    merged: dict[str, dict] = {}
    for t in tools:
        if not isinstance(t, dict):
            continue
        name = t.get("name")
        if not is_builtin_tool_name(name):
            continue
        key = name.strip()
        top_keys = sorted(k for k in t.keys() if isinstance(k, str))
        input_props: list[str] = []
        required: list[str] = []
        input_schema = t.get("input_schema")
        if isinstance(input_schema, dict):
            props = input_schema.get("properties")
            if isinstance(props, dict):
                input_props = sorted(k for k in props.keys() if isinstance(k, str))
            req = input_schema.get("required")
            if isinstance(req, list):
                required = sorted({r for r in req if isinstance(r, str)})
        entry = merged.setdefault(key, {})
        _merge_schema_fields(entry, top_keys, input_props, required, t.get("type"))
    return {k: merged[k] for k in sorted(merged)}


def summarize_builtin_tool_schemas(scenarios_out: object) -> dict[str, dict]:
    """Merge built-in tool schema summaries across all scenarios."""
    if not isinstance(scenarios_out, dict):
        return {}
    merged: dict[str, dict] = {}
    for sc in scenarios_out.values():
        if not isinstance(sc, dict):
            continue
        for msg in sc.get("messages") or []:
            if not isinstance(msg, dict):
                continue
            tools_info = (msg.get("body_shape") or {}).get("tools")
            if not isinstance(tools_info, dict):
                continue
            schemas = tools_info.get("builtin_tool_schemas")
            if not isinstance(schemas, dict):
                continue
            for name, schema in schemas.items():
                if not is_builtin_tool_name(name) or not isinstance(schema, dict):
                    continue
                entry = merged.setdefault(name.strip(), {})
                _merge_schema_fields(
                    entry,
                    schema.get("top_keys"),
                    schema.get("input_properties"),
                    schema.get("required"),
                    schema.get("type"),
                )
    return {k: merged[k] for k in sorted(merged)}


def _ungrease(xs: list[int]) -> list[int]:
    return [x for x in xs if x not in GREASE]


def _find_openssl() -> str:
    found = shutil.which("openssl")
    if found:
        return found
    for candidate in (
        r"C:\Program Files\Git\usr\bin\openssl.exe",
        r"C:\Program Files\Git\mingw64\bin\openssl.exe",
        r"C:\Program Files\OpenSSL-Win64\bin\openssl.exe",
    ):
        if os.path.exists(candidate):
            return candidate
    raise RuntimeError("openssl binary not found on PATH or standard install paths")


def ensure_local_certs(cert_dir: str) -> tuple[str, str, str]:
    """Create a local ephemeral Root CA and leaf cert for api.anthropic.com."""
    os.makedirs(cert_dir, exist_ok=True)
    ca_cert = os.path.join(cert_dir, "ca.pem")
    ca_key = os.path.join(cert_dir, "ca.key")
    leaf_cert = os.path.join(cert_dir, "leaf.pem")
    leaf_key = os.path.join(cert_dir, "leaf.key")
    if all(os.path.exists(p) for p in (ca_cert, ca_key, leaf_cert, leaf_key)):
        return ca_cert, leaf_cert, leaf_key

    openssl = _find_openssl()
    with tempfile.TemporaryDirectory() as td:
        ca_cfg = os.path.join(td, "ca.cnf")
        with open(ca_cfg, "w", encoding="utf-8") as f:
            f.write(
                "[req]\n"
                "distinguished_name=dn\n"
                "x509_extensions=v3_ca\n"
                "prompt=no\n"
                "[dn]\n"
                "CN=claude-client-profiles-offline-ca\n"
                "[v3_ca]\n"
                "basicConstraints=critical,CA:TRUE\n"
                "keyUsage=critical,keyCertSign,cRLSign\n"
                "subjectKeyIdentifier=hash\n"
            )
        subprocess.run(
            [
                openssl, "req", "-x509", "-newkey", "ec",
                "-pkeyopt", "ec_paramgen_curve:prime256v1",
                "-nodes", "-days", "30",
                "-keyout", ca_key, "-out", ca_cert, "-config", ca_cfg,
            ],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

        leaf_csr = os.path.join(td, "leaf.csr")
        leaf_cfg = os.path.join(td, "leaf.cnf")
        with open(leaf_cfg, "w", encoding="utf-8") as f:
            f.write(
                "[req]\n"
                "distinguished_name=dn\n"
                "req_extensions=v3_req\n"
                "prompt=no\n"
                "[dn]\n"
                "CN=api.anthropic.com\n"
                "[v3_req]\n"
                "basicConstraints=CA:FALSE\n"
                "keyUsage=digitalSignature,keyEncipherment\n"
                "extendedKeyUsage=serverAuth\n"
                "subjectAltName=DNS:api.anthropic.com,DNS:*.anthropic.com,"
                "DNS:claude.ai,DNS:*.claude.ai,DNS:localhost,IP:127.0.0.1\n"
            )
        subprocess.run(
            [
                openssl, "req", "-newkey", "ec",
                "-pkeyopt", "ec_paramgen_curve:prime256v1",
                "-nodes", "-keyout", leaf_key, "-out", leaf_csr, "-config", leaf_cfg,
            ],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        subprocess.run(
            [
                openssl, "x509", "-req", "-in", leaf_csr,
                "-CA", ca_cert, "-CAkey", ca_key, "-CAcreateserial",
                "-out", leaf_cert, "-days", "30",
                "-extfile", leaf_cfg, "-extensions", "v3_req",
            ],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    return ca_cert, leaf_cert, leaf_key


def peek_client_hello(conn: socket.socket, timeout: float = 5.0) -> bytes | None:
    """Non-destructively peek the full TLS ClientHello record via MSG_PEEK."""
    conn.settimeout(timeout)
    buf = b""
    try:
        for _ in range(500):
            chunk = conn.recv(32768, socket.MSG_PEEK)
            if not chunk:
                break
            if len(chunk) > len(buf):
                buf = chunk
            if len(buf) >= 5:
                if buf[0] != 0x16:
                    return None
                need = 5 + int.from_bytes(buf[3:5], "big")
                if len(buf) >= need:
                    return buf[:need]
            time.sleep(0.005)
        return buf or None
    except (socket.timeout, OSError):
        return buf or None
    finally:
        try:
            conn.settimeout(None)
        except OSError:
            pass


def parse_client_hello(buf: bytes | None) -> dict:
    fp = {
        "record_length": len(buf) if buf else 0,
        "legacy_version": None,
        "cipher_suites_raw": [],
        "cipher_suites": [],
        "compression_methods": [],
        "extensions_raw": [],
        "extensions": [],
        "extension_names": [],
        "curves": [],
        "curve_names": [],
        "key_share_groups": [],
        "key_share_details": [],
        "point_formats": [],
        "signature_algorithms": [],
        "signature_algorithms_hex": [],
        "signature_algorithm_names": [],
        "supported_versions": [],
        "psk_modes": [],
        "alpn_offered": [],
        "sni": None,
        "padding_len": None,
        "has_pre_shared_key": False,
        "grease_present": False,
        "tls_version": None,
        "ja3": None,
        "ja3_hash": None,
        "ja4": None,
        "ja4_r": None,
    }
    try:
        if not buf or len(buf) < 43 or buf[0] != 0x16 or buf[5] != 0x01:
            return fp
        p = 9
        fp["legacy_version"] = int.from_bytes(buf[p:p + 2], "big")
        p += 2
        p += 32  # client random
        sid_len = buf[p]
        p += 1 + sid_len
        cs_len = int.from_bytes(buf[p:p + 2], "big")
        p += 2
        cs_raw = [int.from_bytes(buf[p + i:p + i + 2], "big") for i in range(0, cs_len, 2)]
        p += cs_len
        fp["cipher_suites_raw"] = cs_raw
        fp["cipher_suites"] = _ungrease(cs_raw)
        if len(cs_raw) != len(fp["cipher_suites"]):
            fp["grease_present"] = True

        comp_len = buf[p]
        p += 1
        fp["compression_methods"] = list(buf[p:p + comp_len])
        p += comp_len
        if p + 2 > len(buf):
            return fp
        ext_total = int.from_bytes(buf[p:p + 2], "big")
        p += 2
        ext_end = min(len(buf), p + ext_total)

        exts_raw = []
        while p + 4 <= ext_end:
            etype = int.from_bytes(buf[p:p + 2], "big")
            elen = int.from_bytes(buf[p + 2:p + 4], "big")
            p += 4
            edata = buf[p:p + elen]
            p += elen
            exts_raw.append(etype)
            if etype in GREASE:
                fp["grease_present"] = True
                continue
            if etype == 0 and len(edata) >= 5:
                nlen = int.from_bytes(edata[3:5], "big")
                fp["sni"] = edata[5:5 + nlen].decode("ascii", "replace")
            elif etype == 10 and len(edata) >= 2:
                glen = int.from_bytes(edata[0:2], "big")
                raw_g = [int.from_bytes(edata[2 + i:4 + i], "big") for i in range(0, min(glen, len(edata) - 2), 2)]
                if len(raw_g) != len(_ungrease(raw_g)):
                    fp["grease_present"] = True
                fp["curves"] = _ungrease(raw_g)
                fp["curve_names"] = [CURVE_NAMES.get(c, f"0x{c:04x}") for c in fp["curves"]]
            elif etype == 11 and len(edata) >= 1:
                plen = edata[0]
                fp["point_formats"] = list(edata[1:1 + plen])
            elif etype == 13 and len(edata) >= 2:
                slen = int.from_bytes(edata[0:2], "big")
                sig_algs = [
                    int.from_bytes(edata[2 + i:4 + i], "big")
                    for i in range(0, min(slen, len(edata) - 2), 2)
                ]
                fp["signature_algorithms"] = sig_algs
                fp["signature_algorithms_hex"] = [f"0x{s:04x}" for s in sig_algs]
                fp["signature_algorithm_names"] = [SIG_ALG_NAMES.get(s, f"0x{s:04x}") for s in sig_algs]
            elif etype == 16 and len(edata) >= 2:
                alen = int.from_bytes(edata[0:2], "big")
                q = 2
                aend = min(len(edata), 2 + alen)
                while q < aend:
                    ll = edata[q]
                    q += 1
                    fp["alpn_offered"].append(edata[q:q + ll].decode("ascii", "replace"))
                    q += ll
            elif etype == 21:
                fp["padding_len"] = len(edata)
            elif etype == 41:
                fp["has_pre_shared_key"] = True
            elif etype == 43 and len(edata) >= 1:
                vlen = edata[0]
                raw_v = [int.from_bytes(edata[1 + i:3 + i], "big") for i in range(0, min(vlen, len(edata) - 1), 2)]
                if len(raw_v) != len(_ungrease(raw_v)):
                    fp["grease_present"] = True
                fp["supported_versions"] = _ungrease(raw_v)
            elif etype == 45 and len(edata) >= 1:
                mlen = edata[0]
                fp["psk_modes"] = list(edata[1:1 + mlen])
            elif etype == 51 and len(edata) >= 2:
                klen = int.from_bytes(edata[0:2], "big")
                q = 2
                kend = min(len(edata), 2 + klen)
                while q + 4 <= kend:
                    grp = int.from_bytes(edata[q:q + 2], "big")
                    kex_len = int.from_bytes(edata[q + 2:q + 4], "big")
                    q += 4 + kex_len
                    if grp in GREASE:
                        fp["grease_present"] = True
                        continue
                    fp["key_share_groups"].append(grp)
                    fp["key_share_details"].append({
                        "group": grp,
                        "name": CURVE_NAMES.get(grp, f"0x{grp:04x}"),
                        "key_exchange_len": kex_len,
                    })

        fp["extensions_raw"] = exts_raw
        fp["extensions"] = _ungrease(exts_raw)
        fp["extension_names"] = [EXT_NAMES.get(e, f"ext_{e}") for e in fp["extensions"]]

        ja3 = ",".join([
            str(fp["legacy_version"] or 0),
            "-".join(str(x) for x in fp["cipher_suites"]),
            "-".join(str(x) for x in fp["extensions"]),
            "-".join(str(x) for x in fp["curves"]),
            "-".join(str(x) for x in fp["point_formats"]),
        ])
        fp["ja3"] = ja3
        fp["ja3_hash"] = hashlib.md5(ja3.encode()).hexdigest()

        max_ver = max(fp["supported_versions"]) if fp["supported_versions"] else (fp["legacy_version"] or 0)
        ver_str = JA4_TLS.get(max_ver, "00")
        fp["tls_version"] = {"13": "1.3", "12": "1.2", "11": "1.1", "10": "1.0"}.get(ver_str, ver_str)
        sni_char = "d" if fp["sni"] and not re.match(r"^\d+\.\d+\.\d+\.\d+$", fp["sni"]) else "i"
        c_cnt = f"{min(len(fp['cipher_suites']), 99):02d}"
        e_cnt = f"{min(len(fp['extensions']), 99):02d}"
        if fp["alpn_offered"]:
            first_a = fp["alpn_offered"][0]
            alpn_tag = (first_a[0] + first_a[-1]) if len(first_a) >= 2 else (first_a + "0")
        else:
            alpn_tag = "00"
        ja4_a = f"t{ver_str}{sni_char}{c_cnt}{e_cnt}{alpn_tag}"
        c_hex = ",".join(f"{x:04x}" for x in sorted(fp["cipher_suites"]))
        e_hex = ",".join(f"{x:04x}" for x in sorted(x for x in fp["extensions"] if x not in (0, 16)))
        s_hex = ",".join(f"{x:04x}" for x in fp["signature_algorithms"])
        ja4_b = hashlib.sha256(c_hex.encode()).hexdigest()[:12] if c_hex else "000000000000"
        c_input = f"{e_hex}_{s_hex}" if s_hex else e_hex
        ja4_c = hashlib.sha256(c_input.encode()).hexdigest()[:12] if c_input else "000000000000"
        fp["ja4"] = f"{ja4_a}_{ja4_b}_{ja4_c}"
        fp["ja4_r"] = f"{ja4_a}_{c_hex}_{e_hex}_{s_hex}"
    except Exception as exc:
        fp["parse_error"] = str(exc)
    return fp


def _read_chunked_body(conn: socket.socket, initial: bytes) -> bytes:
    buf = initial
    out = bytearray()
    while True:
        while b"\r\n" not in buf:
            chunk = conn.recv(65536)
            if not chunk:
                return bytes(out)
            buf += chunk
        size_line, buf = buf.split(b"\r\n", 1)
        size = int(size_line.split(b";", 1)[0].strip(), 16)
        if size == 0:
            while b"\r\n" not in buf:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                buf += chunk
            return bytes(out)
        while len(buf) < size + 2:
            chunk = conn.recv(65536)
            if not chunk:
                break
            buf += chunk
        out.extend(buf[:size])
        buf = buf[size + 2:]


def read_raw_http_request(conn: socket.socket) -> dict | None:
    """Read one HTTP/1.1 request preserving exact wire header casing and order."""
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = conn.recv(65536)
        if not chunk:
            return None
        buf += chunk
        if len(buf) > 2 * 1024 * 1024:
            raise ValueError("HTTP headers exceed 2 MiB")

    head_bytes, rest = buf.split(b"\r\n\r\n", 1)
    lines = head_bytes.split(b"\r\n")
    req_line = lines[0].decode("latin1")
    parts = req_line.split(" ", 2)
    if len(parts) < 3:
        raise ValueError(f"Malformed request line: {req_line!r}")
    method, path, http_version = parts[0], parts[1], parts[2]

    headers: list[tuple[str, str]] = []
    headers_lower: dict[str, list[str]] = {}
    for line in lines[1:]:
        if b":" not in line:
            continue
        k, v = line.split(b":", 1)
        ks = k.decode("latin1")
        vs = v.decode("latin1").strip()
        headers.append((ks, vs))
        headers_lower.setdefault(ks.lower(), []).append(vs)

    te = ",".join(headers_lower.get("transfer-encoding", [])).lower()
    if "chunked" in te:
        body = _read_chunked_body(conn, rest)
    else:
        cl = int(headers_lower.get("content-length", ["0"])[0] or "0")
        body = rest
        while len(body) < cl:
            chunk = conn.recv(min(65536, cl - len(body)))
            if not chunk:
                break
            body += chunk
        body = body[:cl]

    ce = ",".join(headers_lower.get("content-encoding", [])).lower().strip()
    raw_body_len = len(body)
    if ce == "gzip":
        body = gzip.decompress(body)
    elif ce == "deflate":
        body = zlib.decompress(body)
    elif ce == "zstd":
        try:
            import zstandard
            body = zstandard.ZstdDecompressor().decompress(body)
        except Exception:
            pass

    return {
        "method": method,
        "path": path,
        "http_version": http_version,
        "headers": headers,
        "raw_body_len": raw_body_len,
        "body": body,
    }


def _token_tag(tok: str) -> str:
    for prefix in ("sk-ant-oat01", "sk-ant-ort01", "sk-ant-api03", "sk-ant-"):
        if tok.startswith(prefix):
            return prefix
    return "other"


def normalize_header_value(name: str, value: str) -> str:
    low = name.lower()
    if low == "authorization":
        m = re.match(r"^(\S+)\s+(\S+)$", value)
        if m:
            return f"{m.group(1)} <redacted:{_token_tag(m.group(2))}>"
        return "<redacted>"
    if low == "x-api-key":
        return f"<redacted:{_token_tag(value)}>"
    if low == "cookie":
        return "<redacted:cookie>"
    if low == "content-length":
        return "<int>"
    if low == "host" and re.match(r"^127\.0\.0\.1:\d+$", value):
        return "127.0.0.1:<port>"
    if low == "x-claude-code-prev-tool-durations":
        return re.sub(r"=\d+(?:ms)?", "=<ms>", value)
    if UUID_RE.match(value):
        return "<uuid>"
    if low in ("x-claude-code-agent-id",) and re.match(r"^[0-9a-fA-F]{12,}$", value):
        return "<hex-id>"
    return value


def parse_billing_header(text: str) -> dict | None:
    s = text.lstrip()
    if not s.startswith("x-anthropic-billing-header:"):
        return None
    rest = s[len("x-anthropic-billing-header:"):].strip()
    pairs = []
    params = {}
    for seg in rest.split(";"):
        seg = seg.strip()
        if not seg:
            continue
        if "=" in seg:
            k, v = seg.split("=", 1)
            k, v = k.strip(), v.strip()
            pairs.append([k, v])
            params[k] = v
        else:
            pairs.append([seg, ""])
    cc_ver = params.get("cc_version")
    cc_ver_norm = re.sub(r"^(\d+\.\d+\.\d+)\.[0-9a-fA-F]+$", r"\1.<fp>", cc_ver) if cc_ver else None
    return {
        "param_order": [k for k, _ in pairs],
        "cc_version_shape": cc_ver_norm,
        "cc_entrypoint": params.get("cc_entrypoint"),
        "has_cch": "cch" in params,
        "cch_len": len(params["cch"]) if "cch" in params else None,
        "extra_keys": [k for k in params if k not in ("cc_version", "cc_entrypoint", "cch")],
    }


def extract_body_shape(body_bytes: bytes, headers: list[tuple[str, str]]) -> dict:
    shape = {
        "is_json": False,
        "top_level_key_order": [],
        "anthropic_beta_ordered": [],
    }
    for k, v in headers:
        if k.lower() == "anthropic-beta":
            shape["anthropic_beta_ordered"] = [x.strip() for x in v.split(",") if x.strip()]

    if not body_bytes:
        return shape

    try:
        ordered = json.loads(body_bytes.decode("utf-8"), object_pairs_hook=list)
        if not isinstance(ordered, list):
            return shape
        shape["is_json"] = True
        shape["top_level_key_order"] = [k for k, _ in ordered]
        obj = json.loads(body_bytes.decode("utf-8"))
    except Exception as exc:
        shape["json_error"] = str(exc)
        return shape

    for scalar in (
        "model", "max_tokens", "stream", "temperature", "top_p", "top_k",
        "service_tier", "speed", "inference_geo",
    ):
        if scalar in obj:
            shape[scalar] = obj[scalar]

    if "system" in obj:
        sys_val = obj["system"]
        if isinstance(sys_val, str):
            bh = parse_billing_header(sys_val)
            shape["system"] = {
                "type": "string",
                "billing_header": bh,
                "prefix": sys_val[:80] if not bh else "x-anthropic-billing-header:...",
            }
        elif isinstance(sys_val, list):
            blocks = []
            for blk in sys_val:
                if not isinstance(blk, dict):
                    blocks.append({"type": type(blk).__name__})
                    continue
                txt = blk.get("text", "") if isinstance(blk.get("text"), str) else ""
                bh = parse_billing_header(txt) if txt else None
                b_info = {
                    "type": blk.get("type"),
                    "keys": list(blk.keys()),
                    "cache_control": blk.get("cache_control"),
                    "is_billing_header": bh is not None,
                }
                if bh is not None:
                    b_info["billing_header"] = bh
                else:
                    b_info["text_prefix"] = txt[:80].replace("\n", "\\n")
                blocks.append(b_info)
            shape["system"] = {
                "type": "array",
                "block_count": len(blocks),
                "blocks": blocks,
            }

    if "metadata" in obj and isinstance(obj["metadata"], dict):
        md = obj["metadata"]
        md_info: dict = {"keys": list(md.keys())}
        uid = md.get("user_id")
        if isinstance(uid, str):
            if uid.startswith("{"):
                try:
                    uid_pairs = json.loads(uid, object_pairs_hook=list)
                    uid_obj = dict(uid_pairs)
                    md_info["user_id_format"] = "json_string"
                    md_info["user_id_key_order"] = [k for k, _ in uid_pairs]
                    md_info["user_id_summary"] = {
                        k: (v if k in ("cc_entrypoint",) else f"<{type(v).__name__}:len={len(str(v))}>")
                        for k, v in uid_obj.items()
                    }
                except Exception:
                    md_info["user_id_format"] = "malformed_json_string"
            elif uid.startswith("user_"):
                md_info["user_id_format"] = "legacy_user_account_session"
            else:
                md_info["user_id_format"] = "opaque_string"
        shape["metadata"] = md_info

    if "thinking" in obj:
        th = obj["thinking"]
        shape["thinking"] = th if isinstance(th, dict) else {"raw": th}

    if "output_config" in obj:
        oc = obj["output_config"]
        shape["output_config"] = oc if isinstance(oc, dict) else {"raw": oc}

    if "diagnostics" in obj:
        diag = obj["diagnostics"]
        if isinstance(diag, dict):
            shape["diagnostics"] = {
                "keys": list(diag.keys()),
                "field_types": {k: type(v).__name__ for k, v in diag.items()},
            }
        else:
            shape["diagnostics"] = {"type": type(diag).__name__}

    if "context_management" in obj and isinstance(obj["context_management"], dict):
        cm = obj["context_management"]
        edits = cm.get("edits") if isinstance(cm.get("edits"), list) else []
        shape["context_management"] = {
            "keys": list(cm.keys()),
            "edit_types": [e.get("type") for e in edits if isinstance(e, dict)],
        }

    if "tools" in obj and isinstance(obj["tools"], list):
        tools = obj["tools"]
        names = []
        types = set()
        deferred_count = 0
        cached_count = 0
        for t in tools:
            if isinstance(t, dict):
                t_name = t.get("name")
                if isinstance(t_name, str) and t_name.strip():
                    names.append(t_name)
                if t.get("type"):
                    types.add(t["type"])
                if t.get("defer_loading"):
                    deferred_count += 1
                if t.get("cache_control"):
                    cached_count += 1
        shape["tools"] = {
            "count": len(tools),
            "types": sorted(types),
            "deferred_count": deferred_count,
            "cache_control_count": cached_count,
            "names": names,
            "builtin_tool_names": extract_builtin_tool_names(tools),
            "deferred_tool_names": extract_deferred_tool_names(obj),
            "builtin_tool_schemas": extract_builtin_tool_schemas(tools),
        }

    if "tool_choice" in obj:
        shape["tool_choice"] = obj["tool_choice"]

    if "messages" in obj and isinstance(obj["messages"], list):
        msgs = obj["messages"]
        roles = [m.get("role") for m in msgs if isinstance(m, dict)]
        block_types = []
        cache_controls = []
        for m in msgs:
            if not isinstance(m, dict):
                continue
            c = m.get("content")
            if isinstance(c, str):
                block_types.append("str")
            elif isinstance(c, list):
                for b in c:
                    if isinstance(b, dict):
                        block_types.append(b.get("type", "unknown"))
                        if b.get("cache_control"):
                            cache_controls.append(b["cache_control"])
        shape["messages"] = {
            "count": len(msgs),
            "roles": roles,
            "content_block_types": block_types[:30],
            "cache_controls": cache_controls[:10],
        }

    return shape


def http_response(status: int, content_type: str, body_bytes: bytes) -> bytes:
    reason = {200: "OK", 400: "Bad Request", 404: "Not Found"}.get(status, "OK")
    head = (
        f"HTTP/1.1 {status} {reason}\r\n"
        f"Content-Type: {content_type}\r\n"
        f"Content-Length: {len(body_bytes)}\r\n"
        f"request-id: req_offline_01\r\n"
        f"Connection: close\r\n"
        f"\r\n"
    ).encode("latin1")
    return head + body_bytes


def build_synthetic_response(req: dict) -> bytes:
    path = req["path"].split("?", 1)[0]
    method = req["method"].upper()

    if method == "POST" and path == "/v1/messages/count_tokens":
        return http_response(200, "application/json", json.dumps({"input_tokens": 42}).encode())

    if method == "POST" and path == "/v1/messages":
        model = "claude-sonnet-4-6"
        stream = False
        try:
            obj = json.loads(req["body"].decode("utf-8"))
            model = obj.get("model") or model
            stream = bool(obj.get("stream"))
        except Exception:
            pass
        if stream:
            events = [
                ("message_start", {
                    "type": "message_start",
                    "message": {
                        "id": "msg_offline_01",
                        "type": "message",
                        "role": "assistant",
                        "model": model,
                        "content": [],
                        "stop_reason": None,
                        "stop_sequence": None,
                        "usage": {
                            "input_tokens": 12,
                            "cache_creation_input_tokens": 0,
                            "cache_read_input_tokens": 0,
                            "output_tokens": 1,
                        },
                    },
                }),
                ("content_block_start", {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {"type": "text", "text": ""},
                }),
                ("content_block_delta", {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": "OK"},
                }),
                ("content_block_stop", {"type": "content_block_stop", "index": 0}),
                ("message_delta", {
                    "type": "message_delta",
                    "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                    "usage": {"output_tokens": 3},
                }),
                ("message_stop", {"type": "message_stop"}),
            ]
            sse = "".join(f"event: {ev}\ndata: {json.dumps(data)}\n\n" for ev, data in events).encode()
            return http_response(200, "text/event-stream; charset=utf-8", sse)
        payload = json.dumps({
            "id": "msg_offline_01",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": [{"type": "text", "text": "OK"}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 12, "output_tokens": 3},
        }).encode()
        return http_response(200, "application/json", payload)

    if method == "POST" and path in ("/v1/oauth/token", "/oauth/token"):
        payload = json.dumps({
            "token_type": "Bearer",
            "access_token": "sk-ant-oat01-offline-mock-access-token",
            "refresh_token": "sk-ant-ort01-offline-mock-refresh-token",
            "expires_in": 28800,
            "scope": "user:inference user:profile",
        }).encode()
        return http_response(200, "application/json", payload)

    if method == "GET" and path == "/api/oauth/profile":
        payload = json.dumps({
            "account": {"uuid": "00000000-0000-4000-8000-000000000001", "email": "offline@example.invalid"},
            "organization": {"uuid": "00000000-0000-4000-8000-000000000002", "organization_type": "claude_max"},
        }).encode()
        return http_response(200, "application/json", payload)

    if method == "GET" and path.startswith("/api/oauth/claude_cli/roles"):
        return http_response(200, "application/json", json.dumps({"roles": []}).encode())

    return http_response(200, "application/json", b"{}")


class OfflineCaptureServer:
    """Loopback-only TLS-terminating capture server supporting CONNECT + direct HTTPS."""

    def __init__(self, cert_dir: str, alpn_protocols=("http/1.1",), response_handler=None):
        self.ca_cert, self.leaf_cert, self.leaf_key = ensure_local_certs(cert_dir)
        self.ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.ssl_ctx.load_cert_chain(self.leaf_cert, self.leaf_key)
        if alpn_protocols:
            self.ssl_ctx.set_alpn_protocols(list(alpn_protocols))
        self.response_handler = response_handler
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(64)
        self.port = self.sock.getsockname()[1]
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self.records: list[dict] = []
        self._msg_turn = 0
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self._stop.set()
        try:
            self.sock.close()
        except OSError:
            pass
        self._thread.join(timeout=2.0)

    def _accept_loop(self):
        self.sock.settimeout(0.2)
        while not self._stop.is_set():
            try:
                conn, _addr = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            t = threading.Thread(target=self._handle_conn, args=(conn,), daemon=True)
            t.start()

    def _handle_conn(self, conn: socket.socket):
        connect_target = None
        try:
            conn.settimeout(5.0)
            first = conn.recv(8, socket.MSG_PEEK)
            if not first:
                return
            if first.startswith(b"CONNECT "):
                head = b""
                while b"\r\n\r\n" not in head:
                    c = conn.recv(4096)
                    if not c:
                        return
                    head += c
                line = head.split(b"\r\n", 1)[0].decode("latin1")
                parts = line.split(" ")
                connect_target = parts[1] if len(parts) >= 2 else ""
                conn.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            elif first[0] != 0x16:
                req = read_raw_http_request(conn)
                if req:
                    self._record(connect_target, None, None, req, tls_ok=False)
                    conn.sendall(build_synthetic_response(req))
                return

            hello_bytes = peek_client_hello(conn, timeout=5.0)
            tls_fp = parse_client_hello(hello_bytes) if hello_bytes else None

            tls_conn = None
            alpn_neg = None
            try:
                tls_conn = self.ssl_ctx.wrap_socket(conn, server_side=True)
                alpn_neg = tls_conn.selected_alpn_protocol()
            except Exception as exc:
                self._record(connect_target, tls_fp, None, None, tls_ok=False, tls_error=str(exc))
                return

            try:
                tls_conn.settimeout(10.0)
                req = read_raw_http_request(tls_conn)
                if req:
                    self._record(connect_target, tls_fp, alpn_neg, req, tls_ok=True)
                    resp_bytes = None
                    if self.response_handler is not None:
                        with self._lock:
                            if req["path"].split("?", 1)[0] == "/v1/messages":
                                self._msg_turn += 1
                                turn = self._msg_turn
                            else:
                                turn = self._msg_turn
                        resp_bytes = self.response_handler(req, turn)
                    if resp_bytes is None:
                        resp_bytes = build_synthetic_response(req)
                    tls_conn.sendall(resp_bytes)
                else:
                    self._record(connect_target, tls_fp, alpn_neg, None, tls_ok=True)
            finally:
                try:
                    tls_conn.close()
                except OSError:
                    pass
        except Exception as exc:
            self._record(connect_target, None, None, None, tls_ok=False, tls_error=str(exc))
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def _record(self, connect_target, tls_fp, alpn_neg, req, tls_ok=True, tls_error=None):
        entry: dict = {
            "connect_target": connect_target,
            "captured": {
                "tls": tls_fp is not None,
                "tls_handshake_ok": tls_ok,
                "http": req is not None,
            },
        }
        if tls_error:
            entry["tls_error"] = tls_error
        if tls_fp is not None:
            tls_out = dict(tls_fp)
            # Record length varies slightly if SNI is 127.0.0.1 vs api.anthropic.com; keep exact value.
            tls_out["alpn_negotiated"] = alpn_neg
            entry["tls"] = tls_out
        if req is not None:
            norm_headers = [[k, normalize_header_value(k, v)] for k, v in req["headers"]]
            entry["http"] = {
                "method": req["method"],
                "path": req["path"],
                "http_version": req["http_version"],
                "header_order": [k for k, _ in req["headers"]],
                "request_headers": norm_headers,
            }
            entry["body_shape"] = extract_body_shape(req["body"], req["headers"])
        with self._lock:
            self.records.append(entry)


def run_isolated(cmd: list[str], env: dict[str, str], stdin_data: bytes | None = None,
                 timeout: int = 35, cwd: str | None = None) -> subprocess.CompletedProcess:
    """Run cmd with platform-appropriate kernel network isolation."""
    sys_name = platform.system().lower()
    if sys_name == "darwin" and shutil.which("sandbox-exec"):
        full_cmd = ["sandbox-exec", "-p", MACOS_SANDBOX_PROFILE] + list(cmd)
    else:
        # On Linux CI, the entire capture script runs inside `unshare --net` (loopback-only netns).
        # On Windows CI, a Windows Firewall outbound rule blocks all non-loopback traffic for the binary.
        full_cmd = list(cmd)
    return subprocess.run(
        full_cmd,
        input=stdin_data,
        env=env,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
    )


def make_isolated_env(proxy_port: int, ca_cert: str, home_dir: str, extra_env: dict | None = None,
                      use_proxy: bool = True, use_base_url: bool = False) -> dict[str, str]:
    tmp_dir = os.path.join(home_dir, "tmp")
    os.makedirs(tmp_dir, exist_ok=True)

    env: dict[str, str] = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin:/usr/local/bin"),
        "HOME": home_dir,
        "TMPDIR": tmp_dir,
        "TEMP": tmp_dir,
        "TMP": tmp_dir,
        "LANG": "en_US.UTF-8",
        "TERM": "xterm-256color",
        "NODE_EXTRA_CA_CERTS": ca_cert,
        "SSL_CERT_FILE": ca_cert,
        "DISABLE_AUTOUPDATER": "1",
        "DISABLE_TELEMETRY": "1",
        "DISABLE_ERROR_REPORTING": "1",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "NO_PROXY": "",
        "no_proxy": "",
    }

    if os.name == "nt":
        # Preserve essential Windows runtime vars so Winsock and Bun initialize cleanly.
        for key in (
            "SYSTEMROOT", "SystemRoot", "WINDIR", "COMSPEC", "ComSpec",
            "PATHEXT", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS", "OS",
        ):
            val = os.environ.get(key)
            if val is not None:
                env[key] = val
        appdata = os.path.join(home_dir, "AppData", "Roaming")
        localappdata = os.path.join(home_dir, "AppData", "Local")
        os.makedirs(appdata, exist_ok=True)
        os.makedirs(localappdata, exist_ok=True)
        env["USERPROFILE"] = home_dir
        env["APPDATA"] = appdata
        env["LOCALAPPDATA"] = localappdata
        git_bash = r"C:\Program Files\Git\bin\bash.exe"
        if os.path.exists(git_bash):
            env["CLAUDE_CODE_GIT_BASH_PATH"] = git_bash

    if use_proxy:
        proxy_url = f"http://127.0.0.1:{proxy_port}"
        env["HTTPS_PROXY"] = proxy_url
        env["HTTP_PROXY"] = proxy_url
        env["https_proxy"] = proxy_url
        env["http_proxy"] = proxy_url
    if use_base_url:
        env["ANTHROPIC_BASE_URL"] = f"https://127.0.0.1:{proxy_port}"
    if extra_env:
        for k, v in extra_env.items():
            if v is None:
                env.pop(k, None)
            else:
                env[k] = v
    return env


def _run_isolated_pty(cmd: list[str], env: dict[str, str], cwd: str,
                      timeout: int, records: list[dict]) -> tuple[int, bool, str]:
    import errno
    import pty
    import select

    if platform.system().lower() == "darwin" and shutil.which("sandbox-exec"):
        cmd = ["sandbox-exec", "-p", MACOS_SANDBOX_PROFILE] + list(cmd)
    master, slave = pty.openpty()
    proc = None
    output_tail = b""
    timed_out = False
    try:
        try:
            proc = subprocess.Popen(cmd, env=env, cwd=cwd, stdin=slave, stdout=slave,
                                    stderr=slave, close_fds=True)
        finally:
            os.close(slave)
        os.set_blocking(master, False)
        deadline = time.monotonic() + timeout
        captured_at = None
        while True:
            now = time.monotonic()
            if captured_at is None and any(
                r.get("http", {}).get("path", "").split("?", 1)[0] == "/v1/messages"
                for r in records
            ):
                captured_at = now
            if captured_at is not None and now >= captured_at + 0.3:
                break
            if now >= deadline:
                timed_out = captured_at is None and proc.poll() is None
                break
            wait_until = min(deadline, captured_at + 0.3) if captured_at is not None else deadline
            ready, _, _ = select.select([master], [], [], min(0.05, max(0, wait_until - now)))
            if not ready:
                if proc.poll() is not None:
                    break
                continue
            try:
                chunk = os.read(master, 65536)
            except BlockingIOError:
                continue
            except OSError as exc:
                # Linux reports the closed slave as EIO rather than an empty read.
                if exc.errno != errno.EIO:
                    raise
                break
            if not chunk:
                break
            output_tail = (output_tail + chunk)[-400:]
    finally:
        try:
            if proc is not None:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=2)
                else:
                    proc.wait(timeout=2)
        finally:
            os.close(master)
    return proc.returncode, timed_out, output_tail.decode("utf-8", "replace")


def capture_scenario(binary_path: str, cert_dir: str, name: str, cli_args: list[str],
                     extra_env: dict | None = None, stdin_data: bytes | None = None,
                     use_proxy: bool = True, use_base_url: bool = False,
                     timeout: int = 35, response_handler=None, seed_version: str = "2.1.355",
                     use_pty: bool = False) -> dict:
    binary_path = os.path.abspath(binary_path)
    srv = OfflineCaptureServer(cert_dir=cert_dir, response_handler=response_handler).start()
    home_dir = os.path.realpath(tempfile.mkdtemp(prefix="cc-offline-home-"))
    try:
        claude_json = os.path.join(home_dir, ".claude.json")
        with open(claude_json, "w", encoding="utf-8") as f:
            json.dump({
                "hasCompletedOnboarding": True,
                "theme": "dark",
                "projects": {home_dir: {
                    "hasTrustDialogAccepted": True,
                    "hasCompletedProjectOnboarding": True,
                }},
                "lastOnboardingVersion": seed_version,
                "numStartups": 1,
                "oauthAccount": {
                    "accountUuid": "11111111-1111-4111-8111-111111111111",
                    "emailAddress": "offline@example.invalid",
                    "organizationUuid": "22222222-2222-4222-8222-222222222222",
                },
            }, f)
        env = make_isolated_env(
            srv.port, srv.ca_cert, home_dir=home_dir, extra_env=extra_env,
            use_proxy=use_proxy, use_base_url=use_base_url,
        )
        pty_mode = None
        if use_pty and os.name != "nt":
            pty_mode = "posix_pty"
            rc, timed_out, stderr_tail = _run_isolated_pty(
                [binary_path] + list(cli_args), env, home_dir, timeout, srv.records,
            )
        else:
            run_args = list(cli_args)
            if use_pty:
                pty_mode = "fallback_non_pty"
                if "-p" not in run_args and "--print" not in run_args:
                    run_args.insert(0, "-p")
            try:
                proc = run_isolated(
                    [binary_path] + run_args,
                    env=env,
                    stdin_data=stdin_data,
                    timeout=timeout,
                    cwd=home_dir,
                )
                rc = proc.returncode
                timed_out = False
                stderr_tail = proc.stderr.decode("utf-8", "replace")[-400:]
            except subprocess.TimeoutExpired as exc:
                rc = -1
                timed_out = True
                stderr_tail = (exc.stderr or b"").decode("utf-8", "replace")[-400:]

        records = list(srv.records)
        messages_reqs = [
            r for r in records
            if r.get("http", {}).get("path", "").startswith("/v1/messages")
        ]
        other_paths = sorted({
            f"{r.get('http', {}).get('method', '')} {r.get('http', {}).get('path', '').split('?', 1)[0]}"
            for r in records
            if r.get("http") and not r.get("http", {}).get("path", "").startswith("/v1/messages")
        })
        out: dict = {
            "scenario": name,
            "args": list(cli_args),
            "use_proxy": use_proxy,
            "use_base_url": use_base_url,
            "returncode": rc,
            "timed_out": timed_out,
            "messages_count": len(messages_reqs),
            "messages": messages_reqs,
            "other_endpoints_seen": other_paths,
        }
        if pty_mode is not None:
            out["pty_mode"] = pty_mode
        if len(messages_reqs) == 0 and stderr_tail:
            out["stderr_tail"] = stderr_tail
        return out
    finally:
        srv.stop()
        shutil.rmtree(home_dir, ignore_errors=True)
