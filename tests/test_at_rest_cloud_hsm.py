# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the cloud HSM / cloud KMS at-rest key backend

from __future__ import annotations

import base64
import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, cast

import pytest

from synapse_channel.core.at_rest_cloud_hsm import (
    CLOUD_HSM_BACKEND,
    DEFAULT_AWS_KMS_ENCRYPTION_CONTEXT,
    MAX_ENCRYPTION_CONTEXT_ENTRIES,
    PROVIDER_AWS_KMS,
    PROVIDER_LOCAL_AES_KW,
    AwsKmsCloudHsmProvider,
    AwsKmsReplica,
    LocalAesKwCloudHsmProvider,
    cipher_from_wrapped_key_file_cloud_hsm,
    describe_cloud_hsm_document,
    generate_wrapped_key_file_cloud_hsm,
    require_boto3,
    validate_encryption_context,
)
from synapse_channel.core.at_rest_format import KEY_BYTES, WRAPPED_KEY_SCHEMA
from synapse_channel.core.at_rest_keys import generate_key_file, generate_wrapped_key_file


@contextmanager
def _kms_endpoint(mode: str, requests: list[str]) -> Iterator[str]:
    """Serve the KMS wire boundary locally; this does not qualify AWS hardware."""
    plaintext: list[str] = []
    contexts: list[dict[str, str] | None] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: object) -> None:
            pass

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
            target = self.headers.get("X-Amz-Target", "")
            requests.append(target)
            assert body["KeyId"] == "alias/loopback-test"
            reply: dict[str, str] = {}
            status = 200
            if target.endswith(".Encrypt"):
                assert body.get("EncryptionContext") == dict(DEFAULT_AWS_KMS_ENCRYPTION_CONTEXT)
                contexts[:] = [body.get("EncryptionContext")]
                plaintext[:] = [body["Plaintext"]]
                if mode != "missing-ciphertext":
                    reply = {"CiphertextBlob": base64.b64encode(b"wrapped-test-key").decode()}
            elif mode == "denied":
                status = 400
                reply = {"__type": "AccessDeniedException", "message": "loopback refusal"}
            elif body.get("EncryptionContext") != contexts[0]:
                status = 400
                reply = {"__type": "InvalidCiphertextException", "message": "context mismatch"}
            elif mode == "short-plaintext":
                reply = {"Plaintext": base64.b64encode(b"short").decode()}
            elif mode != "missing-plaintext":
                reply = {"Plaintext": plaintext[0]}
            encoded = json.dumps(reply).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/x-amz-json-1.1")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

    server = HTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever)
    worker.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=5)
        assert not worker.is_alive()


def _aws_environment(monkeypatch: pytest.MonkeyPatch, root: Path, endpoint: str) -> None:
    """Keep actual SDK credential and endpoint resolution inside this fixture."""
    import boto3

    monkeypatch.setattr(boto3, "DEFAULT_SESSION", None)
    for key, value in {
        "AWS_ACCESS_KEY_ID": "fixture",
        "AWS_SECRET_ACCESS_KEY": "fixture",
        "AWS_DEFAULT_REGION": "eu-west-1",
        "AWS_ENDPOINT_URL_KMS": endpoint,
        "AWS_ENDPOINT_URL": endpoint,
        "AWS_IGNORE_CONFIGURED_ENDPOINT_URLS": "false",
        "AWS_EC2_METADATA_DISABLED": "true",
        "AWS_MAX_ATTEMPTS": "1",
        "AWS_CONFIG_FILE": str(root / "unused-config"),
        "AWS_SHARED_CREDENTIALS_FILE": str(root / "unused-credentials"),
    }.items():
        monkeypatch.setenv(key, value)
    for key in ("AWS_PROFILE", "AWS_DEFAULT_PROFILE", "AWS_SESSION_TOKEN"):
        monkeypatch.delenv(key, raising=False)


