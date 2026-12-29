# Tiny File Browser v2.3.0 — File Integrity Engine v2 (Single-Wave Holistic Refactor)

> **Current Step:** `Wave 1a` (ready for `/teamwork`) | **Progress:** `Prep-A ✓` · `Prep-B ✓` · `Wave 1a ▶` · `Wave 1b ○` · `Release-A ○` · `Release-B ○` · `Release-C ○`  
> **Baseline:** `v2.2.5` (`ea1e8d450e3d1934250458f878f4fbc30222d89c`; bundled `file_browser.py` `429,989 B`, SHA-256 `462f8311e9e99a19402657c165bc366f953b6d6712103c7e329dec3937358eed`; archived plan: [archive/upgrade-v2.2.5.md](archive/upgrade-v2.2.5.md))  
> **Audit Sources:** [audits/audit-v2.2.5.md](audits/audit-v2.2.5.md) (`10` scenarios `D01`–`D10`: `4 P0`, `4 P1`, `2 P2`; `4` reopened prior IDs `C01`, `C05`, `C08` dirs, `A07`; `5` explicit Section-4 boundary items) · [audits/audit-v2.2.4.md](audits/audit-v2.2.4.md) (`26` A/C controls) · [audits/audit-v2.2.2.md](audits/audit-v2.2.2.md) (`47` historical controls `01`–`47`)  
> **Target:** `v2.3.0` (Minor Architectural Release — Dedicated Backend Integrity Kernel, Backend-Authoritative Fail-Closed Semantics, Single-Wave `/teamwork` Delivery)  
> **Workflow:** 4-role disjoint path governance + permanent `main`/`dev`/`test` branches + Two-Pass independent QA + canonical `Prep -> Wave -> Release` lifecycle ([architecture/dev-test-workflow.md](architecture/dev-test-workflow.md))  
> **Budgets & Waivers:** [architecture/budgets.json](architecture/budgets.json) · [waivers.json](waivers.json)

---

## 1. Architectural Rationale (`v2.3.0`), Integrity Doctrine & Seven Core Decisions

Independent verification against tagged `v2.2.5` (`ea1e8d4`) reproduced all eight original outcomes (`D01`–`D08`) and surfaced two additional scenarios (`D09`, `D10`), reopening `C01`, `C05`, `C08` (directories), and `A07`, with five explicit contract boundaries in Section 4 of [audits/audit-v2.2.5.md](audits/audit-v2.2.5.md).

### Why `v2.3.0` (Not `v2.2.6` and Not `v3.0.0`)

`v2.2.4` and `v2.2.5` were patch releases (`2.2.x`) that applied targeted fixes atop `v2.2`'s fragmented layout. Three consecutive cycles exposed five structural root causes: (1) frontend selection-by-path plus automatic `/checksum` token minting (`D01`, `D09`), (2) `2 MiB` ETag latency cutoffs disabling coherence checks on downloads, archives, and checksums (`D02`, `D04`), (3) asymmetric primitives across files vs directories (`D03`), uploads vs recursive Copy staging (`D06`), and logical xattrs vs physical AppleDouble sidecars (`D07`), (4) `st_ctime_ns` hard-link self-conflicts (`D08`, `D10`), and (5) boolean-flag editor concurrency (`D05`).

Extracting a dedicated backend integrity kernel (`src/tfb/integrity.py`, prefix `_INT_*`), locking strict fail-closed integrity semantics across every mutation and export, and resetting the bundle ceiling to `2 MiB` so correctness precedes size tuning constitute a genuine **minor architectural release (`v2.3.0`)**. It remains 100% backward-compatible with existing CLI flags, zero-runtime-dependency stdlib execution, stdin streaming, and HTTP/VPN ergonomics, so a breaking `v3.0.0` bump is unnecessary.

### Why Single-Wave Delivery (`Wave 1a` -> `Wave 1b`) Optimized for `/teamwork`

Splitting tightly coupled integrity invariants across 3–5 sequential Dev/Test waves multiplies handoff latency, merge overhead, and partial-fix drift without improving isolation. Extracting `src/tfb/integrity.py` breaks the `2,129`-line `src/tfb/fs.py` bottleneck and partitions `Wave 1a` into **4 file-disjoint `/teamwork` tracks** across 2 parallel stages, followed by **1 unified Independent QA wave (`Wave 1b`)** exercising every `D01`–`D10` harness, combined interaction group, and retained historical control together.

### Core Integrity Doctrine (Non-Negotiable)

1. **Backend-Authoritative Fail-Closed Boundary:** The frontend is strictly a gesture-capture and refusal-disclosure layer. It captures immutable user intent (`PinnedSelection`, `dir_id`, `editorDraftEpoch`), submits requests to the backend, and surfaces backend refusals clearly in themed `<dialog>` modals, notices, or toasts. It **never** synthesizes, refreshes, or upgrades precondition tokens behind the user's back. The backend is the sole file-integrity authority: whenever identity, byte coherence, secondary-stream fidelity, hard-link topology, atomic publication, or staging cleanup cannot be **provably guaranteed**, the backend **must refuse** (`409` / `412` / `428` / `501` or an unmistakable incomplete-stream abort) before mutating real user files or completing an export.
2. **Correctness First, Size Discipline Second (`2 MiB` Engineering Ceiling):** Raise `file_browser_disk_bytes` to `2 MiB` (`2,097,152 B`), `file_browser_gzip_bytes` to `512 KiB` (`524,288 B`), and `shell_gzip_bytes` to `160 KiB` (`163,840 B`) via `WAIVER-v2.3.0-01` in `Prep-B`. This immediately eliminates the `91 B` headroom pathology (`429,989 / 430,080 B`) that pressured terse variable compression and point-patch shortcuts. Runtime stays 100% Python stdlib, identifiers stay readable, cold boot stays 2-RTT, and expected shipped size remains compact (`~460–550 KiB` disk, `~140–170 KiB` gzipped). Optional ceiling tightening is deferred until after independent audit sign-off (e.g., `v2.3.1+`).
3. **Unified Primitives Over Point Fixes:** Every integrity invariant lives once inside `src/tfb/integrity.py` (backend) or the immutable selection/editor-FSM stores (frontend) and is consumed symmetrically across all routes, entry types (files and directories), and clients.

**Release hold gate:** Hold writable `v2.3.0` until all **4 `P0` scenarios** (`D01`, `D09`, `D02`, `D03`), all **4 `P1` scenarios** (`D04`, `D05`, `D06`, `D07`), both **`P2` scenarios** (`D08`, `D10`), all **5 Section-4 decisions/boundaries**, all **6 combined interaction groups** (Section 3.4), and all retained historical controls (`01`–`47`, `A01`–`A18`, `C01`–`C08`) pass with independent unmodified-bundle evidence and `python3 -BP scripts/verify.py --full` exits `0` with **`0 skipped`**.

