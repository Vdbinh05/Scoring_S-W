# SHA-256 Verification Record — Campaign 11C (`FE-11B-01`)

- **Generated At**: `2026-12-08T16:30:00+07:00` (`Asia/Bangkok`)
- **Branch**: `fix/fe-11b-01-resume-draft` (`core.autocrlf=false`)
- **FE v3 Base Commit**: `fd2f423245b93ba9d113b5ddbf06cb10dd74fdfa` (`origin/overnight/fe`)
- **FE v2 Ancestor Commit**: `de5823f091deb5ad6ffd92f0f0aee21b590334aa` (`git merge-base --is-ancestor` exit `0`)
- **Focused FE Fix Commit (`fe-11c.patch` target)**: `795e7cf54aa49c5f47d4a2bc5f306c284ed5be6d`
- **Immutable BE Checkpoint**: `5612d57169c0f65871a35ed79d80968bd81824f3` (`origin/overnight/be`)

## 1. Patch & Manifest Cryptographic Hashes

| Artifact | Size (Bytes) | SHA-256 | Verification Method |
| --- | ---: | --- | --- |
| `fe-11c.patch` (`fd2f423245b93ba9d113b5ddbf06cb10dd74fdfa..795e7cf54aa49c5f47d4a2bc5f306c284ed5be6d`) | `144,711` | `52d69bdf9ed366caa98fb98cd46feeb1f3bb1075a526097e97bfe06cbf57a5e0` | Verified `git -c core.autocrlf=false apply --check` + full apply on detached `fd2f423245b93ba9d113b5ddbf06cb10dd74fdfa` worktree (`6/6` files + `30/30` fixtures byte-exact) |
| `fe-11c-manifest.json` | `6,152` | `d44171969ce90c93702255049b56f4d81ff43493e12ef458a153b04c9f66b916` | Fresh 7-file candidate inventory (`6` code/test files + frozen `docs/lanes/fe/HANDOFF.md`) |
| `packages/contracts/openapi.json` (`sw-api-v1`) | *(BE blob)* | `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e` | Verified against `5612d57169c0f65871a35ed79d80968bd81824f3:packages/contracts/openapi.json` & `consumed-contract.json` (`10` ops) |
| `examples.lock.json` vendored fixtures | `30` files | `30/30 MATCH` | Verified all `30` fixture files byte-for-byte with `core.autocrlf=false` |

## 2. Fresh Campaign 11C Candidate File Inventory (`7/7` Exact Match)

| # | Repo-Relative Path | Status | Final Bytes | Final SHA-256 | Base SHA-256 (`fd2f423...`) |
| ---: | --- | :---: | ---: | --- | --- |
| 1 | `apps/web/playwright.config.ts` | `M` | `2,225` | `74b3ed40dbef516d5bf9ab049b622c6eb1b27e66457e234e3e7c727ef6941ae8` | `e2a3c3f22c9eee875742ace2febb0338c917ec7a981da443c48049f305077eb6` |
| 2 | `apps/web/src/app/page.tsx` | `M` | `39,661` | `f7a7569ad6529215403227ba8fc156928daa2dc883e91d7a4a86012b13d5936a` | `82b109974100bd84e54ead1342e27febcad35e05ebfb75f879fc1cca457d35c9` |
| 3 | `apps/web/src/components/WritingDesk.tsx` | `M` | `101,353` | `95bf591433b23d4c9e40fb2bd11d615c3f5a65e91c9555c91f743e87849a3bb1` | `996be7e864c5b4b2422a6275f933a18dd04dff1bf5ce965d0a8f201743ca0987` |
| 4 | `apps/web/src/lib/nav-utils.ts` | `M` | `12,215` | `96e4b1196483bdb73aece5ceafaf7f68d8488207c2b1f5a1c2af92238bf97fe5` | `eb59a3347e47eeee71f031d7a2d2115b576c21f2911fee73e92838ec105d4d64` |
| 5 | `apps/web/tests/e2e/fe-11b-01-resume.spec.ts` | `A` | `46,192` | `b41c27db840afeaa46dd52d73d2d0c05e79c558d3aa712d6ecea3d1e52340f14` | `null` |
| 6 | `apps/web/tests/unit/remediation-11c-resume.test.ts` | `A` | `25,665` | `a0a2dc9b445a564571e7343ae85e3c9f0b92c6e52191620ff3e748ce3cd06591` | `null` |
| 7 | `docs/lanes/fe/HANDOFF.md` | `M` | `8,137` | `3d2fd3c36e46438047c730526ee43fd0872ab552d9a151f59e583452b1570d71` | `d3da7d8abfcfbdcc84247bbddf9717cb479d99b24b47f841bd101349a86cfd01` |