@pytest.mark.parametrize("region", [None, "eu-west-1"])
def test_real_kms_sdk_envelope_round_trip_uses_only_the_loopback_endpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, region: str | None
) -> None:
    requests: list[str] = []
    with _kms_endpoint("normal", requests) as endpoint:
        _aws_environment(monkeypatch, tmp_path, endpoint)
        provider = AwsKmsCloudHsmProvider("alias/loopback-test", region_name=region)
        path = generate_wrapped_key_file_cloud_hsm(tmp_path / "sdk.key", provider=provider)
        cipher = cipher_from_wrapped_key_file_cloud_hsm(path)
        encrypted = cipher.encrypt(b"SDK envelope boundary")
        assert cipher.decrypt(encrypted) == b"SDK envelope boundary"
        assert requests == ["TrentService.Encrypt", "TrentService.Decrypt"]
        document = json.loads(path.read_text(encoding="utf-8"))
        assert document["params"] == provider.params()
        assert "Plaintext" not in path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("mode", "reason"),
    [
        ("missing-ciphertext", "returned no CiphertextBlob"),
        ("missing-plaintext", "returned no Plaintext"),
        ("short-plaintext", "returned 5 bytes, expected 32"),
        ("denied", "AWS KMS Decrypt failed"),
    ],
)
def test_real_kms_sdk_refuses_incomplete_or_denied_service_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str, reason: str
) -> None:
    requests: list[str] = []
    with _kms_endpoint(mode, requests) as endpoint:
        _aws_environment(monkeypatch, tmp_path, endpoint)
        provider = AwsKmsCloudHsmProvider("alias/loopback-test")
        with pytest.raises(ValueError, match=reason):
            wrapped = provider.wrap(b"k" * KEY_BYTES)
            provider.unwrap(wrapped)
        expected = ["TrentService.Encrypt"]
        if mode != "missing-ciphertext":
            expected.append("TrentService.Decrypt")
        assert requests == expected


def test_local_aes_kw_round_trip(tmp_path: Path) -> None:
    master = generate_key_file(tmp_path / "master.key")
    provider = LocalAesKwCloudHsmProvider.from_key_file(master)
    assert provider.provider_id == PROVIDER_LOCAL_AES_KW
    assert provider.key_id == str(master.resolve())
    key_path = tmp_path / "cloud.wrapped.key"
    from synapse_channel.core.secure_path import assert_owner_only_file_path

    generate_wrapped_key_file_cloud_hsm(key_path, provider=provider)
    assert_owner_only_file_path(key_path, purpose="cloud-HSM wrapped key")
    document = json.loads(key_path.read_text(encoding="utf-8"))
    assert document["schema"] == WRAPPED_KEY_SCHEMA
    assert document["backend"] == CLOUD_HSM_BACKEND
    assert document["params"]["provider"] == PROVIDER_LOCAL_AES_KW
    assert document["params"]["key_id"] == str(master.resolve())

    cipher = cipher_from_wrapped_key_file_cloud_hsm(key_path)
    blob = cipher.encrypt(b"cloud-hsm secret")
    reopened = cipher_from_wrapped_key_file_cloud_hsm(key_path, master_key_file=master)
    assert reopened.decrypt(blob) == b"cloud-hsm secret"


def test_local_aes_kw_wrong_master_fails(tmp_path: Path) -> None:
    master_a = generate_key_file(tmp_path / "a.key")
    master_b = generate_key_file(tmp_path / "b.key")
    key_path = tmp_path / "cloud.wrapped.key"
    generate_wrapped_key_file_cloud_hsm(
        key_path, provider=LocalAesKwCloudHsmProvider.from_key_file(master_a)
    )
    with pytest.raises(ValueError, match="cannot unwrap|wrong key-encryption"):
        cipher_from_wrapped_key_file_cloud_hsm(key_path, master_key_file=master_b)


def test_refuses_to_overwrite(tmp_path: Path) -> None:
    master = generate_key_file(tmp_path / "master.key")
    key_path = tmp_path / "cloud.wrapped.key"
    key_path.write_text("existing", encoding="utf-8")
    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        generate_wrapped_key_file_cloud_hsm(
            key_path, provider=LocalAesKwCloudHsmProvider.from_key_file(master)
        )


def test_rejects_passphrase_backend_file(tmp_path: Path) -> None:
    passphrase_path = tmp_path / "pass.wrapped.key"
    generate_wrapped_key_file(passphrase_path, "operator-passphrase")
    with pytest.raises(ValueError, match="not cloud-HSM"):
        cipher_from_wrapped_key_file_cloud_hsm(passphrase_path)


