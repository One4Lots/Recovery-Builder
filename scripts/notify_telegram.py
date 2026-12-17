#!/usr/bin/env python3
"""Send the compiled OrangeFox ZIP as one compact Telegram document post."""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import re
import secrets
import ssl
import sys
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit

CLOUD_UPLOAD_LIMIT = 50 * 1024 * 1024
LOCAL_UPLOAD_LIMIT = 2_000_000_000
MAX_RESPONSE_BYTES = 1024 * 1024
SAFE_FILENAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*\.zip$")
FOX_VERSION = re.compile(r"R[0-9]+(?:\.[0-9]+)+(?:_[A-Za-z0-9.+-]+)?\Z")
FOX_CODEBASE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2} \([0-9a-f]{7,40}\)\Z")
MD5_HEX = re.compile(r"[0-9a-f]{32}\Z")
CHAT_ID = re.compile(r"(?:-?[0-9]{1,20}|@[A-Za-z0-9_]{5,32})\Z")
BUILD_DURATION_TEXT = re.compile(
    r"(?:[0-9]+h [0-5][0-9]m [0-5][0-9]s|[1-5]?[0-9]m [0-5]?[0-9]s|[0-9]+s)\Z"
)
WEEKDAYS = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)
MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


class TelegramDeliveryError(RuntimeError):
    """A validation or Telegram Bot API request failed."""


def log_event(level: str, event: str, **fields: Any) -> None:
    """Write a small structured status record without tokens or chat IDs."""
    record = {"level": level.upper(), "event": event}
    record.update(fields)
    print(json.dumps(record, ensure_ascii=False, sort_keys=True), flush=True)


def human_size(byte_count: int) -> str:
    size = float(byte_count)
    if size < 1024:
        return f"{byte_count} B"
    for unit in ("KiB", "MiB", "GiB", "TiB"):
        size /= 1024.0
        if size < 1024.0 or unit == "TiB":
            return f"{size:.2f} {unit}"
    return f"{size:.2f} TiB"


def select_chat_id(destination: str, personal_chat_id: str, channel_id: str) -> str:
    if destination == "personal":
        selected = personal_chat_id.strip()
    elif destination == "channel":
        selected = channel_id.strip()
    else:
        raise TelegramDeliveryError("TELEGRAM_DESTINATION must be personal or channel.")
    if not selected:
        raise TelegramDeliveryError(
            f"The repository secret for the {destination} Telegram destination is missing."
        )
    if not CHAT_ID.fullmatch(selected):
        raise TelegramDeliveryError("The selected Telegram chat ID is malformed.")
    return selected


