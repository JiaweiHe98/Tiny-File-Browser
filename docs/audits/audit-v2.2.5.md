# Tiny File Browser v2.2.5 | Independent data integrity audit and recheck

**Verified release** · [GitHub release v2.2.5](https://github.com/JiaweiHe98/Tiny-File-Browser/releases/tag/v2.2.5) · [commit ea1e8d450e3d1934250458f878f4fbc30222d89c](https://github.com/JiaweiHe98/Tiny-File-Browser/tree/ea1e8d450e3d1934250458f878f4fbc30222d89c) · 29 December 2026  
**Tested artifact** · `file_browser.py` · 429,989 bytes · SHA-256 `462f8311e9e99a19402657c165bc366f953b6d6712103c7e329dec3937358eed`

The recheck used the same tagged single-file release as the first audit. Its commit and SHA-256 were verified again. No project code was changed. The [release closure checklist](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/docs/upgrade-v2.2.5.md#L278) and this audit cover different scenarios. Section 3 preserves all 26 prior IDs. Reopen C05 for the refresh sequence in D09.

## Recheck verdict

All eight original outcomes reproduced on the released bundle. Their triggers differ sharply. The strongest evidence for loss on an idle system is **D03**. The broadest selection hazard is **D09**, a second route to the consequence in D01. **D02** can produce an internally valid export of a version that never existed. The original files stayed on disk in the export tests.

**Recommended release gates.** Keep three P0 work areas. Tie destructive actions to the user's reviewed selection (D01 and new D09), guarantee coherent file exports or fail visibly (D02), and retain the source when moving a directory would discard required attributes (D03). D09 shares the first gate. D10 extends the hard-link tests in D08. Ten scenarios do not imply ten independent defects. Priority reflects potential harm under the stated conditions. The tests do not estimate how often users encounter them.

| ID | Priority | What has to happen | Observed result and limit |
|---|---|---|---|
| D01 | P0 for Delete | A different file takes the selected name before the action. No list refresh. Original is over 2 MiB and flagged coarse | Chrome deleted the replacement on HFSX, FAT32 and exFAT. APFS rejected this sequence |
| D02 | P0 for reliable exports | Same-length writes overlap a large read and the consistency checks miss the change | Download and three archive formats completed with mixed bytes on HFSX, FAT32 and exFAT. APFS interrupted them |
| D03 | P0 for destructive Move | An idle folder has valuable directory attributes and crosses a volume boundary | Even APFS to another APFS volume lost the tested tags. Same-volume Move kept them |
| D04 | P1 | An in-place edit overlaps hashing at a suitable time | The server returned the exact digest of a mixture. No dependent write demonstrated |
| D05 | P1 | A conflict, a slow successful reload and new typing after the user's decision | New draft input disappeared. Only delayed responses reproduced it. Disk retained the external version |
| D06 | P1 | Another actor renames the destination parent during recursive Copy | Copy failed visibly. A partial staging tree remained and entered a later ZIP |
| D07 | P1 for compatibility | macOS copies a particular folder with AppleDouble files on FAT32 or exFAT | Visible failure with source intact. Some FAT32 folders with companions succeeded |
| D08 | P2 | A folder containing hard-linked siblings moves across supported volumes | Partial Move reported. All file bytes present. Destination names lost their link relationship |
| D09 · new | P0 with D01 | A checked name is replaced and the listing refreshes before Delete | Even a 17-byte APFS file was deleted after confirmation without reselecting it. A same-tab overwrite can also trigger it |
| D10 · new | P2 | Separately select two hard links, then Move or Delete on one APFS volume | Item one completed, item two failed, item three was skipped. Chrome reported partial progress |

**One user and one tab.** D03, D07, D08 and D10 need no concurrent writer. D09 can follow that user's own explicit upload overwrite. Its less visible variant involves another process replacing a file. D01, D02, D04 and D06 require overlapping or intervening filesystem activity. D05 needs a conflict plus a response window long enough to type. A sync client, local editor or scheduled job can be the other actor. The tests used controlled filesystem operations to represent those applications.

**Interim precautions.** Clear the selection after a refresh, conflict or overwrite and inspect the current items before confirming a destructive action. Export a quiescent version and independently verify the result before using it as a backup. For tagged directories, retain the source and compare the actual directory attributes with a metadata-aware tool. TFB Copy alone also omitted them. Keep a draft elsewhere before reloading through a slow connection. After partial completion, reconcile each source and destination before retrying.

## 1. Destructive operations and silent corruption

### D01 · P0 · A late checksum changes which file a checked row identifies

**Chrome, with zero intervening list requests.** [uploads-core.js:10](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/static/js/uploads-core.js#L10) [uploads-core.js:97](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/static/js/uploads-core.js#L97) [picker.js:466](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/static/js/picker.js#L466) [http_api_read.py:157](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/http_api_read.py#L157) [http_api_write.py:189](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/http_api_write.py#L189) [http_api_write.py:1164](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/http_api_write.py#L1164)

Check file A. Move A aside to a sibling name and put B at its previous path. Click bulk Delete and confirm the ordinary filename prompt. Capture the checksum request, submitted revision and filesystem result. Repeat with a fresh selection and replace A only after the prompt opens. The second pass used different bytes of **equal length**. The first pass also reproduced with a 10-byte replacement for a large file. No timestamp manipulation was needed.

| Original and timing | Host APFS | HFSX and FAT32 | exFAT |
|---|---|---|---|
| 17 bytes or exactly 2,097,152 bytes, replacement before Delete | 409, B kept | 409, B kept | 409, B kept |
| 2,097,153 bytes, replacement before Delete | 409, B kept | 200, B deleted | 200, B deleted |
| 2,097,153 bytes, replacement after prompt opened | 409, B kept | 409, B kept | 409, B kept |
| 2,097,153 bytes, replacement before Copy | 409, no copy | 200, copied B | 409, publication unsupported |

Only the large selections on the three mounts invoked the checksum helper. For example, HFSX selected inode 19, saw replacement 29 and submitted 29. The server checked the supplied revision correctly. The browser had requested a checksum of the current path and adopted its revision without establishing continuity with A. B was deleted and A had been moved aside by the test writer. The earlier 3 MiB Move also moved B on HFSX and FAT32. The exFAT Copy submitted B's revision but stopped with `no_clobber_unsupported`. Do not treat that refusal as evidence of identity protection.

The threshold belongs to this browser helper. It does not apply to D09 or establish a safe export size. Earlier direct API tests rejected stale small-file tokens even on three observed metadata collisions per HFSX and FAT32 volume. Rename and drag-and-drop use the helper and warrant tests. Their outcomes remain unverified. [uploads-core.js:39](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/static/js/uploads-core.js#L39) [dnd.js:213](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/static/js/dnd.js#L213)

**Acceptance.** A checksum may strengthen the selected identity only when continuity is established. Stop for review if that link is uncertain. Cover substitutions on both sides of 2 MiB, while checksum requests are pending, after confirmation opens and in a batch. Every rejected action must leave B intact.

### D09 · New · P0 with D01 · Refresh keeps the check mark but changes its subject

**Chrome, including ordinary APFS.** [state-selection.js:33](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/static/js/state-selection.js#L33) [state-selection.js:48](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/static/js/state-selection.js#L48) [state-selection.js:172](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/static/js/state-selection.js#L172) [state-selection.js:277](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/static/js/state-selection.js#L277) [events-boot.js:30](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/static/js/events-boot.js#L30) [events-boot.js:98](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/static/js/events-boot.js#L98) [events-boot.js:255](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/static/js/events-boot.js#L255) [uploads-core.js:95](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/static/js/uploads-core.js#L95) [uploads-core.js:174](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/static/js/uploads-core.js#L174) [uploads-queue.js:485](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/static/js/uploads-queue.js#L485)

Check a 17-byte file. Move it aside, place 17 different bytes at the same name and leave the page alone. After a 3.35-second observation window, one list request had occurred. The row remained checked. Click Delete and confirm. On APFS the selected inode was 6470486, the replacement was 6472099, and the request sent 6472099. HTTP 200 removed the replacement. There was no checksum call. Waiting for a refresh matters here. The wait is a test observation, not a product timer.

| Recheck | Outcome |
|---|---|
| Automatic sync or manual Refresh, one checked file | B deleted on APFS, HFSX, FAT32 and exFAT. No second selection |
| Two checked files, one replaced before sync | On all four filesystems the prompt asked “Delete 2 selected items permanently?” without naming them. B was removed |
| APFS, recursive search enabled, matching file in the current directory | Search refreshed and Delete submitted the new identity. B was removed |
| APFS, no refresh yet or original file prompt already open | First confirmation returned 409. B survived. The error handler refreshed the list. Clicking Delete and confirming again without reselecting sent B's identity and removed it |
| APFS, one tab, no external process | Select the old file, use Upload with Overwrite for the same name and wait for the list update. The new file stayed checked. Confirming Delete removed it. Rename and Skip left the old checked object unchanged |
| APFS, file replaced by a directory with a child | With no refresh or with the old prompt open, 409 preserved the child. After sync, the prompt explicitly changed to **Delete Folder** with a recursive warning. Confirming it removed the folder and child |

**Copy and Move also changed subject on APFS.** Check a file, move it aside and replace it with a same-named directory containing a child. In separate Chrome trials, opening the picker immediately before any list update, or replacing the file after the picker had opened, sent `kind=file` and returned 409 for both operations. Waiting 3.4 seconds and observing a list refresh **before opening the picker** sent `kind=dir`. Copy and Move both returned 200 and the child appeared at the destination. Copy kept the replacement tree at source. Move removed it there. The original file remained aside. The picker listed the directory, but the user never checked it again. The prior two-second control cannot establish what happens after a completed refresh. This reopens C05. [picker.js:462](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/static/js/picker.js#L462) [upgrade-v2.2.5.md:169](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/docs/upgrade-v2.2.5.md#L169)

**What failed.** The UI preserves selection by path, updates the stored metadata and resolves live entries first. The API sees a valid new precondition. Every deletion above required a confirmation. The risk is continuity of user intent, especially in a batch where nothing identifies the changed row. The folder warning and the 409 on the first retry path gave the user additional information. No silent bypass of the file confirmation or server check was observed.

**Acceptance.** Keep the reviewed identity separate from the latest listing. Invalidate changed selections or explicitly identify changes and require another selection decision. Apply this to automatic and manual refresh, conflict recovery, upload completion, filtered or hidden rows, search, Move and Copy. Preserve unchanged selections. A generic count or filename alone cannot communicate a substitution. Add a regression that retries after 409 without touching a checkbox.

### D02 · P0 · A completed export can contain a version that never existed

**Stock server and real curl over loopback.** [archive.py:394](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/archive.py#L394) [archive.py:421](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/archive.py#L421) [archive.py:479](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/archive.py#L479) [http_transfer.py:67](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/http_transfer.py#L67) [http_transfer.py:174](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/http_transfer.py#L174) [http_transfer.py:196](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/http_transfer.py#L196) [http_transfer.py:240](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/http_transfer.py#L240) [upgrade-v2.2.5.md:153](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/docs/upgrade-v2.2.5.md#L153)

Use a 12 MiB file with a random middle and two 64 KiB marker blocks. Start with A at each end. After curl has written over 128 KiB of the response, write B to the **first** block and then B to the **last** block in place. The only whole-file states in that order are **AA → BA → BB**. Output **AB** combines the old beginning with the new end. The test compared every byte of the file or extracted member against all four references. It limited curl to 12 MiB/s to allow overlap. It did not align the writer with a wall-clock boundary, reset timestamps or change the server.

| Read with in-place edits | Host APFS | HFSX | FAT32 | exFAT |
|---|---|---|---|---|
| Full download, two fresh runs | Interrupted twice | AB twice | AB twice | AB twice |
| ZIP, two fresh runs | Interrupted twice | AB twice | AB twice | AB twice |
| TAR and TAR.GZ, one each | Both interrupted | Both AB | Both AB | Both AB |
| Wait 2.3 s after creating the file, then run full download and ZIP separately | Both interrupted | Both interrupted | Both AB | Both AB |
| Atomic pathname replacement during full download | AA | AA | AA | AA |
| Stable ZIP | AA | AA | AA | AA |

All AB responses completed with HTTP 200, curl exit 0 and the expected member length. ZIP CRCs passed. Interrupted responses also began with 200 but curl exited 18. **An HTTP status alone would misclassify the controls.** No write to the original by TFB was observed. The immediate harm is a misleading export. Permanent loss of the only good copy would require a later action such as discarding the source.

**What the timing establishes.** Equal metadata at the end of a test is not required. On exFAT the final path metadata differed even when AB was delivered. In four more FAT32 trials using 24 MiB files aged 2.5 s, device, inode, length, mtime and ctime sampled at the path still matched their original values immediately after both writes and 60 ms later. They differed after the read. Both downloads and both ZIP members had A at the start and B at the end. The server's exact descriptor observations were not instrumented. A narrow same-second rule would miss these results.

**Range and validator limits from the first pass.** On HFSX and FAT32 a 12 MiB full rewrite also produced mixed HTTP 206 data for an unconditional range starting at 1 MiB. This earlier test used close scheduling and compared both reference slices. The ordered-marker recheck did not repeat Range. A large weak tag used with If-Match was refused with 412. A strongly pinned 2 MiB range delivered the old slice on APFS, HFSX and FAT32. No accepted stale strong tag was demonstrated. [preview-hex.js:296](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/static/js/preview-hex.js#L296)

**Acceptance.** Serve a coherent version or refuse the guarantee when it cannot be met. Recheck downloads, unconditional and conditional ranges, ZIP, TAR and TAR.GZ separately. Test stable data, same-length writes, append, truncation and atomic replacement on fresh and aged files. Compare the entire extracted payload with known possible versions. Retain completion status and negative controls. A valid CRC only verifies the bytes the archive writer actually received.

### D03 · P0 for destructive Move · Directory attributes are lost across volumes

**Static files, direct HTTP and a Chrome Move control.** [fs.py:1192](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/fs.py#L1192) [fs.py:1297](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/fs.py#L1297) [fs.py:1438](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/fs.py#L1438) [fs.py:1486](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/fs.py#L1486) [fs.py:1628](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/fs.py#L1628) [backend-and-api.md:94](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/docs/architecture/backend-and-api.md#L94)

Create a root folder, nested folder, regular file and a separate empty folder on APFS. Set a distinct custom attribute `org.example.tfb.test` and a binary plist in `com.apple.metadata:_kMDItemUserTags` on each. Read the values back, decode the tag list and confirm the destination can store both attributes by writing to a separate control directory. Transfer without another writer. Compare the source and destination directly.

| Destination from host APFS | Move of populated or empty folder | Copy of populated folder |
|---|---|---|
| Same APFS volume | 200, directory attributes retained | 200, directory attributes missing. Source retained |
| Separate APFS volume | 200, source removed, directory attributes missing | 200, directory attributes missing. Source retained |
| HFSX or FAT32 | Same loss as separate APFS | Same omission as separate APFS |
| exFAT in this configuration | 409, source retained, publication unsupported | 409, source retained, no published tree |

In the successful transfers the regular member retained both tested attributes. The **Chrome** picker also moved an idle folder to the second APFS volume with HTTP 200. The source disappeared. The destination folder lost its tag, while the member retained its tag and exact bytes. The same-volume picker control kept both tags. The fixture used the Finder tag storage format, without testing Finder's UI or index. Earlier HFSX tests also preserved a regular-file resource fork and demonstrated loss of a custom attribute that was the only payload of an empty directory.

**Scope.** The directory creation path restores times where possible but lacks equivalent verification of directory attributes before source retirement. The P0 decision concerns irreplaceable user metadata on a destructive Move. No primary file-byte loss was demonstrated here. Copy can leave an incomplete backup even on one volume. A later manual deletion would make that omission permanent. The project already excludes ACLs and ownership. Full Finder behavior and platform-managed attributes remain separate questions. Clarify the directory scope of the published preservation requirement. [upgrade-v2.2.5.md:172](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/docs/upgrade-v2.2.5.md#L172)

**Acceptance.** Inventory supported user-owned data on root, nested and empty directories. Verify actual values on the published destination before removing the corresponding source. Retain the source on failure and identify affected paths and keys. Define a visible Copy policy. Test capable destinations, unsupported destinations and same-volume controls. Avoid blindly copying system-managed attributes.

## 2. Verification, editing and recovery

### D04 · P1 · A checksum can identify the same impossible mixture

**HTTP with deliberately timed writes.** [http_api_read.py:169](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/http_api_read.py#L169) [http_api_read.py:194](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/http_api_read.py#L194) [fs.py:798](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/fs.py#L798) [fs.py:812](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/fs.py#L812)

Repeat the D02 ordered-marker test at 48 MiB. Compute independent reference digests for AA, BA, BB and AB. Launch the checksum request, then start the writer after each of the delays below. A letter pair means HTTP 200 and an exact reference digest. A 409 means `file_changed`.

| Storage | 3 ms | 7 ms | 12 ms | 18 ms | No writer |
|---|---|---|---|---|---|
| APFS | 409 | 409 | 409 | AA | AA |
| HFSX | AB | AB | AB | AB | AA |
| FAT32 | AB | AB | AB | AA | AA |
| exFAT | AB | 409 | 409 | AA | AA |

The earlier 32 MiB test found digests differing from the initial and final references. The new comparison also rules out the legitimate intermediate state BA. Timing was deliberately controlled. Each delay is a local observation, never a universal cutoff or a frequency estimate. This is a read consistency problem. No incorrect downstream modification using the mixed result was demonstrated.

**Acceptance.** Bind digest, revision and size to one stable representation or return an explicit unverified result. Exercise checksum, preview, Diff and selection consumers independently. D01 can happen even with a perfectly stable B.

### D05 · P1 · Typing after accepting a reload can be lost

**One Chrome tab, real conflict and a delayed successful response.** [preview-modal.js:164](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/static/js/preview-modal.js#L164) [preview-modal.js:176](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/static/js/preview-modal.js#L176) [preview-modal.js:184](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/static/js/preview-modal.js#L184) [preview-modal.js:509](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/static/js/preview-modal.js#L509)

Edit a file, change it externally, attempt Save, then choose Reload latest. A forwarding proxy delayed only the successful text reply. At 65 ms after the decision the direct loopback control had already removed the editor. With 250 ms and 800 ms delays, Chrome still accepted keystrokes and the test read back `draft NEW`. When the reply arrived the editor and dirty badge disappeared. The screen and disk contained the external version. The earlier 950 ms browser interception produced the same outcome.

The original draft was intentionally discarded. The lost input was typed **after** that decision. Only the added delay demonstrated a usable typing window here. A slow connection is a plausible real trigger. The failed-reload control in A10 kept the draft.

**Acceptance.** Lock editing visibly while applying a reload or preserve edits made after the decision and ask again. Check success, failure, timeout, another session, keyboard save and a second reload against both draft and disk state.

### D06 · P1 · A failed recursive Copy can leave data in a later ZIP

**Direct HTTP on APFS, deliberate overlap.** [http_api_write.py:1008](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/http_api_write.py#L1008) [fs.py:1486](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/fs.py#L1486) [fs.py:1523](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/fs.py#L1523) [fs.py:1526](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/fs.py#L1526) [archive.py:263](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/archive.py#L263)

Copy a folder containing three 32 MiB files. Once at least 1 MiB is visible in staging, rename its destination parent. Three separate cases used an external rename, external rename followed by recreating the old parent, and a second TFB client using the normal Rename API with the current parent revision. The API Rename succeeded with 200. All three Copy requests returned 403. A stationary parent allowed Copy to complete with 200.

In each failure the source still contained all three members. The moved parent contained a `.tfb-tmp-dir-…` entry with one 32 MiB file. The list API exposed it. A subsequent ZIP of the moved parent returned 200 and included that member under the temporary name. This extends the earlier single-member result. It can pollute a later export and consume space. No unrelated deletion or cross-user disclosure was established. The ordinary hidden-file display setting was not tested.

The cleanup path uses the original location and suppresses removal errors. The worker was deliberately interrupted by a real namespace change. The two-client test does not show that one tab can submit both actions concurrently.

**Acceptance.** Track ownership across parent movement, prevent conflicting in-app operations where possible and account for unrecovered temporary data. Verify listing, ZIP and recursive Copy after completion. Never remove an unverified replacement or sweep by filename prefix.

### D07 · P1 · macOS companion files can block a folder copy

**Storage-specific, static fixtures.** [test_cross_storage.py:862](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/tests/test_cross_storage.py#L862) [fs.py:1424](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/fs.py#L1424) [fs.py:1279](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/fs.py#L1279) [fs.py:1523](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/fs.py#L1523)

A locally created folder containing `c.txt` and its macOS `._c.txt` companion returned 403 while copying within FAT32. The first pass recorded errno 17 at the destination staging name for the companion. The source stayed intact and the destination was empty. Fresh flat and nested fixtures failed again on FAT32 and exFAT at the same companion name. The configured project test also failed at the FAT32 folder-copy assertion.

On FAT32, a folder populated through TFB Upload copied successfully with both names present. A single file and an empty directory also succeeded. Directory enumeration showed different orders for the locally created and uploaded fixtures. Neither order nor the exact creator of the second companion was isolated as the cause. On exFAT even simple controls could be refused at publication with 409. The companion collision and safe publication refusal are separate outcomes.

**Acceptance.** Keep both creation paths and nested controls on real mounts. Distinguish genuine companion data from literal user-created `._` names. Preserve both where supported or report a specific limitation. Keep the competing-creator test separate. Treat this as a visible compatibility failure with no demonstrated data loss.

### D08 · P2 · Hard-linked siblings cause a partial cross-volume Move

**Static folder on APFS, direct HTTP.** [fs.py:1325](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/fs.py#L1325) [fs.py:1618](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/fs.py#L1618) [fs.py:1622](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/fs.py#L1622) [backend-and-api.md:95](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/docs/architecture/backend-and-api.md#L95)

Move one folder containing two or three names for one underlying file. On a second APFS volume, HFSX and FAT32 the first source name disappeared and one or two remained. The API returned 409 with `partial_source_retained`. Every destination name had the expected bytes but a distinct inode. Changes through one destination name will no longer propagate to its former siblings.

A single ordinary member moved successfully to each of those volumes. A same-volume APFS folder Move preserved shared identity for two and three links. On the tested exFAT configuration publication was refused even with one member and all source names remained. The earlier nested case also reproduced on HFSX.

The documented Copy policy creates independent files. The actionable Move issue is the partial retirement of a static group. [backend-and-api.md:94](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/docs/architecture/backend-and-api.md#L94)

**Acceptance.** Explain the cross-volume Move policy for link sharing. Detect unsupported groups before retiring any source names. When partial completion is unavoidable, identify exactly what remains, what was duplicated and how to reconcile it. Preserve checks against real intervening edits.

### D10 · New · P2 · Separately selected links can stop a batch on one APFS volume

**One Chrome tab and independent API tests, no writer.** [fs.py:678](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/fs.py#L678) [http_api_write.py:727](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/http_api_write.py#L727) [http_api_write.py:798](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/http_api_write.py#L798) [http_api_write.py:1124](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/http_api_write.py#L1124) [http_api_write.py:1164](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/http_api_write.py#L1164) [http_api_write.py:1179](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/http_api_write.py#L1179) [picker.js:441](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/static/js/picker.js#L441) [uploads-core.js:167](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/static/js/uploads-core.js#L167)

On the same APFS volume create hard links A and B plus independent C. Select A, B and C individually in that order. This exercises the batch handler, unlike moving their containing folder in D08.

| Operation | Response and disk outcome |
|---|---|
| Move | 409. A moved, B conflicted and C was unattempted. B and C remained at source |
| Delete | 409. A removed, B failed and C was unattempted. B and C remained at source |
| Copy via API | 200, all three copied |
| Three independent files via API | 200 for each of Move, Delete and Copy on fresh fixtures |

Chrome showed one completed item and a changed-on-disk message for B in both failures. No independent writer was present. A likely explanation for D08 and D10 is a change to the shared inode's change time caused by processing A before rechecking B. The causal field was not isolated. The partial result was reported and the linked bytes survived.

**Acceptance.** Preflight identities across the batch and either support the group safely or explain the limitation before changing A. Check reverse order, other links outside the selection, unrelated later items and retry behavior. Keep per-item progress truthful and do not automatically resubmit finished items.

## 3. Disposition of the 26 earlier findings

This ledger retains the first audit results and adds the recheck boundaries. Only D01–D08 and related cases were targeted for the second pass. “Passed” means the specified witness or project control succeeded in this environment. “Bounded” records a narrower contract or remaining area of uncertainty. “Reopen” means the stated data guarantee still failed under an observed condition. The D IDs identify the exact remaining work. This table is intentionally separate from the count of new scenarios.

| Prior ID | Disposition | What the evidence supports |
|---|---|---|
| A01 | Passed | A partial 768 KiB preview plus one character with its entry token returned 409 and preserved 786,432 bytes. Chrome and full-edit API saved 786,433 bytes. An intentional full edit to empty also succeeded. |
| A02 | Passed | In four staged 2 MiB Saves, an independent in-place edit was visible before publication. Each Save returned 409 and retained the external bytes. The pre-stale control also returned 409. See residual timing limits below. |
| A03 | Passed original cases | APFS to HFSX and FAT32 retained a late child and reported partial source retention. A changed regular file remained at source with 409 and no destination. See D03, D08 and the publication boundary below. |
| A04 | Passed original case | Changing item 240 from file to directory after the first item moved yielded 239 completed and HTTP 409. The replacement tree was not moved. D09 concerns earlier UI refresh and D10 concerns linked batch entries. |
| A05 | Bounded | No competing-file overwrite was observed. Repeated-name Rename kept both and Skip kept the first on both mounts. The repository race test reached its subsequent Copy assertion and failed there, D07. |
| A06 | Passed | With Save acknowledgements delayed by 420 and 650 ms, the browser posted A then B, disk ended at B, and the editor remained open after C was typed. Fast loopback posted only A. |
| A07 | **Reopen** | Host APFS interrupted the changing archive. HFSX, FAT32 and exFAT returned completed mixed members in all three formats, D02. |
| A08 | Bounded | Strongly pinned small ranges were coherent. The tested large weak tag failed If-Match with 412. Ordinary streams still have D02. Hex warns about weak validation. |
| A09 | Passed | With the first two acknowledgements delayed 800 ms, replacing the selected directory left the replacement empty. The browser reported two uploaded and one failed. An upload lacking destination ID returned 428. |
| A10 | Bounded | After a conflict followed by a rename, failed reload preserved the editor and its dirty state. A successful but delayed reload can still discard newer input, D05. |
| A11 | Passed | Dropping a successful upload response after the server committed produced “1 outcome uncertain”. The uploaded bytes were present. |
| A12 | Passed | A valid first file and an invalid symlink destination gave HTTP 400, submitted count two, first saved and second failed. |
| A13 | Policy verified | Chrome disclosed that all descendants present at execution are included. A new nested child was removed with the root as disclosed. No frozen-tree guarantee exists. |
| A14 | Passed | A directory containing a FIFO was refused with 403. A directory containing only an excluded active upload retained an empty directory record in ZIP. |
| A15 | Passed | A downloaded U+2028 patch passed Git's independent application check against the intended bytes. An LF-substituted preimage correctly failed. The project round-trip tests also ran. |
| A16 | Bounded | Quoted download ETag as Save token returned 409, Rename without kind returned 428, and padded names were rejected with 400. One contract detail remains. The implementation places `edit_baseline_required` in `reason` alongside `code: conflict`. Document both fields for clients. [http_api_write.py:330](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/http_api_write.py#L330) The old edit-eligibility hint was not independently retested here. |
| A17 | Passed locally | The build check with pinned esbuild 0.28.2 reported the exact tagged bundle current. This is a macOS result. [build.py:356](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/scripts/build.py#L356) |
| A18 | Bounded | The earlier fixture and stationary cleanup failures did not recur in the configured run. The six-module suite still has D07. |
| C01 | **Reopen** | Stale small-file tokens now fail even on observed timestamp collisions. D01 rebinds a large coarse selection during checksum lookup. D09 rebinds even small APFS selections during refresh. |
| C02 | Passed | Standalone 48 MiB in-place writes, truncate, append and pathname replacement returned 409 without visible output. Nested mutation retries returned exact final data, including the 1 MiB truncated case. D06 concerns parent movement. |
| C03 | Passed original cases | The helper no longer resumes blindly. The project's real curl matrix using a mirrored command passed. The fallback publication race remains a source-review concern below. [uploads-core.js:6](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/static/js/uploads-core.js#L6) [test_cross_storage.py:290](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/tests/test_cross_storage.py#L290) |
| C04 | Passed original cases | While one MiB of an upload was staged, TFB Rename and Move of its parent returned 409. External rename kept partial data out of listing and ZIP. Upload returned 409 and cleanup left no entry. D06 concerns recursive Copy. |
| C05 | **Reopen** | The earlier immediate and two-second Copy checks rejected a replacement directory. After a confirmed list refresh, Chrome copied or moved the new tree without reselection, D09. D01 also copied a same-kind replacement. |
| C06 | Passed | HFSX normalization aliases were rejected in preflight. The project's both-orders regression passed. |
| C07 | Passed | Replacing a chosen empty target before submission returned 409 for Chrome Copy and Move. Source remained, both target directories empty. |
| C08 | **Reopen for directories** | Same-text and changed-text API Save, Chrome Save and regular-file copies preserved the test fork and marker. Directory attributes were lost in D03. Explicit upload Overwrite removed both as documented. Skip retained both. |

**Other retained browser controls.** The literal percent-named file changed without modifying the space-named sibling. CRLF remained intact. Identical Save shortcuts coalesced into one request. Refresh retained the nested search match. Truncated comparison disabled patch export. The last page of a sparse 4 GiB + 20 byte fixture began at `0x100000000`. These checks do not cover every historical case 01–47.

## 4. Decisions and limits that should remain explicit

- **When is a cross-volume Move committed?** In an APFS-to-HFSX test, a second writer replaced the contents of a published 64 MiB destination with 1 MiB while the source still existed. The source was still present immediately after the write. The request returned 200 and removed the source. The published file held the writer's 1 MiB. The writer deliberately modified an already visible destination. This ordering calls for a contract decision. The external writer caused the truncation. Specify whether publication transfers control to other writers immediately. If the product promises an intact copy through source removal, retain the source on detected destination drift. [fs.py:1578](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/fs.py#L1578) [fs.py:1586](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/fs.py#L1586)
- **Explicit Overwrite is destructive by design.** The new upload replaced the main data, dropped the previous fork and marker, and retained mode 0640. Make this distinction clear in the UI. Normal text Save preserved both markers in the same fixture. [http_upload.py:185](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/http_upload.py#L185) [backend-and-api.md:94](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/docs/architecture/backend-and-api.md#L94)
- **Timing gaps remain unverified.** A final hash followed by a separate replace or unlink cannot by itself establish an atomic conditional update against every external writer. The repeated A02 test passed. No residual overwrite in that interval was observed in this audit. [http_api_write.py:406](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/http_api_write.py#L406) [http_api_write.py:433](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/http_api_write.py#L433)
- **Generated curl fallback.** The command checks for a name and then uses ordinary `mv` if linking fails. Under a competing creator on a linkless local volume, there may still be a check-to-move gap. Reproduce it independently or refuse this fallback where exclusivity cannot be guaranteed. The old prefix-splicing failure was not reproduced. [uploads-core.js:6](https://github.com/JiaweiHe98/Tiny-File-Browser/blob/ea1e8d450e3d1934250458f878f4fbc30222d89c/src/tfb/static/js/uploads-core.js#L6)
- **Unverified scope.** No Linux, Windows, NTFS, SMB/NFS, physical removable drives, media removal, power-loss or storage exhaustion tests were run. Do not infer behavior from a filesystem name alone. Distinguish timestamp precision, normalization, case handling, hard links and metadata capabilities. Archive checks concern individual members. They do not establish a point-in-time snapshot of a complete tree.

## 5. Verification record and next release requirements

**Recheck environment.** macOS host APFS plus separate mounted APFS, HFSX and FAT32 sparse images and a 128 MiB exFAT disk image. The images used distinct device IDs from the host. The exFAT configuration used MBRSPUD and a separate mount check confirmed exFAT via FSKit. A partition label alone would be misleading. Larger or sparse exFAT image creation failed here. Only the mounted configuration counts. These are real filesystem drivers on virtual media. Hardware behavior was outside scope.

**Method.** Python 3.12.16 and Chrome 159.0.8154.113 driven by Playwright, plus a separate curl client. The tagged CLI served disposable roots over loopback. Tests observed requests, responses, actual file contents, attributes and directory state without replacing server functions. Large exFAT identity numbers were checked again with full-width integers. D05 artificially delayed successful responses. D02, D04 and D06 deliberately scheduled overlap. D01 and D09 staged normal path changes in a known order. D03, D07, D08 and D10 used stationary inputs. All temporary test volumes were detached.

**First-pass verification retained for context.** The following build and suite results predate the focused recheck. The full suite was not rerun for this report update. The first pass used esbuild 0.28.2 and controlled browser response timing for A06, A09, A11 and D05.

| Check | Outcome |
|---|---|
| `python3 -BP scripts/build.py --check --stats` | Exit 0. 429,989 bytes on disk, 132,502 bytes compressed and 62,000 bytes compressed shell |
| Six repository modules with APFS, HFSX and FAT32 configured | **165 run, 164 passed, one failure** in `CrossStorageAndCliTests.test_v225_wave2_cross_storage_a05_linkless_no_clobber_and_race` at the directory-copy assertion, D07 |
| Configuration control | Without mounted-volume variables, two tests lacked a distinct-device pair. Those setup failures were superseded by the configured run |
| Independent checks | Chrome UI, HTTP, filesystem comparisons, curl via repository cases, Git patch check, archive extraction and byte comparisons. The complete project verification runner and full Python Playwright suite were not run |

The configured run used sibling directories on distinct devices, `TFB_REQUIRE_MULTI_STORAGE=1`, and the three `TFB_TEST_APFS_DIR`, `TFB_TEST_HFSX_DIR` and `TFB_TEST_FAT32_DIR` variables. Use only isolated scratch volumes. The tested modules were `tests.test_fs_multipart`, `tests.test_http_api`, `tests.test_transfers_archive`, `tests.test_edge_cases_and_cli`, `tests.test_frontend_build_and_http` and `tests.test_cross_storage`.

### Required return from Dev and independent QA

1. Gate destructive operations on D01, D09 and D03. Gate export integrity on D02. Carry D04 through the same read-consistency work. If a reliable guarantee is unavailable, narrow the operation and fail visibly.
2. Preserve positive controls for all prior IDs. Add a failing regression for each D case, then provide both deterministic coverage and an unmodified-bundle witness where timing matters. Preserve exact input bytes, attribute values, object identifiers, source and destination manifests, HTTP completion state and browser decisions.
3. Verify the D06 residue is excluded from later exports. Exercise D08 and D10 separately. Separate D07 from the competing-creator regression in test reporting. Record platform sidecar behavior and keep both ordinary and companion-bearing fixtures. Do not count missing volumes as successful coverage.
4. Return candidate commit, bundle digest, full verification receipt, per-ID evidence, actual filesystem capabilities and remaining limitations. Confirm modular and bundled parity. Keep recovery instructions explicit when part of a Move has already completed.