---

### 1.1 Seven Architectural Decisions

1. **Dedicated Backend Integrity Kernel (`src/tfb/integrity.py`, `_INT_*`) + `Prep-B` Bridge:**
   - Insert `"integrity.py"` immediately after `"config.py"` in `scripts/build.py:MODULE_ORDER`, creating a clean acyclic DAG (`config.py -> integrity.py -> fs.py -> diff.py / archive.py / http_*.py`).
   - Follow the proven `v2.2.3` modularization bridge pattern in `Prep-B`: add `_OPTIONAL_UNTIL_INTEGRITY_SPLIT = frozenset({"integrity.py"})` inside `scripts/build.py` so `Prep-B` passes `build.py --check` before `src/tfb/integrity.py` exists, then remove that bridge in an isolated `Prep-C` Governance commit once `Wave 1b` merges.
   - Keep backward-compatible re-exports in `src/tfb/fs.py` (`get_volume_capabilities`, `read_secondary_data`, `write_and_verify_secondary_data`, `make_staging_path`, `is_active_staging_path`, `compute_open_file_sha256`, `has_active_upload_in_dir`) so existing unit/cross-storage tests continue working without churn.

2. **Backend-Authoritative Identity & Immutable `PinnedSelection` (`D01`, `D09`, `C01`, `C05`):**
   - **Delete `_resolveCoarseFileRev()` completely** from `src/tfb/static/js/uploads-core.js`, `src/tfb/static/js/picker.js`, and `src/tfb/static/js/dnd.js`. The frontend must never call `GET /_tfb/api/checksum` automatically to replace or mint a mutation precondition.
   - Replace `state.selected` (`Set<path>`) + mutated `state.selectedMeta` in `src/tfb/static/js/state-selection.js` with an immutable `Map<path, PinnedSelection>` frozen at selection time (`{ path, name, kind, size, mtime, rev, dir_id, coarse_timestamp, pinnedAt }`). Expose `resolvePinnedEntry(path)` used **exclusively** by mutating actions (`Delete`, `Rename`, `Move`, `Copy`, DnD, Picker); mutations never read live `state.entries` or `state.searchEntries` to silently upgrade a `rev`. Single-row actions launched from `openRowMenu()` pass the frozen entry captured when the menu opened.
   - Reconcile `state.selected` on **every** refresh path (`loadDirectory()`, `runRecursiveSearch()`, WS sync, manual Refresh, post-`409` recovery, and post-upload Overwrite): keep only unchanged entries (`fresh.kind === pinned.kind && fresh.rev === pinned.rev`). **Auto-deselect** any vanished, replaced, modified, type-changed, or overwritten entry (including rows hidden by active filters or search) and display an explicit toast/banner naming the invalidated item(s), requiring a fresh deliberate selection.
   - Upgrade bulk Delete/Move/Copy `<dialog>` confirmations to name affected items (first `3` + `+N more`) and kind counts (`files`, `folders`, `symlinks`) instead of count-only messages.
   - On the backend, preflight the entire batch before mutating item `1` and refuse `> 2 MiB` mutations on coarse-timestamp volumes lacking a 7-colon content `rev` with `409 coarse_timestamp_unverifiable`. Extend `GET /_tfb/api/checksum` with optional `expected_rev` and `expected_kind` parameters so the backend rejects substituted objects (`409 conflict`) even during explicit verification. When the UI receives `409 coarse_timestamp_unverifiable`, display an explicit two-step **Inspect & Confirm `<dialog>`** showing the server-verified SHA-256, size, `mtime`, and match status against the original selection, requiring explicit re-confirmation before any retry.

3. **Size-Unbounded Coherent Read, Download, Range & Archive Engine (`D02`, `D04`, `A07`, `A08`, `R6`):**
   - Strictly restrict `_FS_ETAG_HASH_MAX_BYTES` (`2 MiB`) to eager strong-`ETag` computation and in-memory `If-Match`/`If-Range` snapshot caching **only**. Remove every `<= _FS_ETAG_HASH_MAX_BYTES` guard that disables post-read coherence verification.
   - Fix coarse-timestamp probing (`is_coarse_timestamp_dev` in `src/tfb/integrity.py`): remove the premature `or` fast-path (`st_mtime_ns % 1_000_000 != 0 or st_ctime_ns % 1_000_000 != 0`). Probe once per `st_dev` when `allow_probe=True`; when `allow_probe=False`, conservatively require **both** `mtime` and `ctime` sub-millisecond components to be non-zero, and never permanently cache an unprobed `False`.
   - Implement unified **2-pass open-fd coherence verification** (`O(1)` RAM, `0` temp disk) in `src/tfb/integrity.py`:
     - **`api_checksum` (`D04`):** **Unconditional** 2-pass open-fd SHA-256 (`pass1_digest == pass2_digest` plus `fstat` and path `stat` stability) on **all** volumes and **all** sizes; return `409 file_changed` on any drift.
     - **`api_text` (`mode=edit` & preview) and `diff.py` (`_diff_read_window`, `_diff_stable_sha256`):** 2-pass byte/digest verification on coarse volumes and all full `<= 2 MiB` reads; return `409 file_changed` on drift.
     - **`http_transfer.py` Downloads & `Range` (`D02`, `A08`):** Serve `<= 2 MiB` full/pinned responses from the 2-pass-verified RAM snapshot. Stream in userspace (disabling blind `os.sendfile()`) with running `h_sent`, final-byte holdback (`N-1`), and Pass-2 open-fd `h_verify == h_sent` whenever `should_double_pass_verify()` returns `True` — i.e., **any** of: (a) `coarse_timestamps == True` (**all sizes, fresh and aged**), (b) `st_mtime_ns` or `st_ctime_ns` is within `5 s` of current time (closing Linux 4 ms-tick and fresh-file races), or (c) `file_size <= 64 MiB` (fast page-cache verification). Only `> 64 MiB` quiescent (`>= 5 s` old) files on verified fine-timestamp volumes use `os.sendfile()` (still with per-512 KiB `fstat` + final-byte holdback). Any drift aborts short of `Content-Length` with `self.close_connection = True`, while benign atomic pathname replacement preserves `AA` delivery on the open fd. For unconditional `Range` (`206`), verify the exact `[start .. end]` slice in two passes (`O(send_len)` I/O — a `16 KiB` Hex page on a `4 GiB` sparse file reads only `32 KiB` total) before emitting the final byte.
     - **`archive.py` (`D02`, `A07`):** Remove the `st.st_size <= _FS_ETAG_HASH_MAX_BYTES` cutoff in `_archive_open_check()`. Verify `h_verify == h_sent` plus `fstat`/`stat` for any coarse-volume member (**all sizes**), any `< 5 s` recently modified file, and any `<= 64 MiB` member before closing the member or emitting ZIP Central Directory, TAR EOF blocks, gzip trailer, or HTTP chunk `0\r\n\r\n`.

