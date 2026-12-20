**Participant memory recall admits only rights-verified REMANENTIA hits by
default.** REMANENTIA's `POST /recall` kept serving advisory hits after a
caller's project identity, scope or source grant was removed, and SYNAPSE placed
them in the turn's memory context. Strict recall now admits a hit only when its
recall event still matches under current rights, its kind and name map through
`--memory-source` to one pinned original whose bytes match the pinned SHA-256,
and its snippet occurs exactly once in that original; otherwise the recall
abstains and says why. `--memory-mode advisory` keeps the old unverified
behaviour, labelled as such.
