"""Read-only retention inventory. Never deletes or alters remote objects."""

import re


def _identity(head):
    metadata = head.get("Metadata", {})
    return (
        head.get("ETag"), head.get("ContentLength"), head.get("LastModified"),
        metadata.get("managed-by"), metadata.get("sha256"),
    )


def audit_remote_retention(
    client, bucket, prefix, limit, current_key, current_digest,
    is_valid_backup, archive_settings, validate_remote_backup, password, log,
):
    """Report excess verified archives, not authorization to delete them.

    R2 does not document conditional DeleteObject. A HEAD followed by an
    unconditional DELETE is not atomic. Inventory is deliberately read-only.
    """
    if limit < 1:
        raise ValueError("Retention limit must be at least 1.")
    seen = set()
    verified = []
    paginator = client.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            key = obj["Key"]
            if not is_valid_backup(key):
                continue
            if key in seen:
                raise RuntimeError("Duplicate backup keys in retention inventory.")
            seen.add(key)
            try:
                head = client.head_object(Bucket=bucket, Key=key)
                metadata = head.get("Metadata", {})
                expected = metadata.get("sha256", "")
                if metadata.get("managed-by") != "postgres-backup-app":
                    continue
                if not re.fullmatch(r"[0-9a-f]{64}", expected):
                    continue
                if not head.get("ETag") or head.get("LastModified") is None:
                    continue
                fmt, encrypted = archive_settings(key)
                if fmt not in ("dump", "tar"):
                    # Plain SQL container checks cannot establish SQL validity.
                    continue
                actual = validate_remote_backup(
                    client, bucket, key, fmt, encrypted,
                    password if encrypted else None,
                )
                if actual != expected or (key == current_key and actual != current_digest):
                    raise ValueError("Downloaded digest mismatch.")
                if _identity(head) != _identity(client.head_object(Bucket=bucket, Key=key)):
                    raise ValueError("Object changed during validation.")
                verified.append((head["LastModified"], key))
            except Exception:
                log(f"[WARNING] Retention inventory skipped unverified archive: {key}")

    verified.sort(reverse=True)
    kept = [key for _, key in verified[:limit]]
    if current_key not in kept:
        log("[WARNING] New backup is not in the verified keep set; no excess archives reported.")
        return []
    excess = [key for _, key in verified[limit:]]
    log(f"[INFO] Inventory: {len(verified)} verified archives, {len(excess)} over target; no remote deletions.")
    return excess
