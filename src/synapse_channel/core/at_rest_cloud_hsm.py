# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — optional cloud HSM / cloud KMS key-encryption-key backend
"""Wrap the at-rest data key with a key-encryption key held in a cloud HSM or KMS.

Cloud providers expose hardware-backed master keys through a network API (AWS KMS /
CloudHSM, Azure Key Vault, Google Cloud KMS, or a self-hosted HSM front-end). This
backend plugs into the same wrapped-key file format as the passphrase, PKCS#11, and
TPM 2.0 backends (``backend`` = :data:`CLOUD_HSM_BACKEND`) and implements the same
:class:`~synapse_channel.core.at_rest_keys.KeyEncryptionKey` shape.

Providers are pluggable:

* **local-aes-kw** — AES-KW under an operator-held 32-byte master key file (offline
  tests, air-gapped drills, and CI). The master key stays on disk with owner-only
  permissions; it is the software stand-in for a cloud CMK.
* **aws-kms** — optional ``boto3`` client calling KMS ``Encrypt`` / ``Decrypt`` so the
  customer master key never leaves AWS, with mandatory ``EncryptionContext`` AAD
  binding on new wraps and optional multi-region replica failover wraps. Importing this
  module never requires ``boto3``; :func:`require_boto3` raises only when an AWS
  operation is attempted.

Envelope model: the long-term secret (cloud CMK or local master key) wraps a random
data key; bulk AES-GCM still runs in process. Rotating the cloud key re-wraps the same
data key without rewriting encrypted surfaces.
"""

from __future__ import annotations

import base64
import binascii
import hmac
import secrets
from abc import abstractmethod
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final, Protocol

from synapse_channel.core.at_rest import AtRestCipher
from synapse_channel.core.at_rest_format import KEY_BYTES
from synapse_channel.core.at_rest_keys import (
    _read_wrapped_key_document,
    _write_new_key_file,
    _write_wrapped_key_document,
    check_key_file,
    load_key_file,
    unwrap_data_key,
    wrap_data_key,
)

CLOUD_HSM_BACKEND = "cloud-hsm"
"""Wrapped-key ``backend`` tag for a cloud HSM / cloud KMS key-encryption key."""

PROVIDER_LOCAL_AES_KW = "local-aes-kw"
"""Provider that wraps with AES-KW under a local 32-byte master key file."""

PROVIDER_AWS_KMS = "aws-kms"
"""Provider that wraps via AWS KMS Encrypt/Decrypt against a CMK."""

DEFAULT_AWS_KMS_ENCRYPTION_CONTEXT: Final[Mapping[str, str]] = MappingProxyType(
    {"synapse_channel:purpose": "at-rest-dek"}
)
"""Default AWS KMS ``EncryptionContext`` bound on every newly wrapped cloud-HSM key."""

MAX_ENCRYPTION_CONTEXT_ENTRIES: Final[int] = 32
"""Upper bound on ``EncryptionContext`` key-value pairs stored in a wrapped-key document."""

MAX_ENCRYPTION_CONTEXT_VALUE_LENGTH: Final[int] = 256
"""Upper bound on the character length of any ``EncryptionContext`` key or value."""

_SUPPORTED_PROVIDERS = frozenset({PROVIDER_LOCAL_AES_KW, PROVIDER_AWS_KMS})


def _validate_token(
    label: str, value: object, *, max_len: int = MAX_ENCRYPTION_CONTEXT_VALUE_LENGTH
) -> str:
    """Validate one non-empty trimmed string without ASCII control characters."""
    if not isinstance(value, str) or not value or value != value.strip() or len(value) > max_len:
        raise ValueError(f"{label} must be a non-empty trimmed string (<= {max_len} chars)")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise ValueError(f"{label} must not contain control characters")
    return value


def validate_encryption_context(context: Mapping[str, str]) -> dict[str, str]:
    """Validate and return a canonically sorted AWS KMS ``EncryptionContext`` mapping.

    Parameters
    ----------
    context : Mapping[str, str]
        Key-value pairs to authenticate as AWS KMS AAD.

    Returns
    -------
    dict[str, str]
        Canonically key-sorted copy of the validated mapping.

    Raises
    ------
    ValueError
        When ``context`` is not a mapping, exceeds entry or length caps, or contains
        non-string, empty, padded, or control-character keys/values.
    """
    if not isinstance(context, Mapping):
        raise ValueError("AWS KMS encryption_context must be a mapping of string pairs")
    if len(context) > MAX_ENCRYPTION_CONTEXT_ENTRIES:
        raise ValueError(
            "AWS KMS encryption_context may contain at most "
            f"{MAX_ENCRYPTION_CONTEXT_ENTRIES} entries"
        )
    validated: dict[str, str] = {}
    for raw_key, raw_val in sorted(context.items(), key=lambda item: str(item[0])):
        key = _validate_token("AWS KMS encryption_context key", raw_key)
        val = _validate_token(f"AWS KMS encryption_context value for {key!r}", raw_val)
        validated[key] = val
    return validated