@pytest.mark.skipif(
    __import__("os").name != "posix",
    reason="POSIX mode bits are not the owner-only floor on Windows",
)
def test_master_key_must_be_owner_only_full_length(tmp_path: Path) -> None:
    bad = tmp_path / "bad.key"
    bad.write_bytes(b"\x00" * KEY_BYTES)
    bad.chmod(0o644)
    with pytest.raises(ValueError, match="owner-only"):
        LocalAesKwCloudHsmProvider.from_key_file(bad)


def test_empty_key_id_rejected() -> None:
    with pytest.raises(ValueError, match="key_id must not be empty"):
        LocalAesKwCloudHsmProvider(b"\x01" * KEY_BYTES, key_id="")


def test_local_master_rejects_wrong_key_length() -> None:
    with pytest.raises(ValueError, match="must be 32 bytes"):
        LocalAesKwCloudHsmProvider(b"short", key_id="local")


@pytest.mark.parametrize(
    ("params", "reason"),
    [
        ({"provider": "local-aes-kw"}, "missing provider/key_id"),
        ({"provider": False, "key_id": "local"}, "missing provider/key_id"),
        ({"provider": "local-aes-kw", "key_id": ""}, "missing provider/key_id"),
        ({"provider": "unsupported", "key_id": "local"}, "unsupported cloud-HSM provider"),
    ],
)
def test_malformed_provider_metadata_refuses_before_unwrap(
    tmp_path: Path, params: dict[str, object], reason: str
) -> None:
    master = generate_key_file(tmp_path / "master.key")
    wrapped = generate_wrapped_key_file_cloud_hsm(
        tmp_path / "wrapped.key", provider=LocalAesKwCloudHsmProvider.from_key_file(master)
    )
    document = json.loads(wrapped.read_text(encoding="utf-8"))
    document["params"] = params
    damaged = json.dumps(document)
    wrapped.write_text(damaged, encoding="utf-8")
    with pytest.raises(ValueError, match=reason):
        cipher_from_wrapped_key_file_cloud_hsm(wrapped)
    assert wrapped.read_text(encoding="utf-8") == damaged


def test_cloud_description_refuses_other_backend_without_mutation(tmp_path: Path) -> None:
    wrapped = generate_wrapped_key_file(tmp_path / "wrapped.key", "operator-passphrase")
    original = wrapped.read_bytes()
    with pytest.raises(ValueError, match="not cloud-HSM"):
        describe_cloud_hsm_document(wrapped)
    assert wrapped.read_bytes() == original


def test_aws_provider_rejects_non_data_key_before_any_client_request() -> None:
    provider = AwsKmsCloudHsmProvider("alias/synapse-test")
    assert provider.key_id == "alias/synapse-test"
    with pytest.raises(ValueError, match="data key must be 32 bytes"):
        provider.wrap(b"short")


def test_aws_kms_provider_params_and_fail_closed_on_unknown_blob(tmp_path: Path) -> None:
    class _FakeKms:
        def __init__(self) -> None:
            self._store: dict[bytes, tuple[bytes, dict[str, str] | None]] = {}

        def encrypt(
            self,
            *,
            KeyId: str,
            Plaintext: bytes,
            EncryptionContext: dict[str, str] | None = None,
        ) -> dict[str, Any]:
            assert KeyId == "alias/synapse-test"
            assert len(Plaintext) == KEY_BYTES
            assert EncryptionContext == dict(DEFAULT_AWS_KMS_ENCRYPTION_CONTEXT)
            blob = b"FAKEKMS" + Plaintext
            self._store[blob] = (Plaintext, dict(EncryptionContext))
            return {"CiphertextBlob": blob}

        def decrypt(
            self,
            *,
            CiphertextBlob: bytes,
            KeyId: str,
            EncryptionContext: dict[str, str] | None = None,
        ) -> dict[str, Any]:
            assert KeyId == "alias/synapse-test"
            if CiphertextBlob not in self._store:
                raise KeyError("unknown ciphertext")
            pt, ctx = self._store[CiphertextBlob]
            if EncryptionContext != ctx:
                raise ValueError("InvalidCiphertextException: encryption context mismatch")
            return {"Plaintext": pt}

    provider = AwsKmsCloudHsmProvider(
        "alias/synapse-test", region_name="eu-west-1", client=_FakeKms()
    )
    assert provider.provider_id == PROVIDER_AWS_KMS
    assert dict(provider.encryption_context) == dict(DEFAULT_AWS_KMS_ENCRYPTION_CONTEXT)
    assert provider.params() == {
        "provider": PROVIDER_AWS_KMS,
        "key_id": "alias/synapse-test",
        "region": "eu-west-1",
        "encryption_context": dict(DEFAULT_AWS_KMS_ENCRYPTION_CONTEXT),
    }
    key_path = tmp_path / "aws.wrapped.key"
    generate_wrapped_key_file_cloud_hsm(key_path, provider=provider)
    # A fresh client with an empty store cannot decrypt — fail closed.
    with pytest.raises(ValueError, match="AWS KMS Decrypt failed"):
        cipher_from_wrapped_key_file_cloud_hsm(key_path, aws_client=_FakeKms())