4. **Unified `StagingScope` Transaction Manager (`D06`, `C04`, `R3`):**
   - Route **all** staging writers (raw and multipart Upload, Save, single-file Copy, recursive Tree Copy, `EXDEV` file/dir Move, and case-only Rename) through `StagingScope` in `src/tfb/integrity.py`.
   - Hold an open `parent_fd` (`O_RDONLY | O_DIRECTORY`) from allocation through publication or abort. Generalize active-ancestor `(st_dev, st_ino)` refcounts across all staging operations so in-app TFB Rename/Move/Delete rejects mutating an active staging ancestor with `409 active_upload_in_parent` (for uploads) or `409 active_operation_in_parent` (for Copy/Move/Save). Verify parent `(st_dev, st_ino)` immediately before publication (`409 dest_changed` on external move).
   - Provide `rmtree_staging_by_dir_fd(parent_fd, name, expected_ino)` verifying exact `(st_dev, st_ino)` and `S_ISDIR` through `parent_fd` before recursive `dir_fd`-anchored removal. Apply best-effort `os.fchmod(child_fd, mode | 0o700)` on owned staged read-only subdirectories so cleanup never stalls on `0555` dirs. Never sweep by filename prefix.
   - **Strict Orphan Isolation Invariant:** Call `unregister` only after confirmed publication or confirmed removal. Transfer any unrecovered `(st_dev, st_ino)` into `_INT_ORPHAN_STAGING_INODES` so `is_active_staging_path()` permanently hides it from listings, search, Copy, and ZIP/TAR exports while emitting an explicit warning/error response.

5. **Uniform Node Secondary-Data Preservation & macOS AppleDouble Reconciliation (`D03`, `D07`, `C08`):**
   - Inventory, copy, and independently read-back-verify safe user xattrs uniformly on **root, nested, and empty directories** as well as regular files across **both** Copy and Cross-Device (`EXDEV`) Move (excluding OS-managed `security`/`ACL`/`quarantine`/`provenance`/`macl`/`decmpfs`/`rootless`/`lastuseddate`/`genstore` keys; never reading `..namedfork/rsrc` on directories).
   - Create staged directories with `(mode & 0o777) | 0o700`, write and independently read-back-verify directory xattrs in post-order **before** `os.utime()` and final restrictive `os.chmod()`. Enforce the same fail-closed policy (`409 secondary_data_unsupported` with `failed_paths` and `failed_attrs`, leaving source intact) on **both** Move and Copy. Re-verify both source and published destination directory xattrs before `os.rmdir()` on `EXDEV` Move.
   - Add a cached per-`st_dev` `uses_appledouble_xattrs` probe to `VolumeCapabilities` on Darwin (testing whether setting a probe xattr materializes a `._<probe>` companion). During tree traversal, sort non-`._*` entries ahead of `._*` entries. Classify genuine kernel-managed AppleDouble companions (for **both** files and subdirectories) strictly when **all three** hold: (a) source volume has `uses_appledouble_xattrs == True`, (b) sibling `<base>` exists in the same directory, and (c) file header starts with AppleDouble magic `b"\x00\x05\x16\x07\x00\x02\x00\x00"`. Reconcile genuine companions with logical xattr transfer of `<base>` (preventing `errno 17 EEXIST` collisions on FAT32/exFAT and ghost `._*` files on native-xattr APFS/HFSX), while copying literal user-created `._*` files verbatim via `O_EXCL` + SHA-256 verification.

6. **Hard-Link-Aware Batch Tracker, Cross-Volume Move Policy & Post-Publication Destination Verification (`D08`, `D10`, Audit Section 4.1):**
   - **Same-volume batch Move/Delete (`D10`):** `BatchInodeTracker` identifies shared regular-file `(st_dev, st_ino)` groups in Pass-1 preflight and records exact post-self-mutation `(st_nlink, st_ctime_ns)` updates inside the held directory lock when TFB itself unlinks or moves a link. Remaining siblings keep strict `(st_dev, st_ino, st_size, st_mtime_ns)` and coarse-volume SHA-256 checks so unrelated later items complete cleanly while genuine external edits still fail closed with `409 conflict`.
   - **Cross-volume (`EXDEV`) Move (`D08`):** `plan_tree_hard_links()` detects intra-tree hard-link groups **before** staging or retiring any source. When destination `supports_hardlink == True` (APFS -> APFS, APFS -> HFSX, Linux ext4 -> ext4), preserve intra-tree link sharing inside staging (`copy_file_verified()` for first member + `os.link()` for siblings) and retire source siblings cleanly via `BatchInodeTracker` (`200 OK`). When `supports_hardlink == False` (APFS -> FAT32/exFAT), fail closed **before** retiring any source (`409 hard_link_cross_volume_unsupported`, identifying linked groups and recommending Copy for independent copies).
   - **Post-publication destination verification (Audit Section 4.1):** Before unlinking each source leaf or calling `os.rmdir()` on each source directory in `EXDEV` Move, verify **both** unchanged source **and** intact published destination (`(st_dev, st_ino)`, `st_size`, `st_mtime_ns`, secondary data, and coarse-volume SHA-256). Retain source and return `409 partial_source_retained` with explicit reconciliation guidance on any drift.

7. **Editor Finite State Machine (`D05`), Section-4 Closures (`C03`, `A16`, Overwrite Disclosure) & `Prep-B` Governance/CI:**
   - Refactor `src/tfb/static/js/preview-modal.js` and `src/tfb/static/js/core.js` to explicit `state.editorPhase` (`"viewing" | "editing" | "saving" | "conflict" | "reloading"`) and monotonic `state.editorDraftEpoch`. Entering `"reloading"` visibly locks `#preview-editor-textarea` (`readOnly = true`, loading notice, disabled Save/Cancel, blocked `Ctrl+S`/`Cmd+S`); response handlers check `previewSessionId`, `previewViewReqId`, **and** `editorDraftEpoch === reloadStartEpoch`, re-prompting rather than discarding newer edits on mismatch. Failed reloads restore `"editing"` with the draft intact (`A10`).
   - Harden `copyCurlCommand()` (`C03`, `src/tfb/static/js/uploads-core.js`): replace the plain check-then-`mv` linkless fallback with `mv -n` plus post-check `[ ! -e "$t" ]` so a competing creator winning `"$f"` is never overwritten (cleaning up `"$t"` and exiting non-zero).
   - Document `"code": "conflict"` + `"reason": "edit_baseline_required"` (`A16`) in [architecture/backend-and-api.md](architecture/backend-and-api.md), and add visible UI disclosure when Upload `Overwrite` is selected noting that secondary data (`xattrs`/resource forks) is replaced while POSIX `mode & 0o777` is retained.
   - `Prep-B` (isolated Governance commit): register Human-approved `WAIVER-v2.3.0-01` in [waivers.json](waivers.json) raising [architecture/budgets.json](architecture/budgets.json) ceilings to **`2 MiB` (`2,097,152 B`) disk / `512 KiB` (`524,288 B`) gzip wire / `160 KiB` (`163,840 B`) shell gzip**; add `integrity.py` (`_INT_*`) to `scripts/build.py:MODULE_ORDER` (with temporary bridge) and `src/tfb/AGENTS.md`; upgrade `.github/workflows/ci.yml` `macos-storage` job with a 4th disposable `exFAT` image (MBRSPUD + FSKit check) and Playwright/Chromium real-browser E2E.