@dataclass(frozen=True)
class AwsKmsReplica:
    """Secondary AWS KMS region and key target used for multi-region DR failover."""

    region_name: str
    key_id: str

    def __post_init__(self) -> None:
        """Validate replica region and key identifiers eagerly."""
        _validate_token("AWS KMS replica region_name", self.region_name)
        _validate_token("AWS KMS replica key_id", self.key_id)


class CloudHsmProvider(Protocol):
    """Wraps and unwraps a data key under a cloud (or simulated-cloud) master key."""

    @property
    @abstractmethod
    def provider_id(self) -> str:
        """Stable provider tag recorded in the wrapped-key file."""

    @property
    @abstractmethod
    def key_id(self) -> str:
        """Provider-specific key identifier (alias, ARN, path, or CMK id)."""

    @abstractmethod
    def wrap(self, data_key: bytes) -> bytes:
        """Return ``data_key`` wrapped under the cloud master key."""

    @abstractmethod
    def unwrap(self, wrapped: bytes) -> bytes:
        """Return the data key recovered from ``wrapped``."""

    @abstractmethod
    def params(self) -> dict[str, Any]:
        """Return serialisable params stored next to the wrapped data key."""


class LocalAesKwCloudHsmProvider:
    """Cloud-HSM stand-in: RFC 3394 AES-KW under a local owner-only master key file.

    Suitable for tests, offline drills, and operators who want the cloud-HSM file
    format without a network call. The master key file must pass
    :func:`~synapse_channel.core.at_rest_keys.check_key_file`.
    """

    def __init__(self, master_key: bytes, *, key_id: str) -> None:
        if len(master_key) != KEY_BYTES:
            raise ValueError(
                f"cloud HSM master key must be {KEY_BYTES} bytes, got {len(master_key)}"
            )
        if not key_id:
            raise ValueError("cloud HSM key_id must not be empty")
        self._master = bytes(master_key)
        self._key_id = key_id

    @classmethod
    def from_key_file(cls, path: str | Path) -> LocalAesKwCloudHsmProvider:
        """Load a local master key file after ownership/mode checks."""
        target = Path(path)
        ok, reason = check_key_file(target)
        if not ok:
            raise ValueError(reason)
        return cls(load_key_file(target), key_id=str(target.resolve()))

    @property
    def provider_id(self) -> str:
        """Return the local AES-KW provider tag."""
        return PROVIDER_LOCAL_AES_KW

    @property
    def key_id(self) -> str:
        """Return the master-key path recorded as the key identifier."""
        return self._key_id

    def wrap(self, data_key: bytes) -> bytes:
        """Wrap ``data_key`` under the local master key with AES-KW."""
        return wrap_data_key(data_key, self._master)

    def unwrap(self, wrapped: bytes) -> bytes:
        """Unwrap the data key under the local master key with AES-KW."""
        return unwrap_data_key(wrapped, self._master)

    def params(self) -> dict[str, Any]:
        """Return serialisable params for the wrapped-key document."""
        return {"provider": PROVIDER_LOCAL_AES_KW, "key_id": self._key_id}


def _validate_replicas(
    replicas: Sequence[AwsKmsReplica],
    *,
    primary_region: str | None,
    primary_key_id: str,
) -> tuple[AwsKmsReplica, ...]:
    """Validate replica uniqueness and ensure no replica duplicates the primary target."""
    seen: set[tuple[str, str]] = set()
    ordered: list[AwsKmsReplica] = []
    for replica in replicas:
        if not isinstance(replica, AwsKmsReplica):
            raise ValueError("AWS KMS replicas must be AwsKmsReplica instances")
        pair = (replica.region_name, replica.key_id)
        if primary_region is not None and pair == (primary_region, primary_key_id):
            raise ValueError(
                f"AWS KMS replica duplicates primary target: {replica.region_name}/{replica.key_id}"
            )
        if pair in seen:
            raise ValueError(
                f"duplicate AWS KMS replica target: {replica.region_name}/{replica.key_id}"
            )
        seen.add(pair)
        ordered.append(replica)
    return tuple(ordered)


