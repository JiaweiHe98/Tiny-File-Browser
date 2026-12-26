# Agent Guidelines

## Git Commit Identity (Mandatory)

Never create commits using a container or system default Git identity such as `Antigravity <noreply@github.com>` or any generic `noreply@github.com` address. On GitHub, `noreply@github.com` resolves to GitHub's `web-flow` account, making it difficult to track who authored and authorized a commit.

Do **not** hardcode any specific person's name or email in repository config or scripts. Always resolve the Git identity dynamically from the active developer's environment or currently signed-in GitHub account.

Before running `git commit` in a fresh environment or session:

1. If GitHub CLI (`gh`) is available, run `gh auth status` first so any container-managed GitHub integration syncs the signed-in account's Git identity into user-level config.
2. Check the effective Git identity and its source:
   ```bash
   git config --show-origin user.name
   git config --show-origin user.email
   ```
3. If `user.email` is already configured to a real developer address (not unset, not `noreply@github.com`, and `user.name` is not `Antigravity`), keep it as-is.
4. Otherwise (if `user.name`/`user.email` is unset or falls back to a container/system default such as `/etc/gitconfig` with `Antigravity` or `noreply@github.com`):
   - Derive the identity dynamically from the currently signed-in GitHub account and set it in repo-local Git config:
     ```bash
     git config user.name "$(gh api user --jq 'if (.name // "") != "" then .name else .login end')"
     git config user.email "$(gh api user --jq '"\(.id)+\(.login)@users.noreply.github.com"')"
     ```
   - If `gh` is not authenticated or cannot resolve the account, stop and ask the user for the `user.name` and `user.email` to use before committing.
5. After committing, verify the latest commit identity before pushing:
   ```bash
   git log -1 --format="%an <%ae> | %cn <%ce>"
   ```

## Branch & PR Workflow

- Push changes to the `dev` branch (or a feature branch) and open a Pull Request into `main` rather than pushing directly to `main`, unless the user explicitly asks otherwise.

## Release Screenshots (Mandatory on Version Changes)

- Whenever the project version changes (e.g., updating `VERSION` / `src/tfb/config.py`), regenerate **all** UI screenshots referenced in `README.md` (`docs/screenshots/*.png`, currently `main-view.png`, `bulk-and-actions.png`, `shortcuts-modal.png`, and `dark-mode.png`) against the rebuilt `vX.Y.Z` bundle so every screenshot matches the new version badge and current UI.
