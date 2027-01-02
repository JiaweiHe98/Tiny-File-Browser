# Security Model & Trust Boundary

> **Baseline:** `v2.3.0`  
> **Scope:** Plain-HTTP over VPN trust boundary, network binding, two-tier symlink confinement, CSRF, token auth, read-only enforcement, sandboxing, atomic writes, and zero-outbound-network guarantees.

---

## 1. Trust Boundary

```mermaid
flowchart LR
    Browser["Browser (Client)"] <-->|"Plain HTTP/1.1 + WS inside tunnel"| VPN["WireGuard VPN / SSH Tunnel"]
    VPN <-->|"--bind wg0 / IPv4 / IPv6"| Server["Tiny File Browser"]
    Server <-->|"Confined to --root"| FS["Remote Filesystem"]
```

Tiny File Browser intentionally serves **plain HTTP**; transport encryption is delegated to WireGuard, Tailscale, or SSH port forwarding. Do not bind `0.0.0.0` on untrusted public networks.

---

## 2. Security Controls

1. **Interface-scoped binding (`--bind`):** Accepts IPv4, IPv6, `localhost`, or OS interface names (for example, `wg0`, `tailscale0`, `lo`), keeping the socket bound to the intended VPN NIC instead of wildcard interfaces.
2. **Two-tier path confinement (`src/tfb/fs.py`):**
   - `resolve_browse_path()` resolves symlinks and enforces `resolved.relative_to(root)` for read/traversal endpoints unless `--follow-symlinks` is explicitly enabled.
   - `resolve_entry_path()` resolves **only the parent directory** inside `root` while keeping the leaf un-dereferenced, so rename/delete/unlink operate on symlinks themselves (`unlink()` / `rename()`), never on their target directories.
   - `inspect_entry()` uses `lstat()` so broken symlinks remain visible and deletable, and outside-root symlinks never leak external file sizes or metadata.
3. **CSRF protection (`_check_csrf()`):** Mutating `POST` endpoints validate `Sec-Fetch-Site` (`same-origin` / `none`) and `Origin` (must match `Host`), blocking cross-site browser attacks over plain HTTP while keeping CLI `curl` usable.
4. **Optional access token (`--token`):** Constant-time `hmac.compare_digest` check supporting `?token=...` (sets `HttpOnly; SameSite=Lax; Path=/` cookie `tfb_token` and `302`-redirects to strip the query parameter), `Authorization: Bearer`, and `X-TFB-Token`. Auth checks always execute **before** shell `ETag`/`304` revalidation and before `/_tfb/api/exif`, `/_tfb/api/thumb`, `/_tfb/api/diff`, `/_tfb/api/entry-info`, `/_tfb/api/directory-summary`, and `/_tfb/api/text?snippet=1`.
   - `/_tfb/api/entry-info` uses `resolve_entry_path()`, excludes active staging paths, gates `size`/`mime`/`preview`/`image_dimensions` on regular files (`S_ISREG`) so symlinks to FIFOs/special files never open or deadlock, and returns `symlink_target` **only** when the resolved target remains strictly inside root (`null` for broken or escaped symlinks, never leaking outside host paths).
   - `/_tfb/api/directory-summary` uses `resolve_browse_path()`, skips active staging paths, guards cycles with `visited_dirs` `(st_dev, st_ino)` tracking, and enforces cooperative bounds (`max_seconds=5.0`, `max_entries=50000`).