def test_aws_kms_round_trip_same_client(tmp_path: Path) -> None:
    class _FakeKms:
        def __init__(self) -> None:
            self._store: dict[bytes, tuple[bytes, dict[str, str] | None]] = {}

        def encrypt(
            self,
            *,
            KeyId: str,
            Plaintext: bytes,
            EncryptionContext: dict[str, str] | None = None,
        ) -> dict[str, Any]:
            blob = b"FAKE" + Plaintext[::-1]
            self._store[blob] = (
                Plaintext,
                dict(EncryptionContext) if EncryptionContext is not None else None,
            )
            return {"CiphertextBlob": blob}

        def decrypt(
            self,
            *,
            CiphertextBlob: bytes,
            KeyId: str,
            EncryptionContext: dict[str, str] | None = None,
        ) -> dict[str, Any]:
            pt, ctx = self._store[CiphertextBlob]
            if EncryptionContext != ctx:
                raise ValueError("InvalidCiphertextException: encryption context mismatch")
            return {"Plaintext": pt}

    client = _FakeKms()
    provider = AwsKmsCloudHsmProvider("arn:aws:kms:eu-west-1:123:key/abc", client=client)
    key_path = tmp_path / "aws.wrapped.key"
    generate_wrapped_key_file_cloud_hsm(key_path, provider=provider)
    cipher = cipher_from_wrapped_key_file_cloud_hsm(key_path, aws_client=client)
    assert cipher.decrypt(cipher.encrypt(b"kms-bound")) == b"kms-bound"


def test_describe_cloud_hsm_document(tmp_path: Path) -> None:
    master = generate_key_file(tmp_path / "master.key")
    key_path = tmp_path / "cloud.wrapped.key"
    generate_wrapped_key_file_cloud_hsm(
        key_path, provider=LocalAesKwCloudHsmProvider.from_key_file(master)
    )
    meta = describe_cloud_hsm_document(key_path)
    assert meta["backend"] == CLOUD_HSM_BACKEND
    assert meta["provider"] == PROVIDER_LOCAL_AES_KW
    assert meta["wrapped_key_b64_len"] > 0


def test_require_boto3_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    import builtins

    real_import = builtins.__import__

    def _block(name: str, *args: object, **kwargs: object) -> object:
        if name == "boto3":
            raise ImportError("blocked for test")
        return real_import(name, *args, **kwargs)  # type: ignore[arg-type] # import args stay open

    monkeypatch.setattr(builtins, "__import__", _block)
    with pytest.raises(RuntimeError, match="boto3"):
        require_boto3()


def test_aws_kms_empty_key_id() -> None:
    with pytest.raises(ValueError, match="key_id must not be empty"):
        AwsKmsCloudHsmProvider("")


