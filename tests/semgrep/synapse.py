# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — cases for the Semgrep policy in tools/semgrep/synapse.yml
"""Cases that each rule of ``tools/semgrep/synapse.yml`` must and must not match.

``semgrep --test`` reads the comment above each case: ``ruleid:`` marks a line
the rule must report, ``ok:`` a line it must leave alone. Nothing here is
imported or run; the module only has to parse and type-check.
"""

from __future__ import annotations

import ast
import hashlib
import json
import marshal
import os
import pickle
import random
import secrets
import shelve
import socket
import ssl
import subprocess
import tarfile
import tempfile
import urllib.request
import xml.etree.ElementTree as ElementTree
import xml.sax.saxutils
from typing import Any

import yaml


def shell_command() -> None:
    # ruleid: synapse-no-shell
    subprocess.run("ls -l", shell=True, check=True)
    # ok: synapse-no-shell
    subprocess.run(["ls", "-l"], check=True)


def os_shell_and_exec() -> None:
    # ruleid: synapse-no-os-shell-or-exec
    os.system("true")
    # ruleid: synapse-no-os-shell-or-exec
    os.popen("true")
    # ruleid: synapse-no-os-shell-or-exec
    os.spawnv(os.P_WAIT, "/bin/true", ["true"])
    # ruleid: synapse-no-os-shell-or-exec
    os.posix_spawn("/bin/true", ["true"], {})
    # ok: synapse-no-os-shell-or-exec
    os.getpid()


def replace_process() -> None:
    # ruleid: synapse-no-os-shell-or-exec
    os.execv("/bin/true", ["true"])


def evaluate(text: str) -> object:
    # ruleid: synapse-no-eval-or-exec
    exec(text)
    # ok: synapse-no-eval-or-exec
    ast.literal_eval(text)
    # ruleid: synapse-no-eval-or-exec
    return eval(text)


def deserialise(data: bytes) -> object:
    # ruleid: synapse-no-unsafe-deserialisation
    pickle.loads(data)
    # ruleid: synapse-no-unsafe-deserialisation
    marshal.loads(data)
    # ruleid: synapse-no-unsafe-deserialisation
    shelve.open("state")
    # ok: synapse-no-unsafe-deserialisation
    return json.loads(data)


def load_yaml(text: str, *loader: Any) -> Any:
    # ruleid: synapse-no-unsafe-yaml-load
    yaml.load(text, *loader)
    # ruleid: synapse-no-unsafe-yaml-load
    yaml.load(text, Loader=yaml.Loader)
    # ruleid: synapse-no-unsafe-yaml-load
    yaml.unsafe_load(text)
    # ruleid: synapse-no-unsafe-yaml-load
    yaml.full_load(text)
    # ok: synapse-no-unsafe-yaml-load
    yaml.load(text, Loader=yaml.SafeLoader)
    # ok: synapse-no-unsafe-yaml-load
    return yaml.safe_load(text)


def temporary_name() -> str:
    # ok: synapse-no-mktemp
    handle, path = tempfile.mkstemp()
    os.close(handle)
    # ruleid: synapse-no-mktemp
    return tempfile.mktemp()


def parse_xml(text: str) -> str:
    # ruleid: synapse-no-stdlib-xml-parsing
    ElementTree.fromstring(text)
    # ruleid: synapse-no-stdlib-xml-parsing
    ElementTree.parse("document.xml")
    # ok: synapse-no-stdlib-xml-parsing
    return xml.sax.saxutils.escape(text)


def fetch(url: str, *, verify: bool) -> None:
    """Stand in for an HTTP client call that takes ``verify``."""


def tls_shortcuts(url: str) -> ssl.SSLContext:
    # ruleid: synapse-no-unverified-tls-shortcut
    fetch(url, verify=False)
    # ok: synapse-no-unverified-tls-shortcut
    fetch(url, verify=True)
    # ruleid: synapse-no-unverified-tls-shortcut
    ssl._create_unverified_context()
    # ok: synapse-no-unverified-tls-shortcut
    return ssl.create_default_context()


def open_url(url: str) -> None:
    # ruleid: synapse-urlopen-needs-timeout
    urllib.request.urlopen(url)
    # ok: synapse-urlopen-needs-timeout
    urllib.request.urlopen(url, timeout=5)


def unpack(path: str, target: str) -> None:
    with tarfile.open(path) as archive:
        # ruleid: synapse-tar-extraction-needs-filter
        archive.extractall(target)
        # ok: synapse-tar-extraction-needs-filter
        archive.extractall(target, filter="data")
    opened = tarfile.open(path)
    # ruleid: synapse-tar-extraction-needs-filter
    opened.extract("member", target)
    opened.close()


def digests(data: bytes) -> str:
    # ruleid: synapse-no-weak-hash-for-security
    hashlib.md5(data)
    # ruleid: synapse-no-weak-hash-for-security
    hashlib.new("sha1", data)
    # ruleid: synapse-no-weak-hash-for-security
    hashlib.new("MD5", data)
    # ruleid: synapse-no-weak-hash-for-security
    hashlib.new("SHA-1", data)
    # ok: synapse-no-weak-hash-for-security
    hashlib.new("sha256", data)
    # ok: synapse-no-weak-hash-for-security
    hashlib.sha1(data, usedforsecurity=False)
    # ok: synapse-no-weak-hash-for-security
    return hashlib.sha256(data).hexdigest()


def remove_quietly(path: str) -> None:
    # ruleid: synapse-no-silent-broad-except
    try:
        os.remove(path)
    except Exception:
        pass
    # ruleid: synapse-no-silent-broad-except
    try:
        os.remove(path)
    except BaseException:
        pass
    # ruleid: synapse-no-silent-broad-except
    try:
        os.remove(path)
    except Exception as _error:
        pass
    # ruleid: synapse-no-silent-broad-except
    try:
        os.remove(path)
    except BaseException as _error:
        pass
    # ok: synapse-no-silent-broad-except
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def listen(sock: socket.socket) -> None:
    # ruleid: synapse-no-bind-all-interfaces
    sock.bind(("0.0.0.0", 8080))
    # ruleid: synapse-no-bind-all-interfaces
    sock.bind(("", 8080))
    # ok: synapse-no-bind-all-interfaces
    sock.bind(("127.0.0.1", 8080))


def draw() -> float:
    # ruleid: synapse-no-shared-random-generator
    random.random()
    # ok: synapse-no-shared-random-generator
    secrets.token_hex(8)
    # ok: synapse-no-shared-random-generator
    return random.Random(7).random()
