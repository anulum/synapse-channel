<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**`synapse_channel.core.archive_report.REPORT_FILE_MODE` is gone.** It was the file
mode of an archive report, which protects nothing on Windows. `write_archive_report`
closes the report on every system. A caller that used the constant can write `0o600`
itself.
