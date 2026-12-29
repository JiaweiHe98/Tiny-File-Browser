# Security Model & Trust Boundary

> **Baseline:** `v2.2.5`  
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
4. **Optional access token (`--token`):** Constant-time `hmac.compare_digest` check supporting `?token=...` (sets `HttpOnly; SameSite=Lax; Path=/` cookie `tfb_token` and `302`-redirects to strip the query parameter), `Authorization: Bearer`, and `X-TFB-Token`. Auth checks always execute **before** shell `ETag`/`304` revalidation and before `/_tfb/api/exif`, `/_tfb/api/thumb`, `/_tfb/api/diff`, and `/_tfb/api/text?snippet=1`.
5. **Read-only mode (`--read-only`):** Hard-blocks all mutating endpoints with `403` and hides write controls in the UI. The single intentional `POST` exception is `POST /_tfb/api/archive` (`src/tfb/http_handler.py:161-166`), which enforces `_check_auth()` and `_check_csrf()` and streams a read-only archive without touching disk.
6. **Sandboxed inline previews (`/_tfb/raw/*`, `/_tfb/api/thumb`):** Emits `X-Content-Type-Options: nosniff` and strict `Content-Security-Policy` (`sandbox` for `.html`/`.htm`/`.svg`/`.xml`; `default-src 'none'` for thumbnails) so uploaded files cannot execute scripts in the app origin.
7. **Precondition-locked atomic writes, destination binding, inode staging & strict upload paths:** Mutating endpoints (`/save`, `/rename`, `/move`, `/copy`, `/delete`, `/upload`, legacy `?action=upload|rename|delete`) strictly enforce identity/revision preconditions (`428 precondition_required` when missing/blank `expected_kind`, `expected_rev`, Copy `expected`, `expected_dest_id`, or `X-TFB-Dest-Id`; `409` on mismatch; `409 etag_not_revision` on quoted download ETags; strict 7-colon content `rev` on `/save` for all volumes/sizes; content-bound checks on coarse-timestamp volumes `<= 2 MiB` with `409 coarse_timestamp_unverifiable` above cutoff without content `rev`). Move, Copy, and Upload strictly bind target folders via `dir_id` (`expected_dest_id` / `X-TFB-Dest-Id`, `428` when missing, `409 dest_changed` on mismatch). Inline editing refuses leaf symlinks, checks `O_NOFOLLOW` + ancestor `(st_dev, st_ino)`, holds `get_dir_lock()` plus best-effort POSIX `fcntl.flock(LOCK_EX)`, re-verifies full `stat`, content SHA-256, and preserved secondary streams (`com.apple.ResourceFork` / safe user xattrs) immediately before `os.replace()`, and commits via inode-keyed `.tfb-tmp-*` sibling files cleaned up via `dir_fd` (`409 secondary_data_unsupported` if secondary bytes cannot be preserved/verified). Active upload ancestors block TFB Rename/Move/Delete (`409 active_upload_in_parent`). Atomic no-clobber publication chains `renameat2(RENAME_NOREPLACE)` -> `renameatx_np(RENAME_EXCL)` -> `os.link` + `os.unlink`, failing closed with `409 no_clobber_unsupported` instead of `os.replace()` or `os.rename()` (zero fallback left in `fs.py`). Copies verify `fstat`, byte count, coarse-volume SHA-256, and secondary streams (`409 file_changed` on drift); cross-device `EXDEV` moves never invoke `shutil.rmtree(src)` and unlink verified leaves + `os.rmdir()` only (`409 partial_source_retained` with `retained_sources` on drift). Archives refuse POSIX special files without opening them (`403 unsupported_archive_member`), preserve empty dirs after filtering, and enforce **per-member** (not whole-tree snapshot) `fstat`/`stat`/coarse-SHA-256 fail-loud coherence; downloads snapshot pinned `<= 2 MiB` `If-Match`/`If-Range` responses in memory and hold back the final byte for `fstat`/coarse-SHA-256 verification on streamed responses (atomic pathname replacement still serves the open fd intact). *Residual boundary (`A02`):* POSIX `os.replace()` is not hardware-conditional against an uncooperative external process writing to the open inode in the narrow kernel window between final verification and `replace()` completion. Move and Copy run order-independent 2-pass validation (`plan_move_operations()`, `plan_copy_operations()`) with independent case-folding and Unicode-normalization probes, plus locked per-item Pass-2 revalidation; uploads enforce `/` as the sole relative separator and reject literal `\` and leading/trailing segment whitespace with `400 Bad Request` prior to disk writes.
8. **Zero-runtime-dependency auditable backend:** Runtime Python stays 100% standard library and readable in `file_browser.py` (only docstrings and full-line comments are stripped at build time; identifiers are never mangled).
9. **Zero external CDN / zero outbound browser calls:** Frontend assets contain zero external script, font, stylesheet, or API URLs and never initiate non-loopback network requests. Static scanners allowlist only W3C XML/SVG namespace URIs (`http://www.w3.org/2000/svg`, `http://www.w3.org/1999/xlink`, `http://www.w3.org/1999/xhtml`), which are XML identifiers rather than network calls.

---

## 3. Related Living Documents

- [Backend Modules & HTTP/WS API](backend-and-api.md) — per-endpoint guard matrix
- [Dev/Test Workflow & Governance](dev-test-workflow.md) — 4-role write boundaries and tamper-resistant CI/Ruleset enforcement
