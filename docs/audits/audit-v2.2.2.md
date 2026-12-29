# Tiny File Browser | Data integrity requirements for the next release

**Review baseline** · [v2.2.2, main at 2511f5c](https://github.com/JiaweiHe98/Tiny-File-Browser/tree/2511f5cd11980b09abc53f7b17afc4dc7f344f32) · 27 December 2026  
**Audience** · Maintainer, upgrade planning agent, implementer and independent tester  
**Scope** · Requirements and acceptance criteria only. The reviewed repository is unchanged. This document supersedes the earlier 36-item audit and preserves its numbering.

## Release decision

**Hold the next writable release until the data-loss cases below are fixed or the affected operations are safely disabled.** Reliability takes priority over feature coverage, speed, UI polish and release dates. A smaller release that rejects an unsafe operation is acceptable. A warning followed by silent loss is unacceptable.

Chrome saved a 786,432-byte file as 524,289 bytes after a one-character edit. Selecting one filename changed a different file. A confirmation for a regular file deleted a replacement directory and its contents. Two successful moves left only one file on a case-insensitive volume. A ZIP passed its internal CRC check with 75,712 source bytes missing under an injected read failure.

| Priority | Release rule | Findings |
|---|---|---|
| P0 | Block affected operations until regression tests prove preservation or explicit refusal. | 01, 02, 04, 05, 10, 15, 21, 23, 37–41 |
| P1 | Required for the next reliability release. If the feature remains available, meet its integrity criteria. Record any bounded residual risk. | 03, 06–09, 11–14, 16–17, 19–20, 22, 24–26, 29, 31–32, 36, 42–45, 47 |
| P2 | Correct the contract or behavior and test it. Capacity tuning can follow the integrity fixes. | 18, 27–28, 30, 33–35, 46 |

### How to use the evidence

All 36 earlier entries were rechecked. **18 is corrected.** The generic HTTP handler does return JSON. **27 and 30** describe observed behavior whose acceptability depends on the UI contract. **34 and 35** are confirmed design limits. No out-of-memory failure was established. **37–47** are additional findings. IDs track scenarios, not independent root causes.

- **Browser** means a real headless Chrome 159 session against the unmodified bundled application. Checks used rendered controls and, where relevant, independently inspected disk contents. **HTTP** means requests to the bundled server on loopback. **Local** means a direct function or filesystem check.
- **Controlled** means a response was delayed, a callback simulated, a fault injected, or a particular overlap forced. The reported outcome occurred under those conditions. Its frequency in production is unknown. **Source** means a reviewed code path without an end-to-end reproduction. **Risk** explicitly identifies unverified consequences.
- Tests used Python 3.9.6 on macOS with disposable roots, including a case-insensitive volume. The existing 29 tests in `test_fs_multipart`, `test_http_api` and `test_transfers_archive` passed again. These are characterization results for the old release. No fix has been verified. Full CI, Linux inotify, Windows, real cross-device failures, power loss, and large-scale memory benchmarks were outside this pass.
- All source links below are pinned. Browser and HTTP results refer to the shipped `file_browser.py`. Links point to the maintainable modules. Before planning against a newer commit, rerun the witnesses and retain the IDs for traceability.

## Non-negotiable behavior

1. **Act on the object the user selected.** Preserve literal names end to end. Bind destructive actions to the reviewed object, type and revision. On mismatch, stop, identify the change and request a fresh decision. A file confirmation can never authorize recursive directory removal.
2. **Preserve all unedited data.** A preview is not a complete edit buffer. A successful no-op save must leave bytes intact. Never silently re-encode, normalize, truncate, replace an unrelated object, or weaken the documented metadata guarantees.
3. **Acknowledge only the committed result.** Keep submitted, acknowledged and current drafts distinct. A lost response can mean outcome unknown. Expose reconciliation before retry. Never infer rollback from cancellation or HTTP failure.
4. **Protect against concurrent writers.** Apply one conflict policy across the browser, direct API and legacy routes. Two conflicting application writes based on one revision must not both win. Account for external filesystem writers and aliases. Document weaker guarantees where the OS cannot provide a conditional operation. A second existence check alone does not establish exclusivity.
5. **Describe partial actions precisely.** Preflight validation, single-item atomic publication, all-or-nothing batches and crash durability are different guarantees. For independent items return the original identity, actual destination, outcome and reason. Distinguish completed, skipped, failed, partially changed, unattempted and unknown where applicable. Never undo another writer's work during cleanup.
6. **Verify independently.** Use a before/after manifest containing names, types, exact bytes or digests, sizes, relevant permissions and link relationships. Check unaffected siblings, sources, targets and leftovers. Compare archives to that source manifest. UI messages, HTTP 200, entry counts and archive CRCs alone cannot establish completeness.

## A. Editing and object identity

### 01 · P0 · Partial preview replaces the whole file
**Browser + Local** · [config.py:25](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/config.py#L25) [http_handler.py:556](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L556) [http_handler.py:596](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L596) [06-preview.js:1084](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/06-preview.js#L1084) [06-preview.js:1160](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/06-preview.js#L1160) [http_handler.py:748](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L748)

A 768 KiB ASCII fixture with distinct HEAD and TAIL sentinels returned both `truncated=true` and `editable=true`. Chrome appended one ASCII character to Head. Disk length became 524,289 instead of 786,433. Direct handler tests reproduced the opposite loss with Tail. The 512 KiB preview cap and 2 MiB edit ceiling leave an unsafe interval.

**Accept when** partial data cannot enter a whole-file save, including through keyboard, exit-confirmation and stale-client flows. Either refuse editing or acquire complete, strictly decoded content tied to a revision. Enforce the edit contract on the server. Never infer completeness from submitted length because intentional deletion is legitimate. Test 524,287 / 524,288 / 524,289 and 2,097,151 / 2,097,152 / 2,097,153 bytes, both windows, and UTF-8 characters split at the boundary. Assert all untouched bytes. Extend [test_http_api.py:125](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/tests/test_http_api.py#L125) beyond separate preview and small-save tests.

### 02 · P0 · A literal percent sequence selects its decoded sibling
**Browser + HTTP** · [fs.py:71](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/fs.py#L71) [fs.py:120](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/fs.py#L120) [fs.py:388](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/fs.py#L388) [http_handler.py:262](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L262) [07-uploads.js:35](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/07-uploads.js#L35) [watcher.py:306](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/watcher.py#L306)

With `a%20b.txt` and `a b.txt` present, Chrome opened the percent-named row, displayed the space-named content and saved into the space-named file. Independent rename, move and delete requests using the listed percent path each returned 200 and acted on the sibling. The displayed path has already been decoded when the resolver applies another URL decode.

**Accept when** every listed identity round-trips unchanged. Separate raw URL paths from already-parsed query values, JSON, browser history and watch messages. Test spaces, literal percent sequences, plus signs, Unicode, and nested names across listing, navigation, preview, raw download, edit, upload destination, archive, checksum, Diff, watch, rename, copy, move and delete. Verify both the selected item and its neighbor. Preserve valid direct download links.

### 03 · P1 · Replacement changes file mode and hard-link relationships
**HTTP** · [http_handler.py:748](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L748) [http_handler.py:1224](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L1224)

Both editor save and upload overwrite changed 0755 to 0644 on the test host. A hard-link sibling retained the old content after save. The exact replacement mode depends on the environment. Other metadata losses were not measured.

**Accept when** normal executable and restrictive permission bits survive ordinary edits, and overwrite has a documented metadata policy. Test 0600 and 0755 under different creation masks. Detect multiple links and explicitly disclose or reject link-splitting edits. Define handling of ownership, ACLs, extended attributes and special bits per platform. Do not blindly restore privileged bits.

### 04 · P0 · A stale writer silently wins
**HTTP** · [http_handler.py:726](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L726) [06-preview.js:1166](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/06-preview.js#L1166) [03-table.js:143](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/03-table.js#L143)

Two reads of `original`, followed by saves of `originalA` and `originalB`, both returned 200. Only B remained. A directory refresh does not validate an edit's baseline.

**Accept when** a stale or missing precondition cannot silently overwrite a newer revision. Return a recognizable conflict, preserve the draft, and offer reload, compare or save-as. Test sequential and simultaneous writers, same-size rewrites, replacement at the same name and external changes. Require a fresh deliberate decision for any supported overwrite. Do not silently promote a stale draft to a new baseline when a watcher fires. See 40, 43 and 47.

### 05 · P0 · Acknowledgement consumes later keystrokes
**Browser, controlled** · [06-preview.js:1160](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/06-preview.js#L1160)

Delay the save response by 500 ms. Submit `first`, then enter `later`. Preview displayed `later` as saved while disk contained `first`. The callback rereads the live textarea.

**Accept when** the acknowledgement applies only to the submitted snapshot. Later edits remain dirty and recoverable, or the editor visibly prevents changes during submission. Exercise Save, keyboard save and Save & close. A slow acknowledgement must never authorize dismissal of a newer draft.

### 06 · P1 · Keyboard save bypasses the in-flight button state
**Browser, controlled** · [06-preview.js:1281](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/06-preview.js#L1281) [06-preview.js:1164](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/06-preview.js#L1164)

Two rapid Ctrl+S actions with a 300 ms delay generated two POSTs. Reordering was not needed to show duplicate submission.

**Accept when** all triggers share one submission state. Coalesce identical submissions. Serialize distinct snapshots against the correct revision. Test control and command keys, button plus shortcut, and confirmation during a pending request. Verify final bytes and request count.

### 07 · P1 · Opening a CRLF file marks it dirty and saving rewrites it
**Browser** · [06-preview.js:64](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/06-preview.js#L64) [06-preview.js:1124](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/06-preview.js#L1124)

Opening `Hello\r\nWorld\r\n` immediately displayed Unsaved. Saving without intentional changes produced `Hello\nWorld\n`.

**Accept when** no-op editing stays clean and byte-preserving. Preserve newline style, BOM and final-newline state. Test LF, CRLF, CR, mixed terminators, empty files and trailing blank lines. If a requested edit cannot preserve mixed endings, disclose conversion before it occurs or keep that file read-only.

### 08 · P1 · Lossy decoding remains editable
**HTTP** · [fs.py:304](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/fs.py#L304) [http_handler.py:579](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L579)

9,000 ASCII bytes followed by byte FF passed the leading sample. Saving the returned text replaced FF with EF BF BD.

**Accept when** the entire editable input passes a lossless round trip before editing. A heuristic preview may remain available with an explicit warning. Test invalid bytes beyond the sampling boundary, incomplete trailing sequences, legitimate U+FFFD and binary content appearing late.

### 09 · P1 · Advertised edit and request limits disagree
**HTTP** · [config.py:26](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/config.py#L26) [http_handler.py:1495](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L1495)

Exactly 2 MiB of ASCII content exceeded the 2 MiB JSON envelope once serialized. The server logged 413. The test client encountered a broken pipe while sending. This transport symptom is timing-dependent.

**Accept when** supported content sizes account for JSON escaping and path overhead without removing request bounds. Give a useful error before submission where possible, retain the draft, and handle rejected request bodies cleanly. Include quotes, controls, non-ASCII content and a long path.

### 10 · P0 · A late preview response erases an active draft
**Browser, controlled** · [06-preview.js:1066](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/06-preview.js#L1066) [06-preview.js:1123](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/06-preview.js#L1123)

Delay Tail, click Head, enter Edit and replace the text with `new draft`. The older Tail response replaced the active editor with tail content and cleared the dirty state. The path check accepts both requests. The error branch also clears the preview without verifying ownership.

**Accept when** only the current request for the current view and session may mutate it. Entering Edit invalidates outstanding preview renders. Test reversed success and failure ordering, close/reopen at the same path, switching to Hex, and switching files. Retest with a delayed complete-file response after fixing 01.

## B. Batch operations and uploads

### 11 · P1 · Overlapping move changes disk before failure
**HTTP** · [fs.py:565](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/fs.py#L565) [http_handler.py:855](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L855)

Moving a parent then its child returned 403 after the entire parent had moved. Copying the same selection separately created both the nested child and a second top-level copy.

**Accept when** overlap, duplicates and aliases have one documented preflight policy independent of ordering. Reject ambiguous sets before mutation or show the effective selection explicitly. Test both orders, recursive search, picker, drag and direct API.

### 12 · P1 · Overlapping delete fails after removing the selection
**HTTP** · [http_handler.py:925](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L925) [http_handler.py:945](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L945) [07-uploads.js:91](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/07-uploads.js#L91)

Parent followed by child returned 400 with the parent already gone. Early returns skip the final notification loop.

**Accept when** invalid or overlapping selections are resolved before the first removal, including unsupported item types and protected roots. Report actual changes and refresh all affected directories even after a later failure. Never retry already completed deletes by pathname.

### 13 · P1 · Batch failure omits committed results
**HTTP** · [http_handler.py:859](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L859) [http_handler.py:911](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L911) [05-picker.js:395](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/05-picker.js#L395)

Copy a normal file followed by a directory containing a named pipe on POSIX. The first copy succeeded. The response was 403 with only `ok` and `error`. The move failure in 11 also omitted completed paths.

**Accept when** the UI and API expose item-level results and actual names. A retry operates only on unresolved work after revalidation. Include failure on the first, middle and last item, disconnect after commit and errors partway through recursive deletion. Test notifications independently of the initiating tab.

### 14 · P1 · An unfinished directory is published under its final name
**HTTP** · [http_handler.py:900](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L900)

In the same named-pipe fixture, the failed target directory contained a copied regular file. This also occurred under a controlled copy failure. A failure on the first directory may leave content without a successful-item notification.

**Accept when** an incomplete copy cannot be mistaken for a completed directory. Prefer publication after successful copy. If partial results must remain, identify them, expose recovery and protect existing destinations. Cover interrupted file copies and cross-device move fallback. Never remove the source until the destination is complete.

### 15 · P0 · Rename and Skip permit concurrent replacement
**HTTP, controlled** · [http_handler.py:1224](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L1224) [07-uploads.js:396](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/07-uploads.js#L396)

Two same-name uploads were paused immediately before the real filesystem replacement. Under each policy both responses reported the same saved path. Only one payload survived. This proves a reachable interleaving, not its incidence.

**Accept when** Rename retains both byte sequences at distinct names. Skip publishes exactly one and reports the other skipped. Existing data survives both policies. Only explicit Overwrite may replace an authorized destination. Test parallel clients, parallel workers, raw and multipart paths, and an externally created target. Apply equivalent no-clobber guarantees to rename, move and copy.

### 16 · P1 · Empty-folder count reflects requests rather than results
**HTTP + Browser, controlled drop** · [http_handler.py:1304](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L1304) [07-uploads.js:294](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/07-uploads.js#L294)

Request three directories with a regular file blocking the middle one. Only the first was created. The API returned 200 and listed one. Chrome displayed “3 empty folders created” and marked all three successful.

**Accept when** each result comes from the server, with existing, created, failed and unattempted distinguished. Never swallow batch errors. Test an existing directory, invalid input, a blocked parent and failure in each position.

### 17 · P1 · Browser enumeration errors disappear
**Browser, simulated entry callbacks** · [07-uploads.js:466](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/07-uploads.js#L466) [07-uploads.js:503](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/07-uploads.js#L503)

One successful file callback plus one failed callback produced “1 uploaded” with no failed item. Directory read errors also return an accumulated subset in source. Actual OS permission dialogs were not exercised.

**Accept when** unreadable files and incomplete directory scans appear in the outcome with path and reason. Unknown descendant counts stay unknown. Never report a fully successful tree after partial enumeration. Capture all top-level entries before asynchronous reads and test multiple read batches.

### 18 · P2 · Correction: parent creation does return a structured error
**HTTP** · [http_handler.py:251](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L251) [http_handler.py:1385](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L1385)

Withdraw the previous claim that no normal response is available. With a regular file blocking the parent, the outer POST handler returned HTTP 500 and JSON containing `ok=false` and an error. The inner upload handler does not classify the conflict.

**Accept when** expected path conflicts return a stable actionable error, no new file is reported, and a subsequent request works. Distinguish a path conflict from a storage failure. Do not count this as a demonstrated lost upload or missing response.

### 19 · P1 · Multipart failure hides earlier commits
**HTTP** · [http_handler.py:1329](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L1329)

A valid first part followed by a blocked path returned 403. The first file still contained its uploaded bytes. This concerns multipart callers. Normal browser file uploads use a separate raw request per file.

**Accept when** completed parts are accurately accounted for on any later failure. Include skipped or rejected names, interrupted bodies, final-part failure, and mixed empty directories. Reconcile prior commits and notify observers even on error.

### 20 · P1 · Accepted user names vanish from listings and archives
**HTTP** · [fs.py:410](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/fs.py#L410) [fs.py:459](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/fs.py#L459) [archive.py:212](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/archive.py#L212) [watcher.py:63](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/watcher.py#L63)

Uploading `.tfb-tmp-user` succeeded. Listing and search returned no entry and directory archives omitted it. The prefix filter runs before the hidden-item toggle.

**Accept when** legitimate pre-existing data remains discoverable and exportable. Distinguish actual staging files from user data, or explicitly reserve and reject new conflicting names with a recovery path for existing files. Never delete by prefix alone. Check copy, rename, watch, cleanup and archive behavior during active transfers.

## C. Downloads, archives and shutdown

### 21 · P0 · Fallback resends a transmitted prefix
**Local, controlled sendfile failure** · [http_handler.py:1077](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L1077)

A simulated sender emitted `ab` from `abcdef` and failed on the next call. The real fallback produced `ababcdef` in the capture sink. This establishes duplicate output. Actual client behavior after a socket failure was not measured.

**Accept when** fallback continues only at a known unsent offset with the correct remaining count, or terminates the incomplete response. Test zero progress, partial success followed by an error, multiple short sends, nonzero range starts and full downloads. Compare the actual payload to the source slice.

### 22 · P1 · Premature EOF returns without invalidating the connection
**Local, controlled** · [http_handler.py:1087](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L1087) [http_handler.py:1100](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L1100)

Both transfer paths returned after two of six declared bytes with `close_connection=false`. A client might wait for missing bytes. No real client hang was established.

**Accept when** premature EOF fails the transfer and prevents reuse of the incomplete response connection. Test shrinking files, full and ranged transfers, time-bounded client completion and a subsequent request. Do not append another response to a partial body.

### 23 · P0 · A valid-looking archive can silently lose source data
**HTTP, controlled source faults** · [archive.py:191](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/archive.py#L191) [archive.py:282](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/archive.py#L282) [archive.py:313](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/archive.py#L313) [http_handler.py:1170](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L1170)

Inject failure opening one regular member. ZIP, TAR and TAR.GZ returned 200 and omitted it. Separately, fail a ZIP read after 524,288 of 600,000 bytes. The downloaded ZIP reopened successfully and `testzip()` returned None, yet the member had only 524,288 bytes. This was a regular file, independent of the reserved-prefix issue.

**Accept when** every promised member and byte is accounted for. Fail before headers for known errors. After streaming begins, surface an unmistakable incomplete transfer on read, short-read or serialization failure. Never silently finish a subset. If a partial-export mode exists, require explicit choice and an omission manifest. Test unreadable subtrees, files removed or shortened during traversal, concurrent growth, empty folders, excluded links, disconnects and all three formats. Verify extracted contents against independent originals. A normal HTTP status or internal integrity test alone is insufficient.

### 24 · P1 · Idle shutdown can start during a copy
**HTTP, controlled** · [server.py:129](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/server.py#L129) [server.py:174](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/server.py#L174) [server.py:191](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/server.py#L191) [http_handler.py:900](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L900)

Hold a copy in progress and enable a short watchdog. The watchdog completed shutdown with the request pending and zero active transfers. The test process remained alive, released the copy and received 200. **Risk:** a normal CLI process with daemon workers may exit before writes complete. Process-level loss was not reproduced.

**Accept when** pending mutations prevent idle exit through cleanup and publication. Test an actual CLI process with slow copy, move, recursive delete and save, plus long Skip-body draining. Confirm shutdown resumes after completion and failed operations release activity tracking.

## D. Search, comparison and scale

### 25 · P1 · A stale recursive search controls the visible rows
**Browser, controlled** · [03-table.js:172](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/03-table.js#L172) [09-boot.js:193](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/09-boot.js#L193)

Delay results for `nameOne`, then search for `nameTwo`. The input showed the latter while only `/d/nameOne` appeared. Cross-directory contamination follows from the same missing guard but was not separately reproduced.

**Accept when** query, directory, visibility options and navigation generation match before rendering results or errors. Test reversed responses, clearing, toggling recursion and navigation. Stale selections must not silently become bulk targets.

### 26 · P1 · Refresh loses recursive results
**Browser + Source** · [03-table.js:127](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/03-table.js#L127) [03-table.js:192](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/03-table.js#L192) [09-boot.js:46](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/09-boot.js#L46)

Manual refresh removed both nested matches while recursion stayed checked. Live notifications call the same list loader. A separate WebSocket-triggered replay was not measured.

**Accept when** manual refresh, reconnect, upload completion and sync preserve active search semantics. Reconcile selections against the relevant results rather than just direct children. Mark invalidated results visibly while reloading.

### 27 · P2 · Hidden ancestors do not hide matching descendants
**Browser, policy decision** · [fs.py:401](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/fs.py#L401) [fs.py:459](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/fs.py#L459) [03-table.js:195](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/03-table.js#L195)

With hidden entries disabled, `/.secret/nameTwo` was visible in recursive results. Only the leaf name is checked. The toggle's intended recursive scope needs an explicit decision.

**Accept when** the visibility rule is documented and consistent. Prefer excluding hidden subtrees before applying search limits when the toggle is off. Test a visible match beyond many hidden matches, then toggle and requery. Treat this as a display preference.

### 28 · P2 · Search deadline is only checked between directories
**Local, controlled** · [fs.py:438](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/fs.py#L438)

A 25 ms budget with ten 10 ms inspections returned all ten after about 127 ms with `truncated=false`. One directory is fully materialized before matching.

**Accept when** enumeration and matching check a cooperative budget incrementally and signal incomplete results. Test one very wide directory and delayed metadata reads. Document that blocking filesystem calls can individually exceed a soft deadline.

### 29 · P1 · Different bytes receive an Identical verdict
**HTTP** · [diff.py:51](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/diff.py#L51) [diff.py:497](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/diff.py#L497) [08-diff.js:113](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/08-diff.js#L113)

`a\nb\r\n` and `a\r\nb\n` both classify as Mixed. The API returned `identical=true` even with normal comparison settings.

**Accept when** a definitive whole-file identity verdict requires evidence for the full byte sequences of stable revisions. Keep text equivalence, different bytes and unknown separate. Test mixed terminator positions, bare CR, BOM, final newline, lossy decoding, truncation and large files without complete evidence.

### 30 · P2 · Ignore-whitespace equivalence uses the same verdict
**HTTP + Source, wording decision** · [diff.py:397](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/diff.py#L397) [08-diff.js:113](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/08-diff.js#L113)

`a   b` versus `a b` with whitespace ignored yielded `identical=true`. The renderer uses the plain Identical label. Equivalence under the selected comparison rule is expected. The unqualified label is ambiguous.

**Accept when** users can distinguish exact equality from equivalence under the active options. Preserve exact status if available. Cover indentation-sensitive text and prevent a normalized comparison from implying a byte-exact patch.

### 31 · P1 · A newline-only patch contains no change
**Browser** · [08-diff.js:578](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/08-diff.js#L578)

For `a\n` versus `a`, the downloaded patch contained just the two filename headers. The serializer omits end-of-file newline information.

**Accept when** applying any supported exported patch to A yields B under the stated contract. Test both newline directions, empty inputs, BOM, CRLF, mixed changes and unusual names with an independent patch consumer. Disable or explicitly reject unsupported lossless exports. Apply the same rule to Copy patch.

### 32 · P1 · A partial comparison can export an incomplete patch
**Browser + Source** · [diff.py:438](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/diff.py#L438) [08-diff.js:761](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/08-diff.js#L761)

Two files containing 15,005 matching rows and different last lines produced another header-only patch from Head. A truncation notice exists, but download remains enabled. Tail hunk coordinates are relative to the selected window in source.

**Accept when** neither clipboard nor download presents a partial, stale, pending or filtered diff as a complete patch. Require a complete verified comparison or clearly disable export. Test differences beyond line and byte caps, Head, Tail, swap and a change during reload.

### 33 · P2 · Highlight offsets drift after non-BMP characters
**Browser** · [diff.py:115](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/diff.py#L115) [08-diff.js:157](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/08-diff.js#L157)

For `😀 first apple end` versus `😀 first lemon end`, rendered marks contained a leading space and `appl` / `lemo`. Python character counts and JavaScript UTF-16 offsets diverge.

**Accept when** both layouts mark exactly the intended tokens and preserve the original text. Include multiple emoji, combining characters and lines without supplementary characters.

### 34 · P2 · Bulk ZIP waits for a complete browser Blob
**Source, capacity limit** · [07-uploads.js:100](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/07-uploads.js#L100)

The multi-selection POST awaits the complete Blob before starting the browser download. This creates a storage and latency dependency. Browser disk use, RAM consumption and a failure threshold were not measured. Direct single-file links follow a different path.

**Accept when** the UI accurately describes preparation, completion, cancellation and failure. Measure time to first useful delivery and browser storage for a representative large selection. Preserve archive integrity guarantees if changing delivery. Do not promise bounded browser memory without evidence.

### 35 · P2 · Archive payload streaming starts after a tree walk
**Local, instrumented + Source** · [archive.py:171](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/archive.py#L171) [archive.py:268](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/archive.py#L268) [archive.py:310](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/archive.py#L310)

Both fixture directories had been scanned before the first ZIP body write. The collector builds a complete list shared by ZIP and TAR paths. This is compatible with zero temporary archive files. It does not establish bounded memory.

**Accept when** metadata cost, startup latency and supported scale are documented and measured. Test deep and wide trees, cancellation during enumeration and changes between enumeration and reading. Retain any preflight needed for 23. Do not trade completeness for earlier output.

### 36 · P1 · A POSIX literal backslash becomes a path separator
**HTTP + Source** · [07-uploads.js:134](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/07-uploads.js#L134) [fs.py:159](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/fs.py#L159) [fs.py:134](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/fs.py#L134)

An upload named `aa\bb` produced `/aa/bb`. Entry mutation also rejects literal backslashes. On POSIX, a literal name and a nested path can refer to distinct objects.

**Accept when** file names and relative directory components have unambiguous contracts. Preserve supported names or refuse before creating anything. Test both forms together, including Overwrite and empty folders. Verify no unrelated nested file changes. Retain platform-specific validation.

## E. Additional findings exposed by the review

### 37 · P0 · Two case-equivalent moves report success and lose a source
**HTTP, case-insensitive macOS volume** · [fs.py:565](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/fs.py#L565) [http_handler.py:855](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L855) [05-picker.js:125](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/05-picker.js#L125)

Create `m1/Cat` with content 1 and `m2/cat` with content 2. Move both into one empty destination. HTTP 200 listed both as moved with count 2. Only one directory entry remained, with content 2. Lexical name checks missed a collision recognized by the destination filesystem.

**Accept when** both sources survive an ambiguous move, or both payloads are preserved under distinct explicitly accepted names. Preflight known collisions and guarantee no-clobber during publication. Test both orders, existing targets, Unicode-equivalent names where applicable, and case-sensitive volumes where distinct names are legal. Do not rely solely on lowercasing names.

### 38 · P0 · File confirmation can recursively delete a replacement directory
**Browser, controlled external replacement** · [07-uploads.js:43](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/07-uploads.js#L43) [07-uploads.js:91](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/07-uploads.js#L91) [http_handler.py:945](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L945)

Open the delete confirmation for regular file `b.txt`. Before confirming, move the original aside and create a non-empty directory at the same name. Confirm the still-open file prompt. The replacement directory and its child disappeared. Only the path was sent. The server chose recursion from the new type.

**Accept when** the observed identity, expected type, scope and revision accompany the decision. A replacement, including another file of the same type, invalidates the original confirmation. Require a fresh listing and decision before expanding scope. Test single, bulk, recursive-search, same-name replacement and directory-content changes. Apply equivalent protections to stale rename, move and overwrite requests.

### 39 · P0 · File A's save response replaces file B's draft
**Browser, controlled** · [06-preview.js:1160](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/06-preview.js#L1160) [06-preview.js:1187](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/06-preview.js#L1187)

Delay A's response after the server accepts the save. Close via Discard, open X and type a new draft. When A's response arrived, X's textarea disappeared and A's submitted content appeared in the preview. X's disk contents remained unchanged in this test. A subsequent wrong-file save is a risk, not an observed outcome.

**Accept when** asynchronous callbacks belong to one editor lifetime, even across close and reopen at the same path. An old result cannot change another session's content, dirty state, buttons or close action. Discard must clearly distinguish an unsent draft from an already committed request.

### 40 · P0 · A retargeted link redirects an old edit
**HTTP, controlled in-root retargeting** · [fs.py:99](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/fs.py#L99) [http_handler.py:740](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L740) [06-preview.js:1166](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/06-preview.js#L1166)

Read `alias` pointing at `t1`. Redirect the link to `t2` before saving the original draft through `alias`. The save returned 200 for `t2`, which now contained edited text from `t1`. Both files were inside the temporary root. The documented save semantics also need reconciliation with [backend-and-api.md:66](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/docs/architecture/backend-and-api.md#L66).

**Accept when** the editor identifies the actual target and validates both the selected link relationship and the reviewed target revision. Reject retargeted edits or disable editing through links where that guarantee is unavailable. Test intermediate directory aliases, target replacement, broken links and hard links. Preserve link-only delete and rename behavior.

### 41 · P0 · Navigation during enumeration redirects a background drop
**Browser, simulated delayed file callback** · [09-boot.js:483](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/09-boot.js#L483) [09-boot.js:515](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/09-boot.js#L515) [07-uploads.js:192](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/07-uploads.js#L192)

Drop onto blank space in root. Navigate to `/d` before a delayed file callback completes. The upload landed in `/d/late` instead of `/late`. Explicit folder targets follow a different path. **Risk:** an intervening policy change or an existing name in the second folder could compound the impact. Overwrite was not tested here.

**Accept when** destination identity, explicit target and conflict policy are captured at the drop gesture and displayed throughout enumeration and queuing. Navigation does not redirect pending work. A renamed or replaced target requires a new decision. Test blank space, breadcrumbs, explicit folder and queued batches, including changes to Overwrite.

### 42 · P1 · Cancel can report zero saved after a committed upload
**Browser, controlled** · [09-boot.js:155](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/09-boot.js#L155) [07-uploads.js:371](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/07-uploads.js#L371) [07-uploads.js:426](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/07-uploads.js#L426)

Let the server commit `cancel.txt`, delay the response, then cancel. Chrome reported “Upload canceled (0 saved)” while the file existed.

**Accept when** cancellation distinguishes stopped-before-send, acknowledged, failed and outcome-unknown items. Reconcile uncertain results with the server before retrying. Expose actual renamed paths. Verify cancel before send, mid-body, after commit, delayed response, lost response and queued work. Never delete a committed destination solely to simulate cancellation.

### 43 · P1 · A different file version can reuse the same download validator
**HTTP** · [fs.py:500](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/fs.py#L500) [http_handler.py:1001](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L1001)

Download six bytes `111111`, rewrite as `222222` and restore the original modification timestamp. The old ETag returned 304. With the same validator a range request returned 206 and new bytes. Joining those bytes to an old prefix could create a mixed file. No external download client was tested.

**Accept when** a validator used to authorize resumption reliably identifies the same representation. When identity is uncertain, send a fresh complete response or refuse unsafe resumption. Test equal size and timestamp, atomic replacements, preserved timestamps, coarse filesystems and in-place writes. Verify the reconstructed full download against an independent digest. Do not reuse this metadata pair as an editor conflict token.

### 44 · P1 · Unsupported If-Range values permit a partial response
**HTTP** · [http_handler.py:1016](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L1016)

A stale date and a weak tag each produced 206 for a suffix request. A different quoted strong tag produced a full 200 control. The handler evaluates only values beginning with a double quote.

**Accept when** a supplied validator must positively qualify for resumption. A weak, stale, malformed or unsupported validator cannot authorize splicing. Test absent headers, valid matches, mismatch, dates, weak tags, changed content and client restart behavior.

### 45 · P1 · Checksum and size can describe different revisions
**HTTP, controlled** · [http_handler.py:524](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L524) [fs.py:488](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/fs.py#L488) [06-preview.js:129](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/06-preview.js#L129)

Replace a six-byte file immediately after digest computation and before the handler reads the path's size. The API returned the old digest with size 14.

**Accept when** digest, size and revision refer to one stable object. Detect change during a read or disclose that verification cannot be completed. Bind preview checksum results to the displayed revision. Test replacement and in-place modification during hashing. Apply the same consistency test to Diff windows, expanded gaps and full-file hashes.

### 46 · P2 · Hex offsets wrap at 4 GiB
**Browser** · [06-preview.js:678](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/06-preview.js#L678) [06-preview.js:750](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/06-preview.js#L750) [06-preview.js:909](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/06-preview.js#L909)

On a sparse file of 4,294,967,316 bytes, Last displayed `0x00000000–0x00000013`. The actual last page starts at `0x100000000`. The formatter coerces offsets to 32 bits. This establishes a labeling error, not incorrect data on disk.

**Accept when** the range label, row offsets, Go to, navigation and copied selection agree with actual source positions. Test immediately below, at and above 4 GiB with distinguishable page contents. Reject unsupported numeric ranges explicitly.

### 47 · P1 · Large-directory snapshots miss in-place changes
**Local + Source** · [watcher.py:19](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/watcher.py#L19) [watcher.py:52](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/watcher.py#L52) [watcher.py:492](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/watcher.py#L492)

An in-place size change altered the snapshot at 2,000 entries. At 2,001, snapshots before and after compared equal. Above the threshold only directory timestamps and count remain. The watcher skips equal snapshots. End-to-end delivery on each OS was not tested.

**Accept when** a supported in-place edit is reflected or the UI explicitly marks freshness as uncertain and provides reconciliation. Test 1,999 / 2,000 / 2,001 entries, polling and native notifications, reconnect, atomic replacement and same-size changes. Keep stale-write and stale-delete guards independent of watcher delivery.

## F. Related risks to investigate before signing off

These are **unverified failure scenarios**, not additional confirmed defects. Record each as reproduced, ruled out with evidence, mitigated, or accepted with a named limitation.

| Risk | Required investigation and passing condition |
|---|---|
| R1 · Crash durability | [http_handler.py:748](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L748) [http_handler.py:1224](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L1224). Process failure and storage failure were not simulated. Specify whether success guarantees publication or durable persistence. Interrupt before and after publication, including low-space or failed flush conditions. Previously committed data must remain recoverable within the stated guarantee. Never equate atomic replacement with power-loss durability. |
| R2 · Cross-volume and external writers | [http_handler.py:856](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L856). Test loss of space, permission changes, source changes during copy, failed source removal and a new conflicting destination. Preserve the only complete copy. Make a completed destination plus undeleted source visible as a partial result. |
| R3 · Staging files in recursive copies | [http_handler.py:900](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/http_handler.py#L900) [fs.py:410](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/fs.py#L410). Copy a tree while a large upload is active. Verify unfinished staging files do not become permanent hidden copies, appear in exports or displace genuine user files. Cleanup must be limited to objects owned by the interrupted operation. |
| R4 · Notification gaps and hidden selections | [09-boot.js:24](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/09-boot.js#L24) [03-table.js:989](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/03-table.js#L989) [03-table.js:1394](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/03-table.js#L1394). Interrupt sync, change files, reconnect, change filters and hide selected matches. Reconcile before destructive actions. Show total scope including off-screen or filtered items. A Live indicator alone must not imply an up-to-date snapshot. |
| R5 · Conversion and platform aliases | [fs.py:148](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/fs.py#L148) [07-uploads.js:134](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/07-uploads.js#L134). Check leading/trailing whitespace, decomposed Unicode, host-specific reserved names and case-only changes on each supported destination. If exact preservation fails, disclose the actual name or refuse. Detect collisions before mutation. |
| R6 · Concurrent read consistency | [diff.py:33](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/diff.py#L33) [diff.py:472](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/diff.py#L472) [06-preview.js:813](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/2511f5cd11980b09abc53f7b17afc4dc7f344f32/src/tfb/static/js/06-preview.js#L813). Change a source during comparison, range pagination or archive traversal. A displayed window, digest and downloadable result must refer to a coherent revision or give a clear stale/incomplete outcome. Do not imply a whole-tree point-in-time snapshot without such support. |

## G. Requirements for the upgrade handoff

The planning agent should map each ID to its affected surfaces, test, intended contract and release disposition. Construction choices remain open. Preserve the project's single-file deployment, standard-library runtime, read-only behavior and existing build workflow. Apply changes to maintainable sources and regenerate the bundle through the project build. Do not weaken tests to fit a new behavior.

### Dependency and verification gates

1. **Containment.** Start with failing regressions for P0. If a complete fix cannot ship immediately, disable the unsafe path at every relevant entry point. Keep recovery and read access available where identity is unambiguous. Read-only mode alone does not fix wrong reads or incomplete exports.
2. **Identity and revision contract.** Resolve 02, 04, 15, 37, 38, 40 and 43 together. Define path representation, expected identity, comparison semantics, no-clobber publication and stale-client behavior. Cover same-name replacement and equivalent destinations before treating UI checks as sufficient.
3. **State and outcomes.** Exercise editor lifetime, upload ownership, partial batches, cancel and retry with deterministic barriers. Test delays both before mutation and after commit. A browser and a second independent reader must agree on the result. Assert that one operation cannot overwrite a later draft.
4. **Transport and verification.** Inject short reads, partial writes, mid-member errors and stale validators. Verify exact downloaded slices, reconstructed downloads, extracted member contents and patch application. Perform checks on both the modular server and regenerated single file.
5. **Independent release evidence.** Run the existing suite, project build and determinism checks, targeted browser regressions and CLI tests. Include a case-sensitive and a case-insensitive destination, a real cross-device operation, polling and Linux native watches where supported. Document unavailable environments explicitly. Never count skipped tests as passes.

### Baseline controls for the regression suite

| Witness | v2.2.2 observation | Candidate must demonstrate |
|---|---|---|
| 01 · append one byte at 768 KiB | 524,289 bytes after Head save | 786,433 exact bytes if supported, otherwise unchanged at 786,432 with a clear refusal |
| 02 · percent and space siblings | Three independent operations on the literal name each changed its sibling | Only the selected entry changes, including after browser history navigation |
| 15 · two same-name requests | Both claimed the same path, one payload remained | Two distinct saved paths under Rename, one saved and one skipped under Skip |
| 23 · source read fails at byte 524,288 | ZIP CRC passed despite a 600,000-byte source | No ordinary successful complete export, and no silent omission |
| 37 · Cat and cat | Count 2, one destination entry on a case-insensitive volume | No lost payload on either volume type |
| 38 · file becomes a directory | A file prompt authorized recursive removal | Replacement tree unchanged, explicit conflict |
| 44 · range validator controls | Mismatched quoted tag gave 200, stale date and weak tag gave 206 | Only a qualifying validator can authorize the conditional partial response |
| 47 · directory size boundary | Equal snapshots after change at 2,001, unequal at 2,000 | Changes detected or uncertainty disclosed on both sides of the threshold |

### Required evidence per finding

Provide the baseline and candidate commits, OS and filesystem behavior, runtime and browser versions, fixture/setup, event ordering, expected result, observed API/UI outcome, independent disk or byte comparison, cleanup state and regression test location. Report negative controls as well as failures. For timing-sensitive findings, retain a deterministic forced-order test alongside ordinary integration coverage.

**Release sign-off:** no open P0 path remains reachable. No P1 feature ships with silent loss, ambiguous success or unsupported integrity claims. Any deferred limitation has an explicit user-visible boundary, a documented reason and a regression test for the safe behavior. New features cannot offset failed integrity gates.
