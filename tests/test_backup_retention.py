"""Regression tests: remote retention inventory must never delete objects."""

import unittest
from unittest.mock import Mock

from backup_retention import audit_remote_retention

DIGEST = "a" * 64


class RetentionInventoryTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.client.delete_object.side_effect = AssertionError("Remote deletion is forbidden")
        self.client.delete_objects.side_effect = AssertionError("Remote deletion is forbidden")
        self.heads = {
            "new.dump.gz": self.head(3),
            "middle.dump.gz": self.head(2),
            "old.dump.gz": self.head(1),
        }
        self.client.head_object.side_effect = lambda **kw: self.heads[kw["Key"]]
        self.validator = Mock(return_value=DIGEST)
        self.log = Mock()

    @staticmethod
    def head(modified, **metadata):
        return {
            "ETag": f'"etag-{modified}"',
            "ContentLength": 100,
            "LastModified": modified,
            "Metadata": {"managed-by": "postgres-backup-app", "sha256": DIGEST} | metadata,
        }

    def audit(self, limit=2, current_digest=DIGEST, keys=None):
        if keys is None:
            keys = list(self.heads)
        self.client.get_paginator.return_value.paginate.return_value = [
            {"Contents": [{"Key": key} for key in keys]}
        ]
        try:
            return audit_remote_retention(
                self.client, "bucket", "prefix", limit, "new.dump.gz",
                current_digest, lambda key: True,
                lambda key: (key.split(".")[1], key.endswith(".7z")),
                self.validator, "test-password", self.log,
            )
        finally:
            self.client.delete_object.assert_not_called()
            self.client.delete_objects.assert_not_called()

    def test_excess_archives_are_only_reported(self):
        self.assertEqual(self.audit(), ["old.dump.gz"])
        self.assertEqual(self.validator.call_count, 3)

    def test_plain_sql_legacy_and_unmanaged_objects_are_excluded(self):
        self.heads.update({
            "legacy.dump.gz": self.head(0, sha256=""),
            "foreign.dump.gz": self.head(0, **{"managed-by": "other"}),
            "plain.sql.gz": self.head(0.5),
        })
        self.assertEqual(self.audit(), ["old.dump.gz"])
        self.assertEqual(self.validator.call_count, 3)

    def test_invalid_historical_archive_is_not_counted(self):
        self.heads["old.dump.7z"] = self.head(0)
        def validate(client, bucket, key, fmt, encrypted, password):
            if key.endswith(".7z"):
                self.assertEqual(password, "test-password")
                raise ValueError("Wrong password")
            return DIGEST
        self.validator.side_effect = validate
        self.assertEqual(self.audit(), ["old.dump.gz"])

    def test_changed_object_is_excluded(self):
        def get_head(**kw):
            key = kw["Key"]
            if key == "old.dump.gz" and self.validator.call_count >= 3:
                return self.head(4)
            return self.heads[key]
        self.client.head_object.side_effect = get_head
        self.assertEqual(self.audit(), [])

    def test_current_digest_mismatch_aborts_candidate_reporting(self):
        self.assertEqual(self.audit(limit=1, current_digest="b" * 64), [])

    def test_current_archive_not_in_keep_set_aborts_candidate_reporting(self):
        self.heads["middle.dump.gz"] = self.head(4)
        self.assertEqual(self.audit(limit=1), [])

    def test_duplicate_keys_abort_inventory(self):
        with self.assertRaises(RuntimeError):
            self.audit(keys=["new.dump.gz", "new.dump.gz"])

    def test_historical_digest_mismatch_is_excluded(self):
        self.heads["old.dump.gz"] = self.head(1, sha256="b" * 64)
        self.assertEqual(self.audit(), [])


if __name__ == "__main__":
    unittest.main()