class AwsKmsCloudHsmProvider:
    """AWS KMS-backed cloud HSM provider (optional ``boto3``).

    The customer master key stays in AWS; only ciphertext leaves the service. Every new
    provider binds :data:`DEFAULT_AWS_KMS_ENCRYPTION_CONTEXT` (merged with any caller
    ``encryption_context``) as KMS AAD on both ``Encrypt`` and ``Decrypt``, and may
    specify secondary :class:`AwsKmsReplica` targets for multi-region failover.
    """

    def __init__(
        self,
        key_id: str,
        *,
        region_name: str | None = None,
        encryption_context: Mapping[str, str] | None = None,
        replicas: Sequence[AwsKmsReplica] = (),
        client: Any | None = None,
        client_factory: Callable[[str | None], Any] | None = None,
        _legacy_empty_context: bool = False,
    ) -> None:
        if not key_id:
            raise ValueError("AWS KMS key_id must not be empty")
        _validate_token("AWS KMS key_id", key_id)
        if region_name is not None:
            _validate_token("AWS KMS region_name", region_name)
        self._key_id = key_id
        self._region_name = region_name
        if _legacy_empty_context:
            self._encryption_context: dict[str, str] = {}
        else:
            merged: dict[str, str] = dict(DEFAULT_AWS_KMS_ENCRYPTION_CONTEXT)
            if encryption_context is not None:
                merged.update(validate_encryption_context(encryption_context))
            self._encryption_context = validate_encryption_context(merged)
        self._replicas = _validate_replicas(
            replicas, primary_region=region_name, primary_key_id=key_id
        )
        self._client = client
        self._client_factory = client_factory
        self._region_clients: dict[str | None, Any] = {}

    @property
    def provider_id(self) -> str:
        """Return the AWS KMS provider tag."""
        return PROVIDER_AWS_KMS

    @property
    def key_id(self) -> str:
        """Return the KMS key id / ARN / alias."""
        return self._key_id

    @property
    def encryption_context(self) -> Mapping[str, str]:
        """Return an immutable view of the bound KMS ``EncryptionContext``."""
        return MappingProxyType(self._encryption_context)

    @property
    def replicas(self) -> tuple[AwsKmsReplica, ...]:
        """Return configured multi-region failover replicas."""
        return self._replicas

    def _kms_for(self, region_name: str | None) -> Any:
        """Return a KMS client for ``region_name``, creating one lazily when needed."""
        if region_name == self._region_name and self._client is not None:
            return self._client
        if region_name in self._region_clients:
            return self._region_clients[region_name]
        if self._client_factory is not None:
            created = self._client_factory(region_name)
        else:
            boto3 = require_boto3()
            kwargs: dict[str, Any] = {}
            if region_name:
                kwargs["region_name"] = region_name
            created = boto3.client("kms", **kwargs)
        self._region_clients[region_name] = created
        return created

    def _encrypt_with(self, *, region_name: str | None, key_id: str, data_key: bytes) -> bytes:
        """Encrypt ``data_key`` against ``region_name`` and ``key_id`` with bound context."""
        if len(data_key) != KEY_BYTES:
            raise ValueError(f"data key must be {KEY_BYTES} bytes, got {len(data_key)}")
        client = self._kms_for(region_name)
        kwargs: dict[str, Any] = {"KeyId": key_id, "Plaintext": data_key}
        if self._encryption_context:
            kwargs["EncryptionContext"] = dict(self._encryption_context)
        response = client.encrypt(**kwargs)
        ciphertext = response.get("CiphertextBlob")
        if not isinstance(ciphertext, (bytes, bytearray)):
            raise ValueError("AWS KMS Encrypt returned no CiphertextBlob")
        return bytes(ciphertext)

    def wrap(self, data_key: bytes) -> bytes:
        """Wrap ``data_key`` with KMS Encrypt (AES-256 plaintext limit respected)."""
        return self._encrypt_with(
            region_name=self._region_name, key_id=self._key_id, data_key=data_key
        )

    def wrap_replicas(self, data_key: bytes) -> list[dict[str, str]]:
        """Wrap ``data_key`` under every configured replica using the same context."""
        wrapped_replicas: list[dict[str, str]] = []
        for replica in self._replicas:
            blob = self._encrypt_with(
                region_name=replica.region_name,
                key_id=replica.key_id,
                data_key=data_key,
            )
            wrapped_replicas.append(
                {
                    "region": replica.region_name,
                    "key_id": replica.key_id,
                    "wrapped_key_b64": base64.b64encode(blob).decode("ascii"),
                }
            )
        return wrapped_replicas

    def unwrap(self, wrapped: bytes) -> bytes:
        """Recover the data key with KMS Decrypt using the bound ``EncryptionContext``."""
        kwargs: dict[str, Any] = {"CiphertextBlob": wrapped, "KeyId": self._key_id}
        if self._encryption_context:
            kwargs["EncryptionContext"] = dict(self._encryption_context)
        try:
            response = self._kms_for(self._region_name).decrypt(**kwargs)
        except Exception as exc:  # botocore ClientError, injected test failures, …
            raise ValueError(f"AWS KMS Decrypt failed: {exc}") from exc
        plaintext = response.get("Plaintext")
        if not isinstance(plaintext, (bytes, bytearray)):
            raise ValueError("AWS KMS Decrypt returned no Plaintext")
        recovered = bytes(plaintext)
        if len(recovered) != KEY_BYTES:
            raise ValueError(
                f"AWS KMS Decrypt returned {len(recovered)} bytes, expected {KEY_BYTES}"
            )
        return recovered

    def params(self) -> dict[str, Any]:
        """Return serialisable params for the wrapped-key document."""
        document: dict[str, Any] = {"provider": PROVIDER_AWS_KMS, "key_id": self._key_id}
        if self._region_name:
            document["region"] = self._region_name
        if self._encryption_context:
            document["encryption_context"] = dict(self._encryption_context)
        return document