def build_caption(environment: dict[str, str], byte_count: int, md5_value: str) -> str:
    device = environment.get("DEVICE_CODENAME", "").strip()
    variant = environment.get("FOX_VARIANT", "").strip()
    version = environment.get("FOX_VERSION", "").strip()
    codebase = environment.get("FOX_CODEBASE", "").strip()
    build_duration = environment.get("BUILD_DURATION", "").strip()
    build_date = environment.get("BUILD_DATE", "").strip()
    destination = environment.get("TELEGRAM_DESTINATION", "personal").strip()

    if destination not in {"personal", "channel"}:
        raise TelegramDeliveryError("TELEGRAM_DESTINATION must be personal or channel.")
    if device != "miatoll":
        raise TelegramDeliveryError(
            "The Telegram post is restricted to device miatoll."
        )
    if variant != "FBEv2":
        raise TelegramDeliveryError("The recovery did not report the FBEv2 variant.")
    if not FOX_VERSION.fullmatch(version):
        raise TelegramDeliveryError(
            "OrangeFox reported an invalid full release version."
        )
    if not FOX_CODEBASE.fullmatch(codebase):
        raise TelegramDeliveryError("OrangeFox reported an invalid codebase version.")
    try:
        date.fromisoformat(codebase[:10])
    except ValueError as exc:
        raise TelegramDeliveryError(
            "OrangeFox reported an invalid codebase date."
        ) from exc
    if not BUILD_DURATION_TEXT.fullmatch(build_duration):
        raise TelegramDeliveryError("Build duration has an invalid format.")
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", build_date):
        raise TelegramDeliveryError("Build date must use YYYY-MM-DD.")
    try:
        parsed_build_date = date.fromisoformat(build_date)
    except ValueError as exc:
        raise TelegramDeliveryError("Build date must use YYYY-MM-DD.") from exc
    if not MD5_HEX.fullmatch(md5_value):
        raise TelegramDeliveryError(
            "The ZIP MD5 must contain exactly 32 lowercase hex digits."
        )
    if byte_count <= 0:
        raise TelegramDeliveryError("The compiled ZIP is empty.")

    formatted_date = (
        f"{WEEKDAYS[parsed_build_date.weekday()]}, {parsed_build_date.day} "
        f"{MONTHS[parsed_build_date.month - 1]} {parsed_build_date.year}"
    )
    caption_lines: list[str] = []
    if destination == "personal":
        caption_lines.extend(("<b>✅ OFOX Compiled Successfully</b>", ""))
    caption_lines.extend(
        (
            "📦 <b>Devices:</b> Curtana, gram, Excalibur, Joyeuse",
            f"🃏 <b>Variant:</b> {variant}",
            f"🦊 <b>FOX Version:</b> {version}",
            f"🎴 <b>Code Base:</b> {codebase}",
            f"⏳ <b>Build Time:</b> {build_duration}",
            f"〽️ <b>Zip Size:</b> {human_size(byte_count)}",
            f"📅 <b>Date:</b> {formatted_date}",
            "",
            "🔑 <b>MD5 Hash:</b>",
            f"<pre><code>{md5_value}</code></pre>",
        )
    )
    return "\n".join(caption_lines)


def md5_file(path: Path) -> str:
    digest = hashlib.md5(usedforsecurity=False)
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _connection(
    base_url: str, local_api: bool
) -> tuple[http.client.HTTPConnection, str]:
    parts = urlsplit(base_url)
    if parts.username or parts.password or parts.query or parts.fragment:
        raise TelegramDeliveryError(
            "Telegram API base URL contains unsupported components."
        )
    if local_api:
        if (
            parts.scheme != "http"
            or parts.hostname not in {"127.0.0.1", "localhost", "::1"}
            or not parts.port
            or parts.path not in {"", "/"}
        ):
            raise TelegramDeliveryError(
                "Large ZIPs may use only a loopback local Bot API server."
            )
        connection: http.client.HTTPConnection = http.client.HTTPConnection(
            parts.hostname, parts.port, timeout=600
        )
    else:
        if parts.scheme != "https" or parts.hostname != "api.telegram.org":
            raise TelegramDeliveryError(
                "Cloud Bot API uploads must use https://api.telegram.org."
            )
        if parts.path not in {"", "/"}:
            raise TelegramDeliveryError(
                "Telegram API base URL must not contain a path."
            )
        connection = http.client.HTTPSConnection(
            parts.hostname,
            parts.port or 443,
            context=ssl.create_default_context(),
            timeout=300,
        )
    return connection, "/bot{token}/sendDocument"


def _multipart_body(
    file_path: Path, chat_id: str, caption: str, boundary: str
) -> tuple[bytes, bytes, int]:
    fields = (("chat_id", chat_id), ("caption", caption), ("parse_mode", "HTML"))
    field_parts = [
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
            f"{value}\r\n"
        ).encode()
        for name, value in fields
    ]
    file_header = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="document"; filename="{file_path.name}"\r\n'
        "Content-Type: application/zip\r\n\r\n"
    ).encode("ascii")
    trailer = f"\r\n--{boundary}--\r\n".encode("ascii")
    prefix = b"".join(field_parts) + file_header
    content_length = len(prefix) + file_path.stat().st_size + len(trailer)
    return prefix, trailer, content_length


