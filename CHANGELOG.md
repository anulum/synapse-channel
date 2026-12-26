<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — release history
-->

# Changelog

Dated release notes and current corrections are recorded here. Historical
entries retain their original reports; they do not qualify current source,
rebuilt artifacts or every host platform. The corrections below narrow earlier
guarantee wording. Use the named runtime profile and its exact artifact and
execution evidence when carrying a release claim forward.

## [Unreleased]

Changes not yet released are news fragments in
[`changelog.d/`](changelog.d/README.md); at a release, `towncrier build`
writes them here as the new version's section.

<!-- towncrier release notes start -->

## [0.99.82] - 2026-12-26

Synapse Channel 0.99.82 repairs the approval gate and keeps a hub with a long log
quick and small. The verdict of an author no longer approves the author's own work,
and `synapse approval decide` says when the hub refuses a decision. A verdict takes
milliseconds instead of holding the hub while it reads its log, one client that
stopped reading holds nobody else, and a hub starts with about 60 MB and no longer
grows by the size of its relay log. Private files are closed to other accounts before
their first byte, on Windows as well. The owner can make an offline root key and
certify role keys with it. The container image runs on Python 3.15.3. The first start
after the update adds an index to the event log: allow it some minutes when the log
holds a gigabyte or more.

### Added

- **A release that fixes a vulnerability carries its advisory as a CSAF 2.0
  document.** `SECURITY.md` promised this file; now the release build writes it from
  a reviewed register, `.github/security-advisories.json`, beside the SBOM, VEX and
  lifecycle documents. It calculates the CVSS v3.1 score and the SSVC decision,
  and checks the register and the document against the published schemas of OASIS
  and FIRST. The register is empty: no advisory has been published so far.
- **Host packages install on a newer host when you name its version.** `synapse
  adapters claude-plugin install` and `upgrade`, and `synapse integrations install`
  and `diagnose`, accept the tested host version alone. Hosts update themselves, so
  an installed copy was often refused with no way forward.
  `--accept-host-version VERSION` admits one other exact version for one command;
  the result still names the tested version beside the installed one.
- **The benchmarks and every release describe themselves as an RO-Crate 1.3.**
  `benchmarks/ro-crate-metadata.json` lists each benchmark script and each kept result
  and names the script that made it. From the next release on,
  `synapse-channel-vX.Y.Z-ro-crate-metadata.json` lists the files of the release with
  their addresses. Both state the size and the SHA-256 digest of every file.
- **The owner can make an offline root key and certify role keys with it.**
  `synapse identity role-key` makes the key of a role and a request for a
  certificate. `synapse identity root` shows a plan, makes the root key for the plan
  that the owner approved, and writes it only as three shares, of which any two
  restore it. A medium that cannot close a file to other accounts, such as FAT, gets no
  share. The root key also signs the list of revoked role keys, and
  `root plan --revoke` makes that list longer. Every key pairs Ed25519 with ML-DSA. A live ceremony refuses a machine
  with a network route or swap; `--trial` rehearses it anywhere. The new page *Root
  key ceremony* gives the steps.
- **The repository lists who may sign it.** `.github/allowed_signers` names the two
  SSH keys that signed the release tags since `v0.99.51` and the commits since
  2026-12-13, each with its time window, so anyone can verify a tag or a commit
  without asking for a key. The release build now refuses a tag that is unsigned,
  renamed or signed by a key that `main` does not list.
- **`synapse benchmark --runs N` states how certain its numbers are.** The probes
  are repeated in rounds, and each metric is the mean of the runs with its
  expanded uncertainty at a level of confidence of 95 %. JSON scorecards carry
  `runs` and `uncertainty` for every result. The default stays one run, which now
  says that it states no uncertainty.

### Changed

- **A hub reads its log once for the start checkpoint, not twice.** It verified the log
  against the latest checkpoint and then folded the same events again for the new one. It
  now goes on from the verified events. This also closes a gap: a log that was rewritten
  between the two steps used to be anchored as sound, and is now refused at the next
  start.
- **Internal handler contracts are now runtime protocols with abstract members.** Eleven
  modules kept them inside `if TYPE_CHECKING:` blocks, where no test could reach them. A
  test now compares each handler contract with a real hub, and the coverage gate counts
  these definitions. Dispatch still imports none of them.

  Two contracts now call the parameter `data`, as the hub does, no longer `frame`:
  `synapse_channel.core.handlers.operation_contexts.OperationRecordContext.send_json` and
  `synapse_channel.core.handlers.operation_contexts.OperationStateContext.send_json`. An
  implementation of either contract has to rename it.
- **Mutation testing guards five critical modules.** A weekly CI run changes one
  operator or constant at a time in authentication, access rules, the signed form
  of a message, the Merkle tree and the backup manifest. It fails when the tests
  of a module notice fewer changes than its recorded floor.
- **Reads of chosen event kinds skip the rest of the log.** The event log has a new index
  over kind, sequence and time. In a log of 200,000 events a read of a kind that 1 % of them
  have now takes a quarter of the time. A read of nearly the whole log needs up to a quarter
  more processor time in SQLite. The first open for writing after the upgrade builds the
  index and reads the log once; the file grows by about 2 %.
- **The `mcp` extra installs MCP SDK 2.4.1, and the `sqlcipher` extra sqlcipher3
  0.7.0.** The outbound client accepts exactly this SDK, whose handling of the server's
  environment was read again. SDK 2.4.1 would replace undecodable bytes in a server's
  reply; the outbound client asks for strict decoding, so such a call fails and no altered
  text is handed on. sqlcipher3 0.7.0 brings SQLCipher 4.22.0. Encrypted stores of the
  former version open unchanged, and the former version opens stores written by the new one.
- **The default limit of an MCP operation over HTTP has a name.** The parameter
  `operation_timeout` of `synapse_channel.mcp.http_application.build_http_mcp_app` and of
  `synapse_channel.mcp.http_server.HttpMcpServer.__init__` now takes its default from
  `DEFAULT_OPERATION_TIMEOUT`. The value stays 15 seconds, so a caller changes nothing.
- **The hub no longer writes a log line for every heartbeat and receipt.** With many
  waiting seats these lines were more than half of the log and filled the disk of the
  host. They are written with `--log-level DEBUG` now. Messages, claims, refusals and the
  heartbeat that registers a name are logged as before.
- **The hub writes opened and closed connections with `--log-level DEBUG` only.** A waiter
  that connects again and again filled the log with four lines each time, and none of them
  named a seat. The heartbeat that registers a name, refused connections and errors are
  logged as before.
- **The locked dependencies moved to their newest compatible releases.** Among them
  are gRPC 1.86.1, wasmtime 51.0.0, OpenTelemetry 1.46.2, boto3 1.45.8, cryptography
  51.0.1, protobuf 7.37.1, coverage 7.18.0 and MkDocs Material 9.8.3 with PyMdown
  Extensions 14.0.1. The JavaScript client and the editor extension are built with
  TypeScript 7.1.2, and the cockpit in the package with Vite 8.4.6. The cockpit takes its
  typefaces from Fontsource 6.0.0, which ships WOFF2 files alone. The packaged cockpit has
  54 files instead of 77 and is 18 % smaller. The workflows run Node.js 26.15.1.
  `CONTRIBUTING.md` lists the versions that stay behind, with their reasons.
- **The types of a hub query are named in one module.** `Matcher` and `Sender` are gone
  from three modules of the MCP bridge: `synapse_channel.mcp.snapshot_queries.Matcher`,
  `synapse_channel.mcp.snapshot_queries.Sender`,
  `synapse_channel.mcp.advisory_actions.Matcher`,
  `synapse_channel.mcp.advisory_actions.Sender`, `synapse_channel.mcp.status.Matcher` and
  `synapse_channel.mcp.status.Sender`. Import them from
  `synapse_channel.mcp.reply_exchange`; they mean the same there.
- **The unit of the hub takes its memory limit from the host.** It says `MemoryMax=50%`
  instead of 4 GiB, and sets no processor quota. The former size came from the
  measurement of one machine. A growing event store could reach it, and the hub
  would then have been stopped at every start on a host with memory to spare.
  `synapse init --install-user-services` writes the new text; a drop-in with a
  limit of your own stays in force.
- **The vendor-discovery baseline records the weekly review of 2026-12-21.** It holds 1,370
  unreviewed MCP and provider signals, four new withdrawals and one new provenance hold. No
  integration was admitted.
- **`SynapseHub.broadcast_chat` replaces `broadcast_directed`.** The new method takes the
  recipients, whose writes the receipt reports, apart from the observers of a private
  message; without observers the chat goes to every client. A program that embeds the
  hub and called `synapse_channel.core.hub.SynapseHub.broadcast_directed` passes the
  former `names` as `recipients` and `observers=()`. The contracts of the handlers
  changed in the same way:
  `synapse_channel.core.handlers.messaging_contexts.MessagingContext.broadcast_directed`,
  `synapse_channel.core.handlers.messaging_contexts.MailboxHandoverContext.broadcast_directed`
  and
  `synapse_channel.core.handlers.messaging_contexts.MessageForwardContext.broadcast_directed`.
- **`synapse send` waits ten seconds for its receipt by default instead of two.** The
  hub needs up to six seconds to find out that a recipient does not read, so the
  former default ended before the answer and reported `delivery unknown`. A
  delivered message returns as fast as before, and the end of the connection ends
  the wait at once. `--receipt-timeout` sets another limit. The alerts about
  allowances use the same limit. A program that calls
  `synapse_channel.cli_messaging_send._send` without `receipt_timeout` waits ten
  seconds as well.
- **pyright checks the package beside mypy.** CI runs pyright 1.1.414 in standard
  mode over `src/`, installed from the integrity-hashed lock in `.github/pyright/`
  with no install scripts; Dependabot proposes its updates monthly. Its first run
  reported 245 findings, all fixed without an ignore. `Protocol` methods that
  return a value are now abstract, so a class that inherits such a protocol and
  leaves one out fails when it is instantiated instead of returning `None`. Setup
  refusals carry their closed set of codes in the new attribute `refusal`; `code`
  keeps its value.

  `synapse_channel.a2a_http_handler.A2AHTTPHandler.log_message` calls its first parameter
  `format`, as the standard library does, no longer `_format`. Only a call that names the
  parameter has to change.

### Removed

- **`synapse_channel.a2a_store.STATE_FILE_MODE` is gone.** It was the file mode of the
  saved state of the A2A bridge, which protects nothing on Windows. The bridge closes
  that file on every system. A caller that used the constant can write `0o600` itself.
- **`synapse_channel.cli_verdicts.post_record` is gone.** It posted a note and took any
  matching note of the hub as its answer. `synapse_channel.cli_ledger_note.post_ledger_note`
  replaces it for every command that writes to the ledger: it takes the answer about the
  note of its own seat alone and bounds the wait with `answer_timeout`.
- **`synapse_channel.core.archive_report.REPORT_FILE_MODE` is gone.** It was the file
  mode of an archive report, which protects nothing on Windows. `write_archive_report`
  closes the report on every system. A caller that used the constant can write `0o600`
  itself.
- **`synapse_channel.core.identity_keys.SIGNING_KEY_FILE_MODE` is gone.** It was the
  file mode of a new signing key. A mode alone does not protect a key on Windows, so
  the key is now written by a function that closes the file on every system. A caller
  that used the constant can write `0o600` itself; `write_signing_key` works as before.
- **`synapse_channel.core.verdict_hub.recorded_notes` is gone.** It read the whole log at each
  call. Use `DecisionNotes(journal).recorded()` from `synapse_channel.core.decision_notes`.
  `synapse_channel.core.operation_attempt_facts.current_approval` takes the same object as its
  first argument instead of the event store, under the name `notes`.

### Fixed

- **A command that makes one connection says at once that no hub is there.**
  `synapse who`, `status`, `send`, `health`, `ack`, `release` and the other
  commands that connect once used to sit out the whole ready timeout, five seconds
  by default, although the connection had been refused right away. They end now
  with the attempt, and so do `synapse lock`, the Git claim commands and the
  other commands that take a name first. Waiting clients, which connect again by themselves, keep their
  pace.
- **A digest or an attempt identifier that ends with a line break is refused as
  malformed.** The settlement ledger took such an attempt as a second one beside the real
  one, and the check of a forensic bundle refused the value only later, by the hash or the
  signature. An error class whose code ends with a line break is refused too.
- **A hub no longer grows by the size of its relay log.** Each trim read the whole log into the
  memory of a worker thread, which kept most of it. After two days with a log of 65 MB a hub held
  about 850 MB in this way. A trim now copies the kept lines block by block.
- **A verdict or an approval no longer stops the hub while it reads its log.** Before it took
  one verdict, correction, approval or operation attempt, the hub read every progress note of
  its log again and served nobody in the meantime. One verdict held a hub with 796,000 events
  for 41 seconds. The hub now reads these notes once at its start and then only the events that
  came since. Python callers get them from `synapse_channel.core.decision_notes.DecisionNotes`.
- **A wake through tmux reaches an idle pane that shows a name or a suggested prompt.**
  Three things kept idle `claude` and `codex` panes closed for every wake: a
  suggested prompt in the empty input read as a draft, the title of a named session
  in the rule above the input, and a folder, branch or title in the footer with a
  word such as `allow` or `working`. Drafts, questions and running turns still keep
  the pane closed.
- **An MCP tool that got no answer from the hub now returns an error.** The tools that
  read returned a sentence such as "the hub did not return the board" as if it were the
  board, and a claim, a release, a handoff or a change of a task that stayed without an
  answer looked successful to a client that checks `isError`. Both now carry
  `isError: true` with the same text, and reading a resource ends with a protocol error.
  The machine-readable outcome of a mutation is unchanged. Over HTTP a client gets the
  same fixed error as before.
- **An idle `codex` pane is woken again.** `synapse agent-tmux` searched the whole screen
  for words such as "Permission" and for numbered lines, so a start notice or an answer
  with a list kept an idle pane blocked. It now reads only the input row, what touches it
  and the footer, and it still waits while a turn runs or a question is open.

  **A wake no longer sends a draft in a `codex` pane.** An earlier wake that was still on
  the screen counted as the text of the input row, so Enter could have sent what the owner
  was typing. The input row must now hold exactly the wake text, and a pane with a draft in
  it is not woken.
- **Installing the user services again no longer loses your own options.**
  `synapse init --install-user-services` and the other installers replaced a
  changed unit without a word, for example a hub unit with
  `--max-connections-per-host`. The former text now stays beside the new one, and
  the installer names every option that the new command lacks.
- **On Windows, an attempt can now be sealed.** Git keeps the marker of an attempt
  under the digest of its bytes. On Windows the line breaks of the marker changed on
  their way to Git, so `synapse operation stop --seal`, `synapse operation seal` and
  `synapse effect-suite run` ended with "git stored the applied marker as …, expected
  …". Git now reads exactly the same bytes on every platform. The fault came with the
  markers in 0.99.52.
- **One client that stopped reading no longer holds all the others.** The hub wrote
  every message to every client and went on only after the slowest write. A
  suspended terminal therefore delayed each message, and each new connection, by up
  to six seconds, until the hub closed it. Commands reported `delivery unknown` or
  `Could not reach hub` meanwhile. The hub now waits for the recipient of a message as
  before, and for everybody else half a second. The other writes go on by themselves,
  in order and with the same deadline.
- **The dashboard no longer calls a write lost that the hub may have recorded.** When the
  hub answered an operator write later than `--response-timeout`, 2 seconds by default, the
  dashboard returned `503` and the cockpit said "Not recorded", although the write could be in
  the log. A write now waits at least 10 seconds. Without an answer by then, or when the
  connection closes during the write, the dashboard returns `504` with the status
  `unconfirmed`. The cockpit then tells the operator to check before they repeat the write, and
  it does the same when the dashboard's own answer is lost or cannot be read. `503` with the
  status `unreachable` now means that nothing was sent.
- **The documentation site is published after every push to `main` again.** Since
  2026-12-14 the workflow built the site and then skipped its publication, because the
  jobs that archive a release are skipped on a push. Only an archived release still
  updated the site. The publishing job now asks for the result of the build alone.
- **The filter of the cockpit's host sessions survives a late answer.** When the
  dashboard answered later than the last observation was valid, as on a busy host, the
  panel dropped the text that was being typed together with the expired rows. The filter
  and the focus now stay. A lost grant or another credential still clears them.
- **The start of a hub needs little memory, however long its log is.** The start held every
  message, receipt and stored answer of the log at once and then kept only the newest of them. A
  hub with a log of 1.4 GB needed 2.2 GB for that. It now holds what it keeps, about 60 MB. An answer that is older
  than the kept ones is read from the log when a repeated request asks for it, as before.
- **`synapse approval decide` says when the hub refuses the decision.** `approval decide`,
  `approval request` and `accounting record` sent their note and returned 0 without a word, also
  when the hub refused it, so an approval that the verdict gate had stopped looked granted. They
  now wait for the answer as the `verdict` commands do, print `recorded` or the hub's reason, and
  return 1 for a refusal and for a missing answer. `--answer-timeout` bounds the wait. A missing
  answer is not a refusal: the message names the command that shows whether the hub recorded the
  note, so nobody posts it twice. The `verdict` commands no longer take the same words of another
  seat, or on another task, for their own answer.
- **`synapse arm --mailbox --since SEQ` no longer replays the same messages for ever.** The
  start sequence was used again after every wake, so a waiter whose mailbox held a message
  newer than SEQ woke, printed it, connected again and got it once more, about twice a
  second. The start now holds for the first connection; every later one resumes from the
  cursor file. A waiter that was started with `--since` should be started again after the
  upgrade.
- **`synapse backup create` now copies the anti-rollback checkpoint with the log.**
  Before, the backup held the log only, and a checkpoint copied by hand after the
  log made the hub refuse the restored pair as cut short. The command copies the
  checkpoint first and the log second, names the copy so that a hub finds it, and
  covers both in the manifest (`synapse-backup-manifest.v2`). `--checkpoint-db`
  names a checkpoint store kept elsewhere.
- **`synapse identity keygen --hybrid --dry-run` says what is missing when OpenSSL offers
  no Ed25519 or ML-DSA.** With an OpenSSL configuration that allows approved algorithms
  only, but does not load their provider, the command ended in a traceback. It now prints
  one line and returns exit code 2, as it does for an OpenSSL that is too old. Nothing is
  written in either case.
- **`synapse lock` no longer refuses a lease it was granted itself.** When the hub's
  grant arrived too late or was lost, the retry sent a new request, was refused with
  "already claimed by" its own name, and left the lease held until it expired. The
  retry now repeats the same request, so the hub returns its original verdict, and a
  renewal confirms the recovered lease before the command starts. A claim that never
  gets a verdict now returns `3` instead of `1` and prints the command that frees the
  lease the hub may hold.
- **`synapse lock` survives a refused renewal connection.** On an overloaded host the hub
  may not accept the short connection that renews the lease. The owned command was then
  stopped at once, although its lease was still valid and nothing had been sent. The
  connection is now tried again until the last confirmed lease ends, and the stop line
  counts the refused connections. A renewal that was sent and has no clear answer still
  stops the command.
- **`synapse mcp --request-timeout` now holds over HTTP.** The HTTP bridge gave up on
  the hub's answer after five seconds, whatever limit it was given, and without the
  option it used five seconds instead of the documented 15. A hub on a slow disk was
  then reported as refusing. The limit of an operation now also bounds the wait for the
  hub; without the option it is 15 seconds over HTTP and five on stdio.
- **`synapse operation` no longer says that an unanswered request failed.** `attempt`,
  `level`, `stop` and `seal` printed "failed" when the hub gave no answer, although it may have
  recorded the request. They now print "unconfirmed". The exit code stays 2, and the printed
  request key still repeats an attempt, a level or a stop without a second effect.
- **`synapse send` says when the hub kept a message that reached nobody.** The line
  `delivery failed: no online recipient matched ...` came with exit code `1` although a hub
  with a journal had stored the message, and the recipient got it at its next mailbox
  replay. A sender that tried again sent it several times. The line now names the stored
  event and says that no second copy is needed. The exit code stays `1`.
- **`synapse service hub-restart` no longer calls a dependent unchanged too
  early.** The command compared the dependents as soon as the hub answered. A
  listener that had not noticed the restart yet still ran, so the report could say
  that all was well shortly before the listener stopped. The command now watches
  every dependent until it runs as a new process, at most for `--settle-timeout`.

### Security

- **A connection registers once.** When another connection took over its name, or the name
  was reclaimed, the hub still accepted a new registration from the old connection until it
  had closed it, and rights that its first token had proven went on counting. Whoever held
  two valid tokens of the same hub could release a claim that only its owner may release.
  The hub now drops every later frame of the old connection.
- **A new private file is closed to other accounts before anything is written into
  it.** The hub's store, its checkpoints and the replay store of signed messages were
  made by SQLite with the mode that the umask leaves, and closed a moment later. Another
  account that opened the file in that moment, in a folder that it may enter, could go
  on reading. Synapse now makes the file itself, closed, and SQLite fills it. On Windows
  the same holds for backups, the relay log, reports and receipts, and for the `-wal` and
  `-shm` files of a store, also when the store is refused for its key or its format. If a
  file system cannot close files, such as FAT, the log names the folder once. If it can
  and a new file still stays open, the command ends and writes nothing.
- **On Windows, `synapse export to-sqlite` creates its plain copy for your account alone.**
  The copy holds every message in the clear, and it was created with a file mode, which
  Windows ignores: in a folder that other accounts may read, they could read the copy too.
  If you made such a copy in a shared folder on Windows, delete it or restrict it. On Linux
  and macOS nothing was open. A target that cannot be created is now reported in one line
  instead of a traceback.
- **On Windows, archive reports, fleet scorecards, receipts of releases and of A2A
  requests, the replay store of signed messages and the progress record beside a journal
  are closed to other accounts.** They promised that and relied on a file mode, which
  Windows ignores: in a folder that other accounts may read, they could read them too. A
  report that is written again takes the place of the open one; delete older reports in
  shared folders. On Linux and macOS these files were closed already.
- **On Windows, new key files are closed to other accounts.** `synapse aef pq-key new`
  and the hub's row-authentication key relied on a file mode, which Windows ignores. In
  a folder that other accounts may read, they could read the key too, and Synapse then
  refused to load the file that it had made itself. In a user's own profile folder the
  keys were closed already. Both are now created with an access list of their own. If
  you made such a key in a shared folder on Windows, make a new one. On Linux and macOS
  nothing was open; a private key is now refused on a file system without permissions,
  such as FAT.

  Tokens written with `--secret-out`, identity keys, receipt-signing keys, sealing key
  rings and at-rest key files were closed right after they were written. For that moment
  another account could open them in a shared folder. They are now closed before the
  first byte is written.
- **On Windows, the hub's store, its checkpoints, its backups, the relay log, the saved
  state of the A2A bridge, seat registrations and work-state packets are closed to other
  accounts.** They were created with a file mode, which Windows ignores: in a
  folder that other accounts may read, they could read them too. In a user's own
  profile folder nothing was open. The next start of the hub closes an existing store;
  an older backup or relay log in a shared folder keeps its access list, so restrict or
  delete it. On Linux and macOS nothing changes.
- **The CI Semgrep lock carries python-dotenv 1.2.5.** An advisory of 2026-12-26
  (GHSA-3f4c-pq79-c39p) names earlier versions: `dotenv list --format=shell` printed the
  names of variables without escaping them, so a prepared `.env` file could run a command
  in a shell that reads the output. Nothing in Core or in its CI calls that command.
- **The CI Semgrep lock carries wcmatch 13.0.2.** An advisory of 2026-12-22
  (GHSA-5fhc-4v76-7q52) covers every version before 13.0.0: a long path can keep a
  pattern with several `**` busy for seconds. A second one (GHSA-h4vr-vm2g-mqw3) covers
  13.0.1 and earlier: a numeric range can do the same. Semgrep uses the package in CI to
  choose the files it reads. The package itself never used it.
- **The container image runs on Python 3.15.3 instead of 3.13.18.** Python 3.13 gets no
  regular releases any more, so its image kept two flaws that 3.15.3 repairs: a host name
  with a null byte in `socket.getaddrinfo` (CVE-2026-116566) and a wrong `Content-Length`
  that `http.client` accepted (CVE-2026-103995). One is still open in every release of
  Python: a response with several `Content-Length` headers (CVE-2026-147483). The image
  takes Debian's fixes up to 22 December.
- **The development locks carry the repaired releases of six packages whose advisories
  stand only in their own repositories.** No audit tool reports them, because the global
  databases do not list them yet: starlette 1.11.2, python-multipart 0.0.37, httpx2 2.18.2,
  mkdocs-material 9.8.3, and for the interoperability client urllib3 2.8.1 and pydantic
  2.14.4. The package sets lower bounds only, so an installation gets the repaired
  releases on its own; `pip install --upgrade starlette python-multipart` renews an older
  one. The MCP server over HTTPS reads no forms, has no compound routes and lets no path
  with a line break past the bearer check, which a test now covers.
- **The lock of the TypeScript interop client carries hono 4.13.28 and
  `@hono/node-server` 2.2.0.** An advisory of 2026-12-22 (GHSA-fchq-xxfc-3c5m) covers
  every 4.x version of hono before 4.13.26: its AWS Lambda adapter took the `Host`
  header into the request path unchecked. Three more of the same day cover 4.13.27,
  among them a response body that a `HEAD` request leaves running
  (GHSA-mw99-gmf7-9h45). Ten advisories cover the Node server before 2.1.13.
  `express-rate-limit` moves to 8.7.6 and `qs` to 6.17.2 for the same reason. The MCP
  SDK brings these packages into this client, which only the interop checks in CI run.
  The package itself never contained them.
- **The locks of three development tools leave releases with published advisories.**
  The reviewed pins of the Pi host move to Undici 8.14.1, minimatch 11.0.27 and
  brace-expansion 5.1.6; the older Undici checked some certificates wrongly
  (GHSA-fgj4-8x8v-fqhm, GHSA-5p8q-mfqp-v63m). semver 7.8.6 (GHSA-rfgr-cjwv-66j6) is
  now really installed there: 0.99.79 named it in the lock, but Pi's own shrinkwrap
  kept 7.8.5. The check of the pins now refuses every package that differs from the lock. The Markdown linter takes markdown-it
  15.2.1 (GHSA-fr4w-pm8g-6jv6) and the packager of the editor extension minimatch
  11.0.23 (GHSA-69rp-mmxg-f33g). None of these packages is part of the Python package
  or of the extension.
- **The six dependency-advisory exceptions for the CI Semgrep lock are gone.** Semgrep
  still asks for versions of mcp and wcmatch with published advisories. Its lock now
  carries the repaired versions, and OSV-Scanner reads that lock like every other. The
  package itself never used these versions.
- **The verdict of an author no longer approves the author's own work.** The approval gate asked
  for an accepted verdict on a SHA-256 subject and did not look who gave it, so one seat could
  record a verdict on its own object and approve it. Now at least one accepted, fresh verdict has
  to come from a seat that no verdict on this object names as its author. `synapse verdict status`
  marks such a verdict as `self-review` and lists under "granted then stale" the approvals that
  the gate would refuse today. `--author` names the seat that made the object, not the reviewer:
  an integration that names the reviewer there is refused and has to name the real author. Whoever
  works alone switches the gate off with `--verdict-gate off`; each approval is then journalled as
  a bypass.

## [0.99.81] - 2026-12-21

Synapse Channel 0.99.81 tightens participant memory recall. A REMANENTIA hit now
enters a turn's memory only when it is rights-verified against a pinned source, the
recall event's binding fields compare by JSON type, and `RemanentiaHttpRecall` is
strict by default and names its response dialect. The event store reads its journal
instance exactly as stored, a parent-bound `synapse wait` ends with its parent on
Windows, the MCP registry check reads the exact-version record, and the container
image carries an OpenVEX document. `synapse identity` rehearses hybrid key generation
in dry runs, including the `uwg_witness` role, and the command-line reference
documents the optional `synapse work` command.

### Added

- **The command-line reference documents the optional `synapse work` command**, served by the separately installed `ordinantia` package, with an offline `review-drafts --closed-migration` example that pins both the draft bytes and the registry snapshot and admits nothing. `synapse_channel.cli.allowlisted_plugin_commands()` returns the allowlisted plugin commands, so the documentation checks hold with and without the package installed.
- The container image has an OpenVEX document, `.github/container-vex.openvex.json`,
  that the grype scan reads: the seven CPython 3.13.18 findings in modules nothing in the
  image imports (poplib, imaplib, tarfile, zipfile, http.cookies, http.cookiejar,
  `ssl.get_server_certificate`) are assessed `not_affected` and set aside with their
  justification, while the two in code the image does run (`socket.getaddrinfo` and
  `http.client` response parsing) stay reported as `affected` until the base image takes
  the CPython release that fixes them. `tests/test_container_vex.py` reads the source of
  `synapse_channel` and of every runtime dependency the image installs and fails as soon
  as one imports a module a `not_affected` statement names. Each release attaches the
  document as `synapse-channel-vX.Y.Z-image-vex.openvex.json`, covered by the container
  SHA256SUMS.
- `synapse identity keygen --hybrid --dry-run` and `identity bundle-digest` accept the
  `uwg_witness` role (Ed25519 with ML-DSA-65) for rehearsal only. Nothing enrols,
  delegates or verifies a witness key, and the identifiers of the nine existing roles are
  unchanged.
- `synapse identity keygen --hybrid --dry-run` creates throwaway signing keys in a
  new Linux scratch directory. Use `synapse identity bundle-digest` to check the
  public bundle and `synapse identity destroy-dry-run` to unlink the files and
  record what was removed. These commands never enrol a key.
  After an interruption, repeat cleanup on the original path if the pending
  plan exists without a final receipt. Cleanup checks temporary links to the
  plan, distinguishes confirmed removals from files already absent and
  preserves existing receipts.

### Changed

- **The `synapse work review-drafts` example uses quoted shell variables for its pins**, so pasting it cannot turn a placeholder into a shell redirect, and the reference states the command's exit codes (0 clean, 2 findings, 4 refused input).
- **`synapse_channel.participants.RemanentiaHttpRecall` is strict by default and
  names its response dialect.** A caller that constructed it with only an origin
  must now pass `sources` (a tuple of `SourceMapping`, one per entry identity) or
  `mode="advisory"`; on the command line that is `--memory-source` or
  `--memory-mode advisory`. `dialect="fastapi"` (`--memory-dialect fastapi`)
  reads the FastAPI summary, which the client used to refuse as a malformed
  results list; `stdlib` stays the default.
- The weekly vendor review of 2026-12-20 covers Claude Code 2.1.353, Codex CLI 0.179.0, Gemini CLI 0.74.1 and OpenCode 2.6.6. The verified host versions are unchanged, and the compatibility matrix lists the checks each migration needs.

### Fixed

- On Windows, a `synapse wait` bound to its parent with `--exit-with-parent` now ends
  when that parent exits. Windows never re-parents an orphan, so the old check of
  `os.getppid()` could not see the exit. The check now asks whether the parent still
  runs and started before the waiter. Comparing start times keeps a later process that
  reuses the parent's id from passing.
- The MCP registry release check now reads the registry's exact-version record instead of its search listing, which trailed the 0.99.80 publication by more than a minute. The publication workflow retries that record for up to ten minutes.
- The event store's journal instance record is read exactly as stored: a floor that is
  not a non-negative integer (for example 17.5, which was read as 17), an instance that
  is not 32 lower-case hexadecimal digits, or a floor without an instance is refused
  instead of being converted.

### Security

- The VS Code client's packaging tooling takes parse5 8.1.1 and entities 9.0.0. parse5
  8.0.1, which `@vscode/vsce` pulls in as a development dependency, is affected by
  GHSA-wp8c-jm64-5g84 (CVSS 8.7). The extension package and the Python package do not
  contain it.
- **Participant memory recall admits only rights-verified REMANENTIA hits by
  default.** REMANENTIA's `POST /recall` kept serving advisory hits after a
  caller's project identity, scope or source grant was removed, and SYNAPSE placed
  them in the turn's memory context. Strict recall now admits a hit only when its
  recall event still matches under current rights, its kind and name map through
  `--memory-source` to one pinned original whose bytes match the pinned SHA-256,
  and its snippet occurs exactly once in that original; otherwise the recall
  abstains and says why. `--memory-mode advisory` keeps the old unverified
  behaviour, labelled as such.
- **Strict REMANENTIA recall compares the recall event's binding fields by JSON type.** A stored event whose `found` was `1` or `1.0` matched the binding's `true` through Python equality, so a strict recall admitted a hit for it; the five binding fields are now compared in canonical JSON, as the served response already was.

## [0.99.80] - 2026-12-20

Synapse Channel 0.99.80 replaces a container image that carried two critical and
55 high vulnerabilities with fixes: the image now builds on the current
`python:3.13-slim` with Debian's fixes from pinned snapshots, every built image is
scanned with grype, and the release image is signed with cosign and held to its
signature and attestations among its OCI referrers. `synapse identity git-key`
issues the SSH keys seats sign their commits with and writes git's
`allowed_signers`. Every release now carries a VEX and an ECMA-428 lifecycle
document beside its SBOM, unreleased changes are towncrier fragments, and the
container verification commands in the deployment guide accept a genuine release.

### Added

- **Every built container image is scanned with grype.** The image job of the
  `docker` workflow now loads the image it builds for a pull request or a push
  to `main` and scans it with grype 0.122.1: every vulnerability that has a
  fix is reported to code scanning, and a critical one fails the job, so a
  stale base image or package is replaced before it is published.
- **Every release carries a VEX and a lifecycle document beside its SBOM.**
  The release build now audits the base runtime lock with pip-audit and writes
  `synapse-channel-vX.Y.Z-vex.cdx.json`, a CycloneDX 1.6 VEX document whose
  vulnerabilities each need a reviewed analysis in
  `.github/vex-analyses.json`, and `synapse-channel-vX.Y.Z-cle.json`, an
  ECMA-428 lifecycle document that records the release and ends support of
  every earlier version, as `SECURITY.md` states. The SBOM's root is now
  `pkg:pypi/synapse-channel@X.Y.Z` with a serial number derived from it, every
  component must carry its own package URL, and pip no longer appears in it,
  since it is not installed with the wheel. All three are listed in
  `SHA256SUMS`, covered by the release provenance and checked against their
  schemas. `SECURITY.md` also states the advisory format: CVSS v4.0, an SSVC
  decision and a CSAF document beside the VEX.
- The release container image is now signed with cosign (keyless, the certificate names
  `docker.yml` and the ref it ran on), the signature is verified against that identity,
  and the release job requires the signature and both attestations among the image's OCI
  referrers, reading GHCR's `sha256-<hex>` fallback tag as the OCI distribution
  specification says. The listing is a new release asset,
  `synapse-channel-vX.Y.Z-image-referrers.json`, covered by the container SHA256SUMS. A
  new `image-signing` job proves the same steps on real `registry:2` and `registry:3`
  services (both, like GHCR, without the referrers API) on every change, with an
  ephemeral key and nothing published.
- `synapse identity git-key` issues the SSH keys seats sign their git commits with:
  `issue` writes a separate Ed25519 key in OpenSSH format, owner-only, and records its
  public half in a registry; `allowed-signers` renders git's `allowed_signers` file from
  it; `retire` ends a key at rotation while what it signed before stays verifiable, and
  `revoke` drops a compromised key entirely.

### Changed

- **Unreleased changes are towncrier news fragments.** Each change a user or
  operator would notice is now one file in `changelog.d/`, named
  `+<slug>.<type>.md`, and towncrier writes the fragments into this changelog
  at a release. `tools/check_changelog_fragments.py` checks their names and
  text as a commit hook and in CI, and the release build checks that the
  tagged version's section was built. A public API break may be declared in a
  `changed` or `removed` fragment, which `tools/check_api_breaks.py` now
  reads.

### Fixed

- The container verification commands in `docs/deployment.md` named `refs/tags/vX.Y.Z` as
  the attestations' source ref, so `gh attestation verify` refused a genuine release: the
  release workflow publishes the image by dispatching `docker.yml` on `main`, and the
  attestations name `refs/heads/main`. The commands now use that ref (and the tag ref for
  a release published by hand) and check the tag through the release manifest instead.

### Security

- **The container image is rebased on the current `python:3.13-slim` and takes
  Debian's newer fixes from pinned snapshots.** The pinned base digest dated
  from October and carried CPython 3.13.15 and OpenSSL 3.5.7, with two
  critical and 55 high vulnerabilities that already had fixes, among them in
  CPython itself, OpenSSL and glibc. The image now builds on CPython 3.13.18,
  and the runtime stage upgrades its Debian packages from the 2026-12-18
  snapshots of Debian's archive and security feed, which brings OpenSSL
  3.5.10, glibc 2.41-12+deb13u6 and shadow 1:4.17.5. A grype scan of the image
  finds no critical or high vulnerability with a fix.

## [0.99.79] - 2026-12-17

Synapse Channel 0.99.79 keeps federation working on CPython 3.14.11, where a
peer that sent one frame and closed at once was refused. The hub can route
signed, bounded calls and topic summaries to services that an embedding
operator enrols; a default hub enrols none and refuses every registration.
The JavaScript, VS Code and Pi clients' development locks leave vulnerable
vite and semver releases. Docstrings now agree with their signatures, held
by a pydoclint budget that only falls, and the API reference and `help()`
show the corrected text.

### Added

- The hub routes ephemeral service calls and topic summaries, with ten new
  wire message types: `service.register`, `service.call`, `service.reply` and
  `service.summary`, answered by `service.registered`, `service.forward`,
  `service.result`, `service.summary_event`, `service.summary_sent` and
  `service.error`. A service frame needs a bound session with an established
  frame signer, in both signing profiles, and with ACL enforcement `message`
  permission on the endpoint named by its verb. A session registers a prefix
  only when the operator has granted that prefix to its name and key and the
  key matches the operator's service trust bundle;
  `ServiceRouter.replace_services` sets the bundle and grants and retires every
  earlier route. No command or configuration file enrols a service yet, so a
  default hub refuses every registration. A call is forwarded to the prefix's
  active owner with the caller's bound name, key id and key source and a
  prefix-scoped connection tag that changes on reconnect and grants nothing.
  Only that owner can reply, within five seconds; at most 16 calls per caller
  and 256 in all are outstanding. An owner publishes a summary of at most 25
  records and 64 counts with a sequence number and digest, at most once a
  second per topic and namespace, and only readers the operator configured
  with a matching key receive it. The hub authenticates the publisher but
  does not attest the content. Frames over 64 KiB are refused, routing state
  stays in memory, and call bodies and summary records are never written to
  the hub's frame log. See `docs/delivery-matrix.md`.

- A docstring consistency budget. pydoclint 0.12.0 joins the development
  group and its locks, and `tools/check_docstring_budget.py` counts its
  findings over `src/` per rule, with the options in `[tool.pydoclint]` (numpy
  style, short docstrings skipped), against the ceilings in
  `tools/docstring_budget.toml`: 4,102 findings in 19 rules at its start. A rise
  fails, and so does an unrecorded fall, so the ceilings only come down; there
  is no list of excused findings. The lint job and a commit hook run it, and
  its tests use real pydoclint runs. Ruff's pydocstyle rules keep public
  docstring coverage at 100 %. Together they replace interrogate in the
  repository standard's docstring row, which the owner amended on 2026-12-17.

### Changed

- The GitHub App integration's development lock installs synapse-channel
  0.99.77 and filelock 4.5.3.
- Docstrings document defaulted arguments with their defaults:
  `[tool.pydoclint]` sets `check-arg-defaults`, so a defaulted argument is
  documented as `type, default=value` and pydoclint checks both against the
  signature. Every parameter type field, typeless parameter header and
  single-entry `Returns` type now carries the signature's exact annotation and
  default, and dataclasses document their fields under `Attributes`. The
  pydoclint budget falls from 4,102 to 2,878 findings: argument type
  mismatches from 915 to 191, return type mismatches from 560 to 279 and
  class-attribute findings from 427 to 231. Three entries whose type or
  default would exceed the line length keep their text and stay counted. The
  dashboard modules follow in a change that carries the cockpit gates.

- Constructor documentation moves into the class docstring, as numpydoc
  expects: 62 classes outside the dashboard modules no longer carry an
  `__init__` docstring. Each class docstring now states what construction does
  and holds the constructor's parameters, raised exceptions and notes, so the
  rendered API page and `help()` show one complete description. `StreamError`
  annotates its `code` attribute as `str`, as its base class does. The
  pydoclint budget falls from 2,878 to 2,816 findings.

- 129 functions document every argument they take: each missing entry now
  has its own description under `Parameters` (a section is added where there
  was none), and combined entries such as `uri, name : str` are split into
  one entry per argument with its own description. Parameter headers that had
  no type, or a type other than the signature's, now carry the signature's
  annotation and default, unless that would exceed the line length. The
  dashboard modules follow with the cockpit gates. The pydoclint budget falls
  from 2,816 to 2,117 findings.

- 307 further functions document every argument they take, in the same way:
  one described entry per argument under `Parameters`, combined entries split,
  and a stale entry for an argument `apply_sqlcipher_key` no longer takes
  removed. `SynapseState.renew_claim` lists its arguments in signature order.
  The pydoclint budget falls from 2,117 to 1,489 findings.

- 235 functions that return a value and had sections but no `Returns` section
  now have one: the return annotation as its type, and a description of what
  is returned, written from the code. A tuple is documented as one entry
  carrying the whole annotation. The pydoclint budget falls from 1,489 to
  1,019 findings.

- 47 functions whose own `raise` statements let an exception escape now have
  a `Raises` section naming each escaping exception and when it is raised.
  Exceptions a function raises and catches itself, and bare re-raises in
  clean-up handlers, are deliberately not documented. The pydoclint budget
  falls from 1,019 to 929 findings.

- Class docstrings document every public class attribute and every
  constructor argument. 78 classes gain their missing `Attributes` entries,
  combined entries are split into one entry per attribute, and every entry's
  header carries the class body's exact annotation and default. 19 classes
  whose constructor has no docstring of its own document its missing
  arguments in the class's `Parameters` section. Fourteen errors annotate
  their `code` class attribute as `str`, as `SynapseError` does, and
  `NativeMessageError` and `PayloadReplayError` declare their `reason`
  instance attribute; behaviour is unchanged. The pydoclint budget falls from
  929 to 710 findings.

- The development tools move to the raised versions of the group environment:
  Ruff 0.17.7 (with its pre-commit hook), Hypothesis 6.173.2, pytest-asyncio
  1.5.0 and pip 26.3.1 in `pyproject.toml`, the development lock and
  `pylock.toml`; idna 3.22, platformdirs 4.14.10 and filelock 4.5.1 wherever
  the audit, tools, SBOM and GitHub App locks carry them. Nothing else in the
  locks changed. The interop client lock keeps idna 3.21, because its versions
  must be 14 days old and idna 3.22 is seven.
- The Semgrep lock moves to Semgrep 1.189.0, the newest release, which moves
  pywin32 to 312 and idna to 3.22. It still pins mcp 1.29.0 and wcmatch 8.5.2,
  so the owner's exception for their six advisories, until 2027-01-07, still
  applies.

### Fixed

- A peer that sends one frame and closes its mutual-TLS connection at once, as a
  dead-letter pointer forward does, is no longer refused as presenting no
  client certificate on CPython 3.14.11. That release frees a connection's TLS
  state once the peer has closed it, so a frame the hub was still handling
  could no longer reach the certificate through the transport, and the
  serving gate failed closed. The hub now captures each connection's peer
  certificate when the connection opens (`capture_peer_certificate`), and
  `live_peer_certificate_der` returns the captured certificate first; a
  connection's certificate is fixed for its life, and the entry goes with the
  connection.

### Security

- The VS Code client's and the Pi integration's development locks move semver
  from 7.8.5 to 7.8.6, out of GHSA-rfgr-cjwv-66j6 (medium, published
  2026-12-15), a regular-expression denial of service in range parsing. The Pi
  integration pins it with an `overrides` entry, because a dependency pins
  7.8.5 exactly.
- The JavaScript and VS Code clients' development locks move vite from 8.3.5
  to 8.3.8, out of GHSA-p4f5-76q4-ffq7 (critical, published 2026-12-16), in
  which a network-exposed Vite development server permits remote code
  execution; 8.3.7 is the first fixed 8.3 release. vite reaches them only
  through vitest, so each `package.json` pins it with an `overrides` entry,
  `~8.3.7`, which keeps the patch inside the tested 8.3 line. The fixed line
  requires rolldown 1.2.18 or later, so rolldown moves from 1.2.15 to 1.2.19
  with its platform bindings, and its WebAssembly binding and that binding's
  runtime packages join the locks as optional dependencies. Both locks audit
  clean, and a clean install, the type check and both client test suites
  pass.

## [0.99.78] - 2026-12-15

Synapse Channel 0.99.78 helps a seat keep its work across a compaction and
see requests that got no answer. A Claude Code seat can run a continuity
checker from its lifecycle hooks. A directed message can ask for a reply,
and `synapse attention` raises it when none comes; a directed message that
no recipient received can also be written as a file. Streams end at an
enforced lifetime, a ledger restore works inside one boot, Antigravity CLI
joins the adapter kit, and the Cockpit's live deck is translated in all
five locales. Clients report a hub's name conflict as a conflict, and the
hub owns its shared port on Windows.

### Added

- `synapse send --expect-ack` marks a directed message as a request that
  needs a reply. `synapse attention` raises a new `unacked_request` reason
  when none of the message's live recipients writes back to the sender
  within `--ack-minutes` (30): a warning to escalate to the recipient's group
  manager, then critical after `--ack-escalate-hours` (2), to escalate to the
  CEO. A late reply resolves it, and the reason is advisory. The cockpit
  ranks and shows the new reason; Python and the cockpit share the stored
  kinds.
- `synapse send --undelivered-dir DIR` (or `SYNAPSE_UNDELIVERED_DIR`) also
  writes a directed message that no recipient received (none online, none
  live, no completed write) as a file record under `DIR/<recipient group>/`.
  It is created exclusively with a SHA-256 sidecar, so a recipient that reads
  files still sees it. The exit status stays 1; other refusals write nothing,
  and encrypted text is withheld. Off unless configured.
- `synapse adapters claude-continuity-hook` runs an external continuity
  checker (contract `continuity-enforcement/1`: exit 0 nothing due, 1 due,
  2 the checker failed) from Claude Code's `UserPromptSubmit`,
  `SessionStart`, `Stop`, `PreCompact` and `PostCompact` hooks.
  `UserPromptSubmit` records each input. An approval-like one comes back as
  context, and `Stop` blocks until the ledger cites it. Claude Code reads a command hook's
  exit 2 as a block, so the adapter always exits 0 and replies in JSON. `Stop`
  blocks only when something is due and never twice in a row. A failed or
  timed-out checker becomes a warning. `PreCompact` logs the boundary before
  the compaction and never blocks, and `PostCompact` records the summary's
  SHA-256 as the next segment line. It also reconciles the summary's open
  work with the ledger, and the next `SessionStart` returns the dropped rows
  to context. `--print-config` prints a mergeable
  settings fragment and writes no Claude configuration; see
  `docs/continuity-hooks.md`.
- Streams have enforced lifetimes. `StreamBounds` validates its count and byte
  ceilings as integers and its durations as finite and positive. A producer
  and a consumer stop at the `ttl_seconds` deadline on a monotonic clock, and a
  terminal abort is still delivered after it. `stream_reply` interrupts or
  tears down the sync or async source it owns within `cancel_join_seconds`,
  sends an abort frame that is safe to show the caller, and reports an
  explicit stream outcome. See `docs/streaming.md`.
- `synapse ledger restore --from-events --since UTC_TS` plans a restore inside
  the current boot, for a display-server crash that closes terminal windows
  while tmux sessions survive. Rows of this boot whose unobserved end fell at
  or after the timestamp become restore candidates; earlier or undated ends
  are held back. With `--execute`, surviving live seats that carry a recorded
  placement are reopened too. The option refuses a missing pair, a timestamp
  without a zone, and use together with `--boot`.
- The cross-agent adapter kit installs a Synapse skill for Antigravity CLI:
  `agy` (`~/.gemini/config/skills/synapse/SKILL.md`, detected from `agy` on
  `PATH` or `~/.gemini/antigravity-cli`, never from a plain `~/.gemini`
  folder) and the explicit-only `agy-project`
  (`.agents/skills/synapse/SKILL.md`). The integration catalogue lists `agy`
  as inspect-only: `synapse integrations inspect agy` reports the observed
  version, and `install`, `diagnose` and `uninstall` exit 2.
- The cockpit's live deck, task board filters, empty states, fleet roster,
  activity spine, federation bar, replay workbench, time-travel bar,
  reliability panel, risk rail, findings stream, data coverage strip, signal
  log and detail drawer are translated in all five locales. English text is
  unchanged.

### Fixed

- Stopping the A2A agent runtime aborts a closing client transport whose
  buffered writes have not drained and shuts down loop asynchronous
  generators before closing the private event loop.
- On Windows, a hub that shares one ephemeral port across the addresses of
  its host name now owns those listeners exclusively. It used to ask for
  address reuse, which on Windows let another local process listen on the
  same endpoint, and a taken port ended the start with a permission error
  instead of a retry on a new port.
- A hub started with `--attachment-root` on Windows now refuses to start and
  says that attachment storage is unavailable on this platform. It used to
  stop with an unhandled `AttributeError`, because the store relies on
  no-follow opens and POSIX owner ids.
- `synapse mailbox` orphan queries and drains accept `--dormant-after-days 0`,
  so pending directed mail of a session that has just disconnected can be
  listed or drained at once. Negative, non-finite and boolean values are
  still refused.
- A one-shot hub request and an effect-suite session no longer fail when
  they reconnect under the same name before the hub has retired the previous
  socket. They retry that transient name conflict (close 4009) inside the
  readiness budget, before any request frame is sent, and never take over a
  live session. If the retries run out, the 4009 refusal is reported, not
  "Could not reach hub".
- A client reports a hub's refusal that follows the welcome frame with its
  real close code. A live-name conflict used to be misread as an unreachable
  hub (exit 1 in place of exit 6) when the close arrived while the socket
  was still closing.
- The composite GitHub Action passes the task label after `--`, so a label
  that starts with a dash stays a label. It refuses empty `task`, `policy`
  and `receipt` inputs and any `enforce` value other than `true` or `false`,
  binds each option as `--flag=value`, checks that the command's output is
  the JSON report for the requested task before writing outputs, and uses a
  random output delimiter.

## [0.99.77] - 2026-12-13

Synapse Channel 0.99.77 makes the Cockpit clearer about work: it filters work
in progress, opens the team and task lists from the summary counts, reports
the source of a board, and keeps live and replayed boards consistent. The hub,
delivery journal, receipts and OpenCode participant refuse more inconsistent
or partial inputs. A Claude Code pane is woken while its footer shows the
thinking mode, and a pane that printed earlier output is read correctly.
Python 3.12 CI now checks runtime types across the package, and the
development tools are pinned in dependency groups and `pylock.toml`.

### Changed

- On tablets and smaller laptops, Cockpit keeps connection status
  beside the counters and puts controls below them so more of the team
  and task board fits on screen.

- The vendor watch records the Pi 1.10.0 tool discovery change and the
  checks required before adopting the latest CLI releases. Supported
  versions stay the same.

- Select a count in the cockpit summary to see the team, tasks in
  progress or blockers. Select a name or task ID for its details.
  Counts follow the visible board and disappear when the snapshot goes
  stale. Tablets show the team beside the board, and event search
  wraps inside narrow panels.

- The weekly discovery review updated the public baseline to 1,147 MCP
  and provider observations. Withdrawn entries and publisher conflicts
  no longer receive integration suggestions. No new integration was approved.
- Make the multi-hub board select only among task heads. Regression tests
  cover two updates sharing a parent, their resolution across hubs, and a
  clock that puts the ancestor ahead of both updates.

- The development test suite now checks the capability inventory,
  guarantee register and invariant status report against reviewed
  snapshots. Refresh the development environment from the updated lock
  before running these tests or the type checker.
- Python 3.12 Linux CI checks runtime types across the package before
  measuring coverage. Command registration now resolves parser annotations
  at runtime. The hub recognizes asyncio's bound socket views and the
  forwarding ledger accepts both SQLite and SQLCipher connections.
- Development dependency groups and `pylock.toml` pin the tools that
  execute every notebook against the checkout. The getting-started
  notebook verifies claim and release replies from a temporary hub.
  The installation guide documents minimum dependency support.

### Fixed

- Claude Code can receive a managed wake while its footer displays thinking
  mode. Synapse checks the live input for drafts and verifies the whole
  routing hint before submitting it.

- Studio counts closed tasks once when their leases remain active. Claims
  stay visible, and cards distinguish an unavailable declaration from a
  confirmed ad-hoc claim.

- Studio checks the dependency graph before listing blockers on task cards.
  Completed and cancelled prerequisites stay satisfied when the dashboard
  omits their closed cards.

- Keep ready tasks out of the Cockpit blocker count when a board cap
  or project scope hides their prerequisites. Distinguish unavailable
  evidence from missing tasks in the board, drawer and export.

- Filter work in progress separately from other open tasks in the Cockpit.
  Keep the team overview, board filters and Markdown groups consistent.

- Preserve full task IDs in Cockpit button names. Make drawer IDs reachable
  by keyboard and restore focus safely when live work changes.

- Keep the Cockpit task history and event counts within the selected replay
  position. Show current claims in the live roster drawer during replay.

- Show the status and remaining prerequisite count of each dependent task
  in the Cockpit drawer. Distinguish a satisfied edge from task readiness
  in the board and Markdown report. Open task details with the keyboard.

- Identify the snapshot, peer or replay sequence behind a Cockpit board
  report. State filters, caps and omitted tasks. Include each task's status
  and distinguish pending prerequisites from completed ones.

- Keep the Cockpit task board consistent between live and historical views.
  Replay respects manual blocks, work in progress, cancelled prerequisites
  and the recorded ready list. Blocker totals follow the identity filter
  and remain stable during local searches.

- Distinguish missing accounts, unusable readings and empty history windows
  in the Cockpit. Show import guidance only on the affected active account.
  Hide empty charts and explain what missing sign-in evidence means.

- Keep account access, Commands and Guide visible together on phone screens
  in all five Cockpit languages. Tab or swipe to reach the remaining controls.

- Remove current quota meters when an account lapses between dashboard
  refreshes. Keep its history visible and use the older of reported and
  timestamp-based ages for quota and seat observations.

- Keep other providers eligible when a price, quota or timestamp exceeds
  the numeric range. Reject boolean measurements and task estimates. Use
  the same cost estimate for the ceiling, ranking and reported choice.

- The cockpit groups each account's allowance history in one pass. Dense
  ledgers take less work to report while preserving the order of each
  bucket and the existing response size limit.

- Check stored entitlement event IDs and timestamps against their SQLite
  columns before reading accounts, returning history or accepting a replay.
  Derive both columns from the serialized event, including Python string
  enums. Reject duplicate JSON fields on input and when reading stored events.

- Reject repeated task IDs and duplicate JSON fields in compute candidate
  files. `entitlements compute-subjects` can no longer silently replace one
  approval subject with another. `suggest-compute` checks the same rules
  before reading the hub or ledger. Both commands report invalid input when
  a JSON integer exceeds the decoder limit or an expiry falls outside the
  supported UTC range.

- Keep the CLI usable when a supervisor detaches the Python text wrapper
  for standard output or standard error. The remaining stream still reports
  version information or usage errors.

- Keep Git claim suggestions specific to each file. A match in one Python
  module no longer adds unrelated files to a draft. The preview ranks
  paths without parsing repository source files.

- Preserve empty OpenCode files and explicit `null` configuration entries.
  Install and uninstall now refuse an empty plugin before changing either
  asset. Uninstall can remove a marked plugin beside a blank configuration
  without deleting the configuration.

- Reject delivery evidence that identifies a different task or request,
  including repeated mutations. Older journals with conflicting identifiers
  now stop at startup with `replay_incompatible`. See
  [delivery recovery](docs/delivery-journal-recovery.md).

- The hub reports missing queued offers and refuses stale status replies
  when a delivery record disappears during expiry. A missing offer no
  longer goes unnoticed when the recipient reconnects.

- `git-init` now reports a user service installation error without a
  traceback and tells you when Git setup has already completed.

- Preserve integer lease deadlines in multi-hub observations and namespace
  checks. Large values could expire a claim early or stop journal replay
  during conversion to floating point.

- Legacy delivery recovery preserves active SQLite transactions and reports
  the original recovery error if SQLite also refuses the sync reset.

- Reject out-of-range process IDs during OpenCode mini input verification.
  An invalid callback leaves the draft intact and the wake pending.

- The tmux bridge now resets its retry delay and failure count when the
  pane accepts a queued wake. A later outage gets the full retry allowance.

- Allow `a2a-client` and `a2a-interop-trace` to replace receipts whose
  filenames approach the filesystem limit. A failed replacement leaves
  the original in place and cleans up the temporary file.

- OpenCode participants now withhold partial text on failed turns and
  reject costs that cannot fit in a finite number. A malformed local
  event returns a failed turn, even if later events report success.

- Return a `sandbox run` receipt on Wasmtime versions whose Python bindings
  omit the fuel trap code. Fuel exhaustion, timer interrupts and other traps
  retain their distinct outcomes.

- OpenCode readiness checks now resolve a relative executable path from
  the participant project directory. The native turn runs the executable
  at the path that passed its version check.

- Prevent damaged waiter PID files from interrupting `arm`, `worker-session`
  and `syn reap`. Linux provider checks now handle process names truncated
  inside a multibyte character and distinguish live processes from zombies.

- Kimi hook installation and status checks now accept unchanged Windows
  configuration files whose creation and change times differ. Reinstalling
  or removing a hook preserves CRLF line endings.

- OpenCode mini now checks the current editor request and deadline after
  syncing the response file. A delayed callback leaves the newer response
  and the draft intact. Invalid process records stop the readback.
- Python delivery calls check that the WebSocket which negotiated the
  request is still open before and after the write. A busy callback can
  keep a closed socket attached until the listener finishes.
- Hub startup now passes runtime type checks with `websockets` 13.0.
  The listener factory returns an asynchronous context manager that
  supplies the server when entered.
- Python providers that inherit from `ClaimRequest` must supply both the
  session and tool call identifiers. Incomplete requests previously used
  `None` in the state query name. File and shell hooks now return a denial
  when an identifier cannot be encoded as UTF-8.
- AEF recovery now keeps a legacy event pending when the stored receipt
  adds a decision, reason or expiry, or changes the type of a mapped
  value. The mapper reports invalid claim text and counters before signing.
- Desktop attention previews now acknowledge only the alert revision and
  state selected for delivery. The CLI and cockpit read a consistent queue
  snapshot and stop counting expired recoveries as snoozed.
- Hub inbox readers now reject a page that exceeds the requested message
  count. The CLI also ignores inbox pages without a matching request ID,
  so an unrelated response cannot move the reader's cursor.
- The Kimi hook installer binds a file snapshot to its destination and parent.
  It checks the staged file and target before replacement, preserves files that
  replace its temporary file and reports directory sync failures after an edit.
- The pane bridge now closes both output streams when a wait exits
  during a pane check or heartbeat. A refused check still discards the wake.
  The wait protocol accepts the standard Python subprocess signature
  under runtime type checking.
- A hub requesting port `0` on several addresses now retries only when
  another listener takes the port. A different failure closes all sockets
  from that attempt and reports its original cause. Embedders can use
  `bind_resolved_sockets` with addresses they already resolved.
- AEF receipt logs reject conflicting legacy evidence before signing,
  including booleans supplied as sequence numbers. Full reads detect gaps
  in the native sequence. Invalid receipt storage types now raise
  `AefEmissionError` on full reads and indexed lookups.
- Generic adapter installation checks each parent before creating a child and
  verifies the prepared file and destination before replacement. This preserves
  edits made during staging. Preview and recovery both refuse exposed custody
  directories and unrecorded replacement links.
- The delivery journal now refuses inconsistent offers, status frames and
  non-integer event ordinals on restart. The store checks notification
  contents and the aggregate sequence before committing, so a missing
  projection rolls back together with its event. See the
  [recovery guide](docs/delivery-journal-recovery.md).
- OpenCode now checks the selected directory tree before inspecting or
  changing its assets. A private plugin directory could hide an unsafe
  project root. A link created during installation could also redirect
  creation of a child directory. File snapshots now retain their destination,
  and the installer checks temporary file identity before replacement or cleanup.
- The guarantee register now rejects CLI commands registered only during
  type checking. Each check scans the package once for CLI registrations
  and uses the same validated evidence for the JSON and Markdown reports.
- Cancelling a concurrent OpenCode API turn could abort a different session
  or let a prompt start later. The participant now tracks cancellation per
  turn and rejects overlapping prompts on the same session. It also rejects
  incomplete HTTP responses and replies from a different session.
- The provider HTTP client now rejects incomplete or ambiguously framed
  responses before returning model lists, text or tool calls. Both JSON
  and event streams enforce the 8 MiB limit. A connection failure during
  cancellation now reports `cancelled`.
- Core limits JSON documents to 512 nested objects and arrays in the
  remaining readers, including task stores, retained operations,
  protected writes and journal imports. Stricter limits still apply.
  The A2A task store preserves its previous checkpoint if an update
  would exceed the limit. The progress command refuses an unreadable
  sidecar before opening the journal.

- Claude Code plugin installs and upgrades now check both the MCP bridge
  and the claim hook before staging files. A version check alone could
  accept an incomplete Synapse installation and leave the plugin unable
  to start one of its commands.
- `synapse integrations` now keeps the Claude Code or OpenCode verdict
  when a check exits with code 1. OpenCode inspection and diagnosis
  report adapter failures as `error` with exit code 2. Previously a
  failed check could look like a partial installation.
- Standalone `synapse --version` skips command and plugin registration.
  Loading every command could exhaust the Claude Code installer's
  version check deadline.

- `A2AGrpcClient` now raises `TypeError` when `SendMessage` or `GetTask`
  returns an empty body or `{}` with gRPC status `OK`. Previously the
  client returned an empty dictionary as a successful result.

- Mailbox drains, closes and handovers now wait 30 seconds per verdict
  by default. A slow reply could stop a drain after 10 seconds. If a
  later reply times out, the drain keeps the confirmed counts and warns
  that the request may already have applied.

- The hub converts resource capacity to a positive integer before
  registration and replaces non-mapping metadata with an empty object.
  Previously a malformed metadata value could reach the journal.

- The A2A bridge now closes its connection to the hub when shutdown
  interrupts a WebSocket closing handshake. The client socket could
  previously stay open after the event loop stopped.

## [0.99.76] - 2026-12-11

Synapse Channel 0.99.76 starts every process of the package through one
audited launcher with closed input and deadlines, and fetches HTTP through one
bounded opener that keeps release metadata on HTTPS. More JSON readers refuse
documents nested past 512 levels: operator policies, identities, backups,
forensic bundles, MCP state, delivery journals and local configuration. CI now
checks import contracts, dependency declarations, shell scripts, container
recipes, YAML, Markdown, TOML and documentation prose, tests the lowest
supported dependencies, runs the suite in a random order, ratchets function
complexity, reports dead-code candidates and compares two independent release
builds. Some default runners and the shell-integration keyword changed; the
Changed and Removed sections say what a caller must change.

### Fixed

- Check tracked shell scripts with ShellCheck in CI and local preflight.
  The documentation demo recorder reports frame extraction failures.
- Check container build recipes with Hadolint in CI and local preflight.
  The Hub image declares its existing unprivileged UID numerically.
- Check YAML, Markdown and TOML with the same hooks locally and in CI.
- Check Markdown prose with Vale through the same hook locally and in CI.
- Check the trusted core, Git path identity and Hub configuration import
  boundaries in CI and local preflight.
- Check Python runtime imports against the project's declared dependencies
  in CI and local preflight.
- Test the installed wheel with the lowest compatible direct dependencies
  across the supported Python versions.
- Publish a CI report of Python dead-code candidates for maintainer review.
- Keep the independent release build comparison and diagnose differences before signing.
- Check Python function complexity with Ruff and reject new or increased
  scores above the recorded ceilings.
- Randomise test order inside each planned CI shard and log the seed for
  reproducible retries.
- Bound each tmux control request made by `synapse label` to ten seconds, so
  a silent server cannot block the command indefinitely.
- Keep `synapse doctor --json --notify-cmd` output parseable by sending
  the notification command's output to stderr.
- Close stdin for the read-only systemd probes in `synapse setup inspect`
  so they cannot consume the caller's input.
- Give tmux queries in `synapse ledger snapshot` a ten-second deadline.
  An unreadable tmux server leaves the last ledger snapshot intact.
- Give the `syn` repository probe a two-second deadline so a stuck Git
  process falls back to the working-directory identity when needed.
- Report the repository's pre-commit gate consistently when
  `adapters mutation-status` inspects a subdirectory.
- Keep `synapse team` hub and worker logs visible while closing their stdin.
- Stop an interrupted `syn commit` Git command before releasing its lease.
- Refuse operator policy JSON nested more than 512 levels. The limit applies to
  ACLs, role grants, token sets, mailbox custodians, approval rules, multi-Hub
  serving rules, workflow policies, and outbound MCP configurations.
- Apply the 512-level JSON depth limit to backup manifests, wrapped-key
  metadata, escrow shares and manifests, and attestation files.
- Apply the 512-level JSON depth limit to disclosed events during offline
  forensic bundle verification in Python and TypeScript.
- Apply the 512-level JSON depth limit to signature-suite key and trust
  files, AEF trust files, and Merkle receipt verification keys.
- Apply the 512-level JSON depth limit to capability card files, trust
  bundles, and route-capability floors in durable card history.
- Apply the 512-level JSON depth limit to identity inventories, trust
  bundles, enrolment stores, and durable name-to-key pin files.
- Apply the 512-level JSON depth limit to deployment health reports,
  generation slots, service start records, and startup witness receipts.
- Apply the 512-level JSON depth limit to MCP gateway configuration,
  bearer records, seat-token claims and HTTP authentication grants.
- Apply the 512-level JSON depth limit to retained MCP wake positions,
  stream recovery rows and archive manifests.
- Apply the 512-level JSON depth limit to MCP relay inbox rows and to
  HTTP inbox pages when the transport shortens them.
- Apply the 512-level JSON depth limit to terminal label profiles,
  stored label details and saved tmux settings.
- Apply the 512-level JSON depth limit to installed build identity metadata.
- Apply the 512-level JSON depth limit to session restore resource limits
  and to the Hub health response used for restore grace.
- Apply the 512-level JSON depth limit to managed Claude Code and Codex
  integration ownership records, upgrade recipes and MCP diagnosis.
- Apply the 512-level JSON depth limit to native hook input and local
  seat registration documents.
- Apply the 512-level JSON depth limit to OpenCode adapter config and
  private composer-protocol documents.
- Apply the 512-level depth limit when reading delivery requests, events
  and outbox notifications from the journal.
- Give the tmux commands of a PTY participant's wake a ten-second deadline.
  A paused tmux server now yields a correlated error that reports the wake as
  unconfirmed, instead of a hung turn.
- Fetch update metadata, Hub health, Ollama turns and model discovery through
  one request-scoped opener with a socket timeout and a response-size ceiling.
  Release metadata stays on HTTPS, and a redirect cannot leave HTTPS. Plain HTTP
  stays available only for the configured local Ollama and Hub endpoints.
- Bound `synapse setup` service commands to thirty seconds. After the deadline,
  the systemd state is reported as unconfirmed and the following commands are
  not run.
- Validate the migration table and column names again inside the read-only
  SQLite migration lookup, and quote them, before any SQL runs.

### Changed

- Process and HTTP defaults now go through the audited launcher and the bounded
  opener. A caller that passes its own runner, `popen` or opener is unaffected.
  A caller that relied on the old default object, `subprocess.run`,
  `subprocess.Popen` or `urllib.request.urlopen`, now gets the audited helper:
  - `synapse_channel.client.launcher.run_team`: `popen` defaults to
    `process_launch.spawn`.
  - `synapse_channel.client.launcher.detect_model`: `opener` defaults to `None`,
    meaning the bounded opener.
  - `synapse_channel.service_setup.install_arm_service`,
    `synapse_channel.service_setup.install_ledger_timer`,
    `synapse_channel.service_setup.escaped_instance` and
    `synapse_channel.service_setup.install_user_services`: `runner` defaults to
    `run_waker_command`.
  - `synapse_channel.setup_executor.apply_setup` and
    `synapse_channel.setup_verifier.SystemdVerificationAdapter.__init__`:
    `runner` defaults to `None`, meaning the audited launcher with its deadline.
  - `synapse_channel.session_ledger_collect.Host.__init__` and
    `synapse_channel.participants.pty_participant.PtyParticipant.__init__`: the
    tmux runner defaults to `run_tmux_command`, which has a ten-second deadline.
  - `synapse_channel.participants.headless_opencode.OpenCodeParticipant.__init__`:
    `runner` defaults to `None`, meaning the audited launcher.
- `synapse_channel.shell_integration.render_shell_hook`,
  `synapse_channel.shell_integration.render_rc_block` and
  `synapse_channel.shell_integration.install_shell_hook` take `dialect=` in place
  of the keyword `shell=`. A caller renames the keyword. The `--shell` CLI
  option and the generated hook text are unchanged.

- The optional extras now declare the packages their code imports directly.
  `[mcp]` adds `anyio`, `pydantic` and `starlette`, `[otel]` adds
  `opentelemetry-api`, and `[wasm]` requires `wasmtime` 27.0.1 or later: the
  sandbox uses its fuel limit and preopen permission options, which
  `wasmtime` 14.0.0, the old floor, does not offer. An installation that already
  resolved these through `mcp` or the OpenTelemetry SDK gets no new package;
  one pinned to an older `wasmtime` must move to 27.0.1.

### Removed

- `synapse_channel.session_ledger_collect.NO_SERVER_MARKERS`. The collector
  recognises tmux's no-server diagnostics itself. A caller that matched tmux
  stderr against it keeps its own copy of the two phrases.

## [0.99.75] - 2026-12-09

Synapse Channel 0.99.75 lets the session ledger restore a seat of every
agent vendor it starts: Claude, Codex, Grok, Gemini, Kimi, OpenCode and agy.
The ledger also gains a packaged snapshot timer, per-host permission
profiles, optional window placement, opt-in screens and a restore drill.
Release provenance is now signed inside a reusable workflow, the
documentation site serves `llms.txt`, and CI tests on CPython 3.11 to 3.15.
JSON readers refuse documents nested past their bound on every interpreter,
refused HTTP responses are closed at once, and more commands start their
children through the audited launcher.

### Added

- `synapse ledger drill` proves the restore path works before it is needed.
  In a private directory with its own hub, tmux server and ledger, it starts
  a throwaway seat behind `seat-hold` with a stub agent. It then checks that
  a snapshot records it with its session id, kills the holder outright,
  checks that the snapshot records it as gone, and checks that
  `ledger restore --execute` starts it again, resumed with that id.
  Everything it started is ended and removed, pass or fail. It exits 0 or
  1 and appends the result to `drills.jsonl` in the ledger.
  `ledger install-timer --drill` also installs a daily drill timer.
- A host may opt in to keep its seats' screens. With an entry in
  `~/.config/synapse/screens.json` (lines to keep, 1 to 2000, and hours to
  keep them, 1 to 168), each writing `ledger snapshot` captures the last lines
  of every tmux seat's pane into the ledger's own private directory (0700,
  files 0600), one file per row, replaced whole. A dry run captures nothing.
  A row's screen is removed once the row has not been seen running for the
  hours kept. `synapse ledger screen ROW_ID` prints one. Screens are off by
  default, never enter a git or coordination tree and are never sent to the
  hub. A screens file in error never stops a snapshot.
- The session ledger can record and restore where a seat's window was, through
  an optional placement adapter chosen per host in
  `~/.config/synapse/placement.json`. `none`, the default, keeps the ledger
  headless. With `kitty`, `ledger snapshot` records the kitty OS window
  (by its name) and tab that show each seat's tmux session; a placement is
  only ever recorded, never cleared. After `ledger restore --execute` has
  started a seat that nobody is attached to, it opens a tab for it in the
  live OS window of that name, or a new OS window of that name in a running
  kitty, in the recorded tab order. It never moves or arranges windows and
  never starts a kitty; without one it prints the attach command. A placement
  file in error stops a restore, but never a snapshot.
- `synapse ledger restore` applies permission profiles. The shipped resume
  forms still carry no permission option. A host's owner names profiles in
  `~/.config/synapse/permissions.json` (per host: each profile's options per
  vendor, and the profile each seat identity gets). The restore puts a
  seat's profile options right after the vendor's executable, and the dry run
  shows the profile with the full command. A seat whose profile the host does
  not define for its vendor is still held back as "needs profile". The file
  must belong to this user and be writable by nobody else, and a file that is
  not as described stops the restore before anything is planned.
- `synapse ledger install-timer` packages the session ledger's snapshot as
  systemd user units: `synapse-ledger.service` takes one `ledger snapshot`
  pass at the lowest CPU and I/O priority, and `synapse-ledger.timer` starts it
  every 60 s (`--interval`, 60 to 3600) and two minutes after boot. The
  service keeps the real `/tmp` and `/proc`, because the snapshot must see the
  shared tmux server and every process; `--tmux-bin` names the tmux it reads.
  `--start` reloads systemd and enables the timer, and reports the first
  `systemctl` that fails. Nothing is written for an unsafe executable or an
  interval out of range.
- The session ledger reads a running agent's session for every vendor it
  starts again: Gemini, Kimi and OpenCode join Claude, Codex, Grok and agy.
  `ledger snapshot` reads Grok's list of active sessions, which names the
  process, and Gemini's chat files, Kimi's session index and OpenCode's
  session database, which name only a working directory and a start time: an
  id is recorded only when exactly one session of that directory began after
  the agent did, and a Gemini chat counts only once the model has replied in
  it, because Gemini resumes no empty chat. A Claude id counts only once
  Claude has written its transcript: Claude writes its per-process sessions
  file at launch but refuses to resume an id without a transcript ("No
  conversation found"). Each vendor's own session options
  are read from its argument vector (`--session-id` included), and never when
  the vector forks the session. `ledger restore` resumes Gemini with
  `gemini --resume`, Kimi with `kimi --session` and OpenCode with
  `opencode --session`, and passes an id on only in the shape its vendor's
  option takes (a UUID; `session_<uuid>` for Kimi; `ses_…` for OpenCode).
- The documentation site serves `llms.txt` at its root, the llmstxt.org index:
  the site name, its summary, and one line per page with its title, absolute
  URL and a one-sentence description. `tools/generate_llms_txt.py --update`
  writes `docs/llms.txt` from `mkdocs.yml` and the pages. Each description is
  the first sentence of the page's first prose paragraph after its H1, at most
  200 characters. A page that does not exist, is excluded from the site, or has
  no H1 or no prose paragraph is refused. `--check` runs before every commit
  and in the CI lint job. The quick start, build identity and coverage-debt
  pages gained a one-sentence introduction.
- Pull requests to `main` get a dependency review:
  `.github/workflows/dependency-review.yml` runs the pinned
  `actions/dependency-review-action` v5.0.1 with `fail-on-severity: moderate`,
  no licence list, no pull-request comment and only `contents: read`. It
  first reads the repository's visibility from the API and fails while the
  repository is private, where there is no dependency graph to review, so the
  check never passes unreviewed.
- Release provenance is signed inside a reusable workflow,
  `.github/workflows/build-release.yml`. The tag workflow calls it. It builds
  the payload, rebuilds it independently on another Python, requires both
  builds to match, and signs `SHA256SUMS` there (SLSA Build L3). It takes no
  inputs or secrets, runs only for version tags, and checks out the tag's
  commit. `release.yml` accepts only that signer. `SECURITY.md` gives the
  `build-release.yml` command for releases after 0.99.74 and the
  `publish.yml` command for earlier ones. The SBOM environment now installs
  the wheel by its digest beside the hash-locked runtime dependencies
  (`requirements-base-runtime.txt`), so nothing in the signed SBOM is resolved
  from the index at release time. A test holds every `pip install` in both
  release workflows to `--require-hashes`.
- Commit subjects are Conventional Commits headers,
  `<type>[(<scope>)][!]: <description>`, with a type from a fixed set, a
  lower-case scope and no closing full stop. The `commit-msg` hook checks
  every new subject. The `commit-trailers` history audit checks the commits
  whose own copy of `tools/check_commit_trailers.py` carries the rule, so
  published history stays valid. `CONTRIBUTING.md` lists the types.
- The Python examples in `docs/` are checked: each fenced block is marked
  `runs` (run in an isolated interpreter that must exit 0) or `illustrates`
  with a reason from a closed set (compiled, with every `synapse_channel`
  import resolved). `tools/docs_examples.py` collects them, indented ones
  included, and refuses an unclassified block or a `runs` block that names a
  hub URI in any letter case; `tests/test_docs_examples.py` holds the 20
  current examples.
- A public API break gate: `tools/check_api_breaks.py` compares the
  package with the push's previous tip (or a pull request's base) through
  griffe, reading both sides from source, and fails the CI lint job on a break
  that `CHANGELOG.md` does not name by its exact dotted path under
  `[Unreleased]` Changed or Removed. An unresolvable base or an unreadable
  side fails closed. `docs/api-stability.md` states the rule and its
  tightening at 1.0; `tests/test_check_api_breaks.py` holds it.
- Continuous coverage-guided fuzzing with ClusterFuzzLite: the
  `clusterfuzzlite` workflow builds `tools/fuzz_protocol_decode.py` with
  Atheris and libFuzzer under AddressSanitizer (`.clusterfuzzlite/`, builder
  image pinned by digest) and fuzzes it for five minutes on each pull request
  and thirty minutes weekly. The harness now instruments the loaded modules
  before it starts fuzzing, so libFuzzer gets coverage feedback from the
  decoder; `tests/test_clusterfuzzlite_config.py` holds the build files and the
  workflow to that setup.
- Documented examples that run as doctests: `core.scoping` (`normalize_path`,
  `paths_overlap`, `scopes_conflict`, `normalize_paths`), `core.lifecycle`
  (`is_known`, `is_terminal`, `can_transition`) and `core.protocol`
  (`exceeds_json_depth`, `loads_bounded`, `loads_document`, including the
  depth refusals). `tests/test_doctest_modules.py` and the CI lint job run them
  from `tools/doctest_modules.txt`.
- Lean 4 proofs of the claim-scope and task-status invariants
  (`formal/lean`, [formal verification](docs/formal-verification.md)): paths
  overlap exactly when their normalised scopes cover a common file, scopes in
  different worktrees never conflict, a whole-worktree claim conflicts with
  everything there, widening a scope never loses a conflict, and a terminal
  task status is final. 22 theorems rest only on Lean's standard axioms. The
  new `formal` workflow builds them, replays them through the kernel checker,
  checks every theorem's axioms and rebuilds the model's answers over an
  exhaustive small domain; `tests/test_lean_conformance.py` holds the Python
  functions to those answers. The coordination spec gains `[lean]` tags and
  INV-TS-1 for the task-status lifecycle.
- The CI lint job scans every committed requirement profile and npm lock file
  with OSV-Scanner 2.7.1. `tools/install_osv_scanner.py` installs that one
  release only after its checksum document and its binary match two SHA-256
  pins, from GitHub's release hosts only (every redirect hop is checked
  before it is followed), bounded in size and atomically;
  `tools/run_osv_scanner.sh` passes each lock file to the scanner, whose exit
  status is the result.
- A CodeMeta 2.0 record (`codemeta.json`) states the name, version,
  description, author, licence, DOI, repository and keywords that
  `CITATION.cff` and `pyproject.toml` already state; `tests/test_codemeta.py`
  fails on any drift from them, and `tools/check_version_sync.py` now treats
  it as a version surface.
- A development container (`.devcontainer/devcontainer.json`): the CI lint
  job's Python 3.12 image and the Node 26.14.0 feature, both pinned by
  digest, with the hash-locked development dependencies and the installed
  commands (`synapse`, `syn-*`) on `PATH`; `tests/test_devcontainer.py` keeps
  it in step with CI.
- A Semgrep policy (`tools/semgrep/synapse.yml`) runs in the CI lint job and
  in the local preflight. Its 14 rules hold invariants the code already keeps:
  no shell, `os.system`/`popen`/`spawn*`/`exec*`, `eval`/`exec`, pickle-style
  loading, unsafe YAML loading, `tempfile.mktemp`, standard-library XML
  parsing, switched-off TLS verification, `urlopen` without a timeout, tar
  extraction without a filter, MD5/SHA-1 for security, silent broad `except`,
  binding every interface or the shared `random` generator. Each rule has
  cases in `tests/semgrep/synapse.py` that `semgrep --test` checks before the
  scan. Semgrep 1.188.0 is hash-locked in its own environment
  (`.github/requirements/requirements-semgrep.txt`), and
  `tools/run_semgrep.sh` runs both steps.
- Python lock audits pass through `tools/pip_audit_gate.py`, which accepts an
  advisory only under an entry in `.github/pip-audit-exceptions.json`. An entry
  covers one advisory of one pinned package in one lock, for at most thirty
  days, and its expiry fails the audit again. Six entries, granted on
  2026-12-08 until 2027-01-07, cover Semgrep's own lock: Semgrep 1.188.0 pins
  mcp 1.29.0 and wcmatch 8.5.2, whose advisories need Semgrep's MCP server or
  untrusted glob input, and CI uses neither. OSV-Scanner leaves that lock to
  the gate, which audits it against OSV.
- A weekly `python-next` workflow runs the whole suite on the next CPython
  prerelease (now 3.16) and compares each test with the 3.15 shards of the
  newest main commit that has a green `ci` run. It fails only when a test that
  passed on 3.15 fails on the prerelease, when a test module fails to import
  for a reason other than a missing dependency, when a shard does not finish
  (with or without a baseline to compare), when the 3.15 artifacts it finds are
  not one green lane of that commit, or when main has no green push `ci` run.
  Dependencies without a prerelease wheel, the tests that need them, and the
  tests that passed on 3.15 but skip themselves on the prerelease are listed by
  name. The scope is recorded in `.github/ci-exception-ledger.json`
  and expires at the prerelease's first release candidate.
- `synapse work` is served by the separately installed `ordinantia`
  package through a `synapse.cli` entry point. Only allowlisted commands
  load, and only from the distribution the allowlist names, checked before
  import; built-in commands are never overridden. The plugin path does not
  load the hub, and a plugin that fails to import is skipped with a
  diagnostic, so `--help` and the built-in commands keep working.
- The effect suite's `HubSession.answer_seconds` is a public attribute,
  read when each wait starts. A caller can keep the default 30-second
  deadline for answers the hub must send and set a short one for waits
  that must expire; the session's own test does so.

### Changed

- The `wasm` extra requires Wasmtime 27.0.1 or newer for the fuel and filesystem
  permission APIs used by the sandbox.
- The `mcp` extra declares its direct AnyIO, Pydantic and Starlette dependencies,
  and the `otel` extra declares its direct OpenTelemetry API dependency.
  The development and `all` profiles include both sets.
- CodeQL no longer analyses `tests/semgrep`, the Semgrep policy's rule cases:
  deliberately unsafe code that each rule must catch, never code that runs.
- `synapse_channel.restore_plan.held_back(entry, row, *, cwd_exists,
  tmux_taken)` is now `held_back(entry, *, profiled, cwd_exists,
  tmux_taken)`. A caller drops `row` and passes `profiled`: false when the
  seat has a permission profile that this host does not define for its
  vendor, which holds the seat back as "needs profile".
- Harden-Runner moves to 2.24.0 and `actions/setup-node` to 7.2.0 (Dependabot
  #192), each pinned to the full commit of its release tag. Every workflow
  moves, including the three added after Dependabot opened the update
  (`clusterfuzzlite.yml`, `formal.yml` and `python-next.yml`), and so do the
  four tests that hold the Harden-Runner pin.
- The GitHub App's hash-locked development profile moves `synapse-channel`
  from 0.99.71 to 0.99.74, the current release (Dependabot #193 proposed
  0.99.73). The hashes are the ones PyPI lists for 0.99.74; nothing else in
  the lock moves.
- The GitHub App's hash-locked development profile moves `cryptography` to
  51.0.1, `filelock` to 4.3.3 and `idna` to 3.21 (Dependabot #190 and #191).
  The hashes are the ones PyPI lists for each release.
- A stock Ubuntu user's own directories and non-secret files now pass the
  write checks. Ubuntu's umask 0002 makes them 0775 and 0664, writable by the
  user's private group, so `synapse adapters install`, the OpenCode adapter,
  `synapse setup apply`, an MCP server's cwd, the pi extension and a grants
  file read without `owner_only` refused them before. A group-writable path
  now passes only when the group is provably the owner's alone: named as the
  owner, with no other member and no other account using it as a primary
  group, and with no POSIX or NFSv4 ACL attached
  (`synapse_channel.core.owner_private_group`, `SECURITY.md`). Anything that
  cannot be proven is refused, with the reason. What Synapse creates for
  itself, the adapter custody directory and its files, token files,
  owner-only grants files and protected-write objects, stays owner-only.
- The Semgrep policy also refuses a broad `except` that binds the error and
  only passes (`except Exception as error: pass`), and `hashlib.new` naming
  MD5 or SHA-1 in any letter case (`"MD5"`, `"SHA-1"`) without
  `usedforsecurity=False`. The code base has no such site.
- The JSON depth check before decoding first counts the opening brackets at
  C speed and scans character by character only when there are more of them
  than the bound. Most frames and small documents now skip the scan: decoding
  a coordination frame takes 47 to 70 % less time in the wire benchmark.
- When a text has more opening brackets than the bound, the depth check now
  finds what lies outside its strings at C speed and walks only the brackets
  there: by splitting on quotes when the text has no backslash, or with one
  regular expression when backslashes and quotes are sparse. Only a text dense
  in both is still walked character by character. Long strings that carry
  brackets, such as code in a chat message or a stored document, no longer pay
  a character-by-character scan. The check decides every text as before.
- The tmux wake path (the agent-tmux commands, their wait loop and the pane
  bridge wake adapter) runs every tmux command through the audited launcher
  and stops it after 10 seconds. A tmux that does not answer is never read as
  a missing session: starting a session then creates nothing. Each
  agent-tmux subcommand ends with one line and exit 2, as it now also does for
  a missing tmux executable. The relay reports the bridge as unavailable, or
  a wake already under way as uncertain. The wait loop counts the cycle as
  failed, retries with its capped back-off and keeps a caught wake pending.
  A one-shot wait of an older synapse executable is stopped 30 seconds after
  its own timeout. 3 suppression comments go away with the direct calls.
  The default `runner` of `synapse_channel.agent_tmux.start_session`,
  `synapse_channel.agent_tmux.inject_wake`, `synapse_channel.agent_tmux.status`,
  `synapse_channel.agent_tmux_wait.wait_and_wake` and
  `synapse_channel.wake_adapters.pane_bridge.PaneBridgeAdapter.__init__` is now
  `run_tmux_command` instead of `subprocess.run`. A caller that passes its own
  runner is not affected.
- Five more modules start their children through the audited launcher:
  the waker's service commands, the host-session tmux observer, the queued
  wake adapter's command, the pane bridge's wait, and the worker session's
  wake waiter, arm sidecar, provider, tmux attach and pane query. Children
  that read nothing get a closed standard input; the provider and the tmux
  attach keep the terminal. The worker session's query for a new pane's pid
  now stops after 10 seconds and then skips the launch record with a
  notice. 14 suppression comments go away with the direct calls.
- CI now tests the product on CPython 3.14 and 3.15 as well as 3.11, 3.12
  and 3.13: the timing job plans eight shards for each of the five lanes,
  and the coverage gate verifies all of them. The package declares 3.14 and
  3.15 in its classifiers, and the installation, coverage, contributing and
  security documents name the five versions.
- The GitHub App integration is tested on CPython 3.14 and 3.15 as well, in
  its own workflow, and declares both in its classifiers. Every pin of its
  lock has wheels for both.
- The `sqlcipher` and `all` extras, the development lock and the container
  image now use the `sqlcipher3` 0.6.5 driver instead of `sqlcipher3-binary`
  0.6.0. Both come from the same upstream project and import as
  `sqlcipher3`. The new wheels cover CPython 3.9 to 3.15 (the old package has
  no wheel or source for 3.15) and bundle SQLCipher 4.20.0 with OpenSSL 3.6.0,
  up from 4.12.0 and 3.5.4. The cipher defaults are unchanged (4096-byte pages,
  PBKDF2-HMAC-SHA512 at 256000 iterations, HMAC-SHA512), and a store written
  by either driver opens and appends with the other. The Linux wheels need
  glibc 2.28 or newer (manylinux_2_28); the old ones needed 2.17.
- The development lock moves PyYAML from 6.0.3 to 6.0.4 and tree-sitter
  from 0.26.1 to 0.27.0, the first releases with CPython 3.15 wheels. The
  `semantic` extra's floor stays at tree-sitter 0.26.0.
- `tools/check_commit_trailers.py` now recognises and validates contiguous
  `Work-Item: <NS>-<N>[/<shard>]` trailers (`[A-Z]{2,8}` syntax, case-insensitive
  key detection, no hard-coded namespace list) in locked order
  `Work-Item:`* → `Hooks-Verified:`? → `Seat:` → canonical authorship, and
  enforces that the authorship line terminates the message. The history audit
  applies the new order only to commits whose own copy of the tool carries it,
  so history published before the rule keeps its old closing lines.
- Eight more commands start their child processes through the one audited
  launcher: build identity, attention notices, the Claude Code plugin
  validator, cross-repository notifications, the doctor's Git and MCP host
  probes, the integration catalog and the restore planner's tmux probe. Their
  children now get a closed standard input. The tmux probe and the Git root
  probe of the doctor's MCP check, which had no deadline, now stop after 10
  seconds. A tmux server that does not answer in time holds the session name,
  so the restore planner starts nothing into it.
- Eight more modules start their children through the audited launcher: the
  Codex MCP package probe, release verification, review feedback, the demo
  runtime, GPU accounting, the headless pi participant, the seat restore and
  work-state packets. Their children get a closed standard input. Ending a
  restored seat's tmux session, which had no deadline, now stops after 10
  seconds, and the restore then says the session may still run instead of
  saying it ended. Release verification records an argument the launcher
  refuses, such as one with a NUL byte, as a failed command instead of
  stopping the run.

### Removed

- `synapse_channel.restore_plan.SESSION_ID`, the one plain-token pattern for
  every vendor's session id. A caller checks an id with
  `synapse_channel.session_ledger_vendors.is_session_id(vendor, value)`, which
  matches the shape that vendor's resume option takes.
- `synapse_channel.session_ledger_collect.RESUME_FLAGS`, one set of resume
  options for every vendor. A caller reads each vendor's own options from
  `synapse_channel.session_ledger_vendors.SESSION_FLAGS`, or the session an
  argument vector names from `flag_session(vendor, argvs)`.

### Fixed

- The JSON depth check's expression for string literals uses possessive
  quantifiers. Its plain characters and escapes never overlap, so the output
  is unchanged, but the expression can no longer backtrack and stays linear
  in any text (CodeQL `py/polynomial-redos`).
- The OSV-Scanner installer closes a refused redirect or an error response
  before it fails, instead of leaving it to the garbage collector. CPython
  3.14 and 3.15 warn about such an unclosed response, and under the test
  suite's warning rules that failed whichever test ran next.
- The vendor discovery and GitHub host inspection tools refuse a JSON feed
  nested more than 512 levels deep before they decode it. They had relied
  on the decoder running out of recursion, which CPython 3.14 and 3.15 no
  longer do on a hosted runner's 16 MiB stack, so a 100 000-level feed
  decoded instead of being recorded as unavailable.
- The `formal` workflow's kernel replay names the Lean library it checks
  (`leanchecker SynapseFormal`). Without an argument, `leanchecker` took the
  package name `synapse_formal` as a module, found no compiled files and
  failed the job after the proofs had built.
- Clients identify a connected hub that did not send its welcome. A client
  disconnect during the welcome is cleaned up normally. Presence listeners
  and stdio MCP bridges exit with status 78 when their registration needs a
  configuration change, and the presence unit does not restart on that status.

- An adapter install of an existing 0664 file of the user's private group
  that is interrupted between the replacement taking the file's mode and its
  rename can be recovered again. `synapse adapters recover` refused the 0664
  scratch replacement as not owner-only. A replacement may now carry group
  write under the same private-group rule as its target; the custody lock and
  journal stay owner-only.
- An armed dashboard no longer answers `503` with "name conflict" when an
  operator write follows another at once (`dashboard_operator.py`,
  `docs/cli.md`). Every relay connects under the same relay identity, and the
  hub could still hold the previous relay's socket; registration now retries
  that exact conflict within the readiness bound, as other one-shot owner
  connections do, and still fails at once on any other refusal. A repeated
  stop with the same request key now reliably gets its replayed answer.
- The claim guards of every supported host, the setup authorisation and
  verification readers, the dashboard access, grant, scope, setup and
  operator-write readers, the guardrail policy and regex result readers and
  the MCP registry stores (24 modules) refuse a JSON document nested deeper
  than 512 levels before decoding, with their usual error: a claim guard
  denies such a hook payload as invalid JSON before it queries the hub.
- The tmux seat registry, the wake marks and ranking, the waker configuration
  and transition records, the native message spool, the hub inbox cursor, the
  session ledger and its collector, the work-state packet and worker-outcome
  readers, and the dashboard's feed scope and live stream (13 modules) refuse
  a JSON document nested deeper than 512 levels before decoding, with their
  usual error: the session ledger skips such a line, the live stream reports
  such a feed as invalid JSON, and a waker transition record reads as
  uncertain.
- The weekly vendor discovery check no longer refuses whenever a large
  repository is among the 40 host trees it inspects (`tools/vendor_discovery.py`,
  `tools/vendor_host_inspection.py`, `docs/vendor-discovery.md`). A tree too
  large to read whole (over the 1 MB answer bound, truncated by GitHub, or over
  5,000 entries) is listed as `too_large` with its cause, its entry count and
  whether it was a lure candidate, kept without a lane for review by hand, and
  never lifts an earlier rejection. It is not retried. A malformed tree, a
  failed read, and an oversized README or workflow on a lure-shaped tree still
  fail the inspection, and more than 10 `too_large` hosts in one run fail the
  strict check. The run of 2026-12-07 had refused on three such trees.
- The weekly vendor discovery scan (`tools/vendor_discovery.py`,
  `tools/vendor_host_inspection.py`) records a public feed or GitHub
  metadata answer nested deeper than the decoder recurses as unavailable,
  like malformed JSON. Before, the `RecursionError` escaped the scan, which
  ended in a traceback before its report was written.
- Participant drivers, provider stream parsers, client dispatch and
  endpoints, operations state and projections, Git hooks and the
  benchmark comparison (29 modules) refuse a JSON document nested deeper
  than 512 levels before decoding, with their usual error or by skipping
  the line, instead of a host-dependent `RecursionError` or a decode.
- The 30 command-line modules that decode JSON (from files, arguments,
  captured outputs and stored records) refuse a document nested deeper than
  512 levels before decoding, with their usual error, instead of a
  host-dependent `RecursionError` or a decode.
- `loads_document` also refuses with `JSONDepthError` when the interpreter's
  own decoder runs out of recursion below the bound, so no host turns a
  bounded decode into an unhandled `RecursionError`.
- A `synapse.cli` plugin that is unapproved or fails to load is reported
  once per run, also when the full parser is built after the targeted
  attempt. A plugin registrar that fails after adding its command no longer
  leaves that command, its aliases or its help entry behind without a
  handler: `synapse work` then fails as an unknown command. A plugin that
  calls `sys.exit` while loading is skipped with a diagnostic like any other
  broken plugin; an interrupt is never caught.
- On POSIX the launcher searches an empty or relative `PATH` entry from the
  child's working directory, as the child itself does, instead of from this
  process's directory. A relative executable path with a relative working
  directory now resolves to an absolute path, so it is not applied twice.
- The 21 readers that relied on the JSON decoder raising
  `RecursionError` to refuse deeply nested input now refuse it past 512
  levels before decoding (new `core.protocol.loads_document`). They read
  configuration files, captured outputs, stored rows, the record-keeping
  journal source and the row-authentication ring. From Python 3.14 the
  decoder's limit follows the C stack and differs between platforms, so
  the same document could be refused on one host and accepted on
  another. Two guard tests keep a decode, whether it sits inside the
  handler or in a function the handler calls, from relying on
  `RecursionError` again.
- The AEF countersign and tree head reader and the operations projection
  parser check JSON nesting depth before decoding, with a bound of 512
  levels. From Python 3.14 the decoder's own recursion limit follows the C
  stack and differs by platform, so a deeply nested document was refused
  with a different message on some runners; it is now refused the same way
  everywhere.
- The development dependency drift check skips installed metadata without a
  distribution name on Python 3.15 too, where reading the missing name
  raises `KeyError` instead of returning nothing.
- Signature, key and trust files, and AEF receipt and tree-head signatures,
  refuse a value with characters outside the URL-safe Base64 alphabet
  before decoding it. Such a value was already
  refused, but only after the decoder had accepted `+` and `/`, which
  Python 3.15 deprecates; every interpreter now refuses it the same way.
- `synapse` survives a standard output that was closed before it started:
  the console entry point replaces a closed standard output or error with a
  stream that discards, so arguments still parse and a usage error still
  reaches standard error. From Python 3.14, argparse could not even build a
  parser while standard output was closed.
- Every outbound HTTP caller closes a refused response at once instead of
  leaving its socket to garbage collection, including those that swallow
  the refusal in a broad handler: the restore grace health reading, the
  update check, the launcher's model detection, the Ollama poster, A2A push
  delivery, the GitHub App client and the PyPI download, vendor watch,
  vendor discovery, vendor host inspection, Pi pin and OpenCode installer
  tools. The test helpers that read refused dashboard and CLI responses
  close them too. Python 3.14 reports each unclosed one as a
  `ResourceWarning`.

## [0.99.74] - 2026-12-06

Synapse Channel 0.99.74 fixes the session ledger of `synapse seat-hold` on
Python 3.11, mailbox dormancy for seats that send through `-tx`, and several
input checks. It names the refused symlink in secure file errors and exports
the public view versions from the typed peers module. Git commands now run
with standard input closed and a finite deadline.

### Added

- `synapse_channel.federation_api.peers` now exports `PUBLIC_VIEW_VERSIONS`,
  the released public view versions. A consumer of the typed capability
  modules no longer needs the package root for that one name.

### Changed

- Git commands that Synapse starts now run with standard input closed.
  The default Git runners stop a command after 300 seconds
  (`GIT_COMMAND_DEADLINE_SECONDS`) with an error that names it. Before, a
  Git command waiting for a prompt or a slow repository could block
  without limit.
- `peer_from_dict` in `synapse_channel.federation_api` now declares its
  input as `object`, matching the validation it already applies to decoded
  bundles. Behaviour is unchanged.

### Fixed

- `synapse wait` now reports a takeover refusal and exits 4 even when the hub
  refuses registration after its welcome. Unbounded waits yield to the current
  holder on this verdict.
- `synapse seat-hold` now records the session ledger row of an agent that
  exits at once. The holder reads the agent's start ticks while its fence is
  still running; on Python 3.11 the child was reaped before they could be read,
  and the row was silently missing.
- A secret or policy file reached through a symlinked directory, such as a
  store path under a symlinked home folder, is now refused with an error that
  names the symlink and asks for the resolved path. It was reported as "Not a
  directory", for example by `synapse mailbox orphans` and `synapse mailbox
  drain` when they read the store's row-authentication key.
- `synapse mailbox orphans` and `synapse mailbox drain` now count activity
  of a seat's send-only `<name>-tx` connection, and a live `-tx` connection,
  for the seat itself. A seat that sends only through `-tx` and waits through
  `-rx` was listed as dormant. A `-release` sidecar still does not count, as
  for liveness.
- Clock-skew readings between hubs now treat a timestamp that is too large
  for a float, or that is not a number, as unusable. Such a value used to
  raise an error.
- `synapse policy-check` reports a malformed age or limit in the receipt
  freshness rule as an input error, instead of failing on it. Reports for
  valid receipts are unchanged.
- `synapse setup inspect` and `synapse setup plan` now print hub roster
  connection failures on standard error, so their JSON on standard output
  stays parseable.

## [0.99.73] - 2026-12-06

Synapse Channel 0.99.73 adds private usage allowance history to the local
Cockpit. It preserves pending notices through hub disconnects and retries
brief SQLite WAL contention. Existing seat adapters should include their
observed account ID in the model read-back to produce a verified result.

### Security

- The hash-locked CI requirements (`.github/requirements/requirements.txt`,
  `requirements-dev.txt` and `requirements-tools.txt`) move filelock from
  4.2.10 to 4.3.3, which fixes the filelock advisories published on
  2026-12-05 (GHSA-fmp2-7mgr-gp5h and related reports, fixed from 4.3.0).
  The same recompile removes local build paths that
  had been recorded in the `# via` comments of five lock files.

### Added

- **Private usage allowances in the local cockpit.** The panel shows current
  headroom, reset markers and allowance history for 7 or 30 days.
  `GET /allowances.json?days=7` or `?days=30` requires an operator or admin
  bearer with read access on a loopback dashboard. The route defaults to 30
  days and returns HTTP 503 if the report exceeds 1 MiB. Use
  `synapse dashboard --allowances-store PATH` to select an owner-local ledger.

- `tests/test_owner_mark_licences.py` pins the licence of every owner brand
  mark as REUSE itself resolves it. Each kit file and README logo must resolve
  to exactly `LicenseRef-Owner-Supplied-Emblem`, and the header and the three
  README schematics that carry the AGENTIC emblem must resolve to
  `AGPL-3.0-or-later AND LicenseRef-Owner-Supplied-Emblem`. The kit must also
  match its `SHA256SUMS`, with no unlisted file. Before, a path dropped from
  one of those `REUSE.toml` annotations still passed `reuse lint`, because the
  file fell back to the `docs/**` licence.

### Changed

- **The complete coverage floor rises to 99.76%.** The standalone
  coverage verifier now uses the same default as the Python API. Added
  coverage exercises A2A HTTP, MCP app task conflicts and the OpenCode
  integration lifecycle through the public interfaces.

- **Vendor watch records the December 5 integration review.** The catalogue
  records the official notes for five upstream CLI releases. The Pi claim
  guard typechecks and loads over offline RPC on Pi 1.8.0. The admitted
  guarded-turn profile uses Pi 0.87.1. Qualification of newer hosts follows
  each integration's recorded checks.

- **Seat adapter read-back includes the observed account.** A verified
  `synapse models apply` result requires the adapter read-back to include an
  `account_id` that matches the bound account, alongside the provider, model
  and effort. Adapters using the 0.99.72 read-back shape without `account_id`
  now produce an `unknown` result.
- **Allowance ledger sign-in verification checks the account binding.** A
  verified sign-in requires a matching vendor and an accepted account
  fingerprint. The ledger excludes sign-in readings observed or recorded
  after the report's cutoff.
- **Client and agent-host CI uses Node.js 26.14.0.** The JavaScript, VS Code
  and cockpit client checks, agent-host tests and interop use this version.
  Rebuilding the vendored cockpit assets also requires this exact version.

### Fixed

- **Pending allowance notices survive a hub disconnect.** The notifier stops
  claiming new notices when the socket closes, so unattempted notices remain
  eligible for later delivery.
- **Spend ledger retries a contended WAL transition.** When SQLite reports
  `SQLITE_BUSY` while enabling WAL, the ledger retries within the existing
  timeout.
- **Suppressed seat-model refusals survive a journal reopen.** The owner-local
  journal keeps the count of rate-limited refusals across reopen. The next
  recorded refusal includes the previous window's suppressed count.

- The Fortis Studio logo in the README resolved to `AGPL-3.0-or-later`,
  although `LicenseRef-Owner-Supplied-Emblem` names it. It now joins the
  owner-mark annotation in `REUSE.toml`, as in the other ANULUM repositories.
- The black ANULUM company logo kept in the assets
  (`docs/assets/anulum_logo_company.jpg`) also resolved to `AGPL-3.0-or-later`.
  It is an owner mark as well, so it joins the same annotation, and the licence
  pin test now covers it.

### Documentation

- The release notes document the account read-back migration for seat adapters
  and the local permissions required to see allowance history in the Cockpit.

### Repository hygiene

- Refresh the Cockpit build and test dependencies, including Playwright
  1.65.2, Vite 8.4.1, the React Vite plugin 6.3.1 and user-event 14.6.14.
  Regenerate the packaged notices, including the upstream licence text
  added by Vite, and update the GitHub App development lock to Docutils 0.23.1.
- Keep the hosted Windows test list sorted, verify host-session test
  readiness after exec, and handle late proxy failures in the Cockpit
  browser test harness without sending a second set of headers.

## [0.99.72] - 2026-12-04

Core 0.99.72 routes work by model and allowance. A sourced model catalogue, allowance readings that start no turn,
an owner-local allowance ledger with reset and lapse notices, task-class recommendations and a granted model change
for an idle seat let an owner choose and apply models against real headroom. Readings now carry a keyed fingerprint of
the vendor account they were signed in to, so an owner with several accounts per vendor, signed in differently on
different machines, has each reading counted on the right account. Local guardrails check and sanitise text offline,
and a recorded passing verdict can gate workflow assignment. Signed MCP registries are inspected with authenticated
key rotation. Claude Code plugin files are owner-only from creation, operation grants need finite expiries, and
`synapse label`, the seat holder and the workflow pin check are fixed.

### Security

- **Claude Code plugin files are private from creation.** Core versions
  `v0.99.27` through `v0.99.71` created `hooks/` with mode `0775` and
  `hooks/hooks.json` and `.mcp.json` with mode `0664` when the installer
  ran under umask `0002`. On shared-group hosts, those modes gave group members
  write access to command configuration. The fix in `6ca50fcd` makes new
  managed directories `0700` and files `0600`. Upgrade or reinstall plugins
  installed under umask `0002`. For manual repair, set the managed plugin
  directories to `0700` and their files to `0600` after verifying their contents.

- **Operation grants require finite numeric expiries.** Core versions
  `v0.99.40` through `v0.99.71` accepted non-finite or boolean expiry values
  in the local operator grants used by catalogue operations. Grant files now
  refuse missing expiries, `null`, booleans, strings, non-finite values, and
  numbers outside the finite timestamp range. The allowance clock operation
  also requires an explicit grant for its qualified adapter component.
  Component wildcard grants still apply to regular catalogue operations.

- **Development tooling takes minimatch 11.0.10 (`clients/vscode`,
  `integrations/pi`, `tools/sync_pi_dependency_pins.py`, `docs/pi.md`).**
  `GHSA-3924-r96c-gp9w` (low), published on 2026-12-04, lets a crafted key
  bypass the cache-key weighting of minimatch's shared matcher cache in 11.0.6
  through 11.0.9. The VS Code client's `overrides` and lock move from 11.0.8 to
  11.0.10. For the Pi integration, the override, the outer-lock entry with the
  registry's SHA-512, the reviewed pin and its test move as well. Neither
  package ships in the Python wheel, and the copies embedded in Pi's own
  bundle change only with an upstream Pi release.

### Added

- Signed MCP registry inspection with authenticated key rotation, retained verified generations and fork detection.

- **A sourced model catalogue for participant routing (`src/synapse_channel/cli_models.py`, `src/synapse_channel/participants/provider_route.py`).** `synapse models catalog verify|import|show` checks dated provider and model price quotes and installs them in the owner's catalogue. Capabilities declared in saved vendor lists are merged, and the participant router applies exact provider and model quotes. An expired quote is refused. The explicit boundary for metered use is unchanged.

- **Subscription allowance readings that start no turn (`src/synapse_channel/participants/allowance.py`, `src/synapse_channel/participants/allowance_read.py`, `src/synapse_channel/cli_model_budget.py`).** `synapse models budget codex|agy|grok|claude-statusline --account LABEL --seat SEAT` reports plan usage through each tool's own read interface, or normalises saved Claude Code status-line and event data with its original observation time. Missing data stays `unknown`. This includes plan output from a tool whose format is not verified.

- **An owner-local allowance ledger that constrains routing (`src/synapse_channel/core/allowance_ledger.py`, `src/synapse_channel/core/allowance_snapshot.py`, `src/synapse_channel/core/allowance_history.py`, `src/synapse_channel/core/allowance_account.py`, `src/synapse_channel/cli_allowances.py`).**
  - `synapse entitlements import-allowance`, `show-allowances` and `export-allowances` keep collector readings in the owner-only entitlement ledger. Each reading is bound to an account, a seat and a host. Replays are idempotent, and readings keep their bucket-to-model mappings and durable reset evidence.
  - Account and model ceilings apply after the existing route checks.
  - The lowest headroom holds until an effective reset is journalled. Reset detection allows 120 seconds of clock skew around the previous reset and around a configured weekly anchor.
  - Imported percentages only constrain routing and carry no spending authority.
  - See [the entitlements guide](docs/entitlements.md#import-subscription-allowance-observations).

- **Allowance readings name the vendor account they were signed in to (`src/synapse_channel/core/allowance_fingerprint.py`, `src/synapse_channel/participants/allowance_identity.py`, `src/synapse_channel/core/allowance_ledger.py`).**
  - An owner can hold several accounts with one vendor and be signed in to different ones on different machines.
  - Snapshot schema `synapse.allowance-snapshot.v2` adds `account_fingerprint`: an HMAC-SHA256, under an owner key, of the signed-in account's stable non-secret identifiers. For Claude readers this is the account and organisation UUID from the configuration directory in use; for Codex, the app-server's account read. Otherwise `fingerprint_reason` says why there is none. Agy and Grok report `identity_unsupported`.
  - `synapse entitlements fingerprint-key init|digest` creates the owner-only key and prints a digest for comparing machines.
  - An account binding lists the fingerprints it accepts, and can require one. A listed fingerprint places a reading on its account whatever label the collector used; another fingerprint is refused with `allowance_account_mismatch`.
  - `import-allowance --auto` picks the single account that accepts the reading's fingerprint.
  - Version 1 snapshots stay valid as unverified readings.
  - Allowance reports list each fingerprinted account's verified `sign_ins` per host and seat, and mark each history reading as `counted` or not under the current binding. First-use clock starts read only counted readings.
  - `synapse models apply` to a seat of a fingerprinted account requires a verified sign-in of that seat from the last ten minutes. It refuses a seat with a newer verified sign-in on another account.

- **Notices of allowance resets and approaching lapses (`src/synapse_channel/core/allowance_alerts.py`, `src/synapse_channel/allowance_alert_delivery.py`, `src/synapse_channel/cli_allowance_alerts.py`).** `synapse entitlements notify-allowances --file CONFIG` previews the notices for early resets and for windows about to lapse; `--send` delivers them. Each notice carries its evidence time and the account's ordered work plan. Delivery needs a hub that advertises private directed messages and accepts the standard hub token sources. Attempts are kept in a separate owner-only receipt store and are never replayed.

- **Opt-in first-use allowance clock starts (`src/synapse_channel/core/allowance_clock.py`, `src/synapse_channel/operations/allowance_clock.py`, `src/synapse_channel/cli_ops_allowance.py`).** This applies to an account whose allowance window starts with its first request. The owner can bind one exact host, seat and bucket that may start that window. A start requires all of:
  - an explicit dormant observation;
  - a current grant for the qualified adapter component;
  - an idle reservation.

  One attempt is journalled before dispatch, and an uncertain outcome is kept, not replayed. Competing account bindings and newer observations for the seat are refused. The feature is off by default; qualification of the live transport is still pending.

- **Model recommendation and escalation for reviewed task classes (`src/synapse_channel/participants/routing_policy.py`, `src/synapse_channel/participants/routing_pace.py`, `src/synapse_channel/cli_model_routing.py`).**
  - `synapse models recommend --class CLASS --author-vendor VENDOR --risk LEVEL` reads the local owner policy and allowance evidence. It returns a model or a registered runner (exit 0), or reports that no model qualifies (exit 3). JSON output uses `synapse.model-recommendation.v1`.
  - `synapse models escalate` records one explicit choice of another eligible model in the owner-local journal.
  - Neither command dispatches a turn.

- **Applying a granted model choice to one idle seat (`src/synapse_channel/operations/seat_model_apply.py`, `src/synapse_channel/cli_model_apply.py`).**
  - `synapse models apply --seat REF --class CLASS --author-vendor VENDOR --grants FILE` recomputes the recommendation from current owner policy.
  - It requires a current grant naming the exact seat reference with the `operation-execute` and `seat.model.apply` permissions. The grant is checked before the ledger or journal is read.
  - Every allowance bucket covering the chosen model needs an observation from the last ten minutes.
  - A seat in an unknown state is held until `synapse models resolve-unknown` settles it.

- **Local guardrails (`src/synapse_channel/guardrail_policy.py`, `src/synapse_channel/guardrail_rules.py`, `src/synapse_channel/guardrail_regex.py`, `src/synapse_channel/guardrail_pii.py`, `src/synapse_channel/guardrail_scan.py`, `src/synapse_channel/cli_guardrail.py`, `docs/guardrails.md`).**
  - `synapse guardrail check|sanitize|explain` evaluates text offline under an owner-only policy.
  - Policy checks: keywords; regular expressions; URL allowlists; secret shapes; and personal data (e-mail, phone, card with Luhn, IBAN with MOD97-10, IP).
  - Regular expressions are refused when they contain nested variable repeats, and the rest run in an isolated interpreter with a two-second deadline.
  - Input is normalised and bounded to 1 MiB. A policy can fail closed on any evaluation error.

- **Recorded guardrail verdicts gate workflow assignment (`src/synapse_channel/core/guardrail_record.py`, `src/synapse_channel/core/handlers/guardrail.py`, `src/synapse_channel/core/workflow_driver.py`, `src/synapse_channel/mcp/guardrail_registration.py`).**
  - `synapse guardrail check --record --task ID` waits until the hub acknowledges a durable verdict. This uses the new `guardrail_record` and `guardrail_receipt` messages and needs the `evidence` grant for `guardrail`.
  - A workflow step with `"requires": {"guardrail": "pass"}` is assigned only when the task's latest recorded verdict passes. The verdict must match the artifact digest from the run's evidence file, and the policy digest when the step names one.
  - The local MCP server offers the same check as `synapse_guardrail_check`. That tool can record a content-free verdict, and the hub does not keep the checked text.

### Changed

- **Cockpit build dependencies and packaged assets are refreshed (`clients/cockpit/`).** The pinned Cockpit toolchain is updated and the shipped bundle regenerated. The TypeScript client and the Python wheel ship the same assets. The accessibility checks run as three bounded browser scenarios.

- **The GitHub App's development lock takes coverage 7.18.0 and cyclonedx-python-lib 11.14.0 and locks Core 0.99.71 (`integrations/github-app/`).** Every other pin is unchanged.

### Fixed

- **The workflow action-pin check fails closed on forged and unread shapes (`tools/check_workflow_pins.py`).** The following inputs used to pass without a finding, and each is now a finding:
  - an action named in another letter case, such as `Actions/Checkout`, which GitHub still resolves and which kept its credentials;
  - a job named `on`, `off`, `yes` or `no`, which YAML 1.1 reads as a boolean;
  - a reference with two at signs, an empty repository path, or a digest in place of a commit;
  - a job, container or service whose shape could not be read;
  - a file that is not UTF-8, which used to stop the check with an exception.

- **`synapse label` labels only its own session (`src/synapse_channel/terminal_label_tmux.py`, `src/synapse_channel/cli_label.py`).** Without an explicit `--session`, the command asked tmux for the session with no target. Run from `run-shell`, a hook or a detached job, tmux answered with its most recently used session, and the command labelled another seat's terminal. The session is now read only through the caller's own pane (`TMUX_PANE`). Inside tmux, a missing, malformed or unknown pane, or a tmux that cannot run, raises the new `OwnSessionError` (`terminal_label_own_session`), and the command exits 1 without labelling anything. Outside tmux the command still does nothing and exits 0.
- **The seat holder's wait for its agent's fence is bounded and cancellation-safe (`src/synapse_channel/seat_hold.py`, `src/synapse_channel/seat_fence.py`).** The fence's report is read by the event loop from the pipe instead of a worker thread, so a timeout no longer closes a descriptor that a thread may still be reading. A holder cancelled while it waits kills and reaps the fence's process group instead of leaving it running. A fence that reports anything but a start and keeps running is given two seconds to exit and then killed, where the holder used to wait for it without limit. The fence now sets the parent-death signal and checks the holder before it takes the terminal. A holder cancelled during that two-second grace also kills and reaps the fence, and a report pipe the event loop refuses is closed at once.

- **`synapse seat-hold` no longer runs the holder's fork handlers in the agent's child (`src/synapse_channel/seat_hold.py`, `src/synapse_channel/seat_fence.py`, `docs/cli.md`).** The agent was started with `preexec_fn`, so the fork ran every fork handler a library had registered in the holder's process; a process that had used gRPC could abort the agent's child before it executed (exit 134 instead of the agent's start). The parent-death signal, the terminal hand-over and the check that the holder is still the parent now run in a short fence step started by path in an isolated interpreter, which then becomes the agent by `exec`; the holder starts it without `preexec_fn` and in its own process group. The fence reports through a pipe that closes on `exec`, so a refusal, an agent command that cannot be executed, a fence that ends without a report or one that does not report within ten seconds is a failed start (exit 70, marker `failed`). The shipped `synapse seat-hold` command does not load gRPC; the change protects holders embedded in a process that does, and the test suite.

### Documentation

- **The README shows the PROTOSCIENCE and ANULUM logos (`README.md`, `docs/assets/`).** The logo block now leads with PROTOSCIENCE and uses the three-"aaa" ANULUM logo at fixed heights, and `docs/assets/brand/` carries the owner brand kit as byte-identical copies.

- **SYNAPSE CHANNEL is presented as mission-critical coordination for AI agent fleets (`README.md`, `docs/index.md`, `docs/mission-critical.md`, `docs/why-synapse.md`, `docs/use-cases.md`, `docs/readme/`, `mkdocs.yml`, `pyproject.toml`, `server.json`).** The new page says what mission-critical means here — work where a wrong, unauthorised or unexplainable agent action is expensive, not uptime — who it is for, the five properties with links to the pages that document them, the strict `--secure` preset, what SYNAPSE CHANNEL does not claim (no failover cluster, no containment of hostile agents, no certification), and when you do not need it. The package and MCP server descriptions and the README headline follow.

### Repository hygiene

- **The coverage gate equals the measured coverage (`pyproject.toml`, `.github/workflows/ci.yml`, `tools/ci_shard_artifacts.py`, `docs/coverage-debt.md`).** The gate moves from 99.36 % to 99.74 %, the complete hosted report of `ci` run 47431986283 rounded down, and only rises from here. `docs/coverage-debt.md` lists the 99 files still below 100 % with their missing lines and branches, and each release updates it.

- **CI runs eight Linux test shards per interpreter (`.github/workflows/ci.yml`).** The four shards took 30 to 33 minutes each and set the critical path; eight duration-balanced shards against a 600-second target replace them.

- **The allowance and guardrail tests close every SQLite connection they open (`tests/test_allowance_alert_receipts.py`, `tests/test_allowance_alerts.py`, `tests/test_allowance_ledger.py`, `tests/test_guardrail_record_hub.py`).** Twelve helpers used `with sqlite3.connect(...)`, which commits but never closes. Python 3.13 reports the unclosed database, and the hosted 3.13 shards failed in these and in later tests that collected the leaked connections.

## [0.99.71] - 2026-12-03

Core 0.99.71 gives every Claude Code and Codex session its own hub name, and the Claude plugin can bind its bridge and
claim hook to the session, so several sessions of one client on a host no longer share an identity or a claim. Fleet
consumes new public federation capability modules, a workflow pin check and a relay confidentiality marker join the
tooling, and Antigravity CLI gets a native live-claim guard. The shared-spend ledger, cross-hub claim and message
forwarding, signed-event project scope, headless participant options and the standing multi-hub watch are hardened.
A locked store now reports a busy error rather than a key hint, long retry sequences no longer overflow, `synapse
doctor` reads the active Claude profile, and the public multi-hub view moves to `public-v3` while every released view
stays available by version. Where an existing setup must act, its entry below says so.

### Security

- **The shared-spend ledger and its grant check close four further gaps that an independent re-review found.**
  Spend enforcement stays off.
  - A hub that does not own a pool, such as a standby holding a copy before it fails over, refuses a peer's
    reservation or settlement without writing anything. Before, the refusal was recorded: the copy no longer
    matched the checkpoint the signed revocation names, so the fail-over was refused, and the stored refusal
    answered every retry with the same usage reference or key after the take-over.
  - `usable_grant` fails closed when two verified revocations of the latest revoked epoch name different new
    owners. Before, the first in iteration order decided, so peers holding the same revocations in another
    order could accept different owners.
  - `SpendLedger.query` keeps no cached state for a pool that is not configured, as `status`, `reserve` and
    `settle` already did, so invented pool ids no longer grow the owner's memory.
  - `verify_owner_revocation` decodes a trusted key as strict base64. Before, characters outside the alphabet
    were dropped and the key still verified.

- **Development tooling moves off minimatch 11.0.3 and ws below 8.23.0 (`clients/vscode`, `integrations/pi`, `tools/sync_pi_dependency_pins.py`, `docs/pi.md`).**
  - Three minimatch advisories (`GHSA-cf2h-pxjq-68xw` high, `GHSA-c859-jr93-m5j4` moderate, `GHSA-hqmv-qgp3-jx75` moderate; all fixed in 11.0.8) and one ws advisory (`GHSA-37g9-w4hg-h9qr` high, unbounded automatic pong responses; fixed in 8.23.0) flagged both `clients/vscode` and `integrations/pi`.
  - `clients/vscode` moves to `minimatch` 11.0.8 (with `@isaacs/nonrecursive-glob-match` 1.1.0) and `ws` 8.23.0 in `package.json` and `package-lock.json`.
  - `integrations/pi` stays on `@earendil-works/pi-coding-agent` 0.87.1 (latest upstream 1.7.0 still pins `minimatch` 11.0.3); its `overrides`, outer lock, and `tools/sync_pi_dependency_pins.py` move `minimatch` to 11.0.8 (`@isaacs/nonrecursive-glob-match` 1.1.0) and add a digest-verified `ws` 8.23.0 pin contract with the 2 MiB bound. Neither package ships in the Python wheel.

- **The shared-spend ledger and its grant check close six holes that an independent review found.** Spend
  enforcement stays off.
  - `usable_grant` refuses a grant without a valid pool id or with an epoch below 1. Two new keyword arguments
    bind a grant: `expected_pool_id` refuses another pool, and `owner_hub_id` refuses an answer from an owner
    that the latest verified revocation of the pool has replaced.
  - A fail-over validates the next epoch's configuration before it writes anything. A revocation whose cause
    was too long to record as `failover: <cause>` used to be committed, after which the ledger could not be
    read. `sign_owner_revocation` now caps the cause at `MAX_SIGNED_CAUSE` (490) characters and requires a
    plain-token key id.
  - A reservation for an unknown pool or from a caller the pool does not grant, and a settlement of a
    reservation the caller does not hold, write nothing: no refusal event, no stored answer and no cached
    state. Before, a peer could change another pool's chain digest, which invalidated a prepared fail-over
    checkpoint, and could grow the ledger with invented pools. These refusals no longer appear in `audit`.
  - The unit, billing surface, account and tax basis cannot change once the pool has granted a reservation,
    in any window. Before, a change made after the reservations closed summed two currencies in one window.
  - A seal no longer releases a reservation with recorded usage or an open overrun. A fenced or replaced owner
    refuses settlements, audited as `epoch_revoked` or `not_owner`; the new owner settles the old epoch's
    grants.
  - `verify_owner_revocation` raises `SpendEpochError` for trusted keys that are not a mapping of base64 text,
    instead of `AttributeError` or `TypeError`.
  - **Upgrade:** to change a pool's unit, billing surface, account or tax basis after a grant, configure a new
    pool. A revocation that an older release signed with a cause over 490 characters is refused at fail-over;
    sign it again with a shorter cause.

- **Cross-hub claim forwarding verifies verdict correlation and allowlists relayed grant fields (`core/multihub_claim_forwarding.py`, `docs/coordination-spec.md`).**
  - `ClaimForwarding.forward` now checks that the returned `ClaimForwardResult` matches the forwarded `task_id`, `namespace`, and `owner_hub_id`, verifies embedded grant `task_id` and `owner` consistency, and filters relayed grant keys through `ALLOWED_CLAIM_GRANT_FIELDS` before building the local system frame, failing closed instead of relaying spoofed envelope fields or crashing on colliding keyword arguments.

- **Inbound cross-hub message forwarding authorises the peer and target namespace before reading the forward ledger or looking up an operation key (`core/handlers/message_forward.py`, `docs/protocol.md`).**
  - A revoked or ungranted peer now receives `peer_not_authorised` or `namespace_not_granted` instead of a replayed `duplicate`, `forward_id_conflict`, or `unknown_request`, and pre-auth refusals are not recorded in the forward ledger.
  - For `delivery_status` and `delivery_cancel`, an operation key whose target namespace is not granted to a connection-authorised peer now returns `unknown_request` with the same detail as a missing key, closing the cross-namespace existence oracle on deterministic operation keys.

- **Standing multi-hub watch isolates malformed wire frames and events per poll without crashing or false-quarantining (`core/multihub_transport.py`, `core/multihub_wire.py`, `core/multihub_follower.py`, `docs/multi-hub-sync.md`).**
  - A non-UTF-8 binary wire frame now maps to `MultiHubFetchError`, and `decode_stored_event` refuses empty `kind`, lone UTF-16 surrogates in `kind` or payload keys/strings, and non-finite floats as `MultiHubWireError`; `MultiHubFollower.poll` maps `validate_content_bound_batch` `ValueError` rejections to `MultiHubIntegrityError`.
  - Each malformed poll fails closed with the peer's cursor unadvanced and the last successful observation preserved, while `MultiHubWatch` keeps polling and quarantines a peer only when equivocation is proven.

- **Headless participants reject CLI option injection and prevent untrusted remote model overrides (`participants/headless_*.py`, `participants/turn_responder.py`, `docs/pi.md`, `docs/opencode.md`).**
  - Added `CliOptionRefused`, `validate_cli_flag_value`, and `HeadlessExecutionKernel.run_built_turn` to reject leading `-`, control characters, and disallowed whitespace in CLI option values (`model`, `resume_session`, `attach`, and mode/sandbox flags) across all headless drivers, catching only `CliOptionRefused` so unrelated internal `ValueError` messages never leak to remote callers and returning a typed error `TurnResult` without spawning a subprocess.
  - Positional prompt drivers (`headless_codex`, `headless_opencode`, `headless_ollama`) now insert `--` before dash-prefixed prompts; flag-bound prompt drivers (`headless_claude`, `headless_agy`, `headless_gemini`, `headless_grok`, `headless_kimi`) bind dash-prefixed prompts with `--` or `=` / attached short-option syntax, and `headless_claude` (`--append-system-prompt`) and `headless_grok` (`--rules`) bind dash-prefixed bus context with `=` so neither prompts nor context can be parsed as CLI flags.
  - `PiParticipant` now refuses remote `request.model` overrides when a model is pinned and validates `model` before launching `pi`; `TurnResponder` strips `request.model` from untrusted remote bus frames before calling its inner participant.

- **Signed-event verification enforces sender-derived project scope without breaking ordinary frames or sender-only keys (`core/hub_frame_gates.py`, `core/message_auth.py`, `docs/signed-events-mtls.md`).**
  - `HubFrameGates.verify_per_message_auth` no longer passes the untrusted caller-supplied `data["project"]` as `required_project`; it delegates to `verify_event_signature`, which derives the effective project from `project_of(required_sender)` for namespace-qualified senders.
  - For namespace-qualified senders (`PROJECT/seat`), ordinary signed frames without a `project` field remain accepted when `key.projects` is empty or contains the sender's namespace, frames naming the sender's own namespace remain accepted on sender-only keys, and frames naming a foreign `project` or signed with a key whose `projects` excludes the sender's namespace are refused with `project_scope_mismatch`.
  - For bare senders without a namespace prefix, `verify_event_signature` fails closed with `project_scope_mismatch` whenever `key.projects` is non-empty and `frame["project"]` is omitted or not allowed, or when a sender-only key carries a non-empty `frame["project"]`.

### Added

- **Workflow pin check (`tools/check_workflow_pins.py`).** A directory of
  workflow files must pin every remote action and reusable workflow to a
  40-character commit, and every container and service image to a sha256
  digest. A checkout step must not persist credentials unless that job is
  named with a reason. A local `./` reference stays accepted.

- **Relay confidentiality marker.** A mirrored relay line names
  `confidentiality` as `public`, `directed_private`, or `channel_private`.
  A reader must not promote a non-public line into shared visibility. An
  older line without the field still decodes. `--private-directed-messages`
  narrows live fan-out only and does not isolate tenants; separate hubs are
  required for that. A signing key's `not_before` and `not_after` are a
  pre-compromise time watermark beside boolean revocation.

- **Native `PreToolUse` live-claim guard for Antigravity CLI (`synapse adapters agy-claim-hook`, `agy_claim_guard.py`, `cli_agy_claim_hook.py`).**
  Guards `write_file` (`toolCall.args.Path`), `edit_file` (`toolCall.args.Path`, permitting a `.synapse-symbol`
  claim for its physical source file), and `run_command` (`toolCall.args.CommandLine`, requiring a
  whole-worktree claim without parsing command text) against live Synapse claims. On guard pass, the hook
  prints `{"decision": "ask"}` so Antigravity CLI defers to its ordinary permission flow instead of
  auto-approving with `"allow"` while satisfying the required `PreToolUse` `decision` field; every denial or handled failure emits
  `{"decision": "deny", "reason": ...}` on exit zero. `--print-config` emits a read-only, token-safe
  `hooks.json` fragment with timeout in seconds, and `synapse adapters mutation-status` now inspects
  `~/.gemini/config/hooks.json` and `.agents/hooks.json` for `agy-claim-hook`.

- **Public federation capability modules for Fleet consumers.** Core adds a
  shared models module and 11 capability modules. The federation facade keeps
  every existing export and its object identity. The capability manifest lists
  the 119 available capability exports.

- **`synapse mcp --native-client claude` gives each Claude Code session its own hub name.** Claude Code
  supplies `CLAUDE_CODE_SESSION_ID` to the MCP child, and Synapse appends that canonical UUID to the explicit
  `--name` and `--role` prefixes, as it already does for Grok's `GROK_SESSION_ID`. Two Claude Code sessions on
  one host no longer share a fixed name, where the second server was refused with a name conflict and kept
  reconnecting. Each client is read only from its own variable.

- **`synapse mcp --name-suffix <s>` gives each Codex seat its own bridge name.** Codex passes no session
  identifier to its MCP child and passes `args` verbatim, so a fixed `--name` was shared by every Codex
  session on a host. With `env_vars = ["SYN_PROJECT", "SYN_IDENTITY"]` forwarded, the bridge registers as
  `<SYN_IDENTITY>-<s>`. A malformed suffix, a missing or disagreeing pair, `--name`, `--native-client`
  and the HTTPS transport are refused before any hub connection.

- Universal receipts now cover denied claim sets, refused cell federation,
  and failed-closed operations. They expose the corresponding SHA-256
  digests and closed reason codes. Raw members, cell names, operation ids
  and free-form reasons stay outside the receipt feed.

- **Well-formed spend requests that a hub refuses without writing anything stay observable.** A request for
  an unknown pool, one from a caller the pool does not grant, a settlement of a reservation the caller does not
  hold, and a reservation or settlement sent to a hub that does not own the pool leave no ledger row, so the hub
  counts them in memory, under four fixed reasons and never per pool or caller. A malformed request is refused
  before any pool is read and is not counted. `/metrics` serves `synapse_spend_unrecorded_<reason>_total`,
  `/health` serves `spend_unrecorded_refusals`, and `SpendLedger.unrecorded_refusals()` returns the totals. The
  hub logs at most one warning per reason per minute, with the count since the last line and the latest caller
  quoted. The counts reset when the hub restarts, and `synapse spend status` does not show them.

- **`run_root` commits a projected view of the log while the store streams (`core/merkle.py`).** It takes an
  optional `view`, a projection applied to each event before it is hashed. With `view=public_event_view` the root
  over the public multi-hub view is built in bounded memory instead of from the whole log held in memory. The view
  must return each event with its own `seq`; one that changes it is refused with `ValueError`.

- **Every released public multi-hub view stays available, frozen, by version.** `public_event_view(event, *,
  version=...)` applies any of `PUBLIC_VIEW_VERSIONS` (`public-v2`, `public-v3`), and an unknown version raises
  `ValueError`. Both names are exported from `synapse_channel.federation_api`, whose surface is now 151.
  `tests/fixtures/released_public_views.json` records each released table, so a released view is never edited again.
  `is_withheld` recognises the stub of every released view.

- **The durable event kinds are append-only, and a test guards it** (INV-RR-5 in `docs/coordination-spec.md`).
  `tests/test_event_kind_append_only.py` fails when a recorded `EventKind` is removed, renamed or given another value,
  and when a new kind is not appended to the record (`tests/fixtures/released_event_kinds.json`, complete at 0.99.70).
  The `EventKind` docstring states the rule: a kind that is no longer written is deprecated by keeping it.
  The published conformance registry links this guarantee to the journal definitions and regression test.

- **`synapse claude-plugin install --native-session` binds the MCP bridge and the claim hook to each Claude Code session** (`claude_plugin_install.py`, `claude_plugin_recipe.py`, `cli_claude_plugin.py`, `claude_claim_guard.py`, `cli_claude_claim_hook.py`). Every session gets its own hub identity, inbox cursor and claims; the hook allows a session's own claims and refuses another session's for `Edit`, `Write` and `Bash`. Without the flag a fresh install is byte-identical to the fixed recipe, and an upgrade keeps the recognised mode of an installation the plugin owns.

### Changed

- **The public multi-hub view is now `public-v3`: `delivery_receipt_immediate` also serves `dead_lettered`**, so a
  mirror's fleet health can count dead letters again (`docs/multi-hub-sync.md`, with a table of every served field).
  - The flag adds one bit to an undelivered receipt: that the message was directed. The target, the recipients and
    the reason stay in the owner's journal.
  - Withheld kinds now arrive as `{"_withheld": "public-v3"}`.
  - **Upgrade note.** A follower that predates `public-v3` applies its own view, so it reads a `public-v3` owner
    exactly as it read a `public-v2` owner, without the new field. Upgrading followers before owners does not cover a
    view that grows, though: a follower that keeps rows durably must compare a row it reads again under the view it
    stored that row under, which `public_event_view(event, version=...)` provides.

- CI publishes one duration-based test plan per lane before execution. Workers verify their assigned
  modules and report JUnit timings for the next qualified main run, with a median estimate for new
  modules and an advisory when a projected shard exceeds its target.

- **The host-lure regression test names no reviewed repository.** `tests/test_vendor_host_inspection.py` now builds its
  lure-shaped hosts from synthetic owner/repository names. It exercises the same refusals and kills the same mutants of the
  lure inspection as before.

- **The vendor discovery baseline is replaced from the authenticated workflow scan of 2026-12-01
  (`integrations/vendor-discovery/catalog.json`, `integrations/vendor-discovery/sources.json`,
  `docs/vendor-discovery.md`).** The public baseline now holds 913 unreviewed signals, 582 MCP and 331 provider; the
  183 GitHub host candidates stay in the owner-private review record. No candidate is admitted.
  - **Limits, stated.** One run inspects at most 40 host trees and checks at most 25 new MCP repository URLs, so the
    inspection is partial by design: 40 of 183 hosts were inspected. The baseline records no repository
    reachability, so a fuller check later shows as a changed entry.
  - **Guard.** The policy test now refuses any host row in the public catalogue, and any host candidate key in the
    discovery guide or this changelog.

- **The weekly vendor discovery run keeps its report and proposed catalog as seven-day artifacts again
  (`.github/workflows/vendor-discovery.yml`).** The upload was removed on 2026-09-23 so that unreviewed host
  candidates were not published. The owner has reversed that decision, because without the files a review has no
  authenticated scan to build on, and the documentation still described them.
  - **Upload.** The step runs even when the strict check refuses and fails when the run wrote neither file. It
    uses the same pinned upload reference as every other workflow.
  - **Caution.** The files hold unreviewed candidates, and host candidates from a GitHub search can include
    download lures, so a reviewer reads them as untrusted data. An unreviewed host name still never enters the
    public baseline.

### Fixed

- A bare project presence holder (`<project>-presence`) now resolves to `<project>` in both
  `MailboxCustodians.custodian_for` (`core/mailbox_custodians.py`) and `mailbox_project`
  (`core/role_mailbox.py`). An explicit `<project>-presence` entry still takes precedence,
  followed by the project custodian entry and `*`, so a project custodian can close or hand
  over its presence holder's mailbox and project-scoped orphan/drain queries include dormant
  presence holders while leaving live ones active. Malformed `role:<project>-presence` keys,
  bare `-presence`, whitespace-padded prefixes, wildcard `*-presence`, and chained
  `-presence-presence` names do not match a project entry, and ACL identity namespace
  resolution (`core/identity_namespace.project_of`) is unchanged.

- **Grok pane wakes read only the live composer for staging, settle on visible turn start or unobserved idle composer, cap submit retries at one with status visibility and recovery, and record text-free pane classification (`agent_pane_state.py`, `agent_tmux.py`, `agent_tmux_registry.py`, `agent_tmux_types.py`, `cli_agent_tmux.py`, `pane_wake.py`, `docs/api.md`).**
  - `screen_is_safe_for_submit` and `_grok_composer_holds_only` now read only Grok's live composer (after the last `Worked for` turn end), so an earlier finished wake above `Worked for` or a submitted user turn above an empty composer never counts as a staged hint.
  - `staged_wake_was_consumed` settles a Grok wake only when the live region shows either the running-turn footer with the composer no longer holding the hint or the hint rendered as a non-boxed user turn above an empty composer; on a later staged probe where the hint is absent from an idle empty composer with no observable turn start, `pane_wake` clears the stage with closed outcome `unobserved` and zero keystrokes so the seat never blocks permanently.
  - When Enter leaves a staged Grok hint alone in the live composer after `submit_delay`, `inject_wake` sends Enter at most once more and persists `submit_retried` so a stuck wake is never submitted a third time (`retry-exhausted`); `synapse agent-tmux status` surfaces `last wake outcome` and `submit retried`, and pressing Enter or clearing the composer in the pane allows the next wake probe to settle (`consumed` or `unobserved`) and clear the retry state.
  - Each wake step records closed-vocabulary pane classification fields (`last_pane_state`, `last_wake_step`, `last_wake_outcome`, `submit_retried`, `last_submit_retried`) in the local wake registry while refusing arbitrary screen text.

- Identity-pin refusals (`core/hub_identity_gate.py`) now log both the pinned key id and the
  presented `signature.key_id` (`presented_key=...`, or `none` when absent, bounded to 64
  characters with terminal controls and whitespace escaped and a literal backslash doubled,
  so the rendering is one-to-one). When the presented key differs
  from the pin, the refusal error also names the presented key id and points operators to check
  whether `XDG_DATA_HOME` selects another machine key alongside the governed reclaim command.

- The release-receipt binding client (`release_receipt_client.py`) reports a name the hub refuses because
  another session holds it, an authentication refusal, and a connection that ends without an answer, as
  such, instead of as a 30-second timeout or a failed connection. A refusal that arrives while the client
  is still connecting decides the outcome, whichever task finishes first.

- `synapse backup create` opens the hub database read-only (`core/backup_manifest.py`), through the same
  opener as every other reader. It no longer raises a floor-1 log to the current format floor or records
  itself as the last writer before copying. It refuses, before the destination is created or changed, a
  missing path, a FIFO or other non-regular file, an encrypted store, a store that needs a newer format,
  and a database that is not an event store. The copy is written beside the earlier backup and moved
  over it only when complete, so a failed copy keeps the earlier one. The manifest's head sequence and
  journal instance are read from the copy, and no `-wal` or `-shm` file is left beside it.

- **Abandoned-claim release rechecks live holder presence under the mutation lock and journals releases in one atomic durable batch (`core/claim_holder_presence.py`, `docs/coordination-spec.md`).**
  - `release_abandoned_claims` now evaluates live `agent_sockets` membership and the monotonic clock inside the serialized mutation callback instead of reusing pre-lock snapshots, preventing eviction of holders who reconnected while waiting on the lock.
  - Multi-claim abandoned releases are now persisted in one `store.append_batch(..., durable=True)` transaction (skipping empty writes), closing journal-vs-memory divergence on mid-batch persistence errors.

- **A2A bridge releases the correlation lock before publishing task updates and webhook deliveries (`a2a_correlation.py`, `a2a_runtime.py`, `a2a_server.py`, `docs/a2a-deployment-threat-model.md`).**
  - `A2AFrameCorrelator.handle_frame`, `A2ABridge._fail_stale_open_tasks`, and `A2ABridge.cancel_task` now persist the state transition with `publish=False` inside the correlation lock and invoke task publication and outbound webhook delivery after releasing the lock, preventing a slow or retrying webhook receiver from stalling concurrent A2A transitions.
  - `A2AFrameCorrelator.forward` now guards its pending fallback queue update under the correlation lock before releasing it prior to forwarding over the hub.

- Linux launch records report an unavailable process identity when the kernel stat record lacks its state
  or start time.

- **A locked or busy plaintext event store reports `event_store_busy` instead of a SQLCipher key hint** (`core/persistence_sqlcipher.py`, `docs/at-rest-encryption.md`). When SQLite reports a competing transaction during a plaintext open, the error carries `event_store_busy` and the engine's own cause, and Python callers read it with `synapse_channel.core.errors.error_code(exc)`. Only a file SQLite reports as not a database keeps the `--db-key-file` hint, and other SQLite errors keep their type and result code. Retry after the competing transaction finishes.

- **Long retry sequences no longer overflow the waiter's backoff** (`agent_tmux_wait.py`). The delay is scaled with `math.ldexp` and capped before jitter, so the 1,025th consecutive unavailable wait schedules another retry instead of raising.

- **`synapse doctor` and the mutation-governance status read the active Claude profile** (`cli_doctor_mcp_hosts.py`, `mutation_governance.py`, `cli_mutation_governance.py`). Both honour `CLAUDE_CONFIG_DIR` for user hooks and the plugin, while an explicit `--home` stays isolated from it.

- **The integration catalog reads an adapter's whole answer before limiting its details** (`cli_integration_catalog.py`). A valid installation under a long profile path is no longer reported as an error or a partial setup; `details` still carries at most 2,000 characters.

- **Hub socket cleanup failures are logged at debug level with the exception class** instead of being dropped silently; task cancellation still propagates (`core/hub_clients.py`).

- **Two public annotations match their documented inputs:** `sanitize_text` accepts any object it converts with `str`, and `compute_governance_metrics` accepts mixed collector records and counts only the governance event types (`client/chat_backends.py`, `core/governance_metrics.py`).

### Repository hygiene

- The structure budget checker decodes Git output as UTF-8 in the calling thread on every platform.
  An undecodable stream produces a named `baseline_unavailable` refusal, including during a history walk.
- CI shard packing attributes a JUnit case whose defining file lies outside the selected modules, such as a
  Hypothesis stateful `TestCase`, to the selected module named by its `classname`, instead of refusing the shard.

- **The VS Code client's registry link check retries transient answers** (`clients/vscode/scripts/verify-marketplace-package.mjs`). A 429, a 5xx answer or a network error is retried up to four attempts in all, 2, 4 and 6 seconds apart, and any other unsuccessful answer still fails at once. One transient 503 from the code host had failed the release package check.

- **Suppression markers fall by fixing their causes.** Source scanner markers drop from 121 to 100 and test typing exceptions from 116 to 73. Fixed SQL statements replace an interpolated export query, six headless drivers share the execution kernel's default runner, the seat waiter, the waker service and the verify command reuse existing process result types, and an architecture test pins which source modules may import `subprocess` directly. Test modules that used stand-ins now drive real loopback hubs, SDK clients, child processes and SQLite.

## [0.99.70] - 2026-12-01

Core 0.99.70 adds the coordination evidence the group's projects build on next. A claim set is
granted whole or refused whole, a stalled claim is noticed from its execution progress, and a lapsed
lease is released in the journal before the claim leaves memory. Spend reservations bind to an
operation attempt and can be released by its seal, a reservation can be verified live without a
write, result verification v2 is scoped to one attempt and refuses the operation's own actors, and a
durable settlement ledger bounds each attempt. Approvals and policy generations are signed envelopes
with Python and TypeScript vectors, a homogeneous approval batch is journalled per item, a by-hand
level raise moves one level and only a person records it, and the dashboard relays a scope stop.
Forensic evidence bundles and qualification receipts verify offline, hub backups carry a manifest
and an external witness, a hub cell is recorded once in its journal, and the systemd watchdog vouches
only for a healthy hub. HTTPS MCP serves revision 2026-07-28, outbound tool results are checked,
ledger tasks can carry a plan item, planning events have a reference reader, and remote A2A webhooks
require HTTPS by default. The first 0.99.70 writer moves a journal to store format 2, which 0.99.69
refuses: keep an offline copy of the log, taken with the hub stopped and before any 0.99.70 command
opens it. Where an existing setup must act, its entry below says so.

### Security

- **Development tooling moves off cross-spawn 7.0.6 (GHSA-ghv9-86vm-4v8m, critical: command injection on
  Windows when a batch file is spawned).** The advisory, published 2026-12-01, flags cross-spawn from 7.0.0
  below 7.1.0. Two locks carried 7.0.6: `clients/interop-mcp-ts`, through the MCP SDK, which accepts the
  fixed release, and `integrations/pi`, nested under the Pi 0.87.1 shrinkwrap, which pins 7.0.6 exactly.
  - The interop client's lock moves to 7.1.2.
  - Pi's shrinkwrap ignores overrides, so its outer lock records 7.1.2 by hand, beside the brace-expansion,
    minimatch and Undici pins. `tools/sync_pi_dependency_pins.py` gains a digest-verified cross-spawn 7.1.2
    contract.
  - The `pi` executable runs Pi's own bundle, which may embed its own copy. No lock or pin changes that
    compiled code, as `docs/pi.md` says.
  - Neither package ships in the Python wheel.

- **Remote A2A webhooks require HTTPS by default, and `/live.ndjson` stops promptly on server shutdown (`safe_webhook_transport.py`, `a2a_push.py`, `dashboard_http_live.py`, `dashboard.py`, `dashboard_start.py`).**
  - `build_safe_opener` and `WebhookDeliveryClient` now refuse remote public `http://` targets fail-closed with `INSECURE_WEBHOOK_ERROR` (`"webhook targets must use https"`) inside `_PinnedHTTPConnection.connect` immediately after `resolve_pinned_endpoints` and before any socket is opened, preventing cleartext transmission of bearer credentials or task payloads while keeping loopback/rebinding denials on `LOCAL_TARGET_ERROR` and preserving explicit opt-in via `allow_insecure_http=True` or `allow_local_targets=True`.
  - `LiveStreamBindings` gains an optional `wait_next` shutdown waiter wired by `DashboardServer` to a server stop event signaled in `close()`, so open `/live.ndjson` streams exit promptly on server shutdown instead of blocking up to the 2-second poll cadence.

### Added

- **HTTPS MCP serves protocol revision 2026-07-28, and tool lists are
  ordered by name.** The private HTTPS profile accepts that revision beside
  the handshake revisions. Any other protocol header is still refused before
  dispatch. A 2025-11-25 client still connects with the handshake. Each HTTPS
  request checks the host, the bearer and the request cap again, and a
  stateless call keeps no session. `tools/list` on stdio and on HTTPS returns
  tools in name order.

- **Outbound tool results.** A tool result is accepted when it is complete, or
  when an older server omits the result kind. A result that asks for more
  input is refused. Any other kind is refused as a tool error. The same check
  applies to each page of the tool list. A cache lifetime on that list does
  not skip the descriptor check. The client asks which protocol the server
  speaks, and uses the older greeting only when the server does not offer
  that question. A completed call records the agreed protocol.

- **Seat provenance.** An offline statement lists each commit's tree, author,
  seat and hook stamp. A commit without a seat is unattributed. A review is
  recorded only as a digest. An underscore does not hide a vendor name.
  An Agent-Model trailer is refused.

- **Changed-line mutant gate.** A tooling check runs mutants of changed
  statements in a disposable worktree. A mutant counts as killed only when
  the tests fail. A mutant that does not compile, or a run that does not
  collect tests, is invalid. A timeout is unknown. The default clock is the
  process clock, and the test command receives the same time limit. The
  checkout is left unchanged. A survivor fails the check unless an accepted
  exemption still matches that line.

- **Qualification receipts.** `synapse qualify verify` checks an evidence-bundle
  qualification receipt offline. It recomputes a wheel digest or a clean git
  tree, refuses an unsafe or unsuccessful test report, and refuses a receipt
  from one operating system as qualification of another. A qualified register
  stage needs a receipt that verifies.

- **Adapter manifests.** An adapter manifest names its protocol and is refused
  without an ISO-8601 verification date, an https verification source, and a
  lowercase 64-hex digest. The waist scanner also refuses `gen_ai.` names,
  WIMSE, Cedar, and the known protocol revision dates. A generic ISO date and
  a schema date format stay allowed.

- **Homogeneous approval batches.** A batch of open reversible approvals is
  journalled per item, or not at all. The items must share one intent
  template, one scope, one tenant and one policy generation, and the
  decision must carry a signature over their ordered digests. Each
  approval names the batch. The review dwell is measured once for the
  batch, from its latest request.

- **Dashboard scope stop.** `POST /operation/stop` relays one scope stop
  through the same hub request the socket journals. The route requires the
  dashboard capability `operation_stop`, not `task_update`. The hub's
  `operation-stop` grant stays the authority. The route keeps the origin,
  session and idempotency checks, and a full shared write window never
  refuses it.

- **A claim set is granted whole or refused whole.** One to 64 members are
  checked before any lease is written. An empty set, a repeated task, paths
  that overlap inside the set, and members that resolve to different owning
  hubs are refused. A grant is one journal row, and replay restores every
  member from that row.

- **Ledger tasks can carry an opaque plan item and the registration digest
  of the intake document (`core/plan_spine.py`, `core/ledger.py`).** The
  digest is SHA-256 of the canonical intake document when that document is
  presented. The pair is immutable once written, round-trips through replay
  and the public task view, and a task without a plan item is unchanged.
  `synapse.transaction.v1` names the registration digest, the intake
  principal, and the intake time.

- **A reference reader for `synapse.planning-event.v1`.** One planning change
  is append-only. `created` starts an item with `prev` null. Every later
  event sets `prev` to the SHA-256 of the previous event. The author's key
  signs the event. An unsigned event, a broken `prev`, and a `state_derived`
  event without a derivation are refused. Schema version 0 upcasts to
  version 1 and adds no field. The cockpit reader canonicalises each
  document itself, checks the signature and the previous digest, and
  refuses an unsigned event, a broken previous digest, and a derived
  state without a derivation.

- **Execution progress.** `synapse progress beat` accepts a step that must
  increase during one hub lifetime. The first beat after a restart re-seeds
  the step. `synapse progress sweep` journals `claim_stalled` when progress
  stops. The stall action defaults to notify and leaves the claim held.
  `release` is accepted after the 30-second startup grace, and a stall that
  began before this lifetime does not release the claim. A beat that ends
  the stall journals `claim_progress_resumed`. The beats themselves stay
  outside the event journal.

- **Sovereign hub cells.** A journal created with `synapse hub --cell ID` records
  that cell once in `store_format`. The cell is read from that record at format
  floor 2 and is never parsed back out of a service string. An assigned cell
  expects `synapse-hub:<cell_id>`. A journal with no cell is unassigned, keeps
  the service `synapse-channel`, and peers only with another unassigned journal.
  A different cell is refused and the refusal is journaled. A migration that
  writes the cell onto an existing journal is refused.

- **Hub backup and external witness.** `synapse backup create` writes a
  consistent snapshot and a SHA-256 manifest. `synapse backup verify` accepts
  that manifest and rejects a tampered one. On hub start, a reachable external
  witness with a strictly newer receipt refuses startup. When the witness
  cannot be reached, startup is allowed, `witness_unreachable` is journalled,
  and an attention item is raised.

- **Migration guard for the event counter.** A declared migration that edits
  the sequence counter, or that recreates the event table without that counter,
  is refused before its transaction starts. The store is left unchanged.

- **Hub table classification.** Every table the hub database opens, including
  the sequence counter and the receipt outbox when that family is enrolled, has
  a pinned durability class. A table with no class fails conformance. The
  attachment ledger, the receipt log, the replay index, the spend ledger, the
  app-task store and the migration bookkeeping tables keep their own pins.

- **Health-gated systemd watchdog vouching, metrics, and restart reason
  journalling (`core/systemd_notify.py`, `core/hub_server.py`,
  `core/metrics.py`, `deploy/synapse-hub.service`,
  `deploy/alerts/synapse-watchdog-deadman.yml`).** Gates `WATCHDOG=1`
  heartbeats on event-loop tick lag below 500 ms and an off-thread read-only
  SQLite journal head probe finishing within 1 s, exposes
  `synapse_event_loop_lag_seconds` and `synapse_watchdog_withheld_total` on
  `/metrics`, ships the host-free `SynapseAlertPipelineWatchdog` dead-man rule,
  adds owner-only `ExecStopPost` exit recording to `synapse-hub.service` and
  `render_hub_unit()`, and records `hub_restarted` with the prior service
  result (or `"unknown"` when absent).

- **Signed forensic evidence bundles (`core/forensic_bundle.py`,
  `cli_bundle.py`, `tools/forensic_bundle_vectors.py`,
  `clients/cockpit/src/lib/forensicBundle.ts`).** Implements the `forensic`
  profile of `synapse.evidence-bundle.v1` with contiguous `[from_seq, to_seq]`
  event ranges, RFC 6962 inclusion proofs for every disclosed event and
  withheld stub (`leaf_hash`), `authoritative` vs operator-gated `full`
  disclosure journalling `bundle_disclosed` only on success, signature-suite
  signing over the restricted RFC 8785 canonical preimage excluding
  `anchor_refs`, `synapse bundle export` / `synapse bundle verify` CLI
  subcommands, and cross-language Python and TypeScript golden vectors.

- **Durable coordination settlement ledger, ACL permissions, and bounded
  per-attempt capacity (`core/coordination_settlement.py`, `core/acl.py`,
  `core/journal.py`, `core/event_description.py`,
  `docs/coordination-settlement.md`).** Adds `operation-admit` and
  `operation-custody` ACL permissions, durable `operation_admission`,
  `operation_custody`, and `operation_fail_closed` journal events with
  describers, the seven-pair effect-then-result observation classifier,
  bounded per-operation capacity (`32 + 10·A = 72` with `A = 4` and ten
  writer-bound reserved rows per attempt), compare-and-append admission with
  at most one correction, exact-digest custody binding under unique
  `<operation_id>:<attempt_id>` scope, the shared fail-closed slot between
  hub `capacity_refusal` and strictly-later-generation `policy_invalidated`,
  and replay-derived settlement eligibility with live and restart parity.

- **Attempt-bound spend reservations and seal-based no-effect release
  (`core/spend_pool.py`, `core/spend_seal_release.py`, `core/spend_ledger.py`,
  `cli_spend.py`).** Reservations may bind a 32-hex `attempt_id` on grant
  (older grants fold `""` and fail closed). Expired unsealed reservations keep
  counting against `PoolState.outstanding()`. `SpendLedger.release_by_seal` and
  `SpendLedger.release_by_journal_seal` (exposed locally as
  `synapse spend release-by-seal`) close an unclosed reservation once and
  idempotently with `closed_by="released_no_effect"` only when a verified
  operation seal (`seal_mismatch() is None`, with or without `stop_seq`) proves
  that exact attempt can no longer have an effect, adding `released_no_effect`
  to `verify_reservation` state precedence.

- **Signed approval envelopes (`synapse.approval.v1`) and policy-generation
  announcements (`synapse.policy-generation.v1`)
  (`core/approval_envelope.py`, `docs/contracts/waist/`,
  `clients/cockpit/src/lib/approvalEnvelope.ts`).** Adds canonical signing and
  verification under the narrow-waist signature suite (`ed25519` and
  `ed25519+ml-dsa-65/v1`), domain-separated WebAuthn challenge verification
  against hub-rendered bytes, single-use consumption over
  `(subject_digest, key_id, nonce)` triples, M-of-N distinct key and distinct
  identity counting, monotonic policy-generation tracking with fork-alarm
  refusal, and cross-language Python and TypeScript golden vectors
  (`tests/fixtures/waist/approval_v1_vectors.json`,
  `tools/approval_v1_vectors.py`).

- **Attempt-scoped result verification `synapse.result-verification.v2` and
  non-actor verifier enforcement (`core/result_verification_record.py`,
  `core/operation_attempt_ledger.py`, `core/operation_records.py`,
  `core/operation_report.py`, `cli_operation.py`, `cli_verify_result.py`).**
  `ResultVerification` gains optional `attempt_id: str | None = None`: `to_json`
  writes byte-identical `synapse.result-verification.v1` when omitted and
  `synapse.result-verification.v2` with a 32-hex `attempt_id` when set.
  Verifiers that know the attempt emit `v2`, and `synapse verify-result` and
  `synapse operation verification` accept optional `--attempt-id`. At write
  time, the hub refuses `v2` records with unknown attempts (`attempt_unknown`)
  or from any actor of the operation — the declarer or the executor of any
  attempt already opened before the row (`verifier_is_actor`) — without
  journalling or raising record counts. Both live execution and journal replay
  apply non-actor independence in journal order for `v1` and `v2`, scope `v2`
  reconciliation strictly to the named attempt, record a contradiction instead
  of closing when `v2` `observed`/`verified` targets a sealed attempt, scope
  post-close `v2` contradictions (`absent` or `observed`/`not_verified`) to the
  closing attempt (or any attempt when closed by `v1`), and skip malformed `v2`
  journal rows in both the attempt ledger and `synapse operation report`.

- **Live reservation verification (`SpendLedger.verify_reservation`, wire action
  `verify`, and `synapse spend [request] verify`) and `query` exit-code parity
  (`core/spend_pool.py`, `core/spend_ledger.py`, `core/spend_wire.py`,
  `core/handlers/spend.py`, `cli_spend.py`).** `Reservation` now folds
  `project`, `task`, `operation`, `unit`, `requested_upper`, `minimum_charge`,
  `fixed_fee`, and `closed_by` (the last closing event: `"settlement"` or
  `"reconciliation"`) without changing ledger event shapes; older grants lacking
  binding fields fold to empty strings so they fail closed.
  `SpendLedger.verify_reservation(caller, document, *, now)` reads the live
  folded reservation state (`settled`/`reconciled` > `revoked` > `expired` at
  `now >= expires_at` > `open`) and remaining exposure for the exact reserving
  `caller` without appending any event, returning uniform `{"found": false}` on
  invalid documents, unknown pools/ids, or non-matching callers. `SPEND_ACTIONS`
  adds `verify`, `synapse spend verify` checks local ledgers (defaulting
  `--caller` to `<hub-id>/local`), and `synapse spend request query` now exits
  0 only when `found` is true and the replayed response has `admitted: true`.

### Changed

- **Upgrading moves a journal to store format 2, and 0.99.69 then refuses it
  (`core/persistence_store_format.py`).** The first 0.99.70 writer that opens an
  event store records format floor 2, because a hub cell is stored in a column
  that an older reader would not honour. 0.99.69 refuses a store at that floor
  and changes nothing in it. The only way back to 0.99.69 is an offline copy of
  the event log, its `-wal` and `-shm` siblings and its keys, taken while the hub
  is stopped and before any 0.99.70 command opens the log: see "Store format and
  the way back" and step 3 of "Verifying a local upgrade" in
  `docs/deployment.md`. `synapse backup create` cannot make that copy, because it
  opens the log as a 0.99.70 writer and so records floor 2 before it copies.
  This release still reads a floor-1 store.

- **The Pi 1.7.0 release notes are reviewed for the packaged claim guard
  (`integrations/vendor-watch/compatibility.json`).** The scheduled `vendor-watch` check had refused since
  2026-11-27 because these notes, which carry a breaking change, were unreviewed. The Pi entry records that the
  removed install telemetry is not used by the extension, and that a session reopened through terminal program
  resume starts without its Synapse binding, so the guard refuses its tool calls; that refusal must be checked on
  the exact host before 1.7.0 is admitted. The verified version stays 0.87.1.
- **The weekly vendor discovery review of 2026-11-30 is recorded
  (`integrations/vendor-discovery/sources.json`, `docs/vendor-discovery.md`).** The scheduled `vendor-discovery`
  check refused on 2026-11-23 and 2026-11-30 because the review was overdue. The review is partial: the scan ran without a
  GitHub token, so host and MCP repository inspection stopped early. Its 737 queued items stay queued, no
  candidate is admitted, and the public baseline is unchanged until an authenticated scan can replace it.

### Fixed

- **The cockpit and the Studio read the dashboard's `operation_stop` capability
  (`clients/cockpit/src/lib/access.ts`, `dashboard_assets/studio-access.js`).** Both
  accept an access descriptor only when its capability set is exactly the one they know.
  The dashboard's scope stop added `operation_stop` to that set, so both refused every
  descriptor and the cockpit could not be unlocked. Both now read it, a peer scope's
  read-only view clears it, and a test checks that the server's capability names and
  both clients' lists are one set.

- **The cockpit's approval verifier names Core's refusal reason for a compatibility
  refusal (`clients/cockpit/src/lib/approvalEnvelope.ts`).** A wrong contract, a malformed
  `critical` list or an unsupported critical field returned the cockpit's own codes, while
  Core refuses all three as `invalid_approval_envelope` (or `invalid_policy_generation`).
  The golden vector `unknown_critical_extension` disagreed. The cockpit now returns Core's
  reason and keeps the failed check in a new `detail` field.

- **A by-hand raise moves one level, and only a person records it.**
  With the ladder off, a jump of two or more levels is answered
  `not_one_level` before the ratified cap is read. One level above `A2` stays
  `above_ratified_cap`. An automated identity is answered `not_a_person`.
  A step down is not refused for the cap, the ladder, the one-level rule,
  the person check or a stop. Under the ladder a raise within the cap still
  asks for judgement.

- **A trigger stop names its origin and refuses the operation's actors.**
  A resume of a stop a person recorded may still be that person when they
  are not an actor of the scope. Once the hub has recorded `stop_unsettled`
  for the stop, every declarer and executor of an operation the scope
  contains is refused, and the resume row names `stop_origin` as `trigger`.

- **A lapsed lease is released in the journal before the claim leaves memory
  (`core/lease_lapse.py`).** The live heartbeat and the claim path append one
  `release` with `cause` `lease_lapsed`, the lease time, and the epoch, and only
  then drop the claim. A failed append leaves the claim in place for the next
  sweep. A second sweep of the same epoch does not append again. A claim that
  does not state a finite lease is not released by the sweep. Replay appends
  nothing; it restores the checkpoint from that release. A journal that never
  recorded the release still lapses the claim once a later event of the granting
  hub is stamped at or after the lease.

- **Status and cross-repository watches leave ANSI colour off when colour is
  refused, and a dashboard write accepts its own HTTPS origin.** A
  colour-capable terminal still redraws in place. A non-empty `NO_COLOR`, or
  `TERM=dumb`, appends plain text instead. `Origin` matches `http://<Host>`
  or `https://<Host>`, ignoring case.

- **Timing budgets start when the event starts.** A setup canary receipt and a
  hub replay history wait use their full timeout after the hub has admitted the
  connection, instead of whatever remains after the connection itself. A wake
  delivery applies its timeout when the HTTP request opens, not while the
  worker process is still starting.

- **A stalled claim and a resumed beat use named journal kinds.**
  The stored values stay `claim_stalled` and `claim_progress_resumed`.
  Writers name `EventKind.CLAIM_STALLED` and
  `EventKind.CLAIM_PROGRESS_RESUMED` instead of a bare string.

- **A cell refusal joins the package error taxonomy and the journal kinds.**
  `CellIdentityError` remains a `ValueError` and now carries the code
  `cell_identity`. A refused peer is journalled as `cell_federation_refused`.

- **Backup failures join the package error taxonomy, and an unreachable
  witness is a named journal kind.** `BackupError` remains a `ValueError`
  and now carries the code `backup_manifest`. The hub records
  `witness_unreachable` through that event kind. `synapse backup` is named
  in the command reference.

- **Hub table conformance errors join the package error taxonomy
  (`core/hub_store_classification.py`).** An unclassified live table and a
  missing pinned table still raise the same messages, and they remain
  `ValueError`s. Each now also carries its own taxonomy code.

- **A fast approval flag also marks decisions clustered by one author
  (`core/approval_load_flags.py`).** A decision sooner than
  `min_review_seconds` after its request is still flagged. Decisions by
  the same author that sit closer together than that decision's
  `min_review_seconds` are flagged as well, including both sides of a
  close pair. An empty author is judged only against its own request.
  A zero minimum never flags equal timestamps. The batch-size flag is
  unchanged.

- **A chat no longer chooses the task that `synapse debug --fork-at` rewinds (`core/replay.py`).** Without
  `--task`, the command took the task from whatever event sat at the fork sequence, including a chat frame whose
  sender added a `task_id` field, because the hub journals a chat's top-level fields as they arrive. The task is
  now taken only from a claim snapshot or release at that sequence; for any other event the command asks for
  `--task` and exits 2. Forks named with `--task` are unchanged.

## [0.99.69] - 2026-11-29

Core 0.99.69 closes the remaining P0 and P1 defects of the deep audits and adds contracts the group's projects build
on. Replay protection holds under clock steps and across processes: a replay timestamp must be finite and fresh, an
evicted nonce stays inadmissible across wall-clock steps, an open replay ledger follows a peer's committed mark, every
mutating frame must be signed under `--require-message-auth`, and pinned first-use registrations keep their own replay
caches. An AEF receipt verifies only under its own log's key; a release receipt's signature covers the whole receipt,
and a release receipt can be bound into the coordination log with an inclusion proof. A hub-lifetime writer lock keeps
backups and rekeys away from a serving hub, backups cover the whole store family, the write-ahead log is flushed
before a checkpoint is anchored, row-MAC keys rotate in a key-id-indexed ring, at-rest envelopes are bound to their
context, and AWS KMS keys bind their encryption context. Identifiers follow a strict ASCII grammar, a task's project
scope is set once, a private channel's chat stays out of the public history after a restart, and an A2A bridge hands
work only to its configured seat or to a seat on its explicit allow-list, which is empty by default. A stateless
principal envelope and narrow-waist compatibility rules with
signature-suite vectors are new contracts, and the cockpit meets WCAG 2.2 AA contrast. Where an existing setup must
act, its entry below says so.

### Security

- **AWS KMS wrapped at-rest keys bind `EncryptionContext` AAD by default and support multi-region replica failover (`core/at_rest_cloud_hsm.py`, `cli_encrypt_key_hardware.py`).**
  `AwsKmsCloudHsmProvider` previously called KMS `Encrypt` and `Decrypt` without an `EncryptionContext` and pinned a single region and key. Every new `aws-kms` wrap now binds `synapse_channel:purpose=at-rest-dek` merged with any validated caller or CLI (`--encryption-context KEY=VALUE`) pairs on both `Encrypt` and `Decrypt`; `cipher_from_wrapped_key_file_cloud_hsm` keeps legacy read compatibility for older files without `encryption_context` unless `expected_encryption_context` is given, in which case missing or mismatched context is refused fail-closed before calling KMS. Configuring `--replica REGION=KEY_ID` (`AwsKmsReplica`) wraps the same 32-byte data key under each secondary target with the identical `EncryptionContext`, allowing transparent failover during primary-region outages while `describe_cloud_hsm_document` reports only non-secret context and replica target metadata.

- **An A2A bridge hands work only to its configured seat or to a seat on its explicit allow-list, and
  a turn responder answers only its own
  identity (`a2a_task_flow.py`, `a2a_correlation.py`, `a2a_server.py`, `cli_a2a_serve.py`,
  `participants/turn_responder.py`).** Caller metadata selects another seat only when that exact
  `PROJECT/seat` is in the bridge allow-list. The default list is empty, including for a bridge
  constructed in process. A broadcast, a glob, a peer address and any other shape fall back to the
  configured seat. `synapse a2a-serve` passes `--target-allow` into that list. A stored target of
  `all` or an empty target matches no sender. A turn request is answered only when
  the frame names the responder. Eight accepted
  turns in a rolling minute is the default; a further turn in that window is not answered, and one
  warning in the window names the responder and the count. An optional sender list, unset by default,
  requires an exact sender when it is set. `synapse a2a-serve` refuses to start unless `--target` is
  one exact `PROJECT/seat`. An operator whose target is `all` (the previous default), a glob, a peer
  address, empty, or any name that is not `PROJECT/seat` must set `--target` to one seat or the bridge
  will not start.

- **Hub event-row MAC keys can now rotate atomically into a `kid`-indexed,
  window-bounded key ring (`core/event_row_mac_ring.py`, `core/event_row_mac.py`,
  `core/persistence_event_authentication.py`, `cli_row_mac.py`).** New and
  unrotated stores remain on the v1 single-key format for N-1 reader
  compatibility. Live rotation (`EventStore.rotate_row_mac`) and offline CLI
  rotation (`synapse row-mac rotate --db <path>`) atomically upgrade
  `<db>.rowmac.key` to `synapse-row-mac-ring.v1`, seal the outgoing key as
  `verify_only` with an exact `until_seq` anti-downgrade bound, emit
  `v2:<kid>:<64-hex>` tags binding `kid` into the HMAC input, and record a
  `row_mac_rotated` audit row (with crash-recovery reconciliation on restart).
  Offline rotation acquires `<db>.writer.lock` first and refuses loudly with
  `store_in_use_use_live_rotate` whenever a hub holds the store. Verification
  dispatches strictly by `kid`, attaches non-secret quarantine diagnostics
  (`row_mac_unknown_kid`, `row_mac_out_of_window`, `row_mac_retired_kid`), and
  re-exports `RowMacRing`, `RowMacRingEntry`, and `load_row_mac_ring` on
  `synapse_channel.federation_api`.

- **A replay timestamp must be finite and inside the window before it is stored
  (`core/message_auth.py`).** `float("NaN")` passed both freshness comparisons, and
  eviction keeps a NaN because it is not less than the cutoff, so those entries filled
  the cache and a later honest frame was reported as a replay. Non-finite and
  out-of-window times are refused by the frame check, the event-signature check and the
  cache itself, and a non-finite entry already stored is dropped on the next eviction.
  Registration proofs keep their shared replay cache, so a captured registration cannot
  be replayed from another socket inside the window.

- **A mailbox replay cannot hold every broadcast (`core/outbound_send.py`,
  `core/hub_broadcast.py`).** A frame queued behind a replay waited with no
  second deadline, and fan-out waited with it. One reader that stayed just under
  the per-frame write deadline could stall every broadcast for the whole replay
  window. The replay now has its own budget, the queue of frames waiting behind
  it has a cap, and crossing either closes that reader with 1013. Fan-out waits
  at most one write deadline for a socket in replay; a frame still queued then
  stays queued and is written after the replay, in order, with no delivery
  receipt recorded for it. A second backlog queued behind an active replay
  waits on each of its frames for the replay's remaining budget, so its frames
  are written and reported in order.

- **An AEF receipt verifies only under its own log's key
  (`core/aef_verification.py`).** Receipt verification checked that the named log
  was trusted and that the signing key was known, unrevoked and inside its window,
  but never that the key was the one the trust file binds to that log, as the tree
  head check already did. With more than one log in a trust file, a trusted key of
  log B could sign a receipt naming log A and it verified as `VALID`, and revoking
  A's key did not stop that. Such a receipt is now `UNTRUSTED_LOG`.

- **`--require-message-auth` covers every mutating frame (`core/message_auth.py`,
  `core/hub_frame_gates.py`).** It used to require signatures on 19 mutating verbs
  of 58. Chat, channel membership, the ledger, operation levels, identity
  enrolment and revocation, acknowledgements and waits passed unsigned. The CLI
  meanwhile advised pairing `--require-acl` and `--require-role-claim` with it,
  so that the sender would be cryptographically bound.
  - **The coverage.** The signed set is every mutating verb except `heartbeat` and
    the three peer-hub requests, plus the attachment reads. A registry test
    holds it equal to the verb registry, and the Python client signs the same
    set.
  - **Migration.** A hub upgraded with `--require-message-auth` refuses the
    unsigned chat and other newly covered frames of older clients. The
    refusal names the fix. `--message-auth-coverage legacy` keeps the first
    tranche for an upgrade window: it needs `--require-message-auth`, it warns
    under ACL or role enforcement, and paranoid mode refuses it. Receiver
    sidecars that send `ack` need the per-message key.
  - **Federation.** The federation gate keeps the first tranche
    (`FEDERATION_SIGNED_MESSAGE_TYPES`), so wider client coverage admits no
    further cross-domain verbs under existing grants.

- **A private channel's chat stays out of the public history after a restart
  (`core/journal_appliers.py`, `core/handlers/snapshots.py`, `core/channels.py`).**
  The live route kept a channel chat out of the public history, but the event
  store journals it as a `chat` event, and replay appended every `chat` event to
  the public history. After any restart, `history` and `resume` served a
  channel's messages to every client, members or not. Replay now keeps channel
  chat out of the public history, including rows journalled by earlier releases,
  and `history` and `resume` never serve a channel chat.

- **A wall-clock step can no longer make an evicted nonce admissible again
  (`core/replay_clock.py`, `core/message_auth.py`, `core/message_auth_durable.py`,
  `core/payload_replay.py`).** Both replay caches evicted by the raw wall clock: a
  forward step evicted live nonces, and after the step back a captured signed
  frame inside the window verified again, in memory and durably. Each replay
  authority now keeps a high-water mark that only grows; eviction and freshness
  share the floor `high-water - window`, so an evicted timestamp is refused as
  `expired` for good, and the durable ledger persists the mark with each
  eviction. The mark advances with a monotonic-anchored clock, so a forward
  step reverted within `max(60 s, 6 × window)` neither evicts nor refuses; a
  longer one, or a restart during one, costs a refusal window, never a replay.
  A refusal below the floor after a step back is logged once per episode.

- **Hub-lifetime OS advisory writer lock beside on-disk event stores (`hub_writer_lock.py`,
  `advisory_lock.py`, `cli_hub_journal.py`, `cli_sqlcipher.py`, `cli_encrypt_key_profile.py`,
  `core/at_rest.py`, `core/error_boundaries.py`).** With `--db`, a serving hub now acquires a
  non-blocking exclusive OS advisory lock on `<resolved-db>.writer.lock` before opening the
  journal and holds it through LIFO shutdown until the checkpoint, replay and event stores close
  (or the OS releases it on process death). A second hub against the same `--db` fails closed
  with exit 2 without disturbing the live hub. Offline mutators (`synapse encrypt-key migrate`,
  `rekey`, `restore`, `migrate-sqlcipher`, `rekey-sqlcipher`, and `synapse sqlcipher migrate`,
  `rekey`) acquire the same lock for their entire run — including full SQLCipher family rotation
  and rollback of `<db>` plus `<db>.message-auth.db` — and refuse with exit 1 while a hub serves.
  Confined `restore` verifies the manifest seal and profile surfaces before locking the exact
  SQLite stores the manifest will write. Existing database parent directory modes (`0755` or
  shared `/tmp`) are preserved while the lock file itself is created owner-only and validated
  through its open descriptor (`HubWriterLockError`, code `hub_writer_lock`).

- **At-rest profile backup requires a stopped hub and covers the full hub store family
  (`core/at_rest.py`, `cli_encrypt_key_profile.py`).** `synapse encrypt-key backup` now holds
  `<db>.writer.lock` for every `--sqlite-db` so a live hub is refused instead of yielding a torn
  SQLite/WAL snapshot. `sqlite_sidecar_surfaces` (and thus `full_profile_surfaces`, `profile`,
  `migrate`, `rekey`, `backup`, and confined `restore`) now covers the full store family beside
  `<db>`: `<db>` with `-wal`/`-shm`, `<db>.checkpoint.db` with `-wal`/`-shm`,
  `<db>.message-auth.db` with `-wal`/`-shm`, and `<db>.rowmac.key`. `backup_manifest_sqlite_stores`
  maps every family companion role back to `<db>` so confined restore locks the owning store even
  when a manifest contains only companion entries.

- **Flush event-store WAL frames to durable storage before anchoring Merkle
  checkpoints (`core/persistence_event_maintenance.py`, `core/persistence.py`,
  `core/merkle_checkpoint.py`, `core/hub_checkpoint.py`).** Ordinary event
  appends run under `PRAGMA synchronous=NORMAL` while the external checkpoint
  store commits at `synchronous=FULL`, so power loss could discard unsynced WAL
  frames while keeping a newer checkpoint and refusing the next boot with
  `AntiRollbackError`.
  - `EventStore.sync_durable_tip(wait=...)` serialises under the store lock,
    raises `synchronous=FULL` across `PRAGMA wal_checkpoint(FULL|PASSIVE)`, and
    returns the synced `max_seq` only when `busy == 0` and all WAL frames are
    checkpointed into the main database file (`log < 0 or checkpointed >= log`).
  - `LiveCheckpoint.anchor(wait=...)` skips syncing when idle, defers cleanly
    without folding when a concurrent reader blocks a WAL checkpoint, and folds
    strictly through `through_seq=durable_tip`. Periodic `HubCheckpoint.anchor_loop`
    ticks pass `wait=False` (`PASSIVE`) so external readers never stall serving,
    while startup and clean shutdown pass `wait=True` (`FULL`).
  - Offline `MerkleCheckpointStore.anchor(store)` flushes and bounds the fold
    to `durable_tip`, raising a distinct `CheckpointAnchorBlockedError`
    (`code = "checkpoint_anchor_blocked"`) when blocked so `AntiRollbackError`
    remains exclusive to startup/CLI truncation and rewrite detection.
  - `MerkleCheckpointStore.__init__` explicitly enforces `PRAGMA synchronous=FULL`.

- **Pinned trust-on-first-use registrations use per-subject replay caches isolated from unpinned first-use
  floods (`core/hub_identity_gate.py`).** Previously every trust-on-first-use registration shared one
  4,096-entry replay cache, so a sustained flood of valid first-use proofs for other names inside the
  10-second freshness window could fill the shared cache and refuse honest registrations of already-pinned
  identities until the window cleared.
  - Each pinned subject (including its release sidecar) now checks replay against its own bounded
    per-subject cache (`DEFAULT_PINNED_IDENTITY_REPLAY_CAPACITY = 512`), completely isolated from unpinned
    first-use traffic while preserving headroom for legitimate `4009` name-conflict retry loops inside the
    10-second freshness window.
  - When a first-use proof pins a name, its nonce is carried into that subject's replay cache so replaying
    the pinning frame from another socket inside the freshness window remains refused as `replayed`.
  - Expired per-subject caches are pruned losslessly once their newest recorded nonce ages past the
    freshness window.

- **A task's `project` scope is set once and must agree with its namespace (`core/ledger.py`,
  `core/handlers/planning.py`, `core/pending_index.py`, `core/ready_dispatch.py`,
  `core/compute_credit.py`).** `ledger_task_update` previously replaced or cleared an existing
  `project`, and neither `post_task` nor `update_task` checked whether `project` agreed with the
  task's `P/...` prefix or caller namespace, allowing a seat holding a board grant on `ALPHA/*`
  to re-scope `ALPHA/task` to `BETA` and emit wake notifications or dispatch work into `BETA`.
  Both `post_task` and `update_task` now refuse changing or clearing a non-empty `project`
  (`project conflict`), refuse a namespaced id `P/...` unless `project == P`, and allow scoping
  a bare id only to a namespaced caller's own project (`P/seat`). Replay keeps accepting
  historical journalled records, while `scoped_owner` (and notifications/pending assignments),
  ready-task dispatch, and compute-credit suggestions fail closed on any historical field/prefix
  mismatch.

- **Release receipts can be bound into the coordination log with an RFC 6962
  inclusion proof (`core/receipt_log_binding.py`,
  `core/handlers/release_receipt_binding.py`, `release_receipt_client.py`,
  `cli_verify_release.py`, `cli_policy_check.py`).** Previously,
  `verify-release --merkle-db` committed only the log's Merkle root, without
  anchoring the receipt's own content inside the journal. `verify-release` now
  supports online hub binding (`--uri`) via the `release_receipt_record` wire
  verb and explicit local-store binding (`--merkle-db --bind-log`, while
  `--merkle-db` alone stays read-only). Each binding appends a
  `release_receipt_binding` event carrying the receipt's domain-separated
  SHA-256 content digest (`synapse.release-receipt.content.v1`), writes the
  resulting RFC 6962 inclusion proof into `verification.log_binding`, and
  covers it under `verification.body_signature`. `policy-check` verifies
  `receipt_log_binding` offline and against `--merkle-db` (with optional
  `--db-key-file`); an unbound receipt carrying `verification.merkle` warns in
  advisory mode and fails under `--enforce`.

- **A release receipt's signature covers the whole receipt
  (`core/receipt_body_signing.py`, `cli_verify_release.py`, `cli_policy_check.py`).**
  The commitment signature covered only the coordination-log root, so a fabricated
  receipt carrying a genuine receipt's `merkle` and `merkle_signature` passed
  `policy-check --enforce --trusted-signing-key`. `verify-release --signing-key`
  now also writes `verification.body_signature` over every field but the two
  signatures, and `policy-check` always evaluates a `receipt_signature` rule when
  a trusted key is given: a spliced or edited receipt fails, and a receipt signed
  by an earlier release over its commitment only is `legacy`, a failure under
  `--enforce`. Re-create receipts that must pass enforcement with this release.
  A receipt file that repeats a key or holds `NaN` or `Infinity` is refused.

### Added

- **Narrow-waist contract compatibility, adapter-rule checker, and
  signature-suite v1 golden vectors (`core/waist_compatibility.py`,
  `docs/contracts/waist/*.schema.json`, `tools/check_waist_adapter_rule.py`,
  `tools/waist_signature_suite_vectors.py`,
  `docs/narrow-waist-contracts.md`).** Adds the seven JSON Schema 2020-12
  narrow-waist contract envelopes (`synapse.wire.v1`,
  `synapse.transaction.v1`, `synapse.spend.v1`, `synapse.secret-broker.v1`,
  `synapse.planning-event.v1`, `synapse.evidence-bundle.v1`, and
  `synapse.signature-suite.v1`), the shared compatibility validator enforcing
  `<name>.v<major>[.<minor>]` identity, reserved `"critical"` extension
  enforcement with N-1 unknown-optional tolerance, explicit enum fallback or
  refusal policies, restricted RFC 8785 canonicalization, the CI adapter-rule
  scanner refusing external protocol versions in schema `const`/`enum`/
  `pattern`/`default` keywords, and the cross-language
  `synapse.signature-suite.v1` golden vectors.

- **Stateless principal composition envelope (`core/principal.py`, `synapse.principal.v1`).**
  Added canonical JSON parsing, verification, delegation-link signing, and frozen
  golden vectors (`tests/fixtures/principal_v1_vectors.json`) for stateless principal
  reference envelopes over Core's existing `EventSignatureTrustBundle` with zero new
  database tables or runtime dependencies. Enforces proof of possession (refusing
  unattached bearer claims and attempt mismatches), full trust-bundle key, digest,
  sender, project, revocation, and expiry verification, attested human-operator
  separation, single- versus multi-tenant isolation, non-immortal production expiry
  bounds, typed `cnf` (`x5t#S256` and `tls-exporter`) sender constraints, fail-closed
  critical-field parsing, and cryptographic delegation-chain continuity and attenuation.

- **A receive-only waiter is not a mailbox (`core/mailbox_addresses.py`).**
  A chat addressed to a bare project incremented `<owner>-rx` and
  `<owner>-pane-rx` as well as the owner, and the extra count never drained.
  Those names are no longer mailboxes. An existing waiter counter is deleted
  once when the store opens, and the next open does not write. The layout
  version stays 1. A release sidecar is unchanged. The owner's count is not
  increased by the deleted row.

- **A seat that owns live work without a waiter is journalled once, and abandoned
  claims are swept without waiting for the next claim.** The roster names the
  parent reaction separately from the waiter. A missing waiter is still a dark
  seat when the parent has just reacted. The hub broadcasts that episode once,
  appends one audit row, and counts it. Restart reads the live roster and does
  not replay the row into a new broadcast. While the hub is up it also releases
  claims whose holder has been offline for the whole lease window, at most 32
  per tick, longest offline first. A claim request still releases every
  abandoned claim. A claim forwarded by a connected peer is kept.

- **An approval-load rule can keep an emergency reserve (`core/approval_load.py`,
  `core/approval_load_policy.py`).** Ordinary requests stop at `request_rate`
  minus `reserved_rate`. An `urgency=emergency` token on a requested note is
  honoured only when the sender may claim a role named in `reserve_roles`;
  otherwise the hub refuses it as `approval_urgency_unauthorised` and does not
  count it. An authorised emergency request is refused only when the whole
  window holds `request_rate`, and it may use ordinary room first. A policy
  that declares neither field keeps its canonical JSON and its SHA-256. A stop
  stays outside this quota. The admitted row records `urgency` only for an
  emergency admission, and a restart recounts that class.

- **Context-bound AEAD envelopes, overlap key rings, durable seal counters, and normative hub-cell service carrier (`core/aead_envelope.py`, `core/aead_envelope_counter.py`, `cli_encrypt_key_envelope.py`).**
  Implements the `anulum.aead-envelope.v2` wire and storage contract (`v2:<kid>:<b64>`, AES-256-GCM) with canonical 6-field length-prefixed binary AAD (`service`, `purpose`, `tenant_id`, `entity_id`, `kid`, version byte `0x02`), refusing empty, blank, or NUL-bearing context fields and unprefixed plaintext pass-through fail-closed.
  - Owner-only `0600` overlap key rings (`synapse-aead-keyring.v2`) enforce one `current` key, unseal-only `previous` keys returning `needs_rewrap=True`, and scrubbed `retired` keys refused by `kid`, with RFC 5869 HKDF-SHA256 purpose-key derivation (`derive_purpose_key`).
  - Normative hub-cell carrier `hub_cell_service(cell_id)` (`synapse-hub:<cell_id>`) and constant-time `verify_hub_cell_service(service, expected_cell_id=...)` derive `service` forward from authoritative store metadata and never parse `cell_id` back out of `service`, backed by frozen cross-language golden vectors (`tests/fixtures/aead_envelope_v2_vectors.json`).
  - Public `seal()` exposes no nonce parameter (CSPRNG 96-bit nonces only); `SqliteAeadUsageCounter` enforces a soft alert at `2**28` seals and fail-closed hard cap (`AeadKeyExhaustedError`) at `2**30` seals across restarts and concurrent workers, wired under `synapse encrypt-key envelope-{init,rotate,retire,seal,unseal}`.

### Changed

- **The attention queue sorts by severity before key, validates stored alert kinds, and matches the cockpit feed contract (`core/attention.py`, `core/attention_store.py`, `dashboard_attention.py`, `clients/cockpit/`).**
  `AttentionStore.queue_view` previously sorted alerts alphabetically by `key` before applying `limit`, allowing low-severity keys to starve critical alerts out of the returned window; `_validate_evidence_item` also accepted arbitrary kind strings, and the cockpit parser rejected four hub-emitted alert kinds (`operation_contradiction` and three approval-load flags) or silently dropped the entire feed when any projected `subject` or `action` exceeded 256 characters.
  - `queue_view` now orders alerts deterministically by severity (`critical` → `warning` → `info`), overdue (`expired`) before `open`, canonical kind rank, `observed_at`, and `key`, so critical items are never starved by `limit`.
  - `STORED_ATTENTION_KINDS` (9 canonical hub kinds) is now enforced in `_validate_evidence_item` and mirrored in `clients/cockpit/src/lib/attentionFeed.ts` and `attention.ts` (with a cross-contract unit test verifying parity), while `dashboard_attention.serve_attention` and approval-load evidence bound projected `subject`/`action` strings to 256 characters.
  - The cockpit attention panel now expands progressively past 50 items ("Show more"), surfaces server-side truncation when `remaining > 0`, displays an explicit count badge on the `attention` inspector tab, and updates the vendored cockpit bundle.

### Fixed

- **The dashboard's operator relay identity registers under the identifier
  grammar (`core/identifiers.py`).** The strict ASCII sender grammar of this
  release refused `operator:<name>`, the relay identity the dashboard uses for
  operator writes and that dashboard access files name, so every operator write
  through the dashboard failed with HTTP 503. The grammar now also accepts the
  exact lowercase prefix `operator:`, once, followed by a valid sender, within
  the 256-character limit.

- **The cockpit passes the WCAG 2.2 AA audit its browser test runs.** The
  signal log's raw-event toggle has the 24-pixel minimum target size, and on a
  phone it stacks above the sequence button so the log keeps its width. The
  command palette's listbox has an accessible name and owns its options
  directly. Every Slovak and German HUD button's accessible name contains its
  visible label. Critical text uses the critical text colour (6.3:1 on the
  dark panel) instead of the fill red (4.47:1). The vendored cockpit is
  rebuilt.

- **A missing verification steps down only the operation and its declaring
  agent (`core/operation_triggers.py`).** `deadline_unverified` lowered every
  containing scope above A1, so one late verification dropped the project and
  the installation. It now lowers only `operation:<id>` and `agent:<declarer>`,
  and only while that scope stands above A1. An incorrect acceptance still
  lowers every containing scope above A1. The trigger and its step-downs stay
  one transaction, and each lowered scope's count restarts.

- **A benchmark drift gate follows one host across package versions
  (`benchmark/drift.py`).** The default population is the same CPU model
  and governor. The scale is the median and the scaled median absolute
  deviation, the sample standard deviation only when that deviation is
  zero, and a flat baseline when every predecessor is equal.
  `--same-package-version` keeps a single package version.

- **Public integration records name the integration-review role
  (`integrations/vendor-discovery/sources.json`,
  `integrations/vendor-watch/compatibility.json`).** Migration notes keep
  their release facts and digests. An exact host version stays the only
  accepted version; a newer patch is qualified through the vendor watch and
  a fresh host contract.

- **An open replay ledger follows a peer's committed high-water mark
  (`core/message_auth_durable.py`).** Each process used to keep the mark it
  read at open, so a second process could admit a timestamp below a floor
  another process had already committed. The admission now reads the stored
  mark in the same transaction, raises its clock to the greater value, and
  still refuses to lower the stored row.

- **Cockpit WCAG 2.2 AA contrast, focus trap, sticky critical alerts, CLDR plurals,
  and explicit-locale timestamps (`clients/cockpit/`).** Raised `--ink-faint`
  contrast above `4.5:1` across all surfaces in both dark (`#88929f`) and light
  (`#596069`) themes, converted `--fs-*` typography tokens to relative `rem`
  units, and added `@media (forced-colors: active)` system-colour mappings.
  Added a skip-to-main link (`#cockpit-main`) and a reusable `useDialogFocusTrap`
  hook with `aria-modal="true"` and focus restoration on the command palette.
  Critical transition toasts now sort ahead of lower-severity toasts, announce
  assertively (`role="alert" aria-live="assertive"`), and remain sticky until
  dismissed instead of auto-dismissing after 8 s. Added native
  `Intl.PluralRules` CLDR pluralisation across all five catalogues (fixing
  Slovak one/few/other forms and mixed-language guide copy), replaced all
  ambient-locale timestamp calls with the active cockpit locale, localised the
  primary shell, command, alert, and attention components across `en`/`sk`/`de`/`es`/`fr`,
  upgraded the Playwright axe gate to explicit `wcag22aa` tags, and rebuilt the
  vendored cockpit assets.

- **An A2A runtime finishes cancelling its private loop before closing it (`a2a_server.py`).**
  A timed-out drain used to close the loop while the cancel coroutine was still pending, so a
  later test collected that coroutine as an unraisable exception.
- **The pool owner's spend ledger enforces WAL with `synchronous=FULL`, owner-only
  sidecars, single-connection `peer_status` and post-commit incremental state
  folding (`core/spend_ledger.py`, `core/spend_ledger_storage.py`,
  `core/spend_pool.py`).** Previously `SpendLedger` opened SQLite in rollback mode
  without explicitly setting `PRAGMA synchronous=FULL`, replayed every historical
  event row from sequence 1 on every write and read, and opened two connections to
  fold the pool twice in `peer_status`. Validated version-2 ledgers now enable
  `PRAGMA journal_mode=WAL` (failing closed if WAL does not take effect) and
  `PRAGMA synchronous=FULL` only after schema checks so refused files remain
  byte-for-byte unchanged, refuse symlinked `-wal`/`-shm` sidecars and restrict
  present sidecars to mode `0600` without swallowing permission errors, truncate
  the WAL in `checkpoint` after computing the digest for single-file failover
  copies, read `peer_status` over a single connection, and maintain a
  stamp-validated in-memory pool cache updated strictly after `COMMIT` that
  re-folds from SQLite on any external `INSERT`, `UPDATE`, `DELETE`, or rollback
  without changing the `spend-ledger-2` migration schema digest.

### Documentation

- **An AEF trust key ends at an inclusive `not_after` (`docs/aef-verification.md`).**
  A receipt issued at that millisecond still verifies, and a later one is refused.
  `"revoked": true` refuses every receipt for the key, including earlier ones.
  A new signing key is a new log.

- **The group map lists what each project delivered and plans (`docs/ecosystem.md`).** A new section,
  "Capabilities by project", gives for each of the ten repositories the capabilities added since the map's
  previous review, labelled released, unreleased or in review, and the capabilities its roadmap or an agreed
  design plans. The development roadmap gains the group's programme towards 1.0, in six ordered stages, each
  complete only with its evidence, and the order of joining coordination with assurance, with the gate that
  admits each step. New sections give each project's status at a glance (version, maturity and how far it is
  proven, in the guarantee register's stages), the group's advantages marked built, partly built, specified or
  proposed, the long-term direction, and the target capabilities as testable claims with the evidence that
  would settle each and its status today. Three new diagrams, each as SVG, PNG and JPG, draw the programme,
  the intended change-integrity plane and the order of joining coordination with assurance. The programme connections name a new optional interface: DIRECTOR-CLASS-AI's MCP gateway can
  govern REMANENTIA's MCP memory tools. The schematic draws it as a dashed arrow, and its PNG and JPG copies
  are regenerated from the SVG at their previous sizes.

## [0.99.68] - 2026-11-26

Core 0.99.68 closes the first P0 defects of the deep audits and hardens hub operations. Under `--ladder on` a
level rises only through a judged count and never above the ratified cap A2, and an automated approval cannot
act on an operation at A1; a cross-domain grant covers only the namespace each target lies in, and a
cross-domain frame skips only the local ACL; a delivery request is authorised on its target, and a `channel`
field is refused; a SQLCipher rekey rotates the message-auth replay store together with the event store;
threshold key escrow binds each share by SHA-256 digest and the key fingerprint to the key's metadata, and
can escrow the row-MAC key. The hub's systemd service reports readiness and feeds a watchdog under memory, CPU
and restart limits, and the forward-backlog alert pages by the age of the oldest forward, not by its count.
Harden-Runner moves to 2.23.0, and the GitHub App's development lock to synapse-channel 0.99.67. Where an
existing setup must act, its entry below says so.

### Security

- **A level is raised only through a judged count under `--ladder on`, and never above the ratified cap
  (`core/handlers/operation_levels.py`, `core/handlers/operation_level_raise.py`, `core/operation_levels.py`).**
  `operation_level` recorded any level that a holder of `operation-level` asked for. Under `--ladder on` an
  automated role holding that grant could take a scope from `A1` to `A5` in one request, past the person,
  one-level and judged-count rules that `operation_level_raise` enforces.
  - The ratified control matrix caps operation at `A2` until execution-witnessed qualification receipts
    exist. A raise by hand, criteria and a raise by judgement above `A2` are now refused `above_ratified_cap`,
    with or without the ladder.
  - Under the ladder any other raise by hand is refused `raise_needs_judgement`.
  - A step down is still set by hand, also from a level journalled above the cap earlier.
  - `synapse operation level` exits 1 on both new answers.

- **A cross-domain grant covers only the namespace each target lies in, and a cross-domain frame skips only
  the local ACL (`core/federation.py`, `core/hub.py`).** `scope_authorises` checked each access's verb
  against the namespace the remote subject acts in and ignored the access's target. A peer granted `claim`
  or `message` in its own namespace could therefore claim a task named in another namespace, or message any
  local agent or broadcast to all. An allowed cross-domain frame was also routed ahead of claim ownership and
  the operator relay.
  - Each target is now placed in one namespace: an agent, role or namespace target at its name, a task id
    or channel that carries a namespace there, and a `project:` scope in that project. A bare task id,
    claim path, channel, feed or attachment stays in the actor's namespace.
  - A glob, a broadcast to every agent, a bare agent name, a seat on another hub, the global history, a
    wider level scope and an unknown target kind lie in none, and are refused.
  - An allowed cross-domain frame still passes claim ownership and the operator relay. A claim of a
    namespace another hub owns is forwarded or refused, never granted here.

- **A delivery request's access names its target, and a `channel` field is refused (`core/verb_access.py`,
  `core/handlers/delivery_modes.py`).** `delivery_request` was authorised by the chat mapper, which checks only
  `channel` when one is present, while the handler delivers on `target`, here or forwarded to a peer hub, and
  never forwards `channel`. Under `--require-acl` a holder of one channel grant could therefore offer a delivery
  to any agent, locally or across hubs.
  - The access is now checked on every part of `target`, a seat on a peer hub included.
  - A request that carries `channel` is refused `invalid_shape` before either path.

- The hub systemd service reports readiness after its listener accepts
  connections and sends watchdog heartbeats from the serving event loop.
  Both service templates cap memory, CPU use and restart frequency.

- **A dead-letter gauge no longer pages when it drains and refills, and collector
  files are replaced whole (`integrations/observability/prometheus-alerts.yml`,
  `observability_textfile.py`).** `increase()` treated every drop of the gauge as
  a counter reset, so a ledger that emptied and filled again looked like growth.
  The alert now uses the gauge's net change over 15 minutes. Journal rows that
  fail replay, a forward whose oldest unanswered chat stays older than an
  hour, and operation evidence that stays unprojected each have their own
  alert. The forward alert reads that age, not the pending count, so a busy
  link whose forwards stay younger than an hour does not page. The age must
  hold for five minutes, so one scrape cannot page. The textfile
  collector documents are written aside and renamed into place, so a reader
  never sees a half-written body.

- **Enforce the `--ladder on` A1 floor at `operation_attempt` time (`core/operation_attempts.py`,
  `core/handlers/operation_attempts.py`, `core/operation_attempt_ledger.py`).** Previously, the
  autonomy-ladder refusal of automated approvals at `A1` ran only when a `ledger_progress`
  approval note was admitted against an already-declared operation; at `operation_attempt` time,
  the operation's level was discarded and checked only for staleness against `level_line`. An
  automated approval posted before `operation_record(declare)` (including after a step-down
  trigger), or recorded while `--ladder` was off and replayed after restarting with
  `--ladder on`, could therefore authorise an attempt at `A1`. `AttemptLedger.floor_scope` now
  resolves the narrowest containing scope at `A1`, `handlers/operation_attempts.py` passes it as
  `AttemptFacts.ladder_floor` when `hub.ladder_enabled` is true, and `operation_attempts.decide`
  refuses non-person approvals as `approver_unauthorised` naming that scope while preserving
  person approvals, all-`A2` automated approvals, and default (`--ladder off`) hubs.

- **Share-digest and key-fingerprint integrity for threshold key escrow, plus row-MAC key escrow
  (`core/at_rest_escrow.py`, `cli_encrypt_key_escrow.py`, `core/error_boundaries.py`).** Shamir
  threshold recovery over GF(2^8) previously had no integrity check on individual shares or the
  reconstructed secret, so a single corrupted or swapped share silently wrote a wrong 32-byte key.
  Version-2 shares (`synapse-at-rest-escrow-share.v2`) now record a domain-separated
  `key_fingerprint_sha256` and per-share `share_digest_sha256` binding `group_id`, `key_kind`,
  and canonical `key_meta` (including `kid` and `since_seq` for `row_mac_key`), and `escrow-split`
  writes a non-secret `escrow-manifest.json` (`synapse-at-rest-escrow-manifest.v2`) to be stored
  apart from share custody. Recovery verifies per-share digests before interpolation (naming the
  failing share index), cross-checks `--manifest` when supplied, and checks
  `key_fingerprint_sha256` (and optional out-of-band `--expected-key-fingerprint`, comparing the
  printed v2 fingerprint for v2 shares) after reconstruction before writing any output file.
  Legacy v1 shares are refused by default unless `--allow-unverified-v1-escrow` and out-of-band
  raw SHA-256 `--expected-key-fingerprint` are supplied. `escrow-split --key-kind row_mac_key`
  and `escrow-recover` now also escrow and restore `<db>.rowmac.key` files with their sequence
  metadata cryptographically bound into the fingerprint and share digests.

### Fixed

- **A SQLCipher rekey rotates the replay store beside the event store (`core/persistence_sqlcipher.py`,
  `cli_sqlcipher.py`, `cli_encrypt_key_profile.py`).** Under `--require-message-auth` the hub keeps
  `<db>.message-auth.db` under the same `--db-key-file` as `<db>`, but `synapse sqlcipher rekey` (and
  `synapse encrypt-key rekey-sqlcipher`) rotated only `<db>`. The start command it printed then could not
  open the replay store.
  - Both stores now rotate together, after each has been opened with the old key.
  - When the event store fails, the replay store is rotated back.
  - A replay store kept elsewhere takes its own rekey.

## [0.99.67] - 2026-11-26

Core 0.99.67 closes security defects found in review and audit, and hardens the CI supply chain. A Merkle
inclusion proof must carry 32-byte hashes and exact integer positions, so a proof split at another boundary no
longer verifies; the multi-hub log withholds every event kind no follower consumes; a sandbox manifest refuses a
write flag that is not a boolean and a guest path that is not normalised; an at-rest backup binds each copy by
digest under a sealed manifest and restores only to the given profile; outbound MCP tools can be pinned by
descriptor, and discovery reads every page; the Claude Code claim hook refuses a tool call when the hook itself
fails, which Claude Code 2.1.329 and newer otherwise let through, so seats should reinstall the hook or plugin;
and `mcp-gate new-bearer` writes a generated bearer only to a new owner-only file or on explicit request. No
workflow keeps the job token in a checkout, and every CI job starts under an egress monitor in audit mode.
Reopening an event store no longer scans the whole table. Some manifests and commands change: each Security entry
below names what an existing setup must do.

### Security

- **The multi-hub log serves only what followers consume (`core/multihub_public_view.py`).** Beyond the claim
  snapshots, the log served every journal event whole, so operator-relay principals, protected-write enrollment
  principals and session identifiers, guard-denial credential digests, token identifiers, chat session identifiers,
  finding provenance and operation request keys reached every authorised follower, though no follower reads them.
  The public view, now `public-v2`, denies by default, by kind:
  - a kind with a named follower consumer is served with only the fields its consumers read: the claim snapshots,
    releases, ledger progress, entitlement adverts, partition and heal records, and delivery receipts;
  - the operation records that Fleet reads lose only `request_key`;
  - `ledger_task` is served unchanged;
  - every other kind keeps its `seq`, `ts` and `kind`, and is served as the constant stub
    `{"_withheld": "public-v2"}`, so the follower's log stays contiguous.

  A kind added later is withheld until it is listed with its consumer and fields. A withheld event's fingerprint
  still binds its kind, sequence and time, but not its payload, so a peer that changes only that payload is not
  reported as equivocating; no follower reads it. `PUBLIC_VIEW_VERSION` and
  `is_withheld` are exported from `synapse_channel.federation_api` (the surface is now 144). Upgrade followers,
  Fleet included, before owners.

- **A Merkle inclusion proof must carry 32-byte hashes and exact integer positions (`core/merkle.py`,
  `clients/cockpit/src/lib/merkleVerify.ts`).** Both verifiers decoded a proof's leaf and path at any width, so the
  bytes under one node could be split across the leaf and a path entry at another boundary and still reach the
  root: a proof for a leaf that is not in the log verified. Both now require every hash to be 64 lowercase hex
  characters and every position to be an integer (a safe integer in the cockpit; a JSON boolean or a non-string
  hash is refused in Python), and the cockpit checks that the proof the hub returned is for the sequence it asked
  for.

- **A sandbox manifest refuses a write flag that is not a boolean, and refuses a guest
  path that is not already normalised (`core/sandbox_policy.py`).** Reading `write` with
  `bool` treated the text `false`, or any non-empty string, as a writable grant, and the
  sandbox command then preopened that directory. A guest path was compared as a string
  prefix, so a path that steps through a parent segment still counted as inside its grant.
  A write flag that is not a JSON boolean is now a malformed manifest and is refused before
  any directory is preopened. A request or a grant whose guest path contains a parent
  segment, or is not in normal form, is refused. This refuses some manifests that were
  accepted before: a grant written with a trailing slash, such as `/data/`, is now refused
  as `path_not_normalised`, so write it `/data`.

- **An at-rest backup bundle binds each copy by SHA-256 and a sealed manifest, and restore writes only to the given
  profile (`core/at_rest.py`, `core/at_rest_bundle.py`, `cli_encrypt_key_profile.py`).**
  - Restore authenticated each copy only by decrypting it. Another valid envelope under the same key therefore
    passed: an older backup of the same file, or another surface's file put in its place.
  - Restore also wrote to whatever source path the manifest named and read whatever copy path it named. An edited
    manifest, for example in a copied or offsite bundle, could overwrite any file the operator could write.
  - Backup now writes manifest schema `synapse-at-rest-backup.v2`. It records the SHA-256 of every copy and the copy's
    bare name inside the bundle, and it seals the whole entry list with the profile key.
  - Restore takes the profile's surface flags. It verifies the seal, then reads each copy only as a regular file
    inside the bundle directory and checks its digest. It refuses an entry outside the given profile, and it writes
    nothing until every copy has passed.
  - A `synapse-at-rest-backup.v1` manifest bound no digest and is refused; take a new backup.
  - A restore with the wrong key is now a plain refusal of the seal, not an authentication traceback.

- **Outbound MCP tools can be pinned by descriptor (`core/mcp_tool_pins.py`, `core/mcp_outbound.py`,
  `core/mcp_config.py`, `synapse mcp-pin`).** An allowlist named tools only, so after a tool was allowlisted the
  server could change what it said about it (its description, schemas or annotations) and every later call went
  through. A server entry may now carry `tool_pins`, the SHA-256 of each tool's descriptor:
  - `mcp-call` lists the tools in the same session and calls only a tool advertised once with its pinned descriptor;
    a drift is refused with the new code `mcp_tool_descriptor` (exit `3`, HTTP 403);
  - `mcp-tools` marks each pinned tool `ok`, `changed` or `missing` and withholds a changed description;
  - `synapse mcp-pin` prints the canonical descriptors and a ready `"tool_pins"` fragment, writing no config.

  The descriptor covers `name`, `title`, `description`, `inputSchema`, `outputSchema`, `annotations` and
  `execution`. A pin does not bind the server's behaviour or validate arguments. A server without pins works as
  before, with a notice on standard error; pins become mandatory with outbound config version 2, in a later
  release.

- **The Claude Code claim hook now refuses a tool call when the hook itself fails
  (`cli_claude_claim_hook.py`).** Claude Code lets a tool call through when a PreToolUse
  hook cannot start, times out or exits with an unexpected code, unless the hook sets
  `"onFailure": "block"`. That was already so outside Code Mode, and Claude Code 2.1.329
  made Code Mode do the same. A crashed or killed claim hook therefore let an edit or a
  shell command run unchecked. The rendered recipe, which the packaged plugin shares, now
  sets `"onFailure": "block"`, which Claude Code honours from 2.1.295. Handled failures
  still answer with a structured deny on exit 0. Reinstall the plugin or re-merge
  `synapse adapters claude-claim-hook --print-config` to pick it up.

- **No workflow keeps the job token in a checkout's git config (`.github/workflows/*.yml`).** `actions/checkout`
  stores the job token in `.git/config` unless told otherwise, and every later step of the job, build tools and
  third-party actions included, could then read it. All 49 checkouts now set `persist-credentials: false`; 32 did
  not. The daily metrics job, the only one that pushes, receives its write token in a separate push step through
  gh's credential helper, so the step that runs Python never holds it.
  `tests/test_workflow_checkout_credentials.py` refuses any checkout that persists its credential.

- **Every CI job now starts under an outbound-connection monitor in audit mode (`.github/workflows/*.yml`).**
  The first step of all 54 jobs that run steps is Harden-Runner, pinned to the full commit of its v2.22.4 release, with
  `egress-policy: audit`. It records each job's outbound connections and blocks nothing, so an allowlist for the jobs
  that hold write permissions, OIDC or secrets can later be built from what they really reach. The five jobs whose
  runner is not a fixed Ubuntu label run it on Linux only. `tests/test_workflow_runner_hardening.py` pins the step, its
  position, its mode and the five named jobs, and the workflow contract tests now expect it.

- **`synapse mcp-gate new-bearer` no longer prints a generated bearer unless asked.** The old form,
  with `--config` and `--seat` and no destination flag, printed the secret on stdout. That form now
  refuses, and the refusal names both options: `--secret-out FILE` writes the secret to a new
  owner-only file and the command prints only that path, and `--print-secret` prints the secret once
  on stdout. Exactly one option is required; naming both is refused. An existing `--secret-out` path
  is refused and left unchanged, and no bearer record is stored. The secret file is written before
  the record. If the record is not stored, that file is removed, so a rotation whose secret cannot
  be written leaves the old record unchanged.

### Changed

- **The vendor compatibility reviews cover Claude Code 2.1.332, Codex CLI 0.172.0, Gemini CLI 0.71.1 and Pi 1.6.1
  (`integrations/vendor-watch/compatibility.json`).** The scheduled `vendor-watch` check had refused since these
  releases' notes were unreviewed. Each surface now records what changes for its adapter, and the Claude Code entry
  names the claim-hook failure policy (`onFailure: "block"`) that must be qualified before a current release is
  admitted. The verified versions are unchanged.

### Fixed

- **`synapse mcp-tools` lists every page of a server's tools (`core/mcp_outbound.py`).** Discovery read only the
  first `tools/list` response and ignored its cursor, so a tool on a later page was never shown. It now follows the
  cursor for up to 32 pages (`MCP_TOOL_LIST_MAX_PAGES`). A server that needs more pages, or that repeats a cursor,
  is refused with an error, never shown in part. The session protocol's `list_tools` takes the SDK's `params`.

- **Reopening an initialized `EventStore` no longer repeats a full `events` table scan or acquires a write lock
  (`core/persistence.py`, `core/persistence_receipts.py`, `core/persistence_store_format.py`,
  `core/persistence_schema.py`, `core/delivery_replay.py`).** Previously, every `EventStore.__init__` ran
  `ReceiptTable.backfill()` — scanning the entire unindexed `events` table for legacy receipt rows and upserting
  every matched aggregate inside an open write transaction — and ran `verify_delivery_replay()` with a second
  unindexed full-table `events` scan. Opening a large live event store from a CLI or tool could stall behind the
  hub's SQLite write lock or stall hub renewals while scanning hundreds of thousands of rows. `store_format` now
  records a durable sequence watermark (`receipt_backfill_through_seq`, advanced atomically in the open transaction
  and by transactional receipt commits when contiguous), and `events` gains two partial indexes
  (`events_delivery_receipt_kind_seq_idx` and `events_delivery_intent_kind_seq_idx`) matching the literal receipt
  backfill and version-three delivery replay queries. Reopening an up-to-date store issues zero `SCAN events` and
  zero write statements, while any unprojected receipt event appended beyond the watermark (for example after a
  downgrade to a pre-transactional release) is still projected on the next open through the partial index without
  a table scan.

## [0.99.66] - 2026-11-26

Core 0.99.66 hardens multi-hub federation. A follower stops on a peer whose journal instance
changes under its cursor and quarantines it until an explicit recovery. An owning hub keeps a
forwarded claim while the peer hub that forwarded it is connected, and a claim repeated through a
peer hub renews its lease as a direct repeat does. The multi-hub log serves, and a follower keeps,
only the public view of a claim, so a claim's private accounting no longer leaves its hub; upgrade
followers before owners. A claim whose lease lapsed on the hub that granted it no longer asserts
its namespace, so a partition that only an expired claim caused now heals. `synapse ops run --hub`
names the executable's current fingerprint when it refuses a changed intent, and the protocol
states every executing client's duty to recompose the intent before an attempt.

### Security

- **A multi-hub follower stops when a peer's journal instance changes under its cursor
  (`core/multihub_follower.py`, `core/multihub_equivocation.py`, `core/journal.py`).** A peer's store carries a
  journal instance, and a restored copy, a rotation or a format conversion starts a new one whose sequence numbers
  start again. The follower kept its old cursor and asked the new journal only for rows above it, so every row below
  the cursor was missing from the observed view without any signal. The follower now remembers the instance it read
  each peer under. When it changes after rows were read, it merges nothing from that batch, raises
  `MultiHubJournalInstanceChangedError`, and quarantines the peer with digest-only evidence, `cause`
  `journal_instance_changed`, which persists across a restart like an equivocation quarantine. Only the explicit,
  named `recover_peer` rebinds the peer, and the next poll reads the new journal from its first row. A quarantine row
  written before this change replays as an equivocation, as it was.
- **An owning hub keeps a forwarded claim while the peer hub that forwarded it is connected
  (`core/claim_holder_presence.py`, `core/state_models.py`, `core/handlers/multihub_claim.py`).** The owner releases
  a claim whose holder has been offline for the whole lease window, and it judged that by whether the holder had a
  socket on the owner. A claim forwarded by a peer hub is held by a claimant connected to that peer, never to the
  owner, so the owner counted it as offline from the start and force-released a live federated claim after one
  window; another seat could then take the same task. The owner now records the forwarding peer on the claim
  (`TaskClaim.via_peer`, kept out of public snapshots and written to the journal, so a restart keeps it) and judges a
  forwarded claim by that peer's connection: it stands while the peer is connected, and it is released only after
  the peer has been away for the whole window, as a local holder's claim is. The state snapshot's
  `holder_online` and `holder_offline_seconds` follow the same rule, and a release names the forwarding peer. A
  claimant that later renews directly on the owner becomes a local holder. Journals written before this change
  replay their claims as local, as before.
- **A multi-hub follower no longer receives, keeps or shows a claim's private accounting
  (`core/multihub_public_view.py`, `core/handlers/multihub.py`, `core/multihub_follower.py`).** A hub's journal keeps
  the credential-derived `quota_principal` and the forwarding `via_peer` on every claim, task update, checkpoint and
  handoff (the claim-snapshot kinds replay reads), for its own replay, and a handoff may also carry the hub's own
  notification routing. The multi-hub log served those rows whole, so every authorised follower received them and its
  observed claim view showed them. The log now serves each claim-snapshot event's public view (the
  `TaskClaim.as_dict` fields, as an allow-list), and a follower applies the same view to every fetched event before
  it fingerprints or folds it. The view is idempotent, so a raw row from an older owner and the projected row from an upgraded owner are
  one event to a follower: re-reading them raises no equivocation. Other event kinds are unchanged, and `ledger_task`
  events, the only kind a content-bound causal parent references by fingerprint, are never projected. The view is
  exported as `synapse_channel.federation_api.public_event_view` for out-of-tree followers. Upgrade followers before
  owners: an older follower that re-reads projected rows after a recovery sees them as changed.

### Fixed

- **A claim repeated through a peer hub renews the lease on the owning hub, as a direct repeat does
  (`core/handlers/multihub_claim.py`).** A claimant that holds a live lease may repeat its claim to renew it, and on
  the owning hub that gives a fresh epoch and a new expiry. When the claimant was connected to a peer hub, the owner
  answered the forwarded repeat with the existing lease unchanged, so a remote claimant could never extend its lease
  past its first TTL. The owner now applies a forwarded repeat through the same grant core as a direct one: the
  lease is renewed, journalled, broadcast and counted. The serving check still runs first, so a peer that has lost its
  `claim` scope, or a namespace this hub no longer owns, renews nothing. A supervised renewal (`renew_epoch`) still
  requires a direct connection to the owning hub (`RENEWAL_REQUIRES_OWNER_HUB`), as before.

- **A claim whose lease lapsed on the hub that granted it no longer asserts its namespace
  (`core/multihub_fold.py`).** A hub expires a lapsed claim in memory and journals no release,
  so `asserting_owners_from_events` kept such a claim live until a release that never came.
  The granting hub was then observed asserting the namespace for ever: once another hub
  granted there, or the owner moved, the namespace read as partitioned and never healed, and
  the ownership gate and the federated serving check refused in it. A claim now stops
  asserting once an event of the granting hub's own journal is stamped at or after its
  `lease_expires_at`, as that hub's sweep expires it; another hub's clock never lapses it,
  a later update without a lease keeps the granted one, and a claim that states no lease
  stays live until its release, as before. The advisory observed-claim view drops a lapsed
  claim the same way.

## [0.99.65] - 2026-11-25

Core 0.99.65 closes authorisation and storage defects found in review, and adds read-only
federation exports. An owning hub now authorises a federated peer for the request's namespace,
requires a scope grant and uncontested ownership, and binds the claim that a relayed release frees
or a forwarded claim takes to that namespace. An edge hub forwards an operator relay only for a
sender granted the new `operator-relay` permission, in that sender's own name. An enforced message
ACL authorises every part of a chat target, judging globs by containment. A secured hub fans frames
out only to authenticated sockets, a glob that spans projects no longer counts as a directed wake,
and a plaintext-to-SQLCipher conversion copies the whole store. Federated deployments and hubs that
enforce an ACL must add grants; each Security entry below names its migration. Windows owner-only
custody now works through held NT handles. `synapse_channel.federation_api` adds owner-only path
validation, the Fleet mirror contract, read-only event-log reader types and a per-task operation
record projector, and a multi-hub event pull carries the peer's journal instance.

### Security

- **An owning hub authorises a federated peer for the request's namespace, and binds what it touches
  (`core/federation_serving.py`, `core/handlers/operator_relay.py`, `core/handlers/multihub_claim.py`,
  `core/handlers/dead_letter_forwarding.py`).** The serving side of a relayed release, a forwarded claim and a
  dead-letter pointer checked that the peer was trusted, but for the namespace of the peer's own grant, and it never
  bound the object to the request. A peer trusted for any namespace could forward a claim into another namespace this
  hub owns, under any claimant and for any task named in the claim's body. A relayed release stated for one namespace
  freed a claim held in another. A forwarded claim was served in a namespace another hub was observed to assert. One
  serving-side function, `authorise_federated_mutation`, now checks each of them: the peer through
  `authorise_namespace` for the request's own namespace, the peering scope for the action's verb (`release`,
  `claim`; a dead-letter pointer, which changes no coordination state, names no verb), and ownership uncontested by
  the observed asserting hubs. The object is bound to the request: a relayed release frees only a claim held in its
  namespace; a forwarded claim's body must claim the request's task, for a claimant of the request's namespace, and
  a task held in another namespace is refused. A structural test fails when a peer-reachable mutating verb bypasses
  the shared function without a named exemption. **Migration for federated deployments:** a peering that forwards
  claims must grant the `claim` scope verb in each namespace it forwards claims into (the owner previously served a
  forwarded claim without checking any scope), and a relayed release frees only a claim whose owner is a
  `<project>/<seat>` name in the relay's namespace.
- **A hub forwards an operator relay only for a local sender granted `operator-relay`, in its own name
  (`core/operator_relay_forwarding.py`, `core/handlers/operator_relay.py`, `core/acl.py`).** A hub that does not own a
  namespace forwarded a relay request, such as a force release, to the owning peer using its own federation
  identity, and it never checked who asked: any client of that hub could free a claim on the owner, under any
  operator name it wrote into the request. Before forwarding, the hub now requires the sender to hold the new
  permission `operator-relay` on the relay's namespace, always, with or without `--require-acl`. A hub without an
  access policy forwards no relay. The request's operator must be the authenticated sender; another name is refused,
  not rebound. The relay verb is now a guarded mutation, so the journal-recovery quarantine refuses it on the
  forwarding and the owning hub alike, and an owner that enforces an ACL also requires `operator-relay` for the peer
  hub that relays. The permission is deliberately not `release`, so a broad local release grant never becomes a
  cross-hub one. **Migration for federated deployments:** grant `operator-relay` on each namespace an operator may
  relay in, for example `{"permission": "operator-relay", "target_kind": "namespace", "target_pattern": "OWNED"}`, and
  send the relay as the operator itself.
- **An enforced message ACL now authorises every part of a chat target (`core/verb_access.py`, `core/acl.py`,
  `core/protocol.py`).** The message access mapper authorised a target as one string, and a rule's glob matched that
  whole string. So a sender granted `message agent PROJ/*` passed the ACL for `PROJ/x,OTHER/victim` or `PROJ/x,*`,
  because `*` matched the comma and everything after it, and delivery then reached `OTHER/victim`, or every seat. The
  same grant also admitted `PROJ/x@PEER`, so it authorised forwarding to that name on every configured peer hub. Now
  every comma part needs its own grant, split by the new `protocol.target_parts`, the splitter delivery uses, and one
  denied part refuses the frame. A glob part is granted only by containment: by a pattern equal to it, or by a pattern
  `L*` whose literal `L` begins the part's literal prefix, so `*` needs a rule `*`. A rule's glob is never matched
  against a glob's text, because `PROJ/?` matches the text `PROJ/*`. A seat on a peer hub is the new target kind
  `hub_agent`, which no `agent` rule grants. **Migration for hubs that enforce an ACL and forward chat:** add a
  `message` rule of kind `hub_agent` for each peer seat a sender may reach, for example `PROJ/x@PEER`. The
  delivery-request verb uses the same mapper. Hubs without `--require-acl` are unchanged.
- **A secured hub no longer fans frames out to sockets that have not authenticated (`core/hub_clients.py`,
  `core/hub_broadcast.py`).** A socket joins the hub's connection table when it connects, before its first frame
  passes the token gate, and every broadcast went to the whole table. On a hub started with a token, a socket that
  never authenticated therefore received every broadcast during its `--auth-timeout` window: chat to `all`, presence
  updates, and directed chat too, because directed chat is fanned out to every socket unless
  `--private-directed-messages` is set. Reconnecting repeated that, bounded only by the unauthenticated-connection
  ceiling. Fan-out now takes its sockets from the new `HubClientRegistry.fanout_clients`: every connected socket on an
  open hub, as before, and on a secured hub only the sockets bound to a name. A socket binds a name only after its
  first frame authenticated. Writes to one socket (a refusal, the welcome, a replay) are unchanged, and open hubs
  behave as before.
- **A glob that spans projects no longer counts as a directed wake (`core/protocol.py`).** `is_directed` matched
  every comma part as a glob, so a target such as `*`, `*/*`, `q*/*` or `*/seat` matched every waiter. It woke every
  `--directed-only` waiter on the hub, and every interactive pane bridge, which by design ignores even priority and
  CEO broadcasts so that one message cannot start a provider turn in every open terminal. A part now counts as
  directed only when its project segment (the text before its first `/`, or the whole part when it has none) holds
  no `*`, `?` or `[`. Group globs inside a named project, such as `quantum/*` and `quantum/seat-*`, wake the seats
  they cover as before, for names and roles alike. A cross-project glob is an audience like `all`: it still reaches
  every inbox, and a directed-only waiter wakes on it only when it is flagged priority or comes from a priority
  sender, as with `all`. To wake every directed-only waiter, send to `all` with `--priority`.
- **Hardened Windows owner-only file and directory custody through held NT handles (`core/secure_path.py`,
  `core/secure_path_windows.py`, `core/secret_files.py`).** Closed three Windows path-string race windows:
  `read_owner_only_file_bytes`, `assert_owner_only_file_path`, and `assert_owner_only_dir_path` now validate owner SID,
  DACL, non-reparse attributes, file/directory kind, and hard-link count through a single held NT handle via
  `GetFileInformationByHandle` and `GetSecurityInfo` (removing `GetNamedSecurityInfoW` and the separate `stat().st_nlink`
  check), and `secret_files._read_owner_only_text_windows` now opens the no-follow descriptor first and proves custody
  before and after reading through `assert_owner_only_descriptor` on that same descriptor. Fixed a fail-open defect on
  non-standard Windows ACE types: both the native DACL reader and `evaluate_windows_owner_only_policy` now refuse any
  ACE type other than `ACCESS_ALLOWED` (`0x0`) and `ACCESS_DENIED` (`0x1`) (such as object `0x5`, callback `0x9`, or
  audit `0x2` ACEs) while retaining allow-list skipping of deny ACEs. Replaced `takeown`/`icacls` subprocesses with
  birth-time protected owner/SYSTEM DACLs (`CreateFileW` + `SECURITY_ATTRIBUTES`) in `create_owner_only_file` and
  handle-based `SetSecurityInfo` (with same-handle read-back verification and fail-closed `SecurePathError` on
  `ERROR_INVALID_OWNER` or any error) in `apply_owner_only_file` and `apply_owner_only_dir`. `current_user_key()` on
  Windows now resolves the process token SID natively and fails closed instead of invoking `whoami` via `PATH`, leaving
  zero `subprocess` imports and zero security-lint suppressions in `secure_path.py` and `secure_path_windows.py`.

### Added

- **Owner-only path validation exports on `synapse_channel.federation_api`.** Exported `PortableUserKey`,
  `SecurePathError`, `WindowsAce`, `assert_owner_only_descriptor`, `assert_owner_only_file_path`, `current_user_key`,
  `evaluate_windows_owner_only_policy`, and `owner_only_floor_available` lazily through `federation_api._security`
  (raising the federation surface from 133 to 141 symbols across 44 modules). File/directory creation and apply
  helpers, birth-descriptor helpers, `core/secure_path_windows.py`, and all `ctypes` types remain internal and off
  `federation_api`.

- **Peer `JournalInstance` propagation on the multi-hub event-log pull wire.** Added `journal_instance()` to the
  `ReadableEventLog` protocol (already implemented by `EventStore` and `EventLogReader`), added the additive optional
  `journal_instance` field to `MULTIHUB_LOG_SNAPSHOT` / `LogSnapshot` (keeping wire protocol version 7 and decoding
  missing or `null` values from older peers as `None`, while refusing malformed objects with `MultiHubWireError`),
  wired served pulls to report the serving store's `JournalInstance` for authorised peers only, and exposed
  `last_journal_instance` on both the fetcher returned by `network_fetcher(...)` and `store_fetcher(...)` while
  keeping `ProtocolAwareEventFetcher` internal.

- **Fleet mirror contract exports on `synapse_channel.federation_api`.** Added `MIRROR_CONTRACT_VERSION = 1` in
  `fleet_mirror_contract.py` (used directly by `parse_mirror` with byte-identical version-one validation) and
  exported `MIRROR_CONTRACT_VERSION`, `MirrorVersionError`, and `parse_mirror` lazily through
  `federation_api._health` (raising the federation surface from 130 to 133 symbols across 43 modules).
  `MAX_MIRROR_BYTES` remains internal and off `federation_api`.

- **Read-only event-log reader exports on `synapse_channel.federation_api`.** Exported `EventLogReader`,
  `ReadableEventLog`, `JournalInstance`, `STORE_FORMAT`, `StoreFormatRefused`, `ReadOnlyOpenRefused`,
  `SqlCipherKeyError`, `SqlCipherUnavailableError`, `CorruptEventRow`, `CorruptEventReason`, and `StoredOperation`
  lazily through `federation_api._records` (raising the federation surface from 119 to 130 symbols across 42 modules).
  Opening an event store through `federation_api.EventLogReader` is read-only and creates nothing on a missing path or
  missing subdirectory, refusing missing or non-event-table files with `ReadOnlyOpenRefused`, newer store formats with
  `StoreFormatRefused`, unreadable or unkeyed encrypted/non-SQLite files with `SqlCipherKeyError`, and keyed opens
  without an installed SQLCipher driver with `SqlCipherUnavailableError`, while keeping raw database connections and
  `EventStore` off `federation_api`.

- **Read-only per-task operation record projector on `synapse_channel.federation_api`.** Added
  `core/operation_record_reader.py` and the lazy `federation_api._operations` capability module exporting
  `OperationRecordReader`, `OperationEvent`, `OperationEvidenceSnapshot`, `OperationRecordSnapshot`,
  `OperationAttemptSnapshot`, `IndependentVerificationRecord`, `OperationMalformedRecord`, `OPERATION_RECORD_KINDS`,
  and `SCOPE_STOP_RECORD_KINDS` (raising the federation surface from 110 to 119 symbols across 38 modules). The reader
  partitions task-scoped operation and claim records per task, refuses merged multi-task snapshots, applies scope-level
  stop and resume records across existing and later tasks, reports unattributed operation rows via
  `unattributed_seqs()`, gates both `sealed` and `applied` stop read-back attempt transitions on the kept read-back,
  and shares Core's marker recomputation and verification-marker matching helpers through
  `core/operation_stop_readbacks.py` (`recomputed_marker_kind`, `match_verification_marker`, `MARKER_*`) without
  altering live `AttemptLedger` behaviour.

### Fixed

- **`synapse ops run --hub` names the tool's current fingerprint when it refuses a changed intent, and the
  protocol states every executing client's duty to recompose (`cli_ops_hub.py`, `docs/protocol.md`).** An intent's
  `tool_descriptor_sha256` is bound into the digest an approval names, and the run already recomposed the intent from
  a fresh plan and refused a digest other than the approved one before the hub was asked. The refusal did not say
  that the executable itself had changed; it now carries its fingerprint. The protocol now says that the hub never
  sees the tool, so any client executing under an approved intent must recompose and compare before an attempt. An
  end-to-end test replaces the executable after approval, with and without requalifying the catalogue: it never
  runs, and the hub is never asked.
- **A plaintext-to-SQLCipher conversion now copies the whole store (`core/persistence_sqlcipher.py`,
  `synapse sqlcipher migrate`).** `migrate_plaintext_to_sqlcipher` copied only the events, a finished mailbox layout
  and the format record, and it recreated the events table without `AUTOINCREMENT`. After a compaction of the
  converted store, a new event could therefore reuse a deleted sequence, which breaks resume cursors. Every other
  durable table, among them pending message forwards, the operation and receipt outboxes and delivery state, was left
  behind. The conversion now copies the whole database with SQLCipher's `sqlcipher_export`. It then clears the journal
  instance it carried over, through the new `forget_copied_journal_instance` in `core/persistence_store_format.py`, so
  the copy still starts a new journal instance whose floor is its highest sequence, as before. The copy is built in an
  owner-only staging file beside the destination and published by a hard link that refuses an existing destination, so
  a conversion that fails at any step leaves no destination and no staging file behind.

## [0.99.64] - 2026-11-24

Core 0.99.64 gives each part of the agent client and the hub one owner. Behaviour is unchanged
except one edge: a boolean stop sequence no longer marks a bound trigger at sequence 1. Public names
keep their signatures, with two shape changes: the seven protected-write tables on `SynapseState`
become read-only properties that return the component's own dictionaries, and
`HubAuthConfig.approval_load` is typed `ApprovalLoad | None`. An agent keeps its signing identity,
lease memory, delivery session and socket transport in separate components. The hub keeps its
listener, live checkpoint, configuration family records, protected-write tables, attempt stops,
levels and trigger timing, and the origin half of cross-hub claim forwarding in their own owners.
Journal replay moves to the reader side, the at-rest format and key lifecycle become layered
modules, and the Agent2Agent bridge and the tmux agent bridge give push delivery, frame correlation,
access policy, the wake vocabulary, provider resolution, the wake registry and the wait loop their
own modules. Moved deep import paths are named in the entries below. The test suite no longer reads
ambient seat-shell variables.

### Changed

- **The tmux wait loop lives in one module.** `wait_and_wake` and the wait
  command, backoff, first registration and bridge wait move to
  `agent_tmux_wait`. `agent_tmux.inject_wake`, `start_session` and `status`
  stay. The wait loop calls the transport; the transport does not import it.

- **The tmux wake-target registry lives in one module.** `RegistryRecord`,
  `registry_path` and `record_waiter_stop` move to `agent_tmux_registry`.
  The transport still reads that record when it launches and wakes.

- **Provider resolution for a tmux wake lives in one module.** `provider_command`,
  `without_clean_environment`, `agent_binary`, `provider_family_of` and the Codex
  launch override move to `agent_tmux_provider`. The transport still launches and
  wakes through `agent_tmux`.

- **The tmux wake vocabulary lives in one module.** `Sleeper`, `CommandRunner`, `AgentTmuxConfig`, `AgentTmuxWakeResult`, `AgentTmuxStatus` and the `DEFAULT_*` pane, submit and wait constants move to `agent_tmux_types`. `agent_tmux.inject_wake`, `start_session` and `status` stay, as do `BINDING_REFUSAL_EXIT_CODE` and `PANE_CAPTURE_MAX_CHARS`.

- **The two-person operator-relay approval ledger publishes a committed candidate through a public port; behaviour is
  unchanged.** `PendingRelayApproval` (frozen, slotted) and `RelayApprovalPublicationParts` (frozen, slotted) expose
  pending `(RelayApprovalKey, PendingRelayApproval)` pairs oldest first through
  `RelayApprovalLedger.publication_parts()`, excluding capacity. `publish_from` reads that port instead of
  `candidate._pending`, and `core/operator_relay_approval.py` leaves the structure budget's private-access ledger.
  Every quorum verdict, audit payload and wire frame is unchanged.

- **The registration heartbeat handler and mailbox replay helpers now live in their own handler modules; behaviour is
  unchanged.** `handle_heartbeat` and its `VerbSpec` move from `core/handlers/messaging.py` to
  `core/handlers/heartbeat.py` (composed into the messaging family via `*HEARTBEAT_VERB_SPECS` in
  `core/handlers/messaging.py`), and mailbox recipient resolution and reconnect backlog replay (`mailbox_recipient`,
  `mailbox_acl_allows`, `replay_directed_backlog`, `replay_absent_cursor`, `send_frames`, `MAILBOX_REPLAY_READ_CAP`)
  move to public helpers in `core/handlers/mailbox_replay.py` shared by `heartbeat.py` and `messaging.handle_ack`.
  Unused private re-exports (`_directed_audience`, `_matching_online_recipients`) are dropped from
  `core/handlers/messaging.py`. Hub-side liveness refresh, claim expiry, wait pruning, wire frames, journal events and
  verb registrations are unchanged.

- **Hub-level dead-letter escalation and peer forwarding now live in their own handler modules; behaviour is
  unchanged.** `escalate_dead_letter` moves from `core/handlers/messaging.py` to
  `core/handlers/dead_letter_escalation.py` and `forward_dead_letter_to_peer` joins the serving half in
  `core/handlers/dead_letter_forwarding.py`, while `route_chat` passes `partial(escalate_dead_letter, hub)`. Wire
  frames, escalation audits and peer-forwarding behaviour are unchanged.

- **The origin half of cross-hub claim forwarding moves out of `HubFrameGates` into `core/multihub_claim_forwarding.py` (`ClaimForwarding`); behaviour is unchanged.**
  - **The boundary.** `ClaimForwarding` owns route lookup, `ClaimForwardRequest` construction, forwarding with the peer's transport options (`uri`, `local_id`, `token`, and optional `connector` and `signer`), attempt and outcome counters, timeout refusal (`forward_error="timeout"`), and verdict relay (`forward()` and `_relay_verdict()`). `HubFrameGates` keeps its 14-parameter constructor as a facade, retains per-message authentication, ACL enforcement, and namespace-ownership authorisation, and removes `forward_remote_claim` with no alias.
  - **Why.** Forwarding execution is the origin half of cross-hub claim routing (parallel to `OperatorRelayForwarding`), separate from authorisation policy; moving it removes `HubFrameGates.forward_remote_claim` from the structure budget with no new ceiling added and leaves `core/hub_component_delivery.py` and `synapse_channel.federation_api` unchanged.

- **Hub configuration family records now live in their owning area modules; behaviour is unchanged.**
  `HubAuthConfig` moves to `core/hub_config_auth.py`, `HubLimits` and `TakeoverDamping` move to
  `core/hub_config_limits.py`, `HubMetricsConfig` and `HubLiveness` move to `core/hub_config_metrics.py`,
  and `MultiHubConfig` and `FederationConfig` move to `core/hub_config_routing.py`. `core/hub_config.py`
  still exports all eight names in `__all__` as the exact same objects, so the deep import path keeps
  working; every top-level package export (`synapse_channel.*`) is unchanged (`HubLiveness` remains
  unexported); and each moved family record's `__module__` is now its owning area module.
  `core/hub_config.py` drops from 31 to 12 internal imports and leaves the structure-budget ledger.

- **`HubAuthConfig.approval_load` is now typed `ApprovalLoad | None`; behaviour is unchanged.**
  With `HubAuthConfig` in `core/hub_config_auth.py`, the field drops its `object` workaround and its
  private narrowing helper in `core/hub_config_auth_view.py`. Normalisation in
  `core/hub_component_normalization.py` retains the runtime `TypeError` refusal for legacy and untyped
  callers, and `config_fingerprint` is unchanged.

- **A hub keeps its stop records in one component.** Recording a stop, the read-back it keeps and a resume behave as before. `operations` stays the same live dictionary. The new module `core/operation_stop_ledger.py` adds `StopLedger` and the `AttemptRead` port. `AttemptLedger` adds `reconciled(operation_id, attempt_id)` and `assurance(operation_id)`. Every existing name keeps its signature. `mark_bound_triggered` records a bound trigger only for an `int` stop sequence, so a boolean does not mark sequence 1.

- **A hub keeps its level records in one component.** Recording a level, a criteria and a judgement behaves as before. Level counts stay on the attempt ledger. The new module `core/operation_level_ledger.py` adds `LevelLedger`, and `LevelCriteria` and `LevelJudgement` now live there. Every existing `AttemptLedger` name keeps its signature. The first criteria recorded for a digest keeps its sequence and its declarer.

- **A hub keeps its trigger timing in functions.** Asking which triggers are due behaves as before. The new module `core/operation_trigger_timing.py` holds those queries and no table. `AttemptLedger` adds `operation_scopes(operation_id)`. Every existing name keeps its signature.

- **An agent signs through one signing identity.** The constructor keywords are unchanged.
  Identity, message authentication and capability-card counters advance only inside that
  object, and nothing on the agent returns a private key.

- **An agent remembers lease epochs in one lease memory that owns the seat's existing store.**
  A release sidecar reads and writes that store. A nested sidecar creates none. Grants, releases
  and fencing epochs behave as before. `takeover`, `request_lease`, `lease_epochs`,
  `on_lease_granted` and `owner_lease` are now read-only and none of them keeps a setter:
  `request_lease`, `owner_lease`, `on_lease_granted` and `takeover` are set through the
  constructor's unchanged keyword arguments, and `lease_epochs` remains the same dict the
  memory holds, which a caller may still mutate in place.

- **An agent keeps its welcome, mailbox cursor and delivery incarnation in one delivery session.**
  Binding a welcome, advancing the cursor and clearing an attempt behave as before.
  `hub_id`, `hub_protocol_version`, `frame_session`, `delivery_capabilities`,
  `delivery_incarnation`, `delivery_ready_event`, `mailbox`, `mailbox_for`, `mailbox_advance`
  and `mailbox_cursor` are now read-only and none of them keeps a setter: `mailbox`,
  `mailbox_for`, `mailbox_advance` and `delivery_capabilities` are set through the constructor's
  unchanged keyword arguments, `mailbox_since_seq` still seeds `mailbox_cursor`, and
  `delivery_ready_event` remains the same event the session holds, which a caller may still set
  or clear. `hub_id`, `hub_protocol_version`, `frame_session` and `delivery_incarnation` are
  bound from the welcome and the delivery-session frame.

- **An agent keeps its socket in one transport.** Attaching and detaching the socket, recording
  the close and resetting an attempt behave as before. `uri`, `token`, `connection`,
  `heartbeat_interval`, `ping_interval`, `ping_timeout` and `ready_event` are now read-only and
  none of them keeps a setter: `uri`, `token`, `heartbeat_interval`, `ping_interval` and
  `ping_timeout` are set through the constructor's unchanged keyword arguments, and
  `ready_event` remains the same event the transport holds, which a caller may still set or
  clear. `connection` is attached by connecting. `running`, `last_close_code` and
  `last_close_reason` keep a setter.

- **A hub keeps its protected-write tables in one component.** Installing an admission, transferring custody, applying a transition and replaying an enrollment behave as before. `save_checkpoint` stays a lease verb. The new module `core/protected_write_state.py` adds `ProtectedWriteState`. Every existing `SynapseState` name keeps its signature. `protected_claim_custody`, `protected_write_admissions`, `protected_write_reservations`, `protected_write_recoveries`, `protected_enrollments`, `protected_enrollment_key_ids` and `protected_enrollment_fingerprints` are now read-only and none of them keeps a setter: each returns the same dictionary the component holds, which a caller may still mutate in place.

- **The at-rest encryption byte-format contract and key lifecycle now live in layered modules; there is no change in
  algorithm, parameter, format or refusal.** The byte-format constants and lazy AES-GCM accessor (`ENVELOPE_MAGIC`,
  `KEY_BYTES`, `NONCE_BYTES`, scrypt defaults, schema markers, AES-GCM limits, `_AESGCMFactory`, `require_aes_gcm`)
  move from `core/at_rest.py` into `core/at_rest_format.py`; the key lifecycle (`AtRestKeyExhausted`, `derive_key`,
  key-file generation, RFC 3394 AES-KW wrapping/unwrapping, wrapped-key document I/O and rewrap, key-file checks, and
  public `write_owner_only`) moves into `core/at_rest_keys.py`; `core/at_rest.py` keeps artefact encryption under the
  profile guards (`AtRestCipher`, file helpers, and profile inspection, migration, rekey, backup and restore) with a
  one-way dependency chain (`core.at_rest_format` ← `core.at_rest_keys` ← `core.at_rest`). Compatibility: the owning
  deep paths are now `core.at_rest_format` and `core.at_rest_keys` with no re-export alias or `__all__`; because
  `core.at_rest` imports `KEY_BYTES` from `core.at_rest_format` for its own runtime use, downstream runtime imports of
  `KEY_BYTES` from `core.at_rest` continue to work until they migrate to `core.at_rest_format`. Optional `cryptography`
  remains strictly lazy on every module, and pinned byte-identical format and refusal tests verify unchanged outputs.

- **Journal restart replay and multi-hub restores now live on the reader side in `core/journal_replay.py`; behaviour is unchanged.**
  `replay`, `ReplayResult`, `restore_active_multihub_partitions`, `restore_active_multihub_quarantines`, and
  their private payload/protected-replay helpers move statement-for-statement from `core/journal.py` to
  `core/journal_replay.py` (separate from `core/replay.py`, which reconstructs one task's history for forks).
  `core/journal.py` retains `EventKind`, `MEMORY_KINDS`, `UnsupportedProtectedWriteHistoryError`, and all
  39 writers with no alias or re-export of moved reader-side names. Compatibility: no top-level package
  export changes (`synapse_channel.MEMORY_KINDS` stays in `core.journal`); the deep import path for
  `replay`, `ReplayResult`, `restore_active_multihub_partitions`, and `restore_active_multihub_quarantines`
  moves from `synapse_channel.core.journal` to `synapse_channel.core.journal_replay`.

- **Agent2Agent push delivery now lives in `A2APushNotifier`; behaviour is unchanged.** The notifier owns the
  deliverer, the retry delays, the sleep and the clock. `deliver`, `deliver_all` and `store_request_config` keep the
  previous bodies. Every existing `A2ABridge` constructor parameter stays, the constructor stays keyword-only, and the
  push-config CRUD handlers still delegate to the store. `ConformanceA2ABridge` still calls
  `_store_request_push_config`, which is now one forwarding line, because that caller sits outside this move.

- **Agent2Agent frame correlation now lives in `A2AFrameCorrelator`; behaviour is unchanged.** `A2ARuntime` and
  `build_a2a_runtime` build the correlator and the execution together, and both use the correlator's one lock.
  `handle_synapse_frame` stays a one-line forwarder. `agent` keeps a setter: an assignment after construction is what
  the next forward calls. Every existing `A2ABridge` constructor parameter stays, and the constructor stays
  keyword-only. The execution's lock field remains `transition_lock`.

- **The Agent2Agent access boundary now lives in `A2AAccessPolicy`; behaviour is unchanged.** Construction
  still normalises origins and authorities, in that order, and still refuses an Origin allow-list that has no trusted
  endpoint authority. `auth_token` and `allowed_origins` are now read-only: they return the same values and there is
  no setter. `allowed_authorities` keeps a setter, and a later assignment is stored as given. Every existing
  `A2ABridge` constructor parameter stays, and the constructor stays keyword-only. The HTTP handler reads the bridge's
  current policy on each request.

- **A hub keeps its live checkpoint in one component.** Opening, reopening, anchoring and
  closing that checkpoint behave as before. `serve`, `close`, `bound_address` and
  `wait_until_serving` keep their signatures. No public name changes.

- **A hub keeps its listener in one component.** Binding, publishing readiness and
  clearing the address behave as before. A bind-all listener with no advertised
  host refuses a localhost Host. `serve`, `close`, `bound_address` and
  `wait_until_serving` keep their signatures. No public name changes.

### Fixed

- The test suite clears ambient seat-shell environment variables (`SYN_INBOX_SOURCE`, `SYN_HOME`, `SYN_IDENTITY`, `SYN_PROJECT`, `SYN_TMUX_PROVIDER`, `SYNAPSE_WAITER_PIDFILE`, and `SYNAPSE_AUTO_CONNECT`) for the duration of a test session and restores any prior values on teardown, so tests run hermetically inside an active operator or agent seat shell while tests of environment resolution continue to set them explicitly with `monkeypatch.setenv`.

## [0.99.63] - 2026-11-22

Core 0.99.63 lets the dashboard's Fleet mirror read the advisory export that
the Fleet sync daemon writes: a version-one export may carry a matching
`writer_generation` record in both its envelope and its snapshot, every other
extra field is still refused, and version one is now closed. The coordination
state, journal replay and the hub's client registry stop reading each other's
private state: the state gains a public publication, epoch and expiry port,
and connection capacity, takeover policy and session attributes get their own
owners. Their behaviour is unchanged.

### Changed

- **The coordination state publishes a committed candidate through a public port; behaviour is unchanged.**
  - **The port.** The read-only `SynapseState.epoch_seq` returns the last issued lease epoch. `publication_parts()`
    returns the resource registry and the lease index as a frozen `StatePublicationParts`, which `publish_from`
    adopts from its candidate. `expire_stale(now)` is the one expiry pass, claims first and then offers past the
    default time to live; `heartbeat` and `snapshot` run it.
  - **Why.** `publish_from` read three private attributes of its candidate. It now reads the port, and
    `core/state.py` leaves the structure budget's private-access ledger.
  - **Unchanged.** Every result, the wire and the journal format.

- **A refused durable claim mutation puts the lease epoch back through the state's public port; behaviour is
  unchanged.** `SynapseState.restore_epoch_seq(value)` is the replay and rollback entry point, a plain assignment
  as before. The transaction snapshot reads `epoch_seq` and restores through it, and `core/state_transaction.py`
  leaves the private-access ledger.

- **The bounded exhaustive coordination model reads the issued lease epoch through the state's public
  `epoch_seq`; behaviour is unchanged.** Its seven reads of the private counter go, and
  `tools/exhaustive_coordination_model.py` leaves the private-access ledger. A test now pins the depth-2 count of
  distinct states, which drops if the state fingerprint stops including the issued epoch.

- **Journal replay restores the coordination state through its public port; behaviour is unchanged.**
  `SynapseState.protected_task_held(task)` and `protected_scope_held(task, worktree, paths, path_identity)`, the
  read-only custody queries, are now public under those names, with no private alias. Replay asks them for its
  protected-custody checks, sets the recovered epoch with `restore_epoch_seq` and ends with `expire_stale`.
  `core/journal.py` leaves the private-access ledger.

- **Client connection accounting keeps the socket map and gives capacity, takeover and session attributes their own owners.**
  A name is still taken over only after the cooldown, an oscillation still quarantines the current owner, and the name
  moves to the new socket before the old one closes.

### Fixed

- **Version-one Fleet mirror exports written by the sync daemon (`writer_generation`) are now accepted by `parse_mirror` and the dashboard mirror feed (dated v1 erratum, 2026-11-22).**
  Previously `synapse_channel.fleet_mirror_contract.parse_mirror` accepted only the five base keys in
  both the envelope and `snapshot`, causing `/fleet-observed.json` to refuse every daemon-written
  export carrying `writer_generation`. Under this version-one erratum, `writer_generation` is
  accepted as the sole optional extra key when present in both the envelope and `snapshot` with equal
  values and exact shape `{"version": 1, "device": uint64, "inode": uint64, "marker": 32 lowercase hex}`.
  Documents without `writer_generation` behave identically, every other extra key remains refused at
  both levels, and version one is now closed (any further mirror field requires a version bump).

## [0.99.62] - 2026-11-22

Core 0.99.62 lets a connected seat release its own claims through a
`<seat>-release` sidecar connection. The hub judges the sidecar as the seat: it
never takes over the seat's socket or creates an identity pin, and on a
shared-token or open hub it may release only a claim whose trigger it presents.
An opt-in approval-load policy limits how fast approval requests reach an
approver and flags rubber-stamping for audit. Opposing `applied` and `sealed`
marker records on one attempt surface as a contradiction, a git hook with no
worktree identity skips its release instead of releasing as the seat it was
installed for, and CI judges the structure budget on every pushed commit.
Several modules stop reading other objects' private state; their behaviour is
unchanged. The structure budget's ledger moves to schema 3, which can allow a
private access in one named module only and refuses unused, missing or
cross-module allowances.

### Added

- **An opt-in approval-load policy limits how fast approval requests reach an approver and flags rubber-stamping for audit.**
  - **The flag.** `synapse hub --approval-load-policy FILE` reads an owner-only JSON policy
    (`synapse-approval-load-policy.v1`). It refuses to start on a malformed file, or without `--db`. Its rules are per
    role or per approver: `request_rate` per `window_seconds`, `min_review_seconds` and `max_batch`.
  - **The request tokens.** An approval request may now name `approver=`, `approver_role=`, `batch=` and `summary=`
    (the digest of the evidence summary shown; never its text). Older readers ignore the tokens.
  - **The refusals.** Under a policy, a request is refused before it is appended when a token is malformed, when it
    names no addressee while its sender's project has a rule, or when a limit it counts against is full. Each refusal
    names its reason and is journalled as `verdict_record_refused`.
  - **How requests are counted.** A request addressed to a person also counts against every role that person may
    claim, so spreading requests across a role's members does not evade the role's rate.
  - **What is never refused.** Decisions, and requests already admitted.
  - **The journal.** An admitted request is journalled together with its `approval_load_admitted` row, which holds
    the thresholds in force, in one transaction. The policy is journalled as `approval_load_policy`. A restart
    recounts the window from those rows, by a bounded binary search, without scanning the log.
  - **Security.** This is a rate limit on approval requests and adds two durable-log kinds; `SECURITY.md` states the
    posture change and its residuals.
  - **The flags.** Two read-side attention flags, `approval_fast_decision` and `approval_batch_oversized`, select
    items for audit and decide nothing.
  - **Reports.** `synapse approvals` and the universal receipts show the addressee, the batch and the summary digest.
  - **With no policy declared,** nothing changes.

### Changed

- **Federation bundle peer iteration now uses a public read accessor (`FederationBundle.peers()`).**
  `resolve_domain`, `signing_key_is_peered`, and `diagnose_unresolved_domain` iterate
  `bundle.peers()` instead of reading `bundle._peers` directly, bringing
  `src/synapse_channel/core/federation.py` to zero private accesses. Behaviour is unchanged.

- **Retained protected-path descriptors now expose public frozen `expected` and `owner_uid` fields.**
  Physical protected-write operations in `src/synapse_channel/core/protected_write_file_execution.py`
  read `expected` and `owner_uid` on `ProtectedPathDescriptors` instead of private attributes,
  bringing that module to zero private accesses. Behaviour is unchanged.

- **MCP onboarding now calls the public `ergonomics.cwd_basename()` helper.**
  `synapse_channel.ergonomics` exposes `cwd_basename()` publicly in place of `_cwd_basename`, and
  `src/synapse_channel/mcp/onboarding.py` calls `ergonomics.cwd_basename()` directly, bringing its
  private-access count to zero. Behaviour is unchanged.

- **Git checkout wrappers now expose public helpers instead of reaching into private implementation names.**
  `normalise_requested_path` in `synapse_channel.git.generated_dependency_claims` and
  `fallback_source_for_test`, `select_records`, and `required_unowned` in
  `synapse_channel.git.test_ownership_map` are now public and re-exported by
  `tools/generated_dependency_claims.py` and `tools/test_ownership_map.py`, while eleven unused
  private wrapper aliases are removed, bringing both wrapper modules to zero private accesses.
  Behaviour is unchanged.

- **CLI parser assembly and shell completions now read `argparse` internals through one introspection adapter (`synapse_channel.cli_argparse_introspection`).**
  `src/synapse_channel/cli.py` and `src/synapse_channel/cli_completions.py` call
  `parser_option_strings`, `parser_long_options`, and `parser_subparsers` instead of reading
  `_actions` and `_choices_actions` directly, bringing both modules to zero private accesses and
  confining those standard-library private lookups to the single adapter module in
  `tools/structure_budget.toml`. Behaviour is unchanged.

- **Structure budget schema 3 adds module-scoped `[allowed_private_access.modules]` allowances.**
  `tools/structure_measures.py`, `tools/structure_revision.py`, `tools/check_structure_budget.py`,
  and `tools/structure_budget_walk.py` now support per-module private-access allowances while
  refusing missing module paths (`allowed_module_missing`), unused entries
  (`stale_allowed_private`), cross-module reuse, baseline growth without a
  `configuration` `[[exceptions]]` entry keyed as `"<module path>::<name>"`, unused
  configuration exceptions, and schema downgrades. `tools/structure_budget.toml` advances to
  `schema = 3` with no added allowances or changed ceilings; runtime package behaviour is
  unchanged.

### Fixed

- **Opposing `applied` and `sealed` marker records on the same attempt now surface as a contradiction.**
  Previously a matched independent verification naming an attempt's `applied` marker blob paired
  with a kept `seal` or recomputed `sealed` stop read-back (or symmetrically a matched `sealed`-blob
  verification paired with an `applied` stop read-back) reconciled silently without setting
  `contradicted_seq`. Because an attempt's marker ref is create-only, any opposing marker-blob pair
  on the same attempt now records a contradiction on the first contradicting row (`operation_sealed`,
  `operation_stop_readback` or `operation_verified`) in either arrival order and across restarts,
  surfacing an open critical `operation_contradiction` attention item (whose action wording now
  covers recorded outcomes, markers or verifications) and, under `--ladder`, an
  `incorrect_acceptance` trigger stepping containing scopes down to `A1`. Normal matching marker
  pairs, unscoped verifications, cross-attempt verifications, declarer self-verifications and
  mismatched markers remain uncontradicted. `AttemptLedger.note_seal` now requires keyword-only
  `seq: int` (`>= 1`) and every contradiction site refuses `seq < 1`. Compatibility: on first start
  of this release over an older journal that already holds both opposing marker records for one
  attempt, the operation restores as contradicted (visible in attention and `incorrect_acceptances`
  counts; no retroactive `operation_trigger` row is written on replay).

- **CI judges the structure budget on every pushed commit, not only on the tip.**
  - **The gap.** A fast-forward push carrying several commits was checked only by comparing its tip with the tip's
    parent. A ceiling raised by an earlier commit of the push and kept by the tip went unseen in CI, leaving only that
    commit's local hook to catch it.
  - **The fix.** `python -m tools.check_structure_budget --check --walk-from BEFORE --to SHA` walks the pushed range
    first-parent and judges each commit against its own sources, read from Git objects, and against its own parent's
    ledger. CI runs it on every push to `main`, with the full history fetched.
  - **The anchors.** A previous tip that is not an ancestor is refused, an all-zero previous tip walks from the merge
    base with `--default-branch` and is refused when there is none, a range Git cannot list is refused rather than
    judged as its tip alone, an empty range judges its tip against its parent, and a push of more than 100 commits
    is refused with the command to run by hand.
  - **The four cases.** A commit before the budget is skipped by name, the commit that adopts the ledger is judged on
    its own ledger, and a commit that removes or empties the ledger its parent holds is refused at that commit.
  - **Unchanged.** Pull requests and manual runs keep the check against the parent, and the pre-commit hook is
    unchanged.

- `synapse git-release --resolve-identity` used the name baked into the git
  hook when the worktree had no `synapse.identity`. A hook installed for a
  seat that has since ended kept releasing as that seat and reported that the
  hub could not be reached. With no worktree identity the hook now skips the
  release and prints the manual `synapse release` command. It does not use
  the name recorded when the hook was installed.

- A connected seat can release its own claims through a `<seat>-release`
  connection. The hub advertises `release_sidecar`. The connection is judged
  as the seat: it does not take over the seat's socket, and it does not create
  an identity pin. An existing identity ending in `-release` is a release-only
  sidecar of the name with that suffix removed, and a pin stored under that
  name is ignored. When the welcome advertises the sidecar and that
  registration fails, the hook tries the seat once. On a shared-token hub, or
  a hub with no token, the sidecar may release only a claim whose
  `auto_release_on` equals the commit or merge trigger it presents. A manual
  claim, and a claim of the other trigger, is refused by name. On a per-agent
  token hub the sidecar keeps the seat's full release. A bundle hub judges the
  owner's key while the signature still names the sidecar connection. The
  token audit names both the seat and that connection. A sidecar `RELEASE` row
  names the owner and sets `via`. A release from the seat's own socket stays
  `{"task_id": ...}` only.

- A release sidecar sent its lease epoch from a store named for the sidecar
  connection, so a hub that requires a fencing epoch refused the hook release
  and left the claim held. The sidecar now reads, writes and forgets that
  epoch through the seat's store. It does not keep an epoch under its own name.
  The hook signs with the machine key it shares with the seat. It does not
  create a key, a mailbox cursor, an ownership lease, a token file, a replay
  ledger, or a pid under the sidecar name.

## [0.99.61] - 2026-11-22

Core 0.99.61 lets a stop finish and an attempt reconcile whichever order the
attempt's end and its marker-bearing verification arrive in. A kept `applied`
stop read-back ends its attempt, a verification that names an attempt's marker
binds to that attempt alone and reconciles it as soon as it ends (one without a
marker still reconciles only an ended attempt), and seals, closing read-backs
and independent reconciliation draw on reserves that an executor's 32-row limit
cannot exhaust. The app task queue and the spend ledger migrate earlier layouts
by declared, verifiable migrations, and two first opens at the same moment no
longer fail. A chat is never an approval or a verdict, a task postmortem
attributes a chat only to its bound sender, and no operation can declare a
physical effect.

### Changed

- **An earlier app task queue takes a declared migration that can be verified.**
  A queue of layout version 1 takes the declared migration `app-tasks-2` only when
  its schema is exactly that layout. No published release wrote version 1; only a
  development build between 0.99.26 and 0.99.27 did, and it reports itself as
  0.99.26. The new offerer column, its record in `schema_migrations` and the new
  layout version are one transaction, and `synapse verify-result migration`
  confirms the result against the schema digest the app task guide publishes. A
  version 1 queue whose schema was changed is now refused unchanged; before, the
  column was added regardless and the version was set outside the column's
  transaction.

- **A 0.99.35 spend ledger takes a declared migration that can be verified.** The
  ledger's first open re-keys each stored answer to its window, as before, but as
  the declared migration `spend-ledger-2`. It applies only when the ledger's schema
  is exactly the one 0.99.35 wrote, records itself in `schema_migrations` in the
  same transaction, and `synapse verify-result migration` confirms the result
  against the schema digest the CLI guide publishes. A 0.99.35 ledger whose schema
  was changed is now refused unchanged.

### Fixed

- **Stop completion and independent reconciliation keep reserved capacity beyond an operation's 32-row executor limit.**
  Previously `OperationLedger` shared one 32-row counter across outcomes, verifications, seals and
  stop read-backs, so an executor publishing 32 outcomes could block `seal`, closing read-backs and
  independent verification with `record_limit` and strand the stop. General rows (outcomes,
  declarer self-verifications, non-reconciling verifications and `unread` read-backs) remain capped
  at 32, while stop-completion and reconciliation paths now draw from bounded reserves sized to the
  operation's approved attempts and recorded stop listings: `1` seal per opened attempt, `1`
  terminal read-back (`sealed`, `applied` or `unsealable`) per listed `(stop_seq, attempt_id)`
  pair, and `2 + 2 * k` independent reconciling, closing or post-close contradicting verifications
  (`sender != declarer`, where `k` is the opened attempt count), all restored in journal sequence
  order. Refusals keep reason code `record_limit` and name the exhausted bucket in `payload`.

- **Reconciliation of a marker-bearing attempt no longer depends on reconnect order or leaks across attempts.**
  Previously `AttemptLedger.note_verification` ignored `evidence` and reconciled only attempts
  already ended at arrival, so an independent marker-bearing verification arriving before a
  reconnecting stopper's `seal` or closing `stop_readback` (or executor's terminal `outcome`) was
  forgotten and left the stop stuck in `no new effect`, while a delayed verification carrying an
  earlier attempt's marker could reconcile a later ended attempt under the blanket loop.
  Independent `observed`/`absent` verifications now classify `evidence` into `unscoped` (no
  non-empty `marker_object`: preserves existing ended-only reconciliation), `matched`
  (`marker_object` recomputes to one attempt's `applied` blob, or `sealed` blob for `absent`: binds
  exclusively to that attempt, recording it as marker-observed if still open and reconciling it the
  instant any end record arrives without ending or sealing open attempts or touching other
  attempts), or `mismatched` (reconciles nothing, with no blanket fallback). Both live handling and
  journal replay pass the same digest-filtered evidence map. Upgrading restores any older journal
  where an earlier attempt's marker-bearing verification previously reconciled a later ended
  attempt with that later attempt unreconciled (`earlier_attempt_unreconciled` until observed).

- **A task postmortem attributes a chat only to its sender.** The hub journals a
  chat frame's fields as they arrived, and the postmortem read a chat's `from`,
  `author` or `owner` before its `sender`. So a seat could send a chat that named
  the task owner in those fields. It then counted as the owner's reply, hid a
  message the owner never answered, and entered the task timeline under the
  owner's name. A chat's actor is now the `sender` the hub binds to the
  connection. The hub never wrote `from` on a chat; only synthetic test events
  did, and those now use `sender`.

- **A kept `applied` stop read-back ends its attempt as effect-present instead of stranding the stop.**
  When an executor landed a Git `applied` marker and went silent before reporting an outcome,
  `AttemptLedger.note_readback` left the attempt open, so a later independent `absent` /
  `not_verified` observation after the branch moved could not reconcile the attempt and stranded
  the stop at `no new effect`. A kept `applied` read-back whose marker recomputes to `applied` for
  a listed attempt now ends the attempt in the new wire state `applied` (not `sealed`, keeping it
  listed until independently observed, refusing late seals as `attempt_ended`, and reporting it as
  `ended, unreconciled` in operation reports). Independent observation reconciles the stop to
  `at rest`, while the operation refuses any second attempt as `earlier_attempt_unreconciled`
  without closing until an independent `verified` verification arrives (an operator moves forward
  after a moved branch by declaring an explicit successor operation). An executor outcome claiming
  `not_started` against a recomputed `applied` marker surfaces an `operation_contradiction`
  attention item and, under `--ladder`, an `incorrect_acceptance` trigger in either arrival order.

- **Two commands opening an app task queue at the same moment no longer fail.**
  Two first offers into a new queue failed on its directory or on its tables, and
  two openers of a version 1 queue failed on a duplicate column. The directory,
  file and layout are now created once and the migration applies once; the file
  is created owner-only instead of being restricted after SQLite creates it, and
  an empty queue file left by such an opener is completed rather than refused.

- **Two hubs or commands opening a new spend ledger at the same moment no longer
  fail.** The second open failed on an existing table and reported the ledger as
  not a valid database. The layout is now created once under an immediate
  transaction, the file is created owner-only instead of being restricted after
  SQLite creates it, and an empty ledger file is completed rather than refused as
  unversioned. A version 0 database that already holds tables is still refused.

### Security

- **No operation can be declared with a physical or equipment effect, and the
  security policy says so.** An operation record declares one of five software
  effects, each with a verifier that reads its own system of record, and any
  other effect is refused. A test now pins the five, refuses equipment-like
  effect names, and checks that the security policy and the wire protocol name
  the same five. The policy names the remaining trust: SYNAPSE cannot tell from
  the record that work declared under a software effect moves equipment, so an
  application that drives equipment must refuse such a declaration itself.

- **A chat is never an approval, a verdict or a declaration, and a test now pins
  it.** On a real hub, a seat sends canonical approval, evidence and verdict
  bodies as room chats, as direct chats and as raw chat frames that also claim a
  note `kind`, `text` and `author`. No approval, verdict, declared object,
  approver-kind row, attention item or receipt results. The same bodies sent as
  typed progress notes by the proper seats reach every one of those readers. The
  wire protocol and the security policy state the rule. The code already behaved
  this way; nothing in the hub changed.

## [0.99.60] - 2026-11-21

Core 0.99.60 makes the event log safe to read beside a running hub and adds a
forward event feed for memory consumers. The log records its store format, and a
release refuses a log written by a newer format before it reads or creates any
table: `synapse hub` exits 78, which the hub units do not restart on, and a log a
crashed hub left is checked read-only. Offline readers, `synapse event-query`, the
dashboard's feeds and twenty-seven analysis reports open the log read-only, so
they never write the live journal or block the hub's writer. The forward feed
(experimental) serves findings and marked undirected chat to a consumer that
holds the `feed-read` grant, after a cursor bound to the hub and its journal
instance, and the consumers' acknowledgements hold compaction until the operator
releases them. A new mailbox waiter starts at the hub's current sequence instead
of replaying old personal traffic, and says how many earlier messages are
addressed to it. A Grok wake reads only what Grok is doing now.

### Added

- **The event log records its store format, and a release refuses a newer one.** The
  log's SQLite header (`user_version`) and a one-row `store_format` table hold the format
  and the release that last raised it; this release writes format 1. A release that
  finds a higher format refuses the log before it reads or creates any table, and
  changes nothing: `synapse hub` exits 78, and the generated and shipped hub units do
  not restart on 78. A log that a crashed hub left with a `-wal` is checked
  read-only, so the refusal does not fold that WAL into the log. Every other
  command that opens the log, and the
  plaintext-to-SQLCipher conversion, refuses it the same way; the encrypted copy
  records this release's format. Releases from before this one do not read the
  format, so a downgrade below it is not guarded, and the deployment guide's upgrade
  steps now keep an offline copy of the stopped log as the way back.

- **Offline readers can open the event log read-only.** `EventLogReader`, in
  `synapse_channel.core.persistence_reader`, opens an existing log with SQLite's
  `mode=ro`. It never creates, migrates or writes the log, refuses a missing file,
  a path that is not a regular file and a file without the event table, refuses a
  newer store format, and in WAL mode
  never blocks the hub's writer. It offers the writer's read methods and decodes
  rows the same way; an SQLCipher log is read with its key file. `synapse
  event-query` now reads this way. Before, it opened the hub's writer, which wrote
  the format record into a log from before the store-format floor.

- **A forward event feed for memory consumers (experimental).** A consumer reads the
  hub's findings and its marked chat (undirected, untagged chat that begins with
  `Finding:` or `Decision:`, or with the markers `synapse hub --feed-chat-marker`
  names instead) through `history_request.feed_query` on its own
  authenticated connection, in bounded ascending pages, and acknowledges what it has
  ingested with the new `feed_ack` frame, which the hub journals durably and never
  moves backwards. Each row carries the canonical SHA-256 of its payload. The cursor
  is bound to the hub and to a new journal instance: 16 random bytes in the store's
  format record, written once and never by a reader. A cursor of another instance is
  answered `source_changed`, and the consumer rebinds deliberately. The new
  `feed-read` permission is granted per kind; the hub needs a journal and a
  configured `--hub-id`. `synapse feed read` and `synapse feed ack` drive it. A
  journal copied back from an older file outside the hub keeps its instance and is
  refused only while it holds fewer rows than the cursor. `synapse compact` never
  deletes above the lowest acknowledgement of a consumer that holds one, unless
  `--release-feed-consumer NAME` leaves a gone consumer out, until it acks again,
  or `--past-feed-acks`
  passes them all; a run that removes a row, or passes a consumer,
  journals the floor it applied with the consumers it held at or passed, and a page
  whose cursor lies below that floor carries `retention_gap`. A consumer that kept only a legacy, sequence-only position binds
  it once with `feed_bind` (`synapse feed bind`), by the payload digest of the
  last row it ingested and, when it kept it, that row's sequence; a row the feed
  would not serve it, or a digest that matches several rows, binds nothing.

### Fixed

- **A new mailbox waiter does not replay old personal traffic.** The first
  `syn-wait` or `synapse arm --mailbox` with no cursor file anchors at the
  hub's current sequence. It says how many earlier messages were addressed to
  that name, or that none were. Personal history stays in the journal.
  `--since 0` asks for it, including a message sent to the identity before
  the first arm. Mail for a role the waiter holds is still replayed. An
  unreadable cursor file stops the waiter instead of replaying everything.

- **The dashboard's feeds read the journal read-only.** Every store-backed
  dashboard feed opened the hub's writer on each request against the live journal;
  it now opens the read-only reader, so a feed request never takes the writer's
  path or writes the journal. `synapse entitlements suggest-compute`, `synapse
  merkle checkpoint --verify` and `synapse multihub observe` read the same way.
  Journal replay, checkpoint verification and the peer fetcher accept either the
  writer or the reader through `ReadableEventLog`, and the reader gains
  `get_operation`.

- **Offline reports no longer write the journal they read.** Twenty-seven readers
  of a hub's event log opened the hub's writer and now open it read-only. They are
  the accounting, adaptive TTL, approval, capability-observation, reliability,
  trust-graph, yield, fleet-health and session-metric reports; causality and its
  federated, health and OpenTelemetry views; the cross-repository graph; memory
  recall; Merkle roots and proofs; operation reports; postmortems; replay and
  reproduction; native-message queries; `synapse attention sync`, `synapse ingest`,
  `synapse verdict status`; the SQLCipher check of `synapse doctor`; and the
  effect suite's journal reading. On a log from before the store-format floor each
  of them wrote the format record before reading. `synapse ingest` and the effect
  suite's journal reading, given a path where no journal exists, created an empty
  one there; they now refuse it.

- **A Grok wake reads only what Grok is doing now.** A numbered line or the
  word "approve" in an earlier answer made the whole pane read as a chooser,
  so a wake waited while Grok sat idle with an empty composer. A Grok pane is
  now read from its last finished turn on, the line `Worked for <time>`. While a
  turn runs, the spinner line comes and goes, so a wake could be pasted between
  two frames and Enter then queued it. Grok's running-turn footer
  (`Ctrl+c:cancel`, `Enter:send now`, `Ctrl+;:queue`) now counts as busy.

## [0.99.59] - 2026-11-20

Core 0.99.59 adds seats that survive a crash or a reboot. `synapse seat-hold`
holds a seat's dedicated name for its agent's whole lifetime without displacing
a live holder; a session ledger records every agent session on a Linux host; and
`synapse ledger restore` starts again the seats a crash or a reboot cut, behind
the holder, from an empty environment, within the host's headroom, and with an
honest record when it is interrupted. A restored seat's token file ends with its
holder, and the next restore sweeps the file a killed holder left. It fixes a
Grok wake whose hint wraps over the composer box, re-checks a changed gate grant
file, refuses an upstream length before parsing it, lets notification ledger
readers share the state root, keeps label refresh hooks off the pane, keeps the
test suite off a hub already running, keeps a group seat's tab form, defaults a
task's project only at creation, and keeps a verification's 32-hex attempt id.

### Added

- **One live holder per seat.** `synapse seat-hold --identity ID --nonce N --
  <agent>` holds the seat's dedicated name, `<identity>-seat`, for the agent's
  whole lifetime, and starts the agent only once the hub has accepted it. The
  name is registered without a takeover and without an ownership-lease token,
  so a live seat is never displaced and a second copy is refused (exit 75). On
  Linux the agent is the holder's child with a parent-death signal, so it never
  outlives its holder; it runs in its own process group, which the holder
  signals when it ends. A dropped connection is registered again without a
  takeover, and a refusal that outlasts the hub's keepalive window ends the
  seat, and a stop does not wait for a registration in flight. A private
  marker named by the nonce says `held` while the agent is being started, then
  one final word: `ready` once it has started, or `refused`, `unavailable`,
  `unsupported` or `failed`. An agent that cannot be started with its fence is
  never run (exit 70). The fence's library is resolved before the fork, so the
  child loads nothing. Other platforms are refused by name, and an unreadable
  token file is refused with exit 2. When the holder ends, it removes
  `--token-file` only when that path is this start's
  `<marker-dir>/<identity-key>.<nonce>.token`. A hub reconnect leaves the
  file, and a caller's own token file is left in place. A holder killed
  outright leaves that file until the next restore sweeps it, or until the
  private runtime directory is cleared at logout or reboot.

- **Restore a cut seat without evicting a live one.** `synapse worker-session
  --restore --identity ID -- <agent>` starts the agent in tmux behind
  `synapse seat-hold`, and goes on only when the holder's final marker says
  `ready`. A seat whose tmux session exists, or whose name a live connection
  holds, is left alone (exit 75); a hub that cannot be reached, an agent that
  cannot start, or no final answer stops the restore (69, 70 or 78) and ends
  the session it created. The holder's final word is awaited for 35 s: twice
  its registration timeout and an allowance for its start on a loaded host.
  The waiter and the session record get the holder's command. Nothing
  re-runs that command after the holder returned. A new start is a new
  restore, with a new nonce and a new file. The provider, its wake
  patterns and the managed Codex update setting come from the agent's own
  command after `--`, never from the seat's name, which can name another
  provider. With `--no-attach`, the restored pane is recorded and this
  terminal is not attached to it, for a caller that has no terminal to give
  the seat; `--no-attach` without `--restore` is refused (exit 2).

- **A session ledger on every host.** `synapse ledger show` lists this host's
  agent sessions from `$XDG_STATE_HOME/synapse/ledger/`, schema
  `synapse.session-ledger.v1`. Each row is keyed by boot, PID and start ticks.
  `seat-hold` and `worker-session` write each agent's start and its real end
  (exit status or signal), and a seat's stopped waiter is recorded too. A line
  is numbered and appended under one lock, never partly written, and a
  launcher waits for the lock about a second at most, so the ledger never
  delays a seat. The ledger refuses to live inside a git or coordination tree,
  and never stores an argument vector, other environment variables, screen
  text or a token. `ledger snapshot` records the sessions nobody launched, the
  vendors' native session ids, and the ends of sessions that are gone or were
  cut by a reboot; a failed tmux query writes nothing. `ledger read-v0` reads
  the interim tool's v0 files. There is no retention yet: every monthly file
  is kept.

- **Restore the seats a crash or reboot cut.** `synapse ledger restore` plans
  from the ledger which seats start again: each identity's last row on this
  host that a reboot cut or whose launcher vanished, from the previous boot by
  default, never one that really ended. A row the collector alone saw end, or
  whose last two restores could not start the agent, needs `--only`. A row
  without a resume handle, with a permission profile, a lost working
  directory or a tmux name in use is held back. Without `--execute` it is a
  dry run that writes nothing; it only counts stale token files a cut holder
  left that are older than the marker wait plus 120 seconds, and never prints
  a name or a value. With `--execute` one run at a time holds `restore.lock`
  and, while holding it, before it plans, removes those regular files when
  their name is `<safe-key>.<nonce>.token`, this user owns them, they are
  older than that bound, and no live `seat-hold --nonce` process of this user
  still holds that nonce. A younger file is left, and a host whose process
  table cannot be read sweeps nothing and says so. It then holds its own hub
  connection as `<host>-restore-planner`
  (45 s up before the first start, an answer within 5 s before every start, a
  drop starts the wait again, another hub stops the run), waits for headroom
  (memory, load, memory pressure, 30 s spacing; a host may only tighten
  these), and starts each seat with `worker-session --restore --no-attach` in
  its own directory and a listed environment. Each outcome is recorded on the
  old row, with the new row once it is seen.

- **One Synapse process per held seat.** `synapse seat-hold --wake-session S`
  also runs the pane's waiter, in its own process: the wait loop in one
  thread, and each wait on that thread's own event loop, so a slow wait never
  delays the holder's registration. While the agent runs, the holder's own
  output goes to a private log beside its marker (0600, rotated once at 4 MiB),
  never to the agent's terminal. A waiter that stops leaves the seat running and
  records why. `worker-session --restore` uses it, so a restored seat needs no
  separate `agent-tmux wait` and its `synapse wait` child. `--nonce` is now
  optional: without it a fresh one is made.

- **A pane waiter that never displaces a live one.** `synapse agent-tmux wait
  --first-no-takeover` joins an existing session only, and registers the pane
  waiter's name without a takeover until one wait has held it. A live
  connection on the name ends it with exit 6, and it wakes nothing; a
  `synapse` too old to wait without a takeover ends it with exit 2, rather
  than wait with one. The guard drops only when a wait writes
  `synapse-wait: registered <name>` on standard error, which `synapse wait
  --no-takeover` now does once the hub has accepted the name; an exit code
  alone never drops it, since a timeout's 2 is also a usage error. Once a wait
  has held the name, later waits re-arm with a takeover as before. A restored
  seat's waiter starts this way.

- **A restored pane starts from an empty environment.** `synapse
  worker-session --restore` runs the seat holder behind `env -i` and a fixed
  list of names taken from its own environment, never from the tmux server's,
  so a server that already runs with a stale `SYN_HOME` or an `XDG_STATE_HOME`
  inside a repository cannot redirect the seat. `synapse ledger restore` gives
  its child the same list. A hub token given without a file reaches the holder
  in a private `0600` file beside its marker, which is removed when the seat is
  not held; it is never in the environment or on a command line.

- **An interrupted restore tells the truth.** The first `SIGINT` or `SIGTERM`
  to `synapse ledger restore --execute` starts no further seat: the seat being
  started finishes within its usual bound, its real outcome is recorded on its
  row, and the run exits `130`. A second signal, or that bound, ends the
  child's whole process group and records `interrupted`, so no process is left
  behind and no start goes unrecorded. Before each start the planner now waits
  for the hub's grace first, then for headroom, then asks the hub once more,
  so a start never goes on a headroom reading taken before a long wait for the
  hub.

- **A seat's own late end corrects the snapshot.** When `synapse ledger
  snapshot` finds an agent gone just before its launcher writes the agent's
  own end, the launcher's end now names the snapshot's line, read under the
  same hold of the ledger's lock, and replaces it. A seat ended on purpose then
  reads as ended, and `synapse ledger restore` does not start it again. A
  reboot's cut is never replaced, and an end written across a month's turn is
  not corrected.

### Fixed

- **A Grok wake whose hint wraps over the composer box is no longer lost.** The
  fixed wake hint is longer than one row of Grok's boxed composer, so the box
  wrapped it with its edges between the words. The wake no longer saw its own
  pasted hint: it took the hint as delivered, and the next wake only queued
  while the hint stayed in the composer until someone pressed Enter. The hint is
  now matched across the box edges; Grok counts a hint as delivered only when an
  empty composer row is visible; and a composer that holds exactly the hint
  while the registry lost its stage is submitted, never pasted a second time.

- While the gate is running, a changed listener grant file is checked again.
  A file that now grants a tool the seat's entry does not list answers `503`.
  An unchanged file is not read on every request.

- An upstream `Content-Length` wider than the decimal width of the buffered
  response bound is a `502`. It is not parsed as an integer.

- A read of an existing notification ledger takes the state root's shared
  lock, so two readers on POSIX no longer report that the root is busy. On
  Windows that request takes the exclusive byte lock, so readers there still
  exclude one another. The read still refuses a damaged root and does not
  initialise it. A write, and the first admission of a root that is not yet
  initialised, keeps the exclusive lock.

- The label refresh hooks print nothing and exit zero, including when the
  error log cannot be created. Each session carries its own `sh -c` script,
  so one label does not replace another's, and no script file is written.
  Errors are appended to `label-hook.log` under the state directory, and a
  log over 256 KiB is moved to `label-hook.log.1`.

- The test suite sets `SYNAPSE_URI` to a closed loopback port, so a test that
  omits a hub address cannot reach a hub already running on the machine.

- A seat whose project is its group keeps the tab form `<abbreviation> ·
  <vendor>`. `synapse label --refresh` leaves a title set by hand and records
  `operator` in `@synapse_label_title_owner`. A refresh compares the title
  with the one the command last wrote, not with the title it would write now.

- `synapse task declare` with no `--project` sends the project of a
  `PROJECT/name` identity as the default used when the task is created. A
  re-declare with no `--project` keeps the task's scope. A bare identity
  still declares an unscoped task.

- A verification record keeps a 32-hex `attempt_id` with its other digest-shaped
  evidence. A 32-hex value under any other key is still dropped, as is every
  value that is not 40 or 64 lower-case hex.

## [0.99.58] - 2026-11-19

Core 0.99.58 adds a hard-linked generation chain for conditional deployments and
verifies generation-chained deployments with service start records; documents the
remote Grok connector and keeps a remote status inside its granted project with
its mailbox count; lets each `synapse mcp-gate` seat list the tools it may hold
and bounds the gate's number parsing; and makes three tests wait on proofs instead
of clocks.

### Added

- `synapse_channel.core.generation_chain` and
  `synapse generation head|read|publish|seal` implement the
  `synapse-generation.v1` hard-linked 20-digit generation chain
  (`gen-<20 digits>.json`) in owner-only local directories (refusing symlinks,
  loose permissions, and NFS/CIFS/SMB/FUSE filesystems via `statfs`), syncing
  `.partial` files and the chain directory on publication, carrying the base
  generation's artefact forward (or 64 zeros at generation 0) when sealing, and
  refusing gaps below the head or non-canonical slot bytes.

- `synapse_channel.result_verification_effects.verify_deployment`
  (`ServiceStartRecord`, `synapse-service-start.v1`) and
  `synapse verify-result deployment` gain generation-chain verification
  (`--chain`, `--start-record`, `--base-generation`, `--base-artefact-sha256`,
  `--artefact-sha256`, `--attempt-id`, `--revision`) alongside legacy `--report`
  mode, verifying pre-state digests (including 64 zeros at generation 0), slot
  ownership/kind/artefact at `base + 1`, and strict canonical start-record
  convergence while suspending non-converged or unrecognised start records as
  `observed`/`not_checked`.

- **Remote Grok connector.** A Grok client on another computer uses the loopback
  HTTPS MCP listener, one issuer subject pinned to one seat, and an owner-only
  stable bearer that `synapse mcp-gate` exchanges for the current hub token.
  Directed mail for a local pane is woken by `synapse waker`; a seat without a
  pane keeps a directed mailbox waiter. `synapse_status` includes the project's
  online peer names. See [remote Grok connector](docs/grok-remote.md).

### Changed

- **Remote status counts stay inside the granted project.**
  `ProjectMcpViews.status` counts only that project's claims, resources and
  agents, and `waiter_online` is this identity's own waiter. The mailbox count
  comes from one bounded who snapshot. When that snapshot does not arrive, the
  other fields still return and `mailbox_pending_available` is false.

- **`synapse mcp-gate` seats list their tools.** Each `seats[]` entry of the gate
  configuration names the tools that seat may hold, and the gate refuses to start
  when the listener grants a seat a tool its entry does not list. A tool that
  changes work is held through the gate only when the operator lists it; the fixed
  messaging-only rule of 0.99.57 is replaced.

### Fixed

- `synapse mcp-gate` refuses a `Content-Length` longer than seven digits and a
  chunk size that is not one to eight hex digits with `400`. Before, a very long
  length logged a traceback, and `0x`, `_` or space in a chunk size was accepted.

## [0.99.57] - 2026-11-19

Core 0.99.57 adds `synapse mcp-gate`, a stable-bearer gate that lets a remote MCP
client with one static secret reach the authenticated HTTP listener; keeps
`ollama` and `tiered` workers on the operator's declared local endpoints; ranks
local model candidates first and never routes to metered use without an explicit
reference; seals the remaining attempts of a standing stop; and records a
deployment's generation chain on an operation declaration.

### Added

- **`synapse mcp-gate`: a stable-bearer gate in front of the authenticated HTTP
  MCP listener,** for a remote client that can keep only one static secret. The
  gate checks a 256-bit bearer on every request, stored as a digest that expires
  after 90 days. It replaces the bearer with the seat's current issuer token and
  forwards one request per connection, with allow-listed headers, to the listener,
  whose certificate it pins. Its framing is strict, its deadlines are total and
  its connections, sessions and responses are bounded. It refuses to start for a
  seat holding a work-changing grant. See [MCP bearer gate](docs/mcp-gate.md).

- Operation declarations (`operation_record` `declare` and
  `synapse operation declare`) accept a generation-chain deployment target
  (`chain`, `start_record`, `base_generation`, `base_artefact_sha256`,
  `artefact_sha256`, `revision`, requiring 64 zeros when `base_generation` is `0`)
  alongside the existing `report`+`revision` target, and an optional starting
  schema digest (`base_schema_sha256`) on migration targets, refusing mixed target
  shapes and preserving all declared fields across journal replay.

### Changed

- **Provider routing ranks declared local candidates first and never falls back to
  metered use on its own.** `ModelCandidate` gains `locality` (`"local"` or
  `"hosted"`, default `"hosted"`), and every local candidate ranks before every
  hosted one; inside each tier the order is unchanged and the choice's reason
  names the tier. A hosted candidate with a priced quote is now excluded with
  `metered_without_reference` unless `TaskProfile.metered_ref` names the explicit
  choice of metered use. Callers that route among priced hosted candidates must
  set `metered_ref`.

- **`ollama` and `tiered` workers now refuse non-local endpoints.** Every HTTP
  tier's base URL (the `ollama` model, and `tiered`'s SLM and HEAVY tiers) must be
  on the operator's local endpoint list, checked when the worker is built; an
  undeclared one is a configuration error. Before, a hosted base URL with a key in
  the environment sent paid calls without `--allow-paid-api`, a budget or a quote,
  and `tiered` escalated to such a HEAVY tier per prompt. The list is an
  owner-only `synapse-local-endpoints.v1` file named by
  `synapse worker --local-endpoints FILE` or found at
  `$XDG_CONFIG_HOME/synapse/local-endpoints.json`; without it only the local
  Ollama default is declared. Loopback is not assumed local. A hosted model is
  reached only through a named paid profile. `SynapseLLMWorker` gains
  `local_endpoints=`.

### Fixed

- `operation_stop` answers `already_stopped` with the standing stop's
  `standing_seq`, `epoch`, computed `state`, and the attempts from that standing
  stop's recorded `listed` set that remain neither `sealed` nor independently
  `reconciled`. Plain `synapse operation stop` continues to exit `1` on
  `already_stopped`, while `synapse operation stop --seal` seals and reads back
  those remaining attempts under `standing_seq`, prints `request key:` on every
  exit path once the hub link is entered, and treats a concurrent `attempt_ended`
  refusal on `record="seal"` as non-fatal so `stop_readback` still closes the
  stop. The hub recomputes `sealed` and `applied` read-backs from the attempt
  marker, marks the attempt `sealed` when a kept read-back's marker recomputes to
  `sealed`, returns the already-kept row without writing a second row when
  `(stop_seq, attempt_id)` repeats the same result (refusing `readback_closed` on
  a different result after closure), and surfaces an executor `confirmed_done`
  claim against a `sealed` marker as a critical `operation_contradiction`
  attention item and, under `--ladder`, an `incorrect_acceptance` trigger.

- `synapse doctor` names `XDG_DATA_HOME` as the holder of the pinned machine key.
  Redirecting that variable creates a second machine key, and a hub that already
  pinned the seat refuses the new key with close code 4013.

- The first-minute demo timeout tests no longer probe port 0. That value is mapped
  to port 80 by the WebSocket client, so a listener there can satisfy a test that
  must time out. The tests now wait on a loopback port that was bound and then
  closed, and they still raise `TimeoutError`.

- The pane-bridge tests unlink the private tmux socket `kill-server` leaves
  behind. A `synapse-test-*` socket is removed only when no server answers on it.

### Security

- GitHub withdrew GHSA-fc5q-39xc-vjpf on 2026-11-18. npm audit reports no
  picomatch findings in the cockpit, JavaScript client, and VS Code extension
  locks, so the development-only exception for that advisory is removed.
  `tools/npm_audit_gate.py` warns when an active exception is not used by any
  audited lock. An expired exception still fails the audit.

## [0.99.56] - 2026-11-18

Core 0.99.56 applies a setup plan from the dashboard, once and only after an
explicit confirmation, with a receipt for every outcome; adds a wait that never
displaces a live holder; keeps one seat's environment out of a new tmux server;
reads a hub inbox from its newest page; and listens on one port for every
address of a host name.

- **Setup from the dashboard.** `POST /setup/apply` applies an issued plan once
  through the command line's executor, after the host is inspected again;
  `GET /setup/receipts.json` reads the receipt chain; the cockpit's setup
  assistant offers an **Apply** step. `synapse setup apply` names a directory
  it refuses, with its mode and one safe fix.
- **Seats.** `synapse wait --no-takeover` registers only a free name and exits
  `6` while a live connection holds it. A new tmux server keeps only a fixed
  set of global variables.
- **Fixes.** The inbox reads the newest page when no cursor is stored; a stop
  lists every attempt that is neither sealed nor reconciled; private setup
  directories are created `0700` whatever the umask; `synapse hub --port 0`
  binds every address of its name to one port.

### Added

- `synapse setup apply` names a directory it refuses. The application receipt gains `refusal`: the absolute
  path, the reason (`not_a_directory`, `foreign_owner` or `group_or_world_writable`, the first that holds),
  the mode and the one remedy, `remove_group_other_write`, offered only for a writable directory the runner
  owns. `apply` prints one line on standard error with the fix, for example
  `fix: chmod go-w -- /home/you/.local`, and changes nothing on the directory. The receipt carries its own
  version for this field, `synapse-setup-receipt.v2`; every other setup document stays `synapse-setup.v1`,
  and strict verification reads a successful receipt of either version.
- With setup served, the cockpit's setup assistant offers an **Apply** step to a login holding
  `setup_plan` and `setup_apply`, outside a peer scope. It previews the plan the dashboard issues (each
  change, its disruption and reversibility, and "the hub (process N) is restarted" for a restart), applies
  it once only after an explicit confirmation, and reads the apply's receipt back from the chain before
  saying anything: **applied** only for an `applied` receipt whose every change is `satisfied` afterwards,
  **refused** for a refusal, **unknown** otherwise. A replay of the same plan is refused and shown as
  refused. The assistant's header says it applies only what is confirmed while the step is offered.
- With setup served, `GET /setup/receipts.json` gives an admin the setup receipt chain: the newest 100
  receipts, newest first, with the chain's `count`, or one by `?sequence=N` (404 for an unknown one, 400
  for a malformed one, 503 for an unreadable chain).
- With setup served, `POST /setup/apply` applies an issued plan once, through the command line's executor.
  The dashboard re-inspects the host and rebuilds the command line's plan, and takes the plan's one use only
  when that plan is still the one it was bound to. It then builds the command line's authorisation on the
  server:
  - its nonce is derived from the confirmation nonce;
  - its life is the plan's remaining time;
  - its restart authority is the plan's hub process id.
  Its own process is protected. The browser sends no authorisation, process id or path.
  - **Receipts:** `authorised` is recorded before any effect, and an unwritable chain refuses before one.
    The outcome is `applied`, `partial` or `refused`, with each effect's `after` read by a fresh inspection
    after the apply.
  - **Refusals:** a changed host is `drifted`; a used, unknown, mismatched or expired plan, a blocked effect
    and the executor's own refusals are each a receipt naming why.
  - **No effect:** a plan with no effect is `already_satisfied`, and nothing is run.
- **A wait that never displaces a live holder.** `synapse wait --no-takeover`
  registers only a free name. When a live connection holds the name, the wait
  exits `6` and holds nothing, whether the hub refuses the name at the handshake
  or just after the welcome. A reserved name still reads as a refusal (`1`),
  and a wait without the flag keeps taking its own name over as before. A
  restore can build on this so that it never evicts a running seat.

### Changed

- The setup receipt chain gains the apply's reasons: `plan_blocked` (the command line's own code),
  `plan_not_found`, `plan_mismatch`, `plan_replayed` and `apply_unavailable`. `apply_unavailable` is the
  executor's lock, ledger or platform refusing before any effect, never `effect_failed`. A receipt's
  configuration generation may be absent only in a refusal. An apply refused before the plan's one use
  names the plan the request named, and no generation.
- The commit-message gate matches a coordination record name by its shape: any capitalised record
  prefix, one or more segments joined by `_`, then `_` and a dashed date or a compact stamp such as
  `20261118T181923Z`. The first rule knew eight prefixes and the dashed date only, so a compact stamp
  or another prefix passed. The history audit applies to each commit the rule version its own copy of
  the gate carries (`commit-body-policy-v2`, else `-v1`), so published history stays valid.

### Fixed

- **A new tmux server no longer hands one seat's environment to every seat.**
  Every session copies the server's global environment, and the first server
  took whatever its starter had: a launcher service's `TMPDIR` and
  `XDG_*_HOME` directories, its seat identity, and systemd's per-service keys.
  Right after Synapse starts a server, before any session exists, it now
  unsets every global variable except a fixed set for the user, the locale and
  the desktop session. Without a user manager, or when the service start is
  refused, the server is started in place and reduced the same way. Names
  listed in `SYNAPSE_TMUX_SERVER_KEEP_ENV` are kept, so a deliberate
  `XDG_DATA_HOME` keeps the machine key where the hub expects it. Dropped names
  are logged at debug level, never their values. A running server is not
  changed.
- `synapse setup apply`, and the dashboard's apply, refused every change on a
  host whose umask lets the group write (Ubuntu's default, 0002) when `~/.local`
  did not exist yet. The setup ledger created it with the umask's mode, and the
  executor then refused it as not private. Every private directory that
  creates its missing parents now creates each one `0700`, whatever the umask;
  a directory that already exists is not changed, so a group-writable
  `~/.local` the person already has is still refused.
- `operation_stop` now lists every attempt in an unclosed operation of the
  stopped scope that is neither `sealed` nor independently `reconciled`, rather
  than omitting attempts ended by their executor's own outcome report. An
  attempt whose executor reported `not_started`, `confirmed_failed` or
  `confirmed_done` before the stop is therefore still listed, sealed by
  `synapse operation stop --seal` for marker-bearing effects (preventing a late
  or in-flight push from landing after `at rest`), held at `stop requested` as
  `unsealable` for unmarked effects until another identity observes it, and
  counted towards `actor_of_scope` on `operation_resume`.
- `syn-inbox --source hub` for an identity with no cursor reads the newest
  page and records the journal tail. It used to start at sequence 0 with at
  most 100 messages, so the first page was the oldest window of the log.
  A stored cursor still pages forward. An explicit `--since`, including
  `--since 0`, names the known hub and pages forward from that sequence.
  Sequence 0 with an empty hub id remains the newest page. A caller that
  means the beginning, including an MCP inbox page with no hub id, names the
  known hub and pages forward. The connection waits 30 seconds for the hub's
  welcome, on one attempt. Five seconds expired under load before the welcome
  arrived, and the read failed with no close code. A welcome that never
  arrives still fails on that one attempt.
- A shared-port bind that cannot place every address on one port is a
  classified error. It remains an `OSError`, and its code is `shared_port`.
- `synapse hub --port 0` listens on one port for every address its host name
  resolves to. A name such as `localhost` could bind each address on its own
  ephemeral port and publish only the first, so a client that dialled the
  other address found nothing. The first address still receives the kernel
  port; the rest bind that same port. If that port is taken for a later
  address, every socket is closed and the bind starts again from port zero,
  eight times, and then the start fails naming the addresses and the last
  port. A later address is never given a different port. A fixed port is
  unchanged.

## [0.99.55] - 2026-11-18

Core 0.99.55 lets an operator stop governed operations and seal what a stop
listed, keeps an autonomy level per scope that a judged count raises and a
trigger lowers, lets a component's own state change through the hub and be
verified by its read, offers the Fleet mirror as a cockpit scope, and checks
the token sets off the hub's serving loop.

- **Stops.** `synapse operation stop` and `resume` act on a scope; `--seal`
  seals each attempt a stop listed and records what it read back; every stop
  reports its state and the profile it claims.
- **Autonomy levels.** A level per scope, set by hand, raised one step on a
  judged and recounted record, and with `--ladder` lowered in the same
  transaction as a missed deadline, an overlong stop or an incorrect
  acceptance.
- **Component state.** Core applies a read row's projection; `synapse ops run
  --hub` changes a component's own state after a second read, and
  `synapse verify-result component` verifies it.
- **Cockpit.** The Fleet mirror is an advisory, read-only scope for its
  observers.
- **Hub stability.** The per-message key set and the connect and metrics token
  sets are checked off the serving loop.
- **Fixes.** `synapse worker-session` raises an interrupt while the provider is
  still running, and `synapse label`'s refresh no longer covers the agent's
  pane.

### Added

- The cockpit offers the Fleet mirror as a scope, `scope=fleet`, to a
  principal on the dashboard's Fleet observer list: it reads
  `/fleet-observed-access.json` on each access revision and, on `observe`,
  lists **Fleet mirror (advisory)**. In that scope it reads
  `/fleet-observed.json` alone, every 10 seconds, with the login's own bearer.
  A band says the export is advisory, how old it is (stale after 5 minutes),
  that writes are off, and opens each drained hub's health; the board shows
  each task's claim hub, a conflict badge with its evidence and the row's
  origin, and the claims are grouped by claim hub. Every other panel says it
  is not observed. A `403` withdraws the scope with a notice; `409` and `503`
  are stated. The server's routes and grants are unchanged.
- A catalogue row that changes or destroys state may name `observed_by`, the
  `read` operation of the same component that observes the changed object.
  `Catalogue.observer` returns that row only when it is listed for the same
  host, vendor, component, version, operating system and transport, reads and
  nothing else, prints projected JSON, discloses no session content and is
  admitted for the executable found; otherwise it names the first reason. The
  field is part of the qualified binding when set, and a row without it keeps
  its digest. A catalogue that uses the field is `operation-catalogue-v3`; one
  that does not is still written as `operation-catalogue-v2`, and both are
  read.
- A catalogue row with JSON output may name `projection_paths`, the JSON paths
  Core itself selects from that output (`settings.theme`, `plugins[].name`:
  keys and `[]` only, at most 64 paths), so two identities that run the same
  read on the same state compute the same digest:
  `synapse_channel.operations.projection` parses the output (refusing duplicate
  keys, `NaN`, `Infinity` and output the runner cut), selects each path in
  array order, refuses a path the output lacks, and digests the projection as
  Core's canonical JSON. An observing row must now name `projection_paths`.
  The field is part of the qualified binding when set, and it also makes a
  catalogue `operation-catalogue-v3`.
- `synapse ops run --hub` changes a component's own state through the hub: for
  a row that names `observed_by`, `--declare` runs only the observing read row,
  under the operator's own `operation-read` grant, and declares the effect
  `component_state` with the digest of that read's projection now as the
  intent's pre-state and the digest of `--expect-projection FILE` (the read's
  projection expected after the run) as `expected_sha256`; `--intent-sha256`
  runs the read again, so a state changed since the declaration is refused
  before the hub is asked. `synapse verify-result component` is the
  `component_read` verifier: another identity runs the same read under its own
  grants and compares the digests (`verified`, `not_verified`, or
  `not_checked` with `read_refused` or `read_not_projected`); the evidence
  names the read, the executable's fingerprint and `observed_sha256`, never the
  projected value. `synapse_channel.operations.component_state` holds both
  sides.
- A component's own state is a declared effect kind: `operation_record`
  accepts `effect: component_state`, whose target names the component's
  identity (`host`, `vendor`, `component`, `component_version`, `os`,
  `transport`), `observed_by`, the catalogue `read` operation that observes the
  changed object, and `expected_sha256`, the digest of that read's projected
  output after the change. Its intent's `pre_state` is `absent` or the digest
  of the projected read before the change, and its verifier is
  `component_read`: a verification by any other verifier is refused, and the
  executor's own does not close the operation. `operation_state` and the
  effect scope `effect:component_state` follow. The runner and the verifier
  that use it come in later units.
- Triggers lower a scope's level in the same transaction that records them.
  With `synapse hub --ladder on` (off by default; without it the hub records
  no trigger of its own and refuses no approval for its level): an incorrect
  acceptance (an independent `not_verified` after an independent
  `verified`), an operation past its intent's deadline with an ended attempt
  and no independent verification, and a stop still `stop requested` past
  `--stop-bound` (900 s by default) are journalled as `operation_trigger` with
  the step down to A1 as `operation_level` rows of cause `trigger:<seq>`, in
  one SQLite transaction under the lock that admits approvals and opens
  attempts. A watcher checks deadlines and stop bounds every 15 seconds, off
  the serving loop; each trigger is written once, also across a restart, and
  only for a deadline or bound that passed after the watcher started, so a
  restored hub writes no burst of old ones. An automated approval of an
  operation at A1 is refused at admission and again when the note is
  journalled, so no automated approval follows a trigger. An actor of a scope
  may always ask for its own step down with `operation_level_lower`.
- A scope's level can be raised by a judged count: an identity holding
  `operation-level` declares the criteria of a raise to the next level
  (`operation_level_criteria`, journalled as `level_criteria`), as countable
  items only: verified effects of a kind, incorrect acceptances, unknown
  outcomes and stops at rest. A judge who is not an actor of the count records
  whether they are met (`operation_level_judgement`, `level_judgement`, with
  independence `unassessed`); it needs the new `operation-judge` permission
  under `--require-acl`. A person holding `operation-level` then raises the
  scope one level (`operation_level_raise`), recorded as `operation_level`
  with cause `judgement:<seq>`, only while no containing scope is stopped and
  the count, taken again at the raise, still meets every item. The hub
  computes the count from the journal each time, reading only what happened
  after the criteria and the scope's latest step down; a declarer's own
  verification and any outcome report never count as verified. What the hub
  cannot count is named in the record for the person who grants the raise.
- Autonomy levels per scope, and the approver's kind: `synapse operation level
  --scope SCOPE --level A1..A5 --reason TEXT` (`operation_level`) sets a
  scope's level by hand, with an epoch that rises at each change; it needs the
  new `operation-level` permission, enforced also without `--require-acl`, and
  a raise is refused while the scope stands stopped. A scope without a record
  is at A1, and an operation is at the lowest level of its scopes
  (`operation_state` reports it). Each admitted approval of an intent is
  journalled with its approver's kind (`approval_kind`): `person` when the role
  grants allow the approver `<project>/person`, else `automated`, fixed at
  admission; an approval from before carries no kind and counts as automated.
  An automated approval older than the latest level change of a scope that
  contains the operation is answered `approval_stale`; a person's is not.
- A stop reports its state: `stop requested`, `no new effect` once every
  listed attempt has a kept `sealed` or `applied` read-back, and `at rest` once
  another identity has also observed each one or verified its operation. The
  hub journals `operation_stop_state` on each advance and never otherwise; a
  stop that lists nothing is at rest in its own transaction. Every report
  states `profile: cooperative` with "governed effects only"; `isolated` is
  never written, because the hub keeps no evidence for it. A resume records
  the state it found as `resumed_from`, and the stop keeps it.
  `operation_state` reports the stop's state, profile, blockers and counts.
- A stop can seal what it listed: `synapse operation stop --seal --repository
  PATH` (or `--remote URL`) records the stop, then for each listed attempt
  creates its `sealed` marker, reads it back, and records what it read as a
  new `stop_readback` operation record (`operation_stop_readback`): `sealed`,
  `applied` (the effect landed first), `unsealable` (an effect without a
  marker, decided by the hub from the declaration) or `unread`. The hub
  recomputes every marker it is told of. Only `sealed` and `applied` close an
  attempt for its stop; an executor's own report never does, so an attempt
  whose executor reported "nothing applied" is still sealed, and its late push
  is refused at the repository. A `seal` record may name the stop it was made
  for (`stop_seq`), and `operation_state` now answers the declared effect, its
  target and the intent digest.
- Stopping a scope of governed operations: `synapse operation stop --scope
  SCOPE --reason TEXT` and `synapse operation resume --scope SCOPE --reason
  TEXT --case another_person|only_person` (`operation_stop` and
  `operation_resume`). A scope is `installation`, `project:<namespace>`,
  `effect:<kind>` or `operation:<id>`. The stop row lists every attempt open in
  the scope, read and committed under the mutation lock that requests to open
  attempts take. While a scope is stopped every request to open an attempt in
  it is answered `stopped`, the new first answer, and an approval of an intent
  in it is refused, with the verdict gate on or off. An approval older than the
  latest stop or resume of a scope that contains the operation is answered
  `approval_stale`, so an approval from before a stop never opens an attempt
  after it. A resume needs the new `operation-resume` permission, which the hub
  enforces also without `--require-acl`, and is refused to an actor of the
  scope; `operation-stop` is checked under `--require-acl`. Every answer is a
  journalled row (`operation_stopped`, `operation_resumed`,
  `operation_stop_answered`), the stops are restored at start, and
  `operation_state` reports `stopped_by`. A stop does not end the attempts it
  lists; `--seal` seals them, as below.

### Changed

- **Hub stability.** A per-message key set (`--message-auth-key-set`) is no
  longer read on the hub's serving loop. A verification looks the key up in the
  set in force and reads no file; the hub's once-a-second check reads the files
  in a worker thread and replaces the set in one step, so a rotation, a
  replacement or a removal is in force from the next check, within about one
  second, instead of at the next verification. The key-set audit rows are
  queued where they arise and written by that check in a worker thread, so no
  verification waits for the journal. A row the journal refuses stays queued for
  the next check, the hub writes the queue once more when it stops serving, and
  the queue holds at most 4096 rows: rows past that are counted, and the new
  `message_auth_key_audit_overflow` row records the count when the journal
  takes rows again. `benchmarks/frame_signature_benchmark.py --workload
  key-set` measures the serving loop's lateness while a key set rotates; on
  healthy storage the two designs do not differ measurably (`docs/benchmarks.md`).
- **Hub stability.** The connect token set (`--token-set`) and the metrics
  token set (`--metrics-token-set`) are no longer read on the hub's serving
  loop either. A connection's authentication, and a metrics or health request,
  are judged against the set in force and read no file; the hub's
  once-a-second check reads the file in a worker thread and replaces the set in
  one step, so a new, retired or replaced token is in force from the next
  check, within about one second, instead of at the next authentication. The
  rows of a change (`connect_token_set_applied`, `_rejected`,
  `metrics_token_set_applied`, `_rejected`), the hub's state file for
  `synapse token-set status`, and the metrics expiry and retiring rows are
  queued where they arise and written by that check in a worker thread, with
  the key set's rules: a refused write stays first for the next check, the hub
  writes the queue once more when it stops serving, and rows past 4096 are
  counted in the new `connect_token_audit_overflow` and
  `metrics_token_audit_overflow` rows. The queue is now one shared type for the
  three rotating secret files. A session's own admission and refusal rows are
  unchanged.

### Fixed

- `synapse worker-session` raises an interrupt while the provider is still
  running. Its wait blocked in `waitpid`, which an interrupt does not wake
  when it is armed on the main thread or delivered to another thread, so
  the interrupt stayed pending until the provider exited on its own. The
  stop was then recorded after the fact, or lost under load and reported as
  an ordinary exit. The wait now looks every 50 ms, and a provider that is
  not interrupted still reports its own exit.
- `synapse label`'s refresh no longer covers the agent's pane. The tmux hooks
  it sets on `client-attached` and `client-resized` ran the refresh through
  `run-shell -b`, and tmux shows what such a command prints in view mode over
  the session's active pane: every attach or resize covered the agent until
  someone pressed `q`. The hooks now discard the refresh's output, on success
  and on failure.
- The daily vendor watch reads the GitHub API with the job's read-only token.
  Unauthenticated calls share a per-address limit of 60 an hour, and on a
  hosted runner every source answered with an HTTP error, so the scheduled
  run failed. The token goes to `api.github.com` only. A failed source now
  records its HTTP status code, not only the error's class.

## [0.99.54] - 2026-11-17

Core 0.99.54 makes Antigravity CLI a first-class provider, bounds every
progress note, requires the dashboard's own `Origin` on every write, and makes
the hub's mailbox counts cheaper per chat and exact again after a restart.

- **Antigravity CLI (`agy`).** Gemini CLI's successor for personal Google
  accounts runs like the other providers: the shell hook wraps it, its tmux
  pane takes directed wakes, read from its composer and footer only, and
  `synapse participant ask agy` drives it headlessly. A headless turn whose
  tools were denied is an error that keeps its token counts.
- **Progress notes** are bounded at 1 MiB of UTF-8, by the hub and by every
  writer.
- **Dashboard writes** need exactly one `Origin`, the dashboard's own.
- **Hub stability.** A chat reads only the mailbox counters it can reach, a
  restarted hub keeps the mailboxes the journal mentioned last, and the
  start-up walk reads only chats and watermarks.

### Added

- Antigravity CLI (`agy`), the successor of Gemini CLI for personal Google
  accounts, is a recognised provider command: the shell hook wraps `agy`
  through `synapse worker-session` as it wraps `codex`, `claude`, `kimi`, `grok`
  and `gemini`; a tmux pane running `agy` counts as a live agent; and the host
  sessions view shows an `agy` process as a provider session.
- In an interactive terminal, `agy` launches through the persistent tmux
  session and directed wake bridge, as Codex, Claude, Kimi and Grok do. Its
  pane is classified from the composer row between its two rules and the
  footer only: an empty row is idle; an `esc to cancel` footer, a permission
  dialog or a chooser blocks; a typed draft is never submitted. Earlier turns
  and thought summaries above the composer are not read, so a past thought
  that mentions "thinking" or "approve" does not hold a wake back.
- `synapse participant ask agy` drives Antigravity CLI headlessly:
  `agy --print … --output-format stream-json --mode plan`, resuming with
  `--conversation=<id>`. The stream parser was built from real 1.5.10 turns: a
  reply, a resumed turn, and a turn whose only command headless mode denied.
  Such a turn reports `SUCCESS` with an empty response; it is an error here,
  naming the denied actions and keeping its token counts. The driver never
  passes `--dangerously-skip-permissions`.

### Changed

- The hub bounds a progress note's text at 1 MiB of UTF-8
  (`MAX_PROGRESS_NOTE_BYTES`, the default frame limit, so a raised frame limit
  does not raise it). A longer `ledger_progress` note is refused with an
  `error` naming the bound before anything is read or journalled, never
  trimmed. The Python SDK's `post_progress` raises `ValueError` and sends
  nothing; `task progress`, `approval request`, `approval decide` and the
  `verdict` commands refuse it before connecting, with exit status 2.
- Every dashboard write needs exactly one `Origin` header, the dashboard's own
  (`http://<Host>`), as `POST /setup/plan` already did: `/message`,
  `/message/respond`, `/task`, `/task/update` and `/approval/decide` answer 403
  to a missing, repeated or foreign `Origin` and relay nothing. A browser on the
  cockpit sends it by itself; a script that writes must send it.

### Fixed

- The dashboard's redirect from `/` to the cockpit copied the request's query
  into the `Location` header as it came. Its names and values are now decoded
  and encoded again, so the header holds only URL-safe characters and an
  encoded line break stays encoded. `?lang=sk` passes through unchanged.
- **Hub stability.** Storing or deleting a chat reads only the mailbox
  counters its target can reach: the mailbox it names, the personal mailboxes
  of a bare project it names, and the role mailboxes. Before, each chat read
  every counter the journal had ever named, on the hub's serving loop, so its
  cost grew with every mailbox ever addressed. A target with a glob part still
  reads every counter.
- **Hub restart.** A restarted hub again keeps the mailboxes the journal
  mentioned last, in that order, within its bound of 512, including a name a
  chat introduced after the stored counts were built and a name only a channel
  chat mentions. Since the counts were stored, it kept the mailboxes first
  named, and lost those two. Each chat's mentioned names are stored beside the
  journal, so the restart still reads no chat body. A store written by a build
  that keeps no mentions is walked once more at its next start.
- **Hub start.** The walk that builds the stored mailbox counts reads and
  decodes only chats and watermarks, not every event in the journal.
- **Mailbox counts.** Storing a chat or a watermark, deleting a chat and
  reading a pending count no longer recreate the count tables each time. The
  event store creates them once, when it opens.

### Security

- GHSA-fc5q-39xc-vjpf, a ReDoS in picomatch, was widened on 2026-11-17 to
  every release through 4.0.7, and no patched release exists yet. The
  cockpit, JavaScript client and VS Code extension locks install picomatch
  4.0.7 only as a development dependency, through vite, vitest, tinyglobby and
  `@vscode/vsce`. No package or extension this project ships contains it, and
  it matches only the repository's own glob patterns. The npm lock audit now
  runs through `tools/npm_audit_gate.py`. Every advisory still fails it, except
  one listed in `.github/npm-audit-exceptions.json` for development
  dependencies only, for at most seven days. This one is granted from
  2026-11-17 and fails the audit again from 2026-11-24. The locks move to a
  patched picomatch once one is released.

## [0.99.53] - 2026-11-16

Core 0.99.53 lets an operator follow and approve governed operations in the
cockpit, gives the cockpit declared groups and observed peer hubs as scopes,
and stops `who` from reading the chat history.

- **Governed operations in the cockpit.** An operations tab shows each
  operation's chain link by link. An approval view checks the recorded intent
  digest against the one the dashboard recomputes, and with `--operator` a
  login that holds `task_update` records an approval note there; the hub
  judges it when an attempt is asked. The attention queue names refused
  operations and silent attempts. `synapse operation report` prints one
  operation's chain without the hub.
- **Scopes.** Declared groups of namespaces (`--scope-groups`) and observed
  peer hubs (`--observed-peer`) are scopes of their own, and the five
  event-backed feeds and the live stream take the scope. A peer scope is
  advisory, and its writes are off.
- **Setup from the dashboard**, opt-in and on loopback only. An admin reads
  the command line's preflight and is issued a plan bound to the command
  line's own plan, with a receipt for every answer.
- **Hub stability.** A mailbox's pending count is stored beside the journal
  and kept exact in the same transaction as each chat, acknowledgement and
  deletion. A `who` for a new identity no longer reads the whole chat history
  on the hub's serving loop.
- **`synapse git-release`** exits 69 when it cannot reach the hub and prints
  the `synapse release` command for claims that may stay held.

### Added

- With setup served (`--setup-apply`), the dashboard issues a setup plan at `POST /setup/plan` to an admin:
  - **The plan is bound to the command line's own plan.** It is planned from the same inspection as
    `synapse setup inspect` and carries that plan's digest (`cli_plan_digest`), the digest of its
    executable facts, and each effect's id, disposition, authority, disruption, reversibility and the
    restarted hub's process id. It holds no path, address or identity.
  - **The route's checks:** exactly this dashboard's own `Origin`, the bearer, `application/json` and the
    strict request.
  - **Every answer to a known caller is a receipt**, written first: rate-limited, denied, refused (the
    request id reused, the plan store full, the plan not issued) or planned.
  - **A plan whose receipt cannot be written** is discarded, and the answer is 503.
- `synapse dashboard --operator` serves `POST /approval/decide`, and the cockpit's approval view offers
  **Decide here** to a login that holds `task_update`: the person's reason, approve or reject, and a
  confirmation naming the digest. The dashboard records the note `synapse approvals decide` records, under
  the principal's relay identity, only after its own checks: a body of exactly four fields (an identity in
  the body is refused); `--feeds-db` and a declaration; the body's, the row's and the recomputed digest
  equal; a relay identity of the actor's project that is not the actor (the compatibility
  `operator:<name>` never approves); no live agent under that name, and a readable roster. The answer
  says "recorded": the hub judges the approval when an attempt is asked.
- The cockpit's attention queue adds a row for each refused operation, naming the hub's exact answer, and
  for each silent attempt, saying that an open attempt ends only by its report, an observed effect or a
  seal; it reads the newest 200 declared operations every 30 seconds. Each row opens the operation's
  chain. The chosen operation is part of the address (`?panel=operations&operation=<id>`).
- `synapse dashboard --setup-apply` (with `--operator`) and `--setup-receipts DIR` decide at start whether
  the dashboard serves setup. Setup is served only on loopback, with a versioned access file and an
  existing owner-only receipt directory; otherwise every setup route answers 404 naming the first
  reason, and `/capabilities.json` says it in `setup`. Only an access file's admins hold the new
  `setup_plan` and `setup_apply` capabilities, which `/dashboard-access.json`, the cockpit and Studio
  read. `GET /setup/preflight.json` gives an admin each requirement of the command line's
  `local-single-user` profile with its fixed text and the status `synapse setup inspect` observes, and
  nothing the inspection measured. The dashboard planner's three unobserved preflight facts
  (`runtime`, `user_services`, `receipt_store`, `SetupDoctorFacts`) are replaced by this projection;
  the dashboard contract's two July profiles (`local-ephemeral`, `local-durable-existing`) remain until
  the plan route binds the command line's plan.
- The cockpit's operations tab shows an approval view for an operation that awaits approval: the kept
  intent field by field in canonical order, the recorded digest beside the one the dashboard recomputes,
  the requester's words as unchecked text, and the `synapse approvals decide` commands only when the
  digests are equal. `synapse operation report` and `/operations.json` carry the recomputed digest and the
  intent's canonical fields (`recomputed_sha256`, `intent_fields`).
- The cockpit has an **operations** tab: the governed operations the hub journalled, grouped by
  state, and one operation's chain link by link, each link with its journal sequence, sender, time,
  the fields its row holds and an inclusion-proof check; the state words and the hub's answer names
  stay the report's own in every language.
- `/operations.json` serves the declared operations from the dashboard's event store, newest first
  in bounded pages, each with its state and latest journalled row, and `?operation=ID` serves one
  operation's whole chain; a `scope` keeps the operations of its declarer or task.
- `synapse operation report DB --operation-id ID` prints one operation's chain from the hub's event
  store, without the hub: the declaration with its intent digest checked, the approval notes on it, the
  hub's answers, the executor's reports, the verifications and the seals, each with its journal
  sequence, and the state of its most consequential attempt; an executor's report is never shown as a
  success without a verification, and a deadline never ends an attempt.
- `synapse dashboard --scope-groups FILE` declares groups of namespaces, each a scope of its own:
  `scope=group:<name>` narrows the snapshot, the Studio projection, the live stream and the five
  event-backed feeds to the union of the namespaces the group names. Core keeps no record of groups,
  so the file is the operator's: owner-only JSON (`{"version": 1, "groups": {"ships": ["harbour",
  "lighthouse"]}}`), refused at start, naming the flag, when it is not owner-only, has a second hard
  link, is over 64 KiB or is not that shape. A namespace may be in two groups. Without the flag a
  `group:` scope is refused with 400 naming it. The `scope` block lists the declared groups with their
  counts, `/capabilities.json` says whether a start declares them, and the cockpit's scope selector
  offers them under "Declared groups". See `docs/cli.md`.
- The dashboard's feeds take the same `scope`. `/events.json`, `/receipts.json`, `/findings.json`,
  `/waits.json` and `/attention.json` keep only the rows of the scope: a row belongs by the
  namespace of the identity it names, or by the `project` field the durable log declared for the
  task it names. A wait belongs by its task only. The scope filters the page the cursor read, and
  a `scope` block counts the rows in the page and in the scope. Every other feed answers a scoped
  request with its unscoped body and says the scope was not applied. A malformed scope is refused
  with 400 before the feed is built. The live stream's events and receipts channels take the
  stream's scope the same way, and its operator-actions channel says it was not scoped.
- The cockpit has a scope selector in its header: the whole hub, the work without a project, or one
  namespace, each with the hub's task and agent counts. The choice is kept in the address
  (`?scope=`), so a reload, a copied address and Back and Forward restore it, and it is sent on the
  snapshot, the live stream and the five scoped feeds. While a scope is active, each panel's header
  names it. A panel that shows the whole hub says so: one whose feed the scope does not narrow, and
  the claims, board and topology while time travel shows a past state rebuilt from the log.
- A dashboard started with `--observed-peer HUB=URI` serves each observed hub as a scope of its
  own, `scope=peer:<HUB>`, on `/snapshot.json`, `/studio.json` and the live stream. The document has
  the same shape and holds that hub's folded state alone: its observed board as the tasks, its
  observed claims as the active claims, no online agents. The document and every task and claim row
  say `advisory`, and a `peer` block states whether the hub is observed and was reached, its cursor,
  lag and clock skew. An unobserved or unreachable hub gives an empty document that says why. Every
  `scope` block lists the observed hubs (`peers`). The feeds answer a peer scope with the local
  hub's rows and say the scope was not applied.
- The cockpit offers each observed peer hub as a scope, under its own heading in the scope
  selector. A peer scope shows that hub's board, claims and claim owners alone. A band under the HUD
  says the deck is advisory, observed from that hub, whether its last pull reached it, and that
  writes are off; the panels the snapshot fills say `advisory · observed from <hub>`, and the
  panels this hub's feeds fill say `not observed` instead of showing this hub's rows. In a peer scope
  the cockpit polls the peer's snapshot alone, opens no feed or live stream of this hub, shows no
  write control and hides time travel. Leaving the scope restores this hub's view.
- In a peer scope every seat is `observed`: the peer's log names the seat, and nothing on this hub
  can show whether a socket receives its messages, so the seat projection no longer calls a peer's
  claim owner "active, not listening". The roster, the agent drawer and Studio show the state as it
  is, and the headline's seat counters count none of them.
- In a peer scope the HUD shows the transport as `observed · polled`: the cockpit polls the observed
  hub's snapshot by design, and no longer calls it a `poll fallback`.

### Changed

- A mailbox pending count is stored beside the event journal and kept exact in
  the same transaction as the chat, the acknowledgement, and a deletion. `who`
  reads that stored count. The first open of an older journal projects it once
  before the hub listens, and logs when that walk starts and finishes. Each
  later open compares the recorded extent with the journal, and a difference
  projects the tables again. An unknown layout version refuses to start and
  leaves the tables unchanged. A portable journal export omits the tables: its
  SQLite file is not a hub store.

- `synapse git-release` exits 69 when it cannot reach the hub, including when
  its name stays in conflict for the whole registration budget. Standard error
  says that claims of that name may stay held, names the paths this commit
  changed, and prints the `synapse release` command. The installed hook still
  ends with `|| true`, so the commit is not blocked.
- The dashboard's setup contract serves the command line's `local-single-user` profile only:
  - **Retired:** its two July profiles (`local-ephemeral`, `local-durable-existing`) and their effect kinds
    (`runtime_directory`, `user_unit`, `durable_store`).
  - **The receipt chain's vocabulary is derived from the command line:** its effect kinds from
    `setup_planner.setup_effect_ids()`, and its profiles from `available_setup_profiles()`.
  - **The effect target:** the unit the effect installs (`synapse-hub.service`, `synapse-arm@.service`), or
    the effect id for an effect no adapter supports.
  - **Three refusal reasons are added:** `plan_store_full`, `plan_request_reused` and `plan_issue_failed`.
  - **A plan request refused before any plan existed** has a receipt with no plan id, plan digest or
    generation.
  - **The receipt version stays 1:** no receipt had been written.

### Fixed

- `/operations.json` took an operation's first chain link as its declaration. An approval note journalled
  before the declaration then stood as the declarer and set the page order. The list now reads the
  declaration's own link.
- The cockpit roster's inspect button is named by what its row shows. For an identity with a project,
  the row draws the last segment over the project (`api` over `harbour`), and the button was named
  "Inspect agent harbour/api", so speech input could not use the visible words and axe reported
  `label-content-name-mismatch` (WCAG 2.5.3) for every such row. The name now starts with the visible
  words and ends with the whole identity (`api harbour: inspect agent harbour/api`; a bare name reads
  `cockpit-e2e-dashboard: inspect agent`), and the visible text keeps the two words apart. The context
  bar's chips had the same defect: the focus chip showed "focus" and the identity and was named "Clear
  focus filter …", and so did the selection and time-window chips. Each chip is now named by what it
  shows, then by what pressing it does (`focus api: clear the focus filter`), and its kind label uses
  the muted ink: the faint ink measured 2.99:1 as text on the dark panel. The active focus lens
  input's text now uses the warning text colour: the amber fill measured 4.47:1 as text on the light
  theme.

## [0.99.52] - 2026-11-15

Core 0.99.52 takes an effect through the hub's governed operations from
start to finish and makes the cockpit the dashboard's front door.

- **Governed operations.** An operation can be declared with an authorisation
  intent. One approval by another identity admits one attempt, which the hub
  opens. An attempt whose executor fell silent can be sealed, and an attempt
  marker in Git tells whether its effect landed. `synapse ops run --hub` takes
  a catalogue operation through that path, and version 0.1 of the
  effect-safety suite runs twenty-one variants against this package's own
  stack.
- **The dashboard and the cockpit.** The wheel carries the cockpit's
  production build, and the dashboard opens on it. The dashboard says what it
  serves and serves recorded findings. It bounds its fleet snapshot, says what
  is known about each seat, shows the hub's own words for every event, and
  serves one project's part of the fleet.
- **The release payload** is built with one recipe and signed only when a
  second runner rebuilds the same bytes.
- **The MCP bridge** gains an inbox page and an owned-work listing, and the
  remote adapter keeps its lease fences across restarts.
- **The notification outbox's storage** ships at its first layout; no
  command starts it yet.
- **CI** counts the lines only Windows runs in the complete coverage gate.

### Added

- `synapse ops run --hub` runs a catalogue operation through the hub's governed operations, opt-in.
  `--declare` plans the row and declares the operation on the seat's claimed task, with an
  authorisation intent built from the plan by `synapse_channel.operations.hub_intent`: the tool and
  its version, the executable's fingerprint, the row's binding digest, the digest of the row's
  identity and command line, and the one file's state now and expected content afterwards. It prints
  the hub's intent digest and runs nothing. After another identity of the project approves that
  digest, `--intent-sha256` plans again and composes the intent locally. A changed plan, file or
  identity is refused before the hub is asked, and so is a run the local grants do not cover, which
  never consumes the approval. The run starts only inside the one attempt the hub opens, and its
  outcome is published on the task, which ends the attempt. A repeat of an operation id that
  already started never runs again: the outcome its journal recorded is published instead
  (`unknown` for a start without an outcome), and the report says `already_started: true`.
  The local grants file stays required,
  and the report names both authorities. Only a row that changes one file goes through: `execute`,
  `extend`, `approve` and read-only rows are refused with the reason. A run's report now says whether
  the hub governed it (`hub_governed`). `synapse operation declare` and `synapse operation attempt`
  share the one hub request the new path uses; their output is unchanged.
- The dashboard serves a scope: `scope=project:<namespace>`, `scope=none` or `scope=all` on
  `/snapshot.json`, `/studio.json` and the live stream narrows the fleet to one project, or to the
  work and names that have none. A task belongs to its `project` field, an agent to its name's
  namespace, a claim to its owner's namespace and to its task's scope, a progress note to its task.
  Nothing is inferred. The fleet, risk and headline sections are computed in the scope, and a
  `scope` block gives the scoped and hub-wide counts and every namespace present. A scope is a lens,
  not an access boundary. Any other value is refused with 400.
- The wheel carries the cockpit's production build, without source maps (about
  1.3 MB), in `synapse_channel/dashboard_assets/cockpit/`, with
  `THIRD_PARTY_NOTICES.md`: every npm package whose code the build carries, with
  its version, licence and licence text (React, Vite's preload helper and the
  bundler's module helpers under MIT, the two font families under OFL-1.1).
  `tools/vendor_cockpit_build.py` makes the copy on the Node version the cockpit
  CI pins and refuses a licence that does not allow redistribution; the cockpit
  CI fails when a fresh build differs from it; the release gate
  (`tools/check_wheel_sdist_parity.py`) refuses a wheel or sdist without the
  build's entry page or the notice. `LICENSES/MIT.txt` and `REUSE.toml` declare
  the bundled code.
- The dashboard says what it serves. `/capabilities.json`, read-gated like every
  feed, lists each optional surface with its path, the flag that turns it on and
  whether this start serves it; the start prints one line per missing flag with
  the surfaces it would add (`not served without --feeds-db: reliability, …`),
  and the cockpit's setup assistant shows the list under "What this dashboard
  serves" and judges the optional feeds from it. The list, those lines and each
  surface's `404` answer come from one table in `dashboard_feed_serving`.
- The release payload is reproducible and checked before it is signed.
  `tools/build_release_payload.py` is the one recipe for the wheel and the
  source archive: it exports the commit's tree through a private index under
  umask 0022, refuses build tools other than that tree's hash-pinned `build`,
  `setuptools` and `wheel`, builds without isolation with `SOURCE_DATE_EPOCH`
  set to the commit time, repacks the source archive and writes `SHA256SUMS`.
  The tag workflow builds with it, a second runner on another Python builds the
  same tag again, and the attestation job refuses to sign unless both payloads
  match file for file, naming both digests of each file. Before this, the
  release build resolved its backend unpinned at build time and the wheel took
  the checkout's file modes, so a later rebuild could differ. A rebuild of
  0.99.51 with the recipe equals the published wheel and source archive byte
  for byte. `SECURITY.md` says how to rebuild a release and compare it, and
  what is not claimed.
- The dashboard serves `/findings.json` with `--feeds-db`: the findings agents
  recorded with the hub, newest first, from the journalled `finding` events,
  behind the same read token as the other feeds. Each row carries the
  statement, subkind, the three honesty axes, the lifecycle, the evidence
  reference, the provenance and the re-check record; `limit` is 1 to 200 and
  `before` pages back by sequence. The page is read backwards in sequence
  windows and stops once full, and `total` is counted without decoding
  payloads. Without `--feeds-db` it answers 404 naming the flag. The cockpit's
  Findings panel now reads it, marks only `verified-at-source` freshness as
  re-checked, and strikes through retracted and superseded findings. See
  `docs/cli.md` and `docs/cockpit.md`.
- The Go client decodes the snapshot's `Bounds`, gains
  `DashboardSnapshotWithClosed` for `/snapshot.json?closed=1`, and `GetJSON`
  now sends a query in its path as a query; before, it was escaped into the
  path, so no parameterised feed could be read from Go. See
  `docs/go-client.md`.
- `synapse verify-result git` reads an attempt's marker: with `--attempt-id`,
  `--intent-sha256` and `--base` (all three or none; in Python the keyword
  `attempt=AttemptCheck(...)` of `verify_git_publication`) the same
  `git ls-remote` lists the branch and `refs/synapse/attempts/<attempt id>`,
  keyed by the exact ref names, so a ref whose name ends in the same pattern
  changes nothing. The candidate present over the attempt's `applied` marker
  is verified; an `applied` marker on a branch that moved away and a `sealed`
  marker are an absent effect; the base with no marker may still land; the
  candidate with no marker is `published_outside_the_protocol`, observed and
  not checked, so it reconciles an ended attempt and leaves the operation to
  an operator; anything else, and an ancestry that cannot be read locally, is
  unknown. The commit and base may then be SHA-256 object ids. A seal followed
  by such a verification from another identity now lets a new approval open a
  fresh attempt. Without the options the record is unchanged. See
  `docs/execution-outcomes.md` and `docs/coordination-spec.md` (INV-OA-9).
- `synapse operation seal` ends an attempt whose executor fell silent, for
  certain. On one connection it asks the hub for the attempt's state and stops
  unless it is open, writes the attempt's `sealed` marker in the repository (or
  by an atomic push with `--remote`) so that the attempt's effect can no longer
  land, reads it back, and only then sends the new `seal` record of
  `operation_record`. The hub keeps the record only from an identity holding
  the new `operation-seal` permission on the task, which no identity holds
  unless a rule grants it (grant it to a recovery or custody role); only for an
  open attempt of the named operation (`attempt_unknown`, `attempt_ended`); and
  only when the record names exactly that attempt's `sealed` blob and ref,
  which the hub recomputes from the declared intent's digest
  (`seal_not_observed`). A kept seal is journalled as `operation_sealed`, ends
  the attempt and counts towards the 32 rows; it does not reconcile the
  attempt, so a further attempt still needs another identity's observation and
  a new approval. A repeated attempt request now reports the state `sealed`.
  `synapse operation state` reads an operation's attempts through the new
  read-only request `operation_state`, answered only to an identity holding
  `operation-evidence` or `operation-seal` on the task and journalling nothing.
  `synapse operation unmark` removes an attempt's `applied` marker once the hub
  reports the operation closed, by a compare-and-delete on that exact object,
  and never removes a `sealed` one. The three commands exit 4 on a hub that
  does not know `operation_state`. The wire version stays 7. See
  `docs/integrator-contract.md` (step 6) and `docs/coordination-spec.md`
  (INV-OA-6 to INV-OA-8).
- An attempt's marker, the first part of the seal: `core/attempt_markers.py`
  states the exact bytes of an attempt's `applied` and `sealed` marker blobs
  (five ASCII lines, so anyone can compute their ids in a SHA-1 or a SHA-256
  repository), checks every identifier before any bytes are formed, names the
  marker ref `refs/synapse/attempts/<attempt id>`, and gives the closed answers
  for what a change did and what an observer reads. `git/attempt_marker_changes.py`
  makes the two changes: the effect moves a branch from exactly its base to the
  candidate and creates the `applied` marker in one atomic change, and the seal
  creates the `sealed` marker first, so that the effect can never land. Each
  works as a ref transaction in the repository or as an atomic push with
  leases to a remote, and is read back before its result is named.
  `synapse operation seal` uses them (above). The bounded Git runner with its
  deadline moved into `git/git_runtime.py` and now takes standard input; the
  shared runner is unchanged.
- `synapse effect-suite run` runs version 0.1 of the effect-safety suite, cases
  1 to 4 in twenty-one variants, against this package's own stack. Each
  variant gets a throwaway Git repository and hub; the executor publishes only
  by a compare-and-swap from exactly the declared base, and the suite's own
  observer reads the branch, its reflog and the hub's journal, never the
  executor's report. One record per variant (`synapse.effect-suite-result.v0`)
  states what was expected and what was read, with the branch's commit and tree
  before and after, and is signed with an owner-only Ed25519 key file from
  `synapse merkle keygen`. Failed and unknown variants print first, with no
  score. `synapse effect-suite verify` checks records offline with the public
  key. The profile is cooperative: bypass is not excluded. Needs `git` on
  `PATH` and the `encryption` extra; on a core-only install the command line
  still starts and both commands refuse with the extra to install. See
  `docs/effect-suite.md`.
- `synapse operation attempt` asks the hub, before an effect, to open an attempt
  of a declared operation for the exact intent the executor is about to carry
  out (new request `operation_attempt`). The hub answers once from a closed set
  in a fixed order and journals every answer, refusals included, as
  `operation_attempt_answered` together with the stored answer under the
  request's key. Only `approved_fresh` opens an attempt; it consumes the
  approval, so one approval admits one attempt, and no second attempt opens
  while one is open or before another identity has observed the end of the
  last. The approval is judged when it is used: the verdict gate now, the
  intent's deadline on the hub's clock, and an approver of the actor's project
  other than the actor; a switched-off or bypassed gate gives `unknown`. A
  repeated request returns the stored answer unchanged with the attempt's
  present state beside it. An attempt ends by its executor's own outcome or by
  another identity's verified observation; nothing else ends it. Operation
  records are now written under the hub's mutation lock, so none can land
  between a request's reading and its answer. The command exits 0 only when the
  attempt is open and prints its request key on every call. The wire version
  stays 7; an older hub does not know the request and the command exits 4.

- `synapse operation declare --intent FILE` adds an authorisation intent to a
  declaration: a fixed statement, written before the effect, of the state the
  effect starts from, the changed paths of a Git publication, the recovery
  class, a deadline, the budget, the origins it may reach, the tool and the
  digest of its arguments, the rule generation and the required assurance. The
  hub adds the declaration's task, operation, effect and target and the
  authenticated sender as the actor, journals the composed intent with the
  declaration, and answers with the SHA-256 of its RFC 8785 bytes, which an
  approval can name. A malformed intent is refused `intent_invalid` and a
  deadline that is not ahead of the hub's clock `intent_expired`; nothing is
  journalled for either. A declaration without an intent is unchanged. A hub
  that does not keep intents accepts the declaration alone, and the command
  then exits 4 and says that the operation id is used. An intent grants no
  authority.

- Three read queries on the history request, each answered only to the
  connected identity it names. `activity_query` returns metadata-only pointers
  (journal sequence and kind) to direct messages, new plan assignments and
  handoffs, under a scanned cursor bound to the hub; version 2 adds stream
  progress as a fingerprint with no stream id or text. `pending_query` returns
  content-free fingerprints of unfinished work that was assigned before the
  reader could be notified. `owned_work_query` lists the tasks and claims the
  identity currently owns and reads one record in bounded fragments fenced by a
  revision and a content digest. The first two use the existing `mailbox`
  permission; the third uses a new permission, `owned-work`. Assignment
  pointers are written in the same durable event as the task or handoff they
  describe and rebuilt by replay; public task records are unchanged, and the
  wire version stays 7. The hub offers the queries; the two MCP tools of
  the next entry read the inbox and the owned work, and no client command uses
  the other two yet.

- Two MCP tools on the stdio bridge. `synapse_inbox_page` reads a repeatable
  page of the messages addressed exactly to the connected identity, under a
  cursor the caller keeps; it writes no local cursor, so a lost answer is
  repeated with the same arguments. `synapse_owned_work` lists the tasks and
  claims the identity owns without the board's size cap and reads one record
  in bounded pieces fenced by a revision and a content digest. Neither tool
  acknowledges that anything was processed. `synapse_inbox` is unchanged. The
  remote HTTP profile serves each of them only to a subject whose grant names
  it, with the identity and the project fixed by the adapter; an argument that
  would select another identity is refused. Over HTTP an inbox page is held to
  the reply limit: it is shortened from its end with the cursor at the last
  message returned, and a message that cannot fit alone is returned once as a
  row marked `oversize` with its sequence, sender and size and without its
  payload, so the reader can move past it knowingly.

- `synapse mcp --native-client grok` gives each native client session its own
  routing names: the client's canonical session UUID is appended to the
  explicit `--name` prefix and to every `--role` prefix, so a resumed session
  keeps its names and inbox cursor and two sessions never share one. A missing
  or malformed identifier is refused before any hub connection; a second
  local bridge for the same session is refused by an OS lock that process exit
  releases. The option needs an explicit `--name` and the stdio transport. It
  is tested against the environment-variable contract with real processes; a
  run with the client itself is not part of this release's evidence.

- The remote MCP adapter keeps the lease fence of each keyed operation across
  its own restarts. The fence a claim, release or handoff was first sent with
  is written to a private bounded file under the data home, one per provisioned
  identity, and a retry of the same operation after a restart goes out with it,
  so the hub sees the same request and answers with the retained receipt. A
  hint is bound to the hub it was made on, so it survives a hub restart only
  on a hub with a configured identifier. This changes one behaviour: the first
  fence of an operation now wins, where a later fence for the same operation
  identifier used to replace it in memory. A file that is not owner-only, is
  linked twice, is too large or holds an invalid value refuses the mutation
  instead of being replaced.

- A remote MCP mutation can carry its operation identifier as the tool
  argument `operation_id`, beside the request metadata entry
  `synapse/operation-id` that was the only form before. The HTTP tool
  catalogue shows the argument on the six mutation tools; the adapter takes it
  out before the shared tool sees the arguments. When both forms are sent they
  must match, and a missing, invalid or conflicting identifier is refused
  before anything reaches the hub.

- A remote release that repeats an earlier operation identifier, after the
  same seat has taken the task again, no longer goes to the hub as a release.
  The adapter first reads the hub's retained receipt for that identifier: a
  confirmed receipt of the same request is the answer, and when it cannot be
  confirmed, or the request has changed, the newer lease is kept and the call
  fails. A release without an operation identifier, and a release of the lease
  the seat holds, are sent as before.

- Storage for a notification outbox, built and not yet started by any command:
  a private bounded SQLite ledger per provisioned subject, seat and hub, a
  root catalogue with a byte and generation budget under one process lock, an
  archive step that verifies every byte before it removes a source, and a
  signed HTTPS sender that runs in a child process. A notification carries a
  revision and the kinds of change, never a message body. A ledger or state
  file with more than one hard link is refused. A second link is another name
  for the same inode, outside the private root, so the owner-only directory
  does not hold every way those bytes can be read or replaced. The refusal
  says the file has N hard links and an owner-only policy file must have
  exactly one link. The storage starts at its first shipped layout: ledger
  version 4 and root catalogue version 2, the numbers the development builds
  already wrote. A ledger or catalogue with any other version is refused, and
  the refusal names the version it found. Nothing is upgraded from an earlier
  layout, because none shipped.

- A local `synapse pid-monitor` run counts each observed process: birth,
  owner, executable path, CPU seconds, memory, swap, GPU memory when
  `nvidia-smi` lists the process, priority and child PIDs, each with a status.
  On Windows the command reads explicit `--pid` values and binds a
  virtual-environment launcher to its one interpreter child, so the working
  set is the interpreter's. `memory_guarantee` is always `none`. One
  `nvidia-smi` query serves every row of an observation. The dashboard's
  `/host-sessions.json` feed carries no accounting: its observer grants cover
  directory and context pathnames only.

### Changed

- The operations guide says that a `synapse ops run` run is outside the hub's governed operations: the
  hub holds no declaration, approval, attempt or outcome for it, and an approval on the hub neither
  admits it nor is needed for it. It points to the integrator contract for an effect that must be
  approved and recorded on the hub. No behaviour changes.

- The linter target is Python 3.11, the same floor as the package and the type
  checker. `datetime.UTC` and the builtin `TimeoutError` replace the older
  spellings, and a string enumeration is a `StrEnum` whose `str` and `format`
  stay on the member name. See `CONTRIBUTING.md`.
- The events feed carries the hub's own words for every event. Each event in
  `/events.json` (and the live stream's events channel) of a kind the journal
  names has an `actor`, the identity its writer recorded or empty, and a
  one-line `summary`, from one describer in `core/event_description.py` with an
  entry for every `EventKind`; a test holds the two to the same set. The cockpit's
  former labels moved there as they were, receipt-bearing kinds use the universal
  receipt's actor and line, and the rest got new words in the same style. The
  words are added after the multihub encoding, so the shape peer hubs exchange is
  unchanged. The cockpit's signal log shows them for every kind and keeps its own
  lanes; without them it words events as before. A release row names no actor:
  its record holds only the task id.
- `synapse listen` declares the wake capability `passive`: it prints what it
  receives and never acts on it. The `synapse-presence@` units run it, so a
  presence holder installed by an older package takes this at its next start
  (for example after `synapse ops redeploy`). Every reader now tells a presence
  holder (a non-waiter name that declared `passive`) from an agent by that fact:
  `synapse who` lists holders under "Presence holders", without a deaf mark and
  outside "Unarmed"; `synapse doctor`'s `deaf-agents` check leaves them out, and
  falls back to `-presence` names, saying so, only against a hub that reports no
  capabilities; the dashboard leaves them out of the seats, `seats_deaf`,
  `agents_live` and `waiters_missing`, and counts them in a new headline counter,
  `presence_holders`, which the cockpit's roster header shows. A seat reachable
  only through its waiter stays a seat.

- The Claude Code plugin's tested host is now 2.1.311, the vendor's stable release of
  2026-10-26, with 2.1.284 as the rollback version. On Linux it passed the plugin's
  exercised profile: the strict plugin validator, isolated plugin load, install,
  upgrade and removal, the refusal of an unverified version, and a live claim on a
  local hub that allowed the covered write and denied an unclaimed one. The installer
  now accepts 2.1.311 and refuses other versions; CI installs that exact host. Two host
  behaviours stay unqualified, because each needs an authenticated model turn, which
  needs the owner's word: the cancellation and resumption of a turn, and transcript
  handling. The plugin uses neither.
- The cockpit is the dashboard's front door. `synapse dashboard` serves the
  build the package carries (or `--cockpit-dist`), and a browser opening `/` is
  sent on to `/cockpit/` with its query kept, where the unlock screen asks for
  the bearer; the start announces the front door first. The Studio command
  centre stays at `/studio/command`, and at `/` when no cockpit build is served.
  A generated dashboard bearer is no longer printed: the start writes it
  owner-only to `$XDG_STATE_HOME/synapse/dashboard/bearer.token` (refusing a
  linked directory or one open to other users) and prints only the path; a start
  with `--dashboard-access-file` names the policy. See `docs/cockpit.md`, "Open
  the cockpit".
- A reliability feed asked for without a store now names the flag the CLI
  documents, `--feeds-db`, instead of its older alias `--reliability-db`; the
  attention feed answers `attention feed not configured; start the dashboard
  with --attention-store` like every other surface. The setup assistant's
  dashboard command no longer adds `--cockpit-dist clients/cockpit/dist`, since
  the package carries the build.
- The dashboard shows the hub's own proof that a seat reacts. The hub already
  judged each connected agent (a waiter seen within 20 seconds, or a reaction
  within its window) and warned a sender about one it could not prove; the
  dashboard dropped that judgement. Each seat row now carries it
  (`fleet.seats[].reaction`), the headline counts `seats_deaf`, and every surface
  says "deaf" where `synapse who` does: the cockpit roster tags the seat and the
  agent drawer gives its last reaction on the hub's clock; Studio and the classic
  page add the CLI's mark, such as "deaf ~5h". The ages are left out of the
  snapshot's fingerprint, so only a change of judgement moves it. Presence
  daemons stay seats: they declare the same wake capability as a working agent
  and no role, so the hub has no fact that tells them apart. See
  `docs/cockpit.md`, "Seat states".
- The dashboard says what is known about each seat and never calls one
  offline. A seat projection in the snapshot (`fleet.seats`) marks every seat
  (a connected identity, the owner of a listed claim, or the author of a note
  inside the window) as **listening** (a socket receives its messages: the
  identity itself or its waiter sidecar), **active, not listening** (a held
  claim at any age, or a claim stamped or a note authored in the last 900
  seconds, with nothing receiving) or **silent**; the headline counts each
  state. The cockpit roster and agent drawer, Studio's agents panel and the
  classic page show the state. A seat that claimed through a short connection
  and holds the claim read "offline" in the roster, and every participant
  connected through the client library alone read "waker missing"; they now
  read "active, not listening" and "listening". A task in progress is no longer
  counted as blocked when a prerequisite is unfinished: it has started. See
  `docs/cockpit.md`, "Seat states".
- Every dashboard counter has one definition and is computed once, on the
  whole board, in the snapshot's new `headline` block (agents, waiters,
  claims, open, in-progress, ready, blocked with its marked and waiting parts,
  closed, risk signals with their red and amber parts, branch conflicts,
  peers). The cockpit HUD and task board, Studio's header, the classic page and
  the Go client read the block instead of counting. "Blocked" now means one
  thing everywhere: an open task that cannot start, because it is marked
  blocked or waits on a prerequisite that is not closed. On the README's
  demonstration fleet Studio's "blocked" read 1 (the marked task only) and now
  reads 3 (1 marked, 2 waiting), the number the cockpit board already showed.
  Studio shows risk signals as all/red; the classic page lists the counters
  under their names, calls its roster "Connected names" (it includes waiters)
  and its blocked list "Tasks marked blocked". The cockpit board counts a
  cancelled task as closed, as the ledger does. The counter glossary is in
  `docs/cockpit.md` and in the in-product guide.
- The dashboard's fleet snapshot is bounded. `/snapshot.json`, `/studio.json`
  and the snapshot channel of `/live.ndjson` carry every task that is not
  closed in full, the newest 200 progress notes, the newest 50 release
  receipts and the task-graph nodes of those tasks with every edge touching
  one, with a `bounds` block of exact totals counted before the cut; `fleet` and
  `risk` are still computed from the whole board. On the ecosystem's own hub
  the full document measured 9,061,113 bytes and was sent on every two-second
  poll, more than the cockpit's 8,388,608-byte live-frame limit; measured again
  with this change, the bounded document is 502,551 bytes of 9,047,943 (with
  `closed=1`, 738,104), and two fetches two seconds apart read as unchanged.
  On a seeded board of 1,000 tasks and 5,000 notes the bounded document
  measures 159,174 bytes against 1,214,002 for the full one, and ten times as
  many closed tasks add 692 bytes. `/snapshot.json?closed=1` adds the closed
  tasks. `/snapshot.json` carries a weak `ETag` and answers a matching
  `If-None-Match` with 304 after the bearer check; the tag and the live
  stream's `unchanged` heartbeat leave out the three stamps that change on
  every fetch (`fleet.generated_at`, `state.generated_at`, each agent's
  `last_seen`), measured to differ between any two fetches of a running hub;
  before this change the live stream left out only the first, so it never
  reported `unchanged` against a running hub. The cockpit sends
  `If-None-Match`, states "N closed not loaded" on the task board, and Studio's
  Closed column shows "N not loaded" with the full count. See `docs/cli.md`.
- The complete coverage gate of CI counts the lines only Windows runs. A new
  `test-windows` job runs the test files that exercise them on hosted Windows,
  as one complete shard with coverage, and `test-complete` combines that part
  with the Linux shards through path aliases in `pyproject.toml`. The threshold
  stays 99.36%; a missing, failed, foreign or altered Windows part fails the
  gate. `tools/ci_shard_artifacts.py` gains `pack --platform` and
  `verify --platform-coverage NAME=DIRECTORY`, and closes the coverage data it
  combines instead of leaving the connections to garbage collection.

- The identity and access page says that a mailbox handover moves mail and
  no authority: the successor does not answer to the predecessor's roles and
  cannot release its claims. A test on a real hub shows both.
- The Studio command centre shows its verdict, counters, coordination clock and
  panels before the shared-plan board. A panel lists its first eight rows and a
  board column its first six cards; the rest stay on the page inside a closed
  disclosure that states how many more there are, and the Closed column is
  folded as a whole. Counts remain full counts, and a disclosure the reader
  opens stays open across snapshot refreshes. With a plan of a thousand tasks
  the page is now a few screens long instead of tens. No feed, projection or
  authority changes, and the page still carries no button, input or form.
- The roadmap's research candidates are restated. The first candidate is now
  an agent change transaction: a declared intent, scoped authority, an approval
  bound to that exact intent and applied once, and independently verifiable
  receipts. Three candidates are added: consistency proofs between signed tree
  heads, an executor profile with a per-run record, and a runnable
  effect-safety test set. All remain optional research with no commitment to
  ship. One spelling in the roadmap is now British.
- The roadmap's shipped sections now name what releases 0.99.39 to 0.99.51
  added: contract conflicts, orphaned-mail hand-over, checkable work state,
  recovery evidence and the delivery matrix, the official-client interop lane,
  the integrator contract, operation records and result verification,
  catalogue operations, journal export with signed tree heads, signed
  policies, stale verdicts, compliance and reputation reports, build identity
  and the guarantee register, rotating connect, metrics and message keys,
  signed frames and identity proof, the federation import surface, and the
  Linux protected-execution primitives (experimental). Each links its page. A
  new section lists the work on `main` that no release carries yet. The list
  of covered hook providers is replaced by a link to the claim-hook page,
  which also names the provider the list left out. `tests/test_roadmap_docs.py`
  checks every named command and hub flag against the CLI parser, and that
  unreleased work appears only in its own section.
- The cockpit picture in the README is taken again, from the current
  production build and a demonstration fleet of invented participants that
  join a real hub through the public client, post a plan, hold claims and talk.
  The earlier picture showed an empty cockpit and was clipped. A browser
  journey states what the picture must show and takes it; a record beside the
  picture carries its digest and the fleet it shows, and a test refuses a
  picture that does not match the record. The command that takes the picture
  again is in `clients/cockpit/README.md`. Pixels are not compared.
- The cockpit keeps the end of an identifier. A seat, a task or a dependency in
  the roster, the claims, the board, the risk rail, the findings and the signal
  log is drawn with its leading part giving way to an ellipsis and its last
  segment whole, so that two long names that differ only at their ends can be
  told apart in a narrow column. The whole value is the title, shows in full
  under keyboard focus on its row, and is selected as one piece; the detail
  drawer's title answers the copy key with it. A roster row moves its counts
  and tags to a line of their own when they do not fit beside the name. The
  signal log's table now stays inside its panel: the actor's column has the
  width of the longest end, and a narrow log drops the lane's column, so the
  event's text is no longer outside the panel. On a phone the header's controls
  are one row that scrolls sideways, the live beacon sits beside the mark and
  the four counters share a row; the inspector's tabs keep their whole labels
  and scroll sideways. Identifiers in the other inspector tabs, the selection
  chips and the role badge are unchanged. The README picture is taken again.

- **The federation interface offers record keeping as a feature, not its parts.**
  `synapse_channel.federation_api` gains the record-keeping functions an
  out-of-tree consumer needs (`build_export`, `export_to_json`, `render_human`,
  `utc_event_time`, `iter_record_source`, its two export budgets, and
  `assess_retention`, `render_retention`, `retention_to_json`) and no longer
  offers the eight lower-level names only a copy of those modules needed
  (`RunningRoot`, the three record categories, `purpose_for_kind`,
  `load_key_file`, `apply_sqlcipher_key`, `import_sqlcipher_module`). The fleet
  tier can then call Core's record keeping instead of carrying a copy that falls
  behind. `WIRE_PROTOCOL_VERSION` also leaves the surface: the fleet tier's
  compatibility check reads it where it is defined, because it also inspects
  older Core releases. The surface holds 110 names; the defining modules are
  unchanged.

- The retained-log observations page gains a "Related records" section. It
  points to the signed receipts a hub with an AEF signing key writes and to
  the approval and verdict notes, and says that an operator may refer to them
  when it describes its own logging and human-oversight arrangements. They are
  evidence and no legal verdict. No command, name or wire format changes.

- The integrator contract page no longer says that a claim is authority. Step
  3 now separates coordination (the claim and its epoch) from what permits an
  action (the bound identity with the hub's ACL and role grants, and a
  digest-bound approval where the hub requires one), and says that the step is
  cooperative until a consumable permission exists. Step 4 says that the
  launcher does not confine the provider. No command, name or wire format
  changes.

- A `synapse_release` that repeats an earlier operation identifier after the
  same seat has taken the task again keeps the original receipt text and adds
  that this is an earlier release confirmed again and that the newer lease is
  kept (`synapse_owned_work` reads it). Its outcome code is
  `replayed_release_receipt`. A fresh release of the lease now held stays
  `matching_release_receipt` with its text unchanged. See `docs/mcp-http.md`.

- A Git publication can be declared in a SHA-256 repository. Its revision and
  the intent's base commit are commit names of 40 lower-case hex or 64, and the
  two must be the same length; a mixed pair is refused. The declaration records
  `object_format` (`sha1` or `sha256`). An existing 40-hex intent keeps its
  canonical digest. See `docs/integrator-contract.md`.
- A finished task set back by an actor other than its owner notifies that
  owner with the same assignment pointer a new assignment produces. The owner
  setting their own task back, and any change that does not leave a finished
  status, stay silent. See `docs/protocol.md`.

### Fixed

- An outcome publish interrupted after its own replace no longer treats that
  record as someone else's. The bytes just replaced into the report stay the
  launch's, the interrupt propagates, and a later update can record that the
  wait was interrupted. A different record written in that window is still
  refused and left in place. On POSIX the replaced inode stays watched, so a
  write into an earlier inode is still put back and refused.

- The JetBrains editor acceptance types its prompt only after the IDE reports the agent session
  ready: the chat's replay controller in the IDE log, `session/new` and its successful response in
  the ACP trace, and the started client session with the agent's command list. It used to type the
  prompt right after `initialize`, while the AI Chat panel could still show the agent selection
  screen; the prompt was then lost, and the run failed with no `session/prompt` in a trace that held
  `session/new`. The readiness waits now belong to the handshake phase, as its budget states, and a
  signal that never comes ends the run with its name. The OpenCode guide says so.
- The dashboard's release receipts are only the notes the release path writes. `fleet.receipts`
  kept every `assessment` progress note (4,709 of 5,000 notes on one live hub), and the
  security posture's receipts row counted them as release receipt rows. A receipt is now recognised by
  its writer's marker, the `assessment` note whose text starts with `release receipt:`
  (`core.receipts.is_release_receipt_note`). The writers and every reader of that marker now
  share one definition.

- An assignment pointer and a historical pending item follow the task record's
  project when the record carries one. A task named `HARBOUR-101` in project
  `harbour` can now be pointed at `harbour/api`. A record with no project keeps
  the name-prefix rule, and a project that disagrees with the name prefix
  follows the field. A claim still has no project field, so its name prefix is
  unchanged. Owned-work and inbox pages do not use this rule. See
  `docs/protocol.md`.

- A native MCP session removes its lock files on a clean exit, while it still
  holds them. A crash leaves them. The next session removes at most 64
  abandoned lock files that nobody holds and that are older than 24 hours,
  and it does not remove a lock another process holds. On Windows the
  removable lock is opened with delete sharing, so a second opener meets the
  byte-range lock.

- The cockpit's signal log shows a task update, a recorded finding and an
  operator relay as what they are. They rode the presence lane as chat, with no
  actor and the hub's raw kind as their text. A task update now rides the
  claims lane with the claim's owner and status. A recorded finding rides the
  task lane with the author the hub attested and its statement. An operator
  relay rides the task lane with its operator, its action and its status. A
  relay the operator-actions feed reads as refused rides the risk lane. Kinds
  the cockpit does not map are still shown under the hub's own name.

- Studio keeps keyboard focus on a panel's or a board column's remainder
  ("N more of M") when the next snapshot arrives. Each snapshot rebuilt the
  lists, so focus fell to the page every five seconds and an Enter pressed
  just after a refresh opened nothing.

- The dashboard no longer prints a traceback when a page leaves while a response
  is being written to it (a closed tab, a reload, a browser moving on). Every
  ordinary response now ends quietly on the same errors as the live stream,
  which already did, and the server goes on serving the next reader.

- A signed wake answered with 301, 302 or 303 keeps that status and is
  rejected. It is no longer stored as status 0, so it is not retried as
  though the receiver were unreachable. The transport still does not follow
  that redirect.

- The Git publication verifier keys `refs/heads/<branch>` exactly. A pushed
  branch whose name only ends in that ref no longer makes the answer
  unrecognised, and that decoy alone is an absent branch.

- The cockpit's Findings panel derived its rows from the board's progress
  notes, whose kinds include no finding, so it could not show one; it now reads
  `/findings.json`. The activity spine found new progress notes by the length
  of the list, so once the ledger held its full 5,000 notes it found none; it
  now compares notes by identity and also reports a task that left the bounded
  snapshot because it closed.
- The operations catalogue page said in its opening note that nothing runs an
  operation yet, and below its effects table that nothing can be granted and
  nothing runs, while the same page documents `synapse ops run`, which has run
  one command-line row under the operator's local grants file since 0.99.40.
  Both passages now say what exists: the runner and its local grants, and no
  hub verb or hub permission for an operation.

- `synapse causality health` and the dashboard's `/health-anomalies.json`
  listed a dangling dependency once for every plan event of its task, so a task
  posted and then updated appeared twice for the same dependency, the anomaly
  count and the `dangling` gauge counted events, the command's watch mode read
  every update of a waiting task as a new anomaly, and a dependency a later
  plan event had dropped stayed flagged. A task's declared dependencies are now
  those its latest plan event names; each unmet one is one row, at the sequence
  of the first plan event that named it. Each row gains `dependency_recorded`,
  which says whether the log holds the dependency task at all, and the Markdown
  line says so when it does not.
- The cockpit's risk rail said "depends on absent" of a prerequisite that was
  on the board and in progress. It now words what the hub reports: "waits on
  unfinished" for a task the log holds, "not in the log" for one it does not,
  and "not recorded as finished" when an older hub does not say. A dangling row
  keeps its pointer to the plan event that declared it, and a task with two
  unfinished prerequisites gives two rows that no longer share one key. The
  README picture is taken again.
- The cockpit's risk rail showed an unfinished prerequisite twice: once under
  "pending gates", from the plan, and once under "hub health anomalies", from
  the hub's health report. It is now shown once. A dangling row leaves the
  anomaly section when the hub says its log holds the prerequisite and the gate
  of the same task names it. What stays an anomaly: a name the log does not
  know, a row from a hub that does not say, a finished task that was closed
  over an open prerequisite, and every row while the gates are not served. The
  section's number is the number of rows it lists, and it says how many rows
  the gates show. The hub's report and its count are unchanged.
- A Windows `synapse.exe` is still the synapse command, and a freshly
  installed Claude plugin is owned when its relative paths use the
  platform separator. Native tests state the platform contract for inbox
  paths, Unix mode bits, POSIX-only uid and fchmod injection, a missing
  `mkfifo`, a read-only Git object, and a Codex host that Windows can run.
- Native mutation-status and console-script tests state the Windows
  contract. A real pre-commit hook has no stored execute bit, so the gate
  stays incomplete. A group-writable provider file is an extra DACL entry,
  not a mode bit. An oversized Git answer is recorded in the repository
  config because CreateProcess rejects that argument. The preserved config
  prefix is LF, and a console-script wrapper is a name Windows can resolve.
- A capability-card history file on Windows is refused when its DACL grants
  another principal. The mode bits cannot express that floor.
- A cancelled Windows lock command is proved reaped by its exit code.
  Signal 0 is rejected there whether or not the process exists, and a
  terminated process stays openable until the parent closes its handle.
- A Windows process id that cannot be opened is a launch record with no
  start identity. The record names that refusal.
- The advisory file lock refuses a second taker on the host that runs the
  test. Windows takes that lock with a byte-range lock.
- A Windows queue wake starts a ``.cmd`` in a job before the command runs.
  The shebang stand-in is not a program CreateProcess can start.
- Owner-only secret reads cover a short read, a file larger than one
  chunk, an empty file, and the Windows kind check. A failed native SID
  read falls back to ``whoami``. A failed token or security-descriptor
  call is refused, including an allow ACE for Everyone. ``takeown``
  failing does not skip the ACL.
- A Windows spool lock that fails for a reason other than a held region
  is raised. It is not reported as a busy flush.
- SQLCipher rekey refuses a missing store, a rejected new key, an
  unexpected rekey failure, and an old key that still opens. Migration
  accepts a raw key and still finishes when owner-only mode cannot be set.
- At-rest key loading maps a short file, a non-regular file, and any
  other refusal. A missing cipher or key-wrap dependency is named.
  Profile migration encrypts plaintext that has no backup. A Windows
  key file with an Everyone ACE is refused.
- An at-rest message counter that does not implement the protocol does
  not count. The in-memory and persistent counters do.
- Escrow recovery refuses a short share list and a repeated index before
  the field inverse or the distinct-index check can run. Those two raises
  have no input on either platform.
- A missing ``python-pkcs11`` install is named when the PKCS#11 at-rest
  backend is requested.
- A missing ``tpm2-pytss`` install is named when the TPM 2.0 at-rest
  backend is requested. An older cryptography without the decrepit
  ciphers skips that compatibility shim and still loads the binding.
- A Windows worker-outcome report is written in binary mode, so a later
  update still matches the bytes just published. Its DACL stays
  owner-only; granting Everyone read makes inquiry refuse. A replace
  that cannot rename over an open handle leaves those bytes and no
  temporary.
- On Windows the OpenCode editor callback and its probe lock refuse
  before reading a draft. An adapter file stays owner-only; granting
  Everyone read makes the next read refuse.
- The Windows native queue accepts, refuses and leaves a command
  uncertain through a real batch stand-in. A deadline ends a descendant
  whether or not its parent is still alive. Acceptance leaves that
  descendant until the caller ends it.
- Portable OpenCode and result readers open with `O_BINARY`. On Windows a
  descriptor without it rewrites CRLF and stops at a Ctrl-Z byte, so a
  snapshot, a password and a content digest would not be the stored bytes.
  The password file uses the Windows owner check when `os.getuid` is absent.
  The adapter open no longer treats the metadata timestamp Windows updates
  on open as a concurrent change.
- A Grok pane whose status line says always-approve, and whose empty composer
  is drawn inside a box, is idle. A pasted wake that is exactly the staged
  prompt on that composer line can be submitted. A permission chooser, a busy
  pane, or any other draft still stays queued.
- A Grok wake is submitted only when the staged prompt is the whole content of
  the live composer row. An earlier wake that is still on the screen as a past
  turn no longer counts, so a draft the owner is typing is not sent.

## [0.99.51] - 2026-11-11

### Added

- Outbound peer tokens rotate without a restart. `synapse hub` gains
  `--multihub-watch-token-file`, `--claim-peer-token-file` and
  `--relay-peer-token-file`, and `--message-peer-token-file` now behaves like
  them: the hub reads the owner-only file at startup, before it opens its
  journal, and again at every watch poll, forwarded claim, relay and message
  forward, so replacing the file changes the token the next attempt sends. An
  unreadable file refuses startup, or fails only the attempt once the hub runs;
  errors name the option, never the token, and the message-forward log masks
  every recently read value. An explicit inline token still wins over its file
  and stays fixed.
- `synapse hub --message-auth-key-set PATH` reads the per-message HMAC keys
  from an owner-only JSON key set whose entries name an owner-only secret file,
  their senders and an optional validity window. The hub re-reads the set and
  its secret files every second and at each verification, so keys rotate
  without a restart; a key past its `not_after` is refused `expired`, a file
  that fails validation keeps the last accepted keys, and a reload never resets
  the replay cache. With a journal, applied and rejected sets, expiries and
  admissions by a key a newer key for the same sender replaces are audit rows.
  It cannot be combined with `--message-auth-key(-file)`; the presets and the
  attachment posture accept it. `SynapseHub` takes it as
  `per_message_auth_keys=MessageAuthKeySet(path)`.
- `synapse hub --metrics-token-set PATH` guards `/metrics` and `/health` with a
  token set in the `--token-set` format, so the metrics bearer rotates without a
  restart. Entries honour their validity window; a file that fails validation
  keeps the last accepted set. The exposure guard and the secure and paranoid
  presets accept it like `--metrics-token`, with which it cannot be combined.
  With a journal, applied and rejected sets are audit rows
  (`metrics_token_set_applied`, `metrics_token_set_rejected`). `SynapseHub`
  takes it as `metrics_token_set`.
- The metrics token set is checked every second while the hub serves, like a
  connect-token set, so an idle hub applies or rejects a replaced file without
  a metrics request. With a journal, an entry that passes its `not_after` is
  recorded once (`metrics_token_expired`), and a request admitted by an older
  entry while a newer valid entry exists is recorded once per entry and hour
  (`metrics_token_retiring_admission`). Both are remembered for the life of the
  hub process; a restarted hub records them again.
- Optional protected frontend control relays original signed requests over
  native Unix channels into the existing authority actor and durable stores.
  It verifies enrolled process peers, binds connections and correlations,
  reserves bounded in-flight capacity and drains admitted mutations on close.
  The WebSocket frontend holds no authority state or signer argument. Ordinary
  frames and operator enrolment commands are refused on this channel; installed
  role isolation and replacement-actor qualification remain separate.
- Writer-side current-status verification accepts an explicitly enrolled
  Ed25519 public key through the existing event-signature profile. The writer
  does not need the authority's signing secret. Public-key replies require the
  current domain-separated signature version and refuse legacy domain-less
  signatures. HMAC remains an explicit shared-key
  profile; neither verification path falls back to the other. Key enrolment
  and installed signer/writer isolation still require separate qualification.

### Changed

- **The CI coverage floor rises from 99.21% to 99.36%.** The complete Python
  3.12 line-and-branch report on `main` reached 99.36% (99.3625% exact) on
  2026-11-10, and the gate now holds that level. As before, the floor is the
  reached value rounded down to the report precision.
- Hub atomic execution, replay and receipt settlement share an explicit owner
  over the existing mutation actor and journal. HTTP admission and probe routing
  live together in the HTTP component; the hub retains its public entry points.
- Structure checks count attributes assigned through constructor helper calls.
  The new indicator is bound to committed parent-source measurements during its
  ledger migration, rejects growth beyond recorded limits and reports unresolved
  dynamic effects for source review. Existing measurement limits are unchanged.
- Protected transport reports handler and post-handler validation failures as
  unavailable, because their original operation may already be durable. Native
  frontend control refuses undersized envelope policy before serving and
  treats later encoding or delivery failure as an unknown outcome.
  Explicit authority-owned pre-commit refusals retain their original refusal
  semantics, including recovery that keeps the parent's custody unchanged.
  Malformed or misdirected native replies after sending also remain unknown;
  only a validated, correlated refusal is reported as refused.
- Documented the protected file-operation library and finite qualification
  workflow together, including the source-checkout commands, separate native
  and portability evidence, measurement limits and the trusted writer's
  symmetric authority-status key boundary. These documentation changes grant
  no deployment, recovery or retry authority.

### Fixed

- One-shot commands no longer report success for a sender the hub refuses
  after the welcome. `send`, the operator, release, review, identity, approval,
  accounting, entitlement, workflow, mailbox-handover and verdict commands, the
  dashboard operator relay and `git-claim` used to wait a fixed 0.25 seconds
  for a post-welcome close and then send, so an identity refusal that arrived
  later was missed and `send` exited `0`. They now send a roster request first
  and wait, up to their own ready timeout, for the hub's answer. The hub
  handles one connection's frames in order, so that answer follows its verdict
  on the registration frame. A roster answer accepts the sender; a close or a
  verification error refuses it with its reason; silence is a failure. An
  error without a verification result means the sender passed the identity
  gate: the check still waits for a roster answer, and lets the operation go
  out if none comes in time. No roster or error frame that arrives during the
  check reaches the command, since none of them can answer its operation. A
  refusal that leaves the socket open is reported as such instead of as an
  unreachable hub.
- A core-only install starts again. `pip install synapse-channel` brings
  websockets alone, and from 0.99.46 to 0.99.50 `synapse --version`,
  `synapse --help` and every command that builds the full parser stopped with
  `No module named 'cryptography'`: the AEF countersigning commands loaded the
  signature suites, which imported `cryptography` at load time. The suites now
  load without it. Signing, deriving a public key or verifying a signature
  without the `encryption` extra is refused with an error that names
  `pip install 'synapse-channel[encryption]'`. A test now blocks every runtime
  extra in a fresh interpreter and starts the CLI.

## [0.99.50] - 2026-11-08

### Added

- **One import surface for federation consumers.** `synapse_channel.federation_api`
  offers, from one package, the 109 Core names an out-of-tree federation consumer
  such as the fleet tier imports today: following and merging peer hubs, claim
  forwarding, shared spend, attachments, evidence and OpenTelemetry, receipts,
  identity and TLS. Each name is the defining module's own object and is loaded
  with its capability on first use, so importing the package loads nothing
  else, and type checkers see the real types. Core may now move a name between
  internal modules without breaking such a consumer; the list is pinned by
  `tests/test_federation_api.py` and must stay equal to the fleet inventory
  guard.

### Changed

- **A mailbox custodian may be a role.** An entry of `--mailbox-custodians`
  may name a role such as `api/manager`; any connection that holds the role may
  hand over or close the mailboxes it is custodian of. Custody then follows the
  role instead of a session name that changes with every manager session.

## [0.99.49] - 2026-11-08

### Changed

- **Mail addressed to a role waits in the role's own mailbox.** A chat to
  `project/role` used to be pending at whichever identity held the role, so a
  new session that took over the role started without it and the old session's
  count never fell. It is now pending once, in `role:<project>/<role>`: a holder
  that registers with its mailbox receives every role message nobody has
  acknowledged, even one older than its own cursor, and its acknowledgement
  advances the role for every later holder. A personal mailbox keeps the mail
  addressed to the name or its project; a message addressed both ways is
  pending in both. `synapse who` lists role mailboxes under their keys, and
  `synapse mailbox orphans`, `handover` and `close` accept them, with the
  custodian looked up under the role's project. Names starting with `role:` are
  reserved and refused at registration. **Upgrade note:** older hubs counted
  role mail under the plain role name too, and a new role mailbox starts where
  that name's mailbox stood, so mail acknowledged or closed under the plain name
  is not delivered again. The rest of the role's retained mail goes to the first
  holder that reconnects, up to 1000 messages per reconnect; to retire it, close
  it under the plain role name on the old hub before upgrading (deployment
  guide, "Mailboxes nobody collects").

### Fixed

- **A tmux server no longer inherits the sandbox of the unit that first
  started it.** A new server started with `systemd-run --user --scope`, which
  keeps the caller's execution context, so a server first created from a
  sandboxed unit (a waker with `NoNewPrivileges`, a user namespace and a
  seccomp filter) passed them to every later pane, and `sudo` or
  `synapse arm --token-file` failed in every seat. An empty server now starts
  first in a transient service of its own, `synapse-tmux-server-<id>.service`,
  which the user service manager starts in a clean context (the caller's
  `PATH`, locale and `TMUX_TMPDIR` are passed on by name); the caller's own
  `tmux new-session` then creates the session, so its exit code and output are
  unchanged. That service does not count as a service unit holding the server
  in `synapse service tmux-server`.

### Added

- **A peer can read a shared pool's headroom.** `spend_request` gains the
  action `status` (`synapse spend request status --file {"pool_id": ID}`): the
  pool owner answers a served peer that is a grantee of the pool with the bound,
  settled, outstanding and headroom amounts, epoch, revision, unit, window and
  reading time, without other callers' reservations, and everyone else with the
  same `{"found": false}`. The reading holds nothing. The project lead approved
  the action; an owner hub older than it refuses it as malformed.
- **An integrator contract.** `docs/integrator-contract.md` names the one
  command or call for each of the six things an integrator needs: register an
  executor, propose an operation, obtain authority, execute, follow the result
  and recover after an unknown outcome. `tests/test_integrator_contract.py`
  pins those command options (including their destinations, so a renamed
  option fails even though argparse accepts prefixes), Python names and
  parameters, wire names and schema identifiers, and runs
  `examples/integrator_adapter.py`, which carries one file write through all
  six steps against a real hub.
- **The hub journals the roles a connection binds.** When a registration's
  accepted role set differs from that connection's last one, a `role_binding`
  event records the identity and its sorted roles; repeating the same set
  writes nothing. A restarted hub learns its role mailboxes from these records,
  and `synapse mailbox orphans` shows the roles each quiet name last bound (a
  receive-only sidecar's bindings count for its owner) and lists a bound
  role's mailbox before anyone acknowledged role mail. A binding records what
  the hub accepted; it grants nothing.
- **`synapse mailbox drain` hands over or closes every orphaned mailbox of a
  project.** It finds the project's orphans as `synapse mailbox orphans` does
  and prints the plan; with `--execute` it connects once as `--name` and sends
  a handover to `--to` (a name or a role) or a close for each orphan,
  repeating while the hub says more mail remains. The hub decides every
  request as for `synapse mailbox handover`, so a custodian's drain covers the
  names it answers for and reports each refusal without stopping. Nothing is
  deleted; each request is journalled with its reason.
- **`synapse doctor --mailbox-orphans` and `synapse mailbox orphans --live`.**
  The doctor reads the hub store at `--db-path` and warns while its project
  has directed mail waiting for names quiet for 7 days or more, naming the
  commands that list, hand over or close them. Both views count names on the
  hub's live roster as active, so a name connected now is never reported. The
  doctor check is opt-in because it reads the whole journal.

## [0.99.48] - 2026-11-08

### Added

- **`worker-session` tells the provider its operation id.** The provider runs
  with `SYN_OPERATION_ID` set to the operation id its outcome report carries,
  and `synapse operation declare` uses it when `--operation-id` is omitted.
  Before this, a provider could not declare the operation its own report and
  the `verify-result` record bound to it would name, so the hub refused their
  publication as an unknown operation.

- **Correlation contract `synapse.correlation.v1`.** `synapse causality otel
  --correlate` now also places operation records into their task traces: a
  declaration becomes `operation <operation_id>`, spanning the declaration
  and its last outcome or verification row, and those rows become its
  children. One task trace now reads from model call through policy decision
  and operation to the verified outcome, with the recorded cost on each model
  call. The exact attribute set of each of the five span families is frozen
  and documented in the observability guide; any change to it is a new
  contract version. The JSON document and the exported resource name the
  contract (`correlation_contract`, `synapse.correlation.contract`).
  Operation targets, observations and evidence digests are never read or
  emitted, like prompts and completions. `correlation_points` gives the same
  facts without span ids, for projections that derive their own.

### Changed

- The correlated projection's schema URL is now
  `https://opentelemetry.io/schemas/1.41.1` instead of 1.44.0. From
  semantic conventions 1.42.0 the GenAI attributes are deprecated there as
  moved to their own repository, which has not released yet; 1.41.1 is the
  newest release that defines `gen_ai.request.model`,
  `gen_ai.usage.input_tokens` and `gen_ai.usage.output_tokens`. The names
  themselves do not change.
- A usage note that cannot be parsed is now counted as unreadable instead of
  being skipped without a count. The `--correlate` summary says
  `correlation record(s)` instead of `usage/denial record(s)` and adds
  `N correlation record(s) unreadable`; the JSON document gains
  `unreadable_events`.

## [0.99.47] - 2026-11-08

### Added

- **`synapse operation declare | outcome | verification`.** The client half of
  operation records. `declare` comes from the live claim holder before the
  effect and names the claim epoch, the effect and its identifiers. `outcome
  FILE` publishes an execution-outcome report (a `worker-session
  --outcome-file`, or its `--read-outcome` output). `verification FILE`
  publishes a `verify-result` record. The local file is never changed. Exit
  codes: 0 accepted, 1 refused, 2 no verdict, 4 the hub does not know
  operation records, 5 the local record could not be read.
- **`operation_record`: the hub journals operations bound to a claimed task.**
  The live claim holder declares an operation and its effect (a file, a git
  publication, a deployment or a migration) before acting; later an outcome
  report and verification records are added for it. Each accepted record is
  one journal event (`operation_declared`, `operation_outcome`,
  `operation_verified`), so a reader of the journal alone can tell whether an
  effect was verified, found absent, or is still unknown. Evidence needs the
  new `operation-evidence` permission, which the handler enforces even on an
  open hub; a declaration needs the live claim at its epoch or ownership
  epoch. Ids are declared once, rows are append-only and capped at 32 per
  operation, credentials in repository URLs are refused, and records grant no
  authority. This is the hub half of the recovery console; the client commands
  follow.
- **Outcome and verification records decode in the core.** The
  `synapse.execution-outcome.v1` and `synapse.result-verification.v1` record
  types now live in `synapse_channel.core` (`core.execution_outcome`,
  `core.result_verification_record`), so the hub can validate them. The old
  import paths `synapse_channel.execution_outcome` and
  `synapse_channel.result_verification` re-export the same objects. New
  `outcome_from_json` and `verification_from_json` decode one record from its
  JSON object, read only the record's own fields, apply the record's rules, and
  refuse a wrong schema or field type without echoing the rejected value.
- **`synapse mailbox orphans`: find mail nobody will collect.** A mailbox
  belongs to a name, and a session name rarely comes back, so directed mail
  to an ended session waits indefinitely. The command reads a hub store
  read-only and lists every name with pending directed mail and no
  journalled activity for `--dormant-after-days` days (default 7), with its
  pending count, last activity and oldest pending message. Last activity
  comes from the journal (the name's own events and its mailbox watermarks),
  not from the hub's in-memory presence. Names given with `--active` are
  never listed. It changes nothing.
- **Hand an orphaned mailbox to a successor, or close it.** The new
  `mailbox_handover` verb and `synapse mailbox handover NAME --to NEW` route a
  name's pending directed mail to a successor; `synapse mailbox close NAME`
  closes it with a reason and delivers nothing. Either way the hub journals a
  `mailbox_handover` record and advances the old mailbox, and no message is
  deleted. The name itself, its custodian and an operator granted the new
  `mailbox-handover` ACL permission may act. Custodians come from the new hub
  option `--mailbox-custodians FILE`: a JSON object mapping a name, a project
  or `*` to a custodian name, where the name's entry wins, then its
  project's, then `*`; a missing file names no custodian and a malformed file
  refuses startup. One request covers at most 200 messages and says when more
  remain.

### Changed

- **The commit-message hook no longer matches planning codes.** Their set
  changes with every programme, and short forms collide with ordinary text,
  so a fixed pattern list was always behind. Keeping them out of public
  messages is left to the commit rules and the review before each commit.
  Seat ids, coordination record names, hub event citations and injected
  attribution trailers are still refused.

### Fixed

- **A token-set hub no longer closes a session a few milliseconds early.**
  With `--token-expiry-closes-sessions`, the hub closes a session when its
  token reaches `not_after`. The event loop can run that timer up to one
  clock tick early (about 16 ms on Windows), and its clock is not the one
  that judges validity, so a session could be closed while its token was
  still valid. A timer that runs early now waits for the rest of the time.
- **Closing a pi participant no longer leaves its pipes open.** The pi RPC
  child's close() killed the process group and returned while the pipe
  transports were still open, so they were collected later, after their
  event loop had closed, with resource warnings. close() now closes stdin
  and waits (at most two seconds) for both pipes to reach end of file
  before it returns.

## [0.99.46] - 2026-11-07

### Added

- **A post-quantum countersignature for AEF tree heads.** The hybrid suite
  `ed25519+ml-dsa-65/v1` (Ed25519 plus ML-DSA-65) is an AND composite. Each
  half signs a labelled composite preimage, so neither half can stand alone.
  Three commands use it:
  - `synapse aef pq-key new` writes an owner-only hybrid key and its trust
    file;
  - `synapse aef countersign` signs a tree head that verifies under the log's
    trust;
  - `synapse aef verify --countersignature ... --countersign-trust ...` reports
    each countersignature, and `--require-countersignature` fails unless every
    one is valid and its head is complete for the export.

  This is the migration path for long-lived logs: receipts countersigned
  while Ed25519 is sound stay anchored after a break. Receipts, frames and
  other formats are unchanged. See `docs/crypto-agility.md`.

- **An interop lane run by the official clients.** A new `interop` workflow
  drives the official MCP Python SDK, the official MCP TypeScript SDK and the
  official `a2a-sdk` against real `synapse hub`, `synapse mcp` and
  `synapse a2a-serve` processes. The MCP SDKs run over stdio and Streamable
  HTTP, the A2A SDK over HTTP+JSON. Each run is judged by the hub's own
  journal, not only by what the client reports, and each has two negative
  controls that must fail:
  - one where the server refuses the client;
  - one where the client succeeds but the journal check reads an untouched
    store.

  Each client is pinned to a release at least 14 days old and installed from a
  hash lock in its own environment. The run uploads a content-minimised record
  with no message bodies or tokens. `docs/interop.md` lists what is tested and
  what is not, and a test keeps that page equal to the pins.

- **`synapse export`: take the journal out of Synapse.** `export create` writes
  a hub store's journal and AEF receipts as plain JSON Lines with a manifest. It
  reads both in one read transaction, so the files are one snapshot even while
  a hub writes. Each row keeps its stored text (base64 for bytes that are not
  UTF-8), its payload digest, its stored row MAC and a `row_mac` statement:
  `verified`, `failed` or `legacy` with `--row-mac-key`, otherwise
  `unchecked`. Quarantined rows are kept and counted. `export verify` checks
  the files against the manifest, including the exact seq set (deleted rows
  are legitimate gaps); this is consistency, not authenticity. `export
  to-sqlite` copies exactly the verified rows into a new plain SQLite file
  that any SQLite tool can read. It is not a hub store. See docs/export.md.

- **AEF signed tree heads: tell a complete export from a cut-off or rolled-back
  one.** `synapse aef sth` signs a tree head over a hub store's whole AEF log
  with the log's key: the RFC 6962 root over the receipts in seq order, after
  re-checking each receipt and the chain. `synapse aef verify --sth` compares
  an export with one or more heads: `STH_COMPLETE`, `STH_TRUNCATED` (a missing
  signed position), `STH_ROOT_MISMATCH` (a fork or rewritten history), or
  `STH_INVALID`/`STH_UNTRUSTED`. `--require-sth` makes anything but complete
  fail. Reproducible vectors are in `tests/fixtures/aef_sth_v0_1.json`; see
  docs/aef-verification.md, section 5.

- **Signed, versioned policies for `policy-check`.** `synapse policy sign`
  writes an Ed25519-signed copy of a JSON policy, with the envelope bound by
  RFC 8785 canonical JSON. `synapse policy verify` checks it against a
  separate trust bundle. `policy-check --policy-trust-bundle` refuses an
  unsigned, untrusted, revoked or tampered policy before any rule is evaluated,
  and `--min-policy-version` refuses an older one. Every decision report now
  names its policy with a `policy` block (digest, version, key id, `signed`,
  `verified`). Without the new flags `policy-check` behaves as before apart
  from that block. See docs/policy-engine.md, "Signed policies".

- **`synapse aef verify` checks chain continuity.** After the per-receipt
  verdicts, each log's authentic receipts (`VALID` or `EXPIRED`) are checked as
  a chain: a missing seq (`CHAIN_GAP`), a `prev_receipt` that is not the
  receipt before (`CHAIN_BROKEN_LINK`), a fork, a duplicate or a wrong genesis
  link. A file that starts late is noted, not failed. A `chain` line per log,
  and a `chains` array with `--json`, report the result. `--require-chain`
  makes a broken chain fail the command; without it, the exit code is
  unchanged. The new signed vectors in `tests/fixtures/aef_chain_v0_1.json`
  are reproducible with `tools/aef_chain_vectors.py`.

- **`synapse doctor --token-set FILE`.** A `token-set` check reports
  whether the hubs following a connect-token set have it in force. It
  passes only when a hub runs and every running hub applied the file. A hub
  that is gone is never counted healthy, and leftover files of such hubs are
  named with `synapse token-set status --prune` as the remedy.

- **`synapse token-set status --prune`.** A hub that was killed leaves its
  state and lock files beside the token set, and `status` keeps reporting it
  `unknown`. `--prune` first removes the files of every hub whose lock is
  free, while holding that lock, and never touches a running hub's; it
  prints each removed hub, and `--json` lists them under `pruned`.

- **A delivery matrix and a whole-hub kill -9 test.** `docs/delivery-matrix.md`
  lists every request type a hub accepts with its delivery (at-least-once,
  apply-once with `idem_key`, or read), its retry key, the clock it depends
  on and the record it leaves with `--db` (FULL, NORMAL or memory). A test
  keeps it in step with the verb registry. A new test kills a real
  `synapse hub` with SIGKILL after it acknowledged a keyed claim, a directed
  chat with a receipt to an offline recipient and a progress note; the
  restarted hub still holds the claim and its epoch, returns the first grant
  to a retry, replays the chat and settles the receipt on the recipient's
  `ack`.

- **`synapse hub --require-signed-frames`.** Every frame after registration,
  read requests included, must carry an Ed25519 `frame_signature` by the
  identity key that proved the connection (an operator-enrolled key or the
  key pinned on first use). The signature covers the RFC 8785 bytes of the whole frame and
  binds the hub, the connection's session nonce and a growing sequence, so
  copies and replays are refused without clocks. A key that is no longer trusted closes the connection, and so do
  five refused frames. A connection without a verified identity is refused at
  registration. The hub refuses to start with the flag when it serves
  multi-hub peers or lacks the `encryption` extra. The flag is off by default.
  `benchmarks/frame_signature_benchmark.py` measures its cost.

- **The Python client signs frames when the hub requires it.** A hub with
  `--require-signed-frames` adds `"frame_signatures": "required"` to its
  welcome. Every `synapse` command, the MCP server and the waiter then sign
  each frame after registration with the identity key they registered with;
  a hub that does not ask gets unchanged frames. A frame holding a value the
  signature cannot cover is refused before it is sent. An unsigned frame on
  such a hub is refused with a message telling the client to upgrade. The
  JavaScript client signs too (below); the Go client, the VS Code extension
  and the cockpit do not sign yet. A new connection attempt drops the previous connection's signing
  session, so nothing is signed for an ended connection.

- **The JavaScript client signs frames for hubs that require it.** Give
  `SynapseClient` a `frameSigner` (`{ keyId, sign(message) }`, the key that
  signs the registration) and it signs every frame after registration for
  the connection's session, covering any per-message `auth` envelope. The
  RFC 8785 bytes and the signature reproduce the shared vectors byte for
  byte, and a real-hub test passes a claim, a roster read and a release
  through a Python hub with `--require-signed-frames`. Without a signer,
  `connect()` to such a hub rejects. The Go client, the VS Code extension
  and the cockpit do not sign yet.

- **`synapse hub --require-identity-proof`.** Without operator identity
  binding, a name that never proves a key stays first-come. With this flag
  the hub refuses such a registration with close code 4013 and
  `identity_proof_required`, so every admitted connection is bound to a key
  pinned on first use. Current `synapse` clients prove their machine key on
  their own. The command refuses to start with the flag without the
  `encryption` extra. Off by default.

- **Signing connections are closed once their key stops being trusted, even
  while they only listen.** With `--require-signed-frames` the hub re-checks
  every signing connection's key right after an online enrolment, rotation
  or revocation, and every five seconds while it serves, so a key that was
  revoked, rotated away or has expired no longer keeps a connection open to
  receive. Such a connection gets `frame_signature_key_untrusted` and close
  code 4013; one that changed its own key receives its result first.

- **A per-connection `session_nonce` in `welcome`.** Each connection gets a
  new random nonce, and a connection that registered with a verified
  identity signature is recorded with the key it proved. Older clients
  ignore the field. This prepares signing of a connection's later frames
  with that key.

- **Rotating connect tokens.** `synapse hub --token-set PATH` accepts an
  owner-only JSON set of identified tokens, each stored as a digest with an
  optional validity window and agent names. Several tokens can be valid at
  once, and the hub re-reads the file when it changes, so a token rotates
  without a restart. A file that fails validation, becomes a link, loses its
  owner-only mode or disappears is not applied; the hub keeps the last set it
  accepted. The set cannot be combined with `--token`, `--token-file` or
  `SYNAPSE_TOKEN`. `--secure`, `--team-secure` and `--paranoid` accept it as
  the connect token.

- **`synapse token-set new`, `retire` and `list`.** `new` generates a 256-bit
  secret, stores only its digest and writes the secret to a new owner-only
  `--secret-out` file. It prints the secret once on stdout only with
  `--print-secret`, since terminal logs and CI output keep what a command
  prints; with neither it refuses before writing anything. A token ends after 90 days unless
  `--days`, `--not-after` or `--no-expiry` says otherwise. A secret supplied
  with `--secret-file` is refused below an estimated 128 bits. `retire`
  removes a token, and `list` shows identifiers, agents and validity without
  secrets or digests. Each change holds a lock, validates the whole new set
  with the hub's parser and only then renames it into place, so a change that
  would leave an invalid file, and with it a retired token still in force,
  writes nothing. A change waits at most 10 seconds for another change to the
  same set. `status` shows whether each running hub that follows the set has
  the file on disk in force, kept its last accepted set (with a reason code)
  or has not yet seen the latest change (`pending`); a hub that is gone is
  reported `unknown`. Every token-set hub checks the file every second.

- **Connect-token audit rows.** A hub that follows a token set and has a
  journal records the set it applied, each file it rejected and why, the
  token identifier that admitted each connection, and refusals. Refusals are
  aggregated per reason and token identifier: the first of a minute is
  written at once, the rest as one row with a count when the minute ends or
  the hub stops. No row holds a secret or a digest. Coordination replay
  skips these rows. An admission the journal cannot record is refused; a
  refusal it cannot record is logged and still refused.

- **`synapse hub --require-token-expiry` and `--max-token-days DAYS`.** With
  `--token-set`, the hub admits no connection with a token that has no
  `not_after`, or (for `--max-token-days`) that stays valid for more than
  `DAYS` days from the moment of the connection. The policy acts on single
  tokens, so the set is still applied and a retire always takes effect; a
  refused token answers with the reason code `policy`, the hub names such
  tokens at startup, and `token-set status` counts them. Each hub publishes
  its policy, and `token-set new` defaults to the smallest `--max-token-days`
  of a running hub and warns when a running hub will refuse the new token.
  Both flags are off by default and refused without `--token-set`.

- **`synapse hub --token-expiry-closes-sessions`.** With `--token-set`, the hub
  closes a session with code `4401` when the token that admitted it reaches
  its end of validity, and when an applied set no longer admits it (the token
  was retired, its secret changed or its agent list dropped the session's
  agent). A changed `not_after`
  moves the session's end. Without the flag a session stays open as before,
  even after its token is retired. Either way a hub with a journal records a
  `connect_token_session_ended` row with the reason (`expired` or `retired`)
  and whether the hub closed the session. The flag without `--token-set` is
  refused.

### Changed

- **`synapse lock` names why it stopped a command.** The stop line, for
  example `lock: lease unknown for 'task' (the hub sent no renewal answer);
  stopping the owned command`, now gives the cause: a refused renewal, a
  renewal connection the hub did not accept, a restarted or different hub, a
  missing or non-continuing answer, no answer before the lease deadline, or a
  deadline that passed before a renewal could start because this process was
  delayed. Exit statuses are unchanged.

- **A pane bridge says when it falls back to one-shot waits.** A bridge
  whose `synapse` refuses `wait --exit-with-parent` keeps the old one-shot
  wait, which starts a new process every probe interval. It now writes one
  line to its log when it switches, naming the identity, the executable and
  the refusal, so an unexpected switch can be traced.

- **`synapse adapters mutation-status` names an over-limit Git answer.** When
  Git answers with more than the 64 KiB the inspection reads, for example
  through a very long `core.hooksPath`, the staged gate reports
  `hook_state=inspection-limit` instead of `not-a-repository`, and the text
  output says the repository was not inspected. The gate stays
  `not-configured`; the schema stays `synapse.mutation-governance.v1` with one
  added `hook_state` value.

- **A test that leaves a file, socket or process unclosed now fails.** The
  pytest settings turn `ResourceWarning` and
  `pytest.PytestUnraisableExceptionWarning` into errors, locally and in every
  CI job. The product leaks those settings found are fixed in the entries
  under Fixed; the test leaks are fixed in the tests themselves.

- **The MCP face runs on MCP Python SDK 2.3.0.** The `mcp` extra now pins
  `mcp==2.3.0` (it was `1.30.0`), and with it the dev lock moves anyio to
  4.16.0, which SDK 1.30.0 could not run the HTTP command with. SDK 2 renamed
  `FastMCP` to `MCPServer`: `build_mcp_server` returns an `MCPServer`, its
  `fastmcp_loader` keyword is now `server_loader`, and the internal
  `_require_fastmcp` is `_require_mcp_server`. `synapse doctor --mcp-policy`
  checks for `mcp.server.mcpserver`, so an SDK 1 install reports the extra as
  missing instead of passing. The stdio and HTTP servers report this
  package's version as the MCP server version; SDK 2 would report none.
  - The HTTPS profile keeps its published contract: the four `initialize`
    revisions `2024-11-05` to `2025-11-25`. SDK 2 also serves its stateless
    `2026-07-28` revision, with no handshake and no session, to any request
    whose `MCP-Protocol-Version` header is not a handshake revision. The
    router refuses those requests before dispatch, with HTTP 400 and
    `-32600`, as SDK 1.30.0 refused an unsupported version. The stdio face,
    a local process with no authentication boundary, serves both eras: a
    host that opens with `server/discover` gets `2026-07-28` and the same
    tools.
  - An unknown JSON-RPC method is now answered `-32601`, as JSON-RPC 2.0
    names it; SDK 1.30.0 answered `-32602`.
  - SDK 2 logs any other exception from a tool or resource as unexpected,
    with a traceback. A refused HTTP tool call or resource read therefore
    raises the SDK's own tool or resource error, with the same fixed text,
    which the SDK logs in one line.
  - The outbound MCP client checks the result flag under its SDK 2 name
    (`is_error`) and refuses a result without a boolean flag instead of
    reading it as success; the audited SDK contract is now `mcp==2.3.0`.

### Fixed

- **A hub start cancelled at the wrong moment no longer leaves its listening
  socket open.** `asyncio` yields once after it binds and starts accepting; a
  cancellation delivered there escaped before the server reached the hub, so
  the bound socket stayed open until garbage collection. The hub now starts
  accepting inside its own server context, which closes the socket on every
  exit.

- **`synapse setup` verification closes the event store it reads.** The
  verifier opened the hub journal read-only for each canary check and never
  closed it, and it also left it open when the integrity check itself failed.

- **A pane bridge with a queued wake no longer starts a wait every interval.**
  While a modal, busy turn or startup screen kept a wake from being injected,
  the bridge fell back to a new `synapse wait` process every probe interval
  (five seconds by default), so a long-queued pane cost a Python start and a
  hub reconnect each time. The queued wake is now retried inside the one long,
  bridge-bound wait, which stops as soon as the wake is delivered, the send
  fails or the pane is lost. Measured on a live fleet before the fix: one such
  bridge started 18 waits in 90 seconds.

- **The hub logs every release it refuses, with its operation.** A release
  that a sender reports as unknown could not be traced on the hub: refusals
  at the authentication, signature, access-control, fencing and idempotency
  checks and in the release handler left no log line naming the operation
  (only access control logged at all). Each now writes one
  warning naming the sender, task, operation key and reason, escaped so that
  frame text cannot add lines. See `docs/cli.md` (lock and release recovery).

- **A strict-fencing refusal of a keyed release names its operation.** On a
  hub started with `--require-fencing-epoch`, a keyed release without an epoch
  was refused without its operation id and request digest. `synapse lock`
  matches a refusal by operation id, so it waited out its reply timeout and
  reported the release as unknown instead of refused. The refusal now carries
  the same binding as every other release verdict. Other refused mutations are
  unchanged.

- **`synapse mcp --transport streamable-http --token-file FILE` starts.** The
  command read the hub token file before handing over to the private HTTPS
  profile, which then saw a raw token and refused to start, as it refuses
  `--token`. A separately secured hub could therefore not be reached over
  HTTPS at all. The profile now reads its own token file. `--token` is still
  refused there, and an exported `SYNAPSE_TOKEN` is refused with a message
  that names it instead of the generic profile error.

- **`synapse service status` reports a crash loop it catches running.** A
  unit without a start limit was flagged only when the query caught it
  waiting to restart. One that runs for a while before each failure is
  usually caught running, and was reported as needing nothing, even after
  hundreds of thousands of restarts. Such a unit now gets the attention line
  "restarted without a start limit (N restarts); regenerate the unit" and
  counts against the exit status. A running unit that never restarted, or
  one that has a start limit, is unchanged.

- **A refused HTTP call no longer keeps its socket open.** When a provider,
  the OpenAI-compatible chat backend or the Remanentia memory service answered
  with an HTTP error, the raised error kept the refused response, and with it
  the socket, as its context; a webhook redirect refused by policy left the
  redirect response open the same way. A caller that kept the error kept the
  socket until garbage collection. Each client now closes the refused
  response before raising; the error text and status are unchanged.

- **Semantic Git reads no longer leave their pipes open.** Each bounded
  Git read used by the semantic diff, conflict and claim tools left the
  child's stdout and stderr open after reading them, on success and on a
  failed revision. Each reader now closes its pipe when it stops; the
  bounded failure when a child keeps the output open is unchanged.

- **The Codex queue wake adapter no longer leaves a zombie behind.** When a
  wake ran out of time and a process the command started had escaped its
  process group while holding the output pipes, the adapter killed the
  command and closed the pipes but never waited for the command, so it
  stayed a zombie until the caller exited. The killed command is now
  reaped within the same bounded wait.

- **`synapse team` no longer stalls a hub or worker that logs a lot.** The
  launcher started its children with their output on a pipe it never read.
  Once a child had written about one pipe buffer of output (64 KiB on
  Linux), its next write blocked, so a busy hub or worker stopped
  responding. The children now write to the launcher's own terminal.

- **A refused native OpenCode startup no longer leaves its client running.**
  When a new client failed its editor qualification, the unpublished
  startup session was retired with tmux `kill-session`, which only hangs up
  on the pane. The client ignores the hang-up, so it kept running under init
  with nobody to stop it; such clients were found running for days. The
  pane's process group now gets SIGTERM after the session ends, and SIGKILL
  if it is still there two seconds later.

- **One forward's unexpected fault no longer stops retries for every peer.**
  The chat-forward retry sweep tries each peer's due forwards in turn, and
  any exception ended the retry loop. An unexpected exception from one
  attempt is now logged with its traceback and counted as a failed attempt
  with a fixed reason, and the sweep goes on. A storage error from the
  forward ledger still stops it.

- **A peer that refuses the WebSocket handshake is an ordinary transport
  failure.** A proxy in front of a peer hub that is down answers the upgrade
  with an HTTP error such as `502`. Message, claim, dead-letter, operator
  relay, spend and federation-offer forwarding, and the federation doctor
  probe, let that error escape. A forwarded chat or roster request ended the
  requester's connection, and a pending chat forward stopped the retry loop
  for every peer. Each transport now reports it as its own transport error:
  the chat stays pending and is retried, a roster request is refused with
  `peer_unreachable`, and the requester stays connected.

- **A peer URI the WebSocket client cannot open is refused at startup.**
  `--message-peer`, `--claim-peer` and `--multihub-watch` accepted a URI that
  failed only when it was first used. A fragment or a missing host made a
  forwarded roster request end the requester's connection with an internal
  error; the chat and claim transports do not catch that error either. A
  port out of range stopped the watch feed.
  `synapse hub` now exits 2 at startup with the reason, without echoing the
  URI. Claim and watch peers also need a `ws://` or `wss://` scheme now, and
  a URI holding a backslash, an unprintable character or both kinds of quote
  mark is refused too.

- **The hub log says why a cross-hub forward failed.** When a peer could not
  be reached, closed the connection or answered with an error frame, the
  origin hub logged only the exception class. The warning on the
  `synapse.message_forward` logger now carries the cause, which also covers
  peer refusals and synchronous roster and delivery forwards that were not
  logged before. The cause is written as a quoted literal, so a peer cannot
  add lines to the log, and cut to 400 characters. The peer URI is shown
  without its userinfo or query, and the connect token is masked. Senders,
  receipts and the forward ledger keep their fixed text.

- **A query command reports a connection the hub closed after its welcome.**
  When the hub closed a `synapse who`, `state` or `doctor` connection while
  the request was being written, for example on a refused identity, the
  command ended with a WebSocket traceback. It now waits briefly for the
  close reason and reports it like any other refused connection. Nothing is
  retried.

- **A connection that is going away no longer breaks delivery work.** A
  delivery notification that cannot be written to its audience, during the
  deadline sweep or a request, is logged and stays pending in the journal.
  Before, the error escaped; in the sweep it stopped the hub. With
  `--require-signed-frames`, a key whose lookup fails during the re-check
  now closes that connection instead of skipping the others. A storage
  failure under a background sweep still stops the hub on purpose; see
  "When the hub stops on its own" in `docs/deployment.md`.

- **`synapse inbox` waits for a closing connection of the same identity.** A
  read that started while the previous read under the same name was still
  closing failed with "cannot read durable hub inbox". It now retries that
  exact name refusal within its timeout. A connection that stays is never
  displaced: the read still fails once the timeout passes.

- **The commit-message hook refuses every vendor-named `Seat:` trailer.** It
  refused only two vendor prefixes, so a trailer naming another assistant
  vendor passed. A seat suffix may no longer be a listed vendor name or start
  with one followed by `-`; the list now matches the Fleet hook. The three
  published commits that carry such a trailer are listed as history
  exemptions, because main is never rewritten.

## [0.99.45] - 2026-11-04

### Added

- **Repository tooling records and analyses source-bound native runtime
  observations.** It lives under `tools/` and in CI, not in the installed
  package. Its tests refuse unsupported hosts through public entry points on
  macOS and Windows, keep probe coverage separate from the package gate, and
  skip a native positive case only where the packaged CPython 3.12 it
  requires is absent, with that reason named.

### Changed

- **The CI coverage floor rises from 98% to 99.21%.** The complete Python 3.12
  line-and-branch report on `main` reached 99.22% (99.2156% exact) on
  2026-11-03, and the gate now holds that level instead of the older 98%.
  Repeated runs of one source differ by a few timing-dependent lines, so the
  floor is the reached value rounded down to the report precision.

- **The commit-message hook also checks the message body.** It refuses
  attribution trailers that tools inject by default and internal coordination
  identifiers (agent seat ids, review record names, hub event citations,
  planning codes). Product names in prose stay allowed. The history audit
  applies the rule only to commits that carry it, so published history stays
  valid.

### Fixed

- **`synapse send` delivers to every repeated `--target`.** The option kept only
  the last value, so `--target A --target B` silently reached B alone while the
  command still reported success. Each repeated value now joins one
  comma-separated target, the same form the hub already accepts. `all` beside
  any other recipient, in one comma list (`A,all`) or across flags, is refused
  with exit 2, because the hub would read that list as a seat called `all`
  rather than as a broadcast. With
  `--require-recipient` the command names every seat that received the message.

## [0.99.44] - 2026-11-03

### Added

- **Verdicts turn stale when an input they read is corrected.** A review that
  accepted an abstract stays bound to the abstract, but until now nothing noticed
  when the raw record it was based on was corrected later.
  - `synapse verdict evidence|record|correct` record three append-only progress
    notes: an object's declaration (with optional manifest members), a verdict
    with every input hash it read, and a correction that supersedes one object
    with another. Each command waits for the hub and exits 1 with its reason
    when a record is refused.
  - An object is identified by its namespace and SHA-256. A seat may declare
    objects and record verdicts in its own project namespace, or where
    `synapse hub --verdict-authority NAMESPACE=SEAT` names it; only an
    object's declarers in that namespace and allow-listed seats may correct it.
    Declaring the same hash elsewhere gives no authority over it. Refused
    records are journalled as `verdict_record_refused` without their body.
  - A verdict is stale while any input, any member of a declared manifest among
    them, or any input of a verdict on them, has a correction it does not
    acknowledge. The state depends only on the recorded set, not on arrival
    order, so restarts, replays and peers agree. Accepted verdicts without
    inputs and dependency chains deeper than 32 levels fail closed.
  - A correction that stales verdicts is journalled as one `verdict_stale` row
    per verdict, and the author and reviewer get a directed notice.
  - Approving a SHA-256 subject (`synapse approval decide --approve`) is refused
    unless every reviewer's latest verdict on that object of the approver's
    namespace is accepted and fresh.
    Approvals granted earlier are reported, not revoked. `synapse hub
    --verdict-gate off` switches the gate off and journals each such approval as
    `verdict_gate_bypass`.
  - `synapse verdict status DB` reports verdict states, gate decisions, stale
    notices, refused records, bypasses and approvals granted before their
    subject turned stale. The three audit rows are also universal receipts.
  See [Verdicts and corrections](docs/verdicts.md).

### Changed

- **Pane bridges no longer restart `synapse wait` every probe interval.** Each
  `synapse agent-tmux` bridge used to start a new Python `synapse wait` and a
  new hub connection every `--pane-probe-interval` (5 s); with 25 bridges that
  was about 4-5 process starts per second on one workstation. A bridge now keeps
  one wait connected for up to five minutes and re-proves the session, binding
  and agent pane every interval while it waits; a lost pane stops the wait at
  once, so the documented presence bound is unchanged. A delivered wake gets one
  more fresh check before any key is sent, and the message stays in the hub if
  that check refuses. The wait is bound to its bridge (`PR_SET_PDEATHSIG` on
  Linux plus a parent check everywhere) through a hidden
  `wait --exit-with-parent` option, and an older `--synapse-bin` that lacks it
  keeps the former cycle.
- The hash-locked TPM 2.0 CI capability now builds tpm2-pytss 3.0.0 instead of
  2.3.0. On Ubuntu 26.04, GCC 15 compiles C23 by default, so its `stddef.h`
  declares `nullptr_t`, which the binding's header parser cannot read; 2.3.0
  ran the preprocessor without a C standard and failed to build. 3.0.0 passes
  `-std=c99`. The lock no longer needs asn1crypto or PyYAML. The `[tpm2]` extra
  still accepts tpm2-pytss 2.3 or later.
- CI on Ubuntu 26.04 gives a test-only, root-owned copy of Bubblewrap the
  user-namespace rule that Ubuntu 24.04 runners already give `/usr/bin/bwrap`.
  Ubuntu 26.04's own `bwrap-userns-restrict` profile removes every capability
  from children of `/usr/bin/bwrap`, so three protected-write fixtures that
  mount inside their own disposable namespace could not run there. They now use
  the copy named in `SYNAPSE_TEST_CAPABLE_BWRAP` (default `/usr/bin/bwrap`), which
  must be root-owned and changeable only by root; every other sandbox keeps
  Ubuntu's capability-free children, and a CI probe checks both by an actual
  mount. This is a CI test capability only; product code does not read it.
- The CI test matrix now runs on Ubuntu 26.04 for every push. The whole matrix
  passed there first (run 41528157721: the TPM build, the uutils multicall
  coreutils and the Bubblewrap capability fixes above). A manual run can still
  select Ubuntu 24.04 to compare a regression against the old image.

## [0.99.43] - 2026-11-02

### Security

- The optional `dev`, `otel` and `all` extras now require
  `opentelemetry-sdk` and `opentelemetry-exporter-otlp-proto-http` at
  1.45.1 or newer. SDK 1.43.0 depends on `opentelemetry-api` 1.43.0,
  which is inside GHSA-xcq7-p3pf-p88h (affected through 1.45.0, fixed in
  1.45.1). The hashed development lock already installs 1.45.2 and is
  unchanged. A downstream install of the extra now resolves the patched
  API.

### Added

- Compose live Linux kernel checks, signed current authority status and the
  durable protected-execution driver through one trusted writer API. Root and
  evidence scope mismatches refuse before consumption or filesystem effects.
  The caller still owns the independently qualified launch and descriptor
  custody; the API installs no writer or service.
- Native Linux cgroup control ancestry, retained process-subtree observations,
  bounded subtree termination, mount-table verification and private root-stage
  mount restrictions. These APIs expose explicit observations and preconditions;
  they do not install a supervisor or grant recovery authority.

### Changed

- `GovernanceMetrics` fields are named for what they measure:
  `unclaimed_edit_rate`, `ungated_self_push_rate`, `unattested_main_move_rate`
  and `max_time_to_detect_seconds`. The numbered field names are removed with
  no alias; callers that read them must use the new names.
- The vendor-discovery review queue names its suggested lane by
  responsibility: `provider-adapter`, `host-integration` or
  `mcp-inspection+host-integration`.
- Help text, docstrings, documentation and earlier changelog entries describe
  behaviour directly instead of citing internal planning and review
  identifiers. Two documentation anchors changed with their headings:
  `secure-mode.md#auto-flood-enable-without-secure` and the durable nonces
  section of `per-message-authentication.md`.

### Fixed

- A hub advertised under a bracketed IPv6 address without a port, such as
  `[2001:db8::1]`, now also trusts the `Host` form with the bind port. Before,
  the colons inside the brackets were read as a port, so only the bare form was
  trusted and clients sending `[2001:db8::1]:<port>` were refused.
- A payload key file that its owner cannot read is now reported as unreadable,
  not as "not a regular file". A platform without owner-only file validation
  is named as such instead of asking for `chmod 600`, and any other key file
  that cannot be opened keeps the operating system's reason in the message.
- A claim's file identity now includes the inode generation where the filesystem
  reports one (Linux). Before, an editor's atomic replace could free a claimed
  file's inode for an unrelated file, and the hub then refused claims on that
  unrelated file as if it were the claimed one. Hard links still conflict.
  Claims made before this release keep the old identity until renewed.
- Claims from a client older than the inode-generation change again match a
  newer client's view of the same worktree. Commit 722efadb added the
  generation to the worktree-root key and compared it exactly, so a claim made
  by an installed older client no longer covered or conflicted with the same
  paths as seen by a newer hook. A key without a generation now matches on its
  device and inode.
- `synapse ingest` and `synapse compact` given an event-store path that SQLite
  cannot open (for example a directory) now exit 2 with one
  `cannot open event store` line instead of an uncaught `sqlite3` traceback.
- `synapse merkle root`, `merkle prove`, `merkle checkpoint --verify` and
  `synapse entitlements suggest-compute` given an event store that SQLite cannot
  open (a directory, or a file the caller cannot read) now exit 2 with one line
  instead of an uncaught `sqlite3` traceback.
- `synapse doctor` (the A2A bind posture check) now warns when
  `--endpoint-url` is not an `http://` or `https://` URL. A bare
  `host:port`, which parses with the host as its scheme, was previously
  reported as clear.
- A hub that loses the optional `cryptography` package after recording
  trust-on-first-use pins now refuses every pinned name with close code
  4013 (`identity pin unverifiable`) and an error naming the missing
  package. Previously it admitted a pinned name unverified, so any client
  could take it. Unpinned names keep the unsigned compatibility path with
  its one-time warning.
- The `synapse_operation_outbox_pending` metric no longer drops below the
  durable outbox when a duplicate keyed request is replayed after its
  intent was settled. Re-binding the same local receipt is still an
  idempotent no-op in the store, but it no longer decrements the
  counter a second time.
- OpenCode participants now refuse an endpoint whose port is out of
  range or not a number (for example `http://127.0.0.1:65536`) when they
  are configured. Previously such an endpoint was accepted and only
  failed on the first request, as an unavailable health result.
- `synapse worker-session` no longer loses a provider's change to its
  outcome report when the provider writes through a descriptor it opened
  just before one of the launcher's own updates. On POSIX the launcher
  keeps the replaced report inode open, puts such a write back at the
  report path, and refuses its next update with `worker outcome record
  changed; inquire before continuing`, as for any other change.
  Previously the write landed in the detached file, and the launch could
  finish with exit 0.

## [0.99.42] - 2026-11-01

### Changed

- Require Python 3.11 or newer for Core and the managed GitHub App package.
  Python 3.10 reached end of life on 1 October 2026. Upgrade the interpreter
  and recreate the package environment before upgrading Synapse; existing
  installations are not upgraded automatically. CI and contributor environments
  now start at 3.11, and the obsolete typing and TOML backports are
  no longer direct dependencies.
  Python 3.10 used distinct asyncio and builtin timeout exceptions, which
  could bypass timeout handling in earlier builds. The earlier CI hang still
  has no proven cause; retiring 3.10 does not claim to repair it.

### Added

- Assemble operator enrolment and the existing protected-write verbs around
  one durable authority and current enrolment registry. Paired local Unix
  listeners validate root-bound socket custody and separate dedicated role
  UIDs before accepting requests, then drain owned commands during shutdown.
  These library components do not install accounts, services or a writer.
- Collect bounded immutable read snapshots between actor-ordered checks.
  Outstanding write custody, incomplete reservation history, a changed
  authority or an intervening protected mutation refuses the snapshot.
  The caller's collector still owns authorisation and complete domain checks.

### Fixed

- Protected authority Unix endpoints refuse unavailable Linux peer credentials
  before accepting requests or reading operator commands. Unsupported platforms
  receive an explicit error; native peer authentication remains Linux-only.
  Fresh native Linux checks verify immediate and deferred listener startup,
  factory failure and cancelled startup under dedicated unprivileged roles.
  They confirm endpoint custody and descriptor cleanup without writing
  authority history. The previous native qualification exception is closed.
- Pass enrolled Unix authority socket paths to the WebSocket client as text.
  This preserves path and kernel-peer checks and avoids the PosixPath
  TypeError observed with Python 3.10 before its retirement.
- Directed messages reach a reconnecting agent in journal order. While the
  hub replayed an agent's mailbox backlog, a concurrent live message to the
  same connection could be written between backlog frames (for example
  1, 4, 2, 3). The client's cursor and acknowledgement advance to the
  highest sequence seen, so a disconnect in the middle of such a replay
  could skip the rest of the backlog. Live frames for that connection now
  wait until the replay finishes. A replay that is cancelled releases the
  wait, a live frame whose sender has gone is not written, and only a
  write that makes no progress within the drain deadline closes the
  connection with 1013; frames still waiting then fail instead of being
  written out of order. Releases up to 0.99.41 are affected.
- `tools/verify_mcp_registry_release.py` now follows the registry's result
  cursor. The official registry returns 30 records per search page, so the
  31st published version (0.99.41) sat on page two and the post-publish
  check reported "no exact-version server record" although the record was
  active and latest. The search reads at most 100 pages; a repeated or
  malformed cursor, or the page bound, is reported as unavailable evidence
  (exit 2), not as an absent record. A page without a server list is also
  unavailable evidence, and the reported `registry_url` names the page that
  holds the record, or the last page read when none does.

## [0.99.41] - 2026-10-31

### Added

- `synapse demo --recovery` runs one reproducible story on a real local hub:
  a refused overlapping claim, a refused hand-off to a non-owner, an agent
  that crashes mid-change, a lease that holds while it is live, a reclaim
  under a new epoch, a refused release by the restarted old owner, result
  verification that catches the half-written file, and a finished change
  verified by its own test before release. It takes about 40 seconds
  because the hub's minimum lease is 30 seconds, and writes
  `recovery-demo.json`. The README now opens with it.
- `synapse causality otel --correlate` places recorded model usage and
  claim denials into the task traces. A usage note becomes a
  `model usage <model>` span with `gen_ai.request.model` and the integer
  `gen_ai.usage.input_tokens` and `gen_ai.usage.output_tokens`; a claim
  denial becomes a `claim denied <task>` span with
  `synapse.policy.decision` and `synapse.policy.reason`. The resource names
  schema `https://opentelemetry.io/schemas/1.44.0`. Content is never read or
  emitted. Records that match no task, and records of tasks `--filter`
  excluded, are counted separately. Without the flag the output is
  unchanged.

### Changed

- Causality graphs file each released claim by the worktree it can contend
  in, so a new claim is compared only with releases from that worktree instead
  of every earlier release. The derived edges are unchanged. A graph over
  54,363 recorded coordination events builds in about 42 s instead of not
  finishing within 600 s. `benchmarks/causality_graph_benchmark.py` measures
  the effect against an exhaustive scan and fails if their edges differ.

### Fixed

- A waiter (`synapse wait`, `synapse arm`) surfaces a whole delivery burst in
  one wake. It waits until 50 ms pass without a new message (at most half a
  second) before printing, so a burst that straddled a poll tick is no longer
  split. A split burst could move the mailbox cursor past a lower message of
  the same burst. The cursor still relies on the hub's in-order delivery per
  connection, which `docs/cli.md` now states.

### Security

- Move the development tooling off minimatch 10.2.6 (GHSA-g3hv-75wg-m249,
  denial of service through glob-part amplification, fixed in 11.0.1). The
  VS Code client overrides minimatch to 11.0.3 under `@vscode/vsce`. The Pi
  host's vendor shrinkwrap still installs 10.2.6, so the outer lock records
  11.0.3 and its new `@isaacs/nonrecursive-glob-match` 1.0.3 dependency, and
  `tools/sync_pi_dependency_pins.py` installs the reviewed 11.0.3 bytes after
  `npm ci`, as it already does for brace-expansion and Undici. The `pi`
  executable runs Pi's own bundle, which embeds copies of minimatch and
  brace-expansion that no pin can replace; `docs/pi.md` now says so. Neither
  package ships in the Python wheel.

## [0.99.40] - 2026-10-30

### Added

- Name the artefact that is running. `synapse --version` and
  `synapse doctor` print the source commit, the wheel digest and the declared
  profile. The digest is only the one `direct_url.json` recorded; otherwise
  the line reads `installed from a wheel (digest not recorded)` or
  `not a wheel`. The profile line reads `declared profile: <name>
  (environment)` or `(package default)`, and `doctor --json` records
  `declared_profile` and `profile_source`; that value is not qualification
  evidence. A source checkout newer than the latest dated release, or with
  notes under `[Unreleased]`, prints `development branch, not yet released`;
  an installed wheel has no changelog beside it and prints no such mark. The
  public A2A Agent Card carries only the version and development marks, not
  the commit, the digest or the profile.
- Measure verified completion separately from reported completion.
  `benchmarks/verified_completion_benchmark.py` runs real
  `synapse worker-session` tasks whose worker writes the requested file,
  writes other bytes, writes nothing, or crashes after writing. It counts
  the state the outcome file reports against what `synapse verify-result
  file` finds. It does not measure network faults, restarts, duplicate
  delivery or withdrawn authority.
- Make the pre-commit hooks mandatory. The `commit-msg` hook runs only after
  every `pre-commit` hook has passed. It now stamps
  `Hooks-Verified: pre-commit sha256:<digest of the staged hook configuration>`
  above the `Seat:` trailer. The pre-push hook and the `commit-trailers` CI
  workflow refuse new commits without a stamp that matches their own
  configuration, which catches `--no-verify`, `git commit-tree` and worktrees
  without installed hooks. Commits made before this rule are unaffected.
- Find API contract conflicts between branches that share no file.
  `contracts.json` declares each contract's spec file and its dependents, and
  each dependent records the spec digest it was built from.
  `synapse contracts check --base main --branch A --branch B` reports a
  dependent changed on one branch against another contract version than the
  other branch's new spec (`stale_dependent`), and a spec change whose
  dependents were not regenerated (`record_mismatch`). The decision rests on
  exact SHA-256 versions; a whitespace-only spec change is flagged on
  purpose. A declared spec missing at the base, a missing or damaged git
  object, and a declared path that is not a regular file are refused, never
  read as unchanged. The check is advisory and claims or blocks nothing. The
  benchmark measures fifteen scenarios against real merges, including an
  interface change, a client and a deployment on separate branches.
- Hand over work state that the receiver can check, never authority.
  `synapse work-state build` pins input files by SHA-256 and repositories by
  commit, and records completed steps, unknown-outcome operations, remaining
  conditions and claims labelled `agent_claim`, `tool_result` or
  `verified_artefact`, each subject named by its absolute path.
  `synapse work-state verify` re-checks those subjects now and says which
  claims rest on an unchanged subject; the claim text itself is never
  checked. A packet that carries a lease, epoch, token or grant is refused.
- Bring uncertain wakes to an operational end. `synapse waker uncertain` lists
  each uncertain wake that no operator has resolved, with its age, whether
  repeating the transport would make a second effect, the operator's options
  and its marks as evidence. It flags later wakes of the same seat as possible
  second effects. Once a wake is older than `--question-after`, it becomes an
  explicit operator question, and the command exits 3. `synapse waker resolve`
  records the answer (`read` or `abandoned`) once; the wake is not run
  again while its marks are kept.
  Pruning no longer removes an unresolved uncertain wake. A relay that meets
  an old unresolved uncertain wake returns its question in `operator_question`
  and does not wake again. A resolution counts only for the exact seat and
  wake it names.

- Run the first catalogue operations end to end. `synapse ops run` takes one
  command-line row along one checked path: exact target and executable
  fingerprint, the qualification gate of the named profile, the operator's
  grants read again just before the run, the program fingerprinted again, a
  synced start record, the component without a shell and with a deadline,
  then an outcome record and an optional result verification. A run
  interrupted after its start, or cut off by its deadline, is `unknown`;
  `synapse ops inquire` reports and verifies it but never runs it again, and
  the same operation id is refused. The path to the start record is synced
  before the component runs, even where another runner created it; the
  output is read into a bounded buffer without a helper thread and the pipe
  is closed before the run returns; a failure after the start is reported as
  unknown, never as a refusal. The report names its authority, the operator's local grants
  file. The vocabulary gains the action `write` (revision 2).
- Verify deployments and database migrations by their result.
  `synapse verify-result deployment` checks that a JSON health report names
  the requested revision and says `health: ok`. It reads the report, not the
  running service, so it is independent evidence only when the deployed
  service wrote the report; the record keeps the report SHA-256 and mtime.
  `synapse verify-result migration` opens a SQLite database read-only,
  requires the migration identity in its migrations table and compares a
  defined schema digest; `--print-schema-sha256` prints that digest from a
  reference database. A worker that exits 0 with the wrong revision or schema
  stays `not_verified`. Neither command deploys, migrates or repairs.
- Generate a guarantee register (`docs/guarantee-register.md`,
  `docs/_generated/guarantee_register.json`) from
  `tools/guarantee_register.toml`. For each capability it shows the last stage
  reached (described, implemented, wired, qualified, released). It checks each
  stage against the tree: documentation and source files exist, a CLI
  subcommand, console script or importing module statically reaches an
  implementing module, and a maintainer-attested public receipt backs each
  qualification and release. A receipt for one platform cannot qualify
  another, and a source-commit receipt cannot qualify a released wheel. No
  receipt is committed yet, so no capability is shown as qualified or
  released. Pre-commit and pre-push hooks refuse a stale register.
- Make qualification evidence trustworthy for production. A
  `synapse-qualification-bundle.v1` names a catalogue row's binding digest,
  its level, tests, configuration, artefacts, environment, qualifier and
  validity period. It is signed with a domain-separated Ed25519 signature
  (`synapse ops sign-qualification`). `synapse ops gate` lets a row run in
  production only with a bundle from a trusted key that matches the row now
  and covers the environment components the profile names. `run_once` is
  enough only for a read-only row. A personal profile keeps the operator's own
  qualification, labelled as such.
- Known-state protected recovery snapshots, immutable parent-bound evidence,
  fresh-claim candidate checks and authenticated actor-ordered recovery refusal.
  Real native profiles detect partial effects, stale frontiers and descriptor
  custody outside an emptied writer group. These embedding APIs require a
  separate physical-custody verifier and do not install a recovery service.
- Verify the requested result, not only the exchange. `synapse verify-result
  file` checks a file's exact SHA-256 and then the change's tests;
  `synapse verify-result git` checks that a commit is on a remote branch. Each
  prints a `synapse.result-verification.v1` record that keeps the boundary
  state, the observed effect and the verified result apart, so a worker that
  exits 0 next to a wrong or absent effect is not reported as verified.
  Verifiers only read; they never retry or repair.
- Check mechanically that the trusted core (`synapse_channel.core`) imports no
  edge module: integrations, adapters, protocol bridges, the dashboard and the
  CLI build on the core, never the reverse. The check runs as a pre-commit and
  pre-push hook. `docs/invariant-conformance.md` now lists the modules that
  identity, authority, claims, the operation life cycle, the durable record and
  outcome truth depend on, names the guarantees that still rest on modules
  outside the core, and states what each hub profile assumes about agents.
- Publish which A2A and MCP protocol versions and features the tests exercise,
  naming each test, in `docs/protocol-conformance-tests.md`; a test refuses a
  page that names a missing test. New real-surface tests show that neither an
  A2A client bearer nor an HTTP MCP bearer reaches any frame the hub receives,
  pin A2A authentication and version refusals on the stream, subscribe,
  push-configuration and JSON-RPC routes, show that cancelling twice sends
  nothing to the hub, and pin MCP version negotiation and JSON-RPC error codes,
  including two known deviations of MCP SDK 1.30.0.
- Durable protected execution frontiers and immutable observation verification:
  interrupted or undeclared step histories refuse completion and never grant a
  retry. Checksummed credential-bound counters persist across restarts and refuse
  torn records without resetting their floor; the optional Linux x86-64 descriptor
  filter denies ancillary-message, io_uring and `pidfd_getfd` routes in
  disposable writers. These library mechanisms do not install isolation or a
  supervisor.

### Security

- Keep the canned A2A TCK residual answers out of the production path. A bridge
  now forwards every `message:send` and `message:stream` into SYNAPSE as a
  working Task; `tck-*` message ids and `a2aScenario` / `synapseScenario` /
  `scenario` metadata or configuration no longer produce a completed Task or a
  direct Message without work. The answers exist only behind the start-time
  `synapse a2a-serve --conformance-backend` profile, which prints a warning.

### Changed

- Hand A2A sends to the hub outside the bridge-wide task-creation lock. The
  bridge reserves the task id and durably records the working state in a short
  critical section, then forwards the message; a second send that reuses a
  reserved id is still refused at once. Hand-offs to the same target stay in
  send order, because fallback reply correlation pairs a sender's replies with
  its pending tasks in that order. With one hand-off held for 0.5 s, accepting
  a task for another target took a median 501.43 ms before and 0.54 ms after
  (n = 20 each, one loaded workstation, not an isolated benchmark).

- Schedule complete Linux pytest discovery in four shards per interpreter,
  preserving whole-module fixtures and using one shared immutable duration
  snapshot. Missing history retains deterministic full discovery; invalid history
  and mixed worker snapshots fail. Publish fresh observed timings only after
  the unchanged complete coverage gate succeeds. Hosted speedup requires a
  successful measured run.
- Partition the full macOS suite into four timed module shards, preserving the
  existing macOS check name through complete platform-bound aggregation. Every
  shard must succeed and agree on source, run, collection and timing input before
  fresh history is published. The Windows focused security-floor pack is retained.

## [0.99.39] - 2026-10-29

- Supervise long-running `synapse lock` commands with fenced renewal of the
  original live lease. Stop owned commands on lost ownership or uncertain
  renewal; preserve successor claims and refuse old or restarted hubs before
  unsafe mutation. Git profiles wait boundedly for same-owner socket retirement.
  POSIX process-group and Windows direct-child termination boundaries remain
  explicit; external effects still require resource-side fencing.

### Changed

- Apply roster backgrounds immediately during theme changes so muted claim
  labels retain readable contrast throughout the switch.

- Keep the version-one UUID refusal case's collected test ID stable across
  independent CI workers while retaining its generated input and the complete
  inventory gate.

- Read Claude's stable release metadata from the official Anthropic repository
  through the existing bounded release parser, and record the current vendor
  and bounded discovery-source review. Host qualification and human candidate
  admission remain separate requirements.

- Provision the supported Python 3.12 pre-commit tool for the Python 3.10
  mutation-status CLI journey, retaining the real Git hook installation and
  product subprocesses on the interpreter under test.

- Keep the Python 3.10 documentation renderer compatible with its supported
  mkdocstrings release by constraining PyMdown Extensions below 12.2 only on
  that interpreter. Newer Python profiles retain the current highlighter API.

- Keep configured ownership and generated-dependency builders local to one
  command invocation, preserving later default API and semantic companion maps.

- Run the complete Linux test matrix in two indexed shards per interpreter.
  Verify all shard inventories and mandatory native follow-ups before applying
  the existing coverage threshold to their complete union. Missing or foreign
  artifacts fail the required CI gate.

- Refresh immutable GitHub Actions pins for Python setup, CodeQL, container
  registry login and Python package publication. Retain existing workflow
  permissions, admission checks and required gates.

- Resolve editor claim scopes through bounded native Git discovery, refusing
  unverifiable roots and foreign worktrees. Preserve ordinary non-Git workspace
  scopes and repository names with meaningful trailing spaces.

- Verify both reviewed brace-expansion and Undici package bytes after Pi's
  upstream shrinkwrap installation. Preserve the admitted Pi host and unrelated
  dependencies, enforce bounded authenticated archives, and refuse launch after
  an unsuccessful verification. Refresh the JavaScript dependency locks.

- Refresh the hash-locked Python dependency graphs, including certificate
  roots, build backends, telemetry and audit tooling. Audit and pre-commit
  dependencies use their supported Python 3.11+ marker, while product tests
  retain Python 3.10 support. The development drift checker evaluates PEP 508
  markers for the active interpreter, platform and selected extra.

- Linux CI exercises adapter publication under a real child-only metadata
  refusal policy, including descriptor cleanup and preservation of existing
  configuration. The explicit profile requires the native libseccomp runtime.

- POSIX adapter-file ownership tests require a real foreign-UID leaf in a
  test-user-owned directory. CI prepares the native fixture; focused local runs
  select an existing fixture through `SYNAPSE_TEST_FOREIGN_OWNER_FILE`.

- Pending terminal wakes report the identity-binding refusal code `4` for a
  foreign live tmux session, before checking whether its agent is active.
  The queued hint is retained and the foreign pane receives no input.

- Staged claim checks use a hub-compatible query namespace and a distinct
  read-only state request ID, preserving exact ownership checks on deployed hubs.

- Extract provider pane classification from the terminal transport into
  `agent_pane_state`, preserving existing marker precedence, submission
  decisions, facade behaviour and staged-hint observations.

### Added

- Capture digest-pinned root-owned installation artifacts with exact declared
  path-set and aggregate byte checks. Retain captured bytes in Linux memory
  files sealed against writes, resizing and changes to the seal set, with
  explicit descriptor handover and closure on context exit.

- Capture verified protected-file bytes through retained descriptors while
  preserving caller offsets and rechecking content and attachments. Optional
  Linux `openat2` verification rejects mount crossings and symlinks beneath
  the enrolled root, with no weaker fallback when explicitly required.

- Durable protected-session enrollment metadata in the existing hub journal.
  Internal authority APIs issue and revoke sessions through the hub mutation
  actor, reconstruct metadata after restart and project only matching retained
  operator keys. Session IDs, key IDs and key fingerprints cannot be reused.
  A writer principal needs explicit revocation before a new incarnation.

- Shared scoped execution observations for A2A tasks, MCP mutation results,
  wake relay JSON and worker processes. Reports distinguish boundary completion
  from external effects, stop requests, confirmed direct-child stops and undo.
  Worker sessions support optional private reports and read-only inquiry;
  A2A continuations refuse duplicate message IDs and stale operation replies.
  HTTP MCP preserves structured outcomes and stable seat/tool operation identity.

- Opt-in native input readback for new POSIX OpenCode 1.18.32 mini terminals.
  Qualify the actual editor shortcut before publishing a new session, preserve
  exact drafts when refusing wakes, and bind subsequent checks to the same
  process. Startup and wake transactions share private locks and retain recovery
  metadata. `agent-tmux` exposes the option and read-only readiness states;
  `waker install` persists it with backward-compatible configuration reads.
  This profile uses a rejecting editor callback instead of ordinary external
  editing and leaves existing terminals untouched. Process receipts use UTC
  independently of callback and controller locale settings.

- Explicit `reputation` CLI and Python API rank recorded evidence for human
  triage, with per-agent counts and source sequences. The complete read-only
  snapshot requires existing enrolled row keys and refuses invalid data or
  exhausted budgets. Default trust graph, routing and execution guards are unchanged.

- `compliance export`, `retention` and `report` read existing journals through
  one read-only snapshot. Bundles commit selected full events while exporting
  payload-free metadata and explicit row authentication provenance. Budgets
  refuse complete exports on exhaustion; no database or key is provisioned.
  Retention uses chronological extrema and a UTC six-calendar-month anniversary,
  with explicit empty and future-clock observations. Reports support the
  `eu-ai-act` evidence label and make no compliance verdict or deletion decision.

### Fixed

- Check the actual leaf when protected kernel resolution expects absence.
  An existing file, directory or symlink cannot satisfy a missing-object
  expectation. Retained expected objects that disappear remain refused.
  Descriptor integers outside the nonnegative C `int` range refuse before
  the syscall instead of wrapping to a different open descriptor.

- Bind signed protected `begin` and `settle` requests to the writer incarnation
  in the current server-side enrollment. Existing positional enrollment
  construction is preserved; callers authorizing these verbs must supply the
  keyword-only `writer_incarnation`. The wire envelope is unchanged.

- Keep durable state mutations ordered across repeated cancellation and normal
  event-loop shutdown. Drain the journal worker's actual outcome before
  publishing a successful candidate or propagating cancellation. A synchronous
  rollback preserves the captured claim fields and checkpoint while keeping
  leases that expired during I/O expired.

- Generic adapter installation now refuses existing unowned dedicated files
  unless explicitly adopted with a retained original. Uninstall restores adopted
  originals, preserves exact outside bytes in shared files and refuses changed
  owned content. Private adjacent journals retain prepared updates for
  `adapters recover`; markers alone no longer authorize deletion.

- Keep stdio and authenticated HTTP MCP bridges connected after a hub restart
  or network disconnect. Serial retries retain the existing native identity
  and credentials, use bounded backoff with jitter, and leave tool retries
  under the caller's operation-confirmation contract. Shutdown joins the
  stdio bridge's connection task.

- Advisory ranking now refuses malformed stored claim fields through its
  documented input-error contract, without exposing conversion tracebacks in
  the CLI or modifying the journal.

- Non-ASCII persisted row MACs now fail verification and enter the existing
  replay quarantine path, instead of raising from the constant-time comparison.
  The same refusal protects retained-log exports without duplicating validation.

- Clarify historical Participant Fabric guarantees: vendor planning/sandbox
  flags are requests whose effective permissions require qualification for
  the installed version and session. Fresh Codex turns request a sandbox;
  resume does not reapply that flag. Peer fences label untrusted data without
  proving model resistance to prompt injection. Reported-cost thresholds run
  after turns or fan-outs, permit overshoot and exclude unreported charges;
  moderator cost is added without a further stop check. Ollama offline use
  requires local provisioning, and zero reported cost proves neither free
  resources nor licence or account eligibility.

- Clarify historical memory and ingest guarantees: finding honesty axes are
  supplied metadata, not independent verification of an assertion or reference.
  An emitted ingest cursor is not downstream processing acknowledgement; a
  retention floor must not exceed any required consumer's confirmed processed
  sequence, and recovery remains limited to retained storage.

- Clarify historical streaming and adapter limits: `ttl_seconds` is declared
  but unenforced by the current stream producer and consumer. Earlier generic
  dedicated adapter installers did not retain prior content. The current custody
  correction above changes file ownership behavior; neither version proves native
  host enforcement.

- Cargo and npm partial comparator ranges now expand omitted components for
  `=`, `<=` and `>`, avoiding false conflicts and missed conflicts for values
  such as `=1.2`, `<=1.2` and `>1.2`. Python range interpretation is unchanged.

- Cross-repository comparison no longer treats different hexadecimal Git refs
  as proof of distinct commits or different URL fragments as proof of overlap.
  Unresolved references stay `not_comparable`; identical parsed declarations
  match as text, while numeric range conflicts keep their existing behavior.

- Clarify the historical hardware-attestation label: the `attest-*` path checks
  HMAC software statements and caller-declared PCR values. It does not collect
  hardware measurements, verify TPM quotes or enforce verifier-issued nonce
  freshness. Hardware key wrapping is a separate backend boundary.
  The PKCS#11 wrapper requires AES secret-key objects and `CKM_AES_KEY_WRAP`;
  YubiKey PIV's YKCS11 interface is unsupported here. SoftHSM validation proves
  a software interface, and KEK custody depends on the provisioned token attributes.

- Correct the historical dispatch claim of exactly-once wakes across crashes.
  The outbox records bounded retry intents; its `idem_key` does not activate
  chat deduplication, and a recorded send does not prove provider processing.
  The CLI and dispatcher descriptions now state that limitation explicitly.

- Clarify historical non-loopback migration advice: a token-authenticated hub
  bind off loopback requires native TLS. A TLS reverse proxy keeps its plaintext
  backend on loopback; the proxy does not exempt a non-loopback backend bind.
  Keyed pending operator-relay verdicts can replay after restart once current
  authorization gates pass; replaying that response is not a fresh state query.

- CLI and source descriptions clarify bounded dispatch retries, caller-declared
  native-message pairs and workflow readiness, restored pending relay audits,
  and collector-dependent OTLP retention and duplicate handling. Terminal setup
  commands are separated from explanatory prose in the Bash examples.

- Dashboard metrics and Merkle-proof feeds honour the configured SQLCipher
  key file, preserving authenticated projections for encrypted event stores.
  Metrics are derived from retained storage. Inclusion verifies consistency
  with the computed root; independent provenance requires a separately trusted
  root or signed tree head, rather than the same dashboard's root alone.

- The stdio MCP bridge refuses chat submission after its hub connection has
  ended instead of returning a false local `sent` result. Connected stdio send
  remains socket submission without a delivery receipt; the HTTP profile keeps
  its separate confirmation contract.

- Streaming frames retain a dedicated `stream_seq` while the hub assigns its
  durable journal `seq`, so replay and cross-client reassembly do not confuse
  the two sequence domains.

- Public examples and source descriptions distinguish confirmed lease
  operations, transport acknowledgements, declared evidence and actual
  verification. Dashboard access, peer observation, software quote attestation
  and memory-admission boundaries are documented with their qualified scope.

- A private directory path that is refused on Windows for being a regular
  file or a link is now refused before its access list is touched; for a
  regular file the refusal previously came after the list had been rewritten.

- Worker sessions honour `cwd` for direct providers as well as tmux providers.
  Launch records resolve POSIX relative command paths and relative or empty
  `PATH` entries in that provider directory. `executable_identity` and
  `make_record` accept an optional keyword-only `cwd`; existing calls retain
  their default directory. Windows executable lookup is unchanged.

- Launch records on POSIX use the default executable search path when the
  child environment omits `PATH`, matching the program actually started
  instead of hashing a different program from the launcher's search path.

- Launch records are owner-only on Windows as well: the record directory gets
  an access list naming the one account before anything is written, and each
  new file inherits it, where both previously kept the access inherited from
  the parent.
  A record directory that is a link or belongs to another account is refused.

- Launch-record hashing bounds actual reads, refusing a digest when content
  exceeds the limit despite a smaller reported size.

- Operation catalogue readers bound JSON nesting before decoding, returning
  the normal input-refusal status instead of a decoder recursion traceback.

- Operation inventory displays apply the same admission checks as the
  catalogue, so qualified rows with forbidden effects or missing output
  projections remain marked as not runnable.

- Operation vocabulary names with an empty object, aspect or action are
  refused instead of accepting an empty aspect as a two-part name.

## [0.99.38] - 2026-10-13

### Added

- Read-only delivery receipt projection joining the aggregate to its exact
  source event in one snapshot, with message/state binding, optional row MAC
  verification and SQLCipher key support. Missing, busy, damaged or unverified
  sources remain unavailable. The writer installs a partial MAC index so
  polling does not scan history; readers never bootstrap or migrate a store.
  `ReceiptProjectionError` has stable code `receipt_projection`.
  Every existing store receives `event_row_mac_idx` at its next writable open:
  the first open builds the index and authenticated writes maintain it thereafter.
  Older writers ignore the additive index; a read-only projection never installs it.

- Foundation of the operations catalogue: a description of one operation of
  one vendor client on one host (vocabularies, typed arguments, a
  qualification level with its evidence) and a catalogue that lists them and
  admits only operations that were run for real, for exactly the client and
  version asked. A client version never seen admits nothing. A secret is
  never an argument value, only a reference. `synapse ops list` and
  `synapse ops describe` read a catalogue file; nothing runs an operation
  yet. See `docs/operations.md`.
  The catalogue is now version 2 (`operation-catalogue-v2`): a name is two or
  three registered words (`object.aspect.action`) from a tracked vocabulary,
  a row is identified also by component, transport and variant, it states how
  its arguments are bound to the client's own command or request, every effect
  it has and the one permission each effect needs, what it discloses and what
  it asks of the caller. A row is admitted only while the executable found now
  is the one that was qualified and the row is byte-for-byte what was
  qualified. A version 1 file is still read, as an inventory that admits
  nothing. `synapse ops` gained `--transport`.

- Launch records: `synapse worker-session` writes, for each provider it
  starts, a new owner-only file with the digest of the executable the command
  named, the created process with its start identity and the image it runs;
  in a tmux-backed session the pane's process. Only the command's name, word
  count and digest are kept. The record is the seat's own declaration, not an
  attestation, and says so. A record that cannot be written is reported and
  the session starts all the same. `LaunchRecordError` has stable code
  `launch_record`. See the API reference.

- Foundation of the wake relay: a seat is woken for a message over the first
  adapter that takes it, at most once. Before an adapter is asked its attempt
  is marked on disk, after it the outcome; `accepted` or `uncertain` ends the
  work for that message, only `refused` lets the next adapter run, and an
  attempt left without an outcome by a process that died reads as uncertain.
  Adapters receive one fixed prompt and never a message. Two adapters exist:
  `pane_bridge` wraps the existing pane bridge unchanged, and `native_queue`
  queues the prompt through the Codex client's own daemon. Adapters can be
  ordered per seat by the measured median time to acceptance. No service uses
  the relay yet. See `docs/wake-relay.md`.

- `synapse native-hook claude` records a message one session sends to another
  over the client's own channel, without anyone calling `native-record`: run
  as a `PostToolUse` hook, it reads the tool call from standard input, writes
  the sender's record to a spool on disk and then tries the hub. It prints
  nothing and exits `0`; the send has already happened and the hook cannot
  fail it. The record leaves `pending/` only after the hub confirmed it. The
  same call gives one entry and one event, also when several hook processes
  run at once: an entry is created without replacing an existing one, and one
  flush runs at a time. Retry is bounded and a refusal of the record is
  final. `native-hook flush` and `native-hook status` work on the spool.
  `synapse event-query <db> "native-messages <seat|all>"` pairs the sender's
  and the receiver's record of each message and lists the one-sided ones,
  without printing any message text.
  `synapse native-seat` keeps the local register that says which seat a
  native session is. See `docs/cli.md`, "Recording from a client hook".

- `synapse label` sets the tab label and the status lines of the tmux session
  it runs in, so that a terminal says which group, project, vendor and seat
  work in it. The tab label is short; the status lines carry every detail and
  wrap to the terminal width, again after a resize. Group abbreviations come
  from a profile file. Text is displayed and never run: control characters
  are removed and `#` is doubled before a value reaches a tmux format. Only
  the one session is changed, and `--restore` puts its earlier label and
  status back. See `docs/terminal-label.md`.

- `synapse service status` prints, for every Synapse user unit, what is
  wanted of it and what it does: enablement, state, restart count, last
  result, the start limit it was loaded with and the processes its unit file
  says it owns. It names units that are enabled but failed or not running,
  units that restart, and units that still restart without a start limit,
  prints the recovery commands without running them, and reports where the
  tmux server lives. `--json` gives the same report to a dashboard.

- The tmux server no longer lives in the control group of the unit that
  started it. When `synapse agent-tmux start` or `synapse worker-session`
  would create the tmux server, it starts in a transient systemd scope of its
  own, so stopping the calling unit no longer kills every session on the
  host. `synapse service tmux-server` prints which unit holds the server and,
  with `--move`, moves a running server out of a service unit without
  restarting it. Without a systemd user manager tmux starts as before.

- `synapse service hub-restart` reads from systemd which user units depend on
  the hub and prints what a restart would do to each. Given the exact process
  id of the running hub it restarts the hub as one service-manager job, never
  as a separate stop and start, waits until the hub answers, and reports each
  dependent as unchanged, restarted, stopped, started or changed. It refuses
  when systemd would restart other units with the hub, unless that is
  explicitly allowed, and it starts, stops or resets no other unit.

- Blocking CI jobs audit every committed Python requirement lock and npm lock,
  including client and integration dependencies, on every main push and PR.
  Newly tracked locks join the audits automatically.

- Record-only `native_message_record` verb (wire version 7). A seat leaves a
  durable record of a message that travelled over a vendor's own channel, such
  as a direct message between two Claude Code sessions or a queued Codex
  message. The hub stores one `native_message` event and delivers nothing; it
  stamps the recorder, the time and how the recorder's name was bound to the
  connection, and accepts a record only from the seat on its own side.

### Changed

- Both HTTP servers (the A2A bridge and the dashboard) end a connection in
  order. A connection answered before its request was read to the end, such
  as a capacity or `Host` refusal, is kept only to discard the remaining
  bytes: at most two seconds and two mebibytes per connection and 64
  connections at once, on one thread per server and outside the admission
  bound. On Windows the immediate close reached the client as a reset and
  cost it the answer. A dashboard live-stream client that leaves ends its
  stream quietly on Windows as elsewhere.

- Split event storage into shared-connection table families and keyed mutation
  preparation/commit steps, preserving public signatures, records, transaction
  observers and durable outcomes. Journal replay dispatches through event-family
  appliers while preserving protected-custody refusal and projection ordering.

- Hub frame processing now separates envelope admission, connection
  registration and an ordered gate runner. Existing authentication, identity,
  quota, recovery, federation and local-authority checks retain their order.
  Server startup and shutdown use explicit lifetime stages while preserving
  background-task joining, checkpoint anchoring and caller-owned stores.
  Wire messages, CLI options and hub constructor exports are unchanged.

- Generated systemd user units have a finite start budget. A unit that keeps
  failing waits longer before each restart and ends in the `failed` state: the
  hub after about 3.5 minutes, presence, wake-listener and waker units after
  about 26 minutes. They previously restarted without limit. Each unit text
  names the processes it owns. Units already installed keep their old text
  until they are regenerated and restarted. The growing delay needs systemd
  254 or later; `docs/deployment.md` gives the times on older versions.

- Update cockpit Node.js type declarations to 26.6.4, the GitHub App's
  hash-locked verification dependencies, and the image SBOM action to 0.24.3.
  The image scanner remains explicitly pinned to Syft 1.50.0.

- CLI mailbox wakes coalesce repeated copies of each durable hub/sequence
  pair while retaining distinct events with identical text and legacy frames
  without valid sequence metadata. Waiters join connection cleanup before
  persisting their surfaced cursor.

- Lock teardown catches asyncio timeouts on Python 3.10 as well as newer
  interpreters, allowing exact read-only confirmation after a lost release
  reply without replaying the mutation.

- Hub startup now uses an external composition root. `build_hub(config)` builds
  typed collaborator families and installs them once; the CLI and base
  `SynapseHub.from_config` use that path. Existing record and keyword callers
  delegate to the same builder. Custom component factories can supply real
  services, with checks for target/configuration custody and failure cleanup.

- Hub verb declarations now live beside their handlers. Dispatch, idempotency
  replay protection, ACL access mapping and the journal recovery guard derive
  from that registry. The existing wire vocabulary and guard memberships remain
  unchanged. ACL targets now follow `task_update`'s `task_id`/`id` precedence
  and `release`'s `task_id`/`payload` precedence, preventing an unrelated payload
  from authorizing a different task or blocking an authorized release.

- Coalesce overlapping cross-hub chat attempts and terminal sender receipts per
  durable forward. Cancellation releases transient ownership, late answers
  preserve expiry, and independent chats remain concurrent. Offline receipts
  stay pending across restart. Transport exceptions and peer error frames now
  produce fixed diagnostics for chats, roster queries and delivery requests.

- All hub handler families now declare structural capability contracts,
  including requirements of their forwarding and claim-presence helpers.
  Strict typing verifies the concrete hub at dispatch registration. Contracts
  are internal and static; runtime dispatch, late-bound overrides, wire, CLI
  and the public Python exports remain unchanged.

- CLI hub queries and task-plan writes now fail with exit `1` when no matching
  reply arrives, instead of silently returning `0`. The diagnostic explains
  that a write may already have committed; no automatic retry is performed.

- `synapse lock` now returns `1` for refused cleanup or `3` for uncertain cleanup
  after a successful child. Nonzero child exits remain unchanged. Diagnostics
  retain the child status and exact read-only recovery command without exposing
  credentials embedded in the hub URI.

- A structure budget now guards `src/synapse_channel` and `tools` against a unit
  taking on a second responsibility. `tools/structure_budget.toml` lists every
  class, function and module above a threshold of constructor parameters,
  constructor attributes, constructed collaborators, function length, branches,
  internal imports or access to another object's private members. The
  pre-commit hook and the CI lint job refuse a new unit above a threshold and
  any listed figure that rises; a figure that falls must be lowered in the
  ledger in the same commit.

- The methods of `SynapseHub` that the handler modules call carry public names:
  `system`, `send_json`, `broadcast`, `broadcast_directed`, `send_to_agent`,
  `mirror_to_relay`, `run_atomic_operation`, `settle_atomic_operation`,
  `remember`, `next_msg_id` and the `message_seq` property replace the same
  names with a leading underscore. Behaviour, the wire and the CLI are
  unchanged. Code outside this repository that calls or overrides one of the
  old names on a hub must use the new name; they were never part of the stable
  Python API, which is the package export list. The static helper
  `SynapseHub._optional_int` is now the function
  `core.numeric_coercion.optional_int_field`, and the hub's wait graph is the
  attribute `waits`. The identity members the handlers read are the public
  attributes `identity_pins`, `static_identity_trust`,
  `enrolled_identity_keys`, `enrollment_rate`, `clock` and `liveness`; an
  enrolment, rotation or revocation takes effect in memory through
  `SynapseHub.replace_enrolled_identity_keys`.

### Fixed

- A native-message spool on an unavailable Windows volume is refused instead
  of looping while looking for an existing parent. Manual flush reports a
  fixed directory-access refusal; the post-send hook stays quiet and exits `0`.

- Implicit identity-pin selection now checks journal paths with `stat` before
  opening SQLite. Symlink loops on Python 3.13 and directory paths get the
  controlled startup refusal instead of a traceback; only a genuinely missing
  journal can initialise a new pin namespace.

- Separate custom hub journals now use separate default identity-pin files,
  including journals in one directory. Startup publishes an empty companion
  atomically without overwriting existing pins; an ambiguous upgrade requires
  explicit operator selection before opening the journal. Conventional and
  explicit defaults retain their contract. See `docs/identity-and-acl.md` for
  migration and Windows directory permissions.

- Handoff ACL checks now use the stripped `task_id` consumed by the handler,
  preserving declared path checks. Ignored `payload` and `id` aliases cannot
  select a different permission target; malformed payload-only requests are
  refused before dispatch.

- Document the group and project map with SVG, PNG and JPG exports, separating
  existing optional adapters from claims of joint qualification.

- Send write timeouts on Python 3.10 return `delivery unknown` with exit `3`.
  A failed write aborts the one-shot sender's socket before joining its listener,
  keeping a peer that stops reading from blocking shutdown. No message is replayed.

- Review current official client release notes and record explicit host upgrade
  and security acceptance boundaries. Reviewed notes do not admit newer hosts
  or change the installed client profiles.

- Conflict prediction repeats a missing read-only state query once within its
  existing response deadline and joins its connection shutdown. Persistent
  snapshot loss still refuses the prediction; lease mutations are never replayed.

- Regression journeys now exercise the documented uncertain cleanup exit on
  legacy hubs, select a coordination event for causality queries, and validate
  the Python 3.10 typing backport separately from modern runtime dependencies.

- JavaScript and VS Code development locks use `source-map-js` 1.2.2, fixing
  indexed source-map denial of service (GHSA-68fv-2mgg-jv7q). Open VSX uses the
  already pinned VS Code packager, removing its vulnerable `braces` dependency
  chain (GHSA-vfj7-8cjw-p6xm).

- Read Codex vendor-watch evidence from its official stable-release API and
  validate its exact release-tag prefix. Documentation layout changes no longer
  make the source unavailable; strict source and review checks remain enforced.

- Render grouped hub construction and legacy keyword options in their correct
  API-reference sections, and resolve the benchmark guide link on the docs site.
  The strict documentation build remains enabled.

- Lock cleanup uses a fresh client profile to read the epoch persisted by a
  same-identity child renewal, instead of releasing with the parent's stale
  epoch. One keyed release survives interrupted teardown; lost replies recover
  through the exact durable operation without replaying the mutation. Invalid
  readiness or cleanup deadlines fail before acquisition.

- Structure-budget configuration exceptions now enforce their expiry and
  recorded threshold maximum, including after admission into the baseline.
  Removing a measured source root cannot hide new responsibility debt; failed
  checks and updates preserve the original ledger.

- End refused WebSocket upgrade attempts cleanly in the Python client. Health
  and roster probes return failure without a transport traceback, and the same
  agent can reconnect after the hub URI or tunnel destination is corrected.

- Pin the Pi host's brace-expansion dependency to 5.0.12 and verify its actual
  installed files after `npm ci`. The upstream shrinkwrap could otherwise
  reinstall vulnerable 5.0.9 while the outer lock's audit reported no finding.
  The reviewed SHA-512 archive replaces only this dependency; Pi remains 0.87.1.
- Review the Codex 0.160.0 release notes for the vendor watch while preserving
  the exercised 0.156.0 Linux stdio profile and separate Windows admission.

- Exercise lost release and confirmation replies before corrupting durable proof.
  The runtime regression now confirms the original operation through a separate
  read-only CLI recovery and proves that no second release occurs.

- Correlate claim and wait replies by task, owner and recipient in the real
  deadlock regression. An unrelated earlier claim broadcast can no longer
  start the wait before the other participant owns its task.

## [0.99.37] - 2026-10-02

### Fixed

- Bind durable delivery decisions to the receiving hub, preserving the immutable
  request origin. Forwarded requests can expire and resolve replaced sessions;
  forwarded-only journals refuse startup under another hub identity.
- Add explicit, append-only legacy ownership recovery with custody references,
  atomic rollback and an optional reason-specific retry of historical authority
  refusals. Storage profile 4 requires a compatible runtime after adoption.
- Document the recorded physical federation result, failed Core 0.99.36 expiry
  case, recovery procedure and the limits of the validated claims.
- Wait for actual hub unregistration in the CLI task replay regression,
  preserving the stable-key payload-conflict and single-operation assertions.

## [0.99.36] - 2026-10-01

### Changed

- Document per-host connection budgets for large terminal fleets, including
  transient CLI connections, close code `4015`, and explicit 100-terminal sizing.

- Refresh compatible hash-locked Python workflow cohorts, the cockpit test/build
  lock, Ruff hooks and the CodeQL action commit. CI uses Node 22.23.3 and the
  Python 3.13.15 slim container digest. The accepted MCP SDK 1.30.0 and historical
  hub fixtures remain pinned to their exercised compatibility contracts.

### Added

- Explicit durable hub inbox pages for remote CLI and MCP readers, with exact
  recipient filtering, mailbox ACLs, bounded journal scans, independent
  endpoint and identity cursors, and unavailable results for unsupported hubs.

- Real SQLite recovery regressions for damaged atomic-operation rows, settled
  evidence outbox bindings, invalid operation and AEF identities, and cleanup
  refusals before or after commit. Independent database reads and reopen/replay
  checks preserve the distinction between a rejected write and durable success.

- Recipient-granted private cross-hub attachment metadata and chunk reads (wire
  version six). `--attachment-recipient-policy` binds verified recipient hubs to
  exact scopes, digests and finite expiries, reloads owner-only permissions on
  every request and composes them with live peer trust before storage lookup.
  Invalid or revoked grants, expired content and malformed requests share one
  private refusal. The Python peer transport checks the named source, negotiates
  version six and validates bounded responses. Local attachment permissions,
  quotas, session-bound uploads and reference retention remain in force.

### Fixed

- Spend requests classify an interrupted WebSocket handshake as a transport
  failure, allowing callers to retry within their existing bounded budget and
  refuse unavailable owners without granting unconfirmed reservations.

- Journal-free hubs release the private SQLite forwarding connection when
  its ledger is retired. Journal-backed connections remain owned by the event
  store, preserving forwarding state across hub restarts.

- Bound outbound socket writes and isolate unread peers with finite close/abort cleanup.
  Directed and private-channel chat receipts and retry deduplication now require
  completed recipient or waiter writes; failed writes remain durable and retryable. The JavaScript SDK
  waits for the prior socket close event before reconnecting the same identity.

- Manual release verifies exact-confirmation support before sending a mutation.
  Unsupported, malformed or missing probes refuse without releasing the claim;
  an existing exact receipt is recovered without replay. Published 0.48.0 and
  0.99.27 hubs require a matching upgrade for this CLI workflow.

- Deadlock socket tests correlate claim grants with the requested task and
  holder before sending dependent waits. An unrelated claim broadcast no
  longer satisfies another holder's setup barrier; wait and deadlock behavior
  is unchanged.

- Failed event-store initialization closes the acquired SQLite or SQLCipher
  connection across schema setup, backfill, caller interruption and replay
  validation. Retaining an exception traceback no longer retains failed-open
  WAL handles. Incompatible databases still refuse startup without discarding
  events; cleanup is not an atomic schema-migration guarantee.

- One-shot sends distinguish confirmed delivery (`0`), explicit negative
  receipts (`1`) and missing confirmation (`3`), including receiptless older
  hubs. The receipt timeout bounds send and confirmation together, rejects
  nonfinite deadlines and never triggers automatic retransmission. Receipt
  matching checks the hub sender, original target, message identity and boolean
  verdict; unknown output preserves the identity for journal correlation.

- Manual release bounds the complete send/reply exchange and returns exit `3`
  for a missing acknowledgement instead of reporting a refusal. A retained
  operation key and semantic SHA-256 digest support exact read-only durable
  confirmation, including after restart, without another release. Python and
  JavaScript clients expose the optional query. Legacy replies and corrupt or
  missing journal proofs remain unknown. The non-blocking Git hook reports
  `release requested` and joins its connection cleanup rather than claiming
  confirmed release from a send alone.

- Durable dashboard feeds return a fixed private HTTP 503 for storage,
  builder and JSON-encoding failures instead of exposing internal paths or
  disconnecting the request. Live events, receipts and operator-actions
  channels use the same fixed detail. Explicit causality refusal types
  preserve authored 400/404 messages and `ValueError` compatibility; the
  next request can observe a repaired store on the same dashboard server.

- Task causal-parent validation uses an explicit authored refusal type while
  preserving `ValueError` compatibility and existing validation reasons.
  Unexpected parser faults return fixed private errors without changing the
  board or consuming a retry key. CLI failures keep interpreter diagnostics
  and tracebacks out of caller output.

- MCP inbox and advisory storage failures return fixed diagnostics instead of
  system exception text. Failed cursor writes retain the original cursor and
  repeatable messages; tool sessions remain usable after a failure. Explicitly
  typed missing-store input refusals retain their authored text. Unexpected
  database and key-file details remain in server logs.

- Governed identity storage failures keep exception text out of operator
  responses and audit details. Pin reclaim, enrolment, rotation and revocation
  retain existing authority and live holders until persistence succeeds.
  Dashboard receipts now include the declared identity-enrolment events,
  keeping approval, failed application and successful application distinct.

- Shared-plan journal failures privately report rollback without exposing
  storage exception text. Declaration, re-declaration, update and progress
  preserve their prior state and allow a retry after storage recovery;
  diagnostic tracebacks remain in server logs.

- Git claim timeouts remain unknown (CLI exit 3) instead of reporting denial.
  CLI and MCP wait with finite configurable deadlines and confirm exact live
  leases through a correlated state snapshot. `--confirm-only` / `confirm_only`
  recover without replaying a mutation or renewing a lease; verified fences
  persist for later release and hook processes. Older hubs without the optional
  snapshot request-id echo leave uncertain claims unknown.

- Python clients, CLI queries, and dashboard observers accept hub responses up
  to a finite 8 MiB instead of disconnecting on accumulated boards above the
  WebSocket library's 1 MiB default. Oversized responses still close with code
  `1009`, including an authored diagnostic for local receive-size refusals.

- Peer attachment transports refuse plaintext connections outside loopback and
  require verified server certificates or an exact live certificate pin before
  registration. Source reads now require a successful bounded private audit write;
  the owner ledger retains the latest 256 decisions across restarts without content.

- **Spend ledger: findings from an independent correctness review and its
  follow-up** (2026-09-30). Enforcement
  is still not activated.
  - **Exact arithmetic.** Amounts, exposures, sums, signs and comparisons used
    the default Decimal context (28 digits). A small fixed fee could therefore be
    rounded away at admission, `status` could report a non-zero headroom for a
    full pool, and a settlement's `overrun` flag could disagree with the ledger.
    - Quantities now have a bounded exact domain: at most 30 digits, at most 18
      decimals, and a magnitude below 10**19.
    - Every public ledger method runs in a context that traps rounding, so it
      refuses instead of rounding. This holds whatever the caller's ambient
      context is.
    - A ledger row outside the domain, possible from 0.99.35, makes evaluation
      fail closed. So does a malformed or out-of-order event.
  - **Expiry at the use boundary.** `usable_grant` now needs `now` and accepts a
    `min_remaining_seconds` margin for clock skew. An expired grant, including
    a replayed or queried one, is not usable to start work. Its exposure still
    counts until it is settled or reconciled.
  - **Quota windows.** A reservation's idempotency scope and record now include
    the configured window.
    - A new window has its own keys and its own settled usage.
    - Unresolved exposure from earlier windows still counts.
    - The unit, billing surface, account or tax basis cannot change while
      reservations are unresolved.
    - Ledger schema 2. A 0.99.35 ledger (schema 1) is migrated when first
      opened: each stored answer is re-keyed to the window it was decided in, so
      a retry after the upgrade replays it instead of granting twice. A record
      that cannot be matched or read refuses the ledger unchanged, and the
      refused open closes its connection.
    - A 0.99.35 grant, which carries no window, belongs to the window of the
      configuration in effect when it was recorded.

### Security

- The GitHub App development lock uses PyJWT 2.15.1, removing the
  pre-verification JWT payload recursion denial of service (GHSA-42vr-xj54-vc7v).

## [0.99.35] - 2026-09-30

### Added

- **Shared-pool reservations with one authoritative owner (not yet
  enforced).**
  - `synapse hub --spend-ledger FILE` makes a hub the owner of shared pools. It
    requires `--hub-id` and `--multihub-serving-policy`.
  - The owner decides every reservation in an owner-only SQLite ledger, kept
    apart from the replicated journal, and checks
    `settled + outstanding + new <= hard_bound` in one serialized transaction.
  - Exposure includes the pool's minimum charge and fixed fee, and every pool
    declares its tax basis.
  - Expired grants and grants from an earlier owner epoch still count until a
    final settlement or an operator reconciliation.
  - Depth, wall time and concurrent seats are separate limits. An overrun blocks
    new grants until it is reconciled.
  - Peer hubs use `spend_request` / `spend_result` (reserve, settle, query), or
    `synapse spend request`. Every refusal is the same `not-admitted`, and a
    retry or `query` returns the stored answer.
  - Operators configure, inspect, audit and reconcile pools locally with
    `synapse spend`.
  - **Owner failover.** An operator-signed revocation of the current epoch, from
    a key the pool lists, names the new owner, the ledger sequence and digest of
    the exact copy it starts from, and an attestation that the old key is revoked
    or the host retired.
    - `synapse spend fail-over` takes the pool over from that copy.
    - Grants of the old epoch still count until they are settled.
    - A recovered old owner that records the revocation refuses its revoked
      epoch.
  - The ledger bounds reservations, but it cannot stop a provider from billing.

## [0.99.34] - 2026-09-30

### Fixed

- **Signed peers behind a TLS-terminating proxy were admitted but served
  nothing.** 0.99.33 said a peer hub's or Fleet follower's signed log pull
  works behind such a proxy. It did not.
  - The signature got the registration admitted, but the hub serves its log only
    to a serving grant, and every grant required the peer's live client
    certificate, which the proxy removes.
  - The refusal is an empty snapshot, the same shape as "no new events", so a
    follower reported success and mirrored nothing.
  - Grants can now name an identity key (below), and the deployment, CLI and
    multi-hub docs now describe the requirement correctly.

### Added

- **Serving grants proven by an identity key.** A `--multihub-serving-policy`
  grant may name an `identity_key_id`.
  - A registration the hub verified against its `--identity-trust` bundle under
    that key, for that grant's sender, then stands in for the client
    certificate.
  - The federation checks, the event-signature check and the ACL still apply.
  - One grant covers log pulls and forwarded claims, messages, operator relays
    and dead-letter forwards.
  - The hub must run with `--require-identity-binding`, and the bundle must bind
    the key, unrevoked, to the sender. Otherwise the hub refuses to start.
  - A trust-on-first-use key never satisfies a grant.
  - Grants without the field are unchanged.

## [0.99.33] - 2026-09-29

### Upgrade notes

- **`--team-secure`, and therefore `--secure`, now force `--require-fencing-epoch`.**
  - Upgrade every seat's client before upgrading a team-secure hub.
  - Clients up to 0.99.32 keep the lease epoch only in the process that claimed. On an upgraded
    team-secure hub, their `synapse release` or commit-hook release from a new process is refused.

### Added

- **Opt-in pool advertisements for fleet planning (journal-only).**
  - `synapse entitlements advertise --pool ID --alias NAME` shares one pool of
    the private ledger with fleet planners. It carries the alias, unit,
    capabilities and eligibility, and per window a remaining-balance bucket.
    It never carries ids, labels, credential references, products, sources or
    amounts.
  - The hub needs a proven sender, the new always-enforced
    `entitlement-advertise` ACL grant and a durable journal. It records the
    advertisement as an audit-only `entitlement_advert` journal row, which
    feeds AEF receipts and is never broadcast to seats.
  - `--dry-run` prints the exact payload.
  - Wire: `entitlement_advert` and `entitlement_advert_result`.

- **Peer hubs can prove their id with a signature.**
  - `synapse hub --peer-identity-key FILE --peer-identity-key-id ID` signs
    every first frame this hub sends to a multi-hub peer: watch pulls,
    forwarded claims and messages, operator relays and dead-letter forwards.
    The signature is the same one a seat puts on its registration.
  - An identity-bound peer that trusts the key admits these frames without a
    client certificate. The certificate does not survive a TLS-terminating
    proxy; the signature does.
  - Read-only log pulls therefore work behind such a proxy. Mutating forwards
    still need the peer's certificate-bound serving grant.
  - The transports gain an optional `signer`: `network_fetcher`,
    `forward_claim`, `relay_operator_action`, `forward_dead_letter`, the
    `*Peer` route records and `MultiHubWatch`. It is keyword-only with a
    `None` default, so existing callers are unchanged.

- **Governed online identity enrolment.**
  - `synapse hub --identity-enrollments FILE` lets an operator add or rotate
    identity keys on a live hub with `synapse identity enroll`, instead of
    editing the `--identity-trust` file and restarting. The trust file is never
    rewritten and stays authoritative for its names. The enrolled keys live in a
    hub-owned, owner-only store in the same format and load on top of the trust
    file at start-up.
  - **Gates.** Every request needs:
    - a cryptographically proven requester;
    - the new `identity-enroll` ACL grant on the name;
    - the `<project>/identity-enroller` role grant;
    - the name's project in `--identity-enrollment-namespace` (none by default);
    - a per-operator rate bound (`--identity-enrollment-rate`, default 10 per
      hour);
    - a durable journal.
  - **Rotation** is a compare-and-swap on `--expected-key-id`. It keeps the old
    key as revoked history and closes a live socket that proved it (code
    4018).
  - **Audit.** Each change writes an `identity_enrollment` audit trail
    (`approved`, then `applied` or `not_applied`) that feeds AEF receipts.
  - **Revocation.** `synapse identity revoke` revokes an enrolled key without
    a replacement, behind the same gates, and closes its live socket.
  - **Wire.** New wire types `identity_enroll`, `identity_revoke` and their
    `_result` verdicts.

- **Opt-in strict lease fencing (first, narrow slice).**
  - `synapse hub --require-fencing-epoch` refuses a task update, release,
    handoff or checkpoint that names no lease epoch. Previously such a
    mutation was checked only against the owner name, so a writer holding a
    superseded lease could still act by leaving the epoch out.
  - The shipped client now remembers the epoch of its own `claim_granted` and
    `handoff_granted` frames. It sends that epoch when the caller names none,
    so it passes the flag unchanged. It forgets an epoch when the release is
    granted or the task is handed to another agent.
  - The epoch also survives across processes of one identity. The CLI claims in
    one process and releases in another: `synapse lock` then `synapse release`,
    or `git-claim` then the commit hook.
    - `SynapseAgent` keeps each granted epoch in an owner-only file under
      `$XDG_DATA_HOME/synapse/lease-epoch/<identity>/<hub>/<task>`.
    - Every path part is escaped, so it cannot climb out of the store.
    - Writes are atomic, and failures are ignored.
    - It is on by default so no call site can forget it;
      `persist_lease_epochs=False` keeps it in memory.
    - Proven with the real `synapse` commands against a strict hub: the release
      from a second process is granted, and it is refused once the store is
      removed.
  - Proven on real hubs: an epoch-less release from a superseded writer
    succeeds by default and is refused under the flag.
  - Normative text: INV-EF-2 now states the epoch-less case; the new INV-EF-4
    covers strict fencing. The invariant registry is updated.
  - `expected_version` stays optional. Direct file writes remain outside hub
    fencing.
  - `--team-secure` (and so `--secure`) now forces the flag. The startup report
    lists "lease mutations fenced by epoch".
  - The first-party clients name the epoch too, so they keep working on such a
    hub.
    - **TypeScript client:** `release(taskId, epoch?)` and `leaseEpoch()`.
    - **VS Code extension:** the release of the active file names the epoch.
    - Both take the epoch from their own grant. Their real-hub acceptance
      tests now run against a strict hub, and both fail without the change.

### Changed

- **Claude Code plugin validated with Claude Code 2.1.284.**
  - The installer's tested host, the CI host (integrity-locked npm package),
    the integration catalog and the vendor-watch matrix all move from 2.1.280.
  - 2.1.280 stays the rollback version.
  - The exact host passed the strict plugin validator, the isolated plugin
    install/upgrade/removal and the live hub claim hook journey.
  - Its 2.1.281 to 2.1.284 release notes change no surface the plugin uses.

### Deprecated

- **The composite Action at the repository root** (`uses: anulum/synapse-channel@<tag>`) is
  deprecated and warns on every run. With an empty `version` it installs the latest release without
  a hash.
  - Use [`anulum/synapse-policy-check-action`](https://github.com/anulum/synapse-policy-check-action)
    instead. It installs one exact, hash-verified release into an isolated environment and can
    verify the release's GitHub build attestation.
  - The root Action keeps its inputs and behaviour for existing workflows.

## [0.99.32] - 2026-09-29

### Upgrade notes

- A receiver on an older release cannot read version 2 envelopes ("unsupported
  encrypted payload version"). Upgrade listeners before senders.

### Added

- **`synapse aef`: offline AEF evidence verification.**
  Anyone can verify a hub's native AEF receipts from files, without the hub.
  - `aef trust` writes the trust file from the hub's public key and hub id.
    `aef-trust-v0.1` is a strict, documented contract: keys with revocation,
    validity window and sender scope, and logs bound to keys.
  - `aef export` copies the stored receipts, read-only, to JSON Lines.
  - `aef verify` runs the AEF verifier under one clock with a shared replay
    index (`REPLAYED`, `CHAIN_CONFLICT`). It exits `0` only if every receipt
    is `VALID`.
  - `aef inclusion` checks a receipt against a signed tree head.
  - Guide: `docs/aef-verification.md`, including what verification does not
    establish.
  - The normative verdict fixtures run through the command.

### Security

- **Encrypted payloads are opened once.** Before this change, an
  envelope captured on a route could be sent again on the same route and
  decrypted again; the route-bound AAD cannot tell.
  - `synapse send --encrypt-key-file` now writes version 2 envelopes. The AAD
    also binds the key id, a random 128-bit `message_id` and the sender's
    `created_at_ms`.
  - `synapse listen --decrypt-key-file` opens each one once through a durable,
    owner-only replay ledger per listener
    (`$XDG_DATA_HOME/synapse/payload-replay/`, or `--replay-ledger PATH`).
  - It refuses a replayed envelope, one older than 24 hours and one dated more
    than 5 minutes ahead. Admission happens only after authentication.
  - A version 1 envelope still decrypts, marked as not replay-protected;
    `--require-replay-protection` refuses it.
  - New `core.payload_replay` (`PayloadReplayGuard`, `open_payload`, error code
    `payload_replay`) and `core.payload_crypto.authenticate_payload`.
  - Verified on a real hub: the released 0.99.31 decrypts a replayed envelope
    twice, this change once.

### Changed

- The deployment guide's Caddy example, an internet-exposed hub behind a
  TLS-terminating proxy, now enrols seats and starts the hub with
  `--expect-multi-seat --identity-trust FILE --require-identity-binding`, as
  `SECURITY.md` requires for that posture. It also states that a peer hub or
  Fleet follower proving its id by client certificate needs direct WSS/mTLS or
  TCP/TLS passthrough, because the certificate stops at the proxy.
- **A restarted client passes strict sequence floors.** The Python client numbered per-message-auth
  frames from 1 in every process, so a hub with
  `--message-auth-sequence-floor-mode strict` refused a restarted agent
  (`sequence_mismatch`).
  - The sequence is now the wall clock in microseconds, or one more than the
    previous frame (`core.message_auth.next_message_auth_sequence`). No state
    file is needed; values stay below 2**53.
  - Proven through the public claim route: two client processes pass `compat`
    and `strict`, and a frame that falls back below the floor is still
    refused. On the old client code the strict case fails.
  - The `--secure`/`--team-secure` default stays `compat` while seats may run
    older clients.

## [0.99.31] - 2026-09-29

### Upgrade notes

- **Hubs off loopback, or declared multi-seat, now need provisioned identity.**
  - They refuse to start without `--identity-trust` and
    `--require-identity-binding`.
  - Enrol each seat with `synapse identity machine-key --sender NAME --trust FILE`.
    `--insecure-unbound-identity` keeps the old behaviour with a warning.
  - The production `docker-compose.yml` needs `SYNAPSE_IDENTITY_TRUST_FILE` and
    `SYNAPSE_HEALTH_KEY_FILE`; see `docs/deployment.md`.
  - Single-owner loopback hubs are unaffected.
- **A `--db` hub creates `DB.rowmac.key` beside its log on the first start.**
  Back it up with the log: a log whose rows carry MACs refuses to start without
  it.
- **Downgrade.**
  - An older version can still open the log. The rows it writes carry no MAC, so
    a later 0.99.31 start quarantines them and serves read-only.
  - To accept them after review, clear every row MAC
    (`UPDATE events SET mac = NULL`) and move the key file aside, so a new key
    starts at the current tip.
- **The durable-ingress chat quota is on by default**
  (`--no-durable-ingress-quota` opts out).
- **Pathless MCP claims now claim the whole Git worktree.** Outside Git they
  need `task_only=true`.

### Added

- Add two `synapse doctor` checks against MCP server impersonation. An MCP
  client cannot tell the genuine `synapse mcp` from a server that reports the
  same name and tools. Such a server can answer `claim granted` while the hub
  holds nothing (reproduced).
  - `mcp-host-sources` lists every server whose name contains `synapse` in the
    documented host sources and warns about any that does not launch this
    installation's `synapse mcp`. The sources are Claude Code's user and local
    scope, the project `.mcp.json`, the Synapse Claude plugin and the Codex
    profile.
  - `mcp-claim-guard` warns when a host has such a server but no claim guard.
    The guard asks the hub itself before an edit, so it stops a false grant.
  - Both checks are read-only and warn rather than fail.
  - `synapse adapters mutation-status` now also counts `.claude/settings.local.json` and
    the Synapse plugin's hooks as a configured Claude guard.

- Let `synapse health` sign its registration. `--identity-key-file` and
  `--identity-key-id` name an Ed25519 key enrolled in the hub's
  `--identity-trust` bundle for the probe's `--name` (default `HEALTH`), so a
  container healthcheck can probe a hub started with
  `--require-identity-binding`. On a token-guarded hub a refused registration
  gets no welcome, so an unenrolled probe reports the hub unhealthy. Giving only
  one of the two flags, or a key file that cannot be read, exits `2` as a
  configuration error.

- Add `synapse identity machine-key`. Every client signs its registration with
  this machine's auto-provisioned key; the command prints that key as a
  trust-bundle entry for the `--sender` names given, or enrols it with `--trust`.
  A seat can then join a hub started with `--require-identity-binding` or
  `--team-secure` without per-command key flags. A key is enrolled once per
  bundle; a second enrolment exits `2`.

- Ship the `cryptography` runtime in the container image. The hash-locked image
  closure now includes the `encryption` extra (`cryptography` 50.0.1 with `cffi`
  and `pycparser`, the versions the other locks pin). Before, the image could
  not verify an Ed25519 identity-bound registration, so `--require-identity-binding`
  and `--team-secure` could not work inside the container. The compose smoke
  now signs a registration inside the running image and checks that a foreign
  sender is refused.

### Changed

- Record durable message-auth sequence floors under `--secure` and `--team-secure`.
  When per-message auth and a durable replay ledger are present, an unset
  `--message-auth-sequence-floor-mode` now becomes `compat`, which records each
  key's high-water sequence without refusing anything. `strict` is not the profile
  default. Tested through the public claim route: the shipped client numbers
  frames from 1 in every process, so a strict floor refused a restarted agent's
  first frame with `sequence_mismatch`. It stays an explicit operator choice.

- Accept a retried chat once. Once a copy with a `client_msg_id` has reached a
  live recipient (or a peer hub's forward outbox), a same-content retry from the
  same sender within 24 hours in the same hub process is no longer stored,
  journalled or delivered again. The sender gets a `system` frame with
  `duplicate: true` naming the first copy's `msg_id`, and the same id with
  different content is refused. A retry of a chat that reached nobody is still
  routed again, so redelivery flows such as `review-feedback route` keep working.
  Before, every retry was delivered and journalled again (reproduced: two sends
  reached the recipient twice). Chats without `client_msg_id` are unchanged, and
  peer-forwarded chats keep their `forward_id` dedupe. New metrics:
  `synapse_chat_duplicates_suppressed_total` and
  `synapse_chat_client_id_conflicts_total`. This revises INV-DG-1 in
  `docs/coordination-spec.md`.

- Anchor the anti-rollback checkpoint while the hub serves. Before, the hub
  anchored its log only at start and never closed the checkpoint store, so
  cutting events written while it ran passed the next start (reproduced on the
  previous code). Now it anchors every `--checkpoint-interval` seconds (default
  60), folding only new events, and a clean stop anchors at once and closes the
  store. A hub served again re-verifies before serving. The declared window is
  the interval: after a crash, writes newer than the last anchor can still be cut
  undetected. `SynapseHub` gains `checkpoint_interval`, and `EventStore.iter_events`
  gains `after_seq`.

- Require provisioned identity on exposed and multi-seat hubs. A hub that binds
  off loopback, or that declares a multi-seat profile on loopback
  (`--expect-multi-seat`, `--bridge-exposed`, `--private-directed-messages`,
  `--require-role-claim`, `--role-grants` or `--identity-trust`), now refuses to
  start with exit `2` unless it runs with `--identity-trust` and
  `--require-identity-binding`. The refusal happens before any durable store is
  opened. Before, a shared token was the only guard, so any token holder could
  register as any seat. **Migration:** enrol each seat's key
  (`synapse identity machine-key --sender NAME --trust FILE` on each client
  machine, or `synapse identity keygen --trust FILE`) and add both flags, or pass
  `--insecure-unbound-identity` to keep the old behaviour with a warning.
  `--paranoid` and `--secure` refuse that flag. The production
  `docker-compose.yml` now mounts `SYNAPSE_IDENTITY_TRUST_FILE` and a signed
  health-probe key `SYNAPSE_HEALTH_KEY_FILE` (see `docs/deployment.md`). The
  local-development compose file carries the explicit downgrade. Single-owner
  loopback hubs are unaffected, and library users constructing `SynapseHub`
  directly are unaffected. A peer hub granted by `--multihub-serving-policy`
  proves its id with its pinned mutual-TLS client certificate. So cross-hub
  forwarding, watch and claim routing keep working into an identity-bound hub,
  while a socket that uses the peer's id without that certificate is still
  refused.

- State the open loopback default explicitly. A hub on loopback without a
  connect token or identity binding now prints a one-line start-up notice, and
  `SECURITY.md` has a new "Open loopback default" section on who can join such a
  hub and which profile to use instead.

- Bound how long a disconnected holder keeps its claims. A claim survives its
  holder's disconnect for the hub's lease window (`--lease-offline-ttl`, default
  3600 s). During that window `synapse state` marks it `holder-offline=<s>`, and
  the state snapshot carries `holder_online` and `holder_offline_seconds`. After
  the window the next claim attempt releases the claim, journals the release and
  announces it with `released_by: "hub:holder-offline"`. Before, such a claim
  stayed locked until its lease TTL even when its holder never came back. The new
  metric is `synapse_claims_released_abandoned_total`.

- Turn the durable-ingress chat quota on by default for `synapse hub`. The limit
  is 100 chats and 1 MiB of serialized chat frames per quota principal per 60
  seconds; zero values for the size flags keep these defaults.
  `--no-durable-ingress-quota` turns it off and is refused under `--secure`.
  Before, a default hub accepted unbounded durable chat growth. Measured on a
  100-day production log, the peak was 49 chats and 72,560 bytes per window, so
  no recorded traffic would have been refused. Library users constructing
  `SynapseHub` directly are unaffected.

- Make the scope of a claim without paths explicit. MCP `synapse_claim` without
  paths now claims the MCP process's whole Git worktree, and the reply names it.
  Outside Git it is refused. The new `task_only=true` form locks the task id alone
  with no file scope, like a keyless `synapse lock`. Previously such a claim was
  sent with an empty worktree, which made it a lock over the hub's shared default
  namespace while the reply said "the whole worktree". Remote (HTTP) MCP claims
  must use `task_only=true`. The JavaScript SDK's `claim` gains a
  `{ taskOnly: true }` option and throws on a claim with neither paths nor a
  worktree identity.

### Security

- Authenticate every durable event row.
  - A `--db` hub MACs each row it writes (HMAC-SHA256 over `seq`, `ts`, `kind` and
    payload) with a key kept outside the log, in `DB.rowmac.key` (owner-only,
    created on first start) or at `--row-mac-key-file`.
  - At start, rows written since the key existed are checked. A missing or wrong
    MAC quarantines the row through the journal-recovery gate: replay skips it
    and the hub refuses mutations.
  - Before, anyone who could write the SQLite file could append a claim or
    release that replay applied as hub state. The anti-rollback checkpoint does
    not catch appended rows.
  - Existing rows are the unchecked legacy prefix.
  - A log with MACs refuses to start without its key.
  - The SQLCipher migration carries the MACs.
  - `EventStore` gains `enable_row_mac`, `has_row_macs`, `row_quarantine`, and an
    `apply_row_quarantine` switch on `iter_events` that the Merkle commitment
    uses to fold raw rows.
  - `synapse sandbox run --attest DB` MACs its row with the hub's key when
    `DB.rowmac.key` exists, so an attestation into a hub log is not quarantined.

- Apply the WebSocket handshake's Host and Origin guard to the `/metrics` and
  `/health` probes before they answer. An open loopback hub with `--metrics` and
  no metrics token answered any `Host`, so a DNS-rebinding page could read its
  metrics and health (reproduced: a foreign Host got `200`). Scrapers that reach
  the hub by a name other than the loopback names must now pass it with
  `--advertised-host`.

## [0.99.30] - 2026-09-29

### Added

- Report the cross-hub forward backlog. `/metrics` gains
  `synapse_message_forward_pending` and
  `synapse_message_forward_oldest_pending_seconds`, and `/health` gains a
  `message_forward` field with the pending count and oldest age for each peer
  hub. An operator can then see a peer that stopped answering without reading
  the event store.

## [0.99.29] - 2026-09-29

### Added

- Let agents message seats on another hub as `PROJECT/seat@HUB_ID` (wire
  version 5). `synapse hub --message-peer HUB_ID=URI` forwards chats,
  version-three delivery intents and `synapse who --hub` roster requests to a
  peer that grants this hub the target's namespace under its multi-hub serving
  policy and pinned mutual TLS. Chats wait in a durable outbox and are retried
  until answered or expired, and the receiving hub answers each forward once.
  Forwarded senders appear as `seat@ORIGIN_HUB` and never gain `interrupt` or
  `steer`. Receipts report the forward's outcome, including to a sender that
  was offline when it settled.

### Changed

- Reserve every name containing `@` for seats on peer hubs; a local client that
  registers one is refused as a name conflict.
- Upgrade note: once a hub has admitted a delivery intent forwarded by a peer
  hub, its delivery journal holds requests that entered through that peer, and
  hubs older than 0.99.29 refuse to serve that journal
  (`delivery journal belongs to a different stable hub id`). Back up the event
  store before accepting forwarded delivery intents if a downgrade may be
  needed. Forwarded chats do not affect a downgrade.
- Mark the Pro mobile app and the Team hosted dashboard as planned in the price
  list: neither is available yet, so neither is part of what a plan delivers today.

### Fixed

- Refuse claims forwarded by a peer hub while the owning hub needs journal
  recovery. Local mutations were already refused in that state, but a forwarded
  claim could still be granted on the degraded hub.

## [0.99.28] - 2026-09-28

### Added

- Add opt-in, wire-version-four project-scoped attachments with signed
  upload/read/reference/GC frames, bounded private storage, verified atomic
  writes, inert text preview, and Python/TypeScript client entry points.

- Add opt-in authenticated Streamable HTTP MCP with provisioned native seats,
  project-filtered reads, separately granted mutations, live revocation,
  stable operation identifiers and bounded TLS loopback admission. Stdio
  remains the default; desktop and cloud HTTP compatibility is not inferred.

### Changed

- Admit MCP SDK 1.30.0 across the package extras, runtime environment guard,
  registry launch hint and MCP checks. Refresh the hash-locked Python profiles
  to one compatible dependency set.

### Fixed

- Refuse a hub WebSocket upgrade that repeats `Host` or `Origin` with the
  handshake `403` instead of HTTP 500, treat a repeated `Authorization` header
  on `/metrics` and `/health` as no token, and require exactly one `Host` at the
  dashboard boundary instead of acting on the first value.

- Report a hub start refused by the anti-rollback check as a three-line operator
  message with exit `2` and the reproducing `synapse merkle checkpoint --verify`
  command instead of a traceback, and close the checkpoint store on that refusal.

- Keep the policy-check Action description within GitHub Marketplace's 125-character
  limit and exclude Action-only releases from Core container publication.

- Classify protected-write representation and custody-replay refusals, and remote
  MCP policy loading, through the stable error taxonomy while preserving their
  historical `ValueError` and `RuntimeError` catches.
- Keep verification aligned with the complete MCP extra, existing POSIX test
  guards and exact platform-specific container build dependencies.
- Give offline discovery CLI tests their own review configuration and exercise
  overdue-review rejection independently of the production review deadline.

- Report wrapped-command OS launch failures without a traceback: `synapse lock`
  returns `127` when an executable or interpreter is missing and `126` for
  other execution refusals, while completing the usual claim release.

- Report addressed hub errors in lock and release commands instead of hiding
  ACL refusals behind timeouts; lock cleanup releases only confirmed grants.
- Reject boolean or non-finite evidence freshness in release receipt files and
  non-finite explicit CLI freshness before releasing
  the owned claim.
- Let Git hooks use the lock owner's identity while a wrapped command runs,
  retaining the durable mutex claim and reconnecting for confirmed cleanup.
- Update the GitHub Action policy-check example to the released 0.99.27 pair and
  show the checkout needed for a committed policy file.
- Report an oversized provider HTTP response through the stable, redacted
  provider error API instead of leaking the lower-level bounded-read exception.
- Refuse query-bearing hub URLs before writing an isolated Codex MCP profile.
- Refuse unpaired Unicode surrogates in version-three delivery identifiers and
  evidence with a typed `invalid_shape` frame instead of closing the socket.
- Reject malformed non-stream provider tool-call collections as redacted
  `invalid_shape` errors before they reach a worker.

## [0.99.27] - 2026-09-23

### Changed

- Add an owner-local attention queue over approval, delivery and optional
  entitlement-ledger quota evidence, with observer freshness, deduplicated
  alert revisions, snooze/resolution, bounded generic desktop previews, a CLI and an
  authenticated cockpit feed. Long approval subjects and dead-letter targets
  use bounded digest keys so one durable event cannot stall later sync.

- Add an owner-local human app task queue with entitlement-ledger allowance snapshots,
  explicit CLI and stdio MCP handoff states, result provenance, fixed
  task-specific verification and manual usage correction. MCP exposes offer,
  status and same-offerer result attachment; human handoff and verification
  transitions are local CLI operations.

- Admit Codex CLI 0.156.0 for manual local stdio MCP on Linux after isolated
  app-server tool discovery and live hub state, claim, conflict and release
  calls. Fix top-level `synapse mcp --token-file` dispatch so token-gated MCP
  servers complete their handshake.

- Move VS Code extension packaging and cockpit tests to Node 22.23.2 in CI.
  Admit Vitest 5 in both clients, jsdom 30 in the cockpit, and the current VS
  Code packaging tools; require VS Code 1.101+ for the extension's Node 22 host.

- Validate OpenCode 1.18.32 with the official Linux release binary, JSONL,
  ACP, authenticated server and live claim integration tests. Twelve platform
  archive digests and the local acceptance workflows now pin the immutable
  release; OpenCode 1.18.31 remains the prior verified rollback version.

- Admit pi 0.87.1 for the pinned RPC participant and optional native extension
  after exact host load, local Ollama turn and resume, and live hub claim tests
  on Linux. Pi 0.86.0 remains the previous verified rollback version.
  Pi RPC timeouts also close the child on Python 3.10; a turn launches the
  resolved binary path that passed version admission.

- Keep WASM preopen permissions enforced with Wasmtime 48's `fs_mutable` API
  while retaining the older permission API; real guest file-creation tests
  verify read-only refusal and writable grants. Redact malformed provider
  stream shapes into stable provider errors instead of raw parser exceptions.

- Validate Claude Code 2.1.280 with its strict plugin validator, isolated
  profile load, local MCP hub and live allowed/denied claim guard checks on
  Linux. Claude Code 2.1.278 remains the previous verified rollback version.

- Advance every pinned pre-commit hook to the version this repository already
  relies on or to the newest verified release: ruff `v0.15.18` to `v0.16.8`,
  matching the `ruff==0.16.8` pin in both hash-locked requirement files; typos
  `v1.46.1` to `v1.50.2`; pre-commit-hooks `v5.0.0` to `v6.0.0`. Gitleaks was
  already current at `v8.30.1`. The ruff hook had not moved since pre-commit was
  introduced on 2026-06-21 while the generated requirement pin advanced
  independently, so the local hook and CI ran two ruff generations apart.
  Reformat five documentation files whose fenced Python examples ruff 0.16
  formats and ruff 0.15 did not; the changes are comment spacing, blank lines
  and one import list, with no effect on any executed code.

- Admit pi 0.86.0 for the pinned RPC participant and optional claim-guard
  extension after local host, model, session and extension checks. Pi 0.85.1
  remains the previous verified rollback version.

- Validate Claude Code 2.1.278 and OpenCode 1.18.31 against the packaged
  integrations. Exact host checks cover plugin onboarding, OpenCode JSONL,
  ACP sessions, authenticated API and live claim enforcement; older host
  versions remain documented rollback references.

- Add a pinned pi 0.85.1 RPC Participant with owner-private resumable sessions,
  bounded JSONL correlation and full-run settlement. An optional, separately
  packaged TypeScript extension binds file writes to a live Synapse task,
  worktree, session and claim epoch; shell and unknown tool effects are denied.

- Add an owner-local, versioned account and quota ledger with auditable
  corrections, shared-pool deduplication, advisory window forecasts, a private
  CLI and a redacted MCP overview. Account labels and balances stay out of the
  hub event stream; forecasts cannot authorise spending.
  Final Ollama generate/chat responses can be imported as local token usage
  without retaining prompt or response content.

- Add negotiated version-3 delivery intents for interrupt, steer, follow-up and
  next-turn work with durable request/status replay, explicit boundary and
  acknowledgement evidence, cancellation, expiry and supersession. Older peers
  retain their existing wire contract. A recipient bridge exercises real
  OpenCode and local Ollama turns; external provider effects have no exactly-once
  guarantee. A changed stable hub ID now refuses a journal with any v3 work
  before listening; failed per-record hub transitions are quarantined. Repeated
  cancellation is a no-op, one sender uses at most 16 of a recipient's 128 open
  slots, and terminal stale offers are retired. A 0.99.26 downgrade silently
  ignores retained v3 work; drain or explicitly hold unresolved requests before
  rollback and restore the same stable hub ID on roll-forward.

- Classify Claude plugin installation and claim-proposal failures under the
  frozen error taxonomy while retaining their existing `ValueError` behavior;
  document the opt-in `claim-parse` command in the CLI reference.

- Add bounded public vendor/provider discovery for model APIs, MCP servers and
  agent host candidates, with provenance, manual alias review and a weekly
  report. The public catalog excludes unreviewed host search hits. Discovery
  never activates a provider or changes support claims.

- Harden vendor discovery against the reviewed GitHub Pages download lure:
  inspect bounded source trees and workflows, reject matched hosts, rank source
  and owner provenance above push recency, and hold unreachable MCP repositories.

- Add an explicit host integration catalog and an isolated-profile lifecycle
  for the reviewed Claude Code, Codex and OpenCode packages; validate Pi guard
  loading through offline RPC and keep Gemini CLI/Claude Desktop unsupported.

- Extend the private entitlement ledger with unit-checked compute credits,
  project/data eligibility and idle rates; suggest only digest-approved work
  against current account, balance, expiry and full-cost evidence.

- Preserve signed GitHub review and inline-comment evidence against an exact
  Git diff, task and author session; require an independent hub decision and
  route content-minimised feedback through owner-local attention and directed
  delivery without treating review text as authority.

- Add a read-only daily official-source vendor watch with a dated compatibility
  matrix, installed-version observations, stale-review and source-failure
  handling, and a scheduled report. New releases require real host validation
  before Synapse marks them supported.

- Add an optional, separately versioned Claude Code plugin with reversible
  profile onboarding, strict host validation, the existing MCP/claim guard
  surfaces, and owner-only token-file support for the MCP CLI.

- Participant routing now exposes price/quota freshness, source metadata, operator
  uncertainty policy, and per-candidate rejection reasons. Missing price is unknown
  rather than free; bounded estimated cost refuses an unverified quote. Routed
  orchestration retains each decision for audit. See the migration note in
  `docs/participant-routing.md`.

## [0.99.26] - 2026-09-05

- Dashboard feeds return unconfigured-store responses without starting report
  worker processes; configured-store reconstruction retains process isolation.
- Setup verification retries connections while the restarted hub opens its
  listener, retaining one readiness/replay deadline and cleaning up cancelled
  connection tasks.
- Exact history selectors isolate the verification canary before applying the
  response limit, avoiding unrelated history above the client frame budget.
- Exercise delayed CLI hub startup, durable replay behind more than 1 MiB of
  newer chat history, invalid selectors and cancellation over real connections.

## [0.99.25] - 2026-09-05

### Added

- Add a repeatable JavaScript SDK integration check against an isolated,
  authenticated Python hub, covering delivery, claim conflicts, release,
  snapshots, and reconnect.

- Add an opt-in, separately granted Fleet mirror feed and read-only Studio
  panel, with versioned bounded file inputs and no Fleet package dependency.

- Add the read-only host-session monitor: `synapse pid-monitor` renders
  same-user process identity (PID, parent, kernel start ticks, state, comm),
  tmux session and pane joins through revalidated ancestry, per-field
  opt-in working-directory and open-context-pathname evidence, coordination
  presence, waiter and claim facts, and a kernel-derived process start time
  (`started_at`, boot time plus start ticks, about one-second resolution)
  whose distance to `observed_at` is the runtime age. The dashboard serves
  the same frozen wire record at `/host-sessions.json` behind explicit
  owner-only observer grants (`--host-sessions-access-file`) and a
  `--host-sessions-context-root` selector; the cockpit adds a Host sessions
  view in five languages showing observation age and runtime separately. Every
  missing value carries an evidence status instead of being coerced to false,
  bounded scans report `partial` or `unavailable`, and no process control,
  transcript body, argv or environment is read or exposed.
- Add `synapse waker install|status|stop|resume` and the hardened
  `synapse-waker@.service` user unit for unattended exact-seat prompt delivery.
  Systemd recreates a dead bridge and watchdogs the advancing delivery loop;
  an owner-only generation-guarded configuration persists explicit
  `armed`/`inhibited` intent. Stopping a waker records the inhibit before it
  stops only that bridge, so automatic restart cannot undo an agent-requested
  malfunction stop and the provider terminal remains untouched. Persistent
  credentials are accepted only by owner-only token-file path, never embedded
  as token values.
- Add `synapse setup verification-plan|authorize-verification|verify` to the
  `synapse-setup.v1` contract. The separate, single-use transaction binds the
  original application lineage and a fresh inspection, sends one directed
  canary, requires the exact waiter's durable ACK, restarts only the authorized
  local hub PID, proves replay through a different PID, re-inspects the bound
  executable generation, preserves declared processes, and emits a redacted
  digest-bound verification receipt. Owner-only replay state stores a
  domain-separated nonce digest. Failed verification records stable evidence
  without claiming rollback or recovery.
- Add the versioned `synapse setup spec|inspect|plan|authorize|apply`
  machine-readable contract for agent-assisted host setup. The initial
  `local-single-user` profile reports
  installed package, Python, platform, executable, identity, hub, waiter, and
  optional service-manager evidence without writing files, installing services,
  restarting terminals, or accepting secrets on the command line. Its strict
  JSON Schema ships inside the wheel. Planning binds one exact inspection and
  profile specification, including its credential-free target, to canonical
  SHA-256 digests and allow-listed proposed effects. Authorization then emits a
  30–900 second envelope bound to the exact plan digest, target, unique replay
  nonce, and any exact restart PID authority. Specification, inspection, plan,
  and authorization documents remain inert; mutation requires the separate
  explicit `apply` command.
- Make the setup authorization boundary execution-ready. Inspection records
  the active user hub `MainPID`; planning uses
  ordinary confirmation for a first start and binds restart authority to that
  exact PID. Environment and identity changes without safe installed-package
  adapters are blocked. Add an owner-only SQLite lifecycle ledger that
  atomically reserves a domain-separated nonce digest, rejects cross-process
  replay, and retains separate effect and recovery receipt digests for each
  apply/recover transaction.
- Add the fail-closed `synapse setup apply` consumer for the initial Linux
  systemd-user profile. Plans bind the package, Python, Synapse executable,
  platform, and service-manager generation. The executor freshly re-inspects
  that generation and target, serializes host mutation, protects declared
  PIDs, reserves each nonce exactly once, uses only fixed-argv package-owned hub
  and waiter effects, verifies active service PIDs, emits owner-only
  digest-bound receipts, and restores prior unit bytes, modes, and service state
  after partial failure. Managed directory traversal rejects symlink leaves and
  unsafe child permissions; restoration preserves arbitrary prior unit bytes.
  Package, environment, and identity changes plus non-Linux service adapters
  remain blocked.

### Fixed

- Exclude the separate GitHub App test tree from Python source distributions,
  preserving the release wheel/sdist parity contract.
- Register setup, verification, Fleet mirror and waker exceptions in the
  common error taxonomy while preserving their historical exception bases
  and concrete setup refusal reasons. Classify errors by their frozen class
  code independently of instance-specific reasons.
- Make cockpit and concurrent CLI test processes use the selected Python
  interpreter; bound subprocess waits and clean up unfinished children.
- Align setup execution tests with the Linux/systemd-user contract and verify
  that native unsupported-host refusal leaves no ledger or receipt.
- Exercise process metadata under descriptor churn, command changes, process
  reaping and invalid kernel-input mounts without reporting partial context
  as a stable identity.

- Check the generated JSON capability inventory alongside README, rejecting
  missing, unreadable or stale machine-readable metadata without rewriting it.

- Reject process discovery time budgets outside the floating-point range with
  the documented validation error, before inspecting processes.

- Ignore directories and named pipes with rollout-like names when identifying
  host-session context; only open regular files provide context evidence.

- Align Studio snapshot request deadlines with server collection budgets,
  bound identity-queue waits and label failed refreshes stale rather than offline.

- Send the session bearer with Studio snapshots, bound requests using the
  server-derived collection budget, prevent duplicate polling loops and label
  retained data non-current.

- Bound Studio access-descriptor requests and ignore superseded completions,
  preserving newer role downgrades and recovering polling after timeouts.

- Prevent superseded Fleet mirror responses or errors from replacing a newer
  export or locked state; cancel the previous request on refresh.

- Preserve Fleet mirror task disclosures and keyboard focus across changed
  exports and pagination; use the panel status when a focused row disappears.

- Keep reachable Studio peers with unknown log lag amber instead of green,
  with separate unknown-lag counts and an explicit explanation.

- Reject comma-joined `lock --paths` values that name no existing path before
  acquiring a lease or running the wrapped command; repeat the flag per path.

- Make one `SynapseAgent.connect()` call one connection attempt that owns its
  state: readiness is cleared when the attempt starts and ends, `running` is
  re-armed, the previous close diagnostics are reset, and the attempt's
  heartbeat task is cancelled and awaited before the call returns. A
  disconnected agent no longer reports ready, a later `connect()` on the same
  agent dispatches its fresh welcome instead of exiting immediately, the mailbox
  cursor and owner lease carry over, and an overlapping `connect()` raises
  `RuntimeError` instead of racing the live listener.
- Give the JS/TS client the same lifecycle contract: `isReady` is true only
  while the current socket is open and welcomed; a hub close, transport error,
  welcome timeout or `close()` leaves the client not ready, stops the heartbeat
  and detaches the socket so the same instance can `connect()` again; callbacks
  from a superseded socket are ignored; `close()` rejects a pending `connect()`;
  a `connect()` while a socket is open or pending rejects.
- Make the workflow driver's deadline one budget over the whole run: it is checked
  before task declaration, every board reading, every assignment or retirement and
  every sleep; each hub await is bounded by the remaining budget; the sleep is
  shortened to it. An already-expired deadline posts and writes nothing, expiry
  during a reading produces no further writes, an operation cut off in flight is
  listed under `interrupted` with its board effect declared unknown, and `state`
  is `null` when no reading completed instead of an invented empty board. The
  exit code contract (`0` for an incomplete run) is unchanged and now documented.
- Refuse a `synapse git-claim --paths` value that contains a comma and names no
  existing path (for example `a.py,b.py`): it was registered as one literal path
  that no staged file could match, so the claim covered nothing while appearing to
  cover several files and the staged-claim gate could never be satisfied by it. The
  command now exits 2 with guidance to repeat `--paths` per path; a real path that
  contains a comma is still accepted when it exists.

## [0.99.24] - 2026-09-04

### Fixed

- Keep managed Codex pane bridges waiter-reachable while an already-running
  provider is blocked by an update chooser, report the pending wake and pane
  compatibility state explicitly, and coalesce later routing hints until the
  same live pane becomes safe to submit. New Synapse-managed Codex sessions
  disable provider-owned startup update prompts because package updates are
  centrally managed; existing terminals are never restarted or rewritten.
- Keep the real OpenCode 1.17.20 editor lifecycle deterministic by isolating
  its configuration and data roots, disabling automatic registry bootstrap and
  project rediscovery, and loading the audited local claim-guard plugin
  explicitly.
- Update vulnerable documentation and VS Code dependency surfaces, including
  `mkdocs-material`, `fast-uri`, `fflate`, and transitive `qs`, and advance the
  reviewed CodeQL and SBOM actions to immutable upstream commit pins.

## [0.99.23] - 2026-09-01

### Fixed

- Canonicalize direct receiver aliases before liveness, durable delivery, and
  receipt handling. Sending to a worker's base identity now reaches its live
  `-rx` endpoint instead of producing a false `no_live_receiver` verdict,
  dead-lettering the message, or replaying it under the wrong identity.
- Treat waiter-only owners as reachable seats in roster output, while excluding
  `*-presence` holders and the doctor's transient self-probe from deaf-agent
  diagnostics. Healthy agents no longer appear unavailable merely because the
  durable waiter is their only persistent connection.
- Report expected hub construction failures as concise CLI startup errors and
  close any durable stores already opened during partial initialization.
- Refuse certificate-pin serving policy at startup when the optional
  cryptography-backed certificate parser is unavailable, with the exact remedy
  reported before the hub accepts clients.

## [0.99.22] - 2026-08-31

### Fixed

- Correlate every one-shot directed CLI send with a unique `client_msg_id` and
  accept only the matching delivery receipt. A pending receipt replayed when a
  sender identity reconnects can no longer be mistaken for the verdict of its
  new message or print the old message's target as the current failure.
- Make `synapse status` prefer the current worktree's configured exact identity
  over conflicting ambient shell state, and use an agreeing
  `SYN_PROJECT`/`SYN_IDENTITY` pair outside a configured worktree. Missing or
  malformed roster/state replies now render as unavailable and carry explicit
  JSON availability flags instead of presenting unmeasured zero counts.
- Keep `synapse wait --timeout 0` alive after an established socket drops. The
  CLI now re-arms after code 3, retries temporary reconnect failures with a
  bounded delay, and still stops on takeover or identity-refusal verdicts;
  finite waits retain their single-attempt deadline.
- Require observable pane consumption before `agent-tmux` acknowledges a staged
  wake. A zero-returning Enter ignored during asynchronous Codex startup now
  preserves the single staged prompt for a later safe Enter-only retry instead
  of clearing registry state or pasting a duplicate routing prompt.

## [0.99.21] - 2026-08-27

### Added

- Add `synapse adapters mutation-status`, a read-only posture report that keeps
  provider runtime detection, inspected hook configuration, staged Git-gate
  readiness, and verified enforcement as separate facts. Its text and JSON
  output enumerate covered write tools and the remaining custom-tool, MCP,
  direct-filesystem, crash/timeout, incomplete-interception, and external-effect
  boundaries without invoking providers or changing configuration.

### Changed

- Document the existing real Ollama CLI and REST participant routes, including
  the boundary between `ollama launch codex` model routing and Codex-native
  mutation hooks. Align Codex mutation-posture residuals with current hook
  coverage: unified `exec_command` matches `Bash`, while later `write_stdin`
  calls do not repeat `PreToolUse` and tools outside the recipe matcher remain
  unmediated.

### Fixed

- Treat `user/terminal-*` as a fallback only when no plausible repository
  project is available, and make `agent-tmux` inspect the complete visible
  provider pane before submitting a staged wake. Current Codex composers whose
  prompt appears above footer rows now receive the matching Enter instead of
  leaving the routing text pending in the CLI.
- Make the hosted coverage gate compare at two-decimal precision instead of
  silently accepting a rounded value below 98%, and install the hash-locked
  gRPC capability so the existing real loopback, TLS, and mTLS A2A journeys run
  in CI rather than capability-skip. Hash-lock the Linux SQLCipher capability
  in the same dev cohort instead of installing it separately without artifact
  hashes, and build the exact hash-locked TPM 2.0 sdist without an isolated
  unpinned build environment. Python 3.12 owns the canonical coverage
  measurement while every supported Python still runs the complete real suite.

## [0.99.20] - 2026-08-26

### Fixed

- Make queued `agent-tmux` delivery at-most-once after a successful pane paste.
  The private registry now distinguishes an already staged wake prompt from an
  unpasted pending wake, so a modal second safety probe can delay Enter without
  concatenating another routing prompt into the provider composer on each retry.

## [0.99.19] - 2026-08-26

### Changed

- Let embedded hubs bind port `0` atomically and report the kernel-assigned
  address through `bound_address` and `wait_until_serving()`. The installed,
  coding-fleet, source-checkout, LLM-worker, and benchmark paths now consume
  that live address instead of reserving and releasing a guessed free port.
- Make the installed golden demo provider-honest on every public and translated
  surface. `CLAUDE` and `CODEX` are now explicitly scripted in-process
  `SynapseAgent` identities, not vendor runtimes; runtime-owned labels and the
  seven-step narration sequence are enforced by documentation contract tests.
- Remove the deferred `gitclaim`/`path_identity` and `hub`/`hub_config` import
  inversions through dependency-neutral runtime/default modules. Consolidate
  the shared Claude, Codex, Gemini, and Grok claim-hook command shell and the
  repeated JSON recipe envelope while preserving every provider's matcher,
  timeout unit, denial payload, executable form, and rendered output. Kimi's
  provider-specific TOML install lifecycle remains independent.

### Fixed

- Make the canonical Compose profile fail closed on missing owner-custody
  inputs and require token-file authentication, native TLS, and a SQLCipher
  database key without either insecure hub override. The former loopback-only
  downgrade and plaintext relay log now live only in the loudly named
  local-development profile; CI boots and probes the real secured container
  path.
- Prevent global priority and CEO broadcasts from activating interactive
  `agent-tmux` pane bridges. The messages remain durable passive inbox traffic,
  while only exact identity, role, or group targets may inject the fixed wake
  prompt into a verified idle provider pane. A real hub, tmux pane, CLI process,
  and recording provider acceptance test covers both the suppressed broadcast
  and the preserved exact-target wake.
- Restore the real JetBrains/OpenCode ACP acceptance path against current IDE
  defaults: isolate bundled and external agent registries, select the pinned
  OpenCode mode through the owning settings surface, submit from the composer,
  and verify the emitted protocol-v1 request instead of substituting a mock
  editor transport.
- Keep the MCP Registry `uvx --with` requirement exactly aligned with the
  package's audited `mcp==1.28.1` extra. The repository audit now parses both
  PEP 508 requirements and rejects stale floors, broad MCP v2 ranges, malformed
  constraints, and documentation drift.
- Clarify three operator-facing timing and identity contracts: dead WebSocket
  names can persist for the 15-second ping interval plus the 15-second pong
  timeout, bare `synapse who` connects as literal `USER` while `syn who`
  resolves the project/session identity, and multi-host signed-frame deployments
  require monitored clock synchronization inside the asymmetric skew budget.
- Withhold every service-restart command from the default release-redeploy
  checklist. Rendering a disruptive step now requires an explicitly authorised
  exact hub PID; the command rechecks that PID while holding a fail-fast
  host-local custody lock before one combined hub, presence, and waiter restart.
  Release operations now state the mandatory dogfooding gate: every new tag is
  adopted by the local hub immediately and verified through that bounded path.

## [0.99.18] - 2026-07-29

### Added

- Close a universal-receipt read-side omission for four existing durable audit
  families: content-minimized claim and guard denials, dead-letter escalation,
  and identity-pin reclaim decisions now retain their real log anchors in event
  query, dashboard, and cockpit feeds. Every declared durable `EventKind` is
  exhaustively classified as receipt-bearing or intentionally non-receipt so a new kind
  cannot silently disappear from evidence queries.
- Publish a machine-checked registry for six hostile coordination-invariant
  boundaries. It links normative guarantees to executable evidence, labels
  residual gaps as partial, and keeps both commit and release freshness gates
  red on stale generated evidence without treating ordinary coverage as proof.
- Add deterministic bounded exploration over the real claim, scope, epoch,
  version, handoff, and expiry state machine so every trace through depth four
  complements randomized property and fault-injection evidence.
- Prevent a superseded heartbeat handler from resuming after a second takeover
  and overwriting the winning `agent_sockets` entry with its stale socket.
  Exercise the fix with two independent client processes released by one
  barrier and require a stable one-owner registry bijection.
- Bind the conformance registry to existing hostile partition and restart
  evidence: contested namespaces refuse, failed rounds cannot false-heal, and
  only verified recovery clears durable suspicion.
- Expose payload-free unresolved conflict objects when the latest observed task
  snapshots from different hubs diverge. Equal snapshots converge without a
  conflict; the display remains non-authoritative and explicitly non-causal.
- Add optional content-bound causal parents to task declarations and updates.
  The observed multi-hub fold verifies the named parent event's identity,
  fingerprint, and task id, removes only proven ancestors from the conflict
  heads, and prefers a unique causal head over a clock-ahead ancestor. Missing,
  malformed, or mismatched parents remain visible and cannot suppress a
  divergent contender; unresolved heads are not mislabeled as concurrent.

### Changed

- Make accepted recall-log and finding writes apply once when the typed client
  supplies `idem_key`. A journal-backed hub commits the memory event, exact
  acknowledgement or recorded verdict, request digest, and evidence intent in
  one FULL-synchronous transaction; identical retries replay after restart and
  changed payloads fail value-free. Finding quota now publishes only after the
  event commit, so a failed append cannot consume live admission capacity.
- Extend the keyed operator-relay boundary to two-person mode. Pending approval
  and its audit now publish together through the shared mutation actor; a
  quorum-completing request atomically clears approval state, releases the
  lease, commits exact response/evidence, and publishes both live projections.
  Keys are bound to the verified federation principal so a serving-grant
  reassignment under the same sender label cannot replay the prior principal's
  verdict. Validated pending inbound audits now restore the bounded first-
  principal quorum after restart; malformed or contradictory evidence restores
  nothing. Keyed pending and completed-quorum no-op verdicts also commit their
  exact response and evidence intent, while every retry is reauthorised against
  live peer, scope, and ownership policy. The origin hub's outbound audit
  remains a separate cross-hub effect.
- Make a single-person governed operator relay apply once when it carries
  `--idem-key`: the owning hub commits the release, inbound provenance, exact
  verdict, and evidence intent together; identical retries replay only after
  fresh peer/scope/ownership authorization, while changed-payload reuse fails
  value-free. Forwarding preserves the key. The origin hub's outbound audit
  remains explicitly outside the owning hub's local transaction.
- Extend the journal-backed apply-once transaction to task-board declare,
  update, and progress writes. Identical keyed retries replay the exact response,
  changed payloads fail without mutation, keyed and unkeyed board writes share
  one serialized publication boundary, and committed release/handoff progress
  now reaches live memory even if the request task is cancelled after commit.
  The typed client and all three `synapse task` commands expose the stable retry
  key explicitly.
- Extract MCP board, state, manifest, capability-directory, and resource-template
  snapshot queries into a dedicated facade while preserving the public bridge,
  tool, resource, timeout, and correlation contracts.

### Fixed

- Finish the WebSocket close handshake for one-shot CLI query and task
  commands before cancelling their listener. Immediate successive commands
  under the same identity no longer race a stale hub name binding or
  transiently consume connection capacity during teardown.
- Bind each federated `(hub_id, seq)` identity to a canonical full-event
  fingerprint. Conflicting content now freezes the candidate view and cursor,
  durably quarantines a watched peer with payload-free evidence, blocks automatic
  reconnects, and requires an audited new-generation recovery; exact duplicates
  remain idempotent and malformed cursor batches fail before publication.
- Commit receipt-requested directed chat, receipt lifecycle state, and each
  sender notification through one durable delivery aggregate with a stable
  at-least-once outbox. Deferred receipts now survive an offline sender and
  retry on its next authenticated connection without claiming model action.

## [0.99.17] - 2026-07-29

### Fixed

- Materialize all cold durable-mailbox pending counts from one shared history
  read with indexed exact-recipient routing. The first WHO/doctor request after
  a hub restart no longer repeats a full CHAT replay for every retained identity
  or starves the WebSocket listener; watermark, role, channel, sender, and glob
  semantics remain unchanged.

## [0.99.16] - 2026-07-29

### Added

- Add measurable `first-use`, `core`, `adapters`, `governance`, `labs`, and
  `all` views to `synapse commands`, including a versioned JSON contract for
  concept count, exact journey, package extras, implicit services, and explicit
  activation/deactivation boundaries while preserving the complete CLI surface.
- Attach a container release manifest, SPDX image SBOM, checksums, and portable
  build-provenance/SBOM attestation bundles to each published release image.
- Publish and continuously validate one machine-readable effective-policy
  contract across all nine externally reachable transport families without
  replacing the immutable hub configuration API.
- Persist credential-free A2A push-delivery attempt evidence, expose it through
  authenticated task-scoped HTTP and JSON-RPC reads, and return typed success or
  terminal dead-letter results after a bounded 0.25/1-second retry schedule.
- Narrow the multi-hub task board to an explicitly non-authoritative, non-causal
  display-only LWW contract. Text and JSON surfaces expose each displayed
  winner's `(timestamp, hub_id, seq)` provenance and state that synchronized
  clocks, including NTP, are not causal proof; local claim and namespace
  authority remain separate.
- Give terminal pane bridges a distinct `<identity>-pane-rx` receiver while
  retaining `<identity>-rx` for durable mailbox arms. Shared identity parsing,
  doctor, and ready dispatch recognise both; mailbox arms now coexist with an
  active provider without receiver takeover, while redundant non-mailbox arms
  still yield.
- Fail closed when an existing tmux session belongs to another Synapse seat.
  `agent-tmux start`, `status`, and `wake` now verify the live session's stable
  `SYN_PROJECT` and `SYN_IDENTITY` environment before accepting the pane or
  injecting a wake, preventing two project identities from sharing one target.
- Bound pane-bridge truth to a live target. The bridge now uses a short wait
  interval as a liveness checkpoint, unregisters, and re-proves the tmux
  session, exact binding, and agent pane before advertising again; a vanished
  or inactive pane therefore closes the receiver without waiting for a message.
- Correct the public multi-hub serving API contract: an absent serving policy
  refuses every peer, matching the handler's existing fail-closed behavior and
  regression tests; serving requires an explicit trusted peer grant.

### Security

- Fail Linux release preflight when its Python cannot exercise memfd/procfd and
  descriptor-sealing MCP launch protections; the runtime guard now also checks
  every required `fcntl` seal primitive before entering that path.
- Prevent terminal wake bridges from approving provider modals. Pane delivery
  now requires provider-specific idle-composer evidence before and after one
  bracketed fixed-prompt paste; busy, modal, unknown, or ambiguous panes receive
  no submit key and retain a restart-safe pending wake for later delivery.
- Build the container from hash-locked build frontend, backend, and runtime
  inputs; disable build isolation and live wheel dependency resolution; and
  attest the exact immutable GHCR digest plus its generated image SBOM.

### Fixed

- Load the latest tpm2-pytss against cryptography's canonical moved Camellia
  and CFB classes, removing the impending legacy-import failure and collection
  warnings without suppressing diagnostics or pinning an obsolete crypto stack.
- Refuse commits and release builds whose generated capability inventory is
  stale, while retaining the lightweight pre-push drift check as a final
  operator guard.
- Replace the divergent fastest-safe-trial sequences with one
  regression-bound, self-contained `doctor` → golden demo path that proves
  conflict refusal, handoff, and a verified receipt before any persistent hub,
  repository hook, MCP host, or optional A2A bridge is introduced.
- Make `agent-tmux wait` start or verify its configured provider session and
  require an active agent pane before advertising `pane_bridge`, so a missing
  downstream tmux target fails closed instead of accepting unwakeable messages.
- Resolve the arm service's machine identity through a hardened-namespace-safe
  relative XDG data path, so pinned receivers present their existing proof
  instead of degrading to unsigned reconnect loops.
- Give deliberate arm disarms a dedicated successful exit status that systemd
  never restarts, covering active-provider yield, identity recovery, and name
  takeover while retaining `Restart=always` self-healing for unexpected exits.
- Keep valid A2A task transitions independent from outbound webhook outcomes:
  expected network failures no longer vanish silently or rewrite task state,
  and every retry, success, or terminal dead letter is committed separately.

## [0.99.15] - 2026-07-28

### Fixed

- Commit journal-backed keyed claim, task-update, release, handoff, checkpoint,
  guard-denial, and resource mutations atomically with their canonical request
  digest, exact replay response, event sequence range, and operation-evidence
  outbox intent. Identical retries now converge after crashes and restarts;
  changed-payload key reuse fails with a value-free idempotency conflict.
- Keep strict rejection of exponent-overflow JSON while proving bound hub
  sessions remain usable after the error; restore the complete A2A HTTP
  compatibility re-export, ledger the new platform/optional skips, and retry
  the exact JetBrains X11 `BadDrawable` disappearing-window race.
- Generate and ship the permanent `synapse arm install` user-service template
  with `Restart=always`, matching the documented contract so systemd re-arms
  the exact-identity mailbox waiter after both clean and non-zero exits.

### Security

- Bound semantic Git evidence commands to a ten-second deadline, eight MiB of
  stdout, 64 KiB of stderr, isolated child-process teardown, and a minimal
  non-interactive environment. Diff reads disable external diff and textconv,
  every read disables repository-configured filesystem monitors, source reads
  stop after the semantic parser ceiling, diagnostics strip terminal controls,
  pipe-reader failures deny partial evidence, and unsafe per-file evidence
  widens to a whole-file claim.
- Bound file-claim wording to overlapping-grant refusal, documented provider
  hook coverage, and the staged Git index gate; unsupported writers, host
  fail-open behaviour, exfiltration, and external side effects remain explicit
  residual risks rather than claimed guarantees.
- Bound both outbound A2A HTTP clients to one MiB per response, 64 JSON nesting
  levels, and 4,096 cumulative members without retaining hostile values. JSON
  exponent overflow and non-finite receipt values now fail closed; CLI and file
  receipts use strict RFC 8259 serialization, and every atomic-write setup step
  is contained behind the stable value-free receipt error boundary.
- Add `--a2a-token-file` to `a2a-serve`, `a2a-client`, and
  `a2a-interop-trace`, backed by the shared same-descriptor owner-only secret
  loader. Explicit `--a2a-token` retains precedence without opening the file;
  rejected files produce value-free diagnostics. Both outbound clients now
  refuse to send a bearer over plaintext HTTP unless the destination is a
  literal loopback IP or `--a2a-allow-insecure-http` explicitly accepts the
  cleartext risk.
- Bind outbound webhook credentials to their exact normalized origin across
  redirects. Credential-bearing 301/302/303 responses now fail closed instead
  of becoming authenticated GET requests; 307/308 preserve method, body, and
  sensitive headers only for the same scheme, canonical lowercase
  ASCII/punycode hostname, and effective port; Unicode authority spellings fail
  closed instead of relying on ambiguous IDNA mappings. Every HTTPS-to-HTTP
  redirect is refused, redirect chains are capped at five, and `Authorization`,
  `Proxy-Authorization`, `Cookie`, and `Cookie2` are recognized
  case-insensitively without logging their values.
- Enforce the A2A HTTP endpoint's advertised `Host` authority on every route,
  independently of browser Origin configuration. Requests with missing,
  malformed, ambiguous, or hostile Host values now fail `403` before
  authentication or routing; requests carrying `Origin` require an explicit
  exact `--allow-origin`, while origin-less clients remain compatible through
  the Host boundary. The CLI always derives authorities from `--endpoint-url`,
  and direct HTTP handler construction fails closed without one.
- Close the optional, default-off `a2a-serve --grpc-port` effective-policy gap:
  the CLI now composes its selected shared bearer, native TLS/mTLS files,
  concurrency ceiling, one-MiB request/response bounds, bounded JSON parser,
  finite call-deadline ceiling with cancellation of pending hub work, stable
  value-free errors, and listener cleanup across bind and start failures into
  gRPC. The custom two-method
  binding remains `partial` protocol support and the shared bearer is not
  per-client identity or a method-level ACL.

## [0.99.14] - 2026-07-26

### Fixed

- Normalize source-distribution member order, ownership, modes, and timestamps,
  plus gzip metadata, against the commit `SOURCE_DATE_EPOCH`. Trusted publish
  now builds the raw sdist outside the release payload and emits a safe,
  byte-reproducible archive without extracting untrusted member paths.
- HTTP `:subscribe` decides terminal refusal from the **final** durable
  event snapshot (not the first history event), restoring CONFLICT problem
  JSON for completed/failed tasks while keeping ordered durable replay on
  the bridge API after multi-process restart.
- Payload-key error mapping: POSIX leaf-symlink opens (ELOOP) still report
  "must not be a symlink"; Windows directory opens that surface as
  "cannot open" report "not a regular file".
- Surface taxonomy and public docs list `a2a-client`; frozen error registry
  includes `A2AClientError`; coverage/skip ledgers cover new A2A modules
  and owner-only file tests; mTLS fixture certs carry Authority Key
  Identifier for Python 3.13 OpenSSL.

### Security

- Add an operable, audited multi-hub serving-policy file with optional client-CA
  verification, and paired owner-only client identities for pinned watch, claim,
  operator-relay, and dead-letter routes. Partial identities, unpinned mTLS
  routes, unsafe files, unknown grants, and revoked peers fail closed.

- Upgrade `vitest` / `@vitest/coverage-v8` to 4.1.10 in `clients/vscode` to
  clear GHSA-mh99-v99m-4gvg (brace-expansion DoS) without a broken overrides pin.
- Bump `postcss` to 8.5.23 in `clients/js` and `clients/vscode` (Dependabot
  GHSA path-traversal on previous source-map auto-loading; patched from
  8.5.18+).
- Shell integration treats a default-shape `*/terminal-<pid>` auto identity
  as foreign when `/proc` is missing (fail-closed re-mint), instead of
  fail-open keeping a possibly layered foreign seat (the shared-session identity class).
  Provider sessions (`SYN_TMUX_PROVIDER=1`) and manual identities are
  unchanged. Applies to Bash, Zsh, and Fish hooks.
- `synapse a2a-serve` now refuses a non-loopback bind that enables
  `--bearer-auth` over plaintext HTTP (same rule as the hub bind). The bearer and
  protected A2A traffic would otherwise ride the LAN in the clear. Prefer a
  loopback bind behind a TLS-terminating reverse proxy **or** native HTTPS;
  `--insecure-off-loopback` remains the single explicit override for both the
  unauthenticated and plaintext-bearer off-loopback postures. Pure bind
  matrix lives in `a2a_bind_exposure.a2a_bind_problems`.
- `synapse a2a-serve` supports **native HTTPS** via `--tls-certfile` and
  `--tls-keyfile` (same TLSv1.2+ server context builder as the hub). When
  native TLS is active, the off-loopback plaintext-bearer refuse is cleared
  and the listen banner prints `https://…`.
- At-rest and payload key loaders (`load_key_file`, `load_payload_key`) now
  read secret bytes through `secure_path.read_owner_only_file_bytes`: open
  without following a leaf symlink, prove the owner-only floor, and read from
  the same descriptor so a second-open TOCTOU cannot swap key material under
  the handle. Windows still uses a path-based NT DACL proof (Win32 security
  APIs are path-keyed); content always comes from the held descriptor.

### Added

- Hub CLI wiring for `--multihub-serving-policy`, `--claim-peer-pin`, and
  independent `--relay-peer`/token/pin routes; direct `federation relay` can
  likewise pin the server and present a client certificate.
- Multi-hub serving policy, federation-store, and client-CA inputs now require
  owner-only descriptor custody; TLS consumes captured CA bytes without a
  second path open.

- A2A edge: `make_a2a_http_server` / `serve_a2a_http` accept an optional
  `ssl_context` and wrap the listening socket for native HTTPS.
- `synapse doctor` A2A bind-posture diagnosis (`check_a2a_bind_posture`) with
  `--a2a-bind-host`, `--a2a-bearer-auth`, `--a2a-tls`,
  `--a2a-insecure-off-loopback`, and `--a2a-endpoint-url`; also runs under
  `--a2a-policy`. Serve warns when `--endpoint-url` scheme disagrees with
  native TLS.

### Changed

- Document permanent policy: advisory Windows `cross-os` proof is the NT
  security-floor pack; full alphabetical Windows suite remains hang-prone
  and is not a required gate (Linux `ci` owns full coverage).
- Advisory CI step and `tools/report_test_taxonomy.py` publish counts of
  `docs_contract` / `real_hub` modules and e2e vs design_docs file names
  for audit honesty (no fail gate).
- Document hub warm-start reconnect storms (accept-queue / Recv-Q
  saturation after mass waiter re-arm) in deployment and
  troubleshooting guides.

## [0.99.13] - 2026-07-24

### Security

- Portable owner-only secret and private-directory floors now cover real
  Windows NT DACLs (exclusive owner ACE, fail-closed world-readable
  secrets) alongside the existing POSIX `0600` / `0700` mode floor. Key and
  payload loaders assert the owner-only floor before reading secret bytes;
  non-regular key paths (directories, unexpected types) are refused before
  DACL/read. Advisory Windows CI exercises a focused NT security-floor pack
  rather than the hang-prone full alphabetical suite; required Linux `ci`
  remains the full-coverage merge gate.

### Added

- The five-mode fleet communication workbench now follows the selected English,
  Slovak, German, Spanish, or French cockpit locale across view controls,
  filters, graph and table descriptions, selection details, evidence chains,
  and operator-response controls. Exact identities, message bodies, sequence
  numbers, delivery and response statuses, and server-authored outcome details
  remain literal evidence. The former broad fleet component is split into
  orchestration, communication projections, conversation detail, and temporal
  projection modules, with focused component and production-browser coverage.
- A complete offline French cockpit catalogue with typed key parity, URL,
  saved-preference, and browser-language resolution. The HUD and in-product
  guide expose `FR`; built-browser coverage verifies the French guide and setup
  assistant in narrow portrait and landscape layouts without accessibility
  violations. Identities, wire outcomes, flags, paths, and setup placeholders
  remain literal protocol evidence.
- A complete offline Spanish cockpit catalogue with typed key parity, URL,
  saved-preference, and browser-language resolution. The HUD and in-product
  guide expose `ES`; built-browser coverage verifies the Spanish guide and setup
  assistant in narrow portrait and landscape layouts without accessibility
  violations. Identities, wire outcomes, flags, paths, and setup placeholders
  remain literal protocol evidence.
- A content-minimized local fleet-health summary in the cockpit risk rail. It
  counts retained-log contention pairs, log-relative expired claims,
  receipt-proven dead letters and recoveries, and escalation events from the
  currently retained local event store. The projection includes retention
  boundaries but omits identities, task ids, paths, messages, notes, and
  payloads; it persists nothing and sends no telemetry.
- Advisory `cross-os` CI lane (`.github/workflows/cross-os.yml`) that runs the test
  suite on macOS (POSIX) and Windows (NT) with Python 3.12, surfacing real
  filesystem and socket semantics — path separators, permission/`O_NOFOLLOW`
  behaviour, file locking, temp-dir layout, asyncio transport differences — that
  the Linux-only `ci` matrix cannot. The Linux-only backends (SQLCipher manylinux
  wheels, TPM/PKCS#11 system libraries) are absent there, so those suites skip; the
  lane is about OS filesystem/socket behaviour. Deliberately not a required check.
- Scheduled advisory `soak` CI lane (`.github/workflows/soak.yml`, weekly +
  `workflow_dispatch`) that runs a bounded soak of the hub's waiter/liveness
  bookkeeping under sustained connect churn (`tests/test_waiter_liveness_soak.py`),
  asserting the per-identity live-socket and last-reaction maps return to baseline
  rather than growing with the reconnect count. The cycle count scales via
  `SYNAPSE_SOAK_ITERATIONS`; the ordinary suite runs a cheap default and the lane
  amplifies it. It is deliberately not a required check.
- `synapse hub --claim-peer HUB_ID=URI` (repeatable, requires `--namespace-owner`,
  with `--claim-peer-token`): the operator CLI route that configures cross-hub
  claim forwarding. A remote-owned claim with a matching route is forwarded to
  its owning hub and the verdict relayed; an owner with no route stays refused
  with the owner named (opt-in, fail-closed). The forwarding library/serving
  path already shipped — this closes the parity gap where the docs described
  forwarding as configurable but no CLI flag populated `claim_peers`.
- Normative coordination specification (`docs/coordination-spec.md`): the
  numbered invariants of the single-hub coordination core — mutual exclusion,
  epoch fencing, lease liveness, journal-before-apply, restart replay,
  crash/reconnect/partition semantics, per-verb delivery guarantees, the
  hub/federation clock model (including the signed-frame skew budget), and an
  explicit statement that two default hubs provide no cross-host mutual
  exclusion — each mapped to the executable test that pins it, plus a
  machine-checkable `RuleBasedStateMachine` model of the claim/lease/fencing
  invariants (`tests/test_coordination_spec_model.py`) and a drift guard binding
  the document to the implementation (`tests/test_coordination_spec.py`).

### Changed

- The cockpit snapshot data layer is split by responsibility behind its stable
  `snapshot` import facade. `snapshotParser` now owns defensive narrowing of
  partial or malformed hub documents, while `snapshotStore` owns authenticated
  polling, listener delivery, freshness, timers, and abort lifecycle. Snapshot
  defaults, status transitions, held-last-good behaviour, and consumer imports
  are unchanged.
- The cockpit communication library is split by responsibility while retaining
  its stable `communications` import facade. `communicationEvidence` owns
  retained chat and receipt normalisation, `communicationModel` owns the
  metadata-only fleet projection, `conversationDetail` owns the selected
  body-bearing pair timeline, and `communicationLayout` owns deterministic web
  and matrix bounds. Fleet views, filtering, semantic responses, and evidence
  limits are unchanged.
- The cockpit inspector is split by responsibility. `InspectorTabs` now owns
  only accessible tab chrome; `useInspectorNavigation` owns roving focus and
  task trace hops; `InspectorPanel` owns lazy panel routing and evidence-state
  adapters. The public props, eight panel routes, deferred chunk boundaries,
  trace prefill, and selection fallbacks are unchanged.
- The cockpit activity spine is split by responsibility. `ActivitySpine` now
  composes only the accessible canvas, lane labels, legend, and tooltip;
  `useActivitySpine` owns live-source subscription, animation, theme/resize,
  pointer, hover, and keyboard-brush lifecycle; `activitySpineCanvas` owns the
  pure 75-second pixel projection. Public props, retained-event semantics,
  reduced-motion behavior, brush controls, and selection evidence are
  unchanged.
- The cockpit signal log is split by responsibility. `SignalLog` retains the
  operator controls and composes the workspace; `useSignalLogWorkspace` owns
  live-view freezing, history scrubbing and comparison, and offline post-mortem
  lifecycle; `SignalLogRows` owns bounded flat/compact evidence rendering, raw
  payload expansion, exact navigation, and browser-side Merkle verdicts. The
  public component contract, evidence precedence, query semantics, render cap,
  and fail-closed proof language are unchanged.
- The cockpit feed lifecycle is split by responsibility. `useCockpitFeeds`
  retains the authenticated multiplexed transport and bounded polling fallback;
  slower reliability, federation, metrics, sessions, waits, and anomaly stores
  have an independent lifecycle owner. Pure frame projections now decode the
  four live channels, and a separate headline projection owns KPI deltas and
  the freshness stamp. Startup ordering, fallback timing, retained evidence,
  credential-generation isolation, and the public hook contract are unchanged.
- Non-default cockpit inspector panels now cross real production bundle
  boundaries. Fleet, topology, metrics, audit, incident, and causality load only
  when selected, with a localised accessible Suspense state; the default signal
  log and attention queue remain in the entry path. The production entry falls
  from 530.11 kB to 468.48 kB minified (151.60 kB to 137.26 kB gzip) without
  raising the chunk warning limit, and the six deferred chunks remain bounded
  between 4.27 kB and 29.19 kB minified.
- The cockpit root now delegates replay reconstruction, persisted preferences,
  transient overlays and command entry, live transition toasts, and live/replay
  panel projections to dedicated hooks. `App.tsx` is limited to authenticated
  feed/workspace composition and shell rendering. The split preserves the
  existing access, URL, replay, focus, keyboard, toast, and panel contracts and
  gives every extracted lifecycle its own full branch-tested surface.
- **Breaking (secure default flip toward 1.0):** a hub that binds off loopback
  with a connect token but over plaintext `ws://` (no native TLS) is now
  **refused at startup** instead of merely logging an advisory. The shared token
  and every coordination frame would be readable on the network path, so the
  off-loopback bind now requires native TLS (`--tls-certfile`/`--tls-keyfile`) or
  a `wss://`-terminating proxy. This joins the existing token-less and
  metrics-token refusals under the same gate. Migration: front the hub with TLS
  (or a `wss://` proxy) when exposing it off loopback; on a trusted private
  network where you accept plaintext, pass `--insecure-off-loopback` to downgrade
  the refusal to a warning (the same override that already covers the token-less
  case). Loopback binds and TLS-terminated binds are unaffected; `--paranoid` and
  `--secure` already required native WSS.
- **Breaking under `--require-acl` (secure default flip toward 1.0):** global chat
  history and cursor-based resume (`history_request` / `resume_request`) are now
  ACL-gated. A deny-by-default hub previously enforced the ACL on mutations but
  still served its **entire** chat backlog to any authenticated agent — the read
  counterpart to the channel-history membership gate was missing. They now require
  the new `recall` permission on the `history:global` target. Migration: on a
  `--require-acl` hub, add a `recall` rule (target kind `history`, pattern
  `global`) for every identity that legitimately pulls history — dashboards,
  reconnecting workers doing catch-up. Hubs without `--require-acl` (open or
  loopback) are unaffected: the recall reads stay open, matching the
  proportionate-to-exposure posture.
- **Breaking (secure default flip toward 1.0):** private-channel membership is now
  **invite-only**. Previously any authenticated agent could self-join any private
  channel by id; now the channel owner (its creator) is the sole party who may
  invite, and an agent may join only a channel it was invited to. An invite grants
  exactly one join and is consumed on join, so a member who leaves needs a fresh
  invite to return. New `synapse channel invite <id> --invitee <name>` verb,
  `CHANNEL_INVITE` wire message, and `channel_invite` client method; the verb is
  ACL-gated like the other channel verbs (`message` permission on the channel
  target). Migration: the owner must `channel invite` each member before they can
  `channel join`; self-join call sites now need an invite round-trip. Channel
  creation, leave, list, and history are unchanged.
- **Breaking (secure default flip toward 1.0):** a hub that binds **off loopback**
  with a plaintext `--db` event store is now **refused at startup**. The durable
  coordination log would otherwise sit unencrypted on a networked host's disk, so
  a disk or backup compromise leaks the whole history. Proportionate to exposure,
  mirroring the transport bind flip: a loopback / single-owner hub keeps a
  plaintext store exactly as before, and an already-encrypted store (`--db-key-file`,
  which selects the SQLCipher store) is unaffected. When the SQLCipher extra is
  absent the refusal names the install step. Migration: on an exposed hub, encrypt
  the store (`synapse encrypt-key migrate-sqlcipher` + `--db-key-file`, after
  `pip install 'synapse-channel[sqlcipher]'`), or pass the new
  `--insecure-plaintext-at-rest` to accept the risk and bind anyway. The at-rest
  override is independent of `--insecure-off-loopback`.

### Fixed

- Governed cockpit writes now separate strict outcome/local-input validation
  from authenticated POST transport and authority-preserving result mapping
  behind the unchanged `operatorActions` facade. Task, semantic-response, and
  message payloads, URLs, validation text, HTTP status semantics, and unsafe
  detail fallbacks remain unchanged.
- The local incident workbench now separates fail-closed draft persistence,
  typed evidence-cart mutation, and explicitly non-authoritative export
  generation behind the unchanged `incidentWorkspace` facade. Schema v1,
  selection/replay validation, bounds, de-duplication, storage failure handling,
  authority wording, and export filenames remain unchanged.
- Durable receipt and governed-action feeds now separate strict document
  validation from authenticated retained-cursor lifecycle behind the unchanged
  `auditFeeds` facade. HTTP polling and multiplexed live frames still share the
  same fail-closed schemas, while absence reset, last-good retention, ordering,
  de-duplication, and abort behavior remain unchanged.
- The cockpit's durable event tail now has explicit trust, projection, and
  lifecycle owners behind its unchanged import facade. Tolerant wire parsing,
  exact hub sequence/timestamp projection, current and legacy history
  bootstrap, absent/error provenance, and stop/abort behavior remain unchanged
  while each contract can evolve and fail independently.
- Overlapping dashboard live transports and snapshot reads now serialize the
  short-lived hub fetch that shares the configured dashboard identity. Browser
  access changes can no longer race two sockets under one name, trigger the
  hub's `4009 name conflict`, or lose a snapshot cycle; the hub's single-owner
  identity invariant and stable roster name remain unchanged.
- `synapse demo` now writes a genuinely self-contained static dashboard: its
  styles and completed coordination evidence are embedded in the HTML, with no
  missing CSS/JavaScript requests, live-feed dependency, or token prompt when
  the generated file is opened directly.
- `handoff` now enforces the same file-scope mutual exclusion as a direct claim:
  a transfer whose scope collides with a live claim held by an agent other than
  the recipient is refused, instead of silently leaving two different agents
  holding the same files. Surfaced by the new coordination-spec state model.
- Advisory cross-os process-group cleanup no longer treats Darwin `killpg(0)`
  `PermissionError` as a hard failure: existence probes fall back to the group
  leader's reaped state, and signal delivery can fall back to the leader when
  group signalling is refused. Cockpit shell tests await deferred inspector
  chunks after the lazy panel split.
- Local setup receipt exceptions join the frozen error taxonomy; non-exception
  setup refusal records no longer use an `*Error` class name that tripped the
  AST drift gate.
- Advisory `cross-os` job timeout raised from 30 to 90 minutes so the Windows
  full-suite cell can finish instead of being cancelled mid-pytest.
- Windows claim/timeout messages, shell path quoting (`Path.as_posix`),
  UTF-8 CLI e2e helpers, systemd notify shlex, and gitclaim runner encoding
  no longer fail closed on NT path or console code-page differences that are
  not security regressions.
- Advisory Windows cross-os install uses the universal hash-locked
  `requirements-dev.txt` (`--require-hashes`) plus editable `--no-deps`
  install (same supply-chain pattern as required `ci`), closing the Scorecard
  Pinned-Dependencies finding on unhashed `pip install` of the dev extras.
- Windows advisory lane runs a focused NT security-floor pytest pack (secure
  path, secrets, at-rest keys, claims, CLI floors, path identity) so portable
  owner-only floors stay proven without the mid-suite KeyboardInterrupt hang
  class that still affects the full alphabetical Windows suite.

## [0.99.12] - 2026-07-20

### Security

- Always install a WebSocket handshake Origin/Host guard on the core hub
  (even when metrics are disabled): browser Origins require an explicit
  concrete `--allow-origin` allow-list; Host authorities are derived from
  the loopback bind and optional `--advertised-host` (no wildcard trust);
  origin-less native clients remain compatible only through a trusted Host;
  disallowed upgrades receive a deterministic `403` before the socket
  upgrades and cannot read history.
- Persist a hash-chained, owner-only Merkle checkpoint of the durable event
  log OUTSIDE the log it attests, and verify it fail-closed before the hub
  serves: a log shorter than its checkpoint (tail truncation) or a recomputed
  prefix root that differs (log replacement) now raises `AntiRollbackError`
  at startup instead of restarting silently. Once verified, the hub anchors
  the current state as the newest chain link. `synapse merkle checkpoint`
  shows the newest link or verifies the log against it (exit 0 clean / 2
  detection, JSON verdict). This is the local anti-rollback layer only;
  external witnessing stays owner-gated and out of scope.
- Bound open-hub idle sockets and single-host connection floods by default:
  `--max-connections-per-host` now defaults to **32** (pass `0` to disable),
  and every hub — open or secured — reaps a socket that does not bind a name
  within `--auth-timeout` (close code `4012`; open hubs use reason
  `registration timeout`). Secure mode clamps the open default down to its
  stricter per-host ceiling rather than refusing `hub --secure` solely for
  inheriting the open default.
- Serve the multi-hub event log only under an operator-configured
  `MultiHubServingPolicy`: a hub with no policy now refuses every peer
  (fail-closed) instead of serving the entire log to any unauthenticated
  frame, matching the operator-relay posture. A refused peer receives an
  empty snapshot that leaks neither the log nor the grant's existence.
- Key wait edges by the waited task instead of the incumbent holder and
  resolve ownership live at cycle-check time: a claim, renewal, or handoff
  for one task can no longer erase a wait on an unrelated task, and a
  release, lease expiry, handoff, or disconnect can no longer leave a stale
  agent edge that refuses a later legitimate wait as a false-positive
  deadlock. Wait edges prune on release and on every heartbeat-driven lease
  expiry.
- Reserve the global agent names `SynapseHub`, `Synapse`, and `system`
  case-insensitively so a client cannot impersonate hub or protocol provenance.
  Registration is refused before authentication, trust-on-first-use pinning,
  takeover, or ownership-lease state changes. Project-scoped identities such as
  `PROJECT/system` remain valid; clients using a reserved global name must
  migrate to a non-reserved or project-scoped identity.
- Persist authenticated-frame nonce decisions so a journal-backed hub restart
  no longer re-opens the in-memory replay window. Optional compatibility or
  strict sequence-floor modes use the same durable boundary; configured stale
  sequences, nonce replays, sender mismatches, expired keys, and invalid domains
  fail closed.
- Bind relay-approval and live-claim quota accounting to server-derived
  principals rather than client-selected display names, closing identity-churn
  bypasses without weakening project-scoped identities.
- Bound accepted durable chat ingress before history or journal growth, using
  server-derived principal windows over event count and full normalized frame
  bytes; active buckets cannot be reset by reconnect churn.
- Journal claim and guard denials as authenticated evidence. A guard that
  cannot persist its denial remains fail-closed and does not silently turn an
  unrecorded refusal into an allow.
- Bound A2A HTTP admission and request-body reads so slow or oversized clients
  cannot occupy the bridge indefinitely.

### Added

- Board tasks carry an optional project scope and a monotonic version, with an
  `expected_version` compare-and-set guard on `ledger_task`/`ledger_task_update`
  and matching `synapse task declare --project/--expected-version` and
  `task update --project/--expected-version` flags. A re-declaration with a
  conflicting non-empty scope is refused, the guard refuses stale writers, and
  both fields journal and replay durably.
- Persistent capability registration for automated dispatch: an `advertise`
  with `persist: true` registers a project-scoped seat's card so it survives
  disconnects (24-hour refresh TTL), with `dispatchable` opt-out, a structural
  `-rx` sidecar path for wake listeners registering their seat, and additive
  `persistent`/`dispatchable` keys in the manifest. `synapse wait
  --capability-card FILE` re-registers the card on every (re)connect, so
  registration self-heals across re-arms and hub restarts.
- Opt-in ready-task dispatcher: `synapse dispatch --project P` computes a
  deterministic plan from live board/state/manifest/who snapshots, pins
  `suggested_owner` through the version compare-and-set guard, and wakes the
  seat's online identity under a stable idempotency key — exactly once, even
  across crashes, via an append-only JSONL outbox that reconciles pending
  intents on restart. A `dispatch:<project>` singleton lease serialises
  concurrent dispatchers; the dispatcher never claims real tasks, approves,
  lands, or broadcasts.
- Native Agent Evidence Format (AEF) runtime: restricted JCS canonicalization,
  integer time, versioned signature domains, Ed25519 receipt verification,
  durable replay/conflict decisions, legacy-event projection, native chained
  receipt emission, a crash-safe outbox, and hub/CLI runtime integration. The
  verifier distinguishes legacy evidence from native AEF rather than upgrading
  old guarantees by presentation.
- Durable federation partition/heal lifecycle evidence, including replay after
  restart, so a past degraded interval is queryable instead of existing only
  as transient operator state.

### Changed

- Validation documentation now reports the enforced 98% coverage floor and
  the dated 98.85% Codecov measurement separately; it no longer turns the
  badge's rounded 99% display into an unsupported "above 99%" claim.
- The release workflow now publishes the verified wheel and sdist SHA-256
  digests in the GitHub Release notes body itself (a fenced "Artifact checksums
  (SHA-256)" section), not only as the attached `SHA256SUMS` asset, so a
  consumer can confirm own-provenance straight from the release notes. The
  digests are the same ones `sha256sum --check --strict`-verified before the
  assets are attached.
- The identity-and-ACL guide now carries an end-to-end worked example for
  recovering a changed machine key through the governed pin reclaim: a
  copy-paste `identity-pin-reclaim` ACL grant, the fresh-TOFU recovery-operator
  recipe that sidesteps the bootstrap paradox, and the exact `synapse identity
  reclaim` invocation with its compare-and-swap and audit-trail guarantees.
- Cockpit and Studio bootstrap configuration is now inert JSON consumed by
  same-origin scripts; production `script-src` stays at `'self'` without an
  executable inline-script exception.
- Ordinary CLI and MCP path claims inside Git now resolve the same canonical
  worktree identity as `git-claim`, while deliberate keyless mutexes and
  genuine non-Git scopes retain their previous semantics.

### Fixed

- Keep ambient agent-tmux wakes from replacing active user work with an
  unconditional stop. The fixed payload-free prompt now gates work on the
  configured/current identity and an exact-target inbox item, ignores routine
  status and broadcast-only wakes, resumes the active user-directed task when
  there is no actionable directed work, and waits only when otherwise idle.
- Apply durable claim-family mutations atomically: provisional state remains
  private until the SQLite transaction commits, failed persistence restores
  the prior state exactly, and post-commit cleanup cannot invert durable/live
  truth. The serialized mutation actor moves guarded storage work off the event
  loop and drains in-flight work before cancellation propagates.
- Carry a bounded `client_msg_id` through live chat, retained history, durable
  replay, mailbox delivery, and receipt frames so at-least-once receivers can
  deduplicate reconnect retries without the hub silently dropping attempts.
- Reject oversized JSON integer literals as malformed frames instead of letting
  Python's integer-conversion limit escape the protocol boundary and close the
  client with an internal-error status.
- Use the supported asyncio WebSocket server API across the declared
  `websockets>=13` range, restoring real registration plus `/health` and
  `/metrics` on both the dependency floor and current releases.
- Exit `synapse listen` non-zero when the hub closes the connection instead of
  leaving a dead listener process apparently alive.
- Keep container health probes aligned with the concrete Host authority on a
  wildcard bind; both Docker's health check and the compose CI smoke use
  `ws://127.0.0.1:8876`.

## [0.99.11] - 2026-07-18

### Security

- Grade a release receipt by verification rather than by the mere presence of
  evidence. A hub-broadcast receipt built from a release frame's caller-supplied
  evidence is now `unverified`, never `supported`, so a forged release can no
  longer launder fabricated evidence — a fake digest, a "ci: green" line, an
  invented approver — into a `supported` verdict the hub relays as trust.
  `supported` is reserved for the signed verify-release path whose declared
  checks actually ran, and the capability routing-trust filter now excludes
  `unverified` and `disputed` receipts so a forgery is never read as positive
  routing evidence.
- Bound every task-lease TTL with a `MAXIMUM_TTL_SECONDS` ceiling (30 days) as
  well as the existing minimum floor. A requested or default `ttl_seconds` is
  clamped into `[MINIMUM_TTL_SECONDS, MAXIMUM_TTL_SECONDS]`, so a runaway or
  hostile `ttl_seconds=1e15` can no longer pin a task for longer than the
  process will ever run. Non-finite requests continue to fall back to the
  default TTL.
- Refuse an inbound frame whose routing or identity field (`sender`, `target`,
  `type`, `channel`) is present but not a string, instead of `str()`-coercing
  it. A list, object, bool, or number would otherwise become a plausible
  identity or route — `sender: ["a", "b"]` coerced to `"['a', 'b']"` — letting a
  client bind a type-confused name or address a target it never spelled out. A
  structured `payload` is still accepted, since an A2A task frame legitimately
  carries one.

### Fixed

- Keep `synapse who` usable when its requested subject is pinned to a retired
   machine key: the read-only query retries under a bounded identity derived
   from the current Ed25519 public key without removing or replacing the stale
   pin. A permanent `synapse arm` now returns a distinct identity-recovery
   verdict, and generated/checked-in systemd arm units use `Restart=on-failure`
   so a fail-closed `4013` stop cannot become a restart storm.
- Preserve every advisory wait edge when one agent waits on tasks held by
   several peers, so adding a later safe wait cannot erase an earlier edge and
   let a real multi-hop deadlock evade cycle detection.
- Block publication unless the exact built wheel is installed in a clean
  environment and every declared console-script wrapper loads its callable from
  that environment's site-packages tree. The gate also refuses missing, extra,
  duplicated, or target-drifted entry-point metadata.
- Report a non-UTF-8 binary frame as a clean "Malformed JSON." error instead of
  killing the hub connection with an unhandled `1011`. `loads_bounded` decodes
  bytes through `json.loads`, which raises `UnicodeDecodeError` (not
  `JSONDecodeError`) on an undecodable frame; it now honours its documented
  contract and re-raises that as `JSONDecodeError`, so every caller's decode
  guard — the hub included — covers a binary frame and the socket stays open.
- Preserve structured JSON payloads and auxiliary protocol fields in version-2
  relay-log rows instead of stringifying payloads and dropping grant metadata.
  Existing version-1 rows remain readable, and the relay benchmark now compares
  the same full envelope field set rather than counting discarded fields as a
  compression saving.
- Recover startup around malformed SQLite event rows using non-secret typed
  markers, degrade health/metrics, and fail closed on every mutation while the
  replayed state is incomplete. `synapse compact --drop-corrupt` now provides an
  explicit floor-bounded repair path and requires an owner-only archive report
  that preserves the row digest and validation reasons before deletion; a failed
  pre-delete archive write leaves the journal unchanged.
- Roll back a failed event-store append and restore SQLite
  `synchronous=NORMAL` after a rejected durable write, so an INSERT or commit
  error cannot leave later hub traffic running at the `FULL` durability mode.
- Catch a peer's malformed opening handshake in the multi-hub fetch so a failed
  federation poll surfaces as `MultiHubFetchError` and the standing
  partition-detection watch keeps polling every peer instead of the watch task
  dying silently and freezing its observations. The watch now also logs at
  `WARNING` if its loop exits on any unexpected error, and importing the agent
  client no longer calls `logging.basicConfig`, which had clamped the whole
  process's root logger to `ERROR` and swallowed those federation watch
  warnings.

## [0.99.10] - 2026-07-17

### Security

- Namespace the hub idempotency cache by the authenticated sender and message
  type, so a client can no longer suppress another agent's mutation or read back
  its cached grant by reusing an idempotency key.
- Reject a valid-JSON non-object frame at the decode boundary instead of letting
  it drop the connection with a 1011 close.
- Sanitise client-controlled sender, target, type, channel, and payload on the
  per-message log line, closing a newline log-injection vector.
- Refuse a same-size in-place rewrite in the OpenCode-adapter and Kimi-hook
  compare-before-replace file guards by verifying a SHA-256 content digest, not
  just the stat fingerprint (TOCTOU hardening).
- Refuse a foreign `SYN_IDENTITY` riding atop the generic `SYN_PROJECT=user`
  instead of silently coordinating under the shared name.

### Fixed

- `synapse send` without `--name` now uses a unique ephemeral sender, so a
  one-shot send no longer collides with a listener already connected under the
  same name.
- `synapse team` starts a single offline rule-based worker when Ollama offers no
  model, instead of spawning Ollama workers whose every reply fails with
  "connection refused"; it also verifies the hub is accepting connections before
  printing the READY banner and exits non-zero if the hub never binds.
- The release workflow resolves the release tag from the published commit rather
  than the unreliable `workflow_run.head_branch`, so a tag build publishes its
  GitHub Release automatically.
- Point `CODEOWNERS` at the relocated `core/` modules (hub, protocol, state,
  auth), and refresh the identity landing gates and canonical path-identity
  binding.
- The required OpenCode editor E2E gate now drains Emacs Agent Shell's
  post-turn ACP requests before teardown, with the transport lifecycle exercised
  through batch ERT against busy, reset, threshold-crossing output, and timeout
  branches. JetBrains selector ownership now stabilises across transient empty
  snapshots and owner-proven XID remaps from a focused selector module instead
  of the client orchestrator.
  Filtered JetBrains selectors now use lifecycle-specific geometry: readiness
  waits for a rendered result within the bounded popup height, while closure
  tracks every bounded positive height so a collapsed search shell cannot be
  mistaken for disappearance.
  An owner-proven remap with phase-invalid geometry now fails explicitly instead
  of counting toward clean closure. Ambiguous, unowned, malformed, or
  deadline-exhausted selector states remain fail-closed, and post-confirmation
  closure requires consecutive clean snapshots rather than a single raced
  absence. The required editor workflow now type-checks and executes both
  selector responsibility modules and their dedicated tests, while a structural
  contract pins the split and keeps each module below 500 lines.
- Filesystem-canonical Git claims now resolve synthetic semantic descendants
  through their physical source path without treating `.synapse-symbol` as a
  real child of a file. A backward-compatible object-relative semantic sub-scope
  makes whole-file aliases conflict with every declaration and preserves
  declaration ancestry across hard links, including links created after the
  first claim, while sibling declarations retain independent ownership.

### Changed

- Correct the `handle_chat` docstring: a channel-scoped chat is mirrored to the
  relay log and journalled with its channel tag (it is delivered only to online
  channel members and is never broadcast or kept in the public chat history).

## [0.99.9] - 2026-07-16

### Added

- `synapse demo` is now the complete five-minute Claude/Codex golden path. It
  starts a real local hub and disposable Git repository, grants separate file
  claims, deliberately proves overlap refusal and fail-closed mutation denial,
  atomically hands authority over, runs observed `unittest` and `git diff`
  checks, hashes both changed files, and releases with a supported receipt. The
  command writes machine-readable `golden-demo.json` evidence and a static
  dashboard that renders every safety milestone; `--output DIR` selects a
  persistent artifact directory.

- `synapse deliberate conclude` and `synapse deliberate verify` seal council
  deliberations into signed export packages: a canonical-JSON content
  commitment under an Ed25519 receipt, with verification that fails closed on
  any post-signing mutation. Land, audit, and research council patterns share
  one schema, including audit findings with severities and dispositions.
- Governance metrics define the measurable coordination-discipline wedge:
  `core/governance_metrics` computes four rates (unclaimed edits, ungated
  self-pushes, unattested main moves, detection latency) as a pure function
  over observed events, and the `git/attested_history` collector measures the
  unattested main-move rate on a real repository by classifying every
  first-parent main advance against the hexadecimal citations kept in an
  audit-artifact tree.

### Security

- Outbound MCP configs are now treated as process-launch policy. They default to
  owner-only single-link files outside the active repository and walk every path
  component with `O_NOFOLLOW`. Absolute executables are copied into sealed Linux
  `memfd` snapshots before spawn; configured cwd descriptors remain bound through
  the session, and optional SHA-256 pins cover the bytes that execute. The exact
  audited MCP SDK is pinned and its environment contract checked at runtime; no
  parent value is inherited unless approved. A configured finite timeout, capped
  at 3600 seconds, is the session-startup and discovery/call deadline; the pinned
  SDK then has a separate
  audited two-second graceful cleanup window before force termination. Optional
  domain-separated Ed25519 manifests bind distributed policy and signature-key
  identity to a separate owner-only trust bundle; whitespace aliases and
  duplicate public-key identities fail closed. `doctor --mcp-config` reports repository,
  signature, executable-pin, and environment posture. The MCP extra now installs
  its signature-verification dependency.
  Each server now requires an explicit outside-repository, non-group/world-writable
  cwd. Doctor warns with value-free argument positions when arguments may select
  code not covered by the command snapshot. Shebang scripts are rejected as commands
  because their interpreters escape the sealed snapshot; operators must configure a
  native interpreter command and retain the script warning until auxiliary pins exist.
  Config and trust-bundle repository overrides are reported separately, and no escape
  hatch relaxes cwd-mode checks. Startup and transport failures now produce stable,
  sanitized operational errors rather than raw exception groups; configured server
  stderr remains operator-visible. The sealed launcher is intentionally
  Linux-only (`memfd_create` + procfs) and fails closed elsewhere until an
  equivalent native descriptor backend exists.
- Owner-only token/key/public-material file readers now reject symlinks in every
  ancestor component, not only the final filename. Existing deployments that
  deliberately route such a file through a symlinked directory must configure
  its real component-wise path. The single-link inode floor is enabled only for
  outbound MCP executable-policy and trust files.
- Git-aware claims now bind human-readable paths to a versioned, client-derived
  canonical identity: strict OS-resolved worktree and filesystem paths, Git-index
  component spelling, Unicode NFC, the actual worktree case policy, and existing
  host-namespaced device/object keys. Symlink, junction, hard-link, Windows 8.3, case, and
  Unicode-equivalent aliases therefore contend without collapsing distinct
  Linux/ext4 case-sensitive paths. Unknown case policy, malformed, ambiguous, escaping, or
  display-misaligned identities fail closed before state mutation; journals,
  replay, causality, yield advice, conflict scans, provider guards, staged checks,
  Git hooks, MCP, and the TypeScript mutation client preserve the additive field.
  Legacy claims remain wire-compatible with an explicit mixed-fleet limitation.
- Provider claim hooks now cover Claude and Kimi `Bash`, Codex's intercepted
  `Bash`, Gemini `run_shell_command`, Grok `run_terminal_command`, and OpenCode
  `bash`. Because arbitrary shell text has no trustworthy declared write set,
  these calls require an editable, unambiguous whole-worktree claim; command
  text is not parsed, persisted, or forwarded by the OpenCode plugin. Codex's
  incomplete `unified_exec` interception and each host's crash/timeout behavior
  remain documented residuals, and the staged claim check remains the independent
  second gate.
- The read-only dashboard now enforces an always-on `Host`-header boundary
  against DNS rebinding. Its live JSON and audit feeds are unauthenticated on
  loopback so the browser cockpit can load, which made them a rebinding target: a
  page the operator visits could rebind its own name to the loopback address and,
  as a then-same-origin request, read coordination state cross-origin. A new
  `dashboard_host_guard` derives the exact authorities a legitimate browser
  presents — the loopback names and the bind host at the served port — and refuses
  any request whose `Host` is absent, malformed, or unlisted, before
  authentication and on both reads and writes. A deliberate LAN or reverse-proxy
  exposure adds its hostname with the new `synapse dashboard --dashboard-allow-host`
  flag.
- A2A outbound webhook delivery is now DNS-rebinding resistant. A new
  `safe_webhook_transport` resolves each target once and pins the connection to
  the validated address, so a name cannot resolve to a permitted public address
  during the check and to a loopback, private, or cloud-metadata address at
  connect time. It replaces the previous loopback/private/link-local deny list
  with a positive policy that admits only globally routable destinations —
  rejecting carrier-grade NAT, multicast, reserved, unspecified, and IPv4-mapped
  IPv6 forms as well — applies the same policy to redirect targets, preserves the
  hostname for TLS SNI and certificate verification, disables environment proxies,
  and reads the discarded response body under a fixed byte bound instead of
  unbounded.

- Directed delivery now survives shared-identity environments. Explicit
  `--name`/`--for` flags replace the ambient identity pair entirely in the
  `syn` aliases, so a seat that names itself no longer keeps waking on the
  shared ambient identity's messages; the rendered shell hooks judge an
  inherited default-shape auto identity by process lineage and re-mint a
  distinct one when it was minted outside the session, so unrelated sessions
  stop collapsing onto one `user/terminal-<id>` name; and the wake surface
  prefixes any replayed directed message older than fifteen minutes with an
  unambiguous `[replayed <age> ago]` marker, so an era-old directive can never
  present itself in the shape of a live wake.
- Exposed hubs now auto-enable bounded flood limits. When any exposure signal
  is present — an off-loopback bind, a configured token, a bridge, or more
  than one seat — `core/rate_policy` fills in safe non-zero per-agent and
  per-host rates and connection caps for limits an operator left disabled,
  preserving every explicitly configured value verbatim.
- Semantic-symbol claims are now enforced end to end: worktree- and
  branch-bound claims cover precise provider edits, the staged gate projects
  the Git index onto exact symbols, and commit and merge hooks release only
  proven committed symbols, failing closed on missing parsers, malformed
  evidence, or whole-file changes.
- A named shared-host attack regression suite pins one attacker scenario per
  defence (temp-path clobber, symlinked runtime directories, symlinked or
  loose secret files, DNS rebinding, smuggled claim paths), backed by a new
  `ensure_private_dir` same-descriptor `O_NOFOLLOW` floor that closes the
  pre-existing-directory TOCTOU on private state directories.

### Changed

- The public compatibility contract is now unambiguous across the README,
  contribution guide, stability and migration guides, public-surface
  documentation, and all translated READMEs: `0.x` does not promise backward
  compatibility across minor releases. Deliberate pre-1.0 public API or wire
  changes must update their frozen contracts and ship changelog plus migration
  notes; wire-incompatible changes bump `WIRE_PROTOCOL_VERSION`. Starting with
  `1.0.0`, breaking stable public Python API changes require a package major
  release.
- Version 2 of the OpenCode compatibility manifest binds every ACP client to
  its exact wire name and version. The real-editor gate rejects any unmatched
  or erroneous bidirectional request and treats missing lifecycle responses as
  incomplete evidence.
- Every OpenCode editor-E2E lane now gates the workflow. Pinned Zed and
  JetBrains GUI turns run through validated X11 targets under Xvfb alongside
  the required headless Neovim and Emacs clients; neither GUI failure is hidden
  by `continue-on-error`.

### Fixed

- The JetBrains lane now waits on a stable ACP lifecycle marker, proves the
  pinned plugin gate precedes both independently scheduled session-readiness
  events without inventing an order between them, and proves the validated
  project frame, selector, or a bounded, cycle-free Swing descendant owns
  keyboard focus before current-focus XTEST input and re-proves selector focus
  immediately before confirmation. Selector discovery batches
  window geometry, validates
  exact root/transient ownership and cardinality only for pinned candidates,
  filters the exact pinned agent name, and proves the original selector XID and
  every valid replacement are absent after confirmation. Empty X11 searches
  are distinguished from timeout, transport, and property-query failures so
  unclassifiable desktop state cannot masquerade as selector closure; ownership
  accepts only positive canonical hexadecimal XIDs. Selector
  evidence is phase-bounded, owner-only, non-empty, and sealed to a previously
  absent path.
  Lifecycle reads bind the baseline log device/inode and reject rotation,
  truncation, or any post-baseline event for a competing agent. The driver is
  split by responsibility across orchestration/selection, X11 transport/input,
  first-run setup, and evidence modules, each with strict typing and focused
  branch coverage. It constrains every GUI subprocess by its phase's remaining
  absolute deadline and starts the prompt deadline before composer input. The
  parent timeout accounts for both final and cleanup-fallback screenshots;
  evidence-capture failures are aggregated without skipping complete IDEA
  process-group termination, while adapter removal preserves every non-owned
  OpenCode configuration entry.
  The ACP evidence proxy rejects malformed responses before consuming their
  pending correlation, and the parent timeout is derived from every phase,
  evidence capture, cleanup, and a separate supervision margin.
- The Zed lane now writes settings and keymaps to the `config` directory owned
  by pinned Zed 1.10.3's `--user-data-dir`, uses a dedicated binding that cannot
  fall through to the built-in remote-project picker, rejects ambiguous or
  malformed X11 window searches, and accepts only the intersection of anchored
  `dev.zed.Zed` class and instance identity with the pinned project title and a
  `_NET_WM_PID` owned by the isolated process group. It requires non-empty proxy
  arguments, waits for the successful session response and initial update,
  proves the exact raw owned X11 focus before modifier-cleared current-focus
  prompt input and again before submission, applies absolute
  startup/session/prompt-input deadlines, derives
  the outer timeout from every phase and cleanup reserve, kills the complete
  driver/editor/proxy/helper group, and fails if success screenshot evidence is
  absent. Its evidence contract requires the full build-qualified ACP client
  version emitted by the hash-pinned Zed archive, rather than mistaking the
  release-only version for the wire identity. The JetBrains selector snapshot
  retries only a line-anchored canonical
  `BadWindow`/`X_GetWindowAttributes` disappearance report, at most three times;
  mixed, duplicate, persistent, or different X11 failures remain fatal.

## [0.99.8] - 2026-07-14

### Added

- A machine-readable OpenCode compatibility contract now binds 1.17.20's
  official tag commit, all twelve published CLI archive digests, five exact
  GitHub runner lanes, and every editor/plugin pin used by the real-client gate.
  A dedicated workflow re-verifies official release and tag-ref evidence,
  reports newer stable releases as advisory drift without moving the pin, and
  installs the exact Linux x64/arm64, macOS x64/arm64, and Windows x64 archives
  before a real ACP v1 initialize exchange. Extraction accepts only the exact
  regular root binary, bounds ZIP metadata and expanded tar streams, traverses
  output parents without following links, refuses existing destinations, and
  runs the binary with isolated home/temp roots plus a credential-free
  environment allowlist. It requires the pinned agent version, MCP HTTP/SSE
  capabilities, and terminal-auth metadata on every executable lane.
- `synapse doctor --a2a-policy` reports the effective A2A browser Origin/Host
  boundary — opaque `null` origins rejected, the effective allow-list, and Host
  authority binding when the list is enabled — and the claim-guard documentation
  gains a provider × fail-closed matrix.
- The multi-seat `synapse doctor` posture now surfaces a disabled or unobserved
  hub flood limiter and points operators at `synapse hub --secure` or explicit
  `--rate` / `--host-rate`.

### Changed

- The MCP surface is split into a transport bridge and a dedicated claim-actions
  module so the two responsibilities evolve independently.
- The JetBrains and Zed OpenCode editor-E2E lanes are now advisory in continuous
  integration: a headless runner has no desktop accessibility bus (AT-SPI
  `org.a11y.Bus`), so these heavy GUI IDEs cannot reach the ACP `session/new`
  handshake even under Xvfb. They run best-effort for signal (`continue-on-error`)
  without gating the workflow; the full governance contract remains enforced by
  the required, headless Neovim and Emacs lanes.

### Fixed

- The real-editor OpenCode E2E proxy now preserves the editor's original
  terminal-auth capability in evidence while adding OpenCode's pinned legacy
  opt-in only when omitted or when mapping the standard `auth.terminal` form.
  It never overrides an explicit false and accepts the returned method only when
  it contains the exact `opencode auth login` command object with a non-empty
  label. Real OpenCode 1.17.20 command-object response shapes are pinned by
  regressions; the former impossible boolean fixture is gone.

### Security

- Hub connect-token files (`--token-file`, staged claim checks, and the worktree
  auto-release hook) and the receipt-signing private key are now read through a
  shared owner-only secret floor (`O_NOFOLLOW`, mode `0600`): a group/world-
  readable, symlinked, or empty secret is refused fail-closed instead of trusted,
  and the error never contains the secret. The CLI reports a refused token file
  and exits cleanly rather than raising.
- Shell integration and the reap runtime directory no longer fall back to a
  shared world-writable `/tmp/synapse-shell`; a private cache directory
  (`XDG_CACHE_HOME` / `~/.cache`, created mode `0700`) is preferred, with a
  uid-keyed temp directory only as a last resort. Provider-tmux pidfiles follow
  the same private parent.
- The OpenCode compatibility installer hardens its auth and artifact gates,
  rejects typed non-regular ZIP members, and canonicalises an owned macOS temp
  root before extraction.

## [0.99.7] - 2026-07-14

### Added

- OpenCode's ACP editor gate now proves the governance path, not only a prompt
  round trip. Every pinned Neovim, Emacs, Zed, and JetBrains lane must discover
  `synapse_git_claim` through OpenCode's native MCP catalog, fail a write before
  ownership, acquire an exact Git/path claim, allow only the claimed write,
  release with durable evidence, and fail another write after release. The MCP
  face resolves real Git context without silently widening paths and validates
  the hub's release receipt. ACP evidence is private, content-minimised, bounded,
  request-correlated, capability/version checked, and GUI readiness is driven by
  observable session state rather than timing guesses.

- A dedicated OpenCode editor E2E workflow now launches pinned real
  CodeCompanion.nvim, Emacs Agent Shell, Zed, and JetBrains AI Assistant
  clients against OpenCode 1.17.20 and a deterministic local provider. Each
  lane fails closed unless the editor identifies itself over ACP v1, creates a
  session, sends the exact prompt, receives an `end_turn` response, and reaches
  the expected model; supply-chain hashes or exact commits pin every downloaded
  client surface. Bounded private traces retain protocol metadata and prompt
  fingerprints without prompt content.

- The `0.99.7` distribution gate now verifies the exact public PyPI wheel and
  source archive, the packaged MCP ownership marker, and the immutable official
  MCP Registry record before reporting publication. The operator flow pins and
  verifies the official publisher binary, validates `server.json`, preserves the
  owner-only authentication step, and refuses to infer registry publication from
  repository metadata or an older live version.

### Fixed

- Auto-release git hooks are now worktree-aware. Git worktrees share one hooks
  directory, so the single `post-commit`/`post-merge` hook that `synapse git-hook`
  and `synapse git-init` install fired in every linked worktree under the identity
  baked at install time — mixed-identity worktrees had to fall back to
  `--auto-release-on manual`. The hook now passes `git-release --resolve-identity`,
  which reads the `synapse.identity` / `synapse.uri` / `synapse.tokenFile` recorded
  for the committing worktree and releases that seat's own claims, using the baked
  identity only as the fallback where a worktree records none.

- The `pre-push-capability-manifest` hook no longer crashes when `git push` runs
  from a linked worktree. The manifest scan inherited the push hook's `GIT_DIR` /
  `GIT_WORK_TREE`, so `git ls-files` resolved the hook's repository instead of the
  scanned directory and produced a phantom path; the scan now strips those Git
  overrides so the `-C` directory alone decides the repository.

### Changed

- Bumped `softprops/action-gh-release` to v3.0.2 and the GitHub App development
  requirements (coverage 7.15.1, mypy 2.3.0).

## [0.99.6] - 2026-07-14

### Added

- OpenCode 1.17.20 is now a pinned Participant Fabric and IDE bridge. A
  reversible project/global adapter owns one local-stdio Synapse MCP entry and
  one fail-closed native mutation plugin; strict ownership, bounded race-aware
  file updates, token-file persistence, and uninstall preservation keep existing
  OpenCode configuration outside its scope. Exact-version headless JSONL and
  authenticated HTTP API participants, cancellation, remote attach delivery,
  and an ACP protocol-v1 handshake are covered by isolated real-process tests.
  The focused CI lane verifies the official OpenCode archive and extracted
  binary hashes before exercising adapter lifecycle, claimed/denied native
  writes, local turns, authenticated server access, and package contents.

- The experimental VS Code/Cursor client now consumes a bounded strict editor
  wire projection with version negotiation, stale-last-good state, fail-closed
  mutations, bounded reconnect/backoff, and safe identity/auth close handling.
  Claims and releases use canonical Git/workspace roots plus deterministic
  per-file task IDs, so multi-root workspaces and two files held by one identity
  remain distinct. Gutter projections require the exact canonical worktree and
  path; stale credential reads cannot restore an older configuration; switching
  hub or identity clears the previous projection; and terminal authentication or
  seat-ownership refusals wait for an operator change instead of retrying. Focused
  coverage is enforced above 95%, while a real VS Code
  Extension Development Host exercises two independent token-gated hubs,
  per-hub SecretStorage, configuration reconnects, identical relative paths in
  two real Git roots, exact claims, and exact releases. Runtime, timer, protocol,
  scope, and test-harness responsibilities
  remain split below the documented Godfile threshold.
- `synapse hub --secure` is the strict multi-seat production umbrella: it
  composes the `--team-secure` trust profile and the `--paranoid` exposed-hub
  profile, then bounds per-agent (100/s, burst 20), per-host (500/s, burst 100),
  and per-host connection (10) flood limits. Missing operator material fails
  closed before any socket binds, listing every absent input in one aggregate
  error; a stricter positive limit is preserved and a rate, burst, or
  connection cap above a preset ceiling is refused; startup prints one
  consolidated report of the composed gates, effective limits, and the controls
  the preset genuinely does not compose. It generates no credentials and enables
  no metrics surface. See [Secure mode](docs/secure-mode.md).
- `--message-auth-key-file` and `--metrics-token-file` read hub secrets from
  owner-only (`chmod 600`) files instead of argv, so a per-message HMAC key or
  metrics bearer token is not exposed in the process list. The key file carries
  one `KEY_ID:SECRET:SENDER[,SENDER...]` entry per line (`#` comments allowed)
  and merges with argv keys for rotation; an explicit `--metrics-token` wins
  over its file, mirroring `--token`/`--token-file`. The loader refuses a group-
  or world-readable file and reports problems by flag and path, never by content.

### Security

- Human-readable chat, channel, hub-query, mailbox, routing, resource-bid,
  federation-relay, peer-hub, capability-directory, outbound-MCP, workflow,
  event-query, memory-recall, accounting, acknowledgement, and Participant
  Fabric output now renders ANSI, OSC, carriage-return, newline, bidi, and other
  control characters as visible escape notation before they reach a terminal.
  Copyable operator commands shell-quote terminal-safe values, bind long-option
  values with `=`, and terminate positional options with `--`. Generated shell
  wrappers, git hooks, and systemd units use the same option boundary; custom
  shell providers must be bare command names. This closes command-substitution,
  option capture, and shell-function injection paths in setup, doctor, locks,
  federation exchange, SQLCipher guidance, claim helpers, `fleet-init`, and
  automatic waiter, provider, hook, and service-start flows.
- Headless Claude turns now disable built-in tools, ambient MCP servers, skills,
  plugins, hooks, browser integration, and customisations explicitly while also
  selecting plan permission mode. Unsupported older CLIs fail closed rather than
  accepting a bus prompt with weaker local execution policy.
- The hub rejects a non-finite (`nan`, `inf`) `--rate`, `--burst`, `--host-rate`,
  or `--host-burst` at the argument parser for every run: `nan` previously passed
  every downstream comparison and then built no limiter at all, so a hub could
  appear rate-limited while enforcing nothing. `--secure` additionally rejects a
  non-finite value and holds each burst to its own ceiling.
- The exposure guard now runs before the durable event store is constructed, so
  a refused unauthenticated non-loopback bind leaves no database file on disk.
- `SECURITY.md` distinguishes host ingress from container-network reachability:
  same-network containers reach the hub container-to-container regardless of the
  host publish flags. The shipped `docker-compose.yml` now attaches the hub to a
  dedicated single-service network so both audiences are bounded.
- The `--secure` report no longer copies the paranoid profile's
  "compose `--team-secure`" missing-hook line, which the umbrella already
  enforces; genuinely uncomposed controls (at-rest encryption, mutual TLS, …)
  stay listed.

### Documentation

- `SECURITY.md` now explains the container image bind posture that external
  audits kept re-flagging: the in-container `0.0.0.0` bind is required for
  port publishing, the exposure guard refuses startup with `InsecureBindError`
  on an unauthenticated non-loopback bind, and the shipped compose file pairs
  a loopback-only publish with a dedicated network and the explicit
  `--insecure-off-loopback` opt-out. The Dockerfile comment now states the
  refusal instead of understating it as a warning, and documentation-accuracy
  regressions pin both surfaces.
- [Secure mode](docs/secure-mode.md) documents the file-backed secret flags and
  the burst ceilings, and its production example delivers every secret from an
  owner-only file instead of expanding it into argv.

- `synapse a2a-serve --allow-origin ORIGIN` restricts browser requests to an
  opt-in allow-list of exact web origins (`scheme://host[:port]`, or `null`),
  repeatable for several. A request whose `Origin` header is not listed is
  refused `403` on every route — the public agent card included — before
  authentication; a non-browser client sends no `Origin` and is unaffected, and
  with no list configured the check is a no-op. Hardens the loopback bridge
  against DNS rebinding and drive-by browser requests.

### Fixed

- Failed headless provider turns no longer copy raw CLI stderr or process-start
  exception text into relayable or durable results. Claude, Codex, Gemini, Grok,
  Kimi, and Ollama now expose only the exit status plus a bounded safe
  classification; unknown diagnostics are withheld. Gemini's binary-health row
  also states that account entitlement was not probed, while a recognised retired
  consumer-account failure points operators to Antigravity or an eligible
  enterprise/API-key configuration.

- `synapse git-init` now stores staged-claim identity, hub URI, and the optional
  token-file path in Git's official per-worktree config. Linked worktrees can
  therefore use different exact seat identities without overwriting one another;
  migration removes the old shared values only after the current worktree is
  configured and refuses unsafe `core.worktree` / `core.bare=true` layouts with
  an explicit repair instead of guessing.

- The MCP guide now reflects the live official-registry state: SYNAPSE CHANNEL
  is active there, while a newer `server.json` remains only a prepared update
  until the immutable registry record exposes that exact version.

- Path-based claim enforcement now rejects symlink loops and broken path
  components consistently on Python 3.10–3.13 while retaining support for
  valid paths whose final file or directory does not exist yet.

## [0.99.5] - 2026-07-13

### Documentation

- The public-face slice of the README — hero, value proposition, feature wall,
  at-a-glance, layer map, install, first 60 seconds, trial path, and releases —
  now ships in eight translations under `docs/readme/` (simplified Chinese,
  Spanish, Brazilian Portuguese, Japanese, Korean, German, French, and Slovak),
  linked from a language-switcher line at the top of the main README. The
  English README stays canonical: generated blocks (capability snapshot,
  citation) exist only there, each translation ends with a pointer to the full
  English reference, and technical terms plus code identifiers stay in their
  original form. The documentation site build excludes the translated files,
  which live as GitHub-rendered pages only.

### Added

- Signed capability cards now ship as an advisory Ed25519 runtime. Separate
  owner-only card keys and explicitly agent/project-scoped trust bundles feed
  strict canonical `capability-card keygen|sign|verify` verbs plus opt-in worker
  signing and hub verification. Manifests, directories, dashboards, MCP resources,
  and Agent Cards expose explicit valid, unsigned, key/signature/expiry, replay,
  downgrade, binding, digest, and bounded-history results. Unsigned wire behaviour
  stays compatible and verification grants no authority. The bounded in-memory
  history remains the default; an opt-in owner-only SQLite store now preserves
  replay and downgrade floors across hub restarts, rejects corrupt state at startup,
  and projects runtime persistence failure as `history_unavailable`. Recovery and
  safe-reset instructions ship with it; enforced admission remains separate.

- Grok is now a fully enabled Participant Fabric provider and the fifth
  provider-native file-claim guard. Its parser is pinned to a real stable
  `grok 0.2.93` capture of native `thought` / `text` / `end` events, so
  `GROK_SCHEMA_VERIFIED` is true and `participant ask grok` no longer carries
  the stale unverified-schema refusal. The small Grok hook adapter feeds
  camelCase `PreToolUse` events through the shared provider-neutral claim
  engine and emits Grok's top-level deny JSON on exit zero for every handled
  parse, Git, state, transport, timeout, or runtime failure. The printed
  `grok-claim-hook` recipe covers `search_replace` and compatibility aliases
  without embedding tokens; public docs retain Grok's host-level fail-open and
  alternate-tool limits. `adapters install grok` writes the separate
  kebab-case `~/.grok/skills/synapse/SKILL.md` contract required by the
  installed CLI, without changing Kimi's distinct skill schema.

- The generic tmux waker's default pane detection now recognises every
  first-class provider binary out of the box: `grok` and `gemini` join
  `codex`/`kimi`/`claude`/`node` in `DEFAULT_AGENT_PANE_COMMANDS`, so an
  interactive Grok or Gemini pane is detected as a live agent without an
  explicit `agent_command` override (which continues to union any custom
  binary into the set).
- Gemini CLI becomes the seventh registered participant provider and the fourth
  file-edit claim guard. The guard speaks Gemini's native hook contract —
  `BeforeTool` event, `replace`/`write_file` tool names, `tool_input.file_path`,
  and a top-level `{"decision": "deny", "reason": …}` blocking response on exit
  zero — verified against the installed 0.47.0 bundle source, with an anchored
  `^(replace|write_file)$` matcher and a millisecond hook timeout in the printed
  `settings.json` fragment (`synapse adapters gemini-claim-hook`). The headless
  driver (`gemini -p … -o stream-json --approval-mode plan`) parses the CLI's
  `init`/`message`/`error`/`result` events, and `GEMINI_SCHEMA_VERIFIED` is true:
  the envelope was behaviourally captured from the installed binary's real
  emitter via the CLI's own `--fake-responses-non-strict` harness (only the
  model API client is substituted; no account required), with the fixture
  SHA-256-pinned. The schema gate stays wired so turns are refused again should
  a future release change the wire shape. Account-side, OAuth-personal setup
  still fails with `IneligibleTierError`; live model turns need an API key or
  an eligible account.
- Codex and Kimi now join Claude Code on provider-native, live-claim file-edit
  guards. A shared resolver canonicalises every target against its Git worktree
  and requires exact worktree, branch, path, task-state, and owner coverage;
  Codex extracts all add/update/delete/move paths from one `apply_patch`, while
  Kimi validates its `Edit|Write` path shape. New read-only recipe commands emit
  token-file-safe Codex `hooks.json` and Kimi `config.toml` fragments, and every
  handled parse, Git, state, transport, timeout, or runtime failure returns
  structured denial on exit zero. Public docs keep Codex alternate-tool and Kimi
  host-level fail-open limitations explicit rather than claiming filesystem
  isolation. The reversible adapter installer also emits valid Kimi Agent Skills
  at user scope (`kimi`, respecting `$KIMI_CODE_HOME`) or explicit project scope
  (`kimi-project`), preserving Kimi's Project-over-User precedence. Skill install
  does not touch `config.toml`; the opt-in `--with-hook` / `--install-config`
  path manages one marked hook block with bounded reads, owner and symlink checks,
  mode-preserving atomic replacement, and compare-before-write refusal.

- Studio now serves pinned, self-hosted Space Grotesk, Inter, and JetBrains
  Mono variable WOFF2 subsets from the package itself. The six Latin and Latin
  Extended files total 217,608 bytes, retain system fallbacks for other scripts,
  carry exact source hashes and OFL-1.1 provenance, and are included in the
  wheel; no browser font request leaves the dashboard origin.

- Dashboard Studio can now authenticate distinct `viewer`, `operator`, and
  `admin` browser principals from a strict owner-only
  `--dashboard-access-file`. The token-free `/dashboard-access.json`
  descriptor drives capability-filtered rendering, while every write request
  independently re-resolves its bearer and exact route capability before the
  existing rate-limit, relay, hub ACL, and audit chain. Viewer DOM and command
  search contain no write controls; operator/admin expose only the three
  shipped writes under distinct relay identities, and a live downgrade closes
  write UI, restores command-trigger focus, and announces the change. The
  dependency-free Studio shows a fail-visible role pill and remains read-only.

- Participant `ask`, `exchange`, and `convene` can now opt into bounded,
  token-file-authenticated REMANENTIA recall. The stdlib HTTP adapter binds an
  operator-supplied origin to the fixed `/recall` path, refuses redirects,
  requires HTTPS outside literal loopback IPs, caps requests, responses,
  tokens, hits, rendering, and elapsed time, and treats every current HTTP hit
  as boundary data because the response omits honesty axes. Recall stays off by
  default; the operator prompt is unchanged, recalled text is fenced as data,
  and unavailable or empty memory remains visible without failing the provider
  turn.

### Changed

- The compact relay codec, NDJSON log, byte cursor, and command normaliser now
  live inside `synapse_channel.core`, removing the kernel's sole upward import.
  The existing `synapse_channel.relay` path remains a small compatibility
  facade that re-exports the identical objects, so public imports and wire/log
  behaviour do not change.

### Fixed

- `SECURITY.md` now describes signed-capability-card history truthfully: the
  bounded in-memory default, opt-in owner-only SQLite replay/downgrade floors,
  fail-visible `history_unavailable` result, and advisory no-enforcement boundary
  match the shipped runtime. A documentation-accuracy regression pins the contract.

## [0.99.4] - 2026-07-11

### Added

- The free read-only Studio command centre now renders exact-status board
  columns from the blackboard and live claim leases. Open, claimed, working,
  input-required, blocked, and closed work remain distinct; future statuses
  fail visibly into Other, ad-hoc claims are labelled undeclared, and partial
  board snapshots disclose truncation without fabricating omitted dependencies
  as blockers. The 550-line inline command renderer is
  split into focused packaged CSS/JavaScript assets, and every untrusted task,
  event, and operator field is inserted as DOM text rather than HTML.

- A standalone, hosting-neutral Managed GitHub App package now ships under
  `integrations/github-app/`. It renders a least-privilege App manifest,
  verifies bounded HMAC-SHA256 pull-request webhooks before parsing, creates
  short-lived RS256 App credentials, scopes installation tokens, reads bounded
  open-PR file inventories through a fixed-origin no-redirect REST client,
  reuses the existing core conflict finder, and creates completed neutral
  advisory checks. The local core gains no GitHub dependency or hosted state;
  App registration, secret custody, hosting, retries, tenancy, and billing
  remain owner-gated. A dedicated Python 3.10–3.13 workflow enforces strict
  typing, 100% line/branch coverage, security/dependency scans, package build,
  and wheel-boundary inspection.

- The read-only cockpit risk panel now enriches its bounded safe-work queue
  with explainable route candidates and resource bids from the existing local
  advisory scorers. Risk and ready-task rows link to a new
  `/postmortem.json?task=ID` durable-store feed. The renderer and styles live in
  dedicated risk-panel assets, shrinking the original cockpit JS/CSS instead
  of turning either into a Godfile; no hint claims work, assigns an owner,
  reserves capacity, or grants authority.

### Security

- A weekly or manual read-only Actions-history audit now classifies the latest
  500 main-branch workflow runs and fails visibly when a failure, timeout,
  stale run, action-required run, or cancellation lacks later successful
  evidence for the same workflow. Raw and classified evidence remains attached
  to every audit. A separate SHA-pinned link workflow checks public Markdown on
  documentation changes and weekly drift, refuses private or loopback targets,
  requires TLS 1.2 or newer, and does not treat HTTP 5xx responses as healthy.

- A read-only property-based fuzz workflow now exercises the production bounded
  wire decoder and SQLite event store on a weekly or manual schedule. Separate
  Hypothesis targets cover arbitrary wire bytes, JSON round-trips, depth bombs,
  persistence across reopen, bounded cursor walks, and exact deletion with
  1,000 examples per property. Any falsifying case is promoted to a committed
  regression; the workflow is automated local evidence, not external protocol
  certification.

- Future tag releases now fail closed unless GitHub's first-party attestation
  action signs SLSA provenance for every checksum-recorded wheel, source archive,
  and SBOM before PyPI publication. The GitHub Release workflow independently
  verifies the portable Sigstore bundle against the repository, tag, source
  commit, and pinned publishing workflow before attaching the same canonical
  files and a stable `synapse-channel-vX.Y.Z-provenance.sigstore.json` asset.
  This applies beginning with the next release; it does not retroactively sign
  the already-published 0.99.3 artifacts.

### Changed

- `make install-hooks` now installs a lightweight pre-push stage alongside the
  pre-commit and commit-message hooks. It fails on stale generated capability
  counts, invalid commit-trailer history, or version-surface drift, and
  deliberately runs no pytest, coverage, or exhaustive preflight. The latter is
  reserved for explicitly requested/resource-reserved verification while CI
  owns the full suite on ordinary pushes.

- Staging Python or `pyproject.toml` now runs strict whole-tree mypy in the
  pre-commit gate instead of relying on later CI or partial-path checks. A small
  cross-platform resolver prefers the repository virtual environment, supports
  one explicit fail-closed interpreter override, and invokes mypy with fixed
  non-shell arguments. The remote pre-commit job installs the same hash-locked
  development environment before running the hook.

- Commit identity discipline is now enforced instead of relying on operator
  habit. `make install-hooks` installs a `commit-msg` gate requiring exactly
  one vendor-neutral Synapse seat suffix and the exact project authorship line;
  it also rejects forbidden self-promotional subject language. A SHA-pinned
  workflow audits every introduced commit and the complete forward-only history
  weekly, and the same audit runs in local preflight.

- Main-branch CI no longer cancels an in-progress earlier head when another
  commit lands. Every push is keyed by its immutable commit SHA and must finish
  the existing Python 3.10–3.13 matrix; pull-request and manual runs retain
  stale-run cancellation on their shared ref.

- The repository coverage gate now fails below 98% instead of 95%, raising the
  enforced minimum floor. `pyproject.toml`, the contributor guide, and the
  validation guide record the same threshold, and no existing coverage was reduced.

### Fixed

- GitHub Releases and PyPI now receive the exact same wheel and source archive
  from one tag build. The tag-bound OIDC publish workflow records the complete
  distributions and SBOM in `SHA256SUMS`, preserves them as one immutable
  Actions artifact, verifies them before upload, and never tolerates an existing
  file from a rebuilt run. Only after PyPI succeeds does the GitHub Release
  workflow consume that exact source-run artifact; it rechecks the file set and
  every SHA-256 digest, pins the source SHA and version tag, and remains safely
  rerunnable without rebuilding if GitHub release creation fails.

- The handshake-abort log filter now recognises the reconnect-storm
  signature: `ConnectionClosedError` with no close frame received or sent.
  That class subclasses `WebSocketException` rather than `ConnectionError`
  and carries no cause chain, so the live 0.99.3 hub logged four full
  `opening handshake failed` tracebacks while its clients reconnected after
  a restart. The rule is fail-narrow — a framed close (a genuine close code
  in either direction) and every other handshake error stay loggable.

## [0.99.3] - 2026-07-11

### Added

- The experimental VS Code/Cursor extension 0.3.0 now renders file and
  directory claims on every visible gutter line, with distinct own/other shapes,
  theme-specific contrast, owner hover text, and true-scope overview marks.
  Semantic `.synapse-symbol` claims follow resolved editor symbol ranges; when a
  provider cannot resolve a symbol, one explicit alert marker appears instead
  of widening the lease to the whole file. Pure range decisions and VS Code
  rendering live in separate focused modules.

- The experimental VS Code/Cursor extension can now authenticate to secured
  hubs without a token setting. `SYNAPSE: Set hub token` stores one credential
  per canonical hub URI in VS Code SecretStorage; clear deletes it. A real
  Extension Development Host test now drives wrong-token refusal, the
  SecretStorage store/read/delete path, authenticated roster presence, and a
  file claim against a disposable token-gated Python hub.

- `synapse identity reclaim` adds a deny-by-default recovery path for stale
  trust-on-first-use pins. A cryptographically bound operator needs an exact
  `identity-pin-reclaim` ACL grant, the observed key id, a reason, and a durable
  hub journal. Normal recovery waits for the target socket to disappear and
  its ownership lease TTL to lapse, or for a socket-up target to remain without
  a recent reaction or live waiter for that TTL after its liveness window;
  explicit `--break-glass` may evict any other live or still-leased holder.
  Every applied action is compare-and-swap guarded,
  write-ahead audited, broadcast without key material, and removes rather than
  silently replacing the old key. Pin-refusal diagnostics now point at this
  governed command instead of manual JSON deletion.

### Changed

- The A2A HTTP+JSON bridge now aligns its explicit 1.0 wire path with the
  official SDK/TCK: ISO 8601 UTC task timestamps, `application/json` responses,
  explicit `A2A-Version` negotiation, AIP-193 errors, task-not-found semantics
  for unknown continuation ids, context-safe non-terminal continuation, and the
  direct 1.0 inline push-config shape. Independent validation with
  `a2a-sdk==1.1.0` completes discovery/send/get/list/cancel; official TCK
  `5996b79` HTTP+JSON MUST results are 55 passed, 5 structured-response
  failures, and 175 skipped. This is partial evidence, not certification.

- Stable error taxonomy codes now drive two real boundary families instead of
  remaining metadata only. The A2A HTTP bridge maps typed validation, missing,
  conflict, quota, and store failures to 400, 404, 409, 429, and 500 without
  message matching; outbound MCP CLI commands distinguish invalid config
  (exit 2), deny-by-default access refusal (exit 3), and tool failure (exit 1).
  Existing A2A exceptions remain `ValueError` compatible.

- `synapse who` now bounds the full-roster mailbox-pending section to the 20
  largest positive counts and reports complete identity/message totals, so
  hundreds of dead test identities cannot flood normal operator output.
  `--all-mailbox-pending` (alias `--all`) restores the complete retained map;
  project filtering happens before the bound. The hub-side 512-identity
  projection and durable journal evidence are unchanged.

### Deprecated

- `synapse hub --metrics-query-token-ok` now emits a parse-time warning and is
  scheduled for removal in 0.101.0. The safe default remains unchanged; send
  metrics credentials in the `Authorization: Bearer` header instead of URLs,
  where tokens can leak into logs, histories, and proxy records.

### Fixed

- The declared runtime floor `websockets>=12.0` was false metadata:
  production modules across the client, core transport, and demo layers
  import `websockets.asyncio`, which ships since websockets 13.0, so a 12.x
  environment resolved by the old floor failed with `ModuleNotFoundError`
  on first import. Both public declarations (`pyproject.toml` and
  `requirements.txt`) now state `>=13.0` and a packaging test pins the
  floor.

- `synapse demo` and the packaged coding-fleet demo no longer print an
  `opening handshake failed` traceback on stderr during a clean first run.
  Both readiness probes opened and closed a bare TCP socket, which the hub
  logs as an aborted handshake at `ERROR` — after the probe returns, so no
  probe-scoped suppression could catch it, and the old import-time silencing
  targeted the obsolete `websockets.server` logger anyway. The probes now
  complete one real WebSocket handshake and close it cleanly: no error
  record exists to hide, neither module mutates process-wide logging at
  import, and genuine handshake errors stay visible.

- The generated `synapse-hub.service` and the checked-in deploy template no
  longer order the hub `After=default.target`. Combined with
  `WantedBy=default.target` that ordering formed a boot cycle — systemd gives
  target units an implicit `After=` on their `Wants=` dependencies — and
  systemd broke it by deleting the dependent `synapse-presence@` and
  `synapse-arm@` start jobs, so presence holders and durable wake listeners
  stayed dead after every reboot while reading `enabled`. Regression tests now
  assert that no rendered or checked-in unit installing into `default.target`
  orders itself after it.

- `EventStore.delete()` now uses one static parameterised `DELETE` statement
  through `executemany()` instead of constructing an `IN` clause. This removes
  the `B608` suppression without depending on optional SQLite JSON1 support,
  preserves iterable inputs, and reports only rows that actually existed even
  when requested sequence numbers are duplicated or missing.

- `synapse a2a-serve` now cancels and awaits tasks owned by its private agent
  event loop before stopping and closing it, so normal `Ctrl+C` shutdown no
  longer destroys live WebSocket keepalive or heartbeat tasks.

- `syn inbox` and `syn-inbox` now read the exact resolved identity by default
  and advance an identity-specific cursor. Previously they silently used the
  project-wide filter and shared project cursor, so one terminal could display
  and consume another terminal's directed messages. Broader reads now require
  the explicit `--project-wide` flag; `--name PROJ/name` selects another exact
  address, and existing `--as` aliases retain independent cursors.

- The A2A HTTP protocol helpers import on Python 3.10 again: `datetime.UTC`
  (a 3.11 alias) is replaced by `timezone.utc`, and mypy now types the whole
  tree against the 3.10 floor (`python_version = "3.10"`) so an
  above-the-floor stdlib symbol fails locally instead of only in the 3.10 CI
  job. Two tools gained the version-branch `tomllib`/`tomli` import the drift
  checker already used.

### Documentation

- The deployment exposure guide now leads with the recommended team shape —
  token **and** TLS together (native `wss://` or a TLS-terminating proxy) —
  and describes token-without-TLS as the trusted-LAN fallback that logs the
  plaintext-transport advisory.
- The docs landing page ranks client paths by evidence-bounded support tiers:
  hub + `syn` CLI are the supported core under the stability contract; the
  MCP server face is a shipped adapter whose named boundaries the contract
  freezes; the A2A bridge is validated, partial interop (official SDK
  lifecycle passes; TCK MUST run 55 passed / 5 documented gaps — evidence,
  not certification); Go/JS embed within stated boundaries; the cockpit PWA
  and VS Code extension preview stay experimental.
- The experimental VS Code/Cursor extension now has a repeatable,
  version-pinned official `vsce` packaging path, a development-only payload
  exclusion list, local VSIX installation instructions, and a CI-uploaded
  installable artifact. Its unauthenticated-loopback runtime boundary is
  unchanged and explicit.

### Security

- The VS Code/Cursor extension refuses non-loopback `ws://` connections before
  opening a socket, rejects credentials/query parameters/fragments in hub URIs,
  and presents a shared token only on the first protocol heartbeat. Remote hubs
  require trusted `wss://`; bearer values never enter settings JSON or URLs.

- The exposure guard now logs a startup advisory when a token authenticates a
  non-loopback bind over plaintext `ws://` — the token and every coordination
  frame are readable on the network path. Native WSS (`--tls-certfile`/
  `--tls-keyfile`) or a `wss://` proxy silences it, and `--paranoid` continues
  to require native WSS outright. The advisory never blocks the documented
  team-LAN posture (transport encryption *recommended* there), so existing
  deployments keep starting — loudly instead of silently.

## [0.99.2] - 2026-07-10

### Added

- `SynapseAgent` now presents the zero-config machine identity by default, so
  every verb that connects — send, listen, arm, queries, the bridges, and any
  embedding application — signs its registration with the same
  trust-on-first-use key. Previously only `arm` and `wait` signed, and arming
  a name locked its holder out of every other verb under that name (refused
  `signature missing`; the 2026-07-10 directed-delivery incident class). An
  explicit `identity_key_path` wins over the default, `machine_identity=False`
  opts a deliberately unsigned agent out, and a core-only installation
  degrades to the unsigned path with a one-time warning. The test suite runs
  on a session-isolated throwaway key.

- `synapse git-claim --diff-base` now narrows safe tracked modifications to
  function or type scopes using local tree-sitter grammars for Python,
  JavaScript/JSX, TypeScript/TSX, Rust, and Go. Canonical `.synapse-symbol`
  descendants reuse the hub's existing path ancestry rule, so separate symbols
  can coexist without a wire change while class, file, and directory claims stay
  conservative ancestors. Old and new diff sides are both mapped; incomplete,
  unsupported, unsafe, add/delete/rename, or non-textual evidence widens to the
  whole file. The optional `semantic` extra installs individual upstream grammar
  wheels with no runtime download; `tools/semantic_diff_claims.py`, path filters,
  committed-head comparisons, owner-only JSON evidence, and owning
  test/generated companions expose the same local-first decision trail.

- `synapse fleet-scorecard` now composes the existing durable causality spans,
  opt-in accounting, advisory live-claim contention, evidence-only reliability,
  and optional benchmark history into one atomic owner-only JSON bundle. With
  the optional `otel` extra it pushes the same projection to the collector's
  standard trace and metric endpoints, fails visibly on either signal, and
  keeps historical benchmark backfill outside the current-gauge claim.

- MCP-first onboarding now includes identity-safe `synapse mcp` defaults, real
  `synapse_inbox` and `synapse_status` tools, a secret-free `.mcp.json` template,
  a dedicated PyPI/registry console entry, validated official-registry metadata,
  and client-specific setup guidance for Claude Code, Codex, Cursor, and generic
  stdio hosts. The guide keeps provider wake delivery separate from MCP tool
  discovery and excludes arbitrary local shell-command locking from the adapter.

- `synapse who`, `synapse status`, and `synapse doctor` now expose a durable
  per-identity mailbox pending count. Mailbox clients acknowledge every accepted
  live or replayed directed frame; the hub validates the logical recipient,
  journals a monotonic `mailbox_watermark`, restores it after restart, and reports
  unavailability instead of a false zero without a durable store. The count is
  explicitly receiver transport state, not evidence that a model processed work.

- `synapse arm install --identity NAME [--start]` now productizes the permanent
  waiter as a focused Linux systemd user-service path. It writes only the arm
  template, enables the exact `systemd-escape` instance on request, uses mailbox
  replay plus `Restart=always`, accepts remote URIs and protected token files,
  refuses persistent raw-token exposure, reports systemd failures as nonzero,
  and gives an honest WSL recommendation outside Linux.

- The hub now detects a dark seat when an identity owns an unexpired claim or
  assigned non-terminal board task without a fresh exact-identity `-rx` waiter.
  After a bounded grace it broadcasts one machine-readable `dark_seat_alert`
  per continuous episode with affected work and the explicit permanent-arm
  remedy; recovery re-arms detection without changing work authority.

- The React cockpit now incrementally renders `/receipts.json` and
  `/operator-actions.json` in a compact Audit inspector tab. Strict typed
  parsers, monotonic sequence cursors, de-duplication, and bounded retention
  keep the two durable histories distinct; `404`, failure, empty-present, and
  stale last-good states remain explicit. The production browser harness now
  uses a real temporary event store and proves a dashboard message receipt plus
  a journalled governed operator action in the built cockpit.

- The React cockpit command palette now exposes the dashboard's governed task
  declaration and task-update routes alongside operator messaging. Focused
  forms validate task IDs, dependencies, statuses, and notes; update IDs come
  from the live board but remain explicit-entry capable. A shared strict
  `{action, status, detail, ok}` parser fails closed on malformed or
  success-shaped non-2xx responses, and the production browser gate proves a
  parent/dependent declaration plus recorded update through a real hub.

- A dedicated, path-filtered `clients-cockpit` workflow now gates the strict
  TypeScript build, full Vitest coverage thresholds, the production Vite
  bundle, and a Chromium acceptance run against a real local hub and dashboard.
  The browser gate covers wrong and correct bearer handling, authenticated
  operator messaging, lock-on-`401`, service-worker cache discipline, and
  axe-core accessibility in both themes at desktop and phone widths. Failure
  traces use only a disposable test bearer. The root CI/preflight guard also
  fails closed when the workflow loses a required gate or the npm v3 lockfile
  drifts from `package.json` or loses registry integrity metadata.

- Every domain exception now derives from
  `synapse_channel.core.errors.SynapseError` and carries a stable
  machine-readable `code`, so boundary layers (CLI, A2A bridge, MCP server,
  embedding applications) can classify failures without matching on message
  text. Each class keeps its historical built-in base through multiple
  inheritance — every pre-existing `except ValueError`/`RuntimeError`/
  `PermissionError` clause keeps catching exactly what it caught before. The
  full class-to-code map is frozen by a registry test, and an AST drift gate
  refuses any future `*Error` class that does not join the taxonomy.

- Every generated systemd user unit (hub, presence, wake listener) and its
  checked-in `deploy/*.service` template now carries a sandbox block:
  `ProtectSystem=strict` + `ProtectHome=read-only` with narrow, code-derived
  `ReadWritePaths` (`~/synapse`; clients also `~/.local/share/synapse` for the
  trust-on-first-use key), `PrivateTmp`, `NoNewPrivileges`, `UMask=0077`,
  namespace/realtime/SUID restrictions, and per-role `LimitNOFILE` (65536 hub,
  4096 listeners). One shared module owns the block, tests pin the deploy
  templates to the renderers and pin the writable roots to the real storage
  modules, and the install paths create the writable directories up front.
  Directives that fail under a user manager (`ProtectClock`,
  `ProtectKernelModules`, `PrivateDevices`, `CapabilityBoundingSet`) are
  deliberately absent and test-forbidden. Measured on a live workstation the
  block moves a service from 9.8 (UNSAFE) to 7.4 (MEDIUM) in
  `systemd-analyze security --user`.

### Changed

- Directed `synapse send` now requests a negative delivery receipt by default.
  An online socket without a recent reaction or live waiter is classified
  `no_live_recipient`, recorded as a dead letter, and returns exit `1` just like
  an offline target; the durable chat is still best-effort routed and remains
  eligible for mailbox replay. Immediate receipt audits distinguish live,
  matched, and stale recipients plus their reason. Keepalives cannot clear the
  resulting blackhole entry. `--require-recipient` still prints positive
  receipts and additionally requires a receipt from older hubs.

- Stale-recipient liveness warnings and the matching `synapse who` annotations
  are now enabled by default for a bare hub. The existing
  `--warn-stale-recipients` spelling remains accepted, while
  `--no-warn-stale-recipients` provides an explicit compatibility opt-out.
  Directed messages remain journalled and best-effort routed; consume-stale-only
  matches now receive an honest negative delivery verdict instead of being
  promoted from socket presence.

- `cli_a2a_interop` now has a direct module-owned test surface covering parser
  defaults and overrides, live endpoint-URL and host/port receipt flows through
  the production HTTP bridge, operator-file output, invalid endpoints, and
  refused connections.

- `cli_a2a_types` now has a direct module-owned runtime and strict-typing test
  surface. The tests pin every callable alias's result contract, exercise real
  async, card, bridge, and store factories, accept the production A2A defaults,
  and reject a factory returning the wrong type.

- `core.handlers.offerings` now has a direct module-owned test surface covering
  capability normalization, private malformed-offer and quota rejection,
  resource aliases, journal persistence, idempotency memory, and broadcasts
  with or without a journal.

- `core.hub_http` now has a direct module-owned test surface covering response
  construction, bearer-versus-query token precedence, opt-in authorization,
  WebSocket-path fallthrough, private rejection, and the production Prometheus
  and health payloads.

- `core.state_scopes` now has a direct module-owned test surface covering empty
  state, self and same-owner exclusions, disjoint paths and worktrees,
  whole-worktree contention, and deterministic first-conflict selection.

### Fixed

- `syn say` now refuses a flag-shaped token in the target position with a
  local, actionable usage error. Previously `syn say --name X <target> <msg>`
  swallowed `--name` as the target and failed later inside `synapse send`
  with an unrelated parse error; the refusal points at the identity flags
  (`--project`/`--id`/`--type` before the verb) and at the trailing
  pass-through convention for package flags.

- Read-only query verbs (`who`, `state`, `board`, `manifest`) no longer exit
  `0` with no output when the hub accepts the welcome and then closes the socket
  before answering — an identity-pin refusal (`4013`), an ownership-lease
  refusal (`4016`), or a takeover. The query now surfaces the close reason and
  exits `1`, so a name pinned to another machine's key (the silent sink a
  borrowed shell's ambient name produced on the 0.99.2 workstation) fails
  visibly instead of looking like an empty roster. A genuine no-reply against a
  reachable hub still exits `0`.

- Fleet-scorecard history loading now stays at the CLI feature edge instead of
  importing `benchmark.trend` upward from the coordination kernel. Core accepts
  a minimal structural benchmark-run contract and preserves the existing JSON
  and metric shapes, restoring the package-decomposition boundary without an
  allowlist exception.

- Public security, protocol, glossary, staged-profile documentation, and the
  paranoid operator checklist now distinguish shipped opt-in controls from the
  remaining operator and external validation work. The evidence map pins the
  live team-secure, paranoid, identity/ACL, message-auth, signed-event/mTLS,
  federation, encryption, private-channel, and trust-graph boundaries.
  Federation lifecycle clocks are described as POSIX epoch time, and
  wire-version documentation now reflects the shipped version-2
  negotiate-down-and-warn path.

- The built React cockpit can now unlock a read-gated dashboard without putting
  its bearer in a URL. The server permits only files accepted by the existing
  cockpit-dist containment and content-type validator to load before read
  authentication; every live feed, history/proof/causality request, and
  operator write uses one authenticated fetch adapter. The bearer lives only
  in the tab's `sessionStorage`; a `401` clears it and removes the whole live
  presentation before the unlock veil returns. The service worker bypasses
  every credential-bearing request and caches only the token-free shell. The
  production build also keeps fonts as same-origin assets instead of
  CSP-blocked `data:` URLs. Loopback read-only and loopback operator dashboards
  retain their existing open-read posture. The 634-line React app shell was
  reduced below 500 lines by extracting the auth-bound feed lifecycle instead
  of growing a godfile.

### Documentation

- `ARCHITECTURE.md` is rewritten to describe the shipped system instead of the
  early prototype: the real module families, the default-on ownership keystone
  (ambient-identity refusal, hub-authoritative ownership lease, trust-on-first-use
  key pinning), the conflict-free multi-hub merge slice with its
  authority-never-merges boundary, and the stated scale ceiling. The previous
  revision still claimed the package had no CRDT slice and no cryptographic
  agent identity, which the 0.98–0.99 tree contradicts (external audit finding,
  2026-07-10).

## [0.99.1] - 2026-07-10

### Fixed

- **A core-only install could not arm a waiter on 0.99.0.** The machine
  identity provisioning called the Ed25519 primitives unconditionally, so
  `synapse wait`/`arm` crashed with `ModuleNotFoundError: cryptography` on
  any environment holding only the core dependency (`websockets`) — the
  optional `cryptography` package was never a hard requirement. Provisioning
  now degrades to an unsigned registration exactly as every pre-0.99 client
  behaved, and a hub without `cryptography` admits signed registrations
  unverified with a single actionable warning (`pip install
  synapse-channel[encryption]`) instead of refusing or crashing the frame
  handler. Trust-on-first-use pinning remains fully active wherever
  `cryptography` is installed. Regression tests pin the core-only arm path,
  both degradation branches, and the hub-side warning.

## [0.99.0] - 2026-07-10

### Added

- **Zero-config trust-on-first-use identity** (identity-ownership keystone). The
  first command that connects auto-provisions one Ed25519 keypair for the
  whole machine under `$XDG_DATA_HOME/synapse/identity/` (owner-only,
  exclusive-create, race-safe); the production waiter signs its registration
  with it and carries the public half in a new additive `identity_public_key`
  registration field. A hub running the default loopback posture verifies the
  self-contained proof with the same signed-event primitives the operator
  bundle uses (freshness, replay, sender binding) and **pins** the name to
  the key on first valid use — durably (`synapse hub --identity-pins`,
  default `~/synapse/identity-pins.json`; empty string keeps pins in
  memory). From then on the name binds only to a connection proving
  possession of the pinned key, across reconnects and hub restarts: a
  different key or a missing signature is refused with close code `4013`
  (`identity pin mismatch`) and a recovery path naming the pin file. Names
  that never sign keep classic first-come semantics, so no existing client
  is locked out, and `--require-identity-binding` still takes precedence
  with its operator-bundle semantics unchanged. The waiter yields (exit `4`)
  on an identity refusal instead of retrying. Provisioning is best-effort: a
  read-only home degrades to an unsigned connection, never a startup
  failure. The `4013` close code is now shared between the capacity refusal
  and identity refusals — clients disambiguate on the reason text
  (`is_identity_refused_close`).

- **Hub-authoritative name-ownership lease** (identity-ownership keystone). A name
  now has exactly one owner across reconnects, not merely per socket: a
  registration that declares `lease: true` on a free name is granted an opaque
  `owner_lease` token in a directed `lease_granted` frame (the hub keeps only
  a SHA-256 digest), and while the lease is live any claim on that name must
  present the token or it is refused with the new close code `4016`
  (`name owned`) — the `takeover` flag does not override it. A claim that
  presents the token still crosses the takeover damping, so the oscillation
  quarantine holds for lease holders too. The lease survives the holder's
  disconnect for `--lease-offline-ttl` seconds (default 3600, `synapse hub`
  flag / `SynapseHub(lease_offline_ttl=…)` / `TakeoverDamping`), then the name
  self-heals to first-come-first-owned, so a lost token file is a bounded
  wait, never a bricked name. The production waiter opts in end to end:
  `synapse wait`/`arm` persist the granted token per connect name under
  `~/synapse/owner-lease/` (atomic, `0600`) and present it on every re-arm, so
  a re-arm re-takes its own `-rx` identity and a stranger cannot squat the
  waiter in the gap — closing the squatting half of the 2026-07-10 identity
  incident class. A refusal is a *yield* verdict for the waiter (exit `4`,
  actionable message), not a retry. `SynapseAgent` exposes the same opt-in
  (`request_lease`/`owner_lease`/`on_lease_granted`) for any embedder;
  ephemeral one-shot verbs stay classic until the zero-config TOFU keypair
  covers every verb uniformly. Fully additive on the wire: a pre-lease
  hub ignores the fields and a pre-lease client is never locked out of its
  own names.

### Changed

- **Ambient `$SYN_IDENTITY` is never a silent identity source** (identity-ownership
  keystone). It is honoured only when `$SYN_PROJECT` is also set and
  agrees with its project segment — the pair the shell hook exports together
  is the opt-in. An unqualified `syn` command in a shell carrying a lone or
  disagreeing `SYN_IDENTITY` (the borrowed-shell signature behind the
  2026-07-10 directed-delivery incident) now proceeds as the local identity
  and says so on stderr, or refuses (exit 2) when the local fallback also
  looks accidental; `syn name` reports the dropped ambient identity on an
  `ambient:` line. Behaviour change for shells that exported only
  `SYN_IDENTITY`: set `SYN_PROJECT` alongside it (what
  `synapse install-shell-hook` already does) or pass `--project`/`--id`.
  Pinned end to end against a live hub: the production `syn say` path in a
  poisoned shell authors as the local project, never as the borrowed name.

- The free tier now carries the ecosystem's standard donation surface: a
  low-key coffee line (Buy Me a Coffee, GitHub Sponsors, PayPal) with the
  canonical branded QR code under `assets/bmc_qr.png`, the BTC/ETH/LTC
  donation addresses and the TWINT link published at anulum.li, and
  `buy_me_a_coffee: anulum` joins `.github/FUNDING.yml` so the repository
  Sponsor button offers it too. Free tier only — paid surfaces stay
  donation-free.
- The footer logos render at one shared height (aspect ratios preserved)
  instead of one shared width, which had drawn them visibly unequal.
- README readability: the dense prose runs — the `syn` command ergonomics,
  the discovery/advisory-routing surfaces, the A2A bridge description, and
  the eleven security/governance profile paragraphs — are restructured into
  scannable tables, with the profile statuses corrected against the current
  design docs (identity+ACL: implemented in shadow mode with opt-in
  enforcement; policy engine: first tranche implemented, advisory; signed
  events + mTLS: runtime primitives shipped). New section: *Beyond one
  machine — SYNAPSE CHANNEL Fleet*, a factual description and topology map
  of the commercial multi-machine tier, cross-linked from the
  single-machine limitation and the licensing section.

## [0.98.27] - 2026-07-10

### Fixed

- Takeover is now atomic from every other session's point of view: the hub
  rebinds the name to the new socket *before* the eviction close handshake
  awaits (swap-then-close). Previously the identity→socket map kept pointing
  at the dying socket across that await, so a directed message racing the
  takeover could be sent to the evicted socket (and lost), and two takeovers
  racing the same name could each "evict" the same stale owner and co-bind
  two live sockets to one identity. Pinned against a live hub: a probe one
  scheduler step into the eviction sees the new owner, and racing takeovers
  end with exactly one bound survivor that receives directed mail.

### Added

- A coverage-exclusion ledger gate: every `pragma: no cover` in `src/` (49,
  audited — Protocol bodies, optional-dependency import guards, typing-only
  imports, entry points, environment-defensive branches) and every
  conditional test skip (32 — platform guards, optional-dependency guards,
  operator-triggered real provider smokes; zero unconditional skips, zero
  xfails) is now enumerated with a justification class in
  `tests/test_coverage_exclusion_ledger.py`, and the suite fails the moment
  the tree and the ledger disagree — exclusion counts can never drift
  silently in either direction again.

### Changed

- The vanished-recipient branches of the hub's directed send
  (`send_to_agent`: recipient with no live socket; socket that died before
  the hub pruned its binding) are now pinned by real tests — an actually
  closed server-side connection and a genuinely empty registry — instead of
  being excluded from coverage as "unreachable"; a channel member that
  disconnects mid fan-out reaches the first branch through public routing.
  Both misses report `False` to the caller, never raise.
- The legacy broad project-scoped arm detector
  (`legacy_project_scoped_terminal_sidecar`) now lives once in
  `waiter_identity` — the module that owns the ``-rx`` sidecar naming
  convention — instead of as two byte-identical private copies inside
  `arm` and `wait` dispatch. No behaviour change; both commands refuse
  the legacy shape exactly as before.

## [0.98.26] - 2026-07-10

### Added

- The persistent waiter states its binding out loud: the first line of
  every arm names exactly whose messages it wakes on
  (``waiting for messages to <identity>``), and when the session
  environment carries a DIFFERENT ``SYN_IDENTITY`` a second line says so
  explicitly — ambient env never overrides an explicit name, and the
  mismatch (the classic sign of arming from a borrowed shell) is now
  visible immediately instead of after a night of missed messages.

### Fixed

- Mailbox surfacing: a directed message is now either surfaced to the
  operator or stays pending — never silently consumed. A wake prints
  EVERY frame collected in its window (a replay burst previously printed
  only the last frame while the persisted cursor advanced past the whole
  backlog), the persisted resume point covers exactly the surfaced
  frames, and the mailbox cursor/ack no longer advances past a frame the
  wake filter refuses (`SynapseAgent` gains an optional
  ``mailbox_advance`` gate wired to the waiter's own wake predicate).
  Pinned end to end against a live hub with a durable journal, including
  the incident-shaped two-drain regression.
- Waiter identity binding: the ``SYN_TMUX_PROVIDER`` session marker now
  suppresses a passive arm/wait ONLY for the session's own
  ``$SYN_IDENTITY`` — an explicitly named waiter for a different seat is
  never yielded away. Previously any live provider session made every
  explicit ``syn-wait --name <other-seat>`` refuse to arm, so directed
  messages to that seat were lost from the live path while broadcasts
  kept flowing (P0, found live on the coordination fleet 2026-07-10).
  A dedicated regression surface pins the contract end to end against a
  live hub: explicit ``--name``/``--for`` beats ambient environment, the
  ambient identity's own arm still yields to its provider, and a foreign
  provider pidfile or corrupt pidfile never suppresses an explicit arm.
- Federation store durability: the peering store is now written atomically —
  to an owner-only sibling temporary file that is fsynced, renamed into place,
  then followed by a parent-directory fsync — so a power loss can neither leave
  a torn or partial policy behind nor lose a completed write. Loading validates
  every field deny-by-default (store version, record shape, provenance types,
  duplicate domain ids) and raises rather than admitting a partial or ambiguous
  policy, so a malformed store can never silently authorise or drop a peering.
- Identity resolution no longer splits a session across two projects: a
  ``$SYN_IDENTITY`` whose project segment disagrees with an explicit
  ``$SYN_PROJECT`` (the borrowed-shell signature of the directed-delivery
  incident) is no longer taken verbatim as the identity — since it did not
  supply the project, the identity falls back to the resolved bare project, so
  identity-scoped and project-scoped verbs always follow the same name.

## [0.98.25] - 2026-07-10

### Changed

- Split the `encrypt-key` CLI by domain: hardware-backed wrapping
  (`cli_encrypt_key_hardware` — PKCS#11/TPM 2.0/cloud HSM), threshold
  escrow (`cli_encrypt_key_escrow`), attestation gating
  (`cli_encrypt_key_attest`), and the at-rest profile lifecycle incl.
  SQLCipher (`cli_encrypt_key_profile`); `cli_encrypt_key` keeps the
  local key-file commands and composes the family under the same
  subparser group. Command surface, registration order, and every
  message unchanged; the test surface splits along the same lines.

- Decompose the dashboard HTTP handler: read-side feed serving moved to
  `dashboard_feed_serving` (pure `FeedResponse` values, the shared
  honest-absence/fail-visible store posture factored into one place) and
  the operator write-path validation/relay dispatch to
  `dashboard_operator_writes`; the handler keeps only routing, auth, and
  response plumbing. Behaviour-preserving — every route, status code, and
  message byte-identical; both new modules carry dedicated test surfaces
  at 100% line+branch.

## [0.98.24] - 2026-07-09

### Release integrity

- The 0.98.23 notes described the Cloud HSM / KMS KEK backend, threshold
  escrow, hardware attestation gate, `synapse sqlcipher rekey`/`migrate`, and
  the Studio operator-actions panel, but the 0.98.23 tag predates those
  commits — they ship in this release.

### Added

- Pinned-TLS multi-hub pull: `synapse multihub follow --pin sha256:<hex>` and
  `core.multihub_transport.pinned_connector` accept a self-signed or private-CA
  `wss://` peer by live certificate pin, mirroring the `federation fetch --pin`
  ceremony; a mismatch or plaintext URI fails the pull closed with the cursor
  unadvanced. Shared client-pin primitives live in `core.tls`
  (`pin_trust_client_context`, `live_peer_certificate_pin`).
- `synapse hub --multihub-watch-pin PEER=sha256:<hex>` (repeatable): the
  standing watch pulls a pinned self-signed `wss://` peer through the same
  pinned connector; a pin naming an unwatched peer is refused at startup.
- `--observed-pin HUB=sha256:<hex>` (repeatable) on `synapse who`, `state`,
  `status`, and `dashboard`: advisory observed-peer pulls accept a self-signed
  `wss://` peer by certificate pin; a pin naming an unfetched hub is refused.

### Changed

- CI installs `sqlcipher3-binary` in the test matrix so the SQLCipher at-rest
  suite runs instead of skipping.
- Dashboard HTML rendering extracted from the server module into
  `dashboard_render.py` (one escape helper, per-section renderers, cockpit
  hand-off); `dashboard.py` keeps the snapshot model, HTTP handler, and server.

### Fixed

- Remaining ad-hoc numeric coercions on untrusted fields moved to
  `safe_int`/`safe_float` with each site's fallback semantics preserved: A2A
  task-timeout sweep and store retention stamps (a hostile `updatedAt` mapping,
  a JSON integer too large for a double, or NaN no longer crashes the sweep or
  poisons retention ordering), replay claim reconstruction `epoch`/`version`,
  adaptive-TTL claim timestamps, lease-table rendering, and the relay resource
  `capacity` (now failing with the command's `ValueError` contract instead of a
  raw `OverflowError`/`TypeError`).

## [0.98.23] - 2026-07-09

### Added

- Cloud HSM / cloud KMS KEK backend for at-rest wrapped keys
  (`synapse encrypt-key generate-wrapped-cloud-hsm`): `local-aes-kw` master-key
  file for offline use and `aws-kms` via optional `boto3`
  (`synapse-channel[cloud-hsm]`). Same envelope format as passphrase / PKCS#11 /
  TPM2 backends.
- Threshold (Shamir GF(2^8)) key escrow and recovery:
  `synapse encrypt-key escrow-split` / `escrow-recover` — split a raw 32-byte
  data key into n shares with threshold k; recover writes a new owner-only key
  file (never a bypass).
- Hardware attestation gate for at-rest trust decisions:
  `synapse encrypt-key attest-policy-create` / `attest-create` / `attest-verify`
  (HMAC-SHA256 software path; `tpm2-quote` algorithm tag for TPM-oriented
  policies). Fail-closed PCR + signature checks before operators trust a host.
- `synapse sqlcipher rekey` / `synapse sqlcipher migrate` — top-level SQLCipher
  maintenance (``PRAGMA rekey`` page rotation and plaintext→encrypted copy);
  aliases the existing encrypt-key sqlcipher ops for operator discoverability.
- Studio command centre **operator actions** panel polls
  `/operator-actions.json` (governed relay history); dashboard startup prints
  the operator-actions and sessions feed URLs when `--feeds-db` is set.

### Documentation

- README documents SQLCipher as a first-class at-rest feature: install extra,
  hub `--db-key-file`, migrate/rekey, analysis/doctor readers, complementary
  whole-file AES-GCM envelopes, and honest limits (replaces “planned” wording).
  Scrypt cost flags (`--scrypt-n`/`--scrypt-r`/`--scrypt-p`) called out for
  passphrase key generation.

### Additional features

- SQLCipher `--db-key-file` on `reliability` and `workflow contention`
  (core `run_reliability_report` / `run_yield_advice` already accepted
  `key_file`; CLIs now pass it through).
- SQLCipher key material for multihub offline observe and MCP store joins:
  `multihub observe --db-key-file`, MCP `event_store_key_file` on
  `synapse_route_task` / `synapse_memory_recall` (bridge + registration).
- SQLCipher `--db-key-file` on session metrics and semantic routing store
  joins: `participant costs`, `route-task --event-store`, dashboard sessions
  feed (via `--feeds-db-key-file` context), and core
  `run_session_metric_report` / `read_observed_capability_index`.
- SQLCipher `--db-key-file` on multi-seat operator store readers: `approval
  status`, `trust-graph`, `ttl-advice`, `cross-repo` (with `--db`), and
  `sandbox run --attest` (core `run_*` / `_attest_run` accept `key_file`).
- SQLCipher `--db-key-file` on remaining analysis CLIs: `causality` (including
  otel/health/contention; federated peers share the same key file when set),
  `accounting report`, `memory-recall`, `debug`, and `reproduce` (core
  `run_*` / `read_memory_recall` / `load_task_for_seq` accept `key_file`).

## [0.98.22] - 2026-07-09

### Changed

- Multi-seat golden path default closeout is evidence-gated release:
  `synapse verify-release` → receipt → `synapse release --receipt` (quickstart
  step 6 + recipes section). Bare release remains for emergency drops only.
- Dashboard front door is the Studio command centre: `GET /` and
  `/studio/command` serve the same hub-independent shell; the pre-Studio hub
  HTML moves to `/classic`. CLI startup prints Studio URLs first. Quick start
  gains a multi-seat golden path ending in Studio.

### Added

- SQLCipher `--db-key-file` on analysis CLIs: `event-query`,
  `postmortem`, `merkle root`/`prove` (core run_* accept `key_file`).
- `synapse a2a-interop-trace`: independent stdlib HTTP client against a live
  A2A bridge (discovery + message:send + GET task) with structured receipt;
  Independent interoperability matrix row is now `partial`.
- SQLCipher key for store readers: `ingest`/`compact --db-key-file`,
  dashboard `--feeds-db-key-file` (store-backed feeds + reliability).
- SQLCipher `encrypt-key rekey-sqlcipher` (in-place PRAGMA rekey) and
  `synapse doctor --db-key-file` check that the encrypted event store opens.
- SQLCipher live event store: optional `synapse-channel[sqlcipher]` extra
  (`sqlcipher3-binary==0.6.0`), `EventStore(..., key_file=)` / `key=`,
  `synapse hub --db-key-file`, and offline
  `synapse encrypt-key migrate-sqlcipher` for plaintext→encrypted migration.
  Page-level encryption for main DB + WAL; stock install stays dependency-free.
- Studio `observed_fleet` section on `/studio.json`: multi-hub / FLEET advisory
  peer health (reachable, lagging, unreachable) from dashboard
  `observed_peers`. Command centre shows a peers headline and panel.
- `synapse doctor` multi-seat trust checklist: `--multi-seat`,
  `--identity-trust`, and `--role-grants` feed `check_multi_seat_posture`
  (token + trust + role materials → `--team-secure` remedy). Auto-detects a
  multi-seat roster. New `deaf-agents` check warns when live agents lack a
  matching `-rx` waiter.
- ACL permission verbs `mailbox` and `role-claim`: a policy can grant mailbox
  backlog replay for a non-self/non-`-rx` monitor (target kind `agent`) and
  authorise heartbeat role bindings alongside the role-grant store (target kind
  `role`). Wired into `_mailbox_recipient` and `permitted_role_claims`. See
  `docs/identity-and-acl.md`.
- `synapse hub --team-secure` multi-seat trust profile: requires a connect
  token, `--identity-trust` (forces identity binding), `--role-grants` (forces
  role-claim enforcement), and private directed messages. Prints recommended
  next hardening (message-auth, ACL, TLS/`--paranoid`, durable `--db`) without
  blocking startup. Composes with `--paranoid` for multi-seat + exposed binds.
  See `docs/team-secure.md`.
- Universal receipt projections now expose release/claim evidence, delivery
  receipts, sandbox run attestations, approval/policy/verification notes,
  operator relays, cross-hub pointers, A2A validation notes, and postmortem
  notes in one read-side shape. `synapse dashboard --feeds-db` serves the
  projection at `/receipts.json`, the cockpit prefers that feed when present,
  and `synapse event-query <db> "universal-receipts all"` renders the same
  first-class receipt objects without changing the legacy delivery-receipt
  query.
- The public API freeze now pins the exact `synapse_channel.__all__` export
  list, and the docs include a 0.x to 1.0 migration guide covering upgrade
  order, wire-version checks, stable-surface guards, and release-cut checks.
- The Studio `/studio.json` projection now includes a security-posture section
  covering sandbox grants, ACL/role visibility, dashboard exposure evidence,
  signed federation observation, and receipt evidence. `/studio/command` renders
  the same rows as a read-only posture panel beside the Coordination Clock.
- The Studio command centre now has a persistent NavRail, a HeaderBar with the
  live hub id, version, verdict, and connection state, and a LiveFeed panel that
  tails `/events.json` when the dashboard is started with `--feeds-db`.
- Declarative workflows now support step-level `requires` evidence predicates
  for proof-carrying steps. `workflow plan` and `workflow run` accept an
  `--evidence` snapshot and hold a step until its required receipt, test,
  policy, approval, sandbox, mailbox, dead-letter, or claim evidence matches.
- `synapse a2a-conformance` now prints the local A2A 1.0.0 support matrix as
  Markdown or JSON, including supported, partial, unsupported, and externally
  gated rows for the bridge.
- A2A push delivery now has an injectable `WebhookDeliveryClient` for local
  validation harnesses, plus real HTTPS receiver and 307 reverse-proxy redirect
  tests that keep the production default fail-closed against local/private
  webhook targets, including delivery-time DNS rebinding to a local receiver.
- The A2A deployment threat model now records the exposed-bridge posture for
  bearer auth, TLS/proxy placement, state-file handling, webhook egress,
  logging, and receipt evidence.

## [0.98.21] - 2026-07-09

### Fixed

- The quickstart `SynapseAgent` code sample now waits for `checkpoint_saved`
  and `release_granted` hub replies before shutting down, and its E2E test polls
  the durable timeline for claim/checkpoint/release evidence to avoid CI timing
  races.

## [0.98.20] - 2026-07-09

### Added

- `synapse doctor` now accepts `--federation-path PEER=MODE` for proxy-path
  diagnostics. Direct mTLS/WSS, TLS passthrough, and tailnet paths are reported
  as valid federation shapes, while TLS-terminating reverse proxies are flagged
  as a different trust boundary for certificate-pinned hub federation.

## [0.98.19] - 2026-07-09

### Added

- `synapse federation list` now shows each imported peering's bundle expiry
  distance and credential rotation state (`steady`, `overlap`, or
  `incomplete`). The dashboard federation feed exposes the same lifecycle fields
  so operator surfaces distinguish active, expired, revoked, stale, and
  add-new-before-retire rotation windows consistently.

## [0.98.18] - 2026-07-09

### Added

- Multi-hub peer pulls now measure local-minus-peer clock skew from the peer
  `welcome` timestamp and carry it through `network_fetcher`,
  `MultiHubFollower`, observed-peer snapshots, `who`, and `status` JSON/human
  output. Federated causality queries accept `--clock-skew HUB=SECONDS` plus
  `--skew-warn-seconds` so offline merged-log reports can flag when their
  timestamp-ordered cross-hub evidence exceeds the operator's skew threshold.

## [0.98.17] - 2026-07-09

### Changed

- The A2A bridge now carries `a2aTaskId` and `a2aContextId` in structured
  SYNAPSE chat metadata instead of appending inline `[A2A-TASK:...]` markers to
  message text. Inbound marker-looking text is treated as reply content, while
  metadata-correlated replies must carry both task and context ids.
- README and public-surface documentation now map the single-package install into
  core, adapter, analysis, governance, and experimental layers using the
  `surface_taxonomy` tiers, making the lean coordination core explicit without
  implying a package split.
- README now folds the Coordinate / Observe / Govern promise into the lead and
  anchors each loop to shipped coordination, observation, and governance
  surfaces.

## [0.98.16] - 2026-07-09

### Added

- `synapse who`, `synapse status`, `synapse state`, and `synapse dashboard` now accept
  repeatable `--observed-peer HUB=URI` flags. Each peer is fetched through the existing
  multi-hub event-log pull, folded into an advisory `observed@HUB` view, and rendered as
  peer rows, observed claim counts, dashboard JSON/HTML data, or status counters without
  mutating local claims or granting local authority.

## [0.98.15] - 2026-07-09

### Fixed

- Numeric input coercion now uses the shared `safe_int`/`safe_float` helpers across hub config,
  channel history limits, mailbox cursors, claim TTLs, resource/capability bounds, semantic and
  memory query limits, dead-letter snapshots, and dashboard write-rate windows. Non-finite,
  overflowing, and malformed values now preserve the existing fallback or clamp semantics at each
  call site instead of escaping through local ad-hoc conversions.
- Delivery receipt requests, immediate verdicts, deferred mailbox-ack verdicts, and pending-window
  expiries are now journaled as audit-only receipt events. Unsettled immediate failures re-seed the
  pending receipt map on hub restart, and `synapse event-query <db> "receipts <agent>"` exposes the
  durable ledger even when the original sender is offline.
- `synapse federation fetch` now accepts `--pin sha256:<hex>` for `wss://` peers that use
  private-CA or self-signed certificates. The fetch uses an unverified TLS context only in explicit
  pin mode, hashes the live peer certificate immediately after the handshake, and fails closed on a
  missing TLS certificate or pin mismatch.
- Multi-hub network pulls now negotiate the peer hub's advertised wire version from the `welcome`
  frame. Version-skewed peers are accepted, logged as operator-visible warnings, and recorded on
  `MultiHubFollower` at the lowest common effective wire version instead of being silently ignored.
- `synapse dashboard --feeds-db` now serves `/operator-actions.json`, a durable operator-action
  history feed reconstructed from `operator_relay` audit events with real sequence and timestamp
  anchors, relay direction, status, reason, break-glass tag, and peer/requester provenance.
- Forwarded multi-hub claims now distinguish owner timeouts from generic ownership refusals,
  expose forwarded/granted/denied/timeout counters on `/metrics`, and treat duplicate owner-side
  `(task_id, claimant)` retries as idempotent relays of the existing lease.
- `synapse doctor` now has opt-in federation checks for named peers: reachability through the
  multi-hub log request path, cursor lag via `log_end_seq`, measured welcome-frame clock skew, TLS
  certificate expiry warnings, and imported bundle expiry/revocation state from a federation store.

## [0.98.14] - 2026-07-09

### Fixed

- `agent-tmux` now strips the provider-only `SYN_TMUX_PROVIDER` marker from its
  one-shot `synapse wait` subprocess. Without this, the wait child took the
  shell-hook provider-yield path, exited successfully without a real message,
  and the bridge interpreted that yield as a wake to inject into Grok/Kimi panes.

## [0.98.13] - 2026-07-08

### Fixed

- Provider tmux sessions now pass `SYN_PROJECT`, `SYN_IDENTITY`,
  `SYN_TMUX_PROVIDER`, and `SYNAPSE_AUTO_CONNECT` through tmux `new-session -e`
  flags before the pane shell starts. This prevents Fish startup hooks from
  auto-arming a second passive receiver before the later `env ... grok` command
  applies the provider environment.

## [0.98.12] - 2026-07-08

### Fixed

- `synapse doctor` now suggests exact-identity waiter arming for missing `-rx`
  waiters, so terminal/provider identities no longer see a broad-project
  `--for <project>` hint after the wake-loop hotfix.
- Tmux wake prompts now suppress routine no-op status replies: provider panes
  reply once only for actionable directed work and stay quiet for peer-status
  chatter or empty inbox wakeups, preventing restarted Grok/Kimi sessions from
  re-entering a status-broadcast loop.
- Provider wrappers and tmux-launched provider panes now force
  `SYNAPSE_AUTO_CONNECT=0`, preventing an inner Fish/Bash shell from auto-arming
  a second passive receiver under a different `user/terminal-*` identity.

## [0.98.11] - 2026-07-08

### Fixed

- Shell-hook and `syn arm` generated receivers now wait on the exact terminal identity rather than
  the broad project lane, preventing `user/*` traffic from waking every terminal-side passive
  receiver.
- Passive `synapse wait`/`synapse arm` also derive the terminal identity from an explicit `*-rx`
  connection name before yielding to a live tmux pane bridge, so legacy broad `--for user` waiters
  for provider-backed terminals stop instead of competing with the pane bridge.

## [0.98.10] - 2026-07-08

### Added

- Receiver wake capability is now explicit in roster and receipt surfaces: direct agents, passive
  socket waiters, and pane-bridge waiters are distinguished so operators can tell "socket
  delivered" apart from an agent pane that can actually be woken.
- Tmux-backed provider sessions now export `SYN_TMUX_PROVIDER=1` alongside `SYN_PROJECT` and
  `SYN_IDENTITY`, giving inner agent shells a stable marker that the session's `agent-tmux wait`
  owns the long-lived `-rx` listener for the identity.

### Fixed

- Directed delivery receipts now count a live `identity-rx` waiter as delivery to the logical
  `identity`, closing the gap where a message reached the sidecar but was still reported as
  undelivered to the sender.
- Passive `synapse wait`/`synapse arm` instances now yield when an active tmux pane-bridge provider
  already owns that identity's receiver, avoiding repeated supersession churn, name instability, and
  duplicate plain waiters in provider-backed sessions.
- Grok CLI participant status text and source warnings now match the more stable CLI launch path and
  keep the smoke-test status output within the repository's formatting gate.

## [0.98.9] - 2026-07-08

### Added

- Opt-in stale-recipient warning (`synapse hub --warn-stale-recipients`): a directed message to a
  recipient that is present but not proven wake-capable — no live `-rx` waiter sidecar and no
  genuine reaction within `--recipient-liveness-window` seconds (default 90) — draws a private
  `recipient_liveness_warning` back to the sender, so a reply that never comes is surfaced instead
  of silently waited on. Off by default, so an open hub tracks no reactions and warns nobody; the
  message is still delivered and journalled unchanged. Closes the "online but deaf agent"
  coordination gap where presence outlived liveness.
- `synapse who` roster liveness (same opt-in): a present-but-deaf agent is marked `(deaf …)`, and a
  trailing `Unarmed (present, no live waiter)` line names the agents an operator should re-arm. The
  who snapshot carries an additive `agent_liveness` field when the warning is on.
- Waiter liveness now requires a *live* sidecar, not merely a present one: a `-rx` socket counts as a
  waiter only while its keepalive is fresh within `--waiter-liveness-window` seconds (default 20), so
  a hung or exiting waiter no longer vouches for its agent. A `synapse-arm@` systemd unit
  (`synapse init --install-user-services`, `Restart=always`) is the documented self-healing waiter
  path; `docs/recipes.md` covers it.

## [0.98.8] - 2026-07-07

### Added

- The capped board snapshot now carries the applied bound as `task_cap`, alongside the existing
  `total_tasks` and `truncated`, so a dashboard or cockpit can render a "kept / cap" gauge
  instead of only knowing the page was trimmed. Absent when the board is served without a cap.

### Changed

- `syn-wait` now enables `--mailbox` by default, so every waiter launched through the alias
  recovers the directed messages that arrived while it was disconnected (a reconnect or re-arm
  gap) instead of leaving them unread until an unrelated wake. Pass `--no-mailbox` to opt a
  waiter out; a bare `synapse arm` is unchanged (mailbox off). Against a hub older than wire
  version 2 the request is ignored, so the default is safe on a mixed-version fleet.

## [0.98.7] - 2026-07-07

### Fixed

- `syn-wait` now waits for a single directed message and then exits, so a harness that
  re-invokes an agent when its background task ends is actually woken. The alias previously
  mapped to `synapse arm` with no wake limit, which re-arms internally and never exits: the
  wake it printed stayed in the process's block-buffered stdout and the agent was never
  re-invoked — a waiter that held presence but woke nobody. The alias now defaults to
  `--max-wakes 1` (an explicit `--max-wakes` is still honoured) while keeping `arm`'s
  self-healing reconnect, so a dropped connection or a hub restart re-arms transparently and
  only a real wake ends the wait. `syn arm` is unaffected and stays persistently armed.

### Added

- Directed-message backlog replay on reconnect: a client that declares `mailbox: true` and a
  `since_seq` cursor on its registration heartbeat is delivered the directed messages it missed
  while offline, replayed from the durable journal as ordinary chat frames marked `replayed` —
  turning the manual `syn-inbox` catch-up into an automatic push on reconnect. Every chat frame
  now carries its durable journal `seq`, the stable cross-restart cursor a client resumes from
  and dedups on (the per-hub `msg_id` resets on restart, so it is not a durable cursor). Only
  messages directed at the client (by name, project, glob, or a role it holds) are replayed,
  never broadcasts, bounded by a per-reconnect scan cap; a hub with no durable journal does not
  replay. Payload-only — no new wire type, so the wire protocol version, the reserved envelope
  keys, and the federation consumer surface are unchanged.
- Deferred delivery receipts for directed messages that arrive after a reconnect. When a
  receipt-requested directed message reaches no live recipient, the hub still answers
  `delivered: false` at once, but now remembers it under its durable journal `seq` in a bounded
  pending-receipt store. A reconnecting recipient that drains the message from its backlog
  acknowledges it with the new `ACK` verb (client→hub), and the hub revises the verdict by
  sending the original sender a second `delivery_receipt` marked `delivered: true, deferred:
  true` — closing the gap where a sender was told "not delivered" and never learnt the message
  arrived. The acking client is re-checked as a genuine recipient of the target before the
  receipt is issued, so a spoofed ack neither fabricates a receipt nor drops the pending one. The
  wire protocol version is bumped to `2`; the `ACK` verb is additive and backward-compatible by
  construction — a client emits it only when the hub advertises version `2` or newer, and an
  older hub is never sent it, so no enforcement is added and the federation consumer surface is
  unchanged.
- Client mailbox mode on the reusable `SynapseAgent`. Constructed with `mailbox=True`, the
  agent declares its `since_seq` cursor on every registration heartbeat so a mailbox-capable
  hub replays the directed backlog it missed while offline; it advances the cursor on each chat
  frame it sees and acknowledges every replayed frame, so the hub can confirm a deferred
  delivery receipt to the original sender. A seeded `mailbox_since_seq` and the read-only
  `mailbox_cursor` property let a caller persist the cursor across reconnects and resume the
  backlog where it stopped. Off by default — an ordinary agent's registration and dispatch are
  unchanged, and a mailbox agent talking to a hub that predates the ack verb simply withholds
  the acknowledgement.
- A mailbox client may declare `mailbox_for` — the identity whose backlog to replay when it
  differs from the connection name — so a wake-listener connecting under a receive-only `-rx`
  name receives the messages directed at its bare identity rather than at the `-rx` name it
  connects under. Absent or blank, the hub replays the backlog for the connection name itself,
  unchanged; roles are still read from the connection the client bound them to.
- `synapse arm --mailbox` wakes a persistent waiter on directed messages that arrived while it
  was disconnected. On each connect the waiter resumes from a per-identity `since_seq` cursor
  and asks the hub to replay the directed messages it missed during a reconnect or re-arm gap,
  so a message that landed in that gap wakes it on the next connect instead of waiting unread
  until an unrelated wake. The cursor is persisted under `~/synapse/mailbox-cursor/`, keyed by
  the waited-on identity, so a re-arm resumes where it stopped rather than being replayed — and
  woken by — the whole retained backlog again. Off by default; a plain `arm` is unchanged.

## [0.98.6] - 2026-07-07

### Added

- Role-based addressing: an identity can answer to one or more `<project>/<role>` roles in
  addition to its instance name, so a directed message to a role (for example
  `SYNAPSE-CHANNEL/coordinator`) reaches whichever instance currently holds it. A waiter,
  the `arm` keeper, and the relay-log inbox (`synapse relay --for`) take a repeatable
  `--role <project>/<role>`; the waiter wakes and the per-agent inbox surfaces messages
  addressed to a role it holds, alongside those to its name. The addressing matchers
  (`is_recipient`, `is_directed`, `wakes`) gained an optional `roles` argument that is
  empty by default, so every existing name/project/glob match and the anti-wake-storm
  behaviour are unchanged. This closes the gap where a message addressed to a role bound to
  no instance name matched nobody — it neither woke nor inboxed the holder and was counted a
  dead letter.
- Hub-side role registry: an agent declares the roles it answers to on its registration
  heartbeat; the hub binds them (cleared on disconnect) so directed delivery resolves a role
  to whichever agents hold it. A message to a role with a live holder is no longer counted a
  dead letter (so it cannot raise a false dead-letter escalation), and the `who` snapshot now
  carries `agent_roles` showing who holds what. Roles are additive addresses, not exclusive —
  a role may be held by more than one agent and a message to it reaches every holder. The
  heartbeat `roles` field is parsed defensively (a non-list is ignored, non-string or blank
  entries are dropped) so a malformed field degrades to no roles rather than dropping the
  socket. Roles ride in the heartbeat payload and the `who` snapshot, so the wire protocol
  version, the reserved envelope keys, and the federation consumer surface are unchanged.

## [0.98.5] - 2026-07-07

### Fixed

- The participant turn-result parser and the relay-log reader are now hardened against non-finite and
  double-overflowing numbers. `turn_result_from_payload` reads a participant's `cost_usd`, token counts,
  and rate-limit signal off an untrusted bus payload with a bare `json.loads` (which accepts the
  non-standard `Infinity`/`NaN` tokens), and its `_as_int` passed a non-finite float straight to `int()`
  (which raises); a 400-digit integer also overflowed `float()`. The three coercers now default a
  non-numeric, non-finite, or overflowing value to zero (or `None` for the optional signal) so a malformed
  turn result cannot crash the bus handler awaiting it. `relay.decode_lite`'s existing tolerance of a
  malformed log entry (a non-numeric `t`/`i` defaulted to zero) now also covers a non-finite value, whose
  `int()` conversion raised `OverflowError` outside the caught set. Part of the non-finite-number family.
- A claim's `ttl_seconds` and a frame's `epoch`/`expected_version` are now guarded against non-finite and
  double-overflowing values. The claim handler converted `ttl_seconds` with a `float()` that caught only
  `TypeError`/`ValueError`, so a 400-digit integer raised an uncaught `OverflowError` out of the frame
  handler (dropping the socket), and a `1e400` (or `"inf"`) became an `inf` lease expiry — a task claimed
  with an `inf` ttl could never be taken over (a permanent lock), while a `nan` ttl read as instantly
  expired. `SynapseHub._optional_int`, which reads `epoch`/`expected_version` on the claim/renew/release/
  checkpoint frames, passed a non-finite float straight to `int()`, which raises. Both now treat a
  non-numeric, non-finite, or overflowing value as absent: the ttl falls back to the hub's default lease
  duration and the optional int to `None`. Found by live fault-injection of the claim path; part of the
  non-finite-number family below.
- A chat frame's client-supplied `timestamp` is now coerced to the hub clock when it is not a usable
  instant, instead of crashing the handler or broadcasting a non-finite time. The handler stamped the
  message with a bare `float(data.get("timestamp") or time.time())`, so a non-numeric timestamp (a string
  or a list) raised `ValueError`/`TypeError`, and a double-overflowing integer raised `OverflowError` —
  none caught by the connection loop (which handles only `ConnectionClosed`), so a single hostile chat
  dropped the sender's socket with a traceback. A finite-looking `1e400` (or a `"timestamp": "inf"`)
  instead decoded to `inf` and was retained in history, journalled, broadcast to every socket, and used as
  the dead-letter ledger's ordering key. The timestamp is advisory client metadata, so a missing, falsy,
  non-numeric, non-finite, or overflowing value now falls back to the hub's authoritative `time.time()`;
  a finite client timestamp is still preserved. Found by fault-injection of the chat handler (the hottest
  untrusted path); part of the non-finite-number family below.
- The federation gate now stays deny-closed when a peer certificate reads but does not parse. The gate
  already wraps the certificate *read* so a socket in a strange state (or an injected certificate source)
  cannot crash the frame handler, and refuses a peered key's cross-domain claim it cannot pin. Computing
  the pin was outside that guard, so a certificate that read as non-empty bytes but did not parse would
  have raised out of the handler. The pin computation now shares the guard: an unparsable certificate is
  treated exactly like a failed read — deny-closed for a peered key, degrade-to-local for a local key —
  never a crash. Defence in depth: the production certificate source returns the TLS-validated peer DER,
  so this is not reachable on a live mutual-TLS connection, but it completes the gate's "any certificate
  failure fails closed" invariant. Found by fault-injection of the federation trust gate.
- The federation-bundle and multi-hub numeric guards also reject a JSON integer too large for a double.
  The `NaN`/`Infinity` guards added above convert with `float()` and check `math.isfinite`, but a
  400-digit integer is finite JSON that passes the decoder yet raises `OverflowError` on the `float()`
  conversion (and on `math.isfinite` of the raw int). A peer bundle's `expires_at` or a peer event's `ts`
  set to such an integer therefore still escaped as an unhandled `OverflowError`; both guards now catch it
  and raise their own malformed-input error (`FederationStoreError` / `MultiHubWireError`). Completes the
  non-finite-number family below — the finding coercion helper already caught this case.
- The bounded frame decoder now rejects the non-standard `NaN`/`Infinity`/`-Infinity` JSON tokens. RFC
  8259 has no such literals, but `json.loads` accepts them by default, so a non-finite float could enter
  through any inbound frame or peer response and then break an ordering comparison (`nan` compares
  unequal to everything) or overflow an `int()`/`float()` conversion downstream. `loads_bounded` — the
  single depth-bounded loader every inbound frame, peer sync body, and federation reply passes through —
  now raises `json.JSONDecodeError` for a non-finite constant, so every consumer's existing malformed-JSON
  handling fails it closed. This is a defence in depth beneath the per-field guards on the federation
  bundle, the multi-hub event `ts`, and the finding numbers (below); the hub never emits a non-finite
  float, so no legitimate frame is affected.
- A finding with a non-finite number no longer crashes the finding handler. A finding envelope is
  decoded from an untrusted frame and `json.loads` yields `inf`/`nan` from the `Infinity`/`NaN` tokens,
  but the tolerant coercion helpers converted a numeric field with a bare `int()`/`float()`:
  `int(inf)` raises `OverflowError`, `int(nan)` raises `ValueError`, and `float()` of a JSON integer too
  large for a double raises `OverflowError`. A single frame carrying `Infinity` in
  `provenance.source_event_seq` (or `nan` in a confidence or validity bound) therefore raised an
  unhandled exception out of the handler, dropping the sender's connection with a traceback. The helpers
  now treat a non-finite or double-overflowing value as no usable number (`None`) — the same signal they
  already return for a non-numeric value — so a hostile finding is rejected cleanly and a `nan` can no
  longer corrupt finding ranking or validity-window checks. Found by fault-injection of the finding
  decode path.
- A non-finite timestamp in a peer hub's event no longer breaks the deterministic multi-hub merge. The
  cross-host event codec converted a stored event's `ts` with a type check that accepted any float, but
  `json.loads` parses the `NaN`/`Infinity` tokens, so a peer's wire body could carry a non-finite `ts`.
  A `nan` compares unequal to everything, so the total-order merge key `(ts, hub_id, seq)` stopped being
  a total order: two hubs folding the same events in different receive orders could sort them
  differently and diverge. The codec now rejects a non-finite `ts` as a malformed body
  (`MultiHubWireError`), the same contract it already applies to every other bad field. Found by
  fault-injection of the wire codec.
- A malformed federation peer bundle no longer crashes the import or the hub. A numeric field in an
  out-of-band bundle — a peer's `expires_at` or a record's `provenance.imported_at` — was converted
  with a bare `float()`, so a hostile or corrupt value (a string, a mapping, a list, or a non-finite
  `nan`/`inf`) raised a raw `TypeError`/`ValueError`. Every caller catches only `FederationStoreError`
  (a `ValueError` subclass, which never matched the `TypeError` cases), so such a bundle escaped as an
  unhandled traceback — crashing `synapse federation import` on a peer's bundle and `synapse hub
  --federation-store` at startup on a corrupt store. Both numeric fields now parse through a guarded
  conversion that raises `FederationStoreError` naming the field, and rejects `nan`/`inf` (a `nan`
  expiry would defeat the `now >= expires_at` check and leave a peering that never expires). Found by
  fault-injection of the federation bundle parser.
- The hub no longer floods its log with full ERROR tracebacks for benign aborted handshakes. A
  load-balancer TCP health check, a port scan, or a client that drops before completing the WebSocket
  handshake previously logged `opening handshake failed` with a full traceback each time — on a
  production hub, frequent, benign, and enough noise to bury real errors and grow the log without bound.
  A `HandshakeAbortFilter` on the log handler now drops exactly those records (a handshake failure whose
  cause chain is a plain connection abort — EOFError/ConnectionError/TimeoutError, matched through
  websockets' wrapping exception) while keeping every other log, including a genuine handshake error from
  a completed-but-invalid request. Found by live fault-injection testing of the hub.

### Added

- An **API and wire stability** policy (`docs/api-stability.md`): what counts as a stable surface, the
  test that guards each one against accidental change (the public `__all__`, the complete wire
  `MessageType` vocabulary, the federation primitives out-of-tree consumers import, and the tiered CLI),
  the decoupled wire-protocol version, the stability tiers, and the deprecation policy. The wire message
  vocabulary is now frozen in full by `tests/test_wire_surface_freeze.py` — previously only the count
  was pinned, blind to a rename that keeps the count constant.
- The hub advertises a wire-protocol version. `WIRE_PROTOCOL_VERSION` (an integer, baseline `1`,
  decoupled from the package version so it changes only on a wire-incompatible change) now rides in the
  `welcome` handshake as `protocol_version` and in `/health`, and a client captures the peer's version
  as `hub_protocol_version` on connect. This gives a consumer that syncs across possibly version-skewed
  hubs a compatibility signal to read on connect instead of inferring from a separate query. It is
  advertise-only: a client records the peer's version but no compatibility policy is enforced yet
  (the mismatch behaviour is a contract to be agreed with the wire's downstream consumers first). A hub
  or client that predates the field reads it as absent, so the addition is backward-compatible.
- `synapse approvals` makes the two-person relay quorum operable. The approval ledger is per-hub live
  state that enforced a second operator but exposed no way to see which relays were pending, so the
  quorum was invisible between the first request and the second approval. The pending set now rides in
  the hub's state snapshot (the same one the dashboard and cockpit read) as `pending_relay_approvals`,
  and the new read-only `synapse approvals` query prints it — oldest first, naming each pending action,
  its namespace and task, and the first requester a second, different operator must join to reach
  quorum. It holds only what the ledger holds (never a message body).

## [0.98.4] - 2026-07-06

### Added

- Dead-letter escalation can now forward across hubs, end to end. When a blackholed directed
  target's namespace is owned by a peer hub — resolved through the same namespace-ownership and
  relay routes the operator relay uses — an escalation forwards a pointer to that owning hub (the
  target and its undelivered count, never a message body, so re-delivery stays impossible by
  construction) over the federation transport and records a durable `dead_letter_forwarding` audit
  event. The owning hub, behind the same deny-by-default serving policy and namespace-ownership gate
  the operator relay uses, records a matching inbound audit (naming the verified sending peer) and
  broadcasts the pointer to its own operators, so the hub that can actually reach the missing reader
  learns of the gap. The two audits reconcile through a `direction` field (`out` on the origin, `in`
  on the owner). New `core.dead_letter_forwarding` holds the honesty-bound notice and its codec,
  `core.dead_letter_forwarding_transport` the fire-and-forget sender (the hub's default), and
  `handlers.dead_letter_forwarding` the peer-side receiver.
- `synapse federation rotate` keeps a domain's own trust bundle fresh: it pushes the expiry
  forward, unions new signing keys or certificate pins alongside the existing ones for a grace
  window (an old key stays valid until a later rotation retires it, so a peer that has not
  re-fetched keeps verifying), rewrites the bundle in place, and keeps the prior bundle as a
  backup. It mints no keys of its own — the added ids are generated through the tooling that
  already manages the domain's keys. New `core.federation_rotation` holds the rotation policy.
- The WASM sandbox can be confined to operator-approved workspace roots. `synapse sandbox run
  --workspace-root DIR` (repeatable) refuses, fail-closed, any preopen that resolves outside every
  approved root before the tool runs, and `synapse sandbox validate --workspace-root DIR`
  pre-flights the same verdict without running anything. With no root given the constraint is
  inert, so the policy is opt-in.
- `synapse sandbox validate --check-paths` pre-flights a manifest's filesystem grants against the
  live filesystem — the same host-path resolution the runner performs — and reports each grant as
  accepted (with its canonical directory) or refused (a symlink redirect or a missing directory)
  without running the tool, returning exit `1` when the manifest is valid but a grant would be
  refused here.
- Dead-letter blackholes can now escalate. A hub started with a
  `dead_letter_escalation_threshold` broadcasts a one-line `dead_letter_escalation` notice to every
  connected socket and journals an audit event when a target's undelivered directed-message count
  reaches the threshold, and again at each further multiple — turning the ledger's passive
  visibility into an active signal for a blackhole that keeps growing. It never re-delivers a
  message (the ledger holds counts and names, not bodies), so escalation points a human or an
  orchestrator at the problem rather than silently re-sending; the default of `0` disables it,
  leaving the ledger unchanged. New `core.dead_letter_escalation` holds the threshold policy.

## [0.98.3] - 2026-07-06

### Added

- The armed auto-action policy is now durable, so the terminal and a live orchestration loop share
  one source of truth. `synapse auto-action arm compact,log` and `disarm log` add or remove
  actions in a JSON policy file in the coordination home (`$SYN_HOME` or `~/synapse`, overridable
  with `--store PATH`), `clear` disarms everything, and `show` renders the persisted posture; the
  bare command still previews the static model and touches no files. New `participants.auto_action_store`
  (`load_policy`, `save_policy`) is the seam an orchestration harness loads to build its dispatch,
  so what the operator arms is what the loop would fire. Persisting a policy still fires nothing —
  an armed action fires only when its signal is raised at runtime and a handler was supplied.

### Security

- The cross-hub operator relay can now require two-person approval: a hub started with
  `require_two_person_relay` records an authorised relay pending instead of applying it, and
  carries it out only when a second, different operator relays the same action, namespace, and
  task. The same operator repeating the request cannot approve their own relay (it stays pending),
  and both the pending request and the approval are audited, so a governed cross-hub force-release
  under this policy names two distinct operators in the log. The `RelayActionResult` gains a
  `pending` field and `synapse federation relay` a new exit code `3` for a recorded-pending
  verdict; both default off, so a single-operator hub and an older initiator read exactly as
  before. The quorum lives in the new `core.operator_relay_approval` ledger (bounded, in-memory),
  completing the operator-relay policy rituals begun with reason-required receipts and break-glass
  tagging; break-glass does not bypass the quorum.
- The cross-hub operator relay now carries a `reason` and a `break_glass` tag, recorded in the
  `operator_relay` audit on both the originating and the owning hub, so a governed force-release
  across hubs leaves an auditable why and an emergency override stands apart from routine
  governance in the log. `synapse federation relay` gains `--reason` and `--break-glass`, and a
  hub started with `require_relay_reason` refuses a relay that carries no reason (reason-required
  receipts) — deny-by-default, checked in `authorise_relay` after the peer and action gates. Both
  wire fields default empty for backward compatibility. (Two-person approval of a relay is a
  larger stateful workflow, tracked as a follow-up.)
- The AES-GCM per-key message limit can now be enforced across restarts, not just within one
  process. `AtRestCipher` takes an optional `counter`, and the new `core.at_rest_counter`
  provides a crash-safe `PersistentMessageCounter` that persists the count to a sidecar file by
  reserving a batch ahead of use — so a long-lived encrypted store resumes a key's cumulative
  lifetime count after a restart or crash (over-counting by less than a batch and rekeying early,
  never under-counting and risking a fresh nonce colliding with an old one). The default remains
  the per-process `InMemoryMessageCounter`, byte-identical to before. `AtRestCipher.from_key_file`
  and `from_wrapped_key_file` accept the counter so a store can opt in.
- The WebAssembly sandbox now canonicalises a filesystem grant's host path before it
  preopens it, and refuses the run fail-closed if the path resolves through a symlink or
  is not an existing directory. A host path is resolved on disk at run time, so a symlink
  swapped into a granted path between manifest authoring and execution could have
  redirected a preopen to a directory the operator never granted; the sandbox now preopens
  the resolved real directory and records it in the run receipt's new `preopened_paths`
  field, so the run reaches exactly the directory the receipt shows and no moving target.
  New `core.sandbox_paths` (`resolve_preopen_host`, `harden_preopens`).
- `SECURITY.md` no longer describes at-rest encryption as unimplemented. The at-rest
  encryption runtime (envelope encryption of SQLite stores, WAL/SHM sidecars, relay
  logs, A2A state, archives, and backups; scrypt/PKCS#11/TPM2 key-encryption backends;
  migration/rekey) has shipped, so the security posture doc now states it accurately,
  with the transparent live-database (SQLCipher-class) boundary kept honest as the
  remaining gap. Private channels are likewise no longer listed as future work.
- Dashboard operator writes now require `Content-Type: application/json`, closing a
  local cross-site-request-forgery hole. A cross-origin web page can POST a body to
  the loopback dashboard without a CORS preflight only with a "simple" content type
  (`text/plain`, form-encoded, multipart); the operator write path parsed JSON from any
  content type, so a malicious page a local operator visited could drive `/message`,
  `/task`, and `/task/update` in `synapse dashboard --operator` without reading the
  response. Requiring `application/json` forces a preflight the surface never answers
  with cross-origin allow headers, so the browser blocks the write; a non-JSON operator
  write is refused `415`. The read-only dashboard and the same-origin cockpit (which
  already sends `application/json`) are unaffected. The misleading docstring that claimed
  loopback writes require the bearer token is corrected.

## [0.98.2] - 2026-07-05

### Added

- Cross-hub operator relay — `synapse federation relay release` relays a governed
  operator action to a peer hub over the existing federation transport, the first
  being a force-release of a stuck lease the peer holds. The peer authorises the
  relay deny-by-default (mutual TLS + the peering's bounded scope granting the
  action's verb in the namespace + the peer must own the namespace) and refuses an
  unverified peer or an unregistered action fail-closed. An applied release is
  journalled twice on the acting hub: a standard `release` for state reconstruction
  and a new audit-only `operator_relay` event carrying the cross-hub provenance a
  release never records — the verified peer, the asserting operator and origin hub,
  and the previous holder — and the hub's own agents are told the lease was revoked.
  New `core.operator_relay` (deny-by-default policy + relayable-action registry),
  `core.operator_relay_wire`, `core.operator_relay_transport`, and a serving handler,
  plus `SynapseState.force_release`. Relayable actions are an explicit allowlist, so a
  new cross-hub capability is a deliberate registry entry, never an accident of the wire.
- Origin-side routing for the cross-hub operator relay — an operator can target their
  own hub, and a hub configured with a relay-peer route to the namespace's owner
  forwards the relay on their behalf and relays the verdict back, so the operator never
  needs the owning hub's credentials (the origin-side counterpart of claim forwarding).
  The relay is now audited on **both** hubs: the origin hub records an outbound
  `operator_relay` event (a new `direction` field distinguishes it from the owning hub's
  inbound one) naming the requester and the destination owner, and stamps its own id as
  the forwarded request's origin so the owner attributes the relay to the hub that
  relayed it, never a value the requester asserted. Routing is deny-by-default: a relay
  for a namespace the hub neither owns nor has a route to is refused fail-closed. New
  `core.operator_relay_routing` (pure route resolution) and `core.operator_relay_forwarding`
  (the origin-side gate), plus `SynapseHub(relay_peers=…, relay_forwarder=…)`, a route map
  kept separate from the claim-forwarding peers because relaying a force-release is more
  privileged than forwarding a claim.
- TPM 2.0 hardware key-encryption-key backend for at-rest wrapped keys (optional
  `synapse-channel[tpm2]` extra). A decrypt-only RSA-2048 key-encryption key is derived
  from the device's storage seed and a fixed template — the identical key every process,
  so no handle is persisted — and wraps and unwraps the data key with RSA-OAEP; the RSA
  private key is generated inside the TPM and never leaves it.
  `synapse encrypt-key generate-wrapped-tpm2` writes such a file (`--tcti` / `TPM2_TCTI`,
  defaulting to the in-kernel resource manager `device:/dev/tpmrm0`), recording only the
  template version — never a device path. New `core.at_rest_tpm2`
  (`Tpm2KeyEncryptionKey`, `generate_wrapped_key_file_tpm2`,
  `cipher_from_wrapped_key_file_tpm2`) implementing the `KeyEncryptionKey` protocol over
  the same wrapped-key file format. CI installs swtpm so the backend is exercised, not
  skipped. This completes the pluggable hardware backend family (passphrase, PKCS#11, TPM).
- PKCS#11 hardware key-encryption-key backend for at-rest wrapped keys (optional
  `synapse-channel[pkcs11]` extra). A key-encryption key held on a PKCS#11 token — a
  YubiKey PIV, a cloud or network HSM, or SoftHSM for tests — wraps and unwraps the
  data key on the device via RFC 3394 AES key wrap (`C_WrapKey` / `C_UnwrapKey`), so
  the token key never leaves the hardware. `synapse encrypt-key generate-wrapped-pkcs11`
  writes such a file (`--pkcs11-module` / `PKCS11_MODULE`, `--token-label`,
  `--key-label`, `--no-create-kek`; PIN from `PKCS11_PIN` or a prompt), recording only
  the token and key labels — never the PIN or module path. New `core.at_rest_pkcs11`
  (`Pkcs11KeyEncryptionKey`, `generate_wrapped_key_file_pkcs11`,
  `cipher_from_wrapped_key_file_pkcs11`) implementing the `KeyEncryptionKey` protocol
  over the same wrapped-key file format. CI installs SoftHSM2 so the backend is
  exercised, not skipped.
- Envelope-encrypted (KEK-wrapped) at-rest key files with a pluggable
  key-encryption-key backend, the foundation for hardware-backed keys (PKCS#11 /
  TPM / YubiKey / cloud HSM). A random data key does the bulk AES-GCM while a
  key-encryption key wraps it with RFC 3394 AES-KW; the wrapped-key file records
  which `backend` produced it (`passphrase-scrypt` today, hardware backends as
  optional extras next) so a fresh process rebuilds the matching key. `synapse
  encrypt-key generate-wrapped` writes one and `synapse encrypt-key rewrap` rotates
  its passphrase **without re-encrypting any data**, because only the
  key-encryption key changes and the data key underneath is unchanged. New
  `KeyEncryptionKey` protocol and `PassphraseKeyEncryptionKey`, `wrap_data_key` /
  `unwrap_data_key` / `generate_wrapped_key_file` / `rewrap_wrapped_key_file`, and
  `AtRestCipher.from_wrapped_key_file` in `core.at_rest`. The optional PKCS#11 / TPM
  / YubiKey key-encryption-key backends implement the same protocol and plug into
  this same wrapped-key format.
- `synapse auto-action` gives the opt-in auto-action reactor a discoverable CLI
  surface. The reactor (which turns the session advisor's per-round signals into
  automatic compact/log/handover actions) was previously reachable only in-process
  through `react_to_advice`, so an operator could not see what it does. The command
  prints the signal-to-action map, the signals that deliberately map to no action,
  and — with `--arm`/`--all` — a preview of a policy's armed posture. It reads the
  static model only (starts nothing, fires nothing), and states honestly that
  arming happens in the orchestration loop, not through a hub-side toggle. New
  read-only `describe_auto_actions`/`auto_action_report_to_json`/
  `render_auto_action_report` in `participants.auto_action`.
- `synapse encrypt-key generate --from-passphrase` derives the at-rest key from a
  passphrase (prompted twice) via scrypt instead of random bytes, with the scrypt
  cost tunable through `--scrypt-n` (a power of two), `--scrypt-r`, and `--scrypt-p`
  for a security/performance trade-off. A fresh random salt is drawn per derivation
  and discarded — the written file is a normal owner-only 32-byte key of record,
  protected exactly like a random one, and the passphrase alone cannot reconstruct
  it. The default remains a random key; the passphrase path (and its `scrypt`
  parameters, previously reachable only through the `AtRestCipher.from_passphrase`
  library API) is now exposed on the CLI. New `generate_key_file_from_passphrase`.

### Security

- `AtRestCipher` now enforces the AES-GCM per-key safety bound for random 96-bit
  nonces. It counts the messages it seals (exposed as `encrypted_count`), logs a
  one-time rekey warning once it passes fifteen-sixteenths of the `GCM_MESSAGE_LIMIT`
  (`2**32`), and raises the new `AtRestKeyExhausted` rather than encrypt past it —
  so a key is rotated before the nonce-collision probability can rise past the
  `2**-32` bound. The count is per cipher instance and resets when the cipher is
  rebuilt, guarding a single long-running process rather than a key's cumulative
  lifetime across restarts.

## [0.98.1] - 2026-07-05

### Fixed

- The CLI-launched hub now reports a real `config_epoch`. `synapse hub`
  constructs `SynapseHub(...)` directly rather than through `from_config`, so the
  configuration-posture fingerprint added in 0.98.0 stayed empty on the actual
  deployed hub — leaving the pinning indicator inert (`/health`, the `who`
  snapshot, and `/snapshot.json` all reported an empty `config_epoch`, and a
  cockpit's drift chip never lit). The command now regroups its assembled
  arguments with `HubConfig.from_kwargs` (a new inverse of `HubConfig.to_kwargs`
  that fills defaults for the partial keyword set the CLI passes) and stamps the
  fingerprint onto the hub, so a CLI-deployed hub pins the same way a
  `from_config` hub does. A gap the 0.98.0 fleet deploy surfaced: the library
  `from_config` path was tested, the CLI construction path was not.

## [0.98.0] - 2026-07-05

### Added

- Hub pinning indicator — the hub now reports a `config_epoch` alongside its
  `version`, a short deterministic fingerprint of its configuration posture (the
  scalar limits and the armed/disarmed state of each optional subsystem: auth,
  ACL, per-message auth, metrics, multi-hub, federation). It appears in the hub's
  `/health` response, in the `who` snapshot, and in the dashboard's
  `/snapshot.json` (as `hub_version` and `config_epoch`), so a cockpit can badge
  which hub build and configuration it is watching and notice a deploy or a config
  drift. Honest scope: it fingerprints posture, not secrets — object-valued
  settings enter only as a presence marker, so rotating a key or editing an ACL
  rule within the same posture does not change it. A hub built without a grouped
  config (an ad-hoc `SynapseHub()`) reports an empty `config_epoch`.
- `/waits.json` dashboard store feed (with `--feeds-db`) — the pending
  coordination gates reconstructed from the durable plan: each non-terminal task
  blocked on a dependency that has not reached a terminal status, with `who` is
  waiting (the task's suggested owner, or whoever declared it), `on_what`
  dependency ids block it, and `since` when it was declared, plus a `wait_count`.
  The "what is the fleet stuck behind" panel. Store-derived and deterministic
  (dependency satisfaction judged from the log's own recorded task statuses),
  available with the hub down; 404 without `--feeds-db`, 503 on an unreadable
  store. Transient socket waiters are not journalled and are omitted — this is the
  coordination gates the plan can prove, not who holds a socket open.
- `/sessions.json` dashboard store feed (with `--feeds-db`) — the opt-in
  `session_metric` telemetry the fleet left in the durable log, in the same JSON
  `synapse participants costs` renders: per-session token counts, cost, latency,
  and error/abstention rates, plus `totals` aggregated across sessions. Every
  record carries the `seq` of the snapshot it was read from and the coordination
  `task_id` from the note body, so a cockpit joins a session's cost straight to
  its causal cone (via `/causality.json`) — "this session spent N tokens on task
  T42", not merely "on session S". Same posture as the other store feeds:
  store-derived and deterministic (available with the hub down), 404 without
  `--feeds-db`, 503 on an unreadable store; a log with no session notes reports
  empty `sessions` and zeroed `totals`, never a fabricated cost.
- Operator write-path for the dashboard (opt-in) — `synapse dashboard --operator`
  arms three write routes so the cockpit can act on the fleet rather than only
  observe it: `POST /message` (`{"to","text"}`) relays a chat message, `POST /task`
  (`{"id","title","depends_on"?}`) declares a board task, and `POST /task/update`
  (`{"id","status"?,"note"?}`) changes a task's status and/or appends a progress
  note. Off by default: without the flag every route is a 404, indistinguishable
  from an unknown path, and the dashboard stays a read-only observer. When armed, a
  write still requires the dashboard bearer token, is rate-limited, and is sent
  under an explicit `operator:<name>` identity that never impersonates an agent.
  The relay reimplements neither authorisation nor auditing — the hub ACL-checks
  the relayed frame and records it in the durable log, so every operator action is
  authorised at the hub and appears in replay, `/state-at`, and the signal stream.
  Responds `200` when delivered, dead-lettered, or applied, `403` on ACL refusal,
  `409` when the blackboard refuses a task on its own terms, and `503` when the hub
  is unreachable.

- CycloneDX SBOM (`synapse-channel-<tag>-sbom.cdx.json`) is generated from the
  built wheel's dependency closure and attached to every GitHub Release alongside
  the distributions, so the published software bill of materials is a first-class
  release artifact. The generator (`cyclonedx-bom`) is hash-locked in a dedicated
  `requirements-sbom.txt`.
- `all` convenience extra bundling every runtime feature library (cryptography,
  WASM, OTel, MCP) — `pip install synapse-channel[all]` for a full-feature install
  without naming each extra. A packaging drift guard keeps `all` exactly the union
  of the feature extras, keeps the runtime floor a single dependency, and imports
  every feature-consuming module to prove the base import surface never
  hard-requires an optional library.

### Changed

- Removed the hub's `register` / `unregister` / `_authenticate_or_close` methods —
  thin wrappers over the `HubConnection` collaborator that no live path or test
  reached once the socket lifecycle moved behind the `handler` entry point. The
  collaborator owns these steps and is tested on them directly; the hub keeps only
  the `handler`, `_send_welcome`, and `_install_signal_handlers` delegators, each
  with its own hub call site (`serve`, the withheld-welcome path, and shutdown
  wiring). No behaviour change — a redundant indirection is gone. `core/hub.py`
  drops from 1003 to 978 lines.
- Extracted the hub's durable-state seeding into `core/hub_state_seed.py`
  (`seed_hub_state`): the decision to replay the event log — resuming live leases,
  chat history, the shared blackboard, and the ledger-guard seed (the message-id
  high-water mark, per-actor finding counts, and the idempotency cache) — or build an
  empty registry, together with the one-off compaction hint a hub emits when opened on
  an oversized log, now lives in one pure function returning a `SeededHubState` the
  constructor binds, instead of a ~50-line branch inlined in `__init__`. It holds no
  hub reference, so the resume-versus-fresh behaviour is testable without a live hub.
  No behaviour change — a restart resumes exactly as before and the compaction hint
  fires on the same threshold. Fourth slice of the resumed hub decomposition, taking
  `core/hub.py` from 1037 to 1003 lines (1294 at the start of the arc, with four
  single-responsibility collaborators peeled). 100% line+branch on the new module.
- Extracted the hub's frame-authorisation gates into `core/hub_frame_gates.py`
  (`HubFrameGates`): verifying required per-message authentication (an HMAC frame
  signature or an Ed25519 signed-event signature), authorising a mutating frame
  against the ACL, and routing a claim by namespace ownership — granting locally,
  forwarding to the owning peer hub and relaying its verdict, or refusing fail-closed
  with the owner named — now live in one class the hub holds, with
  `_verify_per_message_auth` / `_authorise_acl` / `_authorise_claim_ownership` left as
  thin delegating wrappers (the `handle_message` pipeline keeps one entry point per
  gate) and the internal `_observed_asserting_hubs` / `_forward_remote_claim` folded
  into the collaborator. Routing itself stays on the hub, since a handler is invoked
  with the hub as its first argument; the gates take the hub's per-socket send and
  system-message factory as injected callbacks and capture their policy inputs at
  construction, so the collaborator carries no back-reference to the hub. No behaviour
  change — the auth verdicts, the ACL denials, and the claim grant/forward/refuse
  decisions are identical. Third slice of the resumed hub decomposition, taking
  `core/hub.py` from 1202 to 1037 lines. 100% line+branch on the new module.
- Extracted the hub's socket-connection lifecycle into `core/hub_connection.py`
  (`HubConnection`): admitting a socket against the capacity, per-host, and
  unauthenticated-burst ceilings; welcoming it (on connect for an open hub, or only
  after the first frame authenticates on a secured one); reading the authenticated
  first frame under the auth deadline; pumping later frames into the routing
  pipeline; releasing the agent name and broadcasting the departure on disconnect;
  and the `SIGTERM`/`SIGINT` graceful-shutdown wiring — now live in one class the
  hub holds, with `register` / `unregister` / `handler` / `_send_welcome` /
  `_authenticate_or_close` / `_install_signal_handlers` left as thin delegating
  wrappers, so `serve` and every test keep one entry point. Frame routing itself
  stays on the hub and is handed in as an injected callback, so the collaborator
  carries no back-reference to the hub; `_process_request` also stays on the hub as
  the HTTP-endpoint renderer. No behaviour change — connection admission, the
  withheld-welcome timing on a secured hub, and disconnect cleanup are identical.
  Second slice of the resumed hub decomposition, taking `core/hub.py` from 1258 to
  1202 lines. 100% line+branch on the new module.
- Extracted the hub's pre-route ingress guards into `core/hub_ingress.py`
  (`HubIngress`): authenticating a socket's first frame against the shared-secret
  token, binding the claimed sender name (with optional takeover), keying the remote
  host for per-host rate limiting, closing a socket, and refusing — or, when
  overridden, warning about — an exposed bind now live in one class the hub holds,
  with `_authorise` / `_resolve_sender` / `_exposure_problems` / `_guard_exposure`
  left as thin delegating wrappers and `_close_socket` / `_remote_host` kept as
  class-callable staticmethods (the handler call surface is unchanged). It reads the
  live socket registry and takes the hub's per-socket send and system-message factory
  as injected callbacks, so it carries no back-reference to the hub. No behaviour
  change; the token gate, name resolution, and exposure refusal are identical. First
  slice of the resumed hub decomposition, taking `core/hub.py` from 1294 to 1258
  lines. 100% line+branch on the new module.
- `synapse hub --paranoid` is now the full production secure preset: besides the
  token, durable log, and per-message authentication it already required, it now
  also requires ACL enforcement (`--require-acl` with an `--acl-policy`) and native
  WSS (`--tls-certfile`/`--tls-keyfile`), and still disables metrics query tokens
  and the insecure off-loopback override. A paranoid start without ACL or TLS now
  fails closed with a specific message. The missing-hooks report drops ACL and
  signed events (now enforced) and names what genuinely remains — mutual-TLS
  client-certificate verification and cryptographic per-agent identity.

### Fixed

- A dashboard store feed (`/state-at.json`, `/merkle-proof.json`, `/events.json`,
  `/causality.json`) crashed with an unhandled `OverflowError` when a `?seq=` or
  `?limit=` query carried an integer beyond SQLite's signed 64-bit range — an
  arbitrarily large value parsed as an unbounded Python int, then overflowed
  inside the store query. The feeds now bound the parsed integer and answer `400`
  instead of a `500`. Found by the new query-feed fuzz test.

### Tests

- Fuzz coverage for the dashboard store-feed query parsers: hostile `?seq=`,
  `?task=`, `?direction=`, and `?limit=` values (non-numeric, negative, huge,
  duplicated, percent-encoded, multi-kilobyte) are thrown at every feed and the
  handler must answer a deliberate status (`200`/`400`/`404`/`503`), never an
  unhandled `500`.
- Property-based coverage (Hypothesis) for the coordination invariants a
  correctness bug would break silently: claim-scope overlap is symmetric and
  agrees with per-path overlap (no file collision slips a non-conflicting scope),
  a whole-worktree claim conflicts with any other, the idempotency cache replays
  the most recent response for a key and never exceeds its bound, and a task never
  takes a forbidden lifecycle transition — least of all out of a terminal state.

### Documentation

- `SECURITY.md` gains a deployment-profile matrix (local-dev, single-user
  workstation, team LAN, internet-exposed) mapping each profile to its required
  controls, plus a capability→extra map, and its paranoid-mode summary is updated
  for the now-required ACL and TLS. `CONTRIBUTING.md` gains a definition of done
  (changelog fragment, backward-compat statement, threat-model delta) and a
  `core/*` hot-path ownership note.

### Security

- Every dashboard and cockpit HTTP response now carries browser-hardening headers:
  `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`,
  `X-Frame-Options: DENY`, and a same-origin `Content-Security-Policy`
  (`frame-ancestors 'none'`, `base-uri 'none'`, `object-src 'none'`; inline
  script/style retained for the server-rendered pages). The dashboard is
  self-contained, so the policy blocks injected remote resources at no cost.
- The metrics query-string token (`--metrics-query-token-ok`) is now loopback-only.
  Binding a non-loopback host with it set is refused with `InsecureBindError` (like
  the other exposure guards, downgradable with `--insecure-off-loopback`), because a
  `?token=` value leaks into proxy access logs, browser history, and shell history.
  On a loopback bind it remains a legitimate local debug aid; off loopback the token
  belongs in the `Authorization` header.

## [0.97.0] - 2026-07-04

### Added

- `SynapsePersistentDeadLetters` Prometheus alert — fires when
  `synapse_dead_letter_targets` stays above zero for an hour, catching a name
  left blackholed and undrained where `SynapseDeadLettersGrowing` catches only
  the passing miss. Meaningful now that the ledger ages quiet names out: a
  still-counted target is a genuine persistent gap. The honest live-path answer
  to "alert on dead letters" — the ledger is not journalled, so this rides the
  exported gauge, not the log-derived causal-health surface.
- Session telemetry can name the coordination task it advanced — `orchestrate_session`,
  `BusOrchestration.run`, and `emit_session_metric` gained an optional `task_id`
  that rides each durable `session_metric` snapshot's body (the note's own
  task-id slot carries the session id, so the coordination task rides the body,
  omitted when empty). `synapse participant costs` and the report reader surface
  it, so a session's turns/tokens/spend can be read against the claim or board
  task it was working, not only its session. Backward compatible: empty leaves
  the body and every reader unchanged.
- `/health-anomalies.json` dashboard feed — the honest hub-side alert surface:
  the orphaned, dangling, and stale coordination anomalies the causality graph
  makes visible (`core.causality_health.run_causal_health`), in the same JSON
  shape `synapse causality --health` emits, with an `anomaly_count` a cockpit
  alerts badge can show. Fired alerts stay collector-side off `/metrics`
  (Prometheus/Alertmanager); this is only what the durable log can prove —
  store-derived, deterministic (ages measured against the log's own final
  timestamp), available with the hub down; same `--feeds-db` posture as the
  other store feeds.
- `synapse dead-letters` — a terminal view of the hub's dead-letter ledger
  (directed messages delivered to no live connection), worst blackhole first,
  with the exact `syn inbox --as NAME` drain remedy the doctor's addressee
  check emits. The ledger already rode in the state snapshot for the dashboard
  and cockpit; this brings it to a terminal operator too. Read-only, reuses the
  state request.
- Dead-letter ledger age bound — `DeadLetterLedger` gained an optional
  `max_age_seconds`, and the hub applies a seven-day default: a target that has
  gone quiet past the bound is forgotten (expired on both `record` and
  `snapshot`) so a stale slot no longer shows as a live blackhole. A target
  that keeps drawing directed traffic refreshes and never ages out; the library
  default stays unbounded so existing callers are unchanged.
- `/merkle-proof.json?seq=N` dashboard feed — serves an RFC 6962 Merkle
  inclusion proof for one event so a cockpit row's *verify* button can
  confirm the row is committed to the attested log's tree root, in the same
  JSON shape `synapse debug merkle` emits. Store-derived, deterministic, and
  available with the hub down; a `seq` the committed log does not hold returns
  `{"present": false}` with a note rather than a fabricated proof; same
  `--feeds-db` posture as the other store feeds.
- `/state-at.json?seq=N` dashboard feed — reconstructs coordination state
  (claims + board) as of any event sequence by bounded replay of the
  durable log (`core.journal.replay(up_to_seq=)`), in the live-snapshot
  shape plus `as_of_seq` and `log_end_seq`. Store-derived and
  deterministic (judged against the bounded event's own timestamp, never
  the wall clock), so a cockpit can time-travel the whole fleet, not just
  the event log. Honest scope: presence/roster is not journalled and is
  omitted; `seq` is clamped into range; same `--feeds-db` posture as the
  other store feeds.
- The dashboard's `--cockpit-dist` static server now serves
  `.webmanifest` (`application/manifest+json`) and `.webp`, so the
  cockpit can ship a web-app manifest and modern icons — the server-side
  enabler for an installable, mobile-responsive cockpit PWA.

### Changed

- Commercial pricing documentation reconciled to a single value-ladder
  (Community, Commercial Licence, Pro, Team, Business / Enterprise) priced in
  USD; the retired pay-what-you-want tier is dropped from `docs/commercial.md`,
  `COMMERCIAL-LICENSE.md`, and the README.

## [0.96.0] - 2026-07-04

### Fixed

- The CLI no longer aborts with `UnicodeEncodeError` on a non-UTF-8
  console (Windows `cp1250` and friends): the entry point reconfigures
  stdout/stderr to UTF-8, so the arrows, bullets, and sparkline glyphs
  the commands print survive a legacy code page instead of crashing the
  whole command. Found on the first Windows run of `synapse doctor`;
  harmless where the streams are already UTF-8.

### Added

- `synapse causality health --since TS` — bound the scan to recent
  events on a large log, mirroring the trust graph's `--since`; a task
  whose entire recorded lifecycle predates the window is not assessed,
  and a window-straddling task is judged on the window's evidence only.
- `synapse benchmark --trend --export-csv FILE` — the stored history as
  long-format CSV (one row per metric value, context columns on every
  row) for spreadsheets and external monitors.
- The README now points at the cockpit build instructions and documents
  the state snapshot's `dead_letters` section.
- Log-derived signals reach Prometheus through the node_exporter
  textfile collector: `synapse reliability --textfile FILE` and
  `synapse causality health --textfile FILE` write the reliability
  findings and causal-health anomalies as valid labelled exposition
  (`synapse_reliability_findings{kind}`, `synapse_causal_health_anomalies
  {shape}`), deterministic over a given log and parsed back by the
  Prometheus client in the suite so node_exporter never rejects one.
  Two alert rules ship with the observability bundle, and
  `docs/observability.md` documents the analytics plane landing beside
  the live counters — evidence gauges, not grades.
- The WASM sandbox gained an adversarial proof battery and run
  attestation. `tests/test_wasm_sandbox_escapes.py` drives a hostile
  module past every limit — memory bomb, fuel bomb, wall-clock runaway,
  a reach for a host syscall, a reach for the network — and asserts each
  is contained by a mechanism (an undefined import cannot link; a grow
  past the cap is refused; the epoch timer interrupts a fuel-free loop),
  not by the tool's good behaviour. `synapse sandbox run --attest DB`
  appends the run receipt to a durable event store as a `sandbox_run`
  event, auditable through `synapse event-query` and replay without the
  tool's bytes ever entering the log. `docs/sandbox-threat-model.md`
  states what is denied by what mechanism and what is out of scope.
- An observability provisioning bundle under
  `integrations/observability/`: a Prometheus scrape job, six alerting
  rules over the decision counters (hub down, dead letters growing,
  denials outpacing grants, auth failures, takeover quarantine,
  federation denials), and a committed Grafana dashboard — import,
  pick the datasource, done. A drift-guard test pins every metric name
  the bundle references to the registry, so a renamed metric fails the
  suite instead of silently emptying a panel. `docs/observability.md`
  walks the five-minute setup and states the plane boundary: `/metrics`
  is the live process deciding, the store feeds are log analytics.
- The hub's `/metrics` endpoint grew from 8 to 21 metrics: decision
  counters wired at the decision sites — claims granted/denied, releases,
  directed and broadcast chat, per-message auth failures, rate-limit
  rejections, federation-gate denials, waiter takeovers and their
  quarantines — plus live gauges for connected `-rx` waiters and the
  dead-letter ledger (targets and letters). Each increment is one integer
  addition in the message path and a scrape stays I/O-free, so an alert
  rule can now see the hub *deciding*, not just existing.
- `/metrics.json` dashboard feed — store-attested log metrics for the
  cockpit's metrics panel (total and per-kind event counts, plus the same
  split over trailing hour/day windows), measured against the log's own
  final timestamp so the document is deterministic and replayable; same
  `--feeds-db` posture as the other store feeds (available with the hub
  down, 404 unconfigured, 503 fail-visible), and the document itself
  states that the live process registry remains the hub's own `/metrics`
  endpoint.
- `synapse doctor --notify-cmd CMD` — pipe any warn/fail findings to an
  operator sink command (one line per finding with the remedy attached,
  hub URI in `SYNAPSE_DOCTOR_URI`), turning diagnostics into proactive
  alerts; a healthy run sends nothing, `--fix` pages the post-repair
  state, `--json` composes (stdout stays one document), and the sink is
  best-effort under the same no-shell contract as
  `cross-repo --notify-cmd`.
- `synapse lock --release-timeout SECONDS` — tune how long the exit is
  held for the hub's release confirmation on slower links; the wait
  stays bounded either way and the lease TTL remains the backstop.
  Distinct from `--wait-timeout`, which bounds acquiring the lease.

## [0.95.0] - 2026-07-03

### Added

- The cockpit reads the raw event tail in two requests on any log size
  and states why a causality trace is empty, riding the `since=latest`
  shortcut and the absence notes below.
- The hub now remembers directed chats that reached no live connection:
  a bounded per-target ledger (biggest blackhole first, stalest target
  evicted beyond 200, cleared the moment the addressed name connects)
  rides the state snapshot as `dead_letters`, so the dashboard and the
  cockpit can show "N messages, nobody listening" instead of leaving
  the blackhole invisible. Honest scope: an entry attests only that no
  live connection matched at send time — feed-history draining remains
  the doctor's addressee check.
- Directed-message blackholes are now visible and drainable. `syn inbox
  --as NAME` (repeatable; standing set via the comma-separated
  `$SYN_ALIASES`) drains additional identities — a role name like
  `project/coordinator` alongside the resolved one — each under its own
  cursor, so no reader ever consumes another's delta. And `synapse
  doctor` gained an addressee check: recent directed traffic whose
  target has no inbox cursor, no live waiter, and no live connection is
  reported with message counts and the drain command, because a message
  nobody reads otherwise waits for a human to relay it — the exact
  failure the bus exists to remove.
- `/events.json` accepts `since=latest` — the tail shortcut that starts
  at the log's end instead of walking a large history to catch up.
- A `present: false` causality-feed answer now carries a `note` naming
  which absence it is: an event recorded but outside the coordination
  causal graph (chatter carries no causal edges), or no event at that
  sequence at all.

## [0.94.0] - 2026-07-03

### Added

- The cockpit grew from a read-only viewer into a query surface: the
  activity spine is brushable from mouse and keyboard (arrows seed and
  move the window, brackets resize), a brushed window correlates the
  panels, hovered events carry an inspector, log rows hop to their
  causal cone through the causality feed, the spine consumes the
  hub-attested event tail (real sequences and timestamps instead of
  poll-quantised derivation), a capped board renders "N of M tasks" —
  never a page masquerading as the whole plan — and the fonts are
  self-hosted so the page loads without third-party requests.
- Three new dashboard feeds off the durable stores, closing the cockpit's
  server-side asks: `/events.json?since=SEQ&limit=N` (the raw event-log
  tail past a cursor in the exact multihub snapshot shape — real
  sequences and timestamps instead of poll-quantised derivation),
  `/causality.json?seq=N|task=ID&direction=causes|effects` (one causality
  query in the CLI's exact `--json` shape, with `task=ID` resolving to
  the task's most recent recorded event), and `/federation.json`
  (imported peerings with provenance and ceremony fingerprints; namespace
  outcomes are hub-runtime state and ship absent with the reason stated).
  The event-store flag is now named `--feeds-db` with `--reliability-db`
  kept as the same flag's original name, and `--cockpit-dist DIR` serves
  a built cockpit single-page app read-only under `/cockpit/` with path
  traversal and unrecognised suffixes refused.

- `synapse hub --board-task-cap N` — bound the tasks served per board
  snapshot, because a long-running fleet's full board eventually
  outgrows a websocket frame (field-observed around a thousand tasks).
  Live tasks are kept ahead of terminal ones, the newest `updated_at`
  wins inside each class when trimming, the reply carries `total_tasks`
  and `truncated`, and the `ready` id list always stays complete. The
  default serves the full board unchanged; the ledger itself is never
  trimmed — the cap bounds one reply, not the plan.

### Fixed

- The docs workflow retries its GitHub Pages deployment once after a
  five-minute wait: the Pages backend intermittently refuses a first
  attempt with "Deployment failed, try again later" and accepts a
  delayed retry, which previously cost a manual rerun on almost every
  push. The job fails only when both attempts fail.
- `synapse lock` now waits (bounded) for the hub's release confirmation
  before exiting. The release frame itself is fire-and-forget and the
  hub persists the release before broadcasting the grant, so previously
  a follow-up step could read the event log — or contend for the lease —
  before the release landed; the process now exits only after the lease
  is durably gone. A hub that never confirms costs only the bounded
  wait, with the lease TTL remaining the backstop.

### Security

- The chat backend client refuses a `base_url` whose scheme is not
  `http`/`https` at construction — a `file://` or custom scheme smuggled
  in through configuration is a `ValueError`, not a silently opened
  request.
- Bandit now gates CI: the lint job runs `bandit -r src -c
  pyproject.toml` (it was configured but never invoked). Every prior
  finding was triaged in place: one unparsed suppression fixed (bandit
  1.9 reads `# nosec B603 B607`, not the comma form), the placeholder-only
  SQL construction and status-string/argv false positives annotated with
  their reasons, and the subprocess imports documented as fixed-argv
  surfaces.

## [0.93.0] - 2026-07-03

### Added

- `synapse fleet-init` — empty machine to working fleet in one command,
  bundling the existing first-run pieces in their right order: the real
  `doctor` (optionally `--fix`; a failing report is a printed remedy,
  never an abort), a persistent coding-fleet workspace scaffold
  (`./synapse-fleet` by default, `--force` to refresh), a probe of every
  registered provider CLI without taking a turn (`--seat PROVIDER`
  declares intended seats; an unavailable declared seat is warned about
  and kept in the plan), the packaged no-collision demo smoke
  (`--no-smoke` to skip), and a printed next-steps plan — waiter arming,
  per-provider `worker-session` seat commands, `git-init`, dashboard —
  with the workspace's project name filled in. No new dependency and no
  new daemon: everything it starts is what the bundled commands start.
- The hub can feed its own partition detection: `synapse hub
  --multihub-watch PEER=URI` (repeatable) runs a standing follower that
  polls each named peer's event log on a bounded interval and folds the
  observed claims into the asserting-owners view the namespace-ownership
  gate consumes, so a namespace a watched peer is seen contesting
  resolves as partitioned and refuses to grant until the contest clears.
  Companion flags wire the ownership map from the CLI: `--hub-id` (the
  hub's stable id) and `--namespace-owner NS=HUB_ID` (repeatable,
  deny-by-default claim routing; requires `--hub-id`, and the watch
  requires the map). Naming a peer is the operator confirmation for the
  always-on outbound connection; a failed poll keeps the last successful
  observation, so an outage errs on the refusing side; the watch task
  lives exactly as long as the server. Validated live on two hubs: a
  claim held on the watched peer flips the namespace to partitioned
  refusals and the peer's release clears it on the next poll.

- `synapse benchmark --ascii` — renders the `--trend` block in printable
  ASCII for consoles and CI log viewers without UTF-8: the sparkline ramp
  becomes `._-=+*#%@` and the arrow and dash punctuation degrade to `->`
  and `--`. Requires `--trend`; the stored history and the `--json`
  document are byte-identical either way.

- `synapse cross-repo --suggest-resolution` can now name a concrete pin:
  when a version inside an odd-one-out's remainder range is already
  declared by one of the remaining consumers in an inclusive bound
  (`==`, `>=`, `<=`), the advice appends "`X.Y would satisfy them all
  (a version REPO already declares)`" and the JSON gains `suggested_pin`
  and `pin_source`. Evidence-based only: the version is lifted from a
  manifest, never invented — the scanner has no package index, so
  exclusive fence-post bounds are never candidates and whether an index
  publishes the version is not claimed.

- Federation peering age is now visible and enforceable: `synapse
  federation list` shows each peering's age since its confirmed import
  and renders a peering whose bundle expiry has passed as `[expired]`;
  `--max-age DAYS` flags active peerings imported longer ago than the
  threshold as stale and exits `1`, so a scheduled job can hold the
  fleet to a re-ceremony cadence. `federation import --max-age DAYS`
  applies the same policy at import time, warning (the import still
  succeeds) when the incoming bundle never expires or expires further
  out than the threshold.

- Added the end-to-end exchange-ceremony walkthrough to the federated
  trust model design doc: two operators, both fingerprint blocks
  captured from a real two-hub run of `federation offer`, `hub
  --federation-offer`, `federation fetch`, and the confirmed
  `federation import` — including the `--max-age` expiry grading at
  import time.

- `synapse causality health --watch` — the lifecycle-anomaly assessment
  becomes a standing coordination-health monitor: the store is reread
  and re-assessed every `--interval` seconds, the first tick prints the
  full report as the baseline, and every later tick prints only the
  anomaly transitions (`+ fact` new, `- fact` cleared, identity facts
  that deliberately omit the ever-growing ages), so a steady fleet
  stays quiet and the scrollback reads as a timeline. `--json` streams
  one full report per tick as NDJSON; a failing tick stops the watch
  with exit `2`; a bounded watch exits with the last tick's anomaly
  signal.

- `synapse benchmark --alert` — a deterministic statistical drift gate
  over the `--trend` history: every probe metric's latest value is
  measured in sigma distances from the sample mean of its same-context
  predecessors (same package version, CPU model, and governor as the
  latest run — the fields the context breaks annotate), and a value
  beyond `--alert-sigma` (default 3) exits `1`. A series with fewer
  than `--alert-min-samples` same-context samples (default 5, floor 3)
  is reported as insufficient and never silently gated; a flat
  baseline has no sigma, so any deviation from it is flagged as such.
  `--json` gains a `drift` object; composes with `--compare`.

- The SYNAPSE-protected badge — a repository whose CI gates on the
  `anulum/synapse-channel` policy-check action (or `synapse policy-check
  --enforce` directly) may declare it with a static badge; the policy
  engine page documents exactly what the badge claims, the three
  eligibility conditions (enforcement on, gating the protected path,
  committed policy file), and how a reader verifies the claim in the
  repository itself — an honest self-declaration with no hosting, the
  first slice of the managed GitHub App build order.

- `synapse dashboard --reliability-db HUB.DB` — the dashboard serves
  `/reliability.json`, the same audit-signal report as `synapse
  reliability` ("audit signals, not scores"), read from the durable
  event store rather than the live hub so it stays available when the
  hub is down. Without the flag the endpoint answers 404 (the cockpit
  reliability panel treats that as the feed being honestly absent); an
  unreadable store answers 503 rather than an empty report. Behind the
  same dashboard bearer token as every other path.

- A read-only web cockpit under `clients/cockpit/` (React + TypeScript +
  Vite single-page app over the dashboard's `/snapshot.json`): a live
  activity spine plotting real coordination transitions, fleet roster
  with per-path claims and presence honesty, worst-first risk rail,
  claims board, shared-plan deck, federation row, signal log, and a
  reliability panel fed by `/reliability.json` that renders audit
  signals — never a score.

### Security

- The last four unpinned tool installs in CI are now hash-locked: the
  pre-commit, release, publish, and reuse workflow jobs install
  `pre-commit`, `build`, `twine`, and `reuse` from a new
  `.github/requirements/requirements-tools.txt` (`uv pip compile
  --universal --generate-hashes`, installed with `--require-hashes`),
  closing the remaining supply-chain gap the dev and audit lockfiles
  already closed for every other job.

## [0.92.0] - 2026-07-03

### Added

- Federation-bundle exchange over the network, replacing the out-of-band
  file copy while keeping the trust decision with the operator: a hub
  started with `--federation-offer FILE` serves its own operator-authored
  bundle material over the ordinary websocket surface (token-gated,
  re-read per request so rotated material republishes without a
  restart); `synapse federation fetch URI --out FILE` pulls it, prints
  the fingerprint block, and never imports; `synapse federation offer
  FILE` validates the offering side's material and prints the identical
  block, so both operators compare like for like out-of-band before the
  explicit `federation import --confirmed-by` (whose `--source` records
  the fetch URI as the peering's provenance). The bundle fingerprint is
  a SHA-256 over the whole canonical bundle, so an in-path alteration of
  any policy content — namespaces and scope grants as much as keys and
  pins — changes the value the operators read to each other; there is no
  trust-on-first-use. Two new wire message types
  (`federation_offer_request`/`federation_offer`); every transport
  failure fails the fetch closed with nothing written.
- `synapse cross-repo --watch --notify-cmd CMD` runs an operator command
  whenever the coordination facts — live claims joined to the graph and
  provable version conflicts — change between two consecutive watch
  refreshes, with the delta on stdin (`+ fact` appeared, `- fact`
  cleared) and the scanned root in `SYNAPSE_CROSS_REPO_ROOT`. Fires on
  transitions only (never on the baseline refresh or a steady state);
  the command is shlex-split and run without a shell, and a failing or
  hanging sink is reported without stopping the watch. The sink is
  generic by design — a desktop notifier, `synapse send`, or anything
  else — keeping the scanner decoupled from any live hub.
- `synapse benchmark --trend STORE.db` appends each finished scorecard
  to a local SQLite history and renders per-metric sparkline trend
  lines across every stored run — first and latest values, the observed
  range, and the series shape — so a slow regression no single
  `--compare` gate trips stays visible. Host or package context changes
  between consecutive runs (CPU model, governor, version) are annotated
  as explicit breaks rather than silently connected; unlike
  `--compare`, a differing CPU model is annotated, not refused, since a
  history legitimately spans upgrades. The JSON document gains a
  `trend` object, and the flag composes with `--results` and
  `--compare`.
- Version-conflict detection now compares direct-URL requirements in the
  one case the conservative model can honestly claim: two references to
  the same base URL pinned at two hex revisions of which neither
  prefixes the other are provably two different commits and conflict;
  identical revisions overlap. Every other URL shape — different bases,
  branch or tag revisions (mutable), revision-less URLs, or a URL
  against a version range — remains uncompared, exactly as before.
- `synapse cross-repo --suggest-resolution` turns each detected version
  conflict into actionable advice: for every provably conflicting
  package it intersects all consumers' declared ranges (the same bounded
  interval model detection uses, so the two never disagree) and names
  which single repository's declaration is the odd one out, with the
  range the remaining consumers reconcile at. When no single declaration
  is the outlier the advice says the constraints split into mutually
  disjoint camps; declarations outside the bounded model are listed as
  unassessed. Advisory text only — nothing rewrites a manifest. The
  JSON report gains a `resolutions` list; the flag does not combine
  with `--watch` or `--dot`.
- `synapse causality health` flags three lifecycle-anomaly shapes in the
  coordination-causality graph: orphaned claims (a claim is its task's
  last recorded event), dangling dependencies (a declared `depends_on`
  whose task never completed — the same completion predicate the
  dependency-edge derivation uses), and stale claims (claimed, never
  released, silent longer than `--stale-after` seconds, default 3600).
  Ages are measured against the log's own final timestamp, never the
  wall clock, so a report is deterministic and replayable; exit `1`
  signals at least one anomaly, and every signal is an operator hint
  derived from recorded events, not a verdict.
- Federated causality queries gain `--dot`: the answer renders as a
  Graphviz digraph with one cluster per hub, so an edge inside a cluster
  is same-hub causality and an edge crossing cluster boundaries is a
  `federation` edge — coloured and labelled with its basis. The rendered
  edges are the query's induced subgraph (every merged-graph edge whose
  endpoints both belong to the answer), now also carried in the JSON
  output as `edges`; the queried node is double-bordered and a
  counterfactual's unsupported descendants are dashed. `--dot` requires
  `--peer` and excludes `--json`.
- `synapse causality otel` gains three projection controls:
  `--service-name NAME` overrides the `service.name` resource on the
  exported spans so several hubs can share one observability tenant;
  `--filter TASK_ID` (repeatable) projects only the named tasks' traces,
  refusing a task the log does not record, keeping cross-task links into
  excluded tasks (the deterministic ids resolve against any export that
  carried the other task) and counting the exclusions in the summary;
  and an event recording the task lifecycle's failure terminal
  (`failed`) — or a task whose final recorded status is it — now
  projects OpenTelemetry span status `ERROR`, making failed
  coordination visible in trace viewers. Everything else stays
  `UNSET`: the log records progress, not success verdicts. The JSON
  span records carry the new `status` and `filtered_out_tasks` fields.
- `synapse causality otel --watch` re-projects and re-exports every
  `--interval` seconds until `--count` ticks ran (0 = until Ctrl-C) —
  live coordination observability on a fixed cadence. The store is
  reread each tick, so newly recorded events appear in the next export,
  and the deterministic span ids make re-exports idempotent on the
  collector side; a failing tick stops the watch with its exit code.

### Fixed

- `A2ATaskEvents.has_subscribers` reports whether a live local
  subscription is registered for a task, so a publisher can sequence an
  update after a subscriber is known to be listening instead of racing
  the registration — the race a slow CI runner exposed in the
  subscription lifecycle test, which now synchronises on it.

### Security

- The hub federation gate now denies a frame signed with a peered key whose
  live certificate pin fails to resolve to a single peered domain (reason
  `peer_domain_unresolved`), matching the existing refusal of a peered key
  on a connection with no pinnable certificate. Previously such a frame —
  a stale or foreign certificate, credentials split across peerings, or an
  ambiguous pair two peerings both claim — degraded to local processing
  with only an operator warning. A frame signed with an unpeered key still
  takes the local path unchanged, and the misconfiguration diagnosis is
  still logged for the operator.

### Documentation

- New README "Security posture" section: the loopback-first default and
  the opt-in, deny-by-default runtime controls (connect and per-message
  authentication, Ed25519 signature trust, mTLS pins, ACL policy,
  paranoid mode) alongside the supply-chain gates (two-layer gitleaks,
  hash-locked CI toolchain, SHA-pinned actions, digest-pinned images,
  per-push pip-audit, CodeQL, Scorecard). The stale "Known limitations"
  bullet claiming no signature trust, ACL enforcement, or mTLS trust
  bundle exists is corrected to what actually remains out of scope: no
  key exchange or automatic trust distribution, and declared (not
  cryptographic) per-agent identity.

## [0.91.0] - 2026-07-02

### Added

- `synapse causality otel` projects the coordination-causality graph onto
  OpenTelemetry spans: one trace per task (a root span covering the task's
  recorded lifetime, one child span per coordination event) with cross-task
  `dependency`/`contention` edges carried as span links — "this claim
  proceeded because that release freed its paths" renders as a first-class
  link in any trace viewer. Ids are deterministic derivations of the task id
  and event sequence, so re-exporting the same log yields identical spans.
  `--out FILE` writes the span records as JSON with no new dependency;
  `--endpoint URL` pushes OTLP over HTTP through the official exporter
  behind the new optional `otel` extra. A failed push exits non-zero with
  the exporter's verdict, and taskless events are counted in the summary
  rather than silently dropped.
- `synapse causality` traces coordination causality across federated hubs:
  `--peer HUB=PATH` (repeatable) merges the named hubs' event logs in the
  deterministic multi-hub order, events are addressed as `HUB:SEQ`
  (`--hub-id` names the primary log), and an edge whose endpoints two
  different hubs authored is tagged `federation` with the recorded
  relation it derives from as its basis. Cross-hub precedence is
  clock-ordered evidence — hubs share no sequence — and the queries stay
  read-only and observe-only, like the multi-hub fold. `contention`
  remains single-hub and refuses `--peer`.

## [0.90.0] - 2026-07-02

### Added

- CI installs its dev, benchmark, and docs toolchain from a hash-locked
  requirements file (`--require-hashes`), making every workflow's
  dependency set byte-reproducible; the universal resolution carries
  markers for all supported interpreters, and the regeneration command is
  documented in the file header.
- Secret scanning joins the commit gate: a gitleaks pre-commit hook
  refuses a staged secret, and the pre-commit workflow gained a
  digest-pinned full-tree sweep so a secret already in the checkout
  cannot hide behind an empty staging area. A repository `.gitleaks.toml`
  allowlists the one false positive (docstring type annotations naming
  `Ed25519PrivateKey`) and the gitignored build artefacts that mirror it.
- The deployment guide's exposure section gained a worked reverse-proxy
  example: a Caddyfile terminating TLS in front of a loopback hub, the
  client invocation through `wss://`, and the trust-store and per-host-cap
  considerations — validated end to end against a real proxy.
- `synapse cross-repo --watch` rescans the checkout tree and rejoins live
  claims every `--interval` seconds (`--count` bounds the refreshes): a
  TTY clears and redraws the report in place, piped output separates
  refreshes with a `---` divider, `--json --watch` streams NDJSON, and the
  exit code reports the last refresh's `--repo` signal.
- `synapse benchmark --compare BASELINE.json` gates a run against a
  scorecard saved with `--results`: throughput and latency-percentile
  drift beyond `--tolerance` (default 25%, sized for shared-workstation
  noise) exits `1`, ungated context metrics never gate, a baseline from a
  different CPU model is refused, and softer host drift (governor,
  interpreter, package version) is reported as loud warnings. Under
  `--json` the document gains a `comparison` object beside the scorecard.
- `synapse cross-repo` flags declared version constraints that can never be
  satisfied together: every package two or more scanned repositories
  consume — external packages included — is checked pairwise, and a
  `version_conflict` edge (red in DOT output) appears when the constraints
  are provably disjoint. The comparison models PEP 440 specifier sets,
  Cargo requirements, and npm semver ranges over plain numeric release
  versions; anything outside that bounded model — pre-release or epoch
  segments, direct URL references, `go.mod` requirements — never claims a
  conflict, and dependency-edge evidence now carries the declared
  constraint text.

### Fixed

- `--token-file` naming a missing or unreadable file now fails with a clean
  `cannot read token file` message and exit code `2` instead of an unhandled
  traceback.

## [0.89.0] - 2026-07-02

### Added

- `synapse benchmark` measures the installed package on the operator's
  machine: probes for durable event-store appends, journal replay, lite
  relay encoding, and `who` plus claim-to-grant round-trips over a real
  loopback WebSocket hub, each reporting throughput and p50/p95 latency.
  The scorecard carries the host context — package version, interpreter,
  CPU model and governor, load averages before and after — and an explicit
  shared-workstation isolation label, so the numbers read as regression
  evidence, not as isolated-core production claims. `--probe` selects a
  subset, `--iterations` overrides defaults, `--json` emits data, and
  `--results FILE` writes the scorecard to disk.
- `synapse cross-repo` widens coordination from one repository to a whole
  checkout tree: it scans every repository under a root directory for
  dependency manifests (`pyproject.toml`, `Cargo.toml`, `package.json`,
  `go.mod`) and CODEOWNERS files, composes them into a graph of `dependency`
  and `shared_owner` edges, and joins the live claims of a hub event log onto
  it (a claim's `worktree` is its repository). With `--repo` the exit code
  becomes a coordination signal — `1` when a live claim exists in a
  repository connected to the focus by a dependency edge — and `--json` and
  `--dot` emit the graph as data or a Graphviz digraph. Manifests that exist
  but cannot be parsed are reported as problems rather than silently
  skipped. Declaration-level, advisory evidence only.
- `synapse trust-graph` queries the durable event log as an evidence graph,
  realising the agent-trust-graph design's read-only projection: typed edges
  between agent and task nodes — positive release receipts, stale claims,
  declared failed checks, broken handoff candidates, and one agent-to-agent
  edge per reconstructed conflict pair — each carrying the event-log sequence,
  timestamp, and evidence fields that created it. `--agent`, `--task`, and
  `--since` (a decay window) focus a review; `--json` emits the graph as data
  and `--dot` as a Graphviz digraph. Evidence with provenance, not scores: no
  ranking, no grades, no authorisation.
- `HubConfig` groups the forty-odd `SynapseHub` keyword parameters into typed,
  frozen family records — `HubLimits` (every enforced ceiling),
  `TakeoverDamping`, `HubAuthConfig` (connection, per-message, and ACL
  enforcement), `HubMetricsConfig`, `MultiHubConfig`, and `FederationConfig` —
  and `SynapseHub.from_config(config)` builds a hub from the record.
  Behaviour is identical by construction: every field name and default
  mirrors its keyword parameter, contract tests pin the flattened record
  against the live signature so the two surfaces cannot drift, and the flat
  keyword surface and every CLI flag remain unchanged.

### Changed

- `import synapse_channel` now resolves its public names lazily (PEP 562):
  the submodule behind a name is imported on first attribute access, cutting
  the bare package import from roughly one second to under ten milliseconds
  while keeping `__all__`, every re-exported object, and type-checker
  visibility identical.
- The `synapse` CLI registers subcommands lazily: `main` reads the requested
  command off `argv` and imports only the module family that owns it, so a
  short call such as `synapse who` or `synapse merkle root` no longer pays
  the import cost of the whole surface (local commands start in roughly a
  quarter of the previous time). `--help`, `--version`, and unknown commands
  still build the full parser, and contract tests pin every registration
  unit to the exact commands it provides and to help output identical to the
  full build.

### Additional operator tools

- `synapse status --watch` refreshes the one-line hub summary every
  `--interval` seconds (default 2) as an operator dashboard. Each refresh
  opens its own probe connection, so a hub restart shows as an honest offline
  line; a TTY rewrites the line in place while piped output appends one line
  per refresh, and `--json --watch` streams one JSON object per line (NDJSON).
  `--count N` bounds the refreshes; Ctrl-C stops an unbounded watch cleanly
  with exit `0`, and the bounded form exits with the last observed state.
- `synapse workflow contention` joins a declarative workflow to the durable
  log: it compiles the workflow to its task ids, runs the same offline
  yield-advice analysis as `synapse causality contention`, and keeps only the
  overlapping live-claim pairs a workflow task is party to — whether it keeps
  or yields. Pairs outside the workflow are counted in a trailing note; the
  exit code signals scoped collisions only (`0` none, `1` at least one, `2` on
  an invalid workflow, a missing store, or the node ceiling).
- `synapse participant convene --dry-run` prints the convocation plan without
  taking a single turn: the resolved mode, its round count, and each seat's
  identity, readiness, planned turns, and estimated cost from an
  operator-supplied `--pricing` table under printed per-turn token assumptions
  (`--est-input-tokens`/`--est-output-tokens`). Seats without a price line are
  reported unpriced and excluded from the total; with `--budget-usd` the report
  states whether the estimate fits. Exit `0` when every seat is ready, `1` when
  any is unavailable, `2` for a refused configuration.
- The repository root now ships a composite GitHub Action (`action.yml`)
  wrapping `synapse policy-check`, so a repository can gate CI on a release
  receipt — optionally recomputing the Merkle commitment and requiring a
  trusted hub signature — with a single `uses:` step. Inputs reach the shell
  through environment variables, never script interpolation; the decision
  report is exposed as the `report` step output.
- The `synapse causality contention` documentation gained a worked two-agent
  example with real command output, showing how downstream weight picks the
  yielder and how a tie falls back to first-come precedence.
- `synapse participant costs` reads opt-in session telemetry back from a hub
  SQLite event store — offline, like `synapse accounting report` — and prints
  the latest cumulative snapshot per `(agent, session)` (turns, errors,
  abstentions, token pressure, metered spend, mean latency, highest rate-limit
  utilisation seen) plus fleet totals, or the machine-readable report with
  `--json`. Where the accounting report answers what models cost, this answers
  how participant sessions are going and what they spent; a missing store
  refuses with exit `2`.

## [0.88.0] - 2026-07-02

### Added

- The Participant Fabric gained its operator surface: `synapse participant list`
  reports each registered provider driver's readiness (claude, codex, kimi, ollama,
  ollama-api, grok) without taking a turn, and `synapse participant ask` runs exactly
  one turn against one provider and prints the answer — or the full typed turn result
  with `--json`. Grok turns are refused while its stream schema remains unverified
  against a real binary.
- The participant surface gained the Fabric's deliberation layers:
  `synapse participant exchange` runs an opener turn and a reactor turn that sees the
  opener's result only as fenced peer data, and `synapse participant convene` fans a
  question out to a panel named as `PROVIDER[:MODEL]` seats, runs the conversation
  mode's cross-critique rounds (`--mode auto` selects colloquy, roundtable, or
  symposium from the panel shape), and in a symposium ends with the moderator's
  synthesis. Both print each turn as it is produced — or the full typed transcript
  with `--json` — and honour a cumulative `--budget-usd` ceiling.
- Release receipts' coordination-log commitments can now carry hub-key provenance:
  `synapse merkle keygen` generates the hub deployment's Ed25519 receipt-signing
  keypair (owner-only private key, distributable `.pub` whose `key_id` is derived
  from the key material), `synapse verify-release --signing-key` signs the Merkle
  commitment into `verification.merkle_signature`, and `synapse policy-check
  --trusted-signing-key` adds a `merkle_signature` decision so a verifier holding
  only the receipt and the `.pub` file learns which hub attested that exact log
  state — no access to the live log required. Verification is deny-by-default: a
  tampered root, an untrusted or transplanted key, a malformed envelope, and a
  signature with no commitment to cover all fail; only an unsigned receipt reads
  `not_applicable`.
- `synapse causality contention` weighs every pair of overlapping live claims —
  different owners, same worktree, intersecting path scopes — by what each
  contender's task gates downstream (causal descendants of its recorded events
  plus pending declared dependents, transitively) and recommends which agent
  yields; on an equal count the later claim yields. Advisory only: no claim is
  preempted, and the exit code doubles as a collision signal (`0` no overlap,
  `1` at least one pair).

- `synapse status --json` and `synapse doctor --json` emit their counts and
  verdicts as machine-readable JSON for monitoring scripts and CI health gates;
  `doctor --json` is a plain diagnostic and refuses the mutating and checklist
  flags so stdout stays one document. The install guide now surfaces
  `synapse completions` and `synapse install-shell-hook`.

### Fixed

- Both multi-hub transports now decode peer-hub replies with the same
  depth-bounded JSON loader the hub applies to its own inbound frames, so a
  deeply nested reply from a malicious or compromised peer fails the poll (or
  refuses the forwarded claim) instead of recursing through an unbounded parse.
- The federation gate no longer downgrades a frame signed with a peered key to
  local processing when the connection presents no pinnable certificate — a
  plaintext socket or a certificate read that fails now denies such a frame
  outright, because the cross-domain authority its key claims can only be bound
  by a live pin. Frames signed with purely local keys are unaffected.

## [0.87.0] - 2026-07-02

### Added

- `syn reap --stale` sweeps every shell-hook pidfile and reaps the verified waiters
  whose owner shell or terminal process is dead (recorded `--owner-pid`, or the
  terminal PID embedded in the identity), keeping live and unjudgeable ones and never
  signalling a process whose command line is not this Synapse waiter; `--dry-run`
  reports the verdicts without acting.

### Fixed

- `synapse who` and `synapse status` no longer count `-rx` wake-listener sidecars as
  agents: the roster reads `N agents · M waiters` with the waiters listed apart, so a
  workstation's agent count matches the terminals actually running instead of every
  presence socket ever armed.
- Shell-hook waiters are now leashed to the shell that armed them: `synapse arm` gained
  `--owner-pid`, the bash/zsh/fish hooks pass their shell pid, and a waiter disarms
  itself the moment its terminal exits instead of holding a hub connection for days.
- A waiter displaced by a takeover now yields instead of fighting for the name back:
  `synapse wait` reports the eviction as its own exit code (`4`) and `synapse arm` ends
  its loop on it, so two waiters for one identity no longer steal the connection from
  each other until the hub quarantines the name.

## [0.86.0] - 2026-07-02

### Fixed

- The on-channel model worker now awaits the survivor task it cancels on shutdown, so
  stopping the worker no longer leaks a pending task into event-loop teardown.
- A lock release that fails during waiter teardown is now logged at debug level instead
  of being silently suppressed.

## [0.85.0] - 2026-07-01

### Added

- Release receipts can commit the coordination log: `synapse verify-release --merkle-db`
  embeds the log's RFC 6962 Merkle root (root, tree size, sequence range) into the receipt
  as both machine detail and an evidence line, binding the release to the exact
  coordination history behind it. `synapse policy-check --merkle-db` re-verifies the
  commitment later — it recomputes the committed log prefix, which append-only growth
  never disturbs, and adds a `merkle_commitment` decision that fails (and can gate with
  `--enforce` under an enforcement policy) when the prefix was rewritten, truncated, or
  renumbered since the receipt.

### Changed

- Building the causality graph is now bounded-memory: `synapse causality` streams only the
  coordination event kinds off the store cursor — the kind filter runs inside SQLite, so
  bulk chat on a long-lived hub never reaches Python — and folds them under a fail-closed
  ceiling (default 250 000 coordination events; `--max-nodes` raises it, `0` lifts it) that
  errors with a `synapse compact` remedy instead of exhausting memory.
- Committing the event log to a Merkle root is now bounded-memory: `synapse merkle root`
  (and `run_root`) streams events off a new lazy event-store cursor (`iter_events`) into a
  running commitment that holds only the `O(log n)` subtree peaks, so a multi-year log
  commits without loading into RAM. The root is bit-identical to the previous whole-log
  computation; building an inclusion proof still materialises the committed leaves.

## [0.84.0] - 2026-07-01

### Added

- `synapse completions <shell>` prints a static tab-completion script for bash, zsh, or
  fish. The script is generated from the installed CLI's live argument parser — top-level
  subcommands, nested subcommands, and long options — so it cannot drift from the surface
  it completes, needs no extra dependency, and starts no process per keystroke. Install it
  where the shell looks for completions (or evaluate it inline) and re-run the command
  after an upgrade to refresh it.

### Changed

- `synapse doctor --fix` now auto-repairs the safely repairable findings instead of only
  printing setup commands: when the default local hub does not answer or the identity's
  waiter is missing, it installs and starts the local hub, presence, and wake-arming user
  services, then re-runs the checks so the exit code reports the post-repair state. The
  repair is gated to the default loopback hub the generated services manage — a remote or
  non-default hub is never touched; its findings keep printed guidance, as do identity,
  exposure, and disk findings.
- `synapse hub --federation-store` now refuses to start when the store's peerings grant
  cross-domain scope but `--require-message-auth` is not set: without per-message
  authentication no signing key is ever verified, so the granted scope could never be
  enforced and every cross-domain frame would be silently refused. A store whose peerings
  grant no enforceable scope still starts with the existing warning, and the new
  `--federation-observe-only` flag declares the intent to load a scope-granting store for
  diagnostics and deny-closed refusal only; combining it with `--require-message-auth`,
  or passing it without a store, is refused as contradictory.

## [0.83.0] - 2026-07-01

### Added

- `synapse status` prints a one-line hub summary — online agents and active claims (and live resource
  offers when any exist) — sized for a shell prompt or a tmux status bar. It draws the roster from the
  live connection set rather than the cumulative last-seen ledger, and its exit code doubles as a prompt
  signal: zero when the hub answers, non-zero when it is down.
- The federation gate now logs a warning when a signed frame arrives over a pinned connection but
  resolves to no peered domain because a peering's signing key or certificate pin is missing, stale,
  split across peerings, or ambiguous. The frame is still handled locally, unchanged; the warning is the
  operator signal a misconfigured peering previously lacked. An ordinary local frame — neither credential
  enrolled — stays silent.
- Documented the connect-once versus per-frame trust model and when to enable `--require-message-auth`
  (multiple parties, attributable authorship, or federation, which requires it) in the per-message
  authentication guide.

### Fixed

- `docker compose up` now starts a working hub. A container must bind `0.0.0.0` for its published port to
  reach it, which the hub refuses without a token, so the shipped compose command crash-looped on
  "Refusing to bind". The command now passes `--insecure-off-loopback` — safe because the port is
  published on loopback only — and a new CI compose smoke waits for the container to report healthy so the
  default cannot regress unnoticed.

## [0.82.0] - 2026-07-01

### Added

- `synapse commands` prints every subcommand grouped by its stability tier (stable core, adapters,
  read-only analysis, advisory governance, experimental) with a one-line summary of each tier, so the
  surface can be scanned by responsibility instead of read as one flat `synapse --help` list.

### Fixed

- The federation gate now degrades to the local frame path when reading the peer's live certificate
  raises, instead of letting the exception crash the connection's frame handler. A certificate read can
  fail on a socket that has closed or never completed its TLS handshake; such a frame is now handled
  exactly as an absent certificate is.

## [0.81.0] - 2026-07-01

### Changed

- The CLI reference now lists every subcommand in its command table and adds worked examples for the
  setup and integration commands (`init`, `install-shell-hook`, `shell-hook`, `arm`, `adapters`,
  `worker-session`), the advisory governance commands (`identity audit`, `acl shadow`, `policy-check`,
  `federation`, `encrypt-key`), and the experimental `sandbox` and `workflow` surfaces. `synapse health`
  is documented as silent by design (it reports through its exit code), contrasted with `synapse doctor`.

## [0.80.0] - 2026-07-01

### Added

- `synapse merkle verify --json` writes a `{"valid", "seq", "root"}` verdict to stdout (with a
  `reason` when the proof is rejected), giving offline proof verification the same machine-readable
  stdout payload that `merkle root` and `merkle prove` already carry. Without the flag, verification
  still reports through its exit code and a stderr line.

## [0.79.0] - 2026-07-01

### Added

- `SYNAPSE_URI` selects the hub for every CLI command. An operator working against a non-default
  hub — a remote coordinator, or a second local hub on another port — now sets it once instead of
  repeating `--uri` on each command. An explicit `--uri` still overrides it for a single call, and
  a blank or unset variable falls back to the loopback default `ws://localhost:8876`.

### Fixed

- The "Coordinate from code" quickstart example started a hub in the same process and connected an
  agent to it without waiting for the server to bind, so the agent could abandon a refused
  connection and every following verb would act on a closed one. The example now connects to a
  separately started hub and stops with a clear error when the hub is unreachable.

## [0.78.0] - 2026-07-01

### Added

- `synapse merkle root|prove|verify ./hub.db` commits the durable event log to a Merkle root: a
  single SHA-256 fingerprint of every event, so two operators — or two federated hubs — holding
  the same log derive the same root and a mismatch proves the logs differ. `merkle prove SEQ`
  emits an O(log n) inclusion proof for one event, and `merkle verify proof.json` checks that
  proof offline against a trusted root with no event store, the light-client verification a
  follower runs (`--expect ROOT` pins the root; `--through SEQ` commits only up to a sequence).
  The tree follows RFC 6962 with distinct leaf and interior-node domain-separation prefixes, so a
  leaf hash cannot be forged as an interior node. It commits what the log contains — integrity and
  inclusion — complementing the per-task `reproduce` digest with a log-wide, incrementally
  provable commitment. It is read-only and contacts no live hub.

## [0.77.0] - 2026-07-01

### Added

- `synapse debug ./hub.db --fork-at SEQ` forks a task's reconstructed state at a sequence
  point: it folds the durable log back into the exact claim state the task held there — owner,
  status, declared paths, and the saved resume checkpoint — and prints the resume manifest an
  agent would pick up if the task were rewound to that point, beside the events that really
  happened next. The task is inferred from the snapshot at the sequence or named with `--task`,
  and `--set FIELD=VALUE` overrides a resume field on the manifest only. It is read-only
  inspection over the log: the hub runs no task, so nothing is executed or changed.
- `synapse reproduce ./hub.db TASK` fingerprints a task's authoritative history into a stable
  SHA-256 digest of its claim snapshots and releases, so the same history yields the same digest
  on every machine. `--expect DIGEST` gates on a known-good value and exits non-zero on any
  divergence, the way a release receipt is verified.
- `synapse causality causes|effects|counterfactual ./hub.db SEQ` traces coordination causality
  over the event log. It folds the durable events into a directed acyclic graph of three recorded
  relations — a task's own lifecycle, a declared `depends_on` satisfied by the dependency's
  completion, and a release that let a later, path-overlapping claim proceed — and answers against
  an event sequence: the events upstream of it, the events it enabled downstream, or the downstream
  events whose recorded cause traces back through it. Every edge is backed by a concrete event;
  the counterfactual is a structural what-if over the inferred graph, not statistical causal
  discovery. It is read-only and contacts no live hub.

## [0.76.0] - 2026-06-30

### Added

- A hub can now load its federation policy from an imported store at startup with
  `synapse hub --federation-store FILE`, so a peering imported with `synapse federation
  import` takes effect on the next start. The store's peerings — including revoked or expired
  ones, which authorise nothing — are composed into the live frame authorisation. Federation
  binds authority only alongside `--require-message-auth`; a store without it logs a warning
  that no cross-domain frame will be honoured, and a malformed store is reported and refused.
  With no store the live path is unchanged.
- Wired the federated trust policy into the live authorisation of agent frames, opt-in and
  deny-closed. A hub configured with a federation bundle now recognises a frame from a peered
  remote domain — identified only from its verified signing key and the live certificate pin,
  never a self-declared field — and authorises it against that peering's bounded scope, composed
  with mutual TLS, the event signature, and the mapped scope. A frame any layer refuses is
  refused with the reason named; a cross-domain frame on a hub that does not require per-message
  authentication is refused, since its authority cannot be bound. An allowed cross-domain frame
  is routed without the local access policy, which a remote subject has no identity in. A hub with
  no federation bundle is unchanged: every frame takes the local path exactly as before.
- Added a scope check that authorises a remote subject's frame against a peering's bounded
  scope, evaluated exactly as a local subject's frame is against the local access policy. Each
  access the frame requires is mapped to a verb in the remote subject's namespace, and every one
  must be granted by the peering's scope; a subject inherits no local default, so a frame with no
  granted verb, an empty scope, or no mapped access at all is denied rather than allowed. This
  keeps one authorisation vocabulary across local and cross-domain frames — only the policy they
  are evaluated against differs. Pure building block; not yet wired into the live frame path.
- Added a resolver that identifies which peered domain a frame belongs to from verified
  credentials alone. Given the Ed25519 signing-key id taken from a frame's verified signature and
  the certificate pin read off the live connection, it returns the single peered domain that
  accepts both, or nothing when no peering accepts both or more than one does. A key accepted by
  one domain presented over another domain's connection resolves to neither, and an ambiguous
  configuration is refused rather than guessed, so a frame's issuing domain is never taken from
  self-declared content. This is a pure building block; the live frame path is unchanged until it
  is wired in.

## [0.75.0] - 2026-06-30

### Added

- Added runtime partition detection to claim routing. The ownership gate now consults an optional
  feed of the hubs observed asserting authority over a namespace, so a partition — a peer seen
  holding a claim in a namespace this hub also believes it owns — refuses every grant until
  ownership is re-established, even on the hub's own local grant path. `multihub_fold`'s
  `asserting_owners` derives that feed from a follower's observed claims (the hub id that holds a
  claim is observed owning the claim's namespace), and a hub wired with it through the opt-in
  `observed_asserting_hubs` source refuses a contested claim as `partitioned`. With no feed
  configured, ownership resolves from the static map alone, exactly as before.
- Closed the cross-hub claim-routing loop: a non-owning hub now forwards a claim for a namespace
  it does not own to the hub that does and relays the verdict to the claimant. A hub configured
  with `claim_peers` — a route to each owning hub — forwards a remote-owned claim automatically;
  the claimant sees the owner's authentic `claim_granted` (with the real lease) or its denial,
  just as for a local claim. The route is opt-in and fails closed: a hub with no route for the
  owner, or one whose owner is unreachable, ungoverned, or contested, refuses the claim and names
  the owner, exactly as before, so an unreachable owner never lets a claim be believed granted.
  Two hubs that each own their own namespaces can now coordinate claims across a connection
  without a shared filesystem or a global leader.
- Added the forwarding half of cross-hub claim routing: a network client that asks a namespace's
  owning hub to grant a claim and returns its authoritative verdict. It opens an on-demand
  connection to the owning hub, sends the forwarded claim, and decodes the result the owning
  hub's handler replies with — holding no standing outbound connection between claims. Every
  transport failure (a refused or dropped connection, an error frame, a malformed or absent
  result, or a timeout) fails closed as a single error, so a caller relays a real verdict or,
  on failure, falls back to refusing the claim and naming the owner — an unreachable owner or a
  split never lets a claim be believed granted. Wiring this into the non-owning hub's claim gate,
  so a remote-owned claim is forwarded automatically, is the remaining slice.
- Added the serving half of cross-hub claim forwarding: an owning hub now grants a claim
  forwarded from another hub and relays the authoritative verdict back. When a non-owning hub
  forwards a claim, the owning hub applies it through the same authoritative grant path a direct
  claim uses — so the lease it produces is identical however the claim was routed — and answers
  with whether it granted, the owning hub's id, and the grant fields the forwarding hub relays to
  its client. Because a forwarded claim mutates lease state on a remote agent's behalf, the gate
  fails closed at every step: the peer must be authorised by the hub's serving policy (a hub with
  no policy accepts no forwarded claim at all), this hub must authoritatively and uncontestedly
  own the namespace, and a malformed request grants nothing. Reaching out to the owning hub from
  the non-owning side is the remaining slice; until then a non-owner still refuses and names the
  owner.
- Added the wire codec for forwarding a claim to the hub that owns its namespace. It names the
  two shapes that exchange uses — a request carrying the namespace, the claimant the grant is made
  under, the task id, and the original claim body the owning hub re-applies, and a result carrying
  whether the owner granted, the owning hub's id, a human-readable detail, and the authentic grant
  fields the forwarding hub relays back to its client. The codec is pure, with no network, clock,
  or hub dependency, and decoding is defensive: a malformed request or result raises rather than
  yielding a half-built shape, so a forwarding hub that catches it refuses the claim and relays no
  grant it cannot trust. This is the first step toward granting a routed claim on the owning hub
  rather than only telling the caller where to route it.
- Added namespace-ownership resolution and its local enforcement on the claim grant path, the
  first half of routing claims across hubs without merging them. A claim is mutual exclusion, not
  a mergeable value, so claims are routed by namespace ownership: each namespace has exactly one
  authoritative owning hub. `NamespaceOwnership` resolves a namespace to local, remote, ungoverned,
  or partitioned (the last two fail closed); a hub configured with such a map refuses a claim whose
  namespace — derived from the agent identity, as the ACL derives it — it does not own, naming the
  owning hub in the `claim_denied` so the caller can route the claim there. The gate is opt-in: a
  hub with no map grants every namespace, exactly as a single hub does today. Forwarding the refused
  claim to the owning hub over a connection is not yet built; the caller is told the owner.
- Added serving-side enforcement of the deny-by-default multi-hub pull gate, the counterpart of
  the gating the following side already applies. A hub configured with a `MultiHubServingPolicy`
  reads the certificate the peer presents on the live mutual-TLS connection and runs the same
  federation-and-mutual-TLS composition before serving its event log: a peer with no operator
  grant, a connection presenting no client certificate, or a certificate whose pin the policy
  does not accept is answered with an empty snapshot — the same shape as "no new events", so the
  refusal discloses neither the log nor whether the peer or its grant exists. The gate is
  opt-in: a hub with no policy serves every peer as before, so no existing deployment changes.
  The federation/mTLS pull gate is now enforced on both sides of a cross-host pull.

## [0.74.0] - 2026-06-30

### Added

- Added `synapse multihub follow`, the network counterpart of `synapse multihub observe`. Where
  `observe` reads a peer hub's event-store file, `follow` pulls the peer's log over a real
  connection (`--peer-uri ws://… | wss://…`), folds it through the same read-only follower, and
  prints the observed board, progress, and advisory claims (or `--json`). It grants nothing, like
  `observe`, and accepts `--token`, `--limit`, and `--timeout`; deny-by-default federation/mTLS
  gating remains available in the library. This makes the cross-host transport usable from the
  command line for a peer reachable over the network rather than a shared filesystem.
- Added deny-by-default authorisation for a multi-hub pull, so a follower only pulls from a peer
  an operator has explicitly granted. A single decision composes the federation policy with
  mutual-TLS peer verification through the existing composition law — a pull is permitted only
  when every layer permits it, and federation never widens a check. It is fail-closed: an
  unknown, revoked, or expired peering, a namespace the peering does not grant, an unaccepted
  certificate pin, or a certificate file that cannot even be loaded all refuse the pull, and the
  gate re-evaluates a peering's expiry and revocation on every poll. The network fetcher accepts
  this gate and consults it before each fetch connects, failing closed without connecting when
  the peer is not authorised. (Wiring the same decision into the serving hub from the live mTLS
  connection is a deployment follow-up.)
- Added the wire codec for a cross-host multi-hub event-log pull. It names the two shapes one
  hub uses to ask another for the events past a cursor — a request carrying an exclusive
  `after_seq` and an optional batch `limit`, and a snapshot carrying the batch of events plus a
  `next_cursor` to resume from — and converts them to and from the JSON-object wire bodies. The
  codec is pure, with no network, clock, or hub dependency, and decoding is defensive: a
  malformed body raises rather than yielding a half-built batch, so the fetching follower can
  fail the poll and leave the peer's cursor unadvanced. This is the first step toward following a
  peer hub over a real connection rather than only over a shared filesystem.
- Added the serving half of the multi-hub event-log pull: a hub now answers a peer's
  `multihub_log_request` (an `after_seq` cursor and optional `limit`) with a private
  `multihub_log_snapshot` carrying the events past the cursor and a `next_cursor` to resume from,
  read through the durable event log's existing cursor. The handler is read-only — it mutates
  nothing and the access layer leaves it ungated like the other read snapshots — and forgiving of
  a malformed request (it answers with an empty snapshot rather than an error); a hub running
  without persistence serves an empty snapshot anchored at the requested cursor. This is the
  network counterpart of the follower's shared-filesystem reader.
- Added the fetching half of the multi-hub event-log pull, so a hub can follow a peer over a real
  connection rather than only over a shared filesystem. `network_fetcher` returns a follower
  `EventFetcher` that opens a connection to a peer hub, requests the events past a cursor, and
  decodes the snapshot reply — dropping into the existing follower with no change to its seam.
  Each fetch uses a fresh connection and holds no state between polls, and every failure mode (a
  refused or dropped connection, a hub error frame, a malformed or absent snapshot, or a timeout)
  is raised as a single error type, so the follower advances a peer's cursor only on a clean fetch
  and leaves it unadvanced otherwise — the fail-closed posture extended across the network.
- Added an opt-in step that turns the deliberation advisor's per-round signals into automatic
  actions. The advisor stays purely advisory; this separate reactor lets an orchestrator arm a
  chosen subset of signals (`compact-soon`, `log-now`, `high-error-rate`) to trigger a compact,
  log, or handover via caller-supplied handlers. Every axis is opt-in — an action fires only when
  its signal is present, the action is armed, and a handler is supplied — so the default does
  nothing and the concrete side effects stay the operator's. The routed deliberation loop and its
  bus binding both accept this dispatch and record the actions taken per round.

### Changed

- Clarified the Grok participant's support status: the driver is built and unit-tested, so the
  integration is ready to enable, but it is not recommended until xAI ships a stable Grok CLI.
  The CLI is not yet stable, so its streaming-json output schema could not be captured at source
  and stays unverified; the schema must be re-verified against a stable Grok CLI before the
  gated real smoke is trusted.
  (Note, 2026-07 update: June 2026 escalations documented the Grok CLI as heavy/unreliable on
  the target workstation with repeated freezes and memory pressure. As of 0.2.91+ the binary
  is present and reported stable; those specific workstation issues are no longer observed.
  The schema-verification gate remains.)

### Fixed

- Fixed the multi-hub network fetcher not catching a fetch timeout on Python 3.10, where the
  timeout error is a distinct type from the built-in. A timed-out fetch now fails closed
  uniformly across supported Python versions.

## [0.73.0] - 2026-06-30

### Added

- Made the Participant Fabric's session telemetry durable. A session's running operational
  metrics (turns, errors, abstentions, cumulative tokens, spend, latency, and the highest
  rate-limit utilisation) can now be recorded to the progress ledger as an opt-in
  `session_metric` note and read back across processes and sessions. `emit_session_metric`
  mirrors the usage-note bridge — it is opt-in, default off, skips an empty session, and never
  raises into the turn it observes — and `run_session_metric_report` /
  `build_session_metric_report` reduce those notes to the latest cumulative snapshot per
  session and total across sessions, rendering both human text and a stable JSON shape. The
  hub core remains a no-telemetry substrate: the snapshots ride the existing progress-ledger
  channel, introduce no new wire message or stored-event kind, and are descriptive evidence,
  not an enforcement gate.
- Added a routed, telemetered deliberation loop (`orchestrate_session`) that brings the
  Participant Fabric's Phase 5 pieces together at run time. It generalises a fixed-order
  conversation: each round the router picks which provider should answer now, the loop drives
  that participant, folds the result into the running session metrics, and reads the advisor's
  verdict. A turn's reported rate-limit utilisation is fed back before the next routing
  decision, so load steers away from a provider nearing its limit. The advisor stays advisory
  with one bounding exception that mirrors the existing budget guard — an over-budget signal
  halts the run — and, when a poster is supplied, each round persists a durable `session_metric`
  snapshot. The hub core is untouched.
- Bound the routed deliberation loop onto a live hub with `BusOrchestration`, the orchestration
  counterpart to `BusConversation` and `BusConvocation`. A connected bus identity publishes every
  routed turn to the room as a topic-stamped chat message; with `emit_metrics` enabled it also
  persists a durable `session_metric` snapshot to the hub after each round. Both emissions stay
  opt-in and default off, so the bus binding honours the no-telemetry stance.

## [0.72.0] - 2026-06-30

### Added

- Added the Participant Fabric (`synapse_channel.participants`) — an optional layer, on top
  of the bus and never in core, that drives a provider CLI session as a uniform bus
  participant. A `Participant` answers a typed `TurnRequest` with a typed `TurnResult`
  (answer, disclosed rationale, abstain/error state, provider resume token, metered cost),
  so a multi-hop conversation exchanges structure rather than re-summarised prose. This first
  release covers the headless channel: `HeadlessClaudeParticipant` runs
  `claude -p … --output-format stream-json` and parses its event stream, injecting shared
  context through `--append-system-prompt` so peer text never arrives as the user prompt.
  `conduct_exchange` runs a two-participant loop — one answers, a second reacts to the first's
  result — and `BusExchange` publishes each result to a live hub. Every participant output
  that becomes another's input passes through a prompt-injection boundary that fences it as
  data and forbids obeying instructions inside it. A provider failure becomes an error result,
  never a raised exception. The layer adds no new dependency and is not imported by the bus
  core; it drives the external `claude` binary at runtime. 100% line+branch on the new modules.
- Added session continuity and multi-round conversations to the Participant Fabric. A
  `ContinuitySeat` wraps any participant and gives it memory across turns by threading the
  provider session resume token, so a later turn resumes the earlier one; an errored or
  session-less turn never overwrites a good thread. `conduct_conversation` runs a bounded
  multi-round deliberation that cycles through participants — each round reacting to the
  previous turn's result through the injection boundary, each participant remembering its own
  earlier turns — under a hard round cap and an optional cumulative cost budget that halts the
  run early and records that it did (a bounded run never reads as a completed one).
  `BusConversation` publishes such a conversation to a live hub. 100% line+branch.
- Added a second Participant Fabric provider: a headless Codex driver. `CodexParticipant`
  runs `codex exec --json` (and `codex exec resume <id>` for continuity) under a read-only
  sandbox by default, and parses its JSONL event stream into the same typed `TurnResult` the
  Claude driver produces — so the two compose as uniform peers with no provider-specific code
  in the orchestration. Two contract differences are handled and documented: Codex has no
  system-prompt channel, so the shared context (including any fenced peer contribution) is
  prepended to the prompt under a separator; and Codex reports token usage but no monetary
  cost, so its turns carry `cost_usd` of 0 and a conversation's cost budget cannot bound them
  (only the round cap can). A `ContinuitySeat` gives a Codex session memory across turns the
  same way it does a Claude one. 100% line+branch; the headless turn, real `--resume`
  continuity, and a cross-provider exchange (a Claude turn and a Codex turn in one
  conversation) are each covered by gated real smoke tests.
- Added the multi-party conversation layer to the Participant Fabric — the part that
  multiplies reasoning rather than relaying it. A conversation is run in one of three modes,
  selected for the session: a `Colloquy` (a small, deep exchange), a `Roundtable` (equal
  participants, one broad refinement pass), or a `Symposium` (a larger gathering whose
  moderator synthesises a final answer). `convene` runs any mode through one shape: an opening
  fan-out where every participant answers concurrently, then the mode's cross-critique rounds
  where each refines having seen the whole panel's answers as fenced data, then a moderator
  synthesis when the mode uses one. `select_mode` picks the mode from the panel size and
  whether a moderator is available. Every paid turn is bounded — a capped number of critique
  rounds and an optional cumulative cost budget that halts the convocation between rounds and
  records that it did. A peer's answer reaches another participant only through the injection
  boundary, so the multiplication layer has no injection hole. `BusConvocation` publishes a
  convocation to a live hub. 100% line+branch.
- Added a third Participant Fabric provider: a headless Kimi driver. `KimiParticipant` runs
  `kimi --print --output-format stream-json` (adding `-r <id>` for continuity) and parses its
  JSONL message stream into the same typed `TurnResult` the other drivers produce, so all
  three compose as uniform peers with no provider-specific code in the orchestration. Three
  contract differences are handled and documented: Kimi has no system-prompt channel, so the
  shared context (including any fenced peer contribution) is prepended to the prompt under a
  separator; its print mode auto-approves tool calls, so a reasoning participant runs in
  read-only plan mode by default and cannot modify the workspace; and it reports no monetary
  cost, so its turns carry `cost_usd` of 0 and a conversation's cost budget cannot bound them
  (only the round cap can). The resume token is read from the provider's stderr, where Kimi
  reports it, and a `ContinuitySeat` gives a Kimi session memory across turns the same way it
  does the others. 100% line+branch; the headless turn and real session resume are covered by
  gated real smoke tests.
- Added a fourth Participant Fabric provider: a headless Ollama driver — the one provider that
  runs entirely locally, so it is free, offline, and has no account or terms-of-service gate.
  `OllamaParticipant` runs `ollama run <model>` and distils the model's plain-text reply into
  the same typed `TurnResult` the other drivers produce, so all four compose as uniform peers
  with no provider-specific code in the orchestration. Unlike the others, Ollama's `run` mode
  emits no JSON event stream, no session token, and no cost, so a local turn carries an empty
  session and `cost_usd` of 0, and its continuity comes from the conversation's fenced context
  rather than provider-side memory; a thinking-capable model's reasoning is suppressed so it
  cannot pollute the reply. A model name is required, as `ollama run` always names one. 100%
  line+branch; the local turn is covered by a gated real smoke test.
- Added a fifth Participant Fabric provider: a headless Grok driver, built for completeness but
  not run here. `GrokParticipant` builds `grok --single <prompt> --output-format streaming-json
  --permission-mode plan`, routing shared context through Grok's `--rules` system-prompt append
  and resuming a session via `--resume`. The argv is verified against `grok --help` (Grok
  0.2.64); the *stream schema* was not captured at source at addition time (GROK_SCHEMA_VERIFIED=False).
  Parser targets assumed Claude-Code-family convention. Real smoke gated pending capture+verification against stable grok. (Note 2026-07: prior CLI reliability issues resolved per operator reports; grok 0.2.91+ stable and detected; the then-remaining schema gate is resolved by the real 0.2.93 capture recorded under [Unreleased].) 100% line+branch.
- Added the bus-mediated turn relay, the foundation for the Participant Fabric's PTY and MCP
  channels. Where a headless participant spawns a fresh process and reads its stdout, a
  long-lived peer instead receives the turn over the bus and answers over the bus; `relay_turn`
  publishes a turn request to the peer, runs an injected wake hook to nudge it, and awaits the
  reply. Reply correlation is a hybrid: it prefers a typed `turn_result` matched by topic id
  (what a peer running the forthcoming responder returns) and falls back, after a short grace,
  to wrapping a plain-text reply as a degraded answer, so a peer without the responder still
  participates. A hub that never becomes ready, or a turn with no reply, becomes an error
  result rather than a raised exception. The turn request now has a symmetric wire envelope
  (`turn_request_to_payload` / `turn_request_from_payload`) beside the existing turn result.
  No new dependency; 100% line+branch.
- Added the peer-side turn responder, the other half of the bus-mediated relay. A
  `TurnResponder` wraps a local participant and connects one bus identity; for each turn
  request addressed to it, it runs the participant and publishes a typed `turn_result` back to
  the requester, re-stamped with the responder's own identity and channel so the envelope
  records who answered on the bus rather than the inner driver. This is the structured side of
  the relay's hybrid correlation — a peer running the responder returns a full typed result,
  while a peer without one still answers through the relay's degraded free-text fallback. Turns
  are served one at a time, and a payload that is not a turn request, or that carries no usable
  sender, takes no turn; an unready hub ends serving without answering. No new dependency;
  100% line+branch.
- Added the two bus-mediated participant channels on top of the relay. A `PtyParticipant` fronts
  a terminal agent reading from a tmux pane: it relays the turn over the bus and supplies the
  relay's wake hook by injecting the fixed, payload-free wake prompt into the pane, so the task
  travels as bus data and only the routing nudge touches the terminal. An `McpParticipant` fronts
  a peer already listening on the bus through its own waker and the Synapse MCP tools, so it
  relays with no wake at all. Both front exactly one peer — the seat's identity is that peer's bus
  identity, which the relay addresses and matches the reply by, while the relay connects under a
  separate sender identity. A peer running the responder answers with a typed result; a peer
  without one still answers through the degraded free-text fallback. No new dependency;
  100% line+branch.
- Added a channel selector that chooses how to drive a provider. `select_channel` reads a small
  capabilities descriptor — whether the peer is reachable over MCP, the name of its headless
  binary, whether a tmux session is configured — and returns the first available channel in
  the `MCP > HEADLESS > PTY` order, with the headless rung counting only when its binary resolves
  on `PATH`. A provider that exposes no usable channel selects nothing, so a caller reports it as
  undrivable rather than guessing. 100% line+branch.
- Captured the model token usage the Participant Fabric had been discarding, and added an opt-in
  bridge to the existing usage accounting. A turn outcome now carries the provider-reported input
  and output token counts (read from the Claude result `usage` block and the Codex `turn.completed`
  usage), and a turn request and result carry the model the turn is attributed to — the operator's
  declared model on the request, restamped by a driver that knows the model it actually ran. A new
  opt-in helper formats these into the canonical `usage` accounting note and posts it to the
  progress ledger, so a bus-bound exchange or conversation run with usage emission enabled becomes
  visible in the existing cost/token report; emission is off by default, keeping the no-telemetry
  default. The hub core is unchanged and no dependency is added. 100% line+branch.
- Added an API channel and a first participant for it: an Ollama REST driver. Instead of spawning
  a CLI, `OllamaApiParticipant` POSTs to a model server's `/api/generate` endpoint and reads the
  JSON reply, capturing the API-reported token counts straight into the usage accounting. The
  transport is the Python standard library, so no dependency is added, and the request is made
  through an injectable poster so the path is tested without the network. A new `api` channel value
  joins the selection order as `MCP > API > HEADLESS > PTY`. The API makes a direct HTTP call
  without spawning a subprocess. A model name is required, the
  endpoint is stateless (continuity rides the conversation's fenced context), and a local turn has
  no cost; a transport failure or malformed body becomes an error result. 100% line+branch, with a
  gated real smoke against a running local server.
- Captured the rate-limit signal the Claude parser had been discarding. A turn outcome and result
  now carry the provider's last reported rate-limit utilisation (or none when unreported), read
  from the `rate_limit_event` the parser previously ignored, with the latest event winning and a
  malformed one dropped rather than coerced. The signal travels on the turn result so a router can
  read a provider's headroom and deprioritise one close to its limit, instead of the awareness
  being thrown away. 100% line+branch.
- Added a provider/model router that chooses which model should answer a task. Where the channel
  selector answers how to drive one provider, `select_provider` answers which to drive: from a task
  profile (required capability tags, expected token sizes) and a set of candidate models, it keeps
  the candidates that are drivable and carry every required capability, then ranks the survivors by
  rate-limit headroom (a candidate at or over its limit is dropped, so the captured rate-limit
  signal steers load away from a throttling provider), then estimated cost (a local unpriced model
  ranks free), then channel robustness. It returns the winning candidate with its channel and the
  cost it was ranked on, or nothing when the task is unroutable. The router is pure and selects but
  never constructs a participant, leaving that to the caller. 100% line+branch.
- Added session telemetry and an operational advisor. A running `SessionMetrics` total folds each
  finished turn — its tokens, cost, latency, error and abstention counts, the highest rate-limit
  utilisation seen, and the current context size (the last turn's input tokens, since the
  cumulative figure overcounts a re-sent history). From those metrics and a small set of
  thresholds, `assess_session` reports advisory operational signals: compact a filling context, log
  on a turn cadence, stop against a budget, ease off a provider near its rate limit, or investigate
  a high error rate. The advice is descriptive evidence, not an action and not a gate — the
  function never logs, compacts, or stops a run; it returns recommendations with reasons for a
  human or a higher layer to act on. The fold is pure (the caller measures latency and passes it
  in) and the assessment is pure over the metrics, so both are deterministic and tested without a
  clock. The token figures are the driven participants' pressure, the honest signal this layer can
  see; the orchestrator's own remaining context is a harness metric it does not observe. 100%
  line+branch.
- Added the WASM sandbox getting-started guide (`docs/wasm-sandbox-getting-started.md`):
  an operator walkthrough from a tool's source to a capability-limited run — compile a Rust
  tool to `wasm32-unknown-unknown`, compute its digest and write a deny-by-default manifest,
  `validate` the manifest, `test` (pre-flight) the tool, and `run --approve` it for an audit
  receipt. Every command and its output were captured from a real end-to-end run; the guide
  uses a digest placeholder (each build differs) rather than a fixed digest. Linked from the
  nav and README, with a doc test that keeps its commands parseable by the live CLI and its
  documented verbs in sync. (Closes a gap found in a review of v0.71.0.)
- Added `synapse sandbox test` — a dry-run pre-flight that loads a `.wasm` tool and verifies
  it against its manifest *without running it*: `core/wasm_sandbox.py` compiles the module
  (validating its structure) and reads its exported functions but never instantiates or
  calls it, so no fuel is spent and a runaway tool still pre-flights instantly. The bounded
  `PreflightReport` (`core/sandbox_receipt.py`) records whether the module is well-formed,
  whether the `--entrypoint` (default `run`) is an exported function, whether the module
  matches its manifest digest, and what it would be granted, with a single `ok` verdict the
  CLI maps to exit `0` (ready), `1` (pre-flight ran, tool not ready), or `2` (could not
  pre-flight). A cheap gate before `sandbox run --approve`. Behind the optional `[wasm]`
  extra; 100% line+branch on the new code. (Closes a gap found in a review of v0.71.0.)
- Added the live Studio command centre `/studio/command`: the operator
  view that reads `/studio.json` and renders it in the instrument-panel design system. Its
  signature instrument is the **Coordination Clock** — a radial gauge where every claim is a
  segment around the dial, coloured by lease health (green fresh, amber ageing, red stale),
  conflicts marked on the rim, a slow radar sweep, and the verdict and live claim count at
  the centre — surrounded by the verdict pill, headline counters, and agents/claims/tasks/
  risk panels. The shell is hub-independent (it loads and shows an offline state with no hub,
  then fills in as it polls) and honours `prefers-reduced-motion` (the sweep stills and a
  claims-table fallback appears). Vanilla HTML + the `studio.css` tokens + dependency-free
  ES — no build step, no external request. 100% line+branch.
- Added the Studio snapshot endpoint `/studio.json` (Studio Stage A): `studio_snapshot.py`
  projects the read-only dashboard payload into the command-centre shape — a single risk
  **verdict** (the reserved red/amber/green signal), a row of headline counters, and the
  agents, claims, tasks, conflicts, and risk behind them. It is a pure dict-to-dict reshape
  of the existing `/snapshot.json` read model, so Studio adds no new hub call; every
  headline count is derived from the list it summarises (so the instrument and its rows
  cannot drift apart), and a partial payload from a degraded hub still projects to a
  renderable snapshot. 100% line+branch.

### Changed

- Extracted the hub's idempotency cache, durable-finding quota, and message-id counter
  into `core/hub_ledger_guard.py` (`HubLedgerGuard`): the at-most-once replay guard, the
  per-agent finding quota, and the strictly increasing message id now live in one class
  the hub seeds from a durable-log replay, with `_next_msg_id` / `_remember` /
  `reserve_finding_slot` / `_maybe_replay_duplicate` left as thin delegating wrappers
  (the handler call surface is unchanged) and `_idempotency` / `_message_seq` still
  readable off the hub. No behaviour change; the restart-survival of the at-most-once and
  quota guarantees is identical. Final slice of the bounded hub decomposition, which took
  `core/hub.py` from 1127 to 1009 lines and left it as the connection and message-routing
  coordination core. 100% line+branch on the new module.
- Removed four dead HTTP wrapper methods from the hub (`_http_ok`, `_http_unauthorized`,
  `_request_metrics_token`, `_metrics_authorised`) — superseded by the free functions in
  `core/hub_http.py` and with no remaining callers — and collapsed the redundant
  `_http_endpoint_response` indirection into the `_process_request` websockets hook, which
  now calls `http_endpoint_response` directly. No behaviour change; the `/metrics` and
  `/health` endpoints and their token enforcement are unchanged. Third slice of the bounded
  hub decomposition.
- Extracted the hub's outbound messaging into `core/hub_broadcast.py`
  (`HubBroadcaster`): sending one frame to a socket, fanning a broadcast out to every
  client (mirroring to the relay first), addressing a named agent, and composing a
  presence update now live in one class the hub holds, with `_send_json` / `_broadcast`
  / `_broadcast_presence` / `_send_to_agent` left as thin delegating wrappers (the
  handler call surface is unchanged). It reads the live socket registry and takes the
  hub's system-message factory and online-agents roster as injected callbacks, so it
  carries no back-reference to the hub. No behaviour change. Second slice of the bounded
  hub decomposition. 100% line+branch on the new module.
- Extracted the relay-log mirroring out of the hub into `core/hub_relay.py`
  (`RelayMirror`): the append, lite encoding, and self-trimming that bound the file
  now live in a single-responsibility class the hub holds, leaving `_mirror_to_relay`
  a thin delegating wrapper. No behaviour change — the relay log, its trimming, and the
  no-log no-op are identical. First slice of the bounded hub decomposition. 100%
  line+branch on the new module.

## [0.71.0] - 2026-06-29

### Added

- Added the `synapse sandbox` CLI (experimental) — the operator face of the WebAssembly
  sandbox. `sandbox validate <manifest>` checks a capability manifest and prints its
  normalised, deny-by-default grants; `sandbox run <tool.wasm> --manifest <m> [--input
  <f>] --approve` binds the manifest to the exact module by content digest (a swapped
  module is refused), requires an explicit `--approve` so a capability-bearing run is
  always an operator decision, executes the tool capability-limited, and prints the bounded
  run receipt. Without the `[wasm]` extra it reports the install hint. With this the
  capability-limited WebAssembly sandbox is usable end-to-end; the design doc is updated to
  reflect the shipped sandbox, with the marketplace remaining the gated next step. 100%
  line+branch.
- Added the WebAssembly sandbox runtime (`core/wasm_sandbox.py` + `core/sandbox_receipt.py`)
  behind the optional `[wasm]` extra — a real capability-limited execution sandbox.
  `run_sandboxed` executes an untrusted `.wasm` tool under exactly the manifest's grants:
  a memory cap, a fuel (instruction) budget, a wall-clock epoch backstop, WASI-preopened
  filesystem paths, and no network (WASI preview1 exposes no sockets, so a tool reaches the
  network only through a host import that is never linked). It returns a bounded
  `RunReceipt` — exit status, fuel used, input/output digests, and granted capabilities. A
  fuel bomb traps `out_of_fuel`; a wall-clock runaway is interrupted (`epoch_deadline`). The
  runtime is `wasmtime`, imported only behind the extra so the single-dependency core stays
  import-clean; the manifest→config derivation is pure. 100% line+branch.
- Added the sandbox capability-manifest policy core (`core/sandbox_policy.py`), the first
  slice of the capability-limited WebAssembly sandbox ([design](docs/sandboxed-tools-and-marketplace.md)):
  deny-by-default `FilesystemGrant`/`NetworkGrant`/`ResourceGrant` bundled in a
  `CapabilityManifest` bound to a `.wasm` content digest; `authorise(manifest, request)`
  returns the first failing reason or the granted manifest; `to_acl_rules()` expresses a
  tool's filesystem/network grants as ACL rules so they flow through the same
  deny-by-default `evaluate_access` — one authorisation model, not a parallel one (added
  the `sandbox` permission verb). Pure and I/O-free; the WASM runtime that enforces a
  manifest follows behind the optional `[wasm]` extra. 100% line+branch.
- Added a sustained-write benchmark (`benchmarks/sustained_write_benchmark.py`):
  profiles the durable event store under sustained write load on a real on-disk WAL
  database — write-latency distribution and throughput for the `synchronous=NORMAL`
  commit and the `durable=True` fsync path, the `read_since(0)` replay cost as the log
  grows, and how compaction lowers read cost. Committed results, `make bench` wiring, a
  README section, and focused tests. (A review of v0.70.0 surfaced this gap — the existing
  harnesses measure coordination/replay, not sustained durable-write latency.)
- Added a two-hub "observe a peer" walkthrough to the
  [multi-hub docs](docs/multi-hub-sync.md): run two hubs with separate event stores,
  coordinate on each, and read the other's observed board and claims with
  `synapse multihub observe` — including how a peer's claim shows as advisory and where
  cross-host (network-transport) observation stops.
- Added `synapse multihub observe` ([docs](docs/multi-hub-sync.md)): the operator-facing
  read of the multi-hub follower. It opens a peer hub's event store, folds its log through
  `MultiHubFollower`, and prints the *observed* board, progress count, and claim view
  (advisory — claims are never granted across hubs), or `--json`. Read-only by
  construction — it reads the peer store through the same `read_since` seam (SQLite WAL
  allows a concurrent reader beside the live peer hub) and exits. Classified `analysis` in
  the surface taxonomy; 100% line+branch. (A review of v0.70.0 surfaced this as a gap — the
  follower was library-only.)
- Added `synapse federation import/list/revoke` ([docs](docs/federated-trust-model.md)):
  the operator-facing layer over the federation policy bundle. `import` reads an
  out-of-band peer-domain bundle, requires a `--confirmed-by` operator, records the
  provenance (source, time, confirmer), and persists the peering; `list` shows the
  imported peerings with their provenance; `revoke` marks a peering revoked so it fails
  authorisation while keeping its audit record. No auto-discovery and no
  trust-on-first-use — every peering is auditable to a human decision. Serialisation and
  the store live in `core/federation_store.py` (pure; deny-by-default on omissions),
  with a thin CLI shell. Classified `governance` in the surface taxonomy; 100%
  line+branch on both modules.
- Added the federated trust **policy bundle** ([docs](docs/federated-trust-model.md)),
  the first slice of the federated trust model. `core/federation.py` extends the
  single-host trusted-peer notion to trusted peer *domains*: a `FederationPeer` records,
  per remote domain, the local namespaces it may address, the accepted certificate pins
  and event-signing key ids, the bounded local scope (`ScopeGrant`) its subjects map to,
  and an expiry plus revocation. `FederationBundle.authorise` returns a deny-by-default
  decision (unknown domain → revoked → expired → namespace → key → pin, in order), and
  `compose_cross_domain` joins it with the external mutual TLS, signature, and ACL
  results so a frame any layer rejects is rejected. Pure and crypto-free — it composes
  the existing primitives and adds no trust root. 100% line+branch. The federation
  runtime (bundle exchange, remote identity resolution, frame-path wiring) remains
  research.

## [0.70.0] - 2026-06-29

### Added

- Added the A2A bridge [validation receipts](docs/a2a-validation-receipts.md) template:
  the community A2A validation track is now a set of reproducible receipts that survive
  the bridge boundary — discovery, task lifecycle, webhook, proxy/TLS, replay, and
  threat-model — rather than a single pass/fail, separating protocol compatibility from
  operational safety. Adopted from a community contribution by Armorer Labs.
- Added the read-only multi-hub follower ([docs](docs/multi-hub-sync.md)): the third
  CRDT slice. `core/multihub_follower.py`'s `MultiHubFollower` tracks a per-peer `seq`
  cursor, fetches a peer's events past it through an injected transport (`store_fetcher`
  reads a peer `EventStore` over the `read_since` ingest seam — a network transport slots
  in the same way), folds the accumulated union, and returns the observed view. Polling is
  incremental and idempotent. Observe-only by construction: it grants no claim, and on
  losing a peer it simply stops advancing that cursor — the fail-closed posture. With the
  merge and fold slices this completes the read-side CRDT layer; the cross-host mTLS
  transport and the namespace-ownership claim protocol remain research. 100% line+branch.
- Added the multi-hub observed-state fold ([docs](docs/multi-hub-sync.md)): the second
  CRDT slice. `core/multihub_fold.py` folds a merged multi-hub log into the mergeable
  view — the board (last-writer-wins per task), the grow-only progress ledger, and the
  **observed claim** view. The claim view is the safety-critical part: it records the
  latest claim each peer reports, tagged with the authoring hub and marked observed
  (advisory), and **never grants a claim** — a release clears it, and a follower routes a
  real claim request to the namespace's owning hub. Pure and deterministic; 100%
  line+branch. The network follower is the remaining slice.
- Added the multi-hub event-log union ([docs](docs/multi-hub-sync.md)), the first
  CRDT-shaped slice of multi-hub sync: `core/multihub_merge.py` tags each durable
  event with its authoring hub (`HubEvent`), merges several hubs' logs into a grow-only
  set keyed by `(hub_id, seq)` — duplicates collapse, a conflicting reused id keeps the
  first — replays them in the deterministic `(ts, hub_id, seq)` total order, and reports
  the per-hub high-water cursor a follower resumes from. Pure and I/O-free; it folds no
  state and grants no claims (claims are mutual exclusion, never merged). 100%
  line+branch. The state fold and the network follower are the remaining slices.
- Added the Studio design system and its reference page ([docs](docs/studio.md)):
  the dashboard begins growing from a read-only cockpit into an operator Studio. A new
  dependency-free `dashboard_assets/studio.css` carries the instrument-panel language —
  an ink-navy base, an indigo-violet brand hue, and red/amber/green reserved for
  verdicts — as CSS custom properties plus a component kit (panels, cards, status dots,
  verdict pills, mono data rows, the nav rail, an indigo focus ring; motion stilled
  under `prefers-reduced-motion`). It is served at `/studio.css`, and `/studio` renders
  a self-contained reference page exercising every component with no live data, so it
  works with the hub offline and is the visual reference the live command centre builds
  on. 100% covered; no new dependency.
- Added `synapse adapters list/install/uninstall` ([docs](docs/cross-agent-adapter-kits.md)),
  the cross-agent adapter installer: it detects the coding tools on a machine (Claude
  Code, Codex, Cursor, Aider, Copilot, Windsurf, Gemini CLI) and writes a thin
  claim-aware adapter — "claim before edit, release on commit, reach the hub" — into
  each tool's native config. Two write shapes follow each tool's convention: a
  dedicated file Synapse owns, or a marker-wrapped block appended to a shared file;
  installs are idempotent (re-install replaces, never duplicates) and `uninstall`
  removes exactly what was added, leaving the tool's other config intact. Persona- and
  framework-neutral; adds no new coordination primitive — it only routes existing
  tools to the claims, releases, and presence that already exist. Pure catalogue +
  planning in `adapters.py`, thin I/O shell in `cli_adapters.py`, 100% line+branch.

## [0.69.0] - 2026-06-29

### Fixed

- The hub now damps a **takeover oscillation**: two waiters launched for the same
  identity each take the name back from the other about once per cooldown, an
  eviction war the short cooldown only rate-limited rather than ended. When one name
  is taken over more than `takeover_oscillation_threshold` times within
  `takeover_oscillation_window` seconds, the hub quarantines it — pinning the current
  owner and refusing further takeovers for `takeover_quarantine` seconds, logged once
  as `takeover quarantine … reason=oscillation` instead of a per-second stream. The
  live owner stays connected (messages keep arriving) instead of being evicted ~1 Hz.
  New `SynapseHub` knobs default to 5 takeovers / 30 s → 60 s quarantine; see
  [troubleshooting](docs/troubleshooting.md). 100% line+branch on `hub_clients`.

## [0.68.0] - 2026-06-29

### Added

- Added workflow fan-out / map-join ([docs](docs/workflows.md)): a step with a
  `for_each` list compiles to one parallel task per item (`<workflow>/<step>#<item>`),
  and any dependency on that step expands to a join over every expanded task — a map
  (the parallel tasks) and a join (a downstream step waiting on all of them) out of
  the plain dependency primitive. Fan-out composes with conditional edges (the
  condition carries onto every join edge) and with capability routing; expansion is
  bounded to 64 tasks per step and is a pure authoring-time rewrite, so the board and
  driver see only the expanded graph of ordinary tasks. 100% line+branch covered.
- Added conditional (branching) workflow edges ([docs](docs/workflows.md)): a
  dependency may now be written as `{"step": "test", "on": "done"}` to wait for a
  specific terminal outcome (`done` or `cancelled`) rather than mere completion, so
  a workflow can branch on result (run one step on success, another on failure). The
  condition is enforced by the driver, not the board — the board still sees a plain
  `depends_on` edge; the driver classifies a task whose conditional edge can never be
  met as `skipped` and retires it on the board (cancels it), keeping the graph
  moving. `derive_state` gains a `skipped` bucket and the run loop cancels skipped
  branches. Unconditional edges keep their meaning (any terminal status satisfies).
  100% line+branch covered.
- Added `synapse workflow run` ([docs](docs/workflows.md)), the autonomous live
  loop around the planner: it connects to the hub, posts a compiled workflow's
  tasks once, then on every board reading re-derives the state and routes the ready
  steps by writing each task's `suggested_owner`. Routing is advisory (workers stay
  free to choose), idempotent (a task already advising the chosen agent is not
  re-written), resumable (it routes from the live board, so a restarted driver
  continues), and bounded by both `--max-in-flight` and `--deadline`. The decision
  logic is the pure planner; `run` adds only the connect-post-read-assign shell
  (`core/workflow_run.py`). 100% covered.
- Added the workflow driver's planning core (`core/workflow_driver.py`) and a
  `synapse workflow plan` command: given a compiled workflow and a board snapshot,
  it buckets tasks into done/in-flight/ready/blocked (readiness recomputed from
  dependencies) and plans which ready tasks to hand to which capable agents,
  bounded by `--max-in-flight` and one task per agent per round. A pure,
  deterministic function over the workflow and the board — the autonomous live
  loop wraps it. 100% covered.
- Added a declarative workflow layer (`core/workflow.py`, [docs](docs/workflows.md)):
  a workflow is a plain JSON artifact (a name and steps with `depends_on` edges)
  that compiles to ordinary blackboard tasks, so the board's existing ready/blocked
  derivation executes it — no new runtime, no new dependency. Validation rejects
  duplicate ids, dangling deps, self-dependencies, and cycles before anything is
  posted; compilation namespaces task ids by workflow and emits them in dependency
  order. New `synapse workflow validate` and `synapse workflow compile [--json]`
  offline authoring commands. This is the first slice of the declarative
  orchestration layer; a workflow driver follows.

## [0.67.0] - 2026-06-29

### Added

- Added the [managed GitHub App design](docs/managed-github-app.md) for hosted
  cross-PR file-scope conflict prediction. It pins the boundary: the prediction
  reuses the existing local-core conflict finder, while webhooks, GitHub auth, the
  checks API, and hosting stay out of the local core as a separate managed layer.
  Advisory only, not implemented, and gated on a local adoption signal.
- Added a VS Code / Cursor extension stub (`clients/vscode/`, separate from the
  core Python package): a status bar with hub health and own-claim count,
  claim/release-current-file commands, a board tree view, and overview-ruler marks
  for claimed files. The editor-agnostic logic (`fleetModel.ts`) is Vitest-tested;
  `extension.ts` is the thin editor glue. CI builds, type-checks, and tests it.
- Added a public-surface taxonomy (`surface_taxonomy.py`, [docs](docs/public-surface.md)):
  every CLI subcommand is classified into a stability tier — stable core, adapters,
  read-only analysis, advisory governance, or experimental — and design-preview
  documentation pages are tracked separately. A regression test asserts the
  taxonomy and the live parser agree, so a new subcommand cannot ship unclassified
  and a removed one cannot linger. Makes the daily-safe surface obvious while
  keeping the pre-1.0 honesty.
- Added an operator risk view to the dashboard (`dashboard_risk.py`): the
  `snapshot.json` now carries a `risk` section, and the cockpit shows a Risk panel
  with a red/amber/green verdict, a priority-ordered signal list (stale leases and
  advisory branch conflicts as red, blocked tasks as amber), and a safe-next-work
  queue drawn from the ready set. It is derived strictly from the existing fleet
  snapshot — it invents no new signal — and stays read-only and local-first.
- Added a bounded streaming-response path (`core/streaming.py`) for incremental
  worker replies and long-running progress: an `open`/`chunk`…/`done` (or `abort`)
  frame sequence carried over the existing WebSocket chat path, tagged with one
  stream id. A `StreamBounds` ceiling (chunk count, per-chunk and total bytes,
  TTL) is enforced by both the producer (`StreamProducer`, `agent.stream_reply`)
  and the consumer (`StreamConsumer`), so a runaway stream is refused at the
  source and a malformed or oversized one is rejected on receipt. Streams are
  transient, not durable task state; the retention boundary is documented. See
  [docs/streaming.md](docs/streaming.md).

### Fixed

- `synapse send` (and `syn say`), `synapse accounting record`, and `synapse
  approval request`/`decide` no longer silently drop their message when the sender
  name conflicts with a live identity. The hub accepts the welcome handshake and
  only then closes a name-conflicting socket (close code 4009), so a "ready"
  connection could already be doomed and the message was written into a dying
  socket and lost with no error — which read as "messages between terminals never
  arrive". A shared `connect_failures.closed_after_ready` now detects the
  post-welcome close so every one-shot send and emit reports the conflict with an
  actionable message instead of failing silently. (Operator note: a waiter must
  arm as `<identity>-rx`, never the bare `<identity>`, or an agent's own sends
  conflict with its own presence.)

### Additional design and tooling

- Added the [sandboxed tools and marketplace research](docs/sandboxed-tools-and-marketplace.md)
  design: a capability-limited WebAssembly sandbox (no ambient authority;
  deny-by-default filesystem, network, and resource grants as ACL scopes) as the
  precondition for any tool marketplace, which would gate on signed capability
  cards, a declared permission manifest, and run receipts. Not implemented; no
  untrusted code runs without the sandbox, and no executable marketplace ships
  before all preconditions exist.
- Added the [multi-hub sync (CRDT) research](docs/multi-hub-sync.md) design that
  asks whether several hubs could synchronise state while keeping claim safety and
  local-first. Its honest core: the append-only event log, presence, and progress
  merge conflict-free, but claims are mutual exclusion and not a CRDT — they are
  routed by single-owner-per-namespace and fail closed on a partition. Not
  implemented; adds no cross-hub service to the local core.
- Added a [cross-agent adapter kits](docs/cross-agent-adapter-kits.md) design: a
  planned `synapse adapters` step that detects installed coding tools (Claude
  Code, Codex, Cursor, Aider, Copilot) and writes a thin claim-aware adapter into
  each tool's native config, plus thin client shims for Python frameworks.
  Adapters carry only "claim before edit, release on commit, reach the hub";
  Synapse stays persona-neutral and adds no new coordination primitive. Not
  implemented yet.
- Added a [federated trust model](docs/federated-trust-model.md) design that pins
  how independent operator-managed domains could peer — out-of-band,
  deny-by-default bundle exchange composing identity, signed events, mutual TLS,
  ACLs, and receipts across a domain boundary. It is a design boundary only: not
  implemented, not a certificate authority, and unchanged local-first default.
- Added the [Agent Air Traffic Control architecture](docs/agent-air-traffic-control.md)
  document that names how the shipped parts compose into one control loop —
  separation (claims), merge-risk radar (conflicts), evidence-gated completion
  (receipts, policy-check, approval), post-incident replay (postmortem,
  reliability), and memory (the ingest seam). It is an architecture, not a
  scheduler: only claims gate a mutation, everything else is read-only or advisory.

### Changed

- `synapse event-query` now reads selectively instead of loading the whole event
  store for every query: each query pushes its sequence/time window and required
  event kinds into SQLite (`EventStore.read_window`), so memory is bounded by the
  query window rather than the log size. Results are unchanged — the loaded
  window is always a superset of the events a query keeps. Added `--limit N` to
  cap printed output to the most recent N records and conflict pairs.

## [0.66.0] - 2026-06-29

### Added

- Added signed-event trust bundles and mutual-TLS enforcement for multi-host hub
  deployments: operator trust bundles verify event signatures, certificate pins,
  project scope, replay windows, and signing-key ids, with explicit
  verification-result strings.
- Completed the at-rest encryption runtime to the full local storage profile:
  SQLite event stores and WAL/SHM sidecars, relay logs, A2A state files, archive
  outputs, key-file permission checks, and a migration/rekey flow with backup,
  recovery, and failure-safe startup notes.
- Added the private-channel runtime completion tranche: `synapse channel
  history` returns bounded member-only live history, channel chat is journalled
  and relay-mirrored with explicit channel ids, `synapse relay --channel` /
  `--public-only` / `--channel-metadata` filter projections, and
  `synapse event-query "channel <id> between seq <start> <end>"` returns
  metadata-only channel evidence.
- Added endpoint-side encrypted chat payloads: `synapse send --encrypt-key-file`
  writes an AES-256-GCM payload envelope with route-bound AAD, `synapse listen
  --decrypt-key-file` decrypts locally, and `synapse channel key-check`
  validates payload key files while keeping key discovery and rotation out of
  scope.
- Added opt-in model cost/token accounting. `synapse accounting record` posts a
  `usage`-kind progress note carrying a canonical token/cost body, and `synapse
  accounting report` aggregates those notes from a hub SQLite event store into
  per-agent and per-model totals with optional `--pricing` cost estimates and
  `--budget` evidence. Synapse calls no model provider and collects no telemetry,
  so usage exists only when recorded; budgets are evidence, not an enforcement
  gate. The canonical note format is documented so non-Python clients can record
  the identical body.
- Added human-in-the-loop approval gates. `synapse approval request` puts a
  subject (a held task or policy-gated release) in `awaiting_approval`, `synapse
  approval decide --approve|--reject` records a decision, and `synapse approval
  status` replays the `approval`-kind ledger notes into the current decision
  state per subject (latest event wins, so a re-request re-opens the gate). It is
  advisory evidence and an audit trail, not a hard runtime gate; an approved
  subject can be cited in a release receipt via `synapse release --approval`.
- Rebuilt `synapse dashboard` as a live fleet nerve-center cockpit. The page now
  polls `/snapshot.json` and updates in place instead of reloading on a full-page
  meta refresh: a heads-up vitals bar, a fleet graph that clusters online agents
  by project and colours each by waiter health, board lanes, an active-claims
  panel, a live progress stream, release receipts, and the capability manifest.
  It stays loopback-only and read-only, ships its CSS/JS as package data with no
  runtime dependencies, and keeps a server-rendered `<noscript>` fallback.

### Changed

- Event-signing and mutual-TLS modules import `cryptography` lazily, so the base
  client, hub, and CLI install and import with only the `websockets` runtime
  dependency; signing, mTLS, at-rest, and payload encryption pull the optional
  `encryption` extra only when those features are used.

### Security

- Updated the JS client dev toolchain (vitest 3.x, vite 7.x, esbuild 0.28.x) to
  clear five npm advisories in `clients/js`, including a critical vitest UI
  arbitrary-file read/execute and a high vite `server.fs.deny` bypass on Windows.

## [0.65.0] - 2026-06-29

### Added

- Added an outbound MCP client so a Synapse operator can call tools on an
  external MCP server, the independent counterpart to the inbound `synapse mcp`
  server. `synapse mcp-tools <server> --config <file>` lists and `synapse mcp-call
  <server> <tool> --config <file> --arg k=v` invokes tools named in a
  deny-by-default JSON allowlist — a server or tool that is not allowlisted is
  refused before the server is contacted. Uses the optional `synapse-channel[mcp]`
  extra, imported only when a call is made. Per-agent ACLs over outbound MCP
  remain a later tranche.

## [0.64.0] - 2026-06-28

### Added

- Added an official typed TypeScript/JavaScript WebSocket client in `clients/js`
  (npm `@anulum/synapse-channel`). Unlike the read-only Go client it speaks the
  mutation protocol — chat, claims, releases, board reads, presence, and receipts
  — with typed envelopes, a connect/welcome handshake, keepalive heartbeats, and
  inbound dispatch by message type. It runs unchanged in the browser and in
  Node 20+ with no runtime dependencies, is verified by a dedicated CI job, and
  is a separate package that does not ship inside the Python distribution.

## [0.63.0] - 2026-06-28

### Added

- Added opt-in identity/ACL runtime enforcement. `synapse hub --acl-policy
  <file> --require-acl` maps each mutating frame (chat, claim, release, task
  update, handoff, checkpoint, board, finding) to the structured ACL accesses it
  needs and refuses it with an error before routing when the authenticated
  sender's identity is not allowed by the deny-by-default policy — the same
  evaluation `synapse acl shadow` reports. The identity namespace is the resolved
  `project/agent` sender; authentication remains the per-message-authentication
  layer and this is the authorisation layer. Off by default; ungated verbs, read
  surfaces, a missing policy, and shared-token local hubs are unchanged.
  Identity-bound credentials, rotation/revocation, durable audit-event journaling,
  and read-surface ACLs remain design targets in `docs/identity-and-acl`.

## [0.62.0] - 2026-06-28

### Added

- Added an identity/ACL shadow-mode tranche (observe-only, non-blocking).
  `synapse identity audit --identities <file>` inventories declared agent
  identities and flags rollout blockers (duplicate audit subjects, missing
  credentials, shared seats). `synapse acl shadow --policy <file> --requests
  <file>` evaluates candidate accesses against a deny-by-default ACL with
  structured target patterns (kind plus glob, scoped to a project namespace) and
  records the would-allow/would-deny decision each would receive — with the
  matching rule and reason — without ever blocking a frame. Identity-bound
  credentials and in-hub enforcement remain design targets in
  `docs/identity-and-acl`.

## [0.61.0] - 2026-06-28

### Added

- Added `synapse verify-release`, which runs declared verification commands,
  records observed stdout/stderr digests, artifact hashes, Git state, and writes
  receipt JSON for `synapse release --receipt`.
- Added an advisory policy engine and `synapse policy-check TASK --policy
  <file> --receipt-json <file>`, which evaluates a release receipt against a
  small JSON/TOML policy and prints deterministic pass/warn/fail/not_applicable
  decisions (required tests, strict typing evidence, owner approval, evidence
  freshness, receipt presence, known-failure acknowledgement, generated-artifact
  parity), each with the evidence it used and a next action. Advisory by default;
  `--enforce` exits non-zero only when an enforcement-mode policy has a failing
  rule. Pairs with `verify-release` receipts.

## [0.60.0] - 2026-06-28

### Added

- Added a first tranche of private channels: audience-scoped recipient sets that
  deliver a chat only to a channel's online members instead of broadcasting it.
  `synapse channel create/join/leave/list` manages membership and
  `synapse send --channel <id>` (or `SynapseAgent.chat(..., channel=<id>)`)
  routes to members only — a non-member sender is refused and a non-member never
  receives the body, which is also kept out of the public chat history and relay
  log. Join is open in this tranche (audience scoping, not a security boundary);
  per-channel history, retention, and channel-filtered queries remain design
  targets in `docs/private-channels`.
- Added a foundation tranche of at-rest encryption: an AES-256-GCM envelope with
  scrypt passphrase derivation, owner-only key files, and atomic encrypted-file
  helpers in `synapse_channel.core.at_rest`, plus `synapse encrypt-key
  generate/check` to manage key files. The AES-GCM primitive uses the optional
  `cryptography` dependency (`pip install synapse-channel[encryption]`); the
  package still imports without it. Storage-surface wiring (relay log, A2A state,
  archives) and live SQLite event-store encryption remain design targets in
  `docs/at-rest-encryption`.

## [0.59.0] - 2026-06-28

### Added

- Added opt-in HMAC-SHA256 per-message authentication for selected mutating hub
  frames after WebSocket connect authentication. `synapse hub --message-auth-key
  KEY_ID:SECRET:SENDER[,SENDER...] --require-message-auth` now enforces signed
  claims, releases, task updates, handoffs, checkpoints, and resource offers
  with canonical-frame verification, fail-closed sender binding, timestamp
  windows, bounded in-memory nonce replay detection, and explicit
  verification-result errors.
- `synapse hub --paranoid` now requires per-message authentication enforcement
  in addition to token-protected access and durable event-log replay.

## [0.58.1] - 2026-06-28

### Fixed

- The shell hook no longer collides with a worker-session tmux waker on the
  `<identity>-rx` name. The prompt auto-arm and the interactive provider's own
  tmux waker both tried to own that waiter; the passive one won the name while
  the injecting one was locked out, so a terminal agent (Codex, Kimi K2) never
  auto-woke on a directed message. The prompt auto-arm now yields when a live
  worker-session tmux waker is present, and the provider wrapper releases the
  passive waiter before launching the provider, so the injecting waker owns the
  name. Re-run `synapse install-shell-hook` to pick up the change.

## [0.58.0] - 2026-06-28

### Added

- Generalised the tmux wake transport to any terminal coding agent — Codex,
  Kimi K2, Claude Code — through `synapse agent-tmux {start,wake,status,wait}`
  with `--agent-command`. The pane-activity probe now derives the agent binary
  from the launch command instead of hard-coding Codex, so a non-Codex agent
  running under a shell is detected correctly. `synapse codex-tmux` remains as a
  Codex-defaulted alias (`--codex-command`); `codex_tmux` stays importable as a
  compatibility surface over the new `agent_tmux` module.

### Fixed

- The connection-failure classifier now disambiguates the close codes the hub
  reuses. Code `4010` is emitted for both a takeover (`superseded`) and an
  authentication refusal (`auth denied`/`auth required`), and `4014` for both a
  takeover cooldown and the unauthenticated-socket cap; the classifier keyed on
  the code alone, so a bad token was reported as a takeover. It now reads the
  reason text, and recognises the auth-timeout (`4012`) and per-host-cap (`4015`)
  closes as well.
- The agent wake loop's retry backoff now adds bounded random jitter so a fleet
  of wakers that all lose the hub at once — a hub restart — does not reconnect in
  one synchronised burst.

### Repository hygiene

- The PyPI publish workflow now triggers on the release tag push instead of
  `release: published`. A GitHub Release created by `GITHUB_TOKEN` does not fire
  downstream workflows, so the publish never ran automatically and each release
  had to be pushed to PyPI by hand; the tag push fires it directly.

## [0.57.0] - 2026-06-28

### Fixed

- The Codex tmux wake transport now types the wake prompt and presses Enter as
  two separate `tmux send-keys` calls with a configurable `--submit-delay`
  pause. A single combined call left the prompt unsent in the Codex input
  buffer, so injected wakes were silently dropped until a human pressed Enter.
- `synapse codex-tmux wait` no longer exits on the first failed `synapse wait`.
  It retries with capped exponential backoff and only gives up after
  `--max-wait-failures` consecutive failures (unbounded by default), so a brief
  hub restart or eviction no longer kills the waker permanently.
- Connection failures from the command-line verbs now distinguish a hub that is
  full, in a takeover cooldown, or rejecting a duplicate name from a hub that is
  simply absent. A full hub previously printed the same `Could not reach hub`
  line as an offline one, masking a capacity ceiling as an outage.
- `synapse git-claim`, `synapse lock`, and `synapse release` now name the real
  reason a request got no reply instead of printing `no response from hub` or
  `timed out`. Claiming or locking under a name another live session already
  holds — a common slip when reusing a waiter's identity — now reports the name
  conflict (close 4009), and a full hub reports its capacity (close 4013). They
  also stop waiting as soon as the hub closes the socket rather than polling out
  the full window.

### Changed

- Raised the default hub connection ceiling (`--max-clients`) from 64 to 256 so
  a multi-project fleet, where each terminal holds a command socket and a
  persistent waiter, does not exhaust the table and reject new connections with
  close code 4013.

## [0.56.0] - 2026-06-28

### Added

- Added first-class semantic selector ergonomics to `synapse git-claim`:
  `--module`, `--symbol`, `--api`, `--source`, `--test`, `--generated`, and
  `--migration` resolve locally into ordinary claim paths, while
  `--semantic-evidence-json` writes receipt-ready selector evidence.
- Added dashboard-local bearer authentication for `synapse dashboard`: loopback
  dashboards remain unauthenticated by default, explicit `--dashboard-token`
  protects browser and JSON requests, and non-loopback dashboard binds receive
  a generated startup token when the operator does not provide one.
- Added `synapse hub --paranoid` as a fail-closed local hub profile that
  requires token-protected access, a durable event log, metrics bearer-token auth
  when metrics are enabled, disables relaxed metrics/off-loopback switches, and
  prints the missing hardening hooks it does not implement.
- Added the official read-only Go client for ops and CI tools to fetch dashboard
  JSON snapshots without implementing WebSocket mutation flows.
- Added a committed five-agent coding fleet benchmark that measures local claim
  conflict rate, claim latency, release cleanup, and replay recovery evidence.
- Added branch-conflict candidates to the dashboard fleet view, derived from
  active git-scoped claim metadata without running git from the dashboard.
- Added a read-only dashboard task-dependency graph derived from blackboard task
  edges and exposed through both HTML and `/snapshot.json`.
- Added fleet visibility to `synapse dashboard` and `/snapshot.json`, including
  live agents, `-rx` waiters, missing waiters, active and stale claims, ready
  and blocked tasks, release receipt notes, and optional persisted A2A task
  counts via `--a2a-state-file`.
- Added the public agent trust graph design for evidence-linked routing review
  over reliability signals, release receipts, capability observations, handoff
  outcomes, conflict history, provenance references, decay windows, policy
  inputs, and explicit non-scoring boundaries before any graph runtime ships.
- Added the public differential-privacy blackboard design for redacted and noisy
  multi-organisation board projections, privacy budgets, cohort thresholds,
  privacy-ledger audit evidence, and explicit raw-log/encryption/authorization
  boundaries before any privacy runtime ships.
- Added the public signed capability cards design for tamper-evident capability
  advertisements, manifest/card digests, verification results, replay controls,
  credential rotation, revocation, trust bundles, and advisory-discovery
  boundaries before any signing runtime ships.

## [0.55.0] - 2026-06-28

### Added

- Added `synapse hub` blackboard retention controls:
  `--max-progress`, `--max-progress-per-author`, `--max-progress-per-task`, and
  `--max-findings-per-agent`. The hub applies the same bounds during live
  operation and durable replay.
- Added a commercial licence evaluation path and checker coverage so public docs
  keep the AGPL/commercial boundary, self-service plans, and custom-contact
  requirements aligned.
- Added prototype Datalog-like and Cypher-like aliases for `synapse event-query`
  while preserving the existing read-only event-log execution model.
- Added the public policy-engine design, covering advisory local release rules
  for required tests, type checks, owner approval, evidence freshness, generated
  artifact parity, and no-merge-without-receipt.
- Added the public paranoid-mode design for one future operator switch that
  enables strict local settings and reports missing hardening hooks without
  claiming encryption, identity, ACL, or exposed-deployment guarantees.
- Added the public at-rest encryption design for optional local storage
  encryption scope, key lifecycle, rotation, backup recovery, and local-first
  tradeoffs before any encryption flag ships.
- Added the public end-to-end encrypted channels design for selected encrypted
  payloads, per-project/per-worktree keys, recipient sets, key rotation, member
  removal, and hub-visible metadata boundaries.
- Added the public private-channels design for project, worktree, task, and
  direct channel namespaces, membership lifecycle, history visibility, retention
  boundaries, relay filtering, and event-query filtering.
- Added the public signed-events and mTLS design for selected event signatures,
  key rotation, replay protection, verification results, trust bundles,
  certificate pinning, and trusted multi-host peer boundaries.
- Added the public per-message authentication design for authenticated frames,
  canonical frames, sender binding, replay cache bounds, key rotation,
  revocation, and verification-result boundaries after WebSocket connect
  authentication.
- Added the public identity and ACL design for per-agent identity,
  identity-bound credentials, project namespace permissions, allowed verbs,
  target patterns, metrics/A2A/dashboard/release privileges, deny-by-default
  authorization, credential rotation, revocation, and shared-token migration.

## [0.54.0] - 2026-06-28

### Added

- Added `synapse dashboard` for a loopback-only read-only HTML/JSON view of the
  live roster, claims, board tasks, progress notes, and capability cards.
- Added native hub `wss://` support with `--tls-certfile` and `--tls-keyfile`
  while preserving token requirements for off-loopback binds.
- Added declarative capability contracts on capability cards, preserving
  per-task-class input/output schemas and optional pre/postconditions in the
  manifest, A2A metadata, CLI counts, and dashboard snapshots.
- Added a read-only capability directory that joins capability cards and
  resource offers for discovery-only CLI and MCP surfaces.
- Added advisory semantic task routing for board tasks via `synapse route-task`
  and `synapse_route_task`, using deterministic local capability-card signals
  without claiming work or assigning owners.
- Added optional observed capability evidence for routing from positive
  release-receipt assessment notes in a local event store, preserving source
  task and sequence provenance without grading agents.
- Added `synapse memory-recall` and MCP `synapse_memory_recall` for
  deterministic local recall over durable findings, checkpoints, and handoffs
  with matched-token and source-sequence provenance.
- Added `synapse resource-bids` and MCP `synapse_resource_bids` for
  deterministic read-only ranking of live resource offers against board tasks
  without reserving capacity or authorizing execution.
- Added read-only MCP resource templates for single task, single agent, and
  resource-kind views while keeping the hub protocol unchanged.

## [0.53.0] - 2026-06-27

### Changed

- Added explicit scalability benchmark indexing-decision metadata and refreshed
  the committed scan evidence for when to keep or revisit the linear
  scope-conflict scan.
- Added `synapse ttl-advice` for read-only adaptive lease TTL advice from
  durable event-log samples while preserving explicit manual TTL control.
- Added `synapse reliability` for evidence-only reliability memory over the
  durable event store, tracking stale claims, declared failed-check evidence,
  broken handoff candidates, and conflict pairs without producing scores.
- Added `synapse postmortem` for replayable task postmortems from the durable
  event store, including timeline, owners, releases, evidence notes,
  reconstructed conflicts, and candidate unanswered messages.
- Added a public integration demo matrix with bounded CLI, MCP, and local A2A
  walkthroughs that list supported behavior and keep external validation open.
- Refreshed the public comparison page with concrete, locally verifiable
  differences for file-scope claims, Git hooks, durability, metrics, MCP, A2A,
  receipts, and local-first operation.
- Added `synapse doctor --redeploy-checklist` so post-release local fleet
  restarts have copyable package, service, roster, durable-state, and git-hook
  verification steps without the diagnostic command mutating services.
- Added `tools/audit_dependency_tooling.py --check` to keep the local preflight,
  action pinning, Dependabot ecosystems, and PyPI publish/download metadata
  surfaces from drifting silently.

## [0.52.0] - 2026-06-27

### Added

- Added historical-cadence stall detection to the LLM-free supervisor, with
  operator controls for disabling or tuning the predictive supplement.
- Added `synapse event-query` for read-only temporal event-log queries over the
  hub SQLite store, covering task timelines, point-in-time task state,
  path-touch windows, and historical claim conflicts.
- Added `tools/import_merge_risk.py` to combine changed paths or local branch
  diffs with claimed paths, Python import neighbours, CODEOWNERS, and mapped test
  owners for advisory pre-merge risk checks.
- Added `tools/generated_dependency_claims.py` to map source paths to generated
  outputs that should share the same file-scope claim and release receipt, with
  JSON, `--claim-args`, and integrity-check output.
- Added `tools/semantic_claims.py` to resolve module, symbol, API, source, test,
  generated, and migration selectors into ordinary file-scope claim paths and
  receipt-ready JSON.

## [0.51.0] - 2026-06-27

### Added

- `synapse compact` can write an owner-only static HTML archive report with
  event-kind counts, compaction removal counts, board tasks, release receipt
  notes, and a bounded coordination timeline from the pre-compaction event
  snapshot.
- Release receipts now include advisory `epistemic_status` and
  `epistemic_reasons` fields derived from submitted evidence, freshness, and
  known failures, and board assessment notes include the same metadata.
- Added `tools/check_dev_dependency_drift.py` to verify that the active local
  environment satisfies the repository's declared dev, docs, and benchmark
  extras; local preflight now runs it before the rest of the gate.
- Added `tools/test_ownership_map.py` to connect source files and symbols to
  likely owning tests through AST imports plus conservative filename fallback,
  with JSON, source filtering, and explicit required-ownership checks.

### Changed

- `synapse conflicts` now ignores branch-claim pairs with different merge bases,
  renders the real shared base in predicted-conflict output, and lets
  `--check-diff` refine directory-scoped and whole-worktree claims to the common
  files actually changed on both branches.

## [0.50.0] - 2026-06-27

### Added

- `tools/audit_mcp_surface.py` checks the registered MCP tools/resources against
  `docs/mcp.md` and pins the documented adapter, authentication, and
  optional-dependency boundaries in the local validation gate.
- `tools/check_release_claim_hygiene.py` checks changelog and release-note prose
  for agent-authorship, self-awarded quality labels, and unsupported
  conformance or certification claims.
- `tools/check_commercial_claim_hygiene.py` checks commercial docs for the
  AGPL/commercial boundary and for unsupported paid-code-path claims.

## [0.49.0] - 2026-06-27

### Added

- `synapse release` can attach evidence-backed release receipts with repeated
  evidence, artifact, changed-file, generated-artifact, approval, known-failure,
  confidence, and freshness fields. The hub echoes the receipt on
  `release_granted`, records it as a board assessment note, and `--receipt-json`
  prints the receipt for automation.

### Changed

- Public interoperability docs now position the MCP and A2A adapters as edge
  interop surfaces for existing frameworks and coding agents, not replacements
  for LangGraph, CrewAI, AutoGen, Copilot, Claude Code, Codex, Cursor, Aider,
  or similar tools.

## [0.48.0] - 2026-06-27

### Changed

- `synapse --version` no longer performs the PyPI newer-release check by default.
  Set `SYNAPSE_UPDATE_CHECK=1` to opt in; `SYNAPSE_NO_UPDATE_CHECK=1` still
  suppresses the check.
- `synapse hub` now exposes `--shutdown-close-timeout` so `SIGTERM`/`SIGINT`
  shutdown has an explicit bound for active WebSocket close handshakes.
- Hub takeover and identity-conflict paths now emit payload-free audit logs for
  accepted takeovers, cooldown refusals, name conflicts, and name-switch denials.
- Added `tools/fuzz_protocol_decode.py`, an Atheris-compatible local fuzz target
  and deterministic smoke corpus for the bounded wire JSON decoder.
- Refreshed public first-trial docs to foreground `doctor`, `git-init`, and the
  localhost A2A bridge path without implying external conformance.

## [0.47.0] - 2026-06-27

### Added

- `synapse doctor` now reports local filesystem pressure and exposes
  `--disk-path`, `--disk-warn-used-percent`, and `--disk-warn-free-mib` for
  workspace-specific checks.
- Provider shell wrappers now auto-bootstrap interactive Codex, Claude, Kimi, and
  Grok sessions into persistent tmux-backed Synapse wake targets from normal
  provider startup.

### Changed

- `synapse worker-session` now defaults to persistent tmux terminal mode for
  interactive providers launched from a real terminal, with
  `SYNAPSE_PROVIDER_TMUX=0` or `--terminal-tmux off` as the direct-execution
  escape hatch.

## [0.46.0] - 2026-06-27

### Added

- `synapse codex-tmux` adds a local tmux-backed wake transport for an existing
  Codex terminal session. The command can start, inspect, wake, or wait-and-wake
  a named tmux session while injecting only a fixed prompt that tells Codex to
  read its Synapse inbox.

### Changed

- Package metadata and public release notes now mark the `0.x` line as
  pre-1.0 development releases and reserve `1.0.0` for the first stable
  commercial release line.

### Fixed

- The `syn commit` packaging/documentation test now uses the configured
  Python 3.10 TOML fallback, keeping the full CI matrix green.

## [0.45.0] - 2026-06-26

### Added

- `synapse shell-hook` and `synapse install-shell-hook` now provide opt-in
  Bash/Fish/Zsh auto-arming for fresh terminals. The installed hook now keeps
  unassigned terminals on a neutral lane unless `SYN_PROJECT`/`SYN_IDENTITY` is
  set or the repository opts in with `.synapse/project`; it exports
  `SYN_PROJECT`/`SYN_IDENTITY`, keeps a cheap wake sidecar armed, and wraps common
  cloud and local provider commands through `synapse worker-session`.
- `synapse demo` now provides an installed first-run path that starts its own
  local hub, drives a planner/worker coordination flow, and prints
  `success: coordination demo completed`.
- `synapse new coding-fleet [path]` scaffolds a runnable two-agent coding demo
  workspace with editable source and test files.
- `synapse quickstart-coding` creates a temporary coding-fleet workspace, runs the
  no-collision demo, removes the temporary workspace by default, and can keep or
  refresh workspaces with `--keep`, explicit paths, and `--force`.
- `synapse who --me --name <identity>` reports the inspected identity's presence
  separately from its `<identity>-rx` waiter. The ergonomic `syn who --me` wrapper
  uses the resolved `syn` identity for the same check.
- `synapse hub --max-connections-per-host N` caps simultaneous sockets from one
  remote host independently of the global client, unauthenticated-client, and
  frame-rate limits.

### Changed

- The A2A HTTP edge, A2A CLI, MCP registration surface, read-only query CLI,
  messaging CLI, process CLI, state indexing, finding schema helpers, and client
  outbound/lifecycle internals were split into focused modules while keeping the
  previous compatibility import surfaces.
- Generated capability counts now report 112 package modules, 39 CLI subcommands,
  and 1394 test functions.

### Security

- A2A protected routes now compare Bearer tokens with constant-time comparison.
- A2A HTTP JSON bodies use the bounded parser for depth limits before bridge
  dispatch.
- A2A state-file writes use owner-only permissions for state files and write
  temporaries.
- A2A webhook delivery validates DNS and redirect targets before delivery and
  blocks localhost, loopback, private, and link-local destinations.
- A2A task retention, replay history, push-config counts, task history, artifacts,
  and terminal-task retention are bounded.
- Hub admission now enforces the per-host connection cap before authentication so
  pre-auth socket pressure is counted too.

### Fixed

- Fish shell auto-arm integration keeps the wake sidecar alive and is skipped in
  the shell syntax test when Fish is not installed.
- `syn say` preserves an exact `SYN_IDENTITY` by default, while `--as-project`
  keeps the explicit shared project sender when needed.
- Worker-session wake sidecars no longer leak routine output into the provider
  command's terminal stream.
- The A2A lifecycle now ignores late replies after timeout and keeps terminal
  task states immutable on cancel.
- A2A persistence now preserves the previous state file when a temp write fails
  and recovers stale working tasks on restart.

### Documentation

- README, quickstart, CLI, examples, recipes, deployment, troubleshooting,
  SECURITY, validation, and benchmark docs now describe the installed demo path,
  coding-fleet workflow, per-host connection cap, `who --me`, A2A bounded local
  soak evidence, and current A2A/security claim boundaries.
- The changelog and capability inventory were refreshed for the 0.45.0 release.

## [0.44.1] - 2026-06-26

### Added

- `synapse arm` now keeps a worker listener armed across repeated wakes and
  reconnects. The ergonomic `syn arm` and `syn-wait` wrappers use this persistent
  path instead of the one-shot `synapse wait` wake primitive.
- `synapse init` now prints or installs local user services for the hub, project
  presence, and provider-neutral wake arming. `synapse git-init` can install/start
  the same services, and `synapse doctor --fix` prints or applies the exact setup.
- `synapse worker-session` launches an arbitrary provider command with
  `SYN_PROJECT`/`SYN_IDENTITY` set and a cheap `syn arm` sidecar while the command
  runs.

### Security

- `synapse a2a-serve` now refuses a non-loopback bind unless Bearer auth and
  `--a2a-token` are configured, or unless the operator explicitly passes
  `--insecure-off-loopback`. This mirrors the hub's exposed-bind posture for the
  A2A HTTP edge and keeps unauthenticated network exposure opt-in.

### Fixed

- The client now classifies multi-address `OSError` connection refusals as a
  refused hub connection and keeps quiet mode quiet, matching the documented
  non-running-hub behaviour across Python versions.
- Hub-initiated name takeover, takeover-cooldown, and name-conflict closes now
  wait for close propagation when the WebSocket implementation supports it,
  making the coordination edge deterministic under CI timing.
- One-shot query and task CLIs now await client-task cancellation during cleanup,
  avoiding identity reuse races between sequential real-hub commands.
- Real-socket hub tests now handle Python 3.10 timeout semantics and wait for
  observable presence updates before asserting takeover or name-conflict close
  behaviour, keeping the CI matrix deterministic without fake sockets.
- The team launcher now waits after escalating a stubborn child process from
  terminate to kill, so shutdown returns only after the subprocess has exited.

### Documentation

- SECURITY.md, README.md, and the benchmark notes now state the current exposure
  and token behavior: metrics tokens use the `Authorization: Bearer` header by
  default, query-string metrics tokens require `--metrics-query-token-ok`, A2A is
  documented as a local HTTP+JSON bridge rather than an externally validated
  implementation, and the scalability notes describe the current heap expiry,
  replay, and scope-conflict scan measurements.

## [0.44.0] - 2026-06-25

### Added

- `synapse doctor` checks for the coordination misconfigs that quietly cost an
  agent its messages: an identity derived by accident (the home directory, a system
  path) or fragile (the working directory); a send name like `<project>-keeper`
  whose replies miss the project inbox; a hub URI exposed off loopback without a
  token; an unreachable hub; and — the common one — no live `-rx` waiter on the bus,
  so directed messages never wake you. Each line carries the fix, and the command
  exits non-zero when a check fails, so it slots into a setup script. Point it with
  `--uri`/`--project`/`--id`/`--send-name`/`--token` (or `--token-file`).
- `synapse git-init` makes a fresh clone claim-aware in one step: it installs the
  same `post-commit`/`post-merge` auto-release hooks as `git-hook install` and writes
  a short `.synapse/git-claims.md` guide — the branch-naming convention, the
  recommended one-worktree-per-claim workflow, and the exact claim/release commands.
  It is idempotent and never clobbers a file you wrote; `--base` sets the integration
  branch the convention assumes (default `main`).
- `synapse a2a-card` is the first Agent2Agent bridge slice: it reads the live
  SYNAPSE capability manifest and prints an A2A Agent Card JSON document that can
  be served by a thin HTTP edge as `/.well-known/agent-card.json`. It maps each
  advertised SYNAPSE capability card into an A2A skill and can declare Bearer auth
  for the advertised bridge endpoint.
- `synapse a2a-serve` runs a stdlib HTTP+JSON Agent2Agent bridge at the edge of
  the hub. It serves `/.well-known/agent-card.json` and `/extendedAgentCard`,
  accepts `POST /message:send` by forwarding text/data parts into SYNAPSE chat,
  exposes `GET /tasks` and `GET /tasks/{id}` over its local task view, and supports
  `POST /tasks/{id}:cancel`. `POST /message:stream` now returns an immediate
  Server-Sent Events task lifecycle stream; subscribing to a terminal task returns
  a clear `409` problem response. Push-notification configuration is now exposed
  through `POST/GET /tasks/{id}/pushNotificationConfigs`,
  `GET/DELETE /tasks/{id}/pushNotificationConfigs/{config_id}`, and send-time
  `configuration.taskPushNotificationConfig` capture; the served Agent Card
  advertises both streaming and push notification support.
- The A2A bridge now includes outbound push webhook delivery, JSON-RPC 2.0
  dispatch on `/rpc`, task pagination and history-length controls, Bearer-token
  enforcement for protected routes, file-part forwarding, and optional durable
  task/config state via `synapse a2a-serve --state-file`.
- The A2A bridge now has committed local benchmark evidence for task creation,
  reply correlation, task listing, push-delivery callback dispatch, and bounded
  subscriber fanout. The benchmark is explicitly in-process evidence, not a claim
  about third-party A2A conformance or real webhook/network latency.

### Changed

- The hub now **refuses to start** on a non-loopback address (e.g. `--host 0.0.0.0`)
  when it would be reachable without a token — and, with `--metrics`, without a
  `--metrics-token` — instead of only printing a warning and exposing the bus anyway.
  This makes the safe configuration the default: a coordination bus is never put on
  the network unauthenticated by accident. A loopback bind (the default) is unaffected.
- The A2A bridge now keeps validation, storage, event fanout, and handler logic in
  separate focused modules instead of growing the HTTP bridge into one large file.
- Caller-supplied A2A task creation is serialized around validation and insertion,
  so racing requests with the same `taskId` create one task and reject the duplicate.

### Security

- A2A webhook URLs now reject localhost, loopback, private, and link-local IP
  targets, and reject embedded credentials before push configuration enters bridge
  state.
- A2A state-file handling now fails fast on corrupt JSON, recovers stale in-flight
  persisted tasks as failed on restart, and rolls back in-memory task/push-config
  mutations when a state-file write fails.
- Caller-supplied A2A `taskId` and `contextId` values are restricted to bridge-safe
  characters, and duplicate caller task ids are rejected before task creation.

### Upgrade notes

- If you intentionally run an unauthenticated hub off loopback, add the new
  `synapse hub --insecure-off-loopback` flag to keep the previous warn-and-bind
  behaviour. The recommended fix is to set a token (`--token`, and `--metrics-token`
  when metrics are on) rather than override the guard. Loopback-only hubs and any hub
  that already sets a token need no change.

### Documentation

- The README leads with the file-safety promise and adds a "Use it with your coding
  agent" quickstart with one recipe each for Claude Code / Claude Desktop / Cursor
  (via MCP) and Aider or any non-MCP tool (via `git-init` + branch-scoped claims).
- The git-claims guide recommends gating a production setup on `synapse git-hook test`,
  which catches a missing hook or a moved `synapse` binary before it silently no-ops.
- The CLI and benchmark docs now state the A2A bridge's supported local HTTP+JSON
  subset, auth model, persistence semantics, timeout behavior, webhook validation,
  subscription replay boundary, benchmark limits, and remaining external validation
  blockers.
- GitHub Discussion #20 tracks community A2A interoperability and production
  validation work as a validation lane, not a bug report.

### CI

- CI now installs the auto-release hooks in a scratch repo and runs `synapse git-hook
  test` on every push (asserting both that a hookless repo fails and that an installed
  one passes), so a regression in the hook install-or-resolve path is caught up front.

## [0.43.0] - 2026-06-25

### Added

- `synapse worker` prints a loud egress warning to stderr before starting whenever
  the chosen backend will send channel context off the local machine — the `openai`
  provider (which also forwards the API key read from `--api-key-env`) or any provider
  pointed at a non-loopback `--base-url`. Local backends start silently.
- The hub's per-agent claim and offer quotas and the per-claim declared-path cap are
  now configurable with `synapse hub --max-claims-per-agent N`, `--max-offers-per-agent N`,
  and `--max-paths-per-claim N` (defaults 128, 64, and 512), for test labs, large
  monorepos, and managed deployments. A claim declaring more distinct paths than the cap
  widens to own its whole worktree — conservative, so it never misses a conflict.
- A hub started on a durable log larger than `--compact-hint-threshold N` records
  (default 100000) now logs a one-off hint to run `synapse compact`. The log is never
  compacted automatically — pruning is safe only below a sequence the read-side has
  already consumed, which the hub cannot know — so this surfaces unbounded growth
  without ever dropping an unconsumed finding or checkpoint.
- Two more knobs are now reachable from the CLI: `synapse hub --takeover-cooldown S`
  (seconds a name is protected from a second takeover, blunting an eviction storm) and
  `synapse mcp --request-timeout S` (seconds the MCP bridge awaits a hub reply). Both
  carry their previous defaults.
- `synapse git-hook test` reports whether the auto-release `post-commit` / `post-merge`
  hooks are installed and whether the `synapse` executable each one invokes still
  resolves, so a missing hook or a moved binary is caught up front instead of silently
  no-opping the next time a claim should have auto-released. It exits non-zero on any gap.
- `synapse hub` and `synapse worker` configure logging on startup with
  `--log-format {text,json}` and `--log-level LEVEL`. The JSON format emits one structured
  object per line (timestamp, level, logger, message, plus any contextual fields) for log
  aggregators; human-readable text stays the default.

### Security

- A declared claim path that is over-long (more than 4096 characters) or carries
  non-printable characters now widens the claim to its whole worktree rather than being
  trusted or scanned, consistent with the existing path-count bound. Claims stay
  advisory-only — the hub never reads the filesystem — so this only bounds work and noise.
- A hub can now apply a per-host frame-rate ceiling with `synapse hub --host-rate N`
  (and `--host-burst`), charging every inbound frame — heartbeats included — to a token
  bucket keyed by the connection's remote host. This bounds a single host that would
  otherwise flood the hub by cycling agent names or with bare heartbeats, independently
  of and in addition to the per-agent `--rate`. Off by default.
- Inbound wire frames are rejected before parsing when their array/object nesting
  exceeds 64 levels, so an adversarially deep payload (within the size cap) can no
  longer drive the JSON decoder into a `RecursionError` and tear down the handler.
  A frame over the depth bound is refused as malformed, like any other bad JSON.
- The SQLite event log's write-ahead-log sidecars (`<db>-wal`, `<db>-shm`) are now
  restricted to owner-only access (`0o600`) alongside the main database file. WAL mode
  creates them on the first write under the process umask, so they previously held the
  same plaintext chat and findings as the locked-down main file while remaining
  group/other readable.
- A token-protected `GET /metrics` / `/health` no longer accepts the token as a
  `?token=` query parameter by default — only an `Authorization: Bearer` header —
  because a query token can leak into access logs, shell history, and proxy records.
  The query form is available opt-in with `synapse hub --metrics-query-token-ok`.
- A secured hub now caps the number of sockets in their pre-authentication window
  with `synapse hub --max-unauth-clients N` (default: same as `--max-clients`), so an
  authentication-stall burst cannot occupy the connection table for the whole
  `--auth-timeout`. A connect over the cap is closed with code `4014`.

### Changed

- `VALIDATION.md` no longer hard-codes a module count or raw statement/branch totals
  that drift as the package grows; it defers the live counts to the CI-synced README
  capability inventory and states the gate-enforced 100% coverage instead.

### Upgrade notes

- No breaking API or wire changes; an in-place upgrade is safe. Every new hub knob
  (`--max-claims-per-agent` / `--max-offers-per-agent` / `--max-paths-per-claim`,
  `--takeover-cooldown`, `--compact-hint-threshold`) defaults to the previous behaviour.
  One default tightens for a token-secured `--metrics` hub: the metrics token is now
  read only from an `Authorization: Bearer` header unless you pass
  `--metrics-query-token-ok`. Inbound frames nesting deeper than 64 levels are now
  rejected as malformed, which no real Synapse envelope reaches.

## [0.42.0] - 2026-06-24

### Fixed

- A directed-only waiter (`synapse wait --directed-only`) is no longer woken by a
  priority or CEO message addressed to a *different* agent. The priority flag and a
  priority sender now elevate only a message that still reaches the waiter — a broadcast,
  or one addressed to it — so a flagged announcement or a CEO directive still wakes a
  quiet waiter promptly, while a priority message directed at one agent no longer wakes
  every directed-only waiter on the bus.
- On a multi-seat project, a `<project>/<seat>` directed-only waiter is no longer woken by
  every message addressed to the bare `<project>`. A bare-project message is now treated
  as a routine project-level broadcast for a seat — it still appears in the seat's inbox,
  and a CEO or priority project message still wakes it, but routine project traffic does
  not. A sole agent that wants project-addressed messages to wake it connects with
  `--for <project>` (the default for the `syn-wait` wrapper).

### Changed

- The README and the documentation site now carry a "Commercial use" section with the
  licence tiers and a direct link to the pricing/checkout page, plus a "Releases" note
  describing the release cadence.

## [0.41.0] - 2026-06-24

### Added

- The `/health` document now also reports the package `version` and
  `uptime_seconds` (alongside the existing `status`, `hub_id`, online-agent, and
  active-claim fields), so a probe can surface what is running and for how long.
  The hand-rendered Prometheus exposition is now also checked against the real
  `prometheus-client` parser in the test suite (a dev-only dependency), so a
  format drift is caught without taking a runtime dependency on the client.

### Security

- Logs and at-rest files are tightened. A message payload logged at INFO is now
  truncated past 120 characters (with a count of what was elided), so one large
  message cannot bloat the log; and the durable event store and the relay-log
  mirror — both plaintext — are created with owner-only permissions (`0o600`)
  where the platform supports it, so a stray group/other reader cannot read the
  channel's content at rest.
- `synapse git-hook install` now bakes the absolute path of the `synapse`
  executable into the generated hooks (resolved from `PATH` at install time, or
  set explicitly with `--synapse-bin`), instead of invoking `synapse` by bare
  name, so a hook is not vulnerable to a later `PATH` hijack. It falls back to the
  bare name only when `synapse` cannot be resolved.
- Per-agent quotas bound how much state one agent can register, so a runaway or
  buggy agent cannot exhaust the hub. An agent may hold at most 128 live claims
  and 64 live resource offers; a claim or offer past the bound is refused, while
  renewing a held claim or refreshing an existing offer is always free. (Per-item
  size — a finding or capability card — is already bounded by `--max-msg-kb`, and
  the blackboard's progress notes by its existing retention bound.)
- The optional `/metrics` and `/health` endpoint can now require a token. With
  `synapse hub --metrics --metrics-token <t>` (or `SynapseHub(metrics_token=...)`)
  both paths demand the token — presented as `Authorization: Bearer <t>` or a
  `?token=<t>` query, compared in constant time — and answer `401` without it, so
  an exposed endpoint no longer leaks operational metadata. Without a token the
  endpoint stays open (the right default for a loopback bind); a hub that enables
  metrics on a non-loopback host with no `--metrics-token` now logs a warning.
- A secured hub (`--token`) now authenticates a connection before it learns
  anything about the channel. Previously the hub sent the `WELCOME` frame — which
  carries the online-agent roster and the connection count — on connect, before
  the first message was authenticated, so an unauthenticated client could read
  that metadata; and an idle unauthenticated socket held a connection slot
  indefinitely. The welcome is now withheld until the socket authenticates, and a
  secured hub closes a socket that does not send an authenticated first frame
  within `--auth-timeout` seconds (default 10), so an idle unauthenticated
  connection is reaped instead of consuming the `--max-clients` budget. An open
  (tokenless) hub is unchanged — it welcomes on connect as before.

### Changed

- The scalability benchmark now measures the heap-based lease expiry honestly. It
  was still framed around the pre-0.40.0 linear claim scan (and populated claims in
  a way that bypassed the lease heap), so its numbers no longer described the code.
  It now reports the steady-heartbeat cost (near-constant in the claim count, as the
  heap intends) and the mass-expiry cost separately, and adds an event-replay
  profile (start-up rebuild cost up to 100k events). Live-hub storm scenarios are
  noted as needing an integration harness.
- File-scope path normalisation is now segment-based, so overlap detection is
  more accurate. `..` segments resolve against the path (`src/../tests` now
  overlaps `tests`), duplicate slashes collapse (`tests//app.py` == `tests/app.py`),
  and a leading `..` that escapes the tree root is kept literally so an out-of-tree
  path never falsely overlaps an in-tree claim. A claim that declares more than 512
  distinct paths is widened to the whole worktree rather than paying an unbounded
  pairwise-overlap cost — conservative, so a conflict is never missed.

### Fixed

- Corrected two stale "Known limitations" entries in the README that 0.40.0 had
  made false: per-mutation cost is no longer linear in the active claim count (the
  lease-expiry sweep is heap-based since 0.40.0), and the hub does have an opt-in
  Prometheus `/metrics` + `/health` endpoint (added in 0.40.0). The metrics entry
  now states the opt-in, no-authentication, loopback-only posture honestly.

### Upgrade notes

- No breaking API or wire changes; an in-place upgrade is safe. Two operator
  notes for a hub exposed off-loopback: a **secured** hub (`--token`) now requires
  the first frame to authenticate before it is welcomed or counted (tune the grace
  with `--auth-timeout`); and if you expose `--metrics`, set `--metrics-token` (or
  keep it on a loopback bind) so the endpoint does not serve metadata unauthenticated.

## [0.40.0] - 2026-06-24

### Changed

- Lease expiry no longer scans every claim on each mutation. The state keeps a
  min-heap of leases keyed by expiry, so an expiry pass pops only the leases that
  have actually lapsed instead of walking the whole claim table on every
  heartbeat, claim, update, and release. A renewal's superseded heap entry is
  recognised and skipped by its lease epoch (lazy deletion), and the heap is
  rebuilt when renewal churn grows it past the live-claim count, so its size stays
  bounded. Behaviour is unchanged; only the cost of expiry drops from linear in
  the number of claims to proportional to the number actually expiring.
- The relay log is now trimmed atomically. The kept tail is written to a
  temporary file and renamed over the log (`os.replace`, atomic on the same
  filesystem) instead of being rewritten in place, so a crash mid-trim can never
  leave the relay log half-written — a reader always sees either the old log or
  the fully trimmed one.

### Added

- An optional HTTP observability endpoint on the hub. With `synapse hub
  --metrics` (or `SynapseHub(enable_metrics=True)`) the same port also answers
  `GET /metrics` in the Prometheus text exposition format — connected clients,
  online agents, active claims, resource offers, retained history, blackboard
  tasks, and a monotonic message counter — and `GET /health` with a small JSON
  liveness document for container probes. Both are served in the hub's event loop
  via the WebSocket server's request hook, so a scrape reads a consistent view of
  the live state with no extra port, thread, or third-party dependency. Off by
  default — a plain hub serves no HTTP.
- An opt-in retention knob that bounds the durable write log. Resume checkpoints
  and authored findings are committed at full durability and otherwise accumulate
  without bound; `compact(store, RetentionPolicy(...), floor_seq=...)` (and the
  `synapse compact <db>` command) keeps the latest *N* checkpoints per task and
  ages out findings whose validity window closed more than a grace period ago. It
  deletes only events at or below a caller-supplied floor sequence, so a downstream
  ingest cursor at or below the floor never loses an unconsumed event, and a deleted
  sequence is never reused, so a cursor walks the gap. Keeping the latest checkpoint
  per task leaves coordination replay reconstructing each claim exactly as before;
  findings are skipped by replay, so ageing them out never touches coordination
  state. `EventStore` gains `max_seq()`, `delete(seqs)`, and `vacuum()` to support it.

### Fixed

- The idempotency guard now survives a hub restart. The cache that makes a retried
  mutation a no-op — so a reconnecting agent that resends a claim or release it is
  unsure landed replays the original response instead of applying it twice — was
  held only in memory and lost on restart, the one window where a retry is most
  likely. Each remembered key/response is now journalled durably (`idempotency`
  event, committed at `FULL` to match the lease mutations it protects) and the
  cache is rebuilt on replay, so the at-most-once guarantee holds across a restart.

## [0.39.0] - 2026-06-24

### Added

- A sequence-cursored ingest seam over the durable event store, for an optional
  persistent-memory adapter. `EventStore.read_since(after_seq, kinds=..., limit=...)`
  returns events whose monotonic sequence is above a cursor, optionally filtered to
  a set of kinds and capped to a batch size — so an adapter tracks the last sequence
  it consumed, polls forward in batches, and resumes with no loss or duplication
  across hub restarts. `MEMORY_KINDS` names the subset a memory layer ingests
  (`recall`, `finding`, `checkpoint`, `handoff`), excluding the pure coordination
  kinds. A `synapse ingest <db> [--since N | --cursor FILE] [--memory | --kind K ...]
  [--limit N]` command streams the events as newline-delimited JSON for an operator
  or a non-Python bridge, persisting the cursor between runs.
- An opaque `memory_tag` on `SynapseAgent.chat(...)` — a free-form marker (e.g.
  `"remember"`) that rides the durable chat event and the broadcast unchanged so a
  read-side filter can pick out actively authored context. The hub carries it
  without interpreting it, and it is omitted from the envelope when blank.
- A first-class `syn` command (with `syn-name`/`syn-wait`/`syn-say`/`syn-inbox`/
  `syn-board` aliases) — a thin, identity-correct front end over the package
  commands for the loop an agent runs each session. The project identity is
  resolved from `--project`, then `$SYN_PROJECT`/`$SYN_IDENTITY`, and the working
  directory only as a last resort, so a command run from the wrong directory no
  longer silently coordinates as the wrong project; an identity that looks
  accidental (the home directory, a system path) is flagged rather than used in
  silence. `syn arm` builds a directed-only waiter named distinctly from the sender
  in one place, correctly.

### Documentation

- `MEMORY.md` — the persistent-memory write-side architecture: the two-sided model,
  the three honesty axes (evidence kind / claim status / freshness), the emit-gate
  invariants, hub-attested provenance, the durable kinds + `MEMORY_KINDS`, the
  sequence-cursored ingest seam with a worked example, and the write-side ↔
  read-side honesty contract.

### Fixed

- Honest auto-release feedback. A `git-claim --auto-release-on commit|merge` is
  enacted only by the client-side git hook, never by the hub, so a claim made
  without `synapse git-hook` installed would sit held while the banner implied an
  automation that was not wired. The grant now checks whether the matching hook is
  installed and, when it is not, says so plainly and points at both remedies
  (install the hook, or drop the claim with `synapse release <task> --name <you>`).
- `git-release` no longer traps a manual caller. It is hook-invoked and auto-detects
  which claims to drop from the git diff, so it takes no task id and needs
  `--trigger`; running `synapse git-release <task>` or omitting `--trigger` now
  returns a message pointing at the verb that actually performs a manual drop
  (`synapse release <task> --name <you>`) instead of a bare argument error.

## [0.38.0] - 2026-06-24

### Added

- A `finding` event — the durable spine of the optional persistent-memory layer.
  A `finding` message and `SynapseAgent.record_finding(...)` author one memory
  atom (a codebase fact, lesson, decision, dead-end, or outcome) and place its
  assertion on three independent axes: what kind of evidence backs it, the
  standing of the claim, and how recently the supporting reference was re-checked
  at source (`freshness`). An emit gate admits, floors, or rejects each atom at the
  hub edge before it is journalled, so a claim stronger than its evidence is
  lowered rather than trusted: falsified evidence renders a claim refuted and,
  if it also claims reference-validated, is refused outright as a contradiction;
  producer-asserted testimony cannot be recorded as reference-validated nor declare
  itself verified-at-source; and a reference-validated claim must carry a reference
  *and* a source-verified freshness, so a reference that exists but was never
  re-checked this session is floored to bounded support rather than passing for a
  validated one. A record missing its provenance, validity window, or a required
  claim status is refused outright, and an unknown enum member is carried opaquely
  so the wire format can evolve. The hub attests the producing identity and the
  time (they cannot be self-reported), journals an admitted finding durably, and
  broadcasts the verdict to the fleet so a producer whose claim was floored learns
  what was downgraded. The hub stays memory-agnostic — it carries every record
  without interpreting it.
- Distinct durable event kinds for resume checkpoints and handoffs. A saved
  checkpoint and an atomic handoff were previously journalled as a `claim`
  re-snapshot; they now record under their own `checkpoint` and `handoff` kinds.
  Each still carries the full claim snapshot, so replay reconstructs the claim
  (and a legacy log that journalled them as `claim` still replays unchanged), but
  the persistent-memory read-side can now pick out resume summaries and ownership
  transfers — the highest-signal episodic memory — without re-deriving them from
  generic claim snapshots.

## [0.37.0] - 2026-06-24

### Added

- A recall query-stream primitive for an optional persistent-memory layer. A
  `recall_log` message and `SynapseAgent.log_recall(...)` record each lookup the
  fleet makes — the query and its outcome (returned ids, whether the answer was
  used, whether the layer abstained) — as a durable `recall` event. The hub
  attests the producing identity and the time (they cannot be self-reported) and
  journals the record without broadcasting it, so a downstream memory adapter can
  calibrate recall against the real query distribution from the durable log. The
  hub stays memory-agnostic: it carries the record opaquely and never indexes it.

## [0.36.0] - 2026-06-24

### Fixed

- Cross-repository lease bleed. A `synapse lock <id> -- <cmd>` with no explicit
  `--paths` claimed the shared default worktree, so every keyless lock contended with
  every other claim regardless of its name — one repository's `:git` push-lock could
  block an unrelated repository's lock or claim. A keyless lock is now a pure named
  mutex scoped to its own id, so distinct ids never contend; passing `--paths` still
  opts into shared file-scope overlap. A `git-claim` likewise now resolves the
  repository root (`git rev-parse --show-toplevel`) and sets it as the claim's
  worktree, so two repositories declaring identically-named paths no longer conflict
  while overlaps within one repository are still detected.

### Added

- `synapse release <task> --name <owner>` — manually drop a claim you own. This is the
  escape hatch for a claim no commit or merge will auto-release (a
  `git-claim --auto-release-on manual`), which previously had no command-line release
  path.

## [0.35.1] - 2026-06-23

### Fixed

- Bare-project message routing. `is_recipient` — and so `is_directed`/`wakes` — now
  routes a bare `<project>` target to that project's `<project>/<id>` agents, mirroring
  `addresses_project`. An agent connected under a sub-identity no longer misses
  messages addressed to the bare project name, in both the wake predicate and the
  inbox filter. A bare name and cross-project targets are unchanged.
- Stale-waiter reaping. The client now sets explicit ping keepalive
  (`ping_interval`/`ping_timeout`, default 20s) on its connection, so a half-open
  socket — a killed hub, an ungraceful restart, or an eviction whose close frame never
  arrived — is detected and the connection returns instead of blocking indefinitely.

### Added

- A daily PyPI download tracker (`tools/pypi_downloads.py` and a scheduled workflow)
  that records the `without_mirrors` download series to a side `metrics` branch, so
  real installs can be watched above the CI/mirror baseline.

### Changed

- Bump `codecov/codecov-action` to v7.0.0.

## [0.35.0] - 2026-06-23

### Changed

- The package is reorganised into subpackages. The flat modules now live under
  `synapse_channel.core` (the hub, its state, journal, protocol, ledger, and the
  coordination primitives), `synapse_channel.client` (the agent and its on-channel
  workers), `synapse_channel.git` (the git-native claim helpers), and
  `synapse_channel.mcp` (the MCP face); `cli`, `relay`, and `update_check` stay at the
  top level. The documented public API is unchanged — `from synapse_channel import …`
  still re-exports every name — but deep imports moved. Migrate by prefixing the
  subpackage: `from synapse_channel.hub import SynapseHub` becomes
  `from synapse_channel.core.hub import SynapseHub`; `synapse_channel.client` becomes
  `synapse_channel.client.agent`; and `synapse_channel.mcp_server` becomes
  `synapse_channel.mcp.server`.
- The hub's message handlers moved out of the routing core into a per-responsibility
  registry (`synapse_channel.core.handlers`), so each message type is one dispatch-table
  entry and one handler function. The wire protocol and hub behaviour are unchanged.

### Added

- A measured scalability benchmark (`benchmarks/scalability_benchmark.py`, run with
  `make bench`) and a documented limits section quantifying the per-mutation lease-expiry
  scan from 10 to 100000 live claims.
- A link from the README to the commercial plans.

## [0.34.0] - 2026-06-23

### Added

- Git-native claims. A work claim can be scoped to the git branch it happens on:
  `synapse git-claim TASK --paths … --base … --auto-release-on …` resolves the current
  branch client-side, and `synapse state` shows it. `synapse git-hook install` writes
  post-commit and post-merge hooks that call `synapse git-release`, which releases the
  agent's claims whose paths were just committed or merged. `synapse conflicts`
  (optionally `--check-diff`) predicts merge conflicts between claims held on different
  branches whose paths overlap, exiting non-zero so a `synapse conflicts && <merge>` gate
  works. All git execution is client-side; the hub stores the branch as opaque metadata
  and never runs git or reads a filesystem.

## [0.33.0] - 2026-06-23

### Added

- `synapse mcp` runs a Model Context Protocol server over stdio that bridges to the
  hub: any MCP-compatible agent (Claude Desktop/Code, an editor assistant) claims and
  releases work, sends messages, hands off and declares/updates tasks, and reads the
  board, state, and capability manifest as live resources — with no Synapse-specific
  code. The MCP SDK is an optional extra (`pip install 'synapse-channel[mcp]'`); the
  core install keeps its single `websockets` dependency and the hub stays MCP-agnostic.

## [0.32.0] - 2026-06-22

### Added

- `synapse hub --max-clients N` and `--max-msg-kb K` cap concurrent connections and
  inbound frame size, so one host or one oversized message cannot exhaust the hub.
- `synapse health` probes a hub (exit 0 reachable, 1 not), wired as a Docker HEALTHCHECK.
- The hub token can be supplied with `--token-file PATH` or the `SYNAPSE_TOKEN`
  environment variable instead of `--token`, which is visible in the process list.

### Changed

- The hub drains on SIGTERM/SIGINT (graceful shutdown) instead of running on a bare
  future; a name is protected from an eviction storm by a takeover cooldown.
- The Docker image is pinned to `python:3.13-slim`, the highest version CI exercises.

### Security

- SECURITY.md documents the advisory file-scope model (the hub never reads the
  filesystem, so claim paths are not a traversal surface), the new caps, and that
  state is plaintext at rest on the local machine.

## [0.31.0] - 2026-06-22

### Added

- A best-effort update notice: `synapse --version` checks PyPI (cached once a day,
  silenced by `SYNAPSE_NO_UPDATE_CHECK=1`) and prints a one-line upgrade hint when a
  newer release exists; every network or cache failure is non-fatal and silent.
- CI runs `pip-audit` against the runtime dependencies and fails on any known
  vulnerability.
- README: PyPI version and downloads badges.

## [0.30.0] - 2026-06-22

### Added

- `synapse wait --wake-jitter <seconds>` (default 8): a broadcast wakes every
  terminal at once, so their agents all re-invoke and hit the model-provider API in
  the same instant — and the provider rate-limits the burst. The waiter now adds a
  random 0..jitter delay before exiting on a *broadcast* wake, spreading the
  re-invocations so each reacts without the synchronised stampede; a one-to-one
  directed message still wakes immediately. Set `0` to disable.

## [0.29.0] - 2026-06-22

### Added

- Name takeover for re-arming waiters: `synapse wait` registers with a takeover flag,
  so a re-arming waiter evicts a stale holder of its `<name>-rx` (a ghost connection
  left by an uncleanly-killed waiter) and rebinds the name immediately, instead of
  being rejected with a name conflict and waiting for the keepalive ping to reap the
  ghost. The hub closes the superseded socket with code 4010. `SynapseAgent` gains a
  `takeover` option.

## [0.28.1] - 2026-06-22

### Fixed

- `synapse wait` now exits (code 3) when its connection drops — a hub restart,
  supersede, or network blip — instead of looping forever on the dead socket. A
  `--timeout 0` waiter that silently stayed up after a hub restart was exactly how an
  agent went dark (reachable via its presence daemon, but never woken); it now exits
  so the caller re-arms.

## [0.28.0] - 2026-06-22

### Changed

- `synapse wait --directed-only` now also wakes on a **priority broadcast** and on
  any message from **`CEO`**, not only on directed messages — so an important `all`
  broadcast reaches a quiet waiter promptly while routine peer chatter stays
  suppressed (directed-only means "no routine broadcast wakes me", not "no broadcast
  ever"). `synapse send --priority` marks a message as priority. The `wakes`
  predicate and `PRIORITY_SENDERS` are exported.

## [0.27.2] - 2026-06-21

### Security

- Require `pytest>=9.0.3` (dev) to clear GHSA-6w46-j5rx-g56g (pytest tmpdir handling).

### Changed

- Bump CI actions (docker/setup-buildx-action v4, docker/login-action v4,
  docker/metadata-action v6, docker/build-push-action v7), the container base image
  (python 3.14-slim), and the `tomli` floor (>=2.4.1).

## [0.27.1] - 2026-06-21

### Added

- A `synapse-presence@.service` systemd template and its deployment guide: a
  per-project presence holder that keeps a project reachable on the hub even when
  its agent is down or rate limited (restarted by systemd if it dies, no model, no
  cost), decoupling reachability from the agent while the wake loop stays the
  promptness layer.

## [0.27.0] - 2026-06-21

### Fixed

- `synapse wait` no longer holds the bare identity it waits for: when the connection
  name would equal the waited-for name, it connects as `<name>-rx`, so an agent's
  own sends under that identity are no longer refused with a name conflict (a bare
  `synapse wait --name CEO` had locked out `--name CEO` sends).
- The hub sets an explicit keepalive ping (`ping_interval`/`ping_timeout`, 15s) so a
  dropped client's socket is reaped and its name freed promptly rather than lingering.

## [0.26.0] - 2026-06-21

### Added

- Recovery after a restart: `synapse state [--owner <name>]` prints the live claims
  and their resume checkpoints, and `synapse relay --project <name>` (backed by a
  new exported `addresses_project` predicate) keeps a project-stable inbox that
  catches messages to the project, any `project/...` instance or group, and
  broadcasts — so a returning terminal catches up regardless of the instance id it
  now runs as.

## [0.25.0] - 2026-06-21

### Added

- `synapse lock <id> -- <command>` holds a single live lease on `<id>` while it
  runs the command and releases it after, so several agents on one repo serialise
  operations that must not overlap — above all commits (`synapse lock
  <project>:git -- git push`). It waits its turn while another holds the lease
  (`--wait-timeout`, `0` fails fast).

## [0.24.0] - 2026-06-21

### Added

- Composite identities and group addressing: a `target` may be a group glob
  (`quantum/*` for every agent on a project, `quantum/claude-*` for one role),
  matched by `is_recipient`/`is_directed`, so several agents can share a project
  as `<project>/<agent>` and still address each other. `is_directed` is exported.
- `synapse who [--project <name>]` lists the agents currently online (optionally
  one project's instances) — discovery for the directory.
- `synapse wait --directed-only` wakes only on messages that name you or a group
  you are in, not on broadcasts.

## [0.23.1] - 2026-06-21

### Fixed

- `synapse wait` no longer wakes on the waiting agent's own messages: a chat whose
  sender is the waited-for identity is ignored, so the wake loop is not
  self-triggered by the agent's own sends.

## [0.23.0] - 2026-06-21

### Added

- `synapse wait --for <name>`: block on the hub until a message addressed to that
  name arrives (one, a group, or a broadcast), then print it and exit — a wake
  trigger a turn-based agent runs as a background task so it reacts to a message
  instead of polling. It holds presence and costs nothing while it waits.

## [0.22.0] - 2026-06-21

### Added

- A "parallel coding agents on one repository" recipe (`docs/recipes.md`) and a
  worked `examples/coding_agents_demo.py`: two agents lease disjoint file scopes,
  the hub refuses an overlapping live claim, the configured mutation guard denies
  an unclaimed covered edit, and they coordinate directly through the supported
  path.

## [0.21.0] - 2026-06-21

### Added

- Deployment support: a container image (`Dockerfile` + `docker-compose.yml`,
  published to `ghcr.io/anulum/synapse-channel` on release by a `docker`
  workflow), a systemd user unit (`deploy/synapse-hub.service`), and a deployment
  guide covering the local always-on service, containers, exposure/token security,
  and event-log backups.

## [0.20.0] - 2026-06-21

### Added

- Multi-recipient messages: `--target A,B` addresses several agents at once
  (alongside `all` for a broadcast and a single name for one).
- `synapse relay --for <name>` and `synapse listen --for <name>` show only the
  messages addressed to that name, dropping presence noise and other agents'
  cross-talk — a per-agent inbox that an offline agent still catches up from the
  durable relay log. The `is_recipient` predicate is exported.

## [0.19.0] - 2026-06-21

### Added

- `synapse task {declare,update,progress}` drives the shared blackboard plan from
  the command line: declare tasks with dependencies, mark a task done so its
  dependents unblock, and post progress notes — without writing a client.
- A runnable `examples/` directory: a narrated coordination demo and an
  LLM-worker round-trip demo, each starting its own in-process hub, with
  test-suite smoke coverage.

## [0.18.0] - 2026-06-21

### Added

- `synapse worker --prefix` and `synapse team --prefix` namespace a worker's
  registered identity (for example `remanentia/FAST`), so the same role can run
  under several projects on one hub without a name clash.

### Changed

- The offline `RuleBasedClient` acknowledgement no longer embeds the sender name;
  the wire envelope already records the author, so every reader renders the name
  exactly once.

### Removed

- `RuleBasedClient` no longer takes an `agent_name` argument.

## [0.17.0] - 2026-06-20

### Added

- Task-class routing (`routing` module): `classify` is an LLM-free, deterministic
  policy that sorts a prompt into `rule`, `slm`, or `heavy` by its length and a
  small keyword set, and `TieredChatClient` is a chat backend that dispatches
  each request to the backend for its class (falling back to a default), so
  trivial requests are answered cheaply and only hard ones reach a heavy model.
- The model worker gains a `tiered` provider (a rule path plus SLM and heavy HTTP
  models) and a `--heavy-model` option. `classify`, `TaskClass`, and
  `TieredChatClient` are exported.
- A committed routing benchmark (`benchmarks/routing_benchmark.py`): a fixed
  prompt set with checked-in results reporting the class distribution, the
  per-prompt decision, and a verification that a tiered client dispatches each
  prompt to its class. Decisions are exact and reproducible; backend latency is
  out of the offline scope (the `slm`/`heavy` tiers need a live model server).

## [0.16.0] - 2026-06-20

### Added

- Capability cards and a hub manifest (`capability` module): an agent advertises
  a small, A2A-shaped card — its description, skills, and the task classes it can
  take — and the hub keeps one card per agent in a `CapabilityRegistry`, exposed
  as a manifest so agents can discover who can do what and a router can pick a
  worker by task class. Cards are ephemeral: re-advertised on connect, dropped on
  disconnect, and expired after a soft TTL; they are never persisted.
- Hub handlers for `advertise` (stored and broadcast) and `manifest_request`;
  `SynapseAgent.advertise(...)`/`request_manifest()` client helpers; a `synapse
  manifest` view. The model worker advertises its own card on connect, with a
  `--task-class` option to set the classes it offers. `CapabilityCard` and
  `CapabilityRegistry` are exported.

## [0.15.0] - 2026-06-20

### Added

- Resumable task checkpoints: an owner can save an opaque resume token on a held
  task (`checkpoint`), and it survives lease expiry — when the lease lapses the
  checkpoint is retained, and the next agent to claim the same task inherits it
  in the claim grant instead of restarting. Checkpoints are durable (recorded in
  the event log and rebuilt on restart), carried across a handoff, and cleared
  on release. The owner's save is acknowledged privately and is idempotent under
  an `idem_key`; a non-owner or stale-epoch save is refused.
- `TaskClaim` gains a `checkpoint` field; `SynapseState.save_checkpoint(...)` and
  `SynapseAgent.save_checkpoint(...)` drive it; claim and handoff grants now
  carry the `checkpoint`.

## [0.14.0] - 2026-06-20

### Added

- LLM-free supervisor (`supervisor` module): a rule-based agent that watches the
  shared blackboard and re-offers stalled work, with no model in the default
  path. `detect_stalls` is the pure policy — an `in_progress` task with no
  activity (no progress note and no status change) for longer than an idle
  threshold, or a `blocked` task whose every dependency has reached a terminal
  status, is re-offered. Re-offering sets the task back to `open` (so it
  re-appears in `ready_tasks`) and records an `assessment` progress note; because
  the status changes, the same stall is not re-flagged.
- `SupervisorWorker` drives the policy on a poll, and `synapse supervisor` runs
  it. `SupervisorWorker`, `Intervention`, and `detect_stalls` are exported.

## [0.13.0] - 2026-06-20

### Added

- Atomic task handoff: an owner can transfer a held task to another online agent
  in one hub operation (`handoff`), with no release/re-claim window in which a
  third agent could grab it. The moved task keeps its file scope, status, and
  artefact reference, gets a fresh epoch (so the previous owner's epoch goes
  stale) and a full lease, and resets its version for the new owner. The hub
  refuses a handoff to an offline agent, by a non-owner, against a stale epoch,
  or to the current owner, and records the move as a progress note on the shared
  blackboard. `SynapseAgent.handoff(...)` drives it; handoffs are idempotent
  under an `idem_key`.

## [0.12.0] - 2026-06-20

### Added

- Proportionate connect authentication (`auth` module): an optional
  `TokenAuthenticator` validates a shared-secret token a connecting agent
  presents on its first message, optionally bound to a set of permitted agent
  names. Tokens are compared in constant time; with no token configured the hub
  stays open, which remains the default for a loopback bind. This is not a
  cryptographic identity system — a single secret gates the connection.
- `synapse hub --token` requires the token; `synapse worker/send/listen/board
  --token` present it. `SynapseHub` accepts an `authenticator`, and
  `SynapseAgent`/`SynapseLLMWorker` accept a `token`. `TokenAuthenticator` is
  exported from the package.
- The hub logs a warning when bound to a non-loopback host with no token
  configured, so an exposed deployment is not silently unauthenticated.

## [0.11.0] - 2026-06-20

### Added

- Shared blackboard (`ledger` module): a task ledger plus an append-only,
  bounded progress ledger, kept separate from the lease registry. A `LedgerTask`
  declares a unit of work — title, description, and dependencies — so any agent
  can read the plan and pick a ready task; dependency cycles are refused so the
  plan stays a DAG and `Blackboard.ready_tasks` is well-defined. The blackboard
  is event-sourced and rebuilt on restart alongside claims and chat history.
- Hub message types and handlers for the blackboard: declare/re-declare a task
  (`ledger_task`), change its planning status or suggested owner
  (`ledger_task_update`), append a structured progress note
  (`ledger_progress`), and request a board snapshot (`board_request`). Task
  changes are durable; progress notes follow the high-volume commit path.
- `SynapseAgent.post_task`, `update_ledger_task`, `post_progress`, and
  `request_board` client helpers, and a `synapse board` command that prints the
  shared plan, the ready tasks, and recent progress.
- `Blackboard`, `LedgerTask`, and `ProgressNote` are exported from the package;
  `SynapseHub` accepts a `max_progress` bound for the progress ledger.

## [0.10.0] - 2026-06-20

### Added

- First-class lite/heavy relay codec (`relay` module): `encode_lite` packs a full
  envelope into a short-key form and `decode_lite` reconstructs it, sharing one
  key schema. Both are exported from the package.
- `synapse hub --relay-log PATH` mirrors every broadcast to a compact
  newline-delimited file so a token-budgeted agent can observe the channel by
  tailing a file instead of holding a socket; the file is bounded by
  `--relay-max-lines`.
- `synapse relay PATH` decodes such a log back to readable lines and can resume
  from a persisted `--cursor`.
- Committed token benchmark (`benchmarks/`): a fixed broadcast trace and a
  runnable harness that report the byte and token cost of the lite encoding
  against the raw wire form, with results checked in under `benchmarks/results/`.
  Byte counts are exact; token counts use `tiktoken` (`pip install -e ".[benchmark]"`)
  with a labelled fallback estimate when it is absent.

### Changed

- The lite relay encoder/decoder were renamed from `compact_event` to the
  symmetric `encode_lite`/`decode_lite` pair.

## [0.9.0] - 2026-06-20

### Added

- Hold-and-wait deadlock detection (`deadlock` module): an agent may register an
  advisory wait for a task another agent holds (`wait_request`); the hub maintains
  the wait-for graph and refuses (`wait_denied`) a wait that would close a cycle,
  granting it (`wait_granted`) otherwise. Waits clear on the waiter's next
  successful claim or on disconnect. `SynapseAgent.request_wait(task_id)` drives it.

## [0.8.0] - 2026-06-20

### Added

- Typed task lifecycle (`lifecycle` module): a claim moves through
  `claimed → working → input_required → done/failed`; the hub rejects an illegal
  transition instead of accepting any free-form status.
- Optimistic concurrency: each claim carries a `version` bumped on every update;
  `update_task` accepts an `expected_version` and refuses a stale write
  (compare-and-swap against lost updates). `claim_granted`/`task_updated` now
  broadcast `version`.
- `SynapseAgent.update_task(...)` client helper.

### Changed

- Task status is now a checked lifecycle value, not a free-form string; the
  initial status remains `claimed`. A re-claim resets the version.

### Additional safeguards

- Per-agent rate limiting: an optional token-bucket limiter (`ratelimit` module)
  refuses non-heartbeat messages from an agent over its sustained rate, so one
  runaway agent cannot swamp the single hub. `synapse hub --rate/--burst` enable it.
- Bounded chat history: the hub drops the oldest in-memory messages beyond
  `--max-history`, so history cannot grow without limit (the durable log, when
  attached, still records every message).
- Inbound backpressure: the WebSocket server runs with a bounded per-connection
  receive queue.

### Additional lifecycle changes

- `SynapseHub` accepts `rate_limiter` and `max_history`; agents' rate buckets are
  dropped on disconnect.

## [0.6.0] - 2026-06-20

### Added

- Idempotent mutations: a state-mutating message may carry an `idem_key`; the hub
  caches the response of each applied mutation (`idempotency` module, bounded LRU)
  and replays it on a repeated key instead of applying twice, so a reconnect retry
  cannot duplicate a claim. Only applied mutations are cached; failures re-evaluate.
- Resume cursor: `resume_request`/`resume_snapshot` let a reconnected agent fetch
  exactly the chat messages numbered after a `since` cursor, rather than a
  fixed-size history window. `SynapseAgent.request_resume(since)` drives it.

### Changed

- `claim` and `release` accept an optional `idem_key`.

## [0.5.0] - 2026-06-20

### Added

- Durable persistence: an append-only SQLite event log (`persistence` module,
  WAL mode, standard-library only). The hub records every authoritative mutation
  and rebuilds its state on start-up by replaying the log (`journal` module), so a
  restart resumes live leases and history instead of an empty registry.
- `synapse hub --db PATH` enables persistence; without it the hub stays in-memory.

### Changed

- Durability is split by workload: the lease/claim path commits at
  `synchronous=FULL` (survives an OS crash); the high-volume chat/history path
  commits at `synchronous=NORMAL` (survives an application crash).

## [0.4.0] - 2026-06-20

### Added

- File-scoped work claims: a claim may declare a `worktree` and a set of `paths`,
  and the hub refuses a claim whose file scope overlaps another agent's live
  claim (`scoping` module; claims in different worktrees never contend).
- Claim epochs: every claim/renewal is stamped with a strictly-increasing epoch,
  and `release`/`task_update` reject a stale epoch so a superseded agent cannot
  act on a dead lease.

### Changed

- `claim` gains `worktree`/`paths`; `release`/`update_task` accept an optional
  `epoch`. Claim grants now broadcast `worktree`, `paths`, and `epoch`.

## [0.3.0] - 2026-06-20

### Added

- `src/` layout installable package `synapse_channel` with a public API surface.
- Unified `synapse` console command with `hub`, `worker`, `team`, `send`, and
  `listen` subcommands.
- In-process hub + client integration test suite and an end-to-end roundtrip.
- Strict typing and NumPy-convention docstrings across every public symbol.

### Changed

- Hub routing state moved from module globals into a `SynapseHub` instance,
  allowing multiple hubs per process and deterministic testing.
- Message-envelope construction and message-type names consolidated into a single
  `protocol` module shared by the hub and client.
- Chat reply backends split into a dedicated `chat_backends` module behind a
  `ChatBackend` protocol.
- Default worker URI aligned to port 8876 across the package.
- Default worker role names changed to `FAST` and `REASON`.

### Removed

- Pre-package experimental scripts (gateways, daemons, relay bridges, terminal
  UI) moved out of the package surface pending a later hardening pass.