class CloudHsmKeyEncryptionKey:
    """A key-encryption key backed by a :class:`CloudHsmProvider`."""

    def __init__(self, provider: CloudHsmProvider) -> None:
        self._provider = provider

    def wrap(self, data_key: bytes) -> bytes:
        """Wrap ``data_key`` under the cloud provider."""
        return self._provider.wrap(data_key)

    def unwrap(self, wrapped: bytes) -> bytes:
        """Unwrap the data key under the cloud provider."""
        return self._provider.unwrap(wrapped)


def require_boto3() -> Any:
    """Return the ``boto3`` module, raising a clear error when it is not installed.

    Returns
    -------
    Any
        The imported ``boto3`` module.

    Raises
    ------
    RuntimeError
        When the optional ``boto3`` dependency is absent.
    """
    try:
        import boto3
    except ImportError as exc:
        raise RuntimeError(
            "the AWS KMS cloud-HSM backend requires the optional 'boto3' dependency; "
            "install it with: pip install synapse-channel[cloud-hsm]"
        ) from exc
    return boto3


def generate_wrapped_key_file_cloud_hsm(path: str | Path, *, provider: CloudHsmProvider) -> Path:
    """Write a random data key wrapped by a cloud HSM / KMS provider, owner-only.

    When ``provider`` is an :class:`AwsKmsCloudHsmProvider` configured with
    ``replicas``, the same 32-byte data key is also wrapped under each replica with the
    identical ``EncryptionContext`` and stored under ``params["replicas"]``.

    Parameters
    ----------
    path : str | Path
        Destination wrapped-key file; refused when it already exists.
    provider : CloudHsmProvider
        Cloud (or simulated-cloud) master-key provider.

    Returns
    -------
    Path
        The written wrapped-key file path.

    Raises
    ------
    FileExistsError
        When ``path`` already exists, so an existing key is never overwritten.
    ValueError
        When the provider rejects the wrap.
    """
    data_key = secrets.token_bytes(KEY_BYTES)
    kek = CloudHsmKeyEncryptionKey(provider)
    wrapped = kek.wrap(data_key)
    params = dict(provider.params())
    if isinstance(provider, AwsKmsCloudHsmProvider) and provider.replicas:
        params["replicas"] = provider.wrap_replicas(data_key)
    document = _write_wrapped_key_document(
        backend=CLOUD_HSM_BACKEND, params=params, wrapped=wrapped
    )
    return _write_new_key_file(Path(path), document)


