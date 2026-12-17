"""Offline tests for the single-post Telegram ZIP uploader."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs

from scripts import notify_telegram


class FakeResponse:
    def __init__(self, payload: dict[str, object], status: int = 200) -> None:
        self.status = status
        self._body = json.dumps(payload).encode("utf-8")

    def read(self, limit: int) -> bytes:
        return self._body[:limit]


class FakeConnection:
    def __init__(self, response: FakeResponse | None = None) -> None:
        self.response = response or FakeResponse(
            {"ok": True, "result": {"message_id": 7}}
        )
        self.request_line: tuple[str, str] | None = None
        self.headers: dict[str, str] = {}
        self.sent: list[bytes] = []
        self.form_body: bytes | None = None
        self.closed = False

    def putrequest(self, method: str, path: str) -> None:
        self.request_line = (method, path)

    def putheader(self, name: str, value: str) -> None:
        self.headers[name.lower()] = value

    def endheaders(self) -> None:
        return None

    def send(self, data: bytes) -> None:
        self.sent.append(data)

    def request(
        self, method: str, path: str, body: bytes, headers: dict[str, str]
    ) -> None:
        self.request_line = (method, path)
        self.form_body = body
        self.headers = {key.lower(): value for key, value in headers.items()}

    def getresponse(self) -> FakeResponse:
        return self.response

    def close(self) -> None:
        self.closed = True


class TelegramZipUploadTests(unittest.TestCase):
    def caption_environment(self) -> dict[str, str]:
        return {
            "DEVICE_CODENAME": "miatoll",
            "FOX_VARIANT": "FBEv2",
            "FOX_VERSION": "R12.0_1",
            "FOX_CODEBASE": "2026-12-11 (39d5a53)",
            "BUILD_DURATION": "2m 33s",
            "BUILD_DATE": "2026-12-17",
            "TELEGRAM_DESTINATION": "personal",
        }

    def test_caption_contains_only_the_eight_requested_fields(self) -> None:
        caption = notify_telegram.build_caption(
            self.caption_environment(), 1024, "a" * 32
        )

        self.assertEqual(
            caption.splitlines(),
            [
                "<b>✅ OFOX Compiled Successfully</b>",
                "",
                "📦 <b>Devices:</b> Curtana, gram, Excalibur, Joyeuse",
                "🃏 <b>Variant:</b> FBEv2",
                "🦊 <b>FOX Version:</b> R12.0_1",
                "🎴 <b>Code Base:</b> 2026-12-11 (39d5a53)",
                "⏳ <b>Build Time:</b> 2m 33s",
                "〽️ <b>Zip Size:</b> 1.00 KiB",
                "📅 <b>Date:</b> Thursday, 17 December 2026",
                "",
                "🔑 <b>MD5 Hash:</b>",
                f"<pre><code>{'a' * 32}</code></pre>",
            ],
        )
        self.assertNotIn("run", caption.lower())
        self.assertNotIn("SHA-256", caption)

    def test_channel_caption_omits_personal_success_heading(self) -> None:
        environment = self.caption_environment()
        environment["TELEGRAM_DESTINATION"] = "channel"

        caption = notify_telegram.build_caption(environment, 1024, "a" * 32)

        self.assertNotIn("OFOX Compiled Successfully", caption)
        self.assertIn("📦 <b>Devices:</b> Curtana, gram, Excalibur, Joyeuse", caption)
        self.assertIn("🃏 <b>Variant:</b> FBEv2", caption)
        self.assertIn("🦊 <b>FOX Version:</b> R12.0_1", caption)
        self.assertIn("🎴 <b>Code Base:</b> 2026-12-11 (39d5a53)", caption)
        self.assertIn("⏳ <b>Build Time:</b> 2m 33s", caption)
        self.assertIn("〽️ <b>Zip Size:</b> 1.00 KiB", caption)
        self.assertIn("\n\n🔑 <b>MD5 Hash:</b>\n", caption)
        self.assertTrue(caption.endswith(f"<pre><code>{'a' * 32}</code></pre>"))

    def test_caption_rejects_invalid_type_version_duration_and_codebase(self) -> None:
        for key, value in (
            ("FOX_VARIANT", "eng"),
            ("FOX_VERSION", "R12.0" + "\nRun 2"),
            ("FOX_CODEBASE", "2026-12-11 (39d5a53)\nextra"),
            ("FOX_CODEBASE", "2026-13-11 (39d5a53)"),
            ("BUILD_DURATION", "03:01 PM UTC+06:00 (Asia/Dhaka)"),
            ("BUILD_DURATION", "2 minutes"),
            ("BUILD_DURATION", "<b>2m 33s</b>"),
            ("BUILD_DATE", "17/12/2026"),
            ("TELEGRAM_DESTINATION", "broadcast"),
        ):
            with self.subTest(key=key):
                environment = self.caption_environment()
                environment[key] = value
                with self.assertRaises(notify_telegram.TelegramDeliveryError):
                    notify_telegram.build_caption(environment, 10, "a" * 32)

    def test_personal_and_channel_destination_secrets_are_selected_explicitly(
        self,
    ) -> None:
        self.assertEqual(
            notify_telegram.select_chat_id("personal", "12345", "@fox_channel"),
            "12345",
        )
        self.assertEqual(
            notify_telegram.select_chat_id("channel", "12345", "@fox_channel"),
            "@fox_channel",
        )
        with self.assertRaisesRegex(notify_telegram.TelegramDeliveryError, "missing"):
            notify_telegram.select_chat_id("channel", "12345", "")
        with self.assertRaises(notify_telegram.TelegramDeliveryError):
            notify_telegram.select_chat_id("personal", "12345oops", "@fox_channel")

    def test_cloud_api_streams_one_multipart_document_request(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            zip_path = Path(temporary_directory) / "OFox-R12.0_1-miatoll.zip"
            zip_path.write_bytes(b"compiled zip fixture")
            connection = FakeConnection()

            with patch.object(
                notify_telegram.http.client, "HTTPSConnection", return_value=connection
            ):
                response = notify_telegram.send_document(
                    "123456:secret-token",
                    "12345",
                    "Device: miatoll",
                    zip_path,
                    "https://api.telegram.org",
                    False,
                )

        self.assertTrue(response["ok"])
        self.assertEqual(
            connection.request_line, ("POST", "/bot123456:secret-token/sendDocument")
        )
        self.assertIn("multipart/form-data", connection.headers["content-type"])
        sent_body = b"".join(connection.sent)
        self.assertIn(b'name="document"', sent_body)
        self.assertIn(b"compiled zip fixture", sent_body)
        self.assertIn(b"Device: miatoll", sent_body)
        self.assertIn(b'name="parse_mode"', sent_body)
        self.assertIn(b"HTML", sent_body)
        self.assertEqual(int(connection.headers["content-length"]), len(sent_body))
        self.assertTrue(connection.closed)

    def test_cloud_session_is_released_before_local_bot_api_startup(self) -> None:
        connection = FakeConnection(FakeResponse({"ok": True, "result": True}))

        with patch.object(
            notify_telegram.http.client, "HTTPSConnection", return_value=connection
        ):
            response = notify_telegram.log_out_cloud_bot_api("123456:secret-token")

        self.assertTrue(response["ok"])
        self.assertEqual(
            connection.request_line, ("POST", "/bot123456:secret-token/logOut")
        )
        self.assertEqual(connection.form_body, b"")
        self.assertEqual(connection.headers["content-length"], "0")
        self.assertTrue(connection.closed)

    def test_temporary_local_api_session_is_released_before_server_shutdown(
        self,
    ) -> None:
        connection = FakeConnection(FakeResponse({"ok": True, "result": True}))

        with patch.object(
            notify_telegram.http.client, "HTTPConnection", return_value=connection
        ):
            response = notify_telegram.log_out_local_bot_api(
                "123456:secret-token", "http://127.0.0.1:8081"
            )

        self.assertTrue(response["ok"])
        self.assertEqual(
            connection.request_line, ("POST", "/bot123456:secret-token/logOut")
        )
        self.assertEqual(connection.form_body, b"")
        self.assertTrue(connection.closed)

    def test_local_api_uses_a_local_file_uri_for_large_uploads(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bot api ") as temporary_directory:
            zip_path = Path(temporary_directory) / "large.zip"
            zip_path.write_bytes(b"do not send file bytes over the local API")
            connection = FakeConnection()

            with patch.object(
                notify_telegram.http.client, "HTTPConnection", return_value=connection
            ):
                response = notify_telegram.send_document(
                    "123456:secret-token",
                    "@fox_channel",
                    "Device: miatoll",
                    zip_path,
                    "http://127.0.0.1:8081",
                    True,
                )

        self.assertTrue(response["ok"])
        self.assertEqual(
            connection.request_line, ("POST", "/bot123456:secret-token/sendDocument")
        )
        self.assertIn(
            "application/x-www-form-urlencoded", connection.headers["content-type"]
        )
        form = parse_qs(connection.form_body.decode("utf-8"))
        self.assertEqual(form["chat_id"], ["@fox_channel"])
        self.assertEqual(form["caption"], ["Device: miatoll"])
        self.assertEqual(form["parse_mode"], ["HTML"])
        self.assertEqual(form["document"], [zip_path.resolve().as_uri()])
        self.assertNotIn(b"do not send file bytes", connection.form_body)

    def test_cloud_upload_rejects_files_over_50_mib_before_connecting(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            zip_path = Path(temporary_directory) / "large.zip"
            with zip_path.open("wb") as stream:
                stream.truncate(notify_telegram.CLOUD_UPLOAD_LIMIT + 1)

            with (
                patch.object(notify_telegram.http.client, "HTTPSConnection") as connect,
                self.assertRaisesRegex(
                    notify_telegram.TelegramDeliveryError, "local Telegram Bot API"
                ),
            ):
                notify_telegram.send_document(
                    "123456:secret-token",
                    "12345",
                    "Device: miatoll",
                    zip_path,
                    "https://api.telegram.org",
                    False,
                )

        connect.assert_not_called()

    def test_local_api_rejects_files_over_2000_mb_before_connecting(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            zip_path = Path(temporary_directory) / "too-large.zip"
            with zip_path.open("wb") as stream:
                stream.truncate(notify_telegram.LOCAL_UPLOAD_LIMIT + 1)

            with (
                patch.object(notify_telegram.http.client, "HTTPConnection") as connect,
                self.assertRaisesRegex(
                    notify_telegram.TelegramDeliveryError, "2000 MB"
                ),
            ):
                notify_telegram.send_document(
                    "123456:secret-token",
                    "12345",
                    "Device: miatoll",
                    zip_path,
                    "http://127.0.0.1:8081",
                    True,
                )

        connect.assert_not_called()

    def test_invalid_api_base_and_token_are_rejected_without_network_calls(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            zip_path = Path(temporary_directory) / "build.zip"
            zip_path.write_bytes(b"zip")

            with self.assertRaises(notify_telegram.TelegramDeliveryError):
                notify_telegram.send_document(
                    "123456:token",
                    "12345",
                    "caption",
                    zip_path,
                    "http://example.org:8081",
                    True,
                )
            with self.assertRaisesRegex(
                notify_telegram.TelegramDeliveryError, "malformed"
            ):
                notify_telegram.send_document(
                    "token/with/path",
                    "12345",
                    "caption",
                    zip_path,
                    "https://api.telegram.org",
                    False,
                )

    def test_missing_token_skips_without_logging_any_credential(self) -> None:
        output = io.StringIO()
        with patch.dict(os.environ, {}, clear=True), redirect_stdout(output):
            result = notify_telegram.main(["--zip", "not-used.zip"])

        self.assertEqual(result, 0)
        record = json.loads(output.getvalue())
        self.assertEqual(record["event"], "telegram_zip_upload_skipped")
        self.assertEqual(
            record["reason"], "TELEGRAM_BOT_TOKEN repository secret is missing"
        )
        self.assertNotIn("123456:secret-token", output.getvalue())

    def test_failed_api_response_does_not_leak_bot_token(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            zip_path = Path(temporary_directory) / "build.zip"
            zip_path.write_bytes(b"zip")
            connection = FakeConnection(
                FakeResponse(
                    {"ok": False, "error_code": 400, "description": "bad request"}, 400
                )
            )
            output = io.StringIO()

            with (
                patch.object(
                    notify_telegram.http.client,
                    "HTTPSConnection",
                    return_value=connection,
                ),
                redirect_stdout(output),
                self.assertRaisesRegex(
                    notify_telegram.TelegramDeliveryError, "error_code=400"
                ),
            ):
                notify_telegram.send_document(
                    "123456:secret-token",
                    "12345",
                    "caption",
                    zip_path,
                    "https://api.telegram.org",
                    False,
                )

        self.assertNotIn("secret-token", output.getvalue())


if __name__ == "__main__":
    unittest.main()
