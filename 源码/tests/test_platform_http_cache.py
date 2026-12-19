#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""平台静态资源 HTTP 缓存与 gzip 协商回归测试（不依赖 MySQL）。"""

from __future__ import annotations

import gzip
import http.client
import importlib.util
from pathlib import Path
import sys
import tempfile
import threading
import unittest

SOURCE_DIR = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "mango_platform_server_http_cache", SOURCE_DIR / "platform" / "server.py"
)
server = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = server
_spec.loader.exec_module(server)


class QuietHandler(server.Handler):
    def log_message(self, fmt, *args):
        return


class StaticCompressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dist = Path(cls.tmp.name)
        (cls.dist / "assets").mkdir()
        (cls.dist / "live-orchard").mkdir()
        cls.large_js = ("console.log('mango orchard');\n" * 120).encode("utf-8")
        cls.small_js = b"x" * (server.GZIP_MIN_BYTES - 1)
        cls.exact_js = b"y" * server.GZIP_MIN_BYTES
        cls.json_body = ('{"trees":[' + ",".join(str(i) for i in range(800)) + "]}").encode("utf-8")
        cls.html_body = ("<!doctype html><html><body>" + "<p>芒果园</p>" * 160 + "</body></html>").encode("utf-8")
        cls.svg_body = ("<svg xmlns='http://www.w3.org/2000/svg'>" + "<circle r='4'/>" * 120 + "</svg>").encode("utf-8")
        cls.glb_body = bytes(range(256)) * 24
        cls.jpg_body = bytes([255, 216, 255, 224]) + bytes(range(256)) * 16
        (cls.dist / "assets" / "app.js").write_bytes(cls.large_js)
        (cls.dist / "assets" / "small.js").write_bytes(cls.small_js)
        (cls.dist / "assets" / "exact.js").write_bytes(cls.exact_js)
        (cls.dist / "assets" / "icon.svg").write_bytes(cls.svg_body)
        (cls.dist / "live-orchard" / "grass_near_home.json").write_bytes(cls.json_body)
        (cls.dist / "live-orchard" / "m300_animated.glb").write_bytes(cls.glb_body)
        (cls.dist / "live-orchard" / "texture.jpg").write_bytes(cls.jpg_body)
        (cls.dist / "index.html").write_bytes(cls.html_body)
        cls.original_dist = server.DIST_DIR
        server.DIST_DIR = cls.dist
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=5)
        server.DIST_DIR = cls.original_dist
        cls.tmp.cleanup()

    def request(self, path, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", path, headers=headers or {})
        response = conn.getresponse()
        raw = response.read()
        pairs = response.getheaders()
        conn.close()
        return response.status, pairs, raw

    @staticmethod
    def header_values(pairs, name):
        return [value for key, value in pairs if key.lower() == name.lower()]

    @staticmethod
    def header(pairs, name):
        values = StaticCompressionTests.header_values(pairs, name)
        return values[0] if values else None

    def assert_vary_accept_encoding(self, pairs):
        vary = ",".join(self.header_values(pairs, "Vary")).lower()
        self.assertIn("accept-encoding", vary)

    def test_compressible_assets_are_gzipped_when_client_accepts(self):
        for path, expected in (
            ("/assets/app.js", self.large_js),
            ("/live-orchard/grass_near_home.json", self.json_body),
            ("/", self.html_body),
            ("/assets/icon.svg", self.svg_body),
        ):
            with self.subTest(path=path):
                status, headers, raw = self.request(
                    path, {"Accept-Encoding": "gzip, deflate, br"})
                self.assertEqual(status, 200)
                self.assertEqual(self.header(headers, "Content-Encoding"), "gzip")
                self.assert_vary_accept_encoding(headers)
                self.assertEqual(gzip.decompress(raw), expected)
                self.assertEqual(int(self.header(headers, "Content-Length")), len(raw))
                self.assertTrue(self.header(headers, "ETag").endswith('-gzip"'))
                self.assertIsNotNone(self.header(headers, "Last-Modified"))
                self.assertEqual(self.header(headers, "Accept-Ranges"), "bytes")

    def test_uncompressed_path_without_accept_encoding_or_q_zero(self):
        for request_headers in ({}, {"Accept-Encoding": "identity"},
                                {"Accept-Encoding": "gzip;q=0, deflate"},
                                {"Accept-Encoding": "br"}):
            with self.subTest(headers=request_headers):
                status, headers, raw = self.request("/assets/app.js", request_headers)
                self.assertEqual(status, 200)
                self.assertIsNone(self.header(headers, "Content-Encoding"))
                self.assertEqual(raw, self.large_js)
                self.assert_vary_accept_encoding(headers)
                self.assertFalse(self.header(headers, "ETag").endswith('-gzip"'))
                self.assertEqual(int(self.header(headers, "Content-Length")), len(self.large_js))

    def test_threshold_boundary(self):
        status, headers, raw = self.request(
            "/assets/small.js", {"Accept-Encoding": "gzip"})
        self.assertEqual(status, 200)
        self.assertIsNone(self.header(headers, "Content-Encoding"))
        self.assertEqual(raw, self.small_js)
        self.assert_vary_accept_encoding(headers)

        status, headers, raw = self.request(
            "/assets/exact.js", {"Accept-Encoding": "gzip"})
        self.assertEqual(status, 200)
        self.assertEqual(self.header(headers, "Content-Encoding"), "gzip")
        self.assertEqual(gzip.decompress(raw), self.exact_js)
        self.assertLess(len(raw), len(self.exact_js))

    def test_binary_assets_are_not_compressed(self):
        for path, expected in (
            ("/live-orchard/m300_animated.glb", self.glb_body),
            ("/live-orchard/texture.jpg", self.jpg_body),
        ):
            with self.subTest(path=path):
                status, headers, raw = self.request(
                    path, {"Accept-Encoding": "gzip, deflate, br"})
                self.assertEqual(status, 200)
                self.assertIsNone(self.header(headers, "Content-Encoding"))
                self.assertIsNone(self.header(headers, "Vary"))
                self.assertEqual(raw, expected)

    def test_etag_and_last_modified_revalidation(self):
        status, headers, _ = self.request("/assets/app.js", {"Accept-Encoding": "gzip"})
        self.assertEqual(status, 200)
        gzip_etag = self.header(headers, "ETag")
        last_modified = self.header(headers, "Last-Modified")

        status, headers, raw = self.request(
            "/assets/app.js", {"Accept-Encoding": "gzip", "If-None-Match": gzip_etag})
        self.assertEqual(status, 304)
        self.assertEqual(raw, b"")
        self.assertEqual(self.header(headers, "ETag"), gzip_etag)
        self.assert_vary_accept_encoding(headers)

        # 编码表示不同：不带 gzip 协商时 gzip ETag 不应命中 304。
        status, headers, raw = self.request(
            "/assets/app.js", {"If-None-Match": gzip_etag})
        self.assertEqual(status, 200)
        self.assertEqual(raw, self.large_js)
        self.assertIsNone(self.header(headers, "Content-Encoding"))

        status, _, raw = self.request(
            "/assets/app.js", {"Accept-Encoding": "gzip", "If-Modified-Since": last_modified})
        self.assertEqual(status, 304)
        self.assertEqual(raw, b"")

        status, _, raw = self.request(
            "/assets/app.js", {"Accept-Encoding": "gzip", "If-None-Match": '"other-etag"'})
        self.assertEqual(status, 200)
        self.assertEqual(gzip.decompress(raw), self.large_js)

    def test_range_returns_uncompressed_partial_content(self):
        status, headers, raw = self.request(
            "/assets/app.js", {"Accept-Encoding": "gzip", "Range": "bytes=0-9"})
        self.assertEqual(status, 206)
        self.assertEqual(self.header(headers, "Content-Encoding"), None)
        self.assertEqual(self.header(headers, "Content-Range"),
                         f"bytes 0-9/{len(self.large_js)}")
        self.assertEqual(raw, self.large_js[:10])
        self.assertEqual(int(self.header(headers, "Content-Length")), 10)
        self.assertFalse(self.header(headers, "ETag").endswith('-gzip"'))

        status, headers, raw = self.request(
            "/assets/app.js", {"Accept-Encoding": "gzip", "Range": "bytes=-7"})
        self.assertEqual(status, 206)
        self.assertEqual(raw, self.large_js[-7:])

        status, headers, raw = self.request(
            "/assets/app.js", {"Range": f"bytes={len(self.large_js) + 10}-"})
        self.assertEqual(status, 416)
        self.assertEqual(self.header(headers, "Content-Range"),
                         f"bytes */{len(self.large_js)}")
        self.assertEqual(raw, b"")

        # If-Range 不匹配时忽略 Range，返回完整响应。
        status, headers, raw = self.request(
            "/assets/app.js", {"Accept-Encoding": "gzip", "Range": "bytes=0-9",
                               "If-Range": '"stale-etag"'})
        self.assertEqual(status, 200)
        self.assertEqual(self.header(headers, "Content-Encoding"), "gzip")
        self.assertEqual(gzip.decompress(raw), self.large_js)

    def test_api_health_json_advertises_vary_and_small_payload_not_compressed(self):
        status, headers, raw = self.request(
            "/api/health", {"Accept-Encoding": "gzip"})
        self.assertEqual(status, 200)
        self.assertIsNone(self.header(headers, "Content-Encoding"))
        self.assert_vary_accept_encoding(headers)
        self.assertIn(b'"service": "mango-platform"', raw)

    def test_encode_body_and_accept_encoding_helpers(self):
        payload = b'{"items":[' + b"1," * 900 + b"1]}"
        body, compressed = server.encode_body(
            payload, "application/json; charset=utf-8", "gzip")
        self.assertTrue(compressed)
        self.assertEqual(gzip.decompress(body), payload)
        body, compressed = server.encode_body(
            payload, "application/json; charset=utf-8", None)
        self.assertFalse(compressed)
        self.assertEqual(body, payload)
        body, compressed = server.encode_body(
            payload, "image/jpeg", "gzip")
        self.assertFalse(compressed)
        self.assertEqual(body, payload)
        self.assertTrue(server.accepts_gzip("br, gzip;q=0.5"))
        self.assertTrue(server.accepts_gzip("*"))
        self.assertFalse(server.accepts_gzip("gzip;q=0"))
        self.assertFalse(server.accepts_gzip("gzip;q=0, *;q=1"))
        self.assertFalse(server.accepts_gzip(""))
        self.assertEqual(server.parse_range_header("bytes=0-9", 100), (0, 9))
        self.assertEqual(server.parse_range_header("bytes=90-", 100), (90, 99))
        self.assertEqual(server.parse_range_header("bytes=-10", 100), (90, 99))
        self.assertFalse(server.parse_range_header("bytes=100-120", 100))
        self.assertIsNone(server.parse_range_header("items=0-9", 100))


if __name__ == "__main__":
    unittest.main()