def _recorded_encryption_context(params: Mapping[str, Any]) -> dict[str, str] | None:
    """Extract and validate ``encryption_context`` from stored ``params`` when present."""
    if "encryption_context" not in params:
        return None
    raw = params["encryption_context"]
    if not isinstance(raw, Mapping) or not raw:
        raise ValueError(
            "malformed cloud-HSM wrapped at-rest key file: "
            "encryption_context must be a non-empty mapping"
        )
    return validate_encryption_context(raw)


def _check_expected_encryption_context(
    params: Mapping[str, Any],
    expected: Mapping[str, str],
) -> None:
    """Verify stored ``encryption_context`` satisfies every expected pair before KMS calls."""
    required = validate_encryption_context(expected)
    if not required:
        raise ValueError("expected_encryption_context must not be empty")
    if params.get("provider") != PROVIDER_AWS_KMS:
        raise ValueError("expected_encryption_context is only supported for aws-kms wrapped keys")
    recorded = _recorded_encryption_context(params)
    if recorded is None:
        raise ValueError(
            "wrapped key file has no recorded encryption_context; refusing legacy downgrade"
        )
    for key, expected_val in required.items():
        actual_val = recorded.get(key)
        if actual_val is None or not hmac.compare_digest(
            actual_val.encode("utf-8"), expected_val.encode("utf-8")
        ):
            raise ValueError(f"wrapped key file encryption_context mismatch for {key!r}")


def _parse_stored_replicas(params: Mapping[str, Any]) -> list[tuple[AwsKmsReplica, bytes]]:
    """Validate and decode ``params['replicas']`` entries for DR failover unwrap."""
    if "replicas" not in params:
        return []
    raw_replicas = params["replicas"]
    if not isinstance(raw_replicas, list):
        raise ValueError("malformed cloud-HSM wrapped at-rest key file: replicas must be a list")
    parsed: list[tuple[AwsKmsReplica, bytes]] = []
    for entry in raw_replicas:
        if not isinstance(entry, Mapping):
            raise ValueError("malformed cloud-HSM replica entry: expected mapping")
        region = entry.get("region")
        key_id = entry.get("key_id")
        wrapped_b64 = entry.get("wrapped_key_b64")
        if (
            not isinstance(region, str)
            or not isinstance(key_id, str)
            or not isinstance(wrapped_b64, str)
            or not wrapped_b64
        ):
            raise ValueError(
                "malformed cloud-HSM replica entry: missing region, key_id, or wrapped_key_b64"
            )
        replica = AwsKmsReplica(region_name=region, key_id=key_id)
        try:
            blob = base64.b64decode(wrapped_b64.encode("ascii"), validate=True)
        except (ValueError, UnicodeEncodeError, binascii.Error) as exc:
            raise ValueError("malformed cloud-HSM replica entry: invalid wrapped_key_b64") from exc
        parsed.append((replica, blob))
    return parsed


def _provider_from_params(
    params: dict[str, Any],
    *,
    master_key_file: str | Path | None = None,
    aws_client: Any | None = None,
    aws_client_factory: Callable[[str | None], Any] | None = None,
) -> CloudHsmProvider:
    """Rebuild a cloud HSM provider from a wrapped-key file's recorded params."""
    provider = params.get("provider")
    key_id = params.get("key_id")
    if not isinstance(provider, str) or not isinstance(key_id, str) or not key_id:
        raise ValueError("malformed cloud-HSM wrapped at-rest key file: missing provider/key_id")
    if provider not in _SUPPORTED_PROVIDERS:
        raise ValueError(f"unsupported cloud-HSM provider {provider!r}")
    if provider == PROVIDER_LOCAL_AES_KW:
        if master_key_file is None:
            # Prefer the path recorded at wrap time; allow override for relocated keys.
            master_key_file = key_id
        return LocalAesKwCloudHsmProvider.from_key_file(master_key_file)
    region = params.get("region")
    region_name = str(region) if isinstance(region, str) and region else None
    recorded_context = _recorded_encryption_context(params)
    if recorded_context is None:
        return AwsKmsCloudHsmProvider(
            key_id,
            region_name=region_name,
            client=aws_client,
            client_factory=aws_client_factory,
            _legacy_empty_context=True,
        )
    return AwsKmsCloudHsmProvider(
        key_id,
        region_name=region_name,
        encryption_context=recorded_context,
        client=aws_client,
        client_factory=aws_client_factory,
    )


