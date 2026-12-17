"""Regression tests for bounded, DTD-free XML parsing."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.verify_release_bundle import BundleValidationError, require_manifest
from scripts.xml_safety import SafeXmlError, parse_xml_bytes, parse_xml_file


class SafeXmlParsingTests(unittest.TestCase):
    def test_parses_a_small_manifest(self) -> None:
        root = parse_xml_bytes(
            b'<?xml version="1.0"?><manifest><project name="device" /></manifest>',
            "fixture.xml",
        )

        self.assertEqual(root.tag, "manifest")
        project = root.find("project")
        self.assertIsNotNone(project)
        assert project is not None
        self.assertEqual(project.get("name"), "device")

    def test_rejects_dtd_and_external_entity_declarations(self) -> None:
        data = (
            b'<!DOCTYPE manifest [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
            b"<manifest>&xxe;</manifest>"
        )

        with self.assertRaisesRegex(SafeXmlError, "forbidden DTD or entity"):
            parse_xml_bytes(data, "untrusted.xml")

    def test_rejects_entity_declarations_without_a_doctype(self) -> None:
        with self.assertRaisesRegex(SafeXmlError, "forbidden DTD or entity"):
            parse_xml_bytes(b"<!ENTITY x 'value'><manifest />", "untrusted.xml")

    def test_rejects_non_utf8_xml_before_parsing(self) -> None:
        data = "<!DOCTYPE manifest><manifest />".encode("utf-16")

        with self.assertRaisesRegex(SafeXmlError, "must use UTF-8 encoding"):
            parse_xml_bytes(data, "utf16.xml")

    def test_rejects_malformed_xml(self) -> None:
        with self.assertRaisesRegex(SafeXmlError, "not well-formed XML"):
            parse_xml_bytes(b"<manifest>", "broken.xml")

    def test_rejects_unsupported_xml_declaration_encoding(self) -> None:
        payload = b'<?xml version="1.0" encoding="bad-encoding"?><manifest />'

        with self.assertRaisesRegex(SafeXmlError, "unsupported XML encoding"):
            parse_xml_bytes(payload, "unsupported-encoding.xml")

    def test_rejects_oversized_xml_before_parsing(self) -> None:
        with (
            patch("scripts.xml_safety.MAX_XML_BYTES", 8),
            self.assertRaisesRegex(SafeXmlError, "8-byte XML limit"),
        ):
            parse_xml_bytes(b"<manifest />", "large.xml")

    def test_file_parser_rejects_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            target = root / "target.xml"
            target.write_text("<manifest />", encoding="utf-8")
            link = root / "link.xml"
            link.symlink_to(target)

            with self.assertRaisesRegex(SafeXmlError, "not a regular XML file"):
                parse_xml_file(link)

    def test_release_manifest_validation_uses_the_safe_parser(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "source-manifest.xml"
            path.write_text(
                '<!DOCTYPE manifest [<!ENTITY x "value">]><manifest>&x;</manifest>',
                encoding="utf-8",
            )

            with self.assertRaisesRegex(BundleValidationError, "Invalid XML"):
                require_manifest(path)


if __name__ == "__main__":
    unittest.main()