5. **Read-only mode (`--read-only`):** Hard-blocks all mutating endpoints with `403` and hides write controls in the UI. The single intentional `POST` exception is `POST /_tfb/api/archive` (`src/tfb/http_handler.py:162-165`), which enforces `_check_auth()` and `_check_csrf()` and streams a read-only archive without touching disk.
6. **Sandboxed inline previews (`/_tfb/raw/*`, `/_tfb/api/thumb`):** Emits `X-Content-Type-Options: nosniff` and strict `Content-Security-Policy` (`sandbox` for `.html`/`.htm`/`.svg`/`.xml`; `default-src 'none'` for thumbnails) so uploaded files cannot execute scripts in the app origin.
7. **Backend-authoritative integrity controls (`src/tfb/integrity.py`, `fs.py`, `http_*.py`, `archive.py`, `diff.py`):**
   - **Fail-closed preconditions (`D01`, `D09`, `A16`):** The backend is the sole integrity authority; the frontend only captures frozen intent (`state.selectedMeta`, `dir_id`, `editorDraftEpoch`) and runs continuity-checked `/_tfb/api/checksum?expected_rev=...&expected_kind=...`. Missing/blank `expected_kind`, `expected_rev`, Copy `expected`, `expected_dest_id`, or `X-TFB-Dest-Id` fail closed with `428 precondition_required` (`409 dest_changed` on directory mismatch; `409 etag_not_revision` on quoted ETags). `_http_verify_entry_precondition()` checks 6-colon metadata mismatch (`409 conflict`) **before** `409 coarse_timestamp_unverifiable`. `/_tfb/api/save` requires a 7-colon content `rev` (`409` with `"code": "conflict"` and `"reason": "edit_baseline_required"` otherwise), refuses leaf symlinks, checks `O_NOFOLLOW` + ancestor `(st_dev, st_ino)`, holds `get_dir_lock()` plus best-effort `fcntl.flock(LOCK_EX)`, and re-verifies full `stat`, SHA-256, and secondary data immediately before `os.replace()`. Move and Copy run order-independent 2-pass validation (`plan_move_operations()`, `plan_copy_operations()`) with independent case-folding and Unicode-normalization probes; uploads enforce `/` as the sole separator and reject literal `\` and leading/trailing segment whitespace (`400`).
   - **Unified `StagingScope` & orphan isolation (`D06`, `C04`):** All staging writers (Upload, Save, single/tree Copy, `EXDEV` Move, case-only Rename) use `StagingScope` holding `parent_fd`, generalized active-ancestor locks (`409 active_upload_in_parent` / `409 active_operation_in_parent`), pre-publish `verify_parent_unchanged()` (`409 dest_changed`), `rmtree_staging_by_dir_fd()` (`os.fchmod(..., mode | 0o700)` for `0555` subdirs; never prefix sweeps), and permanent `_INT_ORPHAN_STAGING_INODES` quarantine.
   - **No-clobber publication (`A05`):** Chains `renameat2(RENAME_NOREPLACE)` -> `renameatx_np(RENAME_EXCL)` -> `os.link` + `os.unlink`, failing closed with `409 no_clobber_unsupported` (zero `os.replace()`/`os.rename()` fallback).
   - **Size-unbounded 2-pass read & export coherence (`D02`, `D04`):** Unconditional 2-pass `verify_open_file_sha256()` on `/_tfb/api/checksum` (`409 file_changed`), 2-pass verification on `/_tfb/api/text` and `/_tfb/api/diff`, and `should_double_pass_verify()` (all coarse sizes, `< 5 s` recent, `<= 64 MiB`) on downloads, `Range` (`O(send_len)` slice verification via `verify_open_range_sha256()`), and ZIP/TAR/TAR.GZ archives — disabling blind `os.sendfile()` when 2-pass is enabled and aborting short of `Content-Length` / ZIP Central Directory / TAR EOF / gzip trailer / chunk `0\r\n\r\n` on drift (while preserving `AA` on open fd across benign atomic pathname replacement). Archives refuse POSIX special files without opening them (`403 unsupported_archive_member`).
   - **Uniform directory & file secondary data + AppleDouble reconciliation (`D03`, `D07`, `C08`):** Root, nested, and empty directories plus regular files preserve safe user xattrs (plus Darwin regular-file resource forks), read-back verified in post-order before `os.utime()`/`os.chmod()`/`os.rmdir()`; any failure fails closed with `409 secondary_data_unsupported` (`failed_paths`, `failed_attrs`) on Save, Copy, and `EXDEV` Move. 3-condition `is_darwin_appledouble_sidecar()` (`uses_appledouble_xattrs`, sibling `<base>`, AppleDouble magic) reconciles genuine companions while copying literal user `._*` files via `O_EXCL` + SHA-256.
   - **Hard-link safety & `EXDEV` Move commit boundary (`D08`, `D10`, Audit Section 4.1):** Same-volume batch Move/Delete tracks self-inflicted `(st_nlink, st_ctime_ns)` via `BatchInodeTracker` + `tainted_inodes`. Cross-volume `EXDEV` Move runs `plan_tree_hard_links()` preflight, preserves intra-tree links via `os.link()` if `supports_hardlink == True`, else refuses `409 hard_link_cross_volume_unsupported` before retiring any source. Before unlinking each source leaf or calling `os.rmdir()`, `verify_published_dest_intact()` verifies both unchanged source and intact published destination; any drift retains source and returns `409 partial_source_retained` (`retained_sources`; zero `shutil.rmtree(src)`).
   - **Explicit `Overwrite` & `curl` fallback contracts (Audit Sections 4.2 & 4.4):** Upload `conflict=overwrite` intentionally replaces data and drops prior xattrs/resource forks while keeping `mode & 0o777` and prompting on `nlink > 1` (disclosed in UI). Generated `copyCurlCommand()` uses `ln`+`rm` or `mv -n "$t" "$f" 2>/dev/null && [ ! -e "$t" ]` with temp cleanup.
   - **Explicit Residual & Unverified Scope Boundaries (Audit Sections 4.3 & 4.5):**
     - *Residual POSIX kernel window (Section 4.3 / `A02`):* POSIX `os.replace()` (and final verify -> unlink) cannot atomically prevent an uncooperative external process from mutating an open inode between final verification and kernel completion.
     - *Capability probing & archive scope (Section 4.5):* Never infer filesystem behavior from volume names alone — always probe independent capabilities (`VolumeCapabilities`). Archives guarantee **per-member** coherence, not whole-tree point-in-time snapshots.
     - *Unverified environments (Section 4.5):* Windows, NTFS Alternate Data Streams (ADS), SMB/NFS shares, physical removable-media unplug, sudden power loss, and storage-exhaustion (`ENOSPC`) hardware faults are outside the verified test matrix.
8. **Zero-runtime-dependency auditable backend:** Runtime Python stays 100% standard library and readable in `file_browser.py` (only docstrings and full-line comments are stripped at build time; identifiers are never mangled).
9. **Zero external CDN / zero outbound browser calls:** Frontend assets contain zero external script, font, stylesheet, or API URLs and never initiate non-loopback network requests. Static scanners allowlist only W3C XML/SVG namespace URIs (`http://www.w3.org/2000/svg`, `http://www.w3.org/1999/xlink`, `http://www.w3.org/1999/xhtml`), which are XML identifiers rather than network calls.

---

## 3. Related Living Documents

- [Backend Modules & HTTP/WS API](backend-and-api.md) — per-endpoint guard matrix
- [Dev/Test Workflow & Governance](dev-test-workflow.md) — 4-role write boundaries and tamper-resistant CI/Ruleset enforcement
