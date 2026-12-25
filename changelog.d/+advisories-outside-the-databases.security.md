<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**The development locks carry the repaired releases of six packages whose advisories
stand only in their own repositories.** No audit tool reports them, because the global
databases do not list them yet: starlette 1.11.2, python-multipart 0.0.37, httpx2 2.18.2,
mkdocs-material 9.8.3, and for the interoperability client urllib3 2.8.1 and pydantic
2.14.4. The package sets lower bounds only, so an installation gets the repaired
releases on its own; `pip install --upgrade starlette python-multipart` renews an older
one. The MCP server over HTTPS reads no forms, has no compound routes and lets no path
with a line break past the bearer check, which a test now covers.