---

### 1.2 Non-Negotiable Project Invariants

1. **100% stdlib runtime & single-file parity:** Both `file_browser.py` and `PYTHONPATH=src python3 -m tfb` stay zero-third-party-runtime-dependency; build tooling stays strictly pinned to `esbuild@0.28.2` (`devDependencies` only). Never edit `file_browser.py` directly; regenerate via `python3 -BP scripts/build.py` and verify with `python3 -BP scripts/build.py --check --stats`.
2. **Flat bundled namespace & AST invariants:** Keep unique module-private prefixes (`_INT_*`, `_FS_*`, `_ARCHIVE_*`, `_DIFF_*`, `_WATCH_*`, `_IN_*`, `_HTTP_*`, `_EXIF_*`). Keep `class FileBrowserHandler`, `_route_get`, and `_route_post` directly inside `src/tfb/http_handler.py`, preserving the read-only-safe `POST /_tfb/api/archive` exception before `_check_writable()`.
3. **2-RTT cold boot & zero idle watches:** No extra startup round trips before the file table renders. Auxiliary endpoints (`/checksum`, `/exif`, `/thumb`, `/diff`, `?snippet=1`) and directory-wide content hashing stay lazy on-demand; `DirectoryWatcher` holds `0` OS watches and consumes `0` CPU with no connected WebSocket client.
4. **Frontend & top-layer consistency:** Maintain `0` cross-file JS forward refs, mandatory `src/tfb/static/manifest.json`, zero native dialogs (`alert`/`confirm`/`prompt`), zero `<select>`, zero external CDN/non-loopback calls, `.in-modal` reparenting inside open `<dialog>` modals, Light/Dark parity, `360px` mobile zero horizontal overflow, `prefers-reduced-motion: reduce`, and `--read-only` compatibility.
5. **4-role governance, canonical naming & `0 skipped`:** Never mix Governance-Protected edits with runtime `src/tfb/**` edits in one commit. Never edit `tests/` on `dev`. Always push `origin/dev` before `test`. Use Merge-Commit-only (`--no-ff`) PRs and canonical `Prep-A/B -> Wave 1a/1b -> Prep-C -> Release-A/B/C` lifecycle naming per [architecture/dev-test-workflow.md](architecture/dev-test-workflow.md). Every verification gate exits `0` with **`0 skipped`**.

---

## 2. `/teamwork` Single-Wave Parallel Architecture (`Wave 1a`)

`Wave 1a` splits cleanly into **4 file-disjoint tracks** across 2 parallel stages so `/teamwork` agents never edit overlapping files.

```mermaid
flowchart LR
    PrepB["Prep-B (Governance)\nbudgets 2 MiB, integrity.py slot,\nmacOS exFAT + Playwright CI"] --> S1A["Stage 1 · Track A\nsrc/tfb/integrity.py (_INT_*)"]
    PrepB --> S1D["Stage 1 · Track D\nFrontend JS / CSS / HTML"]
    S1A --> S2B["Stage 2 · Track B\nhttp_transfer, archive,\nhttp_api_read, diff"]
    S1A --> S2C["Stage 2 · Track C\nfs.py, http_api_write,\nhttp_upload"]
    S1D --> S3["Stage 3 · Integration\nRebuild file_browser.py,\nLiving Docs & verify.py --full"]
    S2B --> S3
    S2C --> S3
```

### Disjoint File-Ownership Table (`Wave 1a`)

| Track | Stage | Exclusive Writable Paths | Forbidden | Target IDs |
| :--- | :---: | :--- | :--- | :--- |
| **Track A** — Backend Integrity Kernel | Stage 1 | `src/tfb/integrity.py` *(new, prefix `_INT_*`)* | All other files | Core primitives for `D02`–`D04`, `D06`–`D08`, `D10`, `4.1` |
| **Track D** — Frontend Intent & Editor FSM | Stage 1 *(parallel w/ A)* | `src/tfb/static/js/{core,state-selection,uploads-core,uploads-queue,picker,dnd,menus,preview-modal,preview-hex,diff-modal,events-boot}.js`, `src/tfb/static/css/*.css`, `src/tfb/static/index.html` | All Python files, `manifest.json` unless adding files | `D01`, `D09`, `D05`, `C03`, `4.2`, UI refusal dialogs |
| **Track B** — Read & Export Consumers | Stage 2 *(after A)* | `src/tfb/http_transfer.py`, `src/tfb/archive.py`, `src/tfb/http_api_read.py`, `src/tfb/diff.py` | `integrity.py`, Track C/D files | `D02`, `D04`, `D01` (`/checksum` guards), `A07`, `A08`, `R6` |
| **Track C** — Write, Copy, Move & Upload Consumers | Stage 2 *(parallel w/ B)* | `src/tfb/fs.py`, `src/tfb/http_api_write.py`, `src/tfb/http_upload.py` | `integrity.py`, Track B/D files | `D01`, `D03`, `D06`, `D07`, `D08`, `D10`, `C04`, `C08`, `4.1` |
| **Stage 3** — Integration & Bundle | Stage 3 *(after B, C, D)* | `file_browser.py` *(via `scripts/build.py`)*, `docs/architecture/{overview,backend-and-api,frontend-ui,security-model,build-and-budget}.md` | `tests/**`, Governance files | Full parity + `verify.py --full --mode dev-provenance` |

### Locked Public Contract of `src/tfb/integrity.py` (Track A -> Tracks B & C)

Track A must implement and lock the exact names, semantics, and exception hierarchy below before Stage 2 begins (all module-private helpers/constants prefixed `_INT_*`):

