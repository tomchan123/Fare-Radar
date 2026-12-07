# Live setup and updates from the terminal

Accepted 7 December 2026.

Use a host-side Python wizard and the existing Compose files for live setup. The wizard can run before the application image or database exists. It delegates password creation to the existing owner bootstrap and saves the API key in the same private file used by manual deployments.

Keep the existing live Compose project and PostgreSQL volume when rebuilding the checked-out source. Store port, platform, origin, and secret directory in a private local settings file for updates. Read the API container’s port and secret mount when adopting a manual installation. If a live volume exists, require its original database credentials before starting it.

Change the worker’s Compose label when the key file changes so Docker refreshes the bind mount even when the application image is unchanged. Reuse the existing password files, owner and key during an ordinary update. Serialize wizard runs to prevent overlapping updates. Check SerpApi credentials through the application’s normal first-search account check.