def cipher_from_wrapped_key_file_cloud_hsm(
    path: str | Path,
    *,
    master_key_file: str | Path | None = None,
    aws_client: Any | None = None,
    aws_client_factory: Callable[[str | None], Any] | None = None,
    expected_encryption_context: Mapping[str, str] | None = None,
) -> AtRestCipher:
    """Build a cipher from a cloud-HSM-wrapped key file.

    For ``aws-kms`` files carrying ``replicas``, primary unwrap is attempted first; on
    failure, each recorded replica is attempted in order under the identical
    ``EncryptionContext``.

    Parameters
    ----------
    path : str | Path
        Wrapped-key file written by :func:`generate_wrapped_key_file_cloud_hsm`.
    master_key_file : str | Path | None, default=None
        Override path for a local-aes-kw master key when the recorded path moved.
    aws_client : Any | None, default=None
        Injected primary AWS KMS client (tests); production builds one via ``boto3``.
    aws_client_factory : Callable[[str | None], Any] | None, default=None
        Optional per-region KMS client builder used for primary and replica failover.
    expected_encryption_context : Mapping[str, str] | None, default=None
        Required ``EncryptionContext`` key-value pairs checked fail-closed before any
        KMS call, preventing legacy context-less downgrade or cross-hub key swaps.

    Returns
    -------
    AtRestCipher
        A cipher bound to the unwrapped data key.

    Raises
    ------
    ValueError
        When the file is not a cloud-HSM wrapped key file, its params or expected
        context fail validation, or all unwrap targets fail.
    """
    backend, params, wrapped = _read_wrapped_key_document(Path(path))
    if backend != CLOUD_HSM_BACKEND:
        raise ValueError(f"wrapped key file uses the {backend!r} backend, not cloud-HSM: {path}")
    if expected_encryption_context is not None:
        _check_expected_encryption_context(params, expected_encryption_context)
    provider = _provider_from_params(
        params,
        master_key_file=master_key_file,
        aws_client=aws_client,
        aws_client_factory=aws_client_factory,
    )
    replicas = _parse_stored_replicas(params) if params.get("provider") == PROVIDER_AWS_KMS else []
    try:
        data_key = CloudHsmKeyEncryptionKey(provider).unwrap(wrapped)
        return AtRestCipher(data_key)
    except ValueError as primary_exc:
        if not replicas:
            raise
        failures = [f"primary({provider.key_id}): {primary_exc}"]
        recorded_context = _recorded_encryption_context(params)
        for replica, replica_wrapped in replicas:
            replica_provider = (
                AwsKmsCloudHsmProvider(
                    replica.key_id,
                    region_name=replica.region_name,
                    client=aws_client if aws_client_factory is None else None,
                    client_factory=aws_client_factory,
                    _legacy_empty_context=True,
                )
                if recorded_context is None
                else AwsKmsCloudHsmProvider(
                    replica.key_id,
                    region_name=replica.region_name,
                    encryption_context=recorded_context,
                    client=aws_client if aws_client_factory is None else None,
                    client_factory=aws_client_factory,
                )
            )
            try:
                data_key = CloudHsmKeyEncryptionKey(replica_provider).unwrap(replica_wrapped)
                return AtRestCipher(data_key)
            except ValueError as replica_exc:
                failures.append(f"replica({replica.region_name}/{replica.key_id}): {replica_exc}")
        raise ValueError(
            "AWS KMS Decrypt failed across primary and all replicas: " + "; ".join(failures)
        ) from primary_exc


def describe_cloud_hsm_document(path: str | Path) -> dict[str, Any]:
    """Return non-secret metadata from a cloud-HSM wrapped-key file for operators."""
    backend, params, wrapped = _read_wrapped_key_document(Path(path))
    if backend != CLOUD_HSM_BACKEND:
        raise ValueError(f"wrapped key file uses the {backend!r} backend, not cloud-HSM: {path}")
    recorded_context = _recorded_encryption_context(params)
    stored_replicas = (
        _parse_stored_replicas(params) if params.get("provider") == PROVIDER_AWS_KMS else []
    )
    return {
        "backend": backend,
        "provider": params.get("provider"),
        "key_id": params.get("key_id"),
        "region": params.get("region"),
        "encryption_context": dict(recorded_context) if recorded_context is not None else None,
        "replicas": [
            {"region": replica.region_name, "key_id": replica.key_id}
            for replica, _blob in stored_replicas
        ],
        "wrapped_key_b64_len": len(base64.b64encode(wrapped)),
    }