- **Exceptions (subclasses of `OSError`):**
  - `NoClobberUnsupportedError(message: str)` — destination lacks atomic no-clobber primitive (`errno.ENOTSUP`).
  - `SecondaryDataUnsupportedError(source: Path, failed_attrs: list[str], message: str = "", failed_paths: list[str] | None = None)` — file or directory xattr/rsrc copy or read-back failed (`errno.ENOTSUP`).
  - `HardLinkCrossVolumeUnsupportedError(source: Path, groups: list[list[str]], message: str = "")` — cross-volume Move contains intra-tree hard links targeting linkless storage (`errno.EXDEV`).
  - `CopyCoherenceError(source: Path, message: str = "")` — source drifted during read/copy (`errno.EAGAIN`).
  - `CrossDevicePartialMoveError(source: Path, destination: Path, cause: OSError | str, retained_sources: list[str] | None = None)` — destination published, source retained due to drift/error/post-pub check.
- **Volume Capabilities & Timestamp Policy:**
  - `VolumeCapabilities` (`@dataclass(frozen=True)`): `case_insensitive: bool`, `unicode_normalizing: bool`, `coarse_timestamps: bool`, `supports_hardlink: bool`, `supports_rename_noreplace: bool`, `uses_appledouble_xattrs: bool`.
  - `probe_volume_capabilities(directory: Path) -> dict[str, bool]` (cached per `st_dev`; Darwin probe checks whether setting a probe xattr creates `._<probe>`).
  - `is_coarse_timestamp_dev(directory: Path, *, allow_probe: bool = True) -> bool` (no premature `or` fast-path; conservative on `allow_probe=False` without caching unprobed `False`).
  - `should_double_pass_verify(st: os.stat_result, directory: Path, *, allow_probe: bool = False, recent_window_s: float = 5.0, eager_max_bytes: int = 64 * 1024 * 1024) -> bool` — returns `True` when volume is coarse (any size), `mtime`/`ctime` is within `recent_window_s`, or `st.st_size <= eager_max_bytes`.
- **Two-Pass Open-FD Coherence Verifiers:**
  - `verify_open_file_sha256(file_obj, chunk_size: int = 512 * 1024) -> tuple[str, os.stat_result, bool]` — unconditional 2-pass open-fd SHA-256 verifying `pass1 == pass2`, byte count, and `fstat` stability.
  - `verify_open_range_sha256(file_obj, start: int, length: int, expected_sha: str, expected_st: os.stat_result, chunk_size: int = 512 * 1024) -> bool` — seeks to `start`, re-reads exactly `length` bytes, verifies digest equals `expected_sha` and `fstat` stability (`O(length)` I/O).
- **Unified Staging & Orphan Isolation:**
  - `StagingScope(root: Path, parent_dir: Path, prefix: str = ".tfb-tmp-", is_dir: bool = False, kind: str = "operation", mode: int = 0o600)` — context manager holding open `parent_fd` (`O_RDONLY | O_DIRECTORY`), registering path + `(st_dev, st_ino)` immediately upon creation, incrementing generalized active-ancestor refcounts (`upload` vs `operation`), exposing `verify_parent_unchanged() -> bool`, `commit_published()`, and running `rmtree_staging_by_dir_fd()` / `unlink_staging_by_dir_fd()` on abort. Moves any unconfirmed cleanup inode into `_INT_ORPHAN_STAGING_INODES` instead of unregistering.
  - `rmtree_staging_by_dir_fd(parent_fd: int, name: str, expected_ino: tuple[int, int] | None) -> bool` — verifies `(st_dev, st_ino)` and `S_ISDIR` via `parent_fd`, applies best-effort `os.fchmod(fd, mode | 0o700)` on owned staged subdirs to survive `0555`, and removes recursively strictly via `dir_fd` (never sweeping by prefix).
  - `is_active_staging_path(path: Path) -> bool` — checks active paths, active inodes, **and** `_INT_ORPHAN_STAGING_INODES`.
  - `has_active_staging_in_dir(st: os.stat_result) -> str | None` — returns `"upload"`, `"operation"`, or `None` for ancestor protection checks.
- **Uniform Secondary Data & AppleDouble Reconciliation:**
  - `read_node_secondary_data(path: Path, *, is_dir: bool = False) -> dict[str, bytes]` — reads safe user xattrs for files and directories; reads `..namedfork/rsrc` strictly for non-symlink regular files on Darwin.
  - `write_and_verify_node_secondary_data(dst: Path, secondary: dict[str, bytes], source_path: Path | None = None, *, is_dir: bool = False) -> None` — writes and independently reads back every key, raising `SecondaryDataUnsupportedError` with exact `failed_attrs` and `failed_paths`.
  - `is_darwin_appledouble_sidecar(path: Path, parent_dir: Path, sibling_names: set[str], caps: dict[str, bool]) -> bool` — returns `True` strictly when `uses_appledouble_xattrs` is `True`, `<base>` (file or subdir) exists in `sibling_names`, and file begins with `b"\x00\x05\x16\x07\x00\x02\x00\x00"`.
- **Hard-Link Tracking & Post-Publication Verification:**
  - `BatchInodeTracker` — initialized from Pass-1 `(st_dev, st_ino)` snapshots; `expected_after_self_unlink(st_before, st_after)` validates self-inflicted `(st_nlink, st_ctime_ns)` decrements inside held dir locks while rejecting any `(st_dev, st_ino, st_size, st_mtime_ns)` or content drift.
  - `plan_tree_hard_links(src_root: Path, *, exclude_fn=None) -> dict[tuple[int, int], list[Path]]` — returns intra-tree regular-file groups with `>= 2` paths.
  - `verify_published_dest_intact(dest_path: Path, expected_st: os.stat_result, expected_sha: str | None, expected_sec: dict[str, bytes], *, is_dir: bool = False, chunk_size: int = 512 * 1024) -> bool` — verifies published target inode, size, `mtime_ns`, secondary data, and (for files) SHA-256 before source retirement.

---

## 3. Complete Action Register, Section-4 Decisions & Verification Traceability

### 3.1 Action Register (`D01`–`D10`: `4 P0`, `4 P1`, `2 P2`)

