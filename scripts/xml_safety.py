"""Bound and harden XML parsing for manifests received from build inputs."""

from __future__ import annotations

import errno
import os
import re
import stat

# External input is bounded and declarations are rejected before parsing.
import xml.etree.ElementTree as ET  # nosec B405
from pathlib import Path

MAX_XML_BYTES = 8 * 1024 * 1024
_FORBIDDEN_DECLARATION = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)


class SafeXmlError(ValueError):
    """The XML input exceeds limits, uses a forbidden declaration, or is invalid."""


def parse_xml_bytes(data: bytes, source_name: str = "<memory>") -> ET.Element:
    """Parse bounded XML after rejecting DTDs and entity declarations."""
    if len(data) > MAX_XML_BYTES:
        raise SafeXmlError(f"{source_name} exceeds the {MAX_XML_BYTES}-byte XML limit.")
    try:
        decoded = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise SafeXmlError(f"{source_name} must use UTF-8 encoding.") from exc
    if _FORBIDDEN_DECLARATION.search(decoded):
        raise SafeXmlError(
            f"{source_name} contains a forbidden DTD or entity declaration."
        )
    try:
        # DTD/entity declarations were rejected above and the input is size-bounded.
        return ET.fromstring(data)  # nosec B314
    except LookupError as exc:
        raise SafeXmlError(
            f"{source_name} declares an unsupported XML encoding."
        ) from exc
    except ET.ParseError as exc:
        raise SafeXmlError(f"{source_name} is not well-formed XML.") from exc


def parse_xml_file(path: Path) -> ET.Element:
    """Read and safely parse a regular XML file without following file symlinks."""
    descriptor: int | None = None
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(path, flags)
        with os.fdopen(descriptor, "rb") as stream:
            descriptor = None
            file_status = os.fstat(stream.fileno())
            if not stat.S_ISREG(file_status.st_mode):
                raise SafeXmlError(f"{path.name} is not a regular XML file.")
            if file_status.st_size > MAX_XML_BYTES:
                raise SafeXmlError(
                    f"{path.name} exceeds the {MAX_XML_BYTES}-byte XML limit."
                )
            data = stream.read(MAX_XML_BYTES + 1)
    except SafeXmlError:
        raise
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise SafeXmlError(f"{path.name} is not a regular XML file.") from exc
        raise SafeXmlError(
            f"Could not read {path.name}: {type(exc).__name__}."
        ) from exc
    finally:
        if descriptor is not None:
            os.close(descriptor)

    return parse_xml_bytes(data, path.name)