def _read_api_response(connection: http.client.HTTPConnection) -> dict[str, Any]:
    response = connection.getresponse()
    raw_body = response.read(MAX_RESPONSE_BYTES)
    try:
        data = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    if not 200 <= response.status < 300 or data.get("ok") is not True:
        error_code = data.get("error_code", response.status)
        raise TelegramDeliveryError(
            f"Telegram Bot API rejected the ZIP post (error_code={error_code})."
        )
    return data


def _log_out_bot_api(token: str, base_url: str, local_api: bool) -> dict[str, Any]:
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        raise TelegramDeliveryError("TELEGRAM_BOT_TOKEN is empty or malformed.")
    connection, _ = _connection(base_url, local_api=local_api)
    try:
        connection.request(
            "POST",
            f"/bot{token}/logOut",
            body=b"",
            headers={
                "Accept": "application/json",
                "Content-Length": "0",
                "User-Agent": "orangefox-miatoll-ci/2.0",
            },
        )
        response = _read_api_response(connection)
        if response.get("result") is not True:
            raise TelegramDeliveryError(
                "Telegram Bot API did not confirm release of the bot session."
            )
        return response
    except (OSError, http.client.HTTPException) as exc:
        raise TelegramDeliveryError(
            f"Telegram Bot API logout failed ({type(exc).__name__})."
        ) from None
    finally:
        connection.close()


def log_out_cloud_bot_api(token: str) -> dict[str, Any]:
    """Release a cloud API bot session before starting the local Bot API server."""
    return _log_out_bot_api(token, "https://api.telegram.org", local_api=False)


def log_out_local_bot_api(token: str, base_url: str) -> dict[str, Any]:
    """Release the temporary local Bot API session before stopping its server."""
    return _log_out_bot_api(token, base_url, local_api=True)


