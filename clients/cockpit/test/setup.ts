// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE_CHANNEL — shared unit-test environment configuration

import { configure } from "@testing-library/react";

import { onThisHost } from "./hostTime";

// The default one-second async-utility timeout reads scheduler load as test
// failure. A healthy render resolves in milliseconds, so a longer wait costs
// time only when something really hangs.
configure({ asyncUtilTimeout: onThisHost(5_000) });
