import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import impressum
import make_video_links as mvl
import web_service as ws


def _mock_db(fetchone_value=None, fetchall_value=None, rowcount=1):
    cur = MagicMock()
    cur.fetchone.return_value = fetchone_value
    cur.fetchall.return_value = fetchall_value if fetchall_value is not None else []
    cur.rowcount = rowcount
    cur.__enter__ = MagicMock(return_value=cur)
    cur.__exit__ = MagicMock(return_value=False)
    conn = MagicMock()
    conn.cursor.return_value = cur
    return conn, cur


class TestWatchPlayerAndTokens(unittest.TestCase):
    def setUp(self):
        ws.app.config["TESTING"] = True
        self.client = ws.app.test_client()

    def test_compute_link_token_is_keyed_hmac_sha256(self):
        secret = "unit-test-secret-value"
        tok_123 = ws.compute_link_token(123, secret)
        tok_122 = ws.compute_link_token(122, secret)
        tok_124 = ws.compute_link_token(124, secret)
        plain_sha = hashlib.sha256(b"123").hexdigest()

        self.assertEqual(len(tok_123), 64)
        self.assertNotEqual(tok_123, plain_sha)
        self.assertNotIn("123", tok_123)
        self.assertNotEqual(tok_123, tok_122)
        self.assertNotEqual(tok_123, tok_124)
        self.assertNotEqual(tok_123, ws.compute_link_token(123, "other-secret"))

        with self.assertRaises(ValueError):
            ws.compute_link_token(123, "   ")

    def test_detect_video_mime_type(self):
        self.assertEqual(ws.detect_video_mime_type("http://localhost:8000/media/a.webm"), "video/webm")
        self.assertEqual(ws.detect_video_mime_type("http://localhost:8000/media/a.mp4?v=1"), "video/mp4")
        self.assertEqual(ws.detect_video_mime_type("http://localhost:8000/media/a.ogg"), "video/ogg")

    def test_parse_watch_seconds_validation_and_clamp(self):
        self.assertEqual(ws.parse_watch_seconds(7.5), 7.5)
        self.assertEqual(ws.parse_watch_seconds(0), 0.0)
        self.assertEqual(ws.parse_watch_seconds(999999), ws.MAX_WATCH_SECONDS)

        for bad in (None, True, False, -1, -0.01, "abc", float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(ValueError):
                ws.parse_watch_seconds(bad)

    def test_watch_missing_or_blank_id_returns_400(self):
        resp_missing = self.client.get("/watch")
        self.assertEqual(resp_missing.status_code, 400)

        resp_blank = self.client.get("/watch?id=%20%20")
        self.assertEqual(resp_blank.status_code, 400)

    def test_watch_unknown_token_returns_generic_404(self):
        conn, cur = _mock_db(fetchone_value=None)
        with patch.object(ws, "get_db", return_value=conn):
            resp = self.client.get("/watch?id=nonexistent-token")
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(resp.get_data(as_text=True), "link invalid or unknown")
        sql, params = cur.execute.call_args[0]
        self.assertIn("%s", sql)
        self.assertEqual(params, ("nonexistent-token",))

    def test_watch_valid_token_renders_html5_player_without_leaking_id(self):
        token = ws.compute_link_token(123456, "test-secret")
        row = {
            "id": 123456,
            "company_name": "ACME GmbH",
            "video_url": "http://localhost:8000/media/acme_demo.webm",
        }
        conn, _ = _mock_db(fetchone_value=row)
        with patch.object(ws, "get_db", return_value=conn):
            resp = self.client.get(f"/watch?id={token}")

        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn('<video id="player" width="640" height="360" controls>', html)
        self.assertIn('src="http://localhost/media/acme_demo.webm" type="video/webm"', html)
        self.assertIn('id="endscreen"', html)
        self.assertIn("hidden", html)
        self.assertIn("Try our Demo Shop", html)
        self.assertIn("https://demo.magento.qaddress.com", html)
        self.assertIn("sendBeacon", html)
        self.assertIn("beforeunload", html)
        self.assertIn("seeked", html)
        self.assertIn("watched = 0;", html)
        self.assertIn(token, html)
        self.assertNotIn("123456", html)
        self.assertNotIn("123456", str(dict(resp.headers)))

    def test_resolve_player_video_url_rewrites_loopback_and_keeps_external(self):
        self.assertEqual(
            ws.resolve_player_video_url(
                "http://127.0.0.1:8000/media/demo.webm",
                "https://videos.example.com/",
            ),
            "https://videos.example.com/media/demo.webm",
        )
        self.assertEqual(
            ws.resolve_player_video_url(
                "https://cdn.example.com/media/demo.webm",
                "http://localhost:8000/",
            ),
            "https://cdn.example.com/media/demo.webm",
        )

    def test_load_dotenv_handles_utf8_bom(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_bytes("\ufeffTEST_BOM_KEY=ok_value\n".encode("utf-8"))
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("TEST_BOM_KEY", None)
                impressum.load_dotenv(str(env_file))
                self.assertEqual(os.environ.get("TEST_BOM_KEY"), "ok_value")
                os.environ.pop("TEST_BOM_KEY", None)

    def test_watch_progress_ignores_short_views(self):
        conn, cur = _mock_db()
        with patch.object(ws, "get_db", return_value=conn):
            for sec in (0, 2.5, 5, 5.0):
                resp = self.client.post(
                    "/watch_progress",
                    data=json.dumps({"token": "tok", "seconds": sec}),
                    content_type="application/json",
                )
                self.assertEqual(resp.status_code, 200)
                self.assertFalse(resp.get_json()["stored"])
        cur.execute.assert_not_called()

    def test_watch_progress_updates_with_greatest_and_accepts_text_plain_beacon(self):
        conn, cur = _mock_db(rowcount=1)
        with patch.object(ws, "get_db", return_value=conn):
            resp = self.client.post(
                "/watch_progress",
                data=json.dumps({"token": "valid-tok", "seconds": 5.2}),
                content_type="text/plain",
            )
            resp_round_down = self.client.post(
                "/watch_progress",
                data=json.dumps({"token": "valid-tok", "seconds": 6.1}),
                content_type="application/json",
            )
            resp_round_up = self.client.post(
                "/watch_progress",
                data=json.dumps({"token": "valid-tok", "seconds": 6.8}),
                content_type="application/json",
            )
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertTrue(body["stored"])
        self.assertEqual(body["seconds"], 6)
        self.assertEqual(resp_round_down.get_json()["seconds"], 6)
        self.assertEqual(resp_round_up.get_json()["seconds"], 7)
        sql, params = cur.execute.call_args_list[0][0]
        self.assertIn("GREATEST(video_opened, %s)", sql)
        self.assertEqual(params, (6, "valid-tok"))
        self.assertEqual(conn.commit.call_count, 3)

    def test_watch_progress_unknown_token_and_invalid_inputs(self):
        conn, _ = _mock_db(rowcount=0)
        with patch.object(ws, "get_db", return_value=conn):
            resp_404 = self.client.post("/watch_progress", json={"token": "bad", "seconds": 12})
        self.assertEqual(resp_404.status_code, 404)

        resp_neg = self.client.post("/watch_progress", json={"token": "bad", "seconds": -3})
        self.assertEqual(resp_neg.status_code, 400)

        resp_bool = self.client.post("/watch_progress", json={"token": "bad", "seconds": True})
        self.assertEqual(resp_bool.status_code, 400)

        resp_nan = self.client.post(
            "/watch_progress",
            data='{"token": "bad", "seconds": NaN}',
            content_type="application/json",
        )
        self.assertEqual(resp_nan.status_code, 400)

        resp_notok = self.client.post("/watch_progress", json={"seconds": 10})
        self.assertEqual(resp_notok.status_code, 400)

    def test_make_video_links_selection_generation_and_missing_secret(self):
        conn, cur = _mock_db(
            fetchall_value=[
                {"id": 7, "company_name": "ACME GmbH", "link_token": None, "video_url": "http://localhost:8000/media/a.webm"}
            ]
        )
        links = mvl.generate_video_links(
            conn,
            secret="my-secret",
            base_url="http://localhost:8000/",
            company="ACME GmbH",
            force=False,
        )
        expected_tok = ws.compute_link_token(7, "my-secret")
        self.assertEqual(links, [("ACME GmbH", f"http://localhost:8000/watch?id={expected_tok}")])

        select_sql, select_params = cur.execute.call_args_list[0][0]
        self.assertIn("JOIN videos v ON v.company_name = c.company_name", select_sql)
        self.assertIn("NULLIF(BTRIM(c.link_token), '') IS NULL", select_sql)
        self.assertEqual(select_params, ("ACME GmbH",))

        update_sql, update_params = cur.execute.call_args_list[1][0]
        self.assertIn("UPDATE companies", update_sql)
        self.assertEqual(update_params, (expected_tok, 7))
        conn.commit.assert_called_once()

        with patch.dict(os.environ, {"VIDEO_LINK_SECRET": ""}, clear=False):
            rc = mvl.main(["--env-file", "does_not_exist.env"])
        self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
