#!/usr/bin/env -S -i PATH=/usr/local/bin:/usr/lib/postgresql/18/bin:/usr/bin:/bin /usr/local/bin/python -I -B
"""Offline container check. Enter only via the environment-clearing launcher."""
import gzip
import hashlib
from importlib.metadata import version
from pathlib import Path
import subprocess
import sys
import tempfile


def block_network(event, args):
    if event.startswith("socket."):
        raise RuntimeError("Network operation in offline check")


sys.addaudithook(block_network)
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def check_build():
    require(sys.version_info[:2] == (3, 14), "Python version mismatch")
    manifest = ROOT / "build.sha256"
    for line in manifest.read_text().splitlines():
        digest, name = line.split("  ", 1)
        require(hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == digest,
                "Build file mismatch")
    pins = (ROOT / "requirements.lock").read_text().splitlines()
    require(set((ROOT / "requirements.txt").read_text().splitlines()) <= set(pins),
            "Direct dependency missing from lock")
    for pin in pins:
        package, expected = pin.split("==")
        require(version(package) == expected, "Version mismatch for " + package)
    for name in ("pg_dump", "pg_restore"):
        output = subprocess.check_output(
            ["/usr/lib/postgresql/18/bin/" + name, "--version"],
            text=True, timeout=10,
        )
        require(output.split()[:3] == [name, "(PostgreSQL)", "18.7"],
                "Client version mismatch")
    return hashlib.sha256(manifest.read_bytes()).hexdigest()


def reject(operation, errors):
    try:
        operation()
    except errors:
        return
    raise RuntimeError("Invalid fixture accepted")


class MemoryCopy:
    def __init__(self, data):
        self.data = data

    def download_file(self, bucket, key, destination):
        Path(destination).write_bytes(self.data)


def check_archives(work):
    import py7zr
    from backup_validation import validate_backup_archive, verify_remote_object

    data = b"SELECT 42;\n"
    archive = work / "sample.sql.gz"
    good = gzip.compress(data, mtime=0)
    archive.write_bytes(good)
    validate_backup_archive(archive, "sql")
    require(gzip.decompress(good) == data, "Gzip round trip failed")
    verify_remote_object(MemoryCopy(good), "fixture", "sample", archive)
    damaged = good[:-8] + bytes([good[-8] ^ 1]) + good[-7:]
    reject(lambda: verify_remote_object(MemoryCopy(damaged), "fixture", "sample", archive),
           ValueError)
    archive.write_bytes(damaged)
    reject(lambda: validate_backup_archive(archive, "sql"), gzip.BadGzipFile)
    for fmt in ("dump", "tar"):
        archive.write_bytes(gzip.compress(b"invalid archive"))
        reject(lambda: validate_backup_archive(archive, fmt), ValueError)

    encrypted = work / "sample.sql.7z"
    test_key = "synthetic-fixture-only"
    with py7zr.SevenZipFile(encrypted, "w", password=test_key) as writer:
        writer.writestr(data, "sample.sql")
    validate_backup_archive(encrypted, "sql", encrypted=True, password=test_key)
    with py7zr.SevenZipFile(encrypted, "r", password=test_key) as reader:
        require(reader.needs_password(), "Unencrypted fixture")
        reader.extractall(path=work / "unpacked")
    require((work / "unpacked/sample.sql").read_bytes() == data, "7z round trip failed")


if __name__ == "__main__":
    fingerprint = check_build()
    with tempfile.TemporaryDirectory(prefix="offline-") as directory:
        check_archives(Path(directory))
    require(not {"main", "config", "boto3", "dotenv"}.intersection(sys.modules),
            "Writer dependencies loaded")
    print("SELF_CHECK_PASS python=3.14 postgres=18.7 manifest=" + fingerprint)
