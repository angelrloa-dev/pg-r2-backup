"""Integrity checks for local PostgreSQL backup archives and uploaded objects."""

from __future__ import annotations

import gzip
import hashlib
import os
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

import py7zr


CHUNK_SIZE = 1024 * 1024


def sha256_of(path: str | Path) -> str:
    """Return the SHA-256 digest of a file without loading it all into memory."""
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _copy_stream(source, destination: Path) -> None:
    """Copy a binary stream to disk and reject empty decompressed content."""
    total = 0
    with destination.open("wb") as target:
        while True:
            chunk = source.read(CHUNK_SIZE)
            if not chunk:
                break
            target.write(chunk)
            total += len(chunk)
    if total == 0:
        raise ValueError("Backup payload is empty.")


def _validate_postgres_payload(payload: Path, dump_format: str) -> None:
    """Validate PostgreSQL archive structure and read every archive data block."""
    if dump_format in ("sql", "plain"):
        with payload.open("rb") as stream:
            if not stream.read(1):
                raise ValueError("SQL backup payload is empty.")
        return

    if shutil.which("pg_restore") is None:
        raise RuntimeError("pg_restore is required to validate custom and tar backups.")

    listing = subprocess.run(
        ["pg_restore", "--list", str(payload)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        check=False,
        timeout=3600,
    )
    if listing.returncode != 0:
        raise ValueError("PostgreSQL archive listing validation failed.")

    # pg_restore can return success on EOF inside a TAR member. Check the
    # declared sizes and end markers independently, without extracting paths.
    if dump_format == "tar":
        try:
            with tarfile.open(payload, mode="r:") as archive:
                for member in archive:
                    if not member.isfile():
                        raise ValueError("PostgreSQL archive data validation failed.")
                end = archive.offset
            with payload.open("rb") as stream:
                stream.seek(end)
                if stream.read(1024) != bytes(1024):
                    raise ValueError("PostgreSQL archive data validation failed.")
        except (tarfile.TarError, EOFError) as exc:
            raise ValueError("PostgreSQL archive data validation failed.") from exc

    # Writing the restored SQL to the null device forces pg_restore to consume
    # and decompress the archive's table data without connecting to a database.
    restored = subprocess.run(
        ["pg_restore", "--exit-on-error", "--file", os.devnull, str(payload)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        check=False,
        timeout=3600,
    )
    if restored.returncode != 0:
        raise ValueError("PostgreSQL archive data validation failed.")


def validate_backup_archive(
    archive_path: str | Path,
    dump_format: str,
    encrypted: bool = False,
    password: str | None = None,
) -> None:
    """Validate encryption/compression checksums and the underlying dump payload."""
    archive_path = Path(archive_path)
    if not archive_path.is_file() or archive_path.stat().st_size == 0:
        raise ValueError("Backup archive is missing or empty.")

    with tempfile.TemporaryDirectory(prefix="pg-r2-validate-") as work:
        workdir = Path(work)

        if encrypted:
            extracted = workdir / "encrypted"
            extracted.mkdir()
            with py7zr.SevenZipFile(archive_path, mode="r", password=password) as archive:
                archive.extractall(path=extracted)
            payloads = [item for item in extracted.rglob("*") if item.is_file()]
            if len(payloads) != 1:
                raise ValueError("Encrypted backup must contain exactly one payload.")
            payload = payloads[0]
        else:
            payload = workdir / f"backup.{dump_format}"
            # Reading the stream to EOF makes gzip validate its trailer/CRC.
            with gzip.open(archive_path, "rb") as source:
                _copy_stream(source, payload)

        _validate_postgres_payload(payload, dump_format)


def verify_remote_object(client, bucket: str, key: str, local_path: str | Path) -> str:
    """Download the actual S3 object and compare its bytes with the local archive."""
    local_path = Path(local_path)
    local_size = local_path.stat().st_size
    local_digest = sha256_of(local_path)

    with tempfile.TemporaryDirectory(prefix="pg-r2-remote-") as work:
        remote_path = Path(work) / "remote-backup"
        client.download_file(bucket, key, str(remote_path))
        remote_size = remote_path.stat().st_size
        remote_digest = sha256_of(remote_path)

    if remote_size != local_size:
        raise ValueError("Downloaded R2 object size does not match the local archive.")
    if remote_digest != local_digest:
        raise ValueError("Downloaded R2 object SHA-256 does not match the local archive.")

    return remote_digest



def validate_remote_backup(
    client,
    bucket: str,
    key: str,
    dump_format: str,
    encrypted: bool = False,
    password: str | None = None,
) -> str:
    """Download and validate a stored backup for read-only inventory."""
    with tempfile.TemporaryDirectory(prefix="pg-r2-retention-") as work:
        downloaded = Path(work) / "remote-backup"
        client.download_file(bucket, key, str(downloaded))
        validate_backup_archive(downloaded, dump_format, encrypted=encrypted, password=password)
        return sha256_of(downloaded)