| ID | Priority | Track | Reopened Prior IDs | Primary Surfaces | Fail-Closed Refusal / Contract | Exit Criterion |
| :---: | :---: | :---: | :---: | :--- | :--- | :--- |
| `D01` | `P0` | `C`, `B`, `D` | `C01`, `C05` | `uploads-core.js`, `picker.js`, `dnd.js`, `http_api_read.py`, `http_api_write.py` | Delete `_resolveCoarseFileRev()`; `409 coarse_timestamp_unverifiable` + explicit Inspect & Confirm dialog; `/checksum` accepts `expected_rev`/`expected_kind` | Substituted files on both sides of `2 MiB`, while pending, after prompt opens, and in batches always leave B intact. |
| `D09` | `P0` | `D` | `C01`, `C05` | `state-selection.js`, `events-boot.js`, `uploads-core.js`, `uploads-queue.js`, `picker.js`, `menus.js` | Immutable `PinnedSelection` `Map`; auto-deselect & notify on refresh/sync/409/upload-overwrite; named bulk prompts | Auto/manual refresh, recursive search, post-`409` retry, and upload Overwrite never retarget a checked row to B or a replacement dir. |
| `D02` | `P0` | `A`, `B` | `A07`, `A08` | `integrity.py`, `http_transfer.py`, `archive.py`, `preview-hex.js` | `should_double_pass_verify()` + `verify_open_file/range_sha256()`; disable blind `sendfile()`; abort short of `Content-Length` / CD / EOF / `0\r\n\r\n` | Download, unconditional/conditional `Range`, ZIP, TAR, and TAR.GZ never complete with mixed `AB` on fresh or aged files across APFS/HFSX/FAT32/exFAT. |
| `D03` | `P0` | `A`, `C`, `D` | `C08` (dirs) | `integrity.py`, `fs.py`, `http_api_write.py`, `picker.js` | Post-order dir xattr copy + read-back verify before `utime`/`chmod`/`rmdir`; `409 secondary_data_unsupported` with `failed_paths` & `failed_attrs` | Idle root, nested, and empty dirs retain tags across APFS -> APFS/HFSX/FAT32 or refuse cleanly with source intact on both Move and Copy. |
| `D04` | `P1` | `A`, `B` | `R6` | `integrity.py`, `http_api_read.py`, `diff.py` | Unconditional 2-pass open-fd SHA-256 on all volumes/sizes; `409 file_changed` on drift | Timed `AA -> BA -> BB` writes at `3`/`7`/`12`/`18 ms` never return HTTP `200` with an `AB` digest across APFS/HFSX/FAT32/exFAT. |
| `D05` | `P1` | `D` | `A10` | `core.js`, `preview-modal.js` | Explicit `editorPhase` FSM + `editorDraftEpoch`; visible `readOnly` lock during `"reloading"` | Delayed `250 ms` / `800 ms` / `950 ms` reload responses never erase post-decision keystrokes; failed reload keeps draft editable. |
| `D06` | `P1` | `A`, `C`, `B` | `C04`, `R3` | `integrity.py`, `fs.py`, `http_api_write.py`, `http_upload.py`, `archive.py` | Unified `StagingScope` (`parent_fd`, `active_operation_in_parent`, `rmtree_staging_by_dir_fd` w/ `0555` `fchmod`, `_INT_ORPHAN_STAGING_INODES`) | External or TFB-API parent rename during 3×32 MiB Copy cleans owned staging via `dir_fd` or permanently isolates orphan from list/Copy/ZIP. |
| `D07` | `P1` | `A`, `C` | `A05`, `A18` | `integrity.py`, `fs.py` | `uses_appledouble_xattrs` probe; non-`._*` first; 3-part magic/sibling/volume companion classifier (files & dirs); `O_EXCL` + SHA-256 for literal `._*` | Both locally created and TFB-uploaded flat/nested folders copy cleanly on FAT32/exFAT without `errno 17` or loss of literal `._*` user files. |
| `D08` | `P2` | `A`, `C` | — | `integrity.py`, `fs.py`, `http_api_write.py` | `plan_tree_hard_links()`; preserve via `os.link()` when `supports_hardlink`, else `409 hard_link_cross_volume_unsupported` before retiring any source | APFS -> APFS/HFSX Move preserves shared inode (`200 OK`); APFS -> FAT32/exFAT refuses cleanly with all source names intact. |
| `D10` | `P2` | `A`, `C`, `D` | — | `integrity.py`, `http_api_write.py`, `picker.js`, `uploads-core.js` | `BatchInodeTracker` tracking self-inflicted `(st_nlink, st_ctime_ns)` updates inside dir lock while keeping size/`mtime`/SHA-256 guards | Individually selected hard links A, B + C complete Move/Delete in either order (`200 OK`) while external intervening edits still trigger `409`. |

### 3.2 Audit Section-4 Decisions & Explicit Boundaries

| Audit Ref | Topic | `v2.3.0` Resolution / Contract |
| :---: | :--- | :--- |
| `4.1` | Cross-volume Move commit & destination drift | Verify **both** unchanged source and intact published destination (`verify_published_dest_intact()`) before unlinking each source leaf or calling `os.rmdir()`; retain source and emit `409 partial_source_retained` with reconciliation instructions on drift. |
| `4.2` | Explicit Upload `Overwrite` semantics | Remains intentionally destructive (replaces main stream + drops prior xattrs/resource fork while retaining `mode & 0o777` and prompting on `nlink > 1`). Add explicit UI disclosure in the conflict-policy control/tooltip. |
| `4.3` | Residual POSIX kernel window on `os.replace()` | Retain explicit disclosure in [architecture/security-model.md](architecture/security-model.md): POSIX `os.replace()` cannot prevent an uncooperating external writer from modifying the open inode between final verification and kernel completion. |
| `4.4` | Generated `curl` linkless fallback (`C03`) | Upgrade fallback to `mv -n` + post-check `[ ! -e "$t" ]` with cleanup of `"$t"` on loss, refusing overwrite under a competing creator on linkless volumes. |
| `4.5` | Unverified environments & whole-tree snapshot scope | Never infer filesystem behavior from volume names; record Linux/Windows/NTFS ADS/SMB/NFS/physical unplug/power loss/disk-full boundaries explicitly. Archives guarantee **per-member** coherence, not whole-tree point-in-time snapshots. |

### 3.3 Mandatory Concrete Reproduction Harnesses (Anti-Mock-Only QA Bar)

Independent QA on `test` (`Wave 1b`) must execute unmodified-bundle real-world harnesses alongside deterministic unit/barrier tests (`mock.patch` alone never satisfies Layer 5):

1. **Identity & Selection (`D01`, `D09` — Chrome + Playwright + real mounts):**
   - `D01`: Test `17 B`, `2,097,152 B`, and `2,097,153 B` on APFS, HFSX, FAT32, and exFAT; swap A -> B (both 10-byte and equal-length different bytes) before Delete/Copy/Move/Rename, while `/checksum` is in flight, after confirmation opens, and in multi-item batches; verify zero silent `/checksum` token minting and B intact on every refusal.
   - `D09`: Verify automatic WS sync, manual Refresh, recursive search refresh, post-`409` retry without reselecting, same-tab Upload `Overwrite` (vs `Rename`/`Skip`), and file-replaced-by-directory-with-child on APFS/HFSX/FAT32/exFAT across Delete, Copy, and Move.
