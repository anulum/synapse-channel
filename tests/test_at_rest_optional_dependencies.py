# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — at-rest optional dependency diagnostics
"""Exercise the missing-package diagnostics independently of hardware and services."""

from __future__ import annotations

import sys
from collections.abc import Callable
from functools import partial

import pytest

from synapse_channel.core.at_rest_cloud_hsm import require_boto3
from synapse_channel.core.at_rest_format import KEY_BYTES, require_aes_gcm
from synapse_channel.core.at_rest_keys import wrap_data_key
from synapse_channel.core.at_rest_pkcs11 import require_pkcs11
from synapse_channel.core.at_rest_tpm2 import require_tpm2


def _check_missing_dependency(
    monkeypatch: pytest.MonkeyPatch,
    module: str,
    diagnostic: str,
    extra: str,
    operation: Callable[[], object],
) -> None:
    """Verify the install hint and the interpreter's underlying import error."""
    monkeypatch.setitem(sys.modules, module, None)
    with pytest.raises(RuntimeError, match=diagnostic) as error:
        operation()
    assert f"pip install synapse-channel[{extra}]" in str(error.value)
    cause = error.value.__cause__
    assert isinstance(cause, ModuleNotFoundError)
    assert cause.name == module


def test_require_aes_gcm_names_the_missing_dependency(monkeypatch: pytest.MonkeyPatch) -> None:
    """AES-GCM reports its optional encryption package."""
    _check_missing_dependency(
        monkeypatch,
        "cryptography.hazmat.primitives.ciphers.aead",
        "optional 'cryptography'",
        "encryption",
        require_aes_gcm,
    )


def test_key_wrap_names_the_missing_dependency(monkeypatch: pytest.MonkeyPatch) -> None:
    """Key wrapping names the missing cipher module and its installation extra."""
    wrap = partial(wrap_data_key, b"d" * KEY_BYTES, b"k" * KEY_BYTES)
    _check_missing_dependency(
        monkeypatch, "cryptography.hazmat.primitives.keywrap", "key wrapping", "encryption", wrap
    )


def test_require_boto3_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    """An unavailable cloud client reports the cloud-HSM extra."""
    _check_missing_dependency(monkeypatch, "boto3", "boto3", "cloud-hsm", require_boto3)


def test_require_pkcs11_names_the_missing_dependency(monkeypatch: pytest.MonkeyPatch) -> None:
    """An unavailable PKCS#11 binding reports the package name and installation extra."""
    _check_missing_dependency(monkeypatch, "pkcs11", "python-pkcs11", "pkcs11", require_pkcs11)


def test_require_tpm2_names_the_missing_dependency(monkeypatch: pytest.MonkeyPatch) -> None:
    """An unavailable TPM binding reports its installation extra without a device."""
    _check_missing_dependency(monkeypatch, "tpm2_pytss", "tpm2-pytss", "tpm2", require_tpm2)