class _RegionFakeKms:
    """In-memory regional KMS enforcing KeyId and exact EncryptionContext matching."""

    def __init__(self, region: str | None, *, offline: bool = False) -> None:
        self.region = region
        self.offline = offline
        self.calls: list[tuple[str, str, dict[str, str] | None]] = []
        self._store: dict[bytes, tuple[str, bytes, dict[str, str] | None]] = {}

    def encrypt(
        self,
        *,
        KeyId: str,
        Plaintext: bytes,
        EncryptionContext: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        ctx = dict(EncryptionContext) if EncryptionContext is not None else None
        self.calls.append(("encrypt", KeyId, ctx))
        if self.offline:
            raise RuntimeError(f"region {self.region} unavailable")
        blob = f"{self.region}:{KeyId}:".encode() + Plaintext[::-1]
        self._store[blob] = (KeyId, Plaintext, ctx)
        return {"CiphertextBlob": blob}

    def decrypt(
        self,
        *,
        CiphertextBlob: bytes,
        KeyId: str,
        EncryptionContext: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        ctx = dict(EncryptionContext) if EncryptionContext is not None else None
        self.calls.append(("decrypt", KeyId, ctx))
        if self.offline:
            raise RuntimeError(f"region {self.region} outage")
        if CiphertextBlob not in self._store:
            raise ValueError("InvalidCiphertextException: unknown blob")
        stored_key, pt, stored_ctx = self._store[CiphertextBlob]
        if stored_key != KeyId or stored_ctx != ctx:
            raise ValueError("InvalidCiphertextException: key or context mismatch")
        return {"Plaintext": pt}


def test_aws_kms_encryption_context_binding_expected_check_and_legacy_compat(
    tmp_path: Path,
) -> None:
    client = _RegionFakeKms("eu-central-1")
    provider = AwsKmsCloudHsmProvider(
        "arn:aws:kms:eu-central-1:111:key/primary",
        region_name="eu-central-1",
        encryption_context={"hub_id": "hub-prod-ch", "env": "production"},
        client=client,
    )
    key_path = tmp_path / "bound.wrapped.key"
    generate_wrapped_key_file_cloud_hsm(key_path, provider=provider)

    # Expected context passes and binds both custom and default keys.
    cipher = cipher_from_wrapped_key_file_cloud_hsm(
        key_path,
        aws_client=client,
        expected_encryption_context={
            "hub_id": "hub-prod-ch",
            "synapse_channel:purpose": "at-rest-dek",
        },
    )
    assert cipher.decrypt(cipher.encrypt(b"ctx-bound")) == b"ctx-bound"

    # Expected context mismatch fails closed BEFORE calling KMS decrypt.
    calls_before = len(client.calls)
    with pytest.raises(ValueError, match="encryption_context mismatch for 'hub_id'"):
        cipher_from_wrapped_key_file_cloud_hsm(
            key_path,
            aws_client=client,
            expected_encryption_context={"hub_id": "hub-staging"},
        )
    assert len(client.calls) == calls_before

    # Tampering recorded encryption_context on disk fails KMS decrypt AAD verification.
    doc = json.loads(key_path.read_text(encoding="utf-8"))
    doc["params"]["encryption_context"]["env"] = "staging"
    tampered = tmp_path / "tampered.wrapped.key"
    tampered.write_text(json.dumps(doc), encoding="utf-8")
    tampered.chmod(0o600)
    with pytest.raises(ValueError, match="AWS KMS Decrypt failed"):
        cipher_from_wrapped_key_file_cloud_hsm(tampered, aws_client=client)

    # Legacy wrapped key file written without encryption_context still unwraps when no
    # expected_encryption_context is enforced, and refuses downgrade when enforced.
    legacy_client = _RegionFakeKms("eu-central-1")
    legacy_provider = AwsKmsCloudHsmProvider(
        "alias/legacy-cmk",
        region_name="eu-central-1",
        client=legacy_client,
        _legacy_empty_context=True,
    )
    legacy_path = tmp_path / "legacy.wrapped.key"
    generate_wrapped_key_file_cloud_hsm(legacy_path, provider=legacy_provider)
    legacy_doc = json.loads(legacy_path.read_text(encoding="utf-8"))
    assert "encryption_context" not in legacy_doc["params"]
    legacy_cipher = cipher_from_wrapped_key_file_cloud_hsm(legacy_path, aws_client=legacy_client)
    assert legacy_cipher.decrypt(legacy_cipher.encrypt(b"legacy")) == b"legacy"
    assert legacy_client.calls[-1] == ("decrypt", "alias/legacy-cmk", None)

    calls_before = len(legacy_client.calls)
    with pytest.raises(ValueError, match="refusing legacy downgrade"):
        cipher_from_wrapped_key_file_cloud_hsm(
            legacy_path,
            aws_client=legacy_client,
            expected_encryption_context={"synapse_channel:purpose": "at-rest-dek"},
        )
    assert len(legacy_client.calls) == calls_before


def test_aws_kms_multi_region_failover_and_validation_edges(tmp_path: Path) -> None:
    regions: dict[str | None, _RegionFakeKms] = {
        "eu-central-1": _RegionFakeKms("eu-central-1"),
        "eu-west-1": _RegionFakeKms("eu-west-1"),
        "us-east-1": _RegionFakeKms("us-east-1"),
    }

    def factory(region: str | None) -> _RegionFakeKms:
        return regions[region]

    provider = AwsKmsCloudHsmProvider(
        "arn:aws:kms:eu-central-1:111:key/mrk-abc",
        region_name="eu-central-1",
        encryption_context={"hub_id": "hub-dr"},
        replicas=(
            AwsKmsReplica(region_name="eu-west-1", key_id="arn:aws:kms:eu-west-1:111:key/mrk-abc"),
            AwsKmsReplica(region_name="us-east-1", key_id="arn:aws:kms:us-east-1:222:key/dr-cmk"),
        ),
        client_factory=factory,
    )
    key_path = tmp_path / "dr.wrapped.key"
    generate_wrapped_key_file_cloud_hsm(key_path, provider=provider)
    primary_cipher = cipher_from_wrapped_key_file_cloud_hsm(key_path, aws_client_factory=factory)
    secret_blob = primary_cipher.encrypt(b"survives-region-outage")

    # describe_cloud_hsm_document exposes context and replica targets, NEVER wrapped_key_b64.
    meta = describe_cloud_hsm_document(key_path)
    assert meta["encryption_context"] == {
        "hub_id": "hub-dr",
        "synapse_channel:purpose": "at-rest-dek",
    }
    assert meta["replicas"] == [
        {"region": "eu-west-1", "key_id": "arn:aws:kms:eu-west-1:111:key/mrk-abc"},
        {"region": "us-east-1", "key_id": "arn:aws:kms:us-east-1:222:key/dr-cmk"},
    ]
    assert "wrapped_key_b64" not in meta
    assert all("wrapped_key_b64" not in entry for entry in meta["replicas"])

    # Primary region outage -> fails over to eu-west-1 replica with same DEK and context.
    regions["eu-central-1"].offline = True
    failover_cipher = cipher_from_wrapped_key_file_cloud_hsm(
        key_path,
        aws_client_factory=factory,
        expected_encryption_context={"hub_id": "hub-dr"},
    )
    assert failover_cipher.decrypt(secret_blob) == b"survives-region-outage"
    assert regions["eu-west-1"].calls[-1][2] == {
        "hub_id": "hub-dr",
        "synapse_channel:purpose": "at-rest-dek",
    }

    # First two regions offline -> fails over to independent cross-account third region CMK.
    regions["eu-west-1"].offline = True
    second_failover = cipher_from_wrapped_key_file_cloud_hsm(key_path, aws_client_factory=factory)
    assert second_failover.decrypt(secret_blob) == b"survives-region-outage"

    # All regions offline -> fails closed listing primary and replicas.
    regions["us-east-1"].offline = True
    with pytest.raises(ValueError, match="failed across primary and all replicas"):
        cipher_from_wrapped_key_file_cloud_hsm(key_path, aws_client_factory=factory)

    # Legacy file with replica also fails over cleanly when primary is unavailable.
    regions["eu-west-1"].offline = False
    legacy_doc = json.loads(key_path.read_text(encoding="utf-8"))
    legacy_client_map = {
        "eu-central-1": _RegionFakeKms("eu-central-1", offline=True),
        "eu-west-1": _RegionFakeKms("eu-west-1"),
    }
    legacy_dek = b"\x55" * KEY_BYTES
    legacy_rep_blob = legacy_client_map["eu-west-1"].encrypt(
        KeyId="alias/legacy-rep", Plaintext=legacy_dek
    )["CiphertextBlob"]
    legacy_doc["params"].pop("encryption_context", None)
    legacy_doc["params"]["replicas"] = [
        {
            "region": "eu-west-1",
            "key_id": "alias/legacy-rep",
            "wrapped_key_b64": base64.b64encode(legacy_rep_blob).decode("ascii"),
        }
    ]
    legacy_rep_path = tmp_path / "legacy-replica.wrapped.key"
    legacy_rep_path.write_text(json.dumps(legacy_doc), encoding="utf-8")
    legacy_rep_path.chmod(0o600)
    legacy_rep_cipher = cipher_from_wrapped_key_file_cloud_hsm(
        legacy_rep_path,
        aws_client_factory=lambda r: legacy_client_map[str(r)],
    )
    assert legacy_rep_cipher.decrypt(legacy_rep_cipher.encrypt(b"legacy-dr")) == b"legacy-dr"

    # Validation edge cases (context caps, control chars, duplicate replicas, malformed entries).
    with pytest.raises(ValueError, match="must be a mapping"):
        validate_encryption_context(cast(Any, ["not-a-mapping"]))
    with pytest.raises(ValueError, match="at most"):
        validate_encryption_context(
            {f"k{i}": f"v{i}" for i in range(MAX_ENCRYPTION_CONTEXT_ENTRIES + 1)}
        )
    with pytest.raises(ValueError, match="trimmed string"):
        validate_encryption_context({" padded": "ok"})
    with pytest.raises(ValueError, match="control characters"):
        validate_encryption_context({"k": "bad\nval"})
    with pytest.raises(ValueError, match="AwsKmsReplica instances"):
        AwsKmsCloudHsmProvider("alias/k", replicas=cast(Any, ["bad"]))
    with pytest.raises(ValueError, match="duplicates primary target"):
        AwsKmsCloudHsmProvider(
            "alias/k",
            region_name="eu-west-1",
            replicas=(AwsKmsReplica(region_name="eu-west-1", key_id="alias/k"),),
        )
    with pytest.raises(ValueError, match="duplicate AWS KMS replica"):
        AwsKmsCloudHsmProvider(
            "alias/k",
            region_name="eu-central-1",
            replicas=(
                AwsKmsReplica(region_name="eu-west-1", key_id="alias/rep"),
                AwsKmsReplica(region_name="eu-west-1", key_id="alias/rep"),
            ),
        )

    # Expected encryption_context validation & non-aws refusal.
    master = generate_key_file(tmp_path / "local-master.key")
    local_wrapped = generate_wrapped_key_file_cloud_hsm(
        tmp_path / "local-ctx.wrapped.key",
        provider=LocalAesKwCloudHsmProvider.from_key_file(master),
    )
    with pytest.raises(ValueError, match="expected_encryption_context must not be empty"):
        cipher_from_wrapped_key_file_cloud_hsm(key_path, expected_encryption_context={})
    with pytest.raises(ValueError, match="only supported for aws-kms"):
        cipher_from_wrapped_key_file_cloud_hsm(
            local_wrapped,
            expected_encryption_context={"synapse_channel:purpose": "at-rest-dek"},
        )

    # Malformed stored encryption_context and replicas refuse fail-closed.
    for bad_params, msg in (
        (
            {"provider": "aws-kms", "key_id": "alias/k", "encryption_context": {}},
            "non-empty mapping",
        ),
        (
            {"provider": "aws-kms", "key_id": "alias/k", "replicas": "bad"},
            "replicas must be a list",
        ),
        (
            {"provider": "aws-kms", "key_id": "alias/k", "replicas": ["not-a-dict"]},
            "expected mapping",
        ),
        (
            {"provider": "aws-kms", "key_id": "alias/k", "replicas": [{"region": "eu-west-1"}]},
            "missing region, key_id, or wrapped_key_b64",
        ),
        (
            {
                "provider": "aws-kms",
                "key_id": "alias/k",
                "replicas": [
                    {"region": "eu-west-1", "key_id": "alias/r", "wrapped_key_b64": "!!!"}
                ],
            },
            "invalid wrapped_key_b64",
        ),
    ):
        bad_doc = json.loads(key_path.read_text(encoding="utf-8"))
        bad_doc["params"] = bad_params
        bad_path = tmp_path / f"bad-{abs(hash(msg))}.wrapped.key"
        bad_path.write_text(json.dumps(bad_doc), encoding="utf-8")
        bad_path.chmod(0o600)
        with pytest.raises(ValueError, match=msg):
            cipher_from_wrapped_key_file_cloud_hsm(bad_path)

    # Repeat client_factory call uses cached regional client.
    call_count = 0

    def counting_factory(region: str | None) -> _RegionFakeKms:
        nonlocal call_count
        call_count += 1
        return _RegionFakeKms(region)

    cached_provider = AwsKmsCloudHsmProvider(
        "alias/cache-test",
        region_name="eu-west-1",
        client_factory=counting_factory,
    )
    wrapped_once = cached_provider.wrap(b"z" * KEY_BYTES)
    assert cached_provider.unwrap(wrapped_once) == b"z" * KEY_BYTES
    assert call_count == 1
