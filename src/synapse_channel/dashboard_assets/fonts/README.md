<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
-->

# Studio font asset provenance

These six WOFF2 subsets are pinned by the Google Fonts distribution URLs and
SHA-256 values below. The local bytes match those source files. Their URL paths
identify Inter v20, JetBrains Mono v24, and Space Grotesk v22; these pins do not
claim that the upstream families' latest distributions have the same revisions.

Only Latin and Latin Extended are vendored. That covers the product copy and
Central-European names while keeping the complete font payload at 217,608 bytes.
Characters outside those Unicode ranges use the system fallbacks declared by
the Studio role variables.

## Integrity and source URLs

- inter-latin-ext.woff2
  - SHA-256: 34b9c504cab7a73e37b746343a449132e56cf7b5481af2cb81dc74dcff25c956
  - Source: <https://fonts.gstatic.com/s/inter/v20/UcC73FwrK3iLTeHuS_nVMrMxCp50SjIa25L7SUc.woff2>
- inter-latin.woff2
  - SHA-256: 3100e775e8616cd2611beecfa23a4263d7037586789b43f035236a2e6fbd4c62
  - Source: <https://fonts.gstatic.com/s/inter/v20/UcC73FwrK3iLTeHuS_nVMrMxCp50SjIa1ZL7.woff2>
- jetbrains-mono-latin-ext.woff2
  - SHA-256: db5ff4db83e580426280e9337a58dc57d3a83784a1b03ad80914651594441d52
  - Source: <https://fonts.gstatic.com/s/jetbrainsmono/v24/tDbv2o-flEEny0FZhsfKu5WU4zr3E_BX0PnT8RD8yKwBNntkaToggR7BYRbKPx7cwhsk.woff2>
- jetbrains-mono-latin.woff2
  - SHA-256: 83c005d49d8a6a50474c73a5a36ac0468076e9c4a29da7bdb14995d80560a5be
  - Source: <https://fonts.gstatic.com/s/jetbrainsmono/v24/tDbv2o-flEEny0FZhsfKu5WU4zr3E_BX0PnT8RD8yKwBNntkaToggR7BYRbKPxDcwg.woff2>
- space-grotesk-latin-ext.woff2
  - SHA-256: 952dddb45d2f96f71cbf3b7f510b24379afc3c89ea02fcf89d377b45d62c0166
  - Source: <https://fonts.gstatic.com/s/spacegrotesk/v22/V8mDoQDjQSkFtoMM3T6r8E7mPb94C-s0.woff2>
- space-grotesk-latin.woff2
  - SHA-256: 0640890476fc1198ab4de571fb658de443c4d85b66466ec09534a8737ab1ce9d
  - Source: <https://fonts.gstatic.com/s/spacegrotesk/v22/V8mDoQDjQSkFtoMM3T6r8E7mPbF4Cw.woff2>

The corresponding upstream projects are:

- Inter: <https://github.com/rsms/inter>
- JetBrains Mono: <https://github.com/JetBrains/JetBrainsMono>
- Space Grotesk: <https://github.com/floriankarsten/space-grotesk>

All three font families are licensed under SIL Open Font License 1.1. The
canonical licence text ships at LICENSES/OFL-1.1.txt; REUSE.toml records each
family's exact copyright statement and overrides the repository's AGPL source
annotation for the binary files.

Copyright notices carried with the unmodified font software:

- Copyright 2016 The Inter Project Authors (<https://github.com/rsms/inter>)
- Copyright 2020 The JetBrains Mono Project Authors (<https://github.com/JetBrains/JetBrainsMono>)
- Copyright 2020 The Space Grotesk Project Authors (<https://github.com/floriankarsten/space-grotesk>)