2. **Coherent Streams & Checksum (`D02`, `D04` — real `curl` + loopback + 4 mounts):**
   - `D02`: `12 MiB` and `24 MiB` random-middle + dual `64 KiB` marker-block files (`AA -> BA -> BB`) on fresh and `2.5 s`-aged fixtures across APFS, HFSX, FAT32, and exFAT for full download, unconditional and conditional `Range` (`206`), ZIP, TAR, and TAR.GZ; compare full byte payload against all four references and inspect both HTTP status and `curl` exit code (`18` vs `0`). Include atomic pathname replacement (`AA`), stable ZIP (`AA`), and `4 GiB + 20 B` sparse Hex pagination controls.
   - `D04`: Repeat ordered-marker writes at `48 MiB` with `3` / `7` / `12` / `18 ms` delays and no-writer control across all four volumes; reject any HTTP `200` with `AB` digest.
3. **Directory Metadata & AppleDouble (`D03`, `D07` — static real mounts + Chrome picker):**
   - `D03`: Root, nested, empty folder, and regular file on APFS with `org.example.tfb.test` + binary plist `com.apple.metadata:_kMDItemUserTags`; verify Move & Copy on same APFS, separate APFS, HFSX, FAT32, and exFAT (direct HTTP + Chrome picker).
   - `D07`: Locally created and TFB-uploaded flat and nested folders containing `c.txt` + genuine `._c.txt` companion, tagged subdirectory + genuine `._<subdir>` companion, and literal user-created `._notes` (non-AppleDouble magic) on FAT32 and exFAT; keep competing-creator `A05` test separate from `D07`.
4. **Staging Parent Movement & Read-Only Subdirs (`D06` — direct HTTP on APFS):**
   - Copy folder with three `32 MiB` files (plus a nested `0555` read-only subdir cleanup case); once `>= 1 MiB` appears in staging, test (a) external parent rename, (b) external rename + recreate old parent, (c) second TFB client API Rename (must receive `409 active_operation_in_parent`), and (d) stationary control (`200`). Verify zero staging residue (or permanent orphan exclusion) in listing, recursive Copy, and later ZIP.
5. **Hard Links & Destination Drift (`D08`, `D10`, Section `4.1`):**
   - `D08`: Folders containing `2` and `3` hard-linked siblings (flat & nested) moved APFS -> same APFS, separate APFS, HFSX, FAT32, and exFAT; assert link-topology preservation where supported and preflight `409 hard_link_cross_volume_unsupported` with full source retention where unsupported.
   - `D10`: Same-volume APFS Chrome + API batch Move/Delete/Copy of separately selected links A, B + independent C (both orders, with an external sibling D outside selection, plus an intervening external edit test that must still `409`).
   - Section `4.1`: External truncation (`64 MiB -> 1 MiB`) of published destination before source unlink during APFS -> HFSX Move; assert source retained with `409 partial_source_retained`.
6. **Editor FSM & `curl` (`D05`, `C03` — delayed forwarding proxy + real `curl`):**
   - `D05`: Real conflict followed by **Reload latest** through a forwarding proxy delaying successful reply by `250 ms`, `800 ms`, and `950 ms`; attempt typing (`draft NEW`), `Ctrl+S`/`Cmd+S`, failed reload (`404`), timeout, second reload, and second session.
   - `C03`: Test generated `copyCurlCommand()` with real `curl` on linkless storage against a competing `O_CREAT | O_EXCL` creator and across all 5 local states.

### 3.4 Six Mandatory Combined Interaction Test Groups

| Combined Group | Failure a Narrow Fix Could Miss | Passing Condition |
| :--- | :--- | :--- |
| `D01 + D09 + D04` | Fixing refresh rebinding leaves coarse checksum or two-step confirmation minting a token for B | Substituted/rewritten targets never get mutated silently across `<= 2 MiB` or `> 2 MiB`; every verified digest reflects one coherent version. |
| `D02 + D04 + D06` | Coherent streaming misses an orphaned Copy staging directory entering a subsequent ZIP | Streaming exports return exact coherent member bytes or abort unmistakably, and interrupted Copy staging never enters listings or archives. |
| `D03 + D07 + D08` | Adding directory xattrs breaks FAT32 AppleDouble copies or drops tags when relinking siblings | Files, dirs (incl. empty dirs), literal `._*` names, and intra-tree hard links are preserved together or refused before deleting any source. |
| `D08 + D10 + D09` | `BatchInodeTracker` masks a genuine external replacement/edit on sibling B | Self-inflicted `nlink`/`ctime` changes proceed cleanly while external replacements/edits trigger `409` and invalidate stale selections. |
| `D05 + A06 + A10` | Locking textarea during Reload breaks queued Save snapshots or leaves editor stuck on `404` | Queued snapshots commit exact text, failed reloads restore `"editing"` with draft intact, and delayed successful reloads never lose typing. |
| `01–47 + A01–A18 + C01–C08` | Extracting `integrity.py` regresses earlier protections or `> 4 GiB` Hex / `U+2028` diff | All retained historical controls and prior audit positive controls remain green with zero regressions and `0 skipped`. |

### 3.5 Untested-Environments & Release Disposition Contract

Every `Release-B` receipt must return:
1. Candidate commit SHA, rebuilt `file_browser.py` SHA-256, and `python3 -BP scripts/verify.py --full` JSON receipt (Linux + macOS CI, `0 skipped`).
2. Per-ID evidence table covering `D01`–`D10`, reopened prior IDs (`C01`, `C05`, `C08`, `A07`), and Section-4 decisions (`4.1`–`4.5`), recording exact input bytes, attribute values, inode/dir IDs, source/destination manifests, HTTP completion state / `curl` exit code, browser decisions, and disposition.
3. Actual probed capability output per mounted volume (`case_insensitive`, `unicode_normalizing`, `coarse_timestamps`, `supports_hardlink`, `supports_rename_noreplace`, `uses_appledouble_xattrs`) — never count a missing volume as passing.
4. Explicit **Untested Environments & Remaining Boundaries** section (Windows, NTFS Alternate Data Streams, SMB/NFS shares, physical media removal, sudden power loss, storage exhaustion / `ENOSPC` hardware tests, and `R1`–`R6` residual boundaries).

---

## 4. Streamlined Canonical Execution Runbook (`Prep` -> `Wave` -> `Release`)

This single-wave plan eliminates multi-wave churn: **1 parallel Dev wave (`Wave 1a`) + 1 unified Independent QA wave (`Wave 1b`)**.