## 3. Untouched Pinned Config & Contract Files (`0` Diff vs FE v3 `fd2f423...`)

| Repo-Relative Path | Bytes | Verified SHA-256 |
| --- | ---: | --- |
| `apps/web/tsconfig.json` | `844` | `0066a38d0bd24f8210e92bd3cf79965eacbc35f729bc007cb35a3d2209190c55` |
| `apps/web/package.json` | `1,146` | `69b1e0f1ca5be55ed7ca519a5c8a1bd027a8ea19cc12fa84a7253abb2963cac1` |
| `apps/web/package-lock.json` | `85,236` | `fcc4e2615705b7ffd8b95c70c6c9d8c1434d6d718d6a304a85f4ff2001cae052` |
| `apps/web/src/contracts/consumed-contract.json` | `1,473` | `9b4a560daecb9c5b3fa1785247c9fcca0438ace1b8330a69c57aed26c0c982d8` |
| `apps/web/src/contracts/openapi-types.generated.ts` | `2,803` | `44f2c998b02c5ab542c64d5e58a73ee60b850eaff1af94b1174e86f36eecf096` |
| `apps/web/src/components/LabProvider.tsx` | `22,781` | `9aee1bb05fab08873f2a71caf80dcb267a4011894cc0bb5f1d96c5e408365b82` |
| `apps/web/src/lib/api-client.ts` | `15,847` | `50ce2fa57d0c3593513b5f7736f8ad1a4360ea7d09077032bb2b55746b115a3b` |
| `apps/web/src/lib/draft-idempotency.ts` | `31,579` | `f70ee1a1840ffc39fdbba62498505ecef65025787344f1a4f8f5d373ab6bba34` |

## 4. Campaign 11B 20-Row Inventory Discrepancy Reconciliation

- **Codex Campaign 11B Observation**: `REPORT-10.md` listed `20` changed-file rows against FE v2 (`de5823f091deb5ad6ffd92f0f0aee21b590334aa`); `20/20` base hashes matched FE v2, and `19/20` final hashes matched FE v3 (`fd2f423245b93ba9d113b5ddbf06cb10dd74fdfa`).
- **Exact Reconciled Row (Row 19 — `docs/lanes/fe/HANDOFF.md`)**:
  - `REPORT-10.md` pre-commit snapshot: `7,430` bytes, SHA-256 `124465e682ee54c98d51d0e168160132b54fca33f2b752674c5fe7a88be3e9e4`.
  - Actual committed blob in `fd2f423245b93ba9d113b5ddbf06cb10dd74fdfa`: `6,988` bytes, SHA-256 `d3da7d8abfcfbdcc84247bbddf9717cb479d99b24b47f841bd101349a86cfd01` (updated to reflect post-push review status before commit, plus `7` `docs/lanes/fe/campaign-10/*` documentation/probe files).
- **Campaign 11C Prevention**: `docs/lanes/fe/HANDOFF.md` was finalized and frozen (`8,137` bytes, SHA-256 `3d2fd3c36e46438047c730526ee43fd0872ab552d9a151f59e583452b1570d71`, base SHA-256 `d3da7d8abfcfbdcc84247bbddf9717cb479d99b24b47f841bd101349a86cfd01`) **before** generating `fe-11c-manifest.json` and `REPORT-11C.md`, guaranteeing `7/7` exact blob parity.
- **Historical Exit Code 1 Provenance**: `HISTORICAL_EXIT_1_UNEXPLAINED` remains unexplained because original Machine 2 raw logs and the original standalone patch file were unavailable on Machine 1.
