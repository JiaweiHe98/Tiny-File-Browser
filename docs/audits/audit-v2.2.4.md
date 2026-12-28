# Tiny File Browser | Final data integrity handoff for the next release

**Release recommendation — hold affected operations until they preserve data or refuse safely.** Protect the last complete copy first. A smaller feature set is acceptable. An operation that silently loses bytes, acts on an unreviewed object or claims success for an incomplete result is a release blocker within the conditions below.

**For the planning agent, implementation agent and independent QA reviewer.** Use this document as the consolidated requirements and evidence record. Produce a candidate-specific plan, implement within the assigned role, and return evidence against the same IDs. The proposed order and priorities are engineering recommendations. The tests describe the baseline. No candidate release has been certified.

**Reviewed artifact** · [v2.2.4](https://github.com/JiaweiHe98/Tiny-File-Browser/releases/tag/v2.2.4) · [84e4a0c9b2888983733818b76e18e5ae15f9dc73](https://github.com/JiaweiHe98/Tiny-File-Browser/tree/84e4a0c9b2888983733818b76e18e5ae15f9dc73) · 28 December 2026  
**Bundled file** · `file_browser.py` · SHA-256 `41286f1c188e6d5d1324c5124179498653db9f219d6b1be9ed63c2190d63e499`

[Action register](#register) · [Implementation requirements](#requirements) · [Release gates](#gates) · [Detailed evidence](#evidence) · [Historical coverage](#legacy) · [Remaining risks](#risks)

## Decision and scope

**Start with A02, A03, C01 and C08.** These paths can remove the only copy of a newer edit, a newly created child or a secondary data stream. C08 needs no concurrent writer. C01 needs two versions that the filesystem metadata fails to distinguish. A02 and A03 require a writer to act during an operation. Keep source data and drafts recoverable whenever publication or cleanup is uncertain.

**Treat output integrity as a separate release decision.** A07, A08 and C02 can deliver a plausible mixture of two versions. C03 can do so even when the remote file is stable. Disabling writes alone leaves these failures reachable.

This handoff consolidates the initial 36-item audit, the expanded 47-item requirements for [v2.2.2](https://github.com/JiaweiHe98/Tiny-File-Browser/tree/2511f5cd11980b09abc53f7b17afc4dc7f344f32) and three passes over v2.2.4. The 36 original items are included in 01–47. Only the **26 A/C entries** below count toward current priorities. Historical IDs identify regression obligations. R1–R6 track related investigations. Some findings share a cause. Use the specific observed behavior and acceptance test when reconciling this record with the [project's previous closure checklist](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/docs/upgrade-v2.2.4.md#L250).

<a id="register"></a>

## 1. Action register

Each ID links to the observed result, its limits, the relevant source lines and the required outcome. A priority measures the impact under the stated conditions. Trial counts do not estimate prevalence.

| Priority | Count | Condition for release |
|---|---:|---|
| **P0** | **11** | Demonstrate preservation or make the unsafe operation unavailable across affected entry points. A disclaimer alone is insufficient. |
| **P1** | **11** | Correct the behavior or enforce a visible, bounded limitation that prevents misleading success or unintended scope. |
| **P2** | **4** | Resolve the contract or verification issue and retain a regression check. Mandatory repository checks still apply. |

| ID | Priority | When it matters | Required result |
|---|---|---|---|
| [A02](#a02) | P0 | Save during an external in-place edit | Preserve the external edit and the unsaved draft. |
| [A03](#a03) | P0 | Cross-volume Move while the source changes | Retain any source data that was never copied. |
| [C01](#c01) | P0 | Identical metadata after a completed edit on FAT32 or HFSX | Reject stale destructive actions and unsafe range validation. |
| [C08](#c08) | P0 | Edit or source-removing Move of a file with resource-fork data | Preserve secondary bytes or stop before destructive publication. |
| [A05](#a05) | P0 | Rename or Skip on linkless storage with a competing creator | Never replace the successful competing file. |
| [A04](#a04) | P0 | A later Move source changes type after batch validation | Stop before moving an unrelated tree. |
| [A06](#a06) | P0 | Second Save queued while the first response is delayed | Commit only submitted text and preserve later edits. |
| [C02](#c02) | P0 | Copy while an open source or nested member changes | Withhold a mixed or incoherent result. |
| [A07](#a07) | P0 | Archive member changes while streaming | Deliver one coherent member or invalidate the incomplete export. |
| [A08](#a08) | P0 | Source changes during a revision-pinned range response | Never deliver different bytes as the pinned representation. |
| [C03](#c03) | P0 | Generated curl command meets a stale or unrelated local file | Prevent blind continuation and false success. |
| [A01](#a01) | P1 | API client resubmits a noneditable partial preview | Require an eligible full-edit baseline. |
| [A10](#a10) | P1 | Conflict reload fails after a rename | Keep the user's draft recoverable. |
| [C05](#c05) | P1 | Copy source replaced before picker submission | Require new review before copying a different object. |
| [C07](#c07) | P1 | Selected target folder replaced before Copy or Move | Reject the replacement and preserve the source. |
| [A09](#a09) | P1 | Queued upload continues into a replacement folder | Keep the batch bound to the chosen directory. |
| [C04](#c04) | P1 | Active upload's parent is moved or renamed | Exclude unfinished files from exports and clean up owned artifacts. |
| [C06](#c06) | P1 | Normalization-equivalent names on case-sensitive HFSX | Resolve predictable collisions before mutation. |
| [A11](#a11) | P1 | Upload commits but its acknowledgement is lost | Show uncertainty and reconcile before retry. |
| [A12](#a12) | P1 | Multipart upload rejects a later part | Account for every part, including earlier commits. |
| [A14](#a14) | P1 | Archive includes a folder containing unsupported entries | Disclose exclusions and preserve promised directory structure. |
| [A15](#a15) | P1 | Exported patch includes a Unicode line separator | Prove byte-exact application or disable export. |
| [A13](#a13) | P2 | New descendant appears under the same selected root | Make recursive confirmation scope explicit. |
| [A16](#a16) | P2 | Revision, name and edit eligibility contracts diverge | Align UI, API and documentation while retaining safe refusals. |
| [A17](#a17) | P2 | Platform-dependent gzip header | Verify artifact reproducibility and content parity independently. |
| [A18](#a18) | P2 | Filesystem assumptions and worker completion timing | Use capability-aware fixtures and bounded completion checks. |

<a id="requirements"></a>

## 2. Implementation requirements and dependencies

### First deliverable from the planning agent

Record the candidate commit and its differences from the reviewed tag. Map each action ID to the affected browser controls, direct and legacy routes, filesystem helpers, supported storage, owner, independent test, fallback and exit criterion. For code that has changed, reproduce against the named baseline and the candidate separately. Keep IDs stable even when a single implementation addresses several cases.

### Recommended order of work

| Order | Work and dependency | Evidence needed to advance |
|---|---|---|
| 1 | Contain unsafe operations. Protect the sole copy in A02, A03, C01 and C08. Remove blind continuation in C03 and prevent deferred submission of unapproved text in A06. Restrict any remaining unsafe P0 path until fixed. | Exercise refusals through the UI and API. Verify unchanged originals, retained drafts, no destructive cleanup and an actionable explanation. |
| 2 | Specify selection, revision and destination identity together for A01, A02, A04, A09, A13, A16, C01 and C05–C07. Define supported storage behavior before selecting a publication strategy. | Show how the implementation distinguishes stale content, replaced parents, equivalent names and ordinary changes inside a directory. Cover old clients explicitly. |
| 3 | Implement publication and cleanup for A03, A05, C02, C04 and C08 using the agreed identity rules. | Independently verify each promised data stream before source retirement. Demonstrate no overwrite under competition and no removal of unowned staging objects. |
| 4 | Apply the same version guarantees to A07, A08, A14, A15 and C03. Cover both successful transfer and failure after headers are sent. | Reconstruct downloaded files, extract every archive member and apply exported patches. Compare against independent reference bytes. |
| 5 | Complete editor, queue and result handling for A06 and A09–A12. Run platform, contract and build checks for A13 and A16–A18 throughout the work. | Reconcile deliberate delays, lost replies, failed reloads and partial batches against disk and browser state. Return the independent verification record. |

### Rules shared across features

1. **Bind the decision to the object.** Keep literal names, entry identity, editable content revision, destination directory identity and download representation distinct. Carry the reviewed state from the initial gesture through queuing and execution. A path alone can be reused. Validate the relevant state again after waits and before committing each item. Never silently turn a file operation into a tree operation.
2. **Protect the last complete copy.** Define exactly which streams and attributes the operation preserves. If safe Move cannot be established, retain the source and label any published copy accurately. If a valid snapshot cannot be obtained, refuse an operation that promises one. Rechecking metadata alone leaves gaps with non-cooperating writers and coarse storage.
3. **Separate validation, publication and durability.** Preflight detects predictable conflicts. Single-item publication may still leave a partial batch. An atomic rename alone gives no power-loss guarantee. State each guarantee explicitly. Avoid broad rollback that deletes another writer's work.
4. **Keep acknowledged, submitted and current state distinct.** Capture the exact draft, target and policy when the user submits. A late acknowledgement must belong to the same operation and editor session. Preserve later edits and never infer rollback from timeout or cancellation.
5. **Return an outcome per item.** Include original source, intended and actual destination, outcome, reason and any retained source or artifact. Distinguish completed, skipped, failed, partially completed, unattempted and unknown. Use the existing API vocabulary where compatible. Show unresolved work explicitly. Reconcile uncertain outcomes and revalidate before retry. Never blindly repeat a completed deletion by pathname.
6. **Preserve safe behavior across entry points.** Apply equivalent guarantees to the shipped UI, direct API, older clients and relevant compatibility routes. Return an actionable conflict or refusal when required evidence is absent. Keep ordinary read access available where it is safe. Preserve existing read-only, authentication, path and link-handling boundaries.

### Interactions that need combined tests

These are candidate test requirements. Only outcomes explicitly described in the evidence section have been observed.

| Combined cases | Failure a narrow fix could miss | Passing condition |
|---|---|---|
| A01 + A02 + C01 + C08 | Strengthening an editor token leaves a publication race or discards the resource fork | Check full-edit eligibility, intervening edits and auxiliary data independently. A rejected save leaves the draft and the complete existing object recoverable. |
| A03 + C02 + C08 | A copied file matches its own digest despite containing mixed bytes or missing streams | Publish only a verified coherent version. If any source item remains unaccounted for, retain it and report the precise partial outcome. |
| A04 + A05 + C05–C07 | Batch preflight succeeds and a source, directory or final name changes while another item runs | Stop the affected item without touching a replacement. Report earlier commits and remaining work exactly once. |
| A07 + A14 + C04 | A valid archive includes temporary data or omits requested members | Compare names, types and bytes with a stable manifest. Reject or identify exclusions and withhold an ordinary success indication on failure. |
| A08 + C01 + C03 | A server fixes a stale validator while the local resume prefix belongs to another file | Verify prefix provenance and final bytes separately. If either is uncertain, leave the existing local file intact. |
| A06 + A10 + A11 | A delayed response arrives after another edit, reload failure or retry | Ensure that the correct draft survives, uncertain commits are reconciled and duplicate publication is avoided. |

<a id="gates"></a>

## 3. Verification and release gates

**Repository constraints.** Follow the candidate's root and scoped guides. The baseline [agent instructions](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/AGENTS.md) and [development and test workflow](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/docs/architecture/dev-test-workflow.md) separate development, independent tests and governance. Keep runtime edits in maintainable sources under `src/tfb/`. Regenerate the single file through the supported build. Preserve standard-library runtime operation, pinned build tools, startup and artifact budgets, English project text and the existing approval workflow. The independent test role owns test changes. Handle protected build or governance changes separately. This report grants no publication or version-control approvals.

**Baseline evidence.** Tests used disposable roots on macOS, Python 3.12.16, Chrome 159.0.8154.113, curl 8.7.1 and esbuild 0.28.2 for v2.2.4. Browser and HTTP checks used the tagged single-file CLI on loopback. The host used case-insensitive APFS. FAT32 and case-sensitive HFSX were separately mounted temporary images with distinct device IDs. These are real filesystem operations on one host. Linux, Windows, production network shares, sudden power loss and physical removal were outside this evidence. The 105-test result under A18 was a subset. It does not establish a passing full suite.

**Evidence quality.** Direct cases use the application or the advertised client workflow. Concurrent cases use real files and an independent writer, often timed to match an observed staging file or response prefix. Network-controlled cases delay or drop acknowledgements. They establish a possible event order. Policy cases require a product decision. Unverified branches remain open even when adjacent cases reproduced. Preserve both positive controls and forced-order tests. Run unmodified-server integration checks alongside deterministic tests wherever possible.

| Test dimension | Minimum coverage for the relevant operation |
|---|---|
| Runtime and distribution | Unit and boundary cases, HTTP/API, modular and regenerated bundled CLI, browser E2E, failure and concurrency regressions. Preserve stdin launch where supported. |
| Browser | Desktop and 360 px, light and dark themes, read-only mode, keyboard and pointer paths, slow and lost responses. Record console errors, unexpected native dialogs and non-loopback traffic. |
| Storage | Case-sensitive and insensitive destinations, normalization behavior, coarse and fine timestamp resolution, link support and refusal, a genuine cross-device boundary, supported auxiliary streams. Record capabilities separately. |
| Timing | Before validation, during a wait, during staging or streaming, after publication before acknowledgement and during cleanup. Include static input, in-place writes, truncation, append, pathname replacement and a late child. |
| Independent checks | Before and after manifests for names, types, content, sizes, relevant modes, timestamps, link relationships, secondary streams and markers. Verify untouched siblings, staging residue, UI state and per-item accounting. |
| Unsupported environments | Record what was unavailable and the release limitation. Never count an unavailable environment as a pass. Do not weaken the repository's zero-skip gate. |

Use the candidate's documented commands. The v2.2.4 [verification runner](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/scripts/verify.py) and [build rules](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/docs/architecture/build-and-budget.md) provide the baseline. These commands are for the implementation and verification roles when their changes are ready.

```sh
python3 -BP scripts/build.py
python3 -BP scripts/build.py --check --stats
python3 -BP -m unittest -v test_file_browser.py
python3 -BP scripts/verify.py --full
```

Run `node --check` on the frontend JavaScript sources and use the appropriate role-specific verification mode. Capture the full verification receipt, runtime versions, artifact hash, budget output, test count and skip count. Investigate A17 and A18 before interpreting failures. Never edit generated output, relax a test or discard a failure merely to obtain a clean run.

### Required return from the implementation and QA agents

Provide a machine-readable or tabular disposition for every action ID, plus references for its historical controls and outstanding risks. Use one row per ID even when tests are shared.

| ID and priority | Candidate commit and responsible role | Fixture, platform and event order | Baseline and candidate outcomes | Independent verification and test path | Disposition and remaining boundary |
|---|---|---|---|---|---|
| One row per A/C item | Record exact revision | Include filesystem capabilities and client | Include HTTP, UI, disk and cleanup | Link the regression and evidence | Verified fixed, safely disabled, policy resolved, open or unverified |

**Release decision.** Require independent evidence for every P0 fix or safe refusal. Defer a P1 only behind an explicit safe boundary. Resolve P2 contract ambiguity or record a bounded follow-up without bypassing mandatory checks. Report any untested platform, unresolved risk and affected feature. Keep the release on hold for any reachable silent-loss path or failed mandatory gate.

<a id="evidence"></a>

## 4. Detailed evidence and acceptance tests

The records below are ordered by priority and impact. Source references point to the reviewed tag. Recheck locations at the candidate commit. The proposed acceptance conditions are requirements for future work.

<a id="a02"></a>

### A02 · P0 · An in-place external edit can be overwritten during Save

**Concurrent, host filesystem** · [http_api_write.py:121](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_api_write.py#L121) [http_api_write.py:165](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_api_write.py#L165) [http_api_write.py:181](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_api_write.py#L181)

An independent writer watched for the staging file during a 2 MiB Save. It changed the existing inode from “original” to “external” while the request was pending. We read those external bytes back at the selected pathname and verified the inode before publication. In four deliberately synchronized trials the server returned 200 and the draft displaced the external bytes. A revision already stale at submission returned 409.

**Exposure.** This can affect a script or editor that writes directly into the open file. The test deliberately hit a short interval. It does not imply all simultaneous saves fail. The final type and inode check cannot distinguish these two contents.

**Acceptance.** Check the same reviewed object and revision through publication. Detect the demonstrated change and preserve both the user's draft and the external writer's version. Test same-length writes and restored timestamps. Coordinate application writers. Document the remaining boundary for non-cooperating external processes. A final stat alone cannot guarantee atomic conditional replacement on every platform.

<a id="a03"></a>

### A03 · P0 · Cross-device move cleanup deletes data never copied

**Concurrent, real volume boundary** · [fs.py:822](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/fs.py#L822) [fs.py:837](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/fs.py#L837) [fs.py:890](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/fs.py#L890)

An HTTP move crossed from the host volume to a mounted HFSX image and, independently, to FAT32. The application selected its own cross-device path. During a 32 MiB directory move, after bytes appeared in the staging tree, the writer created a new child at source. Both requests reported completion, but the child was absent from the published target and the source tree had been removed. In a separate file move on each volume, the writer changed the first 4 KiB after copying began. The destination retained the old prefix and the source was gone.

**Correction.** This supersedes the earlier single-volume helper test. The copy and subsequent source removal ran through the real HTTP handler. No separate physical disk was needed. Exposure includes an active log, sync folder or other source still receiving writes. Same-filesystem atomic rename is a distinct path.

**Acceptance.** Retain changed sources and unaccounted descendants. Report a published destination plus unresolved source explicitly. Never recursively remove an evolving source tree solely because the earlier copy succeeded. If safe reconciliation is unavailable, limit the operation to copy with explicit source retention. Keep real two-filesystem regression tests, including a changing nested file, late creation, pathname replacement and failed cleanup. Test interrupted moves and verify both sides independently.

<a id="c01"></a>

### C01 · P0 · A completed edit can pass stale destructive checks

**Chrome and direct HTTP** · [fs.py:451](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/fs.py#L451) [fs.py:470](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/fs.py#L470) [fs.py:996](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/fs.py#L996) [http_api_write.py:308](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_api_write.py#L308) [http_api_write.py:456](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_api_write.py#L456) [http_api_write.py:767](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_api_write.py#L767)

A user can open a Delete prompt, another writer can finish changing the file, and the user can then delete the newer bytes with the old confirmation. The requests need no overlap. The necessary condition is a collision of the observed entry fields. For regular files the listing revision includes kind, device, inode, size, mtime and ctime. It carries no content digest. An equal length alone is insufficient.

**Controlled comparison.** On each volume create a fresh file, obtain its listing revision and download tag, overwrite its first two bytes in place without truncation, close the writer and fetch fresh identifiers. Submit the original preconditions. Use separate files for Rename, Move and Delete. Growth changed the file length. The replacement control swapped in a different file of the same length. The browser trial changed a seven-byte file in place after opening the confirmation.

| Storage | Immediate API checks with old entry revisions | Chrome Delete after edit | Controls |
|---|---|---|---|
| Host APFS | Revision changed. Delete, Rename and Move each returned 409 | 409, edited bytes retained | Growth, replacement and delayed edit also rejected |
| Mounted FAT32 | Revision repeated. All three returned 200 | 200, edited file gone | Growth, replacement and delayed edit returned 409 |
| Mounted HFSX | Revision repeated. All three returned 200 | Initial run returned 409. Three further trials timed within one timestamp interval returned 200 and removed the edited file | Growth, replacement and delayed edit returned 409 |

The delayed API writer waited 2.25 seconds before editing. The delayed Chrome check waited 2.35 seconds and returned 409 on all three volumes. The HFSX repeat trials deliberately placed creation and editing close together, with identical inode, size, mtime and ctime verified on disk. No timestamps were restored by the test. These waits served as controls. They establish no safe waiting period. An older file whose timestamps advance on its first edit can behave differently. Rename and Move acted on newer data in the API checks. Only Delete demonstrated removal of that newer content here.

**Save depends on the supplied token.** On both mounted volumes, after a two-byte change from AA to BB, a stale full-edit revision returned 409 and preserved BB. Submitting the stale listing revision to Save then returned 200 and replaced BB with CC. This corroborates the earlier four FAT32 checks comparing full-edit Save with stale Delete. The listing-token Save is an API path related to A01. The full-edit browser flow was not shown to use that weaker token. [http_api_write.py:130](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_api_write.py#L130) [fs.py:465](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/fs.py#L465)

**Download boundary.** [fs.py:53](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/fs.py#L53) [fs.py:1102](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/fs.py#L1102) [http_transfer.py:50](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_transfer.py#L50) [http_transfer.py:66](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_transfer.py#L66) [http_transfer.py:80](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_transfer.py#L80) [http_transfer.py:90](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_transfer.py#L90) [upgrade-v2.2.4.md:75](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/docs/upgrade-v2.2.4.md#L75)

| Same-size edit completed before request | Old If-Range with Range | Old If-Match with Range | Old If-None-Match without Range |
|---|---|---|---|
| APFS, 2 bytes, 2 MiB and 2 MiB + 1 byte | 200, full response | 412 | 200 |
| FAT32 and HFSX, 2 bytes and exactly 2 MiB with unchanged entry token | 200, full response | 412 | 200 |
| FAT32 and HFSX, 2 MiB + 1 byte with unchanged entry token | 206 | 206 | 304 |

The requested range was bytes 0–1. The small-file digest changed even where the Delete token repeated. Above the cutoff the metadata-only tag still looked strong. An earlier 3 MiB FAT32 run also returned changed bytes under the old tag. A08 concerns changes during streaming. C01 can occur before the request starts. No corrupt Hex display or browser cache entry was directly observed.

**Acceptance.** Verify that a stale destructive action cannot consume a different version. Require a content-bound revision for full-file Save. Provide a trustworthy reviewed identity or refuse destructive operations when storage cannot distinguish changes. Keep download validator decisions separate. An uncertain validator must never authorize a range splice or certify unchanged content. Repeat this matrix across timestamp boundaries and on both sides of the digest cutoff. Merely weakening large-file ETags leaves the mutation paths exposed.

<a id="c08"></a>

### C08 · P0 · Stable macOS files can lose secondary data

**Chrome Save and direct HTTP, no writer or interruption** · [http_api_write.py:155](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_api_write.py#L155) [http_api_write.py:181](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_api_write.py#L181) [http_upload.py:107](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_upload.py#L107) [http_api_write.py:629](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_api_write.py#L629) [fs.py:760](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/fs.py#L760) [fs.py:837](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/fs.py#L837) [fs.py:853](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/fs.py#L853) [fs.py:890](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/fs.py#L890) [upgrade-v2.2.4.md:69](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/docs/upgrade-v2.2.4.md#L69)

A macOS file can hold additional bytes in a resource fork alongside its ordinary contents. Create a file containing `data`, write `fork-content` to the resource fork and set a custom extended attribute `org.example.marker` to `value`. Read both back before testing. For the tree case, add a hard-linked sibling. A separate file created directly on the HFSX destination successfully stored both the fork and the attribute. The test therefore distinguishes destination capability from what the application transferred.

| Operation | Main data and source | Secondary data observed after HTTP 200 |
|---|---|---|
| Chrome Edit and Save on APFS | Edited text present, mode 0640 retained | Fork payload and marker gone |
| Direct full-edit Save, unchanged text or changed text | Correct requested text, mode 0640 retained | Both gone, even when the main bytes stayed identical |
| Raw upload with explicit Overwrite on APFS | New bytes present, mode 0640 retained | Both gone. Skip preserved the existing bytes, fork and marker |
| Copy within APFS, single file and directory | Ordinary bytes copied, sources retained | Destination lacked both. Hard-linked children became independent files |
| Move within APFS | Ordinary bytes moved | Both preserved. Linked children still shared one inode |
| Move from APFS to HFSX, single file and directory | Ordinary bytes moved, sources removed | Resource fork read empty and marker was absent. Linked children became independent files |

The staged replacement paths write the main stream to a new file and apply mode bits. Matching the main-stream checksum cannot detect discarded fork data. Cross-volume Move also changed the standalone file's modification time, while the copied tree members retained the fixture time. The same timestamp difference appeared in local Copy. Timestamp and link behavior are separate preservation-policy issues. They do not independently justify P0.

**Scope.** The P0 recommendation concerns losing actual secondary bytes during an ordinary edit or source-removing Move. It applies to files carrying those bytes. A marker-only change can have lower impact. Explicit Overwrite may intentionally replace all data, and Copy leaves the source available. Define those semantics separately. There is no finding here about the prevalence of resource forks, ACL loss, ownership, Windows alternate data streams or specific application formats.

**Acceptance.** Verify that a normal text edit preserves unedited user data or refuses safely before replacement. For Move, inventory and verify the data that must survive before deleting any source, including nested members. Retain sources and identify unsupported data if the destination or implementation cannot preserve it. Give users a clear policy for Overwrite, Copy, hard links, timestamps and extended attributes. Avoid blindly restoring platform-managed attributes or privileges. Test both capable and incapable destinations and compare each supported stream independently, including a same-text Save.

<a id="a05"></a>

### A05 · P0 · Rename and Skip can overwrite a competing file on the linkless fallback

**Concurrent, storage-specific** · [fs.py:625](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/fs.py#L625) [fs.py:645](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/fs.py#L645) [fs.py:661](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/fs.py#L661) [upgrade-v2.2.4.md:72](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/docs/upgrade-v2.2.4.md#L72)

A mounted FAT32 image rejected hard links with errno 45. Ordinary repeated-name uploads preserved the first file under both policies. A separate process then attempted exclusive creation of the target while a real upload was publishing. The first sweep of 120 trials per policy showed no overwrite. A second sweep varied the relative timing. Both the external exclusive create and the application upload succeeded for the same name once under Skip and once under Rename. The final path held the uploaded bytes. The second sweep stopped at the first such result for each policy, on trial 118 for Skip and 26 for Rename.

**Exposure.** Both a fallback destination and a competing writer are required for this witness. This is a narrow race on actual linkless storage. It does not establish an overwrite by two ordinary application workers on a hard-link-capable volume, and the trial counts are not probability estimates. The fallback's existence check and replace are separate operations.

**Acceptance.** Use a genuine no-replace operation wherever supported. If unavailable, stop with an actionable limitation instead of promising no-clobber and using unconditional replacement. Exercise supported and fallback paths with two application requests and an independent writer. Extend the check to directory publication and cross-volume move publication.

<a id="a04"></a>

### A04 · P0 · A later batch move item can change type after validation

**Concurrent, real batch** · [http_api_write.py:441](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_api_write.py#L441) [http_api_write.py:489](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_api_write.py#L489) [fs.py:898](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/fs.py#L898)

Submit 240 ordinary files with their current listing identities. After the first destination appeared, the independent process moved the last source aside and put a non-empty directory at that name. The server returned 200, count 240. The unrelated directory and its child arrived at the destination. The original last file remained where the independent writer moved it.

The defect is unauthorized expansion of operation scope from a selected file to a different tree. The original file survived at its new location. The 240-item fixture widened the interval without pausing application code.

**Acceptance.** Revalidate each reviewed source and destination immediately before acting, including after waiting on locks. Do not expand scope from a file to a directory. In a three-item regression with the second source replaced, report item 1 completed, item 2 conflicted and item 3 unattempted. Cover replacement by a same-kind object and a changed destination directory.

<a id="a06"></a>

### A06 · P0 · A queued save publishes text the user never submitted

**Browser, network-controlled** · [preview-modal.js:341](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/static/js/preview-modal.js#L341) [preview-modal.js:379](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/static/js/preview-modal.js#L379)

On direct loopback the first acknowledgement arrived before the second editing action. Only A was submitted. Through a forwarding proxy delaying POST acknowledgements by 420 ms and then 650 ms, type A and save, type B and save again, then type C without saving it. Both delayed trials submitted A followed by C, left C on disk and exited Edit. No frontend functions or server state were changed. A normal single in-flight save with later edits retained those edits in a control on the same tag.

This is conditional on overlapping submissions, particularly shortcut use on a slower connection. The timing of the second submission matters. The queued request stores options and rereads the textarea later.

**Acceptance.** Queue the exact submitted bytes or visibly decline a second save while busy. If two saves are accepted, disk ends at B and C stays dirty. Test keyboard, button, Save & close, undo while pending, a conflict on the queued revision and cross-session isolation. A subsequent edit must never inherit an earlier Save decision.

<a id="c02"></a>

### C02 · P0 · Copy can publish bytes from incompatible versions

**Concurrent HTTP Copy on APFS** · [http_api_write.py:619](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_api_write.py#L619) [http_api_write.py:629](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_api_write.py#L629) [fs.py:738](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/fs.py#L738) [fs.py:760](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/fs.py#L760) [fs.py:853](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/fs.py#L853)

An editor, sync process or other writer must change the open source while it is being read for the mixed-output case. The stock server staged a 48 MiB file filled with A. A separate writer acted when 1 MiB was visible at the destination staging path. The server was never paused or modified. Each row returned HTTP 200 and reported the item as completed. The source path remained present throughout ordinary Copy.

| Writer action | Observed destination |
|---|---|
| No change | All 48 MiB of A, byte-for-byte |
| Rewrite the same open file with 48 MiB of B | Two runs yielded 2.5 MiB or 3 MiB of A and the balance B |
| Same rewrite inside a copied directory | 3 MiB of A and 45 MiB of B. The member also inherited the old modification time |
| Truncate the source to 1 MiB | Standalone copy contained 2 MiB. The directory member contained 1.5 MiB. Neither matched the initial or final length |
| Append 1 MiB | The 49 MiB output matched the complete final file |
| Atomically replace the source pathname with B | The open reader delivered the complete old A |

The earlier independent 16 MiB run matched A in the first MiB and B in the last. The exact split is scheduling-dependent. A writer that saves via replacement can produce a coherent older copy. A successful append in one run provides no general guarantee. The harmful case needs no exceptional filesystem. A03 separately establishes that cleanup after moving across volumes can destroy the source.

**Acceptance.** Verify that every successful output corresponds to one coherent, identified version. Detect changes before publication or use a stable snapshot. If consistency cannot be established, retain the source, withhold the uncertain result and identify the failed member. Test single files, nested files and the copy stage of moves with all five writer patterns. Compare complete independent reference bytes. Size checks miss mixed writes, and a digest computed only over the output can certify the wrong bytes.

<a id="a07"></a>

### A07 · P0 · Same-size changes produce a mixed archive that passes integrity checks

**Concurrent, real streamed responses** · [archive.py:282](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/archive.py#L282) [archive.py:385](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/archive.py#L385) [archive.py:446](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/archive.py#L446)

The original 1 MiB test injected a reader callback. The new trial used a 16 MiB regular member with independent random versions A and B. After receiving 256 KiB of response body, the client rewrote the open source in place with equally long B and continued reading. No archive reader was patched.

| Format | HTTP | Extracted bytes | Compared with both references |
|---|---:|---:|---|
| ZIP | 200 | 16,777,216 | Neither matched. Internal CRC passed |
| TAR | 200 | 16,777,216 | Neither matched |
| TAR.GZ | 200 | 16,777,216 | Neither matched |

The ZIP prefix matched A and its suffix matched B. Each TAR variant ended with B's last MiB. The checks establish successful delivery of data matching neither complete source, without assuming the exact split is repeatable. This matters for a live source during export. Stable-file corruption was not demonstrated.

**Acceptance.** Provide a stable member or unmistakably abort if stability cannot be established. Validate identity and revision as well as counts. Verify extracted bytes against independent reference versions. Include same-size writes, changes between preflight and open, and whole-member replacement. Distinguish per-member consistency from a whole-tree snapshot guarantee.

<a id="a08"></a>

### A08 · P0 · A range can carry new bytes with the previous strong ETag

**Concurrent, real HTTP range** · [http_transfer.py:50](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_transfer.py#L50) [http_transfer.py:66](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_transfer.py#L66) [http_transfer.py:144](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_transfer.py#L144)

Retain the first MiB of a 16 MiB file A. Request the remaining bytes with A's If-Match. After receiving 256 KiB of the response, rewrite the inode in place with equally long B. The server returned 206 and the original ETag. The reconstructed full length matched neither A nor B. Its last MiB matched B. A subsequent request with the old tag correctly returned 412.

**Control and scope.** Replacing the pathname atomically with a new file during transfer instead delivered A intact from the open descriptor. This finding concerns snapshot consistency after the conditional request was accepted. The initial If-Match check accepted a current tag. C01 covers a distinct validator collision before a request even begins.

**Acceptance.** A response accepted for a pinned revision must deliver that revision. Define supported snapshot guarantees and fail or restrict verified resume when they cannot be met. A check after all declared bytes have reached the client may be too late. Test full, ranged, resumed and Hex reads with changes before and during transfer, above and below the 2 MiB hashing threshold.

<a id="c03"></a>

### C03 · P0 · Automatic continuation can silently produce the wrong local file

**Chrome menu and real curl 8.7.1 transfers** · [menus.js:111](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/static/js/menus.js#L111) [uploads-core.js:3](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/static/js/uploads-core.js#L3) [http_transfer.py:75](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_transfer.py#L75)

The Chrome context menu emitted `curl -fL -C - -o 'download.txt' '<download URL>'`. The test redirected only the clipboard write into a private browser test variable. Separate curl invocations used the same transfer flags with local configuration and proxies disabled. The command uses the basename and existing local length. It supplies no identity for the prefix. The ordinary Download link is separate.

| Initial state in the local download directory | HTTP result and curl exit | File on disk |
|---|---|---|
| No file, remote A of 4 MiB | 200, exit 0 | Exact A |
| Timed-out download of A, then unchanged remote A | 206, exit 0 | Exact A |
| Timed-out A, then remote atomically replaced by B before resuming | 206, exit 0 | 560,996 bytes of A followed by 3,633,308 bytes of B |
| Completed 1 MiB local download from folder one, then a 4 MiB file with the same basename from folder two | Both exited 0. Second response 206 | 1 MiB from the first file plus 3 MiB from the second |
| Unrelated local file equal to or one byte longer than the remote file | 416, exit 0 in both trials | Entire unrelated file remained, with no new bytes |

The two interrupted first requests were rate-limited and timed out deliberately with exit 28. Their partial files were verified prefixes. The two-folder case needed neither interruption nor a remote edit. The earlier 512 KiB prefix and 1 MiB remote case also produced a mixture. A separate stale If-Range control with a changed tag yielded HTTP 200 and curl exit 33, leaving the partial prefix intact. The generated command lacks this check. Exit behavior is specific to the tested client version.

**Acceptance.** Verify that the default command avoids continuing into or overwriting an existing local name. Offer an unused destination or an explicit refusal. Resume only with a verified association between the prefix and a reliable remote representation, then check final integrity. Test equal and longer local files as well as shorter prefixes, repeated basenames, interruptions and changed revisions. A valid 206 does not prove the prefix belongs to the remote object. Fixing C01 or A08 alone cannot correct an unrelated local prefix.

<a id="a01"></a>

### A01 · P1 · Partial previews still supply an accepted whole-file save revision

**Direct API only** · [http_api_read.py:327](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_api_read.py#L327) [http_api_write.py:130](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_api_write.py#L130) [fs.py:470](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/fs.py#L470)

A preview of a 768 KiB file returned truncated=true, editable=false and a metadata revision. A client using its content plus one character and the returned revision still saved 524,289 bytes with HTTP 200. The full edit API and Chrome both saved 786,433 bytes. The browser test compared every byte to the complete submitted string.

**Correction.** The server receives a complete replacement string. It cannot infer the intent to shorten a file from length. The demonstrated weakness is accepting the metadata token as an edit baseline. This is a client/API contract hazard. No normal browser truncation was demonstrated. A client that ignores the noneditable flag is required for this particular reproduction.

**Acceptance.** Only an eligible full-file edit baseline may authorize ordinary text editing. A listing, snippet, incomplete preview or noneditable document must not accidentally provide equivalent authority. Keep metadata preconditions for entry operations separate. Preserve intentional shortening of fully loaded documents. Test Head, Tail, snippets, mixed endings, binary and oversized originals, plus a valid full edit and a deliberate empty save. Check that rejected operations preserve the complete initial bytes.

<a id="a10"></a>

### A10 · P1 · Failed conflict reload loses the visible draft

**Direct browser, external rename** · [preview-modal.js:164](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/static/js/preview-modal.js#L164) [preview-modal.js:207](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/static/js/preview-modal.js#L207) [preview-modal.js:447](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/static/js/preview-modal.js#L447)

After a draft encountered a real external edit conflict, the file was renamed while the conflict dialog remained open. Choosing Reload latest produced “file not found”, removed the editor and cleared the dirty marker. The external version survived at its new name. No network or frontend fault injection was necessary.

The user chose to reload. The defect is loss of the recoverable editing state when that reload fails. No claim is made that a successful intentional reload must retain the old draft.

**Acceptance.** Preserve the draft until replacement succeeds or the user explicitly discards it. Failed reload, timeout and file removal must leave the draft recoverable. Verify retry, copy-out, Save as copy and later dismissal.

<a id="c05"></a>

### C05 · P1 · A file selected for Copy can turn into an unreviewed directory tree

**Chrome picker and direct HTTP on APFS** · [picker.js:398](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/static/js/picker.js#L398) [picker.js:406](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/static/js/picker.js#L406) [http_api_write.py:566](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_api_write.py#L566) [http_api_write.py:619](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_api_write.py#L619) [dnd.js:205](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/static/js/dnd.js#L205)

Select a file, open Copy and choose the destination. Before submitting, move the selected file aside and create a directory at its original name with an unrelated child. Chrome submitted only source paths and the destination. The server returned 200 and copied the new directory and child. This occurred both immediately and after a two-second delay. The original file remained where the test writer had put it.

With the same source change, Move sent the expected source kind and revision and returned 409 in both trials. Unchanged selections succeeded for both operations. The prior API-only finding is now demonstrated in the browser. The replacement can be complete before the request starts. A04 concerns a later change after Move validation. Copy via drag-and-drop still needs its own replacement test.

**Acceptance.** Verify that Copy cannot silently expand reviewed scope. Bind the source kind and identity at selection, carry them through the picker and drag flows, and verify again before each batch item. On mismatch, require a fresh review before enumerating a replacement tree. Test file-to-file, file-to-directory and directory-to-file changes.

<a id="c07"></a>

### C07 · P1 · Copy and Move accept a replacement destination

**Chrome picker on APFS** · [picker.js:394](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/static/js/picker.js#L394) [picker.js:398](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/static/js/picker.js#L398) [http_api_write.py:411](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_api_write.py#L411) [http_api_write.py:419](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_api_write.py#L419) [http_api_write.py:575](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_api_write.py#L575)

Select a stable source file and choose an empty destination folder in the picker. Before clicking the final button, move that folder aside and create a different empty folder with the same name. The source and its revision remain valid. Neither request included destination identity. Both operations returned 200 and wrote to the new directory. The selected original directory stayed empty. Copy retained the source. Move removed the source path and left the file in the replacement.

This is a misdirected operation with a recoverable file in the test. No bytes were shown lost. It can occur without a slow transfer or overlapping HTTP requests. A09 established a similar problem for queued uploads. The C05 Move control demonstrates why checking only the source cannot cover the destination.

**Acceptance.** Verify that the chosen directory is verified at submission and publication, including later batch items. If it was replaced, stop before mutating that replacement or removing a source. Require a new selection and describe any completed items. Test replacement of a selected child, the currently browsed folder and an ancestor. Distinguish the same directory gaining ordinary children from replacement of the directory itself.

<a id="a09"></a>

### A09 · P1 · A queued upload can split across two directory identities

**Browser, network-controlled + direct HTTP** · [dnd.js:184](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/static/js/dnd.js#L184) [dnd.js:242](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/static/js/dnd.js#L242) [uploads-queue.js:56](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/static/js/uploads-queue.js#L56) [uploads-queue.js:324](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/static/js/uploads-queue.js#L324) [http_upload.py:93](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_upload.py#L93)

Select three files using the browser file input inside d. The first two upload workers committed their files. While their responses were delayed by 800 ms, move d to orig and create a new d. The third file landed in the replacement folder, while the first two remained in orig. The UI reported “3 uploaded”. The original test of navigation to a different folder without replacing d still passes.

A separate direct HTTP upload in explicit Overwrite mode was sent in two halves. An external write between them was replaced. This last behavior is a policy question when the user authorized unconditional overwrite. The split batch is a distinct identity failure.

**Acceptance.** Capture destination identity alongside the display path. Reject a replaced target before mutation. Define whether Overwrite covers revisions created after the gesture, disclose this clearly, and prefer renewed confirmation for changed targets. Test queued batches, folder drops, empty folders and delayed copy or move destinations.

<a id="c04"></a>

### C04 · P1 · Moving an upload's parent exposes unfinished data and defeats cleanup

**Concurrent HTTP operations on APFS** · [fs.py:77](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/fs.py#L77) [fs.py:1006](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/fs.py#L1006) [archive.py:217](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/archive.py#L217) [fs.py:743](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/fs.py#L743) [http_upload.py:389](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_upload.py#L389) [http_upload.py:447](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_upload.py#L447) [http_upload.py:458](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_upload.py#L458) [upgrade-v2.2.4.md:59](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/docs/upgrade-v2.2.4.md#L59)

Start a 2 MiB raw upload and send only the first MiB. Wait for a 1 MiB staging file. Obtain the current parent revision at that point. A separate TFB Rename or same-volume Move of the parent returned 200. No external utility was necessary. The registry matches a resolved path. Once the parent moves, the former key and cleanup path no longer identify the file at its new name.

| Sequence | Observed while the sender was paused | Observed after the request ended |
|---|---|---|
| Parent stationary | Listing and ZIP omitted the active entry | Completion returned 200 with the named 2 MiB file. Early EOF returned 400 with no remaining file |
| TFB Rename or Move, then send the second half | Listing contained one entry. ZIP included a 1 MiB staging member | Upload returned 403. The new directory retained a 2 MiB staging file, with no normal publication |
| TFB Rename, then early EOF | ZIP included a 1 MiB staging member | 400 and a 1 MiB staging file remained |
| External parent rename, then finish sending | Same visibility change | 403 and a 2 MiB staging file remained |

A separate recursive Copy before Rename completed with no staging member. Repeating Copy after Rename, still during upload, returned 200 and copied the incomplete 1 MiB file. Thus export can preserve partial data even if later cleanup improves. The live listing is an API observation. Visibility in the default hidden-file UI was not measured. A18's stationary-directory timing test cannot explain a ZIP created during the upload.

**Acceptance.** Verify that active file ownership and cleanup survive ancestor changes, or parent mutation is refused while the operation is active. Keep unfinished data out of listings, recursive copies and archives through completion, cancellation and failure. Verify the identity of any object being removed. Preserve unrelated user files with similar temporary names. Report unresolved artifacts explicitly. Test deeper ancestor moves, concurrent Save and multipart uploads separately.

<a id="c06"></a>

### C06 · P1 · Unicode aliases can cause a predictable partial Move

**Chrome recursive search and direct HTTP** · [fs.py:555](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/fs.py#L555) [fs.py:595](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/fs.py#L595) [fs.py:1175](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/fs.py#L1175) [fs.py:1223](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/fs.py#L1223) [picker.js:126](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/static/js/picker.js#L126) [upgrade-v2.2.4.md:97](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/docs/upgrade-v2.2.4.md#L97)

Two different source directories preserved distinct spellings of café, using U+00E9 in one and U+0065 U+0301 in the other. The planner applies normalization only if its destination probe detects case folding. A volume can distinguish case and still treat canonically equivalent names as one entry. No concurrent writer was involved.

| Destination | Kit and kit from separate directories | Composed and decomposed names in either order |
|---|---|---|
| Host APFS | 409 before mutation | 409 before mutation |
| Mounted FAT32 | 409 before mutation | 409 before mutation |
| Mounted case-sensitive HFSX | 200, both names and payloads retained at destination | 409 after item one moved. Item two remained at source |

On HFSX, Chrome recursive search found both filenames with a common `-probe.txt` suffix. The picker allowed the batch. The response identified one completed item and one failed item. The first payload was at the destination and the second remained at source. Reversing source order in API tests reversed which spelling went first. There was **no demonstrated overwrite or payload loss**. APFS and FAT32 results establish the planner's observed choice, without proving that every refusal was required by the underlying volume.

**Acceptance.** Verify that preflight accounts for case and normalization independently, including existing names and names proposed within one batch. Resolve known collisions before any mutation or ask for an explicit plan. When behavior is unknown, avoid assuming either equivalence or distinctness silently. Keep per-item results for conflicts arising after preflight. Test both orders and independently vary the source and destination filesystems.

<a id="a11"></a>

### A11 · P1 · Lost upload response is labeled failed after a successful commit

**Browser, controlled acknowledgement loss** · [uploads-queue.js:302](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/static/js/uploads-queue.js#L302) [uploads-queue.js:315](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/static/js/uploads-queue.js#L315)

The proxy forwarded the upload, allowed the server to finish, then closed the connection without delivering the success response. Chrome showed “1 failed”. The file contained the submitted bytes. This is conditioned on a lost acknowledgement. It does not imply that all network errors committed data. In a separate control, explicit cancellation after commit correctly showed an uncertain outcome.

**Acceptance.** Treat unacknowledged post-send failures as unknown. Give users the actual status when it can be reconciled, including server-renamed paths. Do not count an uncertain item as safely retryable. Test dropped acknowledgements, invalid responses, connection loss and partial folder creation.

<a id="a12"></a>

### A12 · P1 · Multipart can report success while dropping a submitted part

**Direct multipart API** · [http_upload.py:225](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_upload.py#L225) [http_upload.py:332](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_upload.py#L332)

A valid first file followed by an existing in-root symlink name produced 200 with one saved path and no skipped or failed path for the second part. No concurrent writer was involved. The equivalent raw upload had returned 400 in a control on the same tag. The ordinary web interface normally submits raw files separately. Rejecting a symlink destination is appropriate. Losing its disposition from the result is the defect.

**Acceptance.** Every submitted part has a disposition and reason. The client must be able to reconcile counts and identify unattempted entries. Keep the original link and its target untouched. Test failure in each position and multi-part retries.

<a id="a14"></a>

### A14 · P1 · Nested unsupported members can disappear from archives

**Direct, POSIX special-file policy** · [archive.py:320](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/archive.py#L320) [archive.py:339](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/archive.py#L339)

A directory containing only a FIFO produced an empty ZIP, with no directory record. This is independent of the concurrent archive problem. The application should not read a FIFO as a regular file. Omission may be intentional. The exposed reliability issue is that the caller sees no indication of exclusions and cannot distinguish an empty export from a complete representation of the requested directory.

**Acceptance.** Explicitly reject or enumerate unsupported members. Preserve empty directory structure after filtering where promised. Distinguish intentional exclusions from read failures. Test a mixed tree and a tree with no eligible children.

<a id="a15"></a>

### A15 · P1 · A patch labeled exportable can fail to apply

**Direct browser and independent consumer** · [diff.py:143](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/diff.py#L143) [diff.py:408](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/diff.py#L408) [diff-render.js:619](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/static/js/diff-render.js#L619)

Compare two valid UTF-8 inputs containing abc, a literal U+2028 separator, def versus xyz, and final LF. Chrome offered an export and generated a two-line LF hunk. With the expected source bytes installed at the patch destination, git apply --check returned 1. The identical test with ordinary LF replacing U+2028 returned 0. This isolates the separator mismatch from the different filenames in the patch headers. It is a deterministic edge case. The tested consumer rejected the patch. No silently corrupted application was observed.

**Acceptance.** Preserve separators that are content under unified diff semantics, or disable export where round-trip fidelity is unavailable. Test U+2028, U+2029, NEL and form feed using an independent consumer. Apply the patch and compare the resulting bytes for both clipboard and download.

<a id="a13"></a>

### A13 · P2 · Recursive deletion only validates the selected root entry

**Policy decision** · [fs.py:451](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/fs.py#L451) [http_api_write.py:764](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_api_write.py#L764) [http_api_write.py:793](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_api_write.py#L793)

A nested file created after listing did not change the selected root directory's entry revision. Deleting that root with the old selection removed the new descendant as well. This is repeatable without an overlapping request. Recursive deletion by current directory scope may intentionally do exactly this. A snapshot of reviewed descendants is a stronger feature, and the existing root token cannot supply it.

**Scope.** The selected root remained the same. The original stale file-to-directory confirmation control correctly blocked deletion. The requirement here is unambiguous scope and a test for the documented rule.

**Acceptance.** Define whether confirmation covers all descendants at execution time or only reviewed contents. If the former, explicitly disclose that new descendants are included. If the product offers reviewed-tree guarantees, detect drift and require renewed confirmation or a recoverable deletion model. A root token alone does not establish a frozen tree.

<a id="a16"></a>

### A16 · P2 · Revision, name and capability semantics need clarification

**Direct HTTP and contract clarification** · [http_api_write.py:101](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_api_write.py#L101) [http_api_write.py:309](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_api_write.py#L309) [fs.py:249](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/fs.py#L249) [http_api_read.py:370](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_api_read.py#L370)

- The current download ETag sent as If-Match to Save returned 409 for an unchanged file. Its content revision worked. The project explicitly separates these tokens in [upgrade-v2.2.4.md:75](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/docs/upgrade-v2.2.4.md#L75). Rejecting the ETag is appropriate under that contract. Clarify the write header fallback or remove the ambiguity. The unchanged file remained intact.
- Rename with only the current entry revision, omitting kind, succeeded even though [upgrade-v2.2.4.md:67](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/docs/upgrade-v2.2.4.md#L67) describes kind as mandatory. The revision itself encodes kind. No independent data loss was shown. Resolve the contract mismatch.
- The requested name `" value "` was returned as `"value"`. Reject unsupported literal whitespace or show the effective name before committing. Test collisions and consistency with upload.
- A large text prefix followed by an invalid byte beyond the preview window returned `can_load_full_edit=true`. Full edit correctly returned 400. Describe the flag as permission to try loading, or establish eligibility first. Preserve the refusal.

**Acceptance.** Publish and test one contract for each token, mandatory field, literal filename and edit capability. A rejected call must preserve the original, and a client must be able to determine which action remains available.

<a id="a17"></a>

### A17 · P2 · Rebuild differs by one gzip header byte on macOS

**Repeated local build check** · [build.py:399](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/scripts/build.py#L399)

The repository build check failed on this machine with pinned esbuild 0.28.2. Comparing an in-memory rebuild under Python 3.12.16 with the release identified one differing source line in the embedded Base85 payload. Decoding showed equal 59,771-byte gzip lengths. Only byte offset 9 differed, 3 versus 19. Decompressed HTML was identical. This does not indicate a functional frontend mismatch.

**Acceptance.** Specify the canonical build environment or normalize platform-dependent compression metadata. Test both byte reproducibility and decompressed parity. Keep the content check even if build metadata is normalized.

<a id="a18"></a>

### A18 · P2 · Three filesystem assumptions and a timing-dependent test

**Repeated local suite + instrumented observation** · [test_fs_multipart.py:375](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/tests/test_fs_multipart.py#L375) [test_http_api.py:821](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/tests/test_http_api.py#L821) [test_http_api.py:893](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/tests/test_http_api.py#L893) [test_transfers_archive.py:132](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/tests/test_transfers_archive.py#L132)

With Python 3.12.16 and pinned esbuild, 105 tests in five modules produced **101 passes, 2 failures and 2 errors**. The modules were `test_fs_multipart`, `test_http_api`, `test_transfers_archive`, `test_edge_cases_and_cli` and `test_frontend_build_and_http`.

- Two tests assume that case-distinct names can coexist. One hard-link fixture tries to create a second case spelling on a volume where it already exists. The real case-insensitive move control returned 409 and preserved both sources. These three outcomes do not demonstrate a recurrence of the original case-collision data loss.
- The interrupted-upload test failed intermittently. In two instrumented runs a concurrent list returned before cleanup in 3/30 and 1/30 trials. After the specific worker finished, the root was empty in all 60 trials. This evidence concerns interrupted uploads in a stationary directory. See C04 for a separate, real residue case after directory rename.

An additional run of the three filename tests on case-sensitive HFSX produced one pass and two errors. The failing fixtures assumed exact Unicode spelling or coexistence of normalization-equivalent names. Distinguish case folding from Unicode normalization when selecting fixtures. The full 105-test suite was not repeated on HFSX.

**Acceptance.** Probe the actual destination's capabilities and run both filesystem variants where available. Make the cleanup check wait for the specific worker to finish with a bounded deadline. Keep a separate test for staging visibility during an active upload.

<a id="legacy"></a>

## 5. Historical coverage and regression obligations

Use this table to preserve earlier coverage when planning the next update. Each historical ID appears once. The v2.2.2 audit used a different baseline. Its 29 passing tests and the v2.2.4 subset of 105 tests cannot be combined into a release result.

- **Control** records a specific positive observation on v2.2.4. The remaining tests in that row extend coverage. A linked A/C entry identifies a related limitation.
- **Retest** means the exact historical scenario needs explicit candidate evidence. It carries no claim that the original failure persists. **Current** identifies a relevant observed failure.
- **Corrected**, **Policy** and **Capacity** preserve a correction, a scope decision or a design limit. These labels add no confirmed defects.

| Prior ID | Evidence or related ID | Observation and candidate check |
|---|---|---|
| 01 | Control + [A01](#a01) | Chrome preserved the full 768 KiB text and appended one byte, yielding 786,433 bytes. Test both preview edges, multibyte splits and direct clients. |
| 02 | Control | Editing a literal percent-encoded name left the space-named sibling unchanged. Repeat through history, JSON, download, archive and every mutation. |
| 03 | Control + [C08](#c08) | Mode 0640 survived the APFS edit. Check modes 0600 and 0755, hard-link consent and per-stream preservation separately. |
| 04 | Control + [A02](#a02), [C01](#c01) | An already stale content revision returned 409. Reject missing preconditions and exercise simultaneous writers and stale metadata. |
| 05 | Control + [A06](#a06), [A10](#a10) | A single delayed Save retained newer edits. Verify separate submitted, acknowledged and dirty snapshots. |
| 06 | Control + [A06](#a06) | Two identical shortcuts generated one request. Serialize distinct submissions safely across all triggers. |
| 07 | Control | CRLF remained clean and byte-preserving. Test LF, CR, BOM, mixed endings and final-newline state. |
| 08 | Control + [A01](#a01), [A16](#a16) | Invalid bytes beyond the preview caused full edit to refuse. Require a lossless full round trip for editing. |
| 09 | Retest | Exercise the supported content limit with escaped JSON, multibyte text and long paths. Reject over-limit input without losing the draft. |
| 10 | Control | A delayed Tail response left the draft intact. Repeat through rapid navigation, close and reopen. |
| 11 | Retest · [A04](#a04), [C06](#c06) | Reject overlaps, duplicate aliases and ancestor/descendant Move sets before mutation in both orders. |
| 12 | Retest · [A13](#a13) | Check overlapping Delete selections, protected roots and unsupported types in both orders. Prevent repeat removal. |
| 13 | Retest · [A11](#a11), [A12](#a12), [C06](#c06) | Inject first, middle and final item failures. Reconcile actual names, partial outcomes and retries. |
| 14 | Retest · [A03](#a03), [C02](#c02), [C04](#c04) | Fail a tree copy mid-member. Keep incomplete trees out of final names and clean up only owned data. |
| 15 | Control + [A05](#a05) | Repeated-name uploads worked without competition. Under competition, Rename keeps both payloads and Skip preserves the winner or refuses safely. |
| 16 | Control | A blocked empty-folder request was reported. Separate created, existing, failed and unattempted results. |
| 17 | Control | An unreadable dropped file was reported. Exercise incomplete directory enumeration without claiming a known descendant count. |
| 18 | Corrected | The old handler did return JSON. Keep the actionable parent-conflict response and verify a subsequent request works. |
| 19 | Retest · [A12](#a12) | Preserve committed-part accounting when a later multipart body fails, is interrupted or is rejected. |
| 20 | Retest · [C04](#c04) | Keep genuine user names beginning with `.tfb-tmp-` visible and exportable. Hide only owned active staging data. |
| 21 | Retest | Force a transfer fallback after a partial send. Continue only at a known unsent offset or terminate. Verify no repeated prefix. |
| 22 | Retest | Cause premature EOF in full and ranged responses. Fail visibly and prevent connection reuse after incomplete framing. |
| 23 | Retest · [A07](#a07), [A14](#a14) | Fail a 600,000-byte member after 524,288 bytes. Detect missing bytes even if an archive reader accepts the CRC. |
| 24 | Retest | Run slow CLI Copy, Move, recursive Delete and cleanup near idle shutdown. Keep the server alive through completion. |
| 25 | Control | A late search response did not supersede the newer filter. Repeat with errors and changed directories. |
| 26 | Control | Refresh retained a nested result. Test reconnect, upload completion, live refresh and selection reconciliation. |
| 27 | Control | Hidden descendants stayed excluded in the tested search. Toggle visibility and verify limits and selection. |
| 28 | Retest | Measure very wide directories and delayed metadata reads. Stop cooperatively and mark incomplete results. |
| 29 | Retest | Reserve exact byte equality for verified complete stable inputs. Distinguish partial windows and lossy text. |
| 30 | Policy | Label whitespace-normalized equivalence distinctly from byte identity. Preserve exact comparison status where available. |
| 31 | Control + [A15](#a15) | A final-newline change generated a real hunk and EOF marker. Apply patches in both directions to independent fixtures. |
| 32 | Control + [A15](#a15) | Truncated comparison disabled patch export. Check stale, filtered, pending and lossy comparisons for both export paths. |
| 33 | Control | Emoji-adjacent highlights aligned. Repeat with multiple non-BMP and combining characters in both layouts. |
| 34 | Capacity | Measure browser memory and cancellation for bulk ZIP. Verify accurate preparation and completion states. No out-of-memory failure was established. |
| 35 | Capacity | Measure preflight memory and first delivery on deep and wide trees. Keep completeness checks during cancellation and source changes. |
| 36 | Retest · [A16](#a16) | Check a literal POSIX backslash against a nested path, including Overwrite and empty folders. Preserve or reject before creation. |
| 37 | Control + [C06](#c06) | Case-equivalent Move returned 409 and preserved both sources on the insensitive host. Test normalization separately. |
| 38 | Control + [A04](#a04), [A13](#a13), [C01](#c01) | The replacement directory survived confirmation for an old file. Test same-kind replacement, stale bytes and descendant scope. |
| 39 | Control | An old Save response left a different editor intact. Repeat after reopening the same path. |
| 40 | Retest | Retarget a symlink between preview and Save. Preserve the refusal to inline-edit through a link and keep both targets intact. |
| 41 | Control + [A09](#a09), [C07](#c07) | Navigation alone during a drop did not redirect it. Replace the selected destination while work remains queued. |
| 42 | Control + [A11](#a11) | Explicit cancellation after commit produced an uncertain outcome. Reconcile late, dropped and duplicate acknowledgements. |
| 43 | Current · [C01](#c01), [A08](#a08) | Test validator reuse before a request and consistency during transfer separately. Verify the full reconstructed file. |
| 44 | Retest · [A08](#a08), [C01](#c01) | Cover weak, malformed, mismatched, stale date, absent and matching validators. Only a qualifying supplied validator may authorize splicing. |
| 45 | Retest | Replace or rewrite during hashing. Bind digest, size, revision and the preview receiving the response to one coherent object. |
| 46 | Control | A sparse file's last page started at `0x100000000`. Check navigation, offsets and copied bytes immediately around 4 GiB. |
| 47 | Retest | Exercise 1,999, 2,000 and 2,001 entries with in-place writes. Test polling and supported native watches. Mark uncertain freshness and reconcile. |

<a id="risks"></a>

## 6. Remaining risks and evidence boundaries

Some branches of the original risk register now have witnesses. Test the remaining branches separately. Preserve a reason and evidence for each disposition. An untested consequence stays unverified.

| Prior risk | Established boundary | Outstanding test and requirement |
|---|---|---|
| R1 · Crash durability | Normal-process publication was observed. The [flush helper](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/fs.py#L121) [called during Save](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_api_write.py#L163) before [replacement](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/84e4a0c9b2888983733818b76e18e5ae15f9dc73/src/tfb/http_api_write.py#L181) cannot establish persistence after power failure. | Specify visibility versus durability. Test interruption on both sides of publication, failed flush and low space. Check recovery of previously committed data against the stated guarantee. |
| R2 · Cross-volume writes and cleanup | A03 demonstrated source loss with a live writer. C08 demonstrated lost secondary data on a static source. A05 concerns a competing creator during upload. | Cover a changed nested member during Move cleanup, permission changes, failed source removal, new destination occupants, interruption and remote cleanup. Verify retained sources and partial results. |
| R3 · Staging ownership | C04 established that renaming a parent can put unfinished data into ZIP and Copy. A18 separates a stationary cleanup timing issue. | Exercise deeper ancestors, multipart and Save staging, cancellation and restart. Confirm cleanup never removes another object's bytes, including a legitimate user file with a similar name. |
| R4 · Notifications and selection | Filter, search and refresh controls cover a subset of visible state changes. A09 and C07 establish destination drift. | Disconnect sync, change a selected object, reconnect, hide selected rows and change filters. Disclose total scope and reconcile before destructive action. Test stale notifications and late results. |
| R5 · Name conversion and aliases | A16 observed whitespace trimming. C06 established partial execution under Unicode equivalence on HFSX. | Exercise reserved names where applicable, case-only rename rollback with a new occupant, literal separators and differing source/destination rules. Preserve both payloads or stop before mutation. |
| R6 · Concurrent reads | A07, A08, C01 and C02 establish specific archive, range, validator and copy failures. C03 is a separate client prefix problem. | Change inputs while hashing, expanding Diff gaps, paginating Hex and reading previews. Bind all displayed and exported results to coherent revisions. State whether any whole-tree snapshot guarantee exists. |

**Final handoff.** Return the candidate-specific plan, implementation summary, per-ID evidence, remaining limitations and a release recommendation. Where a safe implementation is unavailable, identify exactly what is disabled, which user operations remain available and how users recover their data. A release claim should describe only guarantees demonstrated on the candidate.
