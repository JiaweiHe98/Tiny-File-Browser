# Structured Defect Report

- **Defect ID:** `<DEF-vX.Y.Z-01>`
- **Severity:** `<P0-Critical | P1-High | P2-Medium | P3-Low>`
- **Tested `dev` SHA:** `<dev_sha>`
- **Failing Regression Test Commit (`test` branch):** `<test_repro_sha>`
- **Exact Dotted Test Path:** `<tests.test_module.TestClass.test_method>`
- **Affected Contract / Spec:** `<file, route, CLI flag, or UI invariant>`

## Read-Only Reproduction Command (Run on `dev`)

```bash
python3 -BP scripts/verify.py --run-from-ref test --test <tests.test_module.TestClass.test_method>
```

## Expected Behavior

`<Describe the contract or invariant expected by the specification.>`

## Actual Behavior

`<Describe the observed failure and attach concise assertion/stderr output.>`

## Boundary Reminder

Do **not** modify `src/tfb/` or `file_browser.py` on `test`. Hand this report back to the Dev Conversation on `dev` to fix and push `origin/dev`, then resync `test` via `git merge --no-edit dev`.
