# FareRadar agent instructions

- Make a [Conventional Commit](https://www.conventionalcommits.org/en/v1.0.0/) after completing and verifying each set of changes. Stage only changes that belong to the task.
- Update `docs/status.md` with the current state and the latest changes. Replace the previous update and leave older entries in Git history.
- Record project decisions separately in `docs/adr/`. For each significant decision, document the context, choice, rationale, and consequences.
- Write or update tests for new behaviour and bug fixes. Run the relevant tests before committing and record any verification that could not be completed in `docs/status.md`.
- Use the repository-local public Git identity. Inspect staged files for credentials, local configuration, personal contact details, private paths, and backups before committing.
- Switch to a new feat/xxxx when working on a new feature.
