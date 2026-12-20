`synapse identity keygen --hybrid --dry-run` and `identity bundle-digest` accept the
`uwg_witness` role (Ed25519 with ML-DSA-65) for rehearsal only. Nothing enrols,
delegates or verifies a witness key, and the identifiers of the nine existing roles are
unchanged.