def send_document(
    token: str,
    chat_id: str,
    caption: str,
    file_path: Path,
    base_url: str,
    local_api: bool,
) -> dict[str, Any]:
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        raise TelegramDeliveryError("TELEGRAM_BOT_TOKEN is empty or malformed.")
    if not SAFE_FILENAME.fullmatch(file_path.name):
        raise TelegramDeliveryError("ZIP filename contains unsupported characters.")
    size = file_path.stat().st_size
    if local_api and size > LOCAL_UPLOAD_LIMIT:
        raise TelegramDeliveryError(
            "The local Telegram Bot API supports ZIPs up to 2000 MB."
        )
    if not local_api and size > CLOUD_UPLOAD_LIMIT:
        raise TelegramDeliveryError(
            "ZIP exceeds 50 MiB; the official local Telegram Bot API is required."
        )

    connection, endpoint_template = _connection(base_url, local_api)
    endpoint = endpoint_template.format(token=token)
    try:
        if local_api:
            form = urlencode(
                {
                    "chat_id": chat_id,
                    "caption": caption,
                    "parse_mode": "HTML",
                    "document": file_path.resolve().as_uri(),
                }
            ).encode("utf-8")
            connection.request(
                "POST",
                endpoint,
                body=form,
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/x-www-form-urlencoded; charset=utf-8",
                    "Content-Length": str(len(form)),
                    "User-Agent": "orangefox-miatoll-ci/2.0",
                },
            )
        else:
            boundary = f"orangefox-{secrets.token_hex(24)}"
            prefix, trailer, content_length = _multipart_body(
                file_path, chat_id, caption, boundary
            )
            connection.putrequest("POST", endpoint)
            connection.putheader("Accept", "application/json")
            connection.putheader(
                "Content-Type", f"multipart/form-data; boundary={boundary}"
            )
            connection.putheader("Content-Length", str(content_length))
            connection.putheader("User-Agent", "orangefox-miatoll-ci/2.0")
            connection.endheaders()
            connection.send(prefix)
            with file_path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    connection.send(chunk)
            connection.send(trailer)
        return _read_api_response(connection)
    except (OSError, http.client.HTTPException) as exc:
        raise TelegramDeliveryError(
            f"Telegram upload request failed ({type(exc).__name__})."
        ) from None
    finally:
        connection.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    operation = parser.add_mutually_exclusive_group(required=True)
    operation.add_argument("--zip", type=Path, help="verified build ZIP to upload")
    operation.add_argument(
        "--logout-cloud",
        action="store_true",
        help="release this bot's cloud API session before local Bot API startup",
    )
    operation.add_argument(
        "--logout-local",
        action="store_true",
        help="release this bot's temporary local Bot API session before server shutdown",
    )
    args = parser.parse_args(argv)

    destination = os.environ.get("TELEGRAM_DESTINATION", "personal").strip()
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()

    try:
        if args.logout_cloud or args.logout_local:
            if not token:
                log_event(
                    "WARNING",
                    "telegram_local_api_migration_skipped",
                    reason="TELEGRAM_BOT_TOKEN repository secret is missing",
                )
                return 0
            if args.logout_cloud:
                log_out_cloud_bot_api(token)
                event = "telegram_cloud_api_migration_complete"
            else:
                base_url = os.environ.get(
                    "TELEGRAM_API_BASE_URL", "http://127.0.0.1:8081"
                ).strip()
                log_out_local_bot_api(token, base_url)
                event = "telegram_local_api_session_released"
            log_event("INFO", event)
            return 0

        path = args.zip
        if not token:
            log_event(
                "WARNING",
                "telegram_zip_upload_skipped",
                reason="TELEGRAM_BOT_TOKEN repository secret is missing",
            )
            return 0
        if path.is_symlink() or not path.is_file() or path.suffix.lower() != ".zip":
            raise TelegramDeliveryError(
                "The selected recovery ZIP is missing or unsafe."
            )

        actual_size = path.stat().st_size
        try:
            expected_size = int(os.environ.get("ZIP_SIZE_BYTES", ""))
        except ValueError as exc:
            raise TelegramDeliveryError(
                "ZIP_SIZE_BYTES is missing or invalid."
            ) from exc
        if expected_size != actual_size:
            raise TelegramDeliveryError(
                "Downloaded ZIP size does not match build metadata."
            )

        actual_md5 = md5_file(path)
        expected_md5 = os.environ.get("ZIP_MD5", "").strip().lower()
        if not MD5_HEX.fullmatch(expected_md5) or actual_md5 != expected_md5:
            raise TelegramDeliveryError(
                "Downloaded ZIP MD5 does not match build metadata."
            )

        context = dict(os.environ)
        caption = build_caption(context, actual_size, actual_md5)
        try:
            chat_id = select_chat_id(
                destination,
                os.environ.get("TELEGRAM_PERSONAL_CHAT_ID", ""),
                os.environ.get("TELEGRAM_CHANNEL_ID", ""),
            )
        except TelegramDeliveryError as exc:
            log_event("WARNING", "telegram_zip_upload_skipped", reason=str(exc))
            return 0

        local_api = (
            os.environ.get("TELEGRAM_LOCAL_API", "false").strip().lower() == "true"
        )
        base_url = os.environ.get(
            "TELEGRAM_API_BASE_URL", "https://api.telegram.org"
        ).strip()
        response = send_document(token, chat_id, caption, path, base_url, local_api)
    except (OSError, TelegramDeliveryError) as exc:
        log_event("ERROR", "telegram_zip_upload_failed", error=str(exc))
        return 1
    except KeyboardInterrupt:
        log_event("WARNING", "telegram_zip_upload_interrupted")
        return 130
    except Exception as exc:  # noqa: BLE001 - Avoid logging request URLs or credential-bearing details.
        log_event(
            "ERROR",
            "telegram_zip_upload_failed",
            error_type=type(exc).__name__,
        )
        return 1

    result = response.get("result", {})
    message_id = result.get("message_id") if isinstance(result, dict) else None
    log_event(
        "INFO",
        "telegram_zip_uploaded",
        destination=destination,
        message_id=message_id,
        bytes=actual_size,
        local_api=local_api,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
