**`synapse_channel.participants.RemanentiaHttpRecall` is strict by default and
names its response dialect.** A caller that constructed it with only an origin
must now pass `sources` (a tuple of `SourceMapping`, one per entry identity) or
`mode="advisory"`; on the command line that is `--memory-source` or
`--memory-mode advisory`. `dialect="fastapi"` (`--memory-dialect fastapi`)
reads the FastAPI summary, which the client used to refuse as a malformed
results list; `stdlib` stays the default.
