# SHA-Bound Test Evidence Report

- **Base SHA (`origin/main`):** `<base_sha>`
- **Tested `dev` SHA:** `<dev_sha>`
- **Resulting `test` SHA:** `<test_sha>`
- **Test Count Before -> After:** `<before> -> <after>` (net delta: `<+N>`)
- **Result:** `PASS` / `FAIL` (`<0>` skipped, `<0>` failures, `<0>` errors)
- **Waivers Referenced (`docs/waivers.json`):** `<None or WAIVER-vX.Y.Z-NN>`

## Verification Command & Receipt Summary

```bash
python3 -BP scripts/verify.py --full --mode test-diff --base origin/dev --receipt <receipt_path>
```

- **Exact AST test-ID set inclusion:** `<PASS>` (zero duplicate definitions)
- **Playwright real-browser E2E executed:** `<YES>` (zero console/page errors, zero unexpected native dialogs, zero non-loopback requests)
- **`node --check` (sources + compiled JS):** `<PASS>`
- **Guardrails & `test-diff` integrity audit:** `<PASS>`
- **JSON receipt path / digest:** `<path or summary>`

## Traceability Matrix Summary

*(Attach or link completed [Traceability Matrix](./traceability-matrix.md).)*

## Defects Found & Verified Fixed

- `<None — or list Defect IDs, test_repro_sha, and fix dev_sha verified green>`

## SHA-Binding Invalidation Notice

Any subsequent commit on `dev` touching `src/tfb/**` (excl. `AGENTS.md`), `file_browser.py`, `VERSION`, `scripts/**`, `package*.json`, `docs/architecture/budgets.json`, `docs/waivers.json`, `.agents/**`, or `.github/**` invalidates this report and requires re-syncing `test` and re-running verification.
