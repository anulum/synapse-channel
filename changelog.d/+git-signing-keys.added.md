`synapse identity git-key` issues the SSH keys seats sign their git commits with:
`issue` writes a separate Ed25519 key in OpenSSH format, owner-only, and records its
public half in a registry; `allowed-signers` renders git's `allowed_signers` file from
it; `retire` ends a key at rotation while what it signed before stays verifiable, and
`revoke` drops a compromised key entirely.
