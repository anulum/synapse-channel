<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**On Windows, `synapse export to-sqlite` creates its plain copy for your account alone.**
The copy holds every message in the clear, and it was created with a file mode, which
Windows ignores: in a folder that other accounts may read, they could read the copy too.
If you made such a copy in a shared folder on Windows, delete it or restrict it. On Linux
and macOS nothing was open. A target that cannot be created is now reported in one line
instead of a traceback.
