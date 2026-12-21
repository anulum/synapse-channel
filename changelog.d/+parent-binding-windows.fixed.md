On Windows, a `synapse wait` bound to its parent with `--exit-with-parent` now ends
when that parent exits. Windows never re-parents an orphan, so the old check of
`os.getppid()` could not see the exit. The check now asks whether the parent still
runs and started before the waiter. Comparing start times keeps a later process that
reuses the parent's id from passing.
