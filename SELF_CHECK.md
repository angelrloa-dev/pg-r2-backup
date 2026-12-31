# Offline image self-check

Build the image locally with BuildKit. The final stage runs the check without networking, as UID 10001. For a standalone check run:

```sh
docker build -t pg-r2-backup:check .
docker run --rm --network none --read-only --tmpfs /tmp:rw,nosuid,nodev,size=64m \
  --entrypoint /app/self_check.py pg-r2-backup:check
```

Use the executable path directly. Its GNU env launcher clears inherited variables before starting isolated Python. Do not invoke via python, pass secrets, attach volumes, or use a database URL. In a dedicated credential-free trial set the start command to /app/self_check.py, with no schedule or automatic restart. The check exits after printing SELF_CHECK_PASS and a build fingerprint, or exits nonzero. It never starts the writer. A successful check does not authorize enabling it. The normal image command remains unchanged.

The check validates pinned Python distribution versions and both PostgreSQL clients, rechecks the build-time hashes, exercises gzip and encrypted 7z, and rejects bad CRCs, invalid custom/TAR payloads and a same-size altered memory copy. Only synthetic temporary files are used. The separate CI integration step uses a disposable PostgreSQL server to restore real synthetic custom and TAR dumps and test truncation.

The manifest detects drift relative to the image build. It is not a signed attestation or an OCI digest. The base image is pinned by digest, the PostgreSQL client by package version, and Python runtime dependencies by version. OS dependencies and package repositories can change. For updates review the pins together, rebuild, and qualify that build again. Do not silently relax an unavailable pin. No registry push, artifact upload or production validation is part of this workflow.
