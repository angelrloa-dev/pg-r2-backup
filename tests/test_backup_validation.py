"""Unit tests for backup archive and remote-byte validation."""

import gzip
import tempfile
import unittest
from pathlib import Path

from backup_validation import validate_backup_archive, verify_remote_object


class FakeS3Client:
    def __init__(self, payload: bytes):
        self.payload = payload

    def download_file(self, bucket: str, key: str, destination: str) -> None:
        Path(destination).write_bytes(self.payload)


class BackupValidationTests(unittest.TestCase):
    def test_valid_gzip_sql_archive_passes(self):
        with tempfile.TemporaryDirectory() as work:
            archive = Path(work) / "backup.sql.gz"
            with gzip.open(archive, "wb") as stream:
                stream.write(b"CREATE TABLE sample (id integer);\n")
            validate_backup_archive(archive, "sql")

    def test_corrupt_gzip_trailer_is_rejected(self):
        with tempfile.TemporaryDirectory() as work:
            archive = Path(work) / "backup.sql.gz"
            with gzip.open(archive, "wb") as stream:
                stream.write(b"SELECT 1;\n")
            data = bytearray(archive.read_bytes())
            data[-1] ^= 0xFF
            archive.write_bytes(data)
            with self.assertRaises((OSError, EOFError)):
                validate_backup_archive(archive, "sql")

    def test_remote_object_is_compared_by_downloaded_bytes(self):
        with tempfile.TemporaryDirectory() as work:
            local = Path(work) / "backup.sql.gz"
            with gzip.open(local, "wb") as stream:
                stream.write(b"SELECT 1;\n")
            client = FakeS3Client(local.read_bytes())
            self.assertEqual(
                verify_remote_object(client, "bucket", "key", local),
                __import__("hashlib").sha256(local.read_bytes()).hexdigest(),
            )

    def test_remote_object_with_same_length_but_different_bytes_is_rejected(self):
        with tempfile.TemporaryDirectory() as work:
            local = Path(work) / "backup.sql.gz"
            local.write_bytes(b"abcdefgh")
            client = FakeS3Client(b"abcdEfgh")
            with self.assertRaises(ValueError):
                verify_remote_object(client, "bucket", "key", local)


if __name__ == "__main__":
    unittest.main()