| Step | Owner & Branch | Scope | Mandatory Exit Gate |
| :--- | :--- | :--- | :--- |
| **`Prep-A`** *(done, `fe2b5cc`)* | Dev (`dev`) | Archive [audits/audit-v2.2.5.md](audits/audit-v2.2.5.md) verbatim; archive `docs/upgrade-v2.2.5.md` verbatim to [archive/upgrade-v2.2.5.md](archive/upgrade-v2.2.5.md); publish `docs/upgrade-v2.3.0.md`; update living-doc links (`docs/README.md`, `docs/design.md`, `docs/architecture/overview.md`, `README.md`). Zero code, `tests/`, or Governance edits. | `check_guardrails.py`, `check_test_integrity.py --mode static`, zero CJK/broken links, Human commit approval. |
| **`Prep-B`** *(done, `ffbc675`)* | Governance Mode (`dev`, isolated commit) | Register Human-approved `WAIVER-v2.3.0-01` in [waivers.json](waivers.json) raising [architecture/budgets.json](architecture/budgets.json) to `2 MiB / 512 KiB / 160 KiB` (`2,097,152 / 524,288 / 163,840 B`); add `"integrity.py"` after `"config.py"` in `scripts/build.py:MODULE_ORDER` with temporary `_OPTIONAL_UNTIL_INTEGRITY_SPLIT` bridge; register `integrity.py` (`_INT_*`) in `src/tfb/AGENTS.md`; upgrade `.github/workflows/ci.yml` `macos-storage` with disposable `exFAT` (MBRSPUD + FSKit check) and Playwright/Chromium E2E. | `check_guardrails.py`, `governance-audit`, `build.py --check --stats`, Human commit approval. |
| **`Wave 1a`** | Dev `/teamwork` (`dev`) | Execute all 4 disjoint tracks: Stage 1 (**Track A** `src/tfb/integrity.py` + **Track D** frontend JS/CSS/HTML) -> Stage 2 (**Track B** read/export consumers + **Track C** write/copy/move/upload consumers) -> Stage 3 (rebuild `file_browser.py`, sync living docs). | `build.py --check --stats`, `node --check`, `verify.py --full --mode dev-provenance`, push `origin/dev`. |
| **`Wave 1b`** | Independent Test (`test` -> `--no-ff` PR `dev`) | Unified Two-Pass adversarial QA & unmodified-bundle harnesses for all `D01`–`D10`, Section `4.1`–`4.5`, all 6 combined interaction groups, and retained `01`–`47` / `A01`–`A18` / `C01`–`C08` controls across Linux + macOS (`APFS`, `HFSX`, `FAT32`, `exFAT`, Chrome Playwright). | `verify.py --full --mode test-diff --base origin/dev` (`0 skipped`), Linux + macOS Playwright CI green, `--no-ff` PR to `dev`. |
| **`Release-A`** | Dev (`dev`) *(preceded by isolated Governance `Prep-C` removing `_OPTIONAL_UNTIL_INTEGRITY_SPLIT` from `scripts/build.py`)* | Sync `VERSION` (`2.3.0`), `src/tfb/config.py`, `src/tfb/http_handler.py` docstring, rebuilt `file_browser.py`, 4 regenerated `1280×800` screenshots, `CHANGELOG.md`, `README.md`, `docs/design.md`, and living specs (zero `tests/` or Governance edits mixed in). | `build.py --check --stats`, `verify.py --full --mode dev-provenance`, Human commit approval. |
| **`Release-B`** | Independent Test (`test`, local pre-push) | Final diff audit, complete per-ID evidence return table (`D01`–`D10`, prior IDs, Section-4 decisions, probed FS caps, untested boundaries), and `verify.py --full --mode static` against exact shipped bundle. | `0 skipped`, SHA-Bound Release Verification Receipt. |
| **`Release-C`** | Human Maintainer (`main`) | Verify Rulesets/merge settings, push `origin/dev` before `test`, merge `--no-ff` PR `dev -> main`, create & push annotated tag `v2.3.0`, fast-forward `dev` then `test` to `origin/main`. | Explicit Human confirmation at every git/PR/tag action; Linux + macOS CI green. |

---

## 5. Release Sign-Off Acceptance Checklist

- [x] **`Prep-A`:** `audits/audit-v2.2.5.md` archived verbatim; `docs/upgrade-v2.2.5.md` archived verbatim to `archive/upgrade-v2.2.5.md`; `docs/upgrade-v2.3.0.md` published; living-doc links updated; zero CJK characters and zero broken links.
- [x] **`Prep-B`:** `WAIVER-v2.3.0-01` recorded in [waivers.json](waivers.json) and [architecture/budgets.json](architecture/budgets.json) (`2 MiB / 512 KiB / 160 KiB`); `integrity.py` registered in `scripts/build.py` (with temporary bridge) and `src/tfb/AGENTS.md`; macOS CI upgraded with verified `exFAT` image and Playwright E2E.
- [ ] **P0 destructive/export gates closed:** `D01` & `D09` (immutable selection + zero silent `/checksum` token minting), `D02` (size-unbounded coherent downloads, ranges, ZIP/TAR/TAR.GZ), and `D03` (uniform dir/file secondary-data preservation & fail-closed refusal).
- [ ] **P1/P2 & Section-4 items closed:** `D04` (unconditional 2-pass checksum), `D05` (editor FSM + locked reload), `D06` (`StagingScope` + `0555` `fchmod` + orphan isolation), `D07` (AppleDouble reconciliation for files & dirs, separated from `A05`), `D08` (cross-volume hard-link policy), `D10` (`BatchInodeTracker`), and Section `4.1`–`4.5` contracts/disclosures.
- [ ] **All 6 combined groups & positive controls passing:** Section 3.4 matrix green across APFS, HFSX, FAT32, and exFAT (missing volumes never counted as passing); historical `01`–`47` and `A01`–`A18`/`C01`–`C08` controls retained.
- [ ] **Governance bridge removed (`Prep-C`):** Temporary `_OPTIONAL_UNTIL_INTEGRITY_SPLIT` bridge removed from `scripts/build.py` in an isolated Governance commit before `Release-A`.
- [ ] **Return package complete:** Candidate commit SHA, bundle SHA-256, `verify.py --full` receipt (`0 skipped`), modular/bundled parity confirmation, per-ID evidence table, actual probed FS capabilities, explicit recovery steps for partial `EXDEV` moves, and untested-environments block.
- [ ] **`Release-A` / `Release-B` / `Release-C` complete:** Version synced to `2.3.0`, screenshots regenerated, `--no-ff` PR merged to `main`, annotated tag `v2.3.0` pushed, and permanent `dev` and `test` fast-forwarded to `origin/main`.
