# FareRadar runbook

## Install and start

On the Intel 4-core, 8 GB Mac, begin with a Docker VM capped at 2 vCPU and 4 GiB RAM. Use the Intel build for a supported macOS version, or a supported Linux VM or native development setup if the target Mac cannot run a supported release. Keep approximately 768 MiB available inside the VM and at least 20 GiB free on the host. The Compose defaults use 640 MiB for PostgreSQL, 320 MiB for the API, 128 MiB for the scheduler and 512 MiB for the general worker. Check `docker stats`, Activity Monitor memory pressure, swap and disk free space during the first week. [Docker Desktop Mac requirements](https://docs.docker.com/desktop/setup/install/mac-install)

Run `make demo`, bootstrap the owner, then optionally run `make seed`. Compose restarts long-running processes once Docker starts. Start Docker after login or reboot, check `docker compose ps`, and confirm `/ready`. Set macOS energy options while plugged in if the machine should collect overnight. Closing the lid can suspend it. On wake, a scheduler tick coalesces missed slots and checks quotas before work resumes.

Use the exact configured `APP_BASE_URL` in the browser. Local HTTP uses an HttpOnly SameSite cookie. HTTPS origins also get a Secure cookie. For private remote access, provision an authenticated private VPN and HTTPS reverse proxy, then configure the HTTPS origin and limit access to that network. Keep PostgreSQL, the worker and Mailpit private. Mailpit is a development test relay.

## Inspect collection and delivery

Use Operations for queued jobs, terminal states, search budgets, database usage and recent provider errors. Review watch coverage and the last successful fetch before relying on an alert. A failed query preserves the previous successful offer with a stale marker. For manual refresh or replay, the same target cooldown and daily quota apply. Resuming a provider after explicit denial requires owner review of the cause and terms.

In **Operations → Providers**, set a fetch interval in whole hours and save it on the provider’s row. SerpApi accepts 24 hours or longer for both one-way and return trips. Clear the value and save to restore Auto, which uses the departure-based schedule and checks SerpApi return trips every 48 hours. Scheduling can add up to three minutes of jitter. Quotas, backoff and pauses may delay collection.

The scheduler checks about once per minute. Expired and paused watches are ineligible, and jobs check eligibility again before collection. The database storage warning starts at 70% of the configured budget and new collection attempts pause at 90%. Check filesystem usage separately. Reduce collection volume or move the data volume to larger storage as appropriate. Audit retained data and backups before removing them.

The outbox distinguishes queued, retry, expired, failed, suppressed and accepted messages. Accepted means the relay acknowledged the message. SMTP timeouts or an acknowledgement lost during a crash can create duplicate messages. Delivery keeps the same Message-ID across attempts, and queued messages expire after 24 hours. In demo, blank `DEMO_RECIPIENT` records the alert with a suppressed delivery status. The default Compose network supports a private SMTP relay. An external relay requires intentional network and secret configuration. Use STARTTLS and verify the sender and domain configuration for external delivery.

For connection failures, check the database and API readiness, Docker disk space and container logs. Restore the database connection and allow the scheduler to recover stale jobs. Avoid manually queuing a replacement while the original job is eligible to retry.

## Encrypted backups and restore

Install [age](https://github.com/FiloSottile/age) and create a key. Keep the private identity separately from the backup files. Supply the public recipient and a mounted off-device destination with restricted access. Configure a daily invocation of `make backup` in the host scheduler after verifying the mount and identity handling. The script streams a custom-format PostgreSQL dump through age using a read-only database role and creates a SHA-256 sidecar.

```sh
BACKUP_DIR=/Volumes/Backups/FareRadar BACKUP_RECIPIENT=age1... make backup
BACKUP_FILE=/Volumes/Backups/FareRadar/fareradar-....dump.age \
  BACKUP_IDENTITY=/path/to/off-device-restore-key make restore-test
```

Run the restore test monthly. It verifies the checksum, restores into a fresh scratch database, checks counts and the migration version, and expires old queued deliveries. The running application stays on its original database. On actual host loss, provision a fresh supported host and PostgreSQL instance, restore to the saved schema version with application processes stopped, reconcile pending sends and stale jobs, and verify counts and readiness before enabling workers. The target recovery point is 24 hours and recovery time is 2–4 hours, conditional on a current off-device backup, the key and access to the replacement host.

For credential rotation, schedule downtime, change the database role password in PostgreSQL, update the matching file in `.secrets/`, and recreate dependent containers. Keep credentials out of command arguments and shell history. Take a verified backup before changing database versions or applying a migration with significant data changes. Restore a compatible backup for schema rollback.

## Repeat the capacity check

Migrate a new empty PostgreSQL database named with the `_test` suffix, set `DATABASE_URL`, and run `PYTHONPATH=backend uv run --locked python backend/tests/benchmark.py`. It creates 20 exact targets and a second synthetic fixture provider, processes 40 searches, and reports API latency, queue wait, database growth and peak Python RSS. Capture `docker stats`, VM allocation, swap and thermals during a separate Compose run on the target Intel Mac, including a sleep/wake cycle.

## Resend email delivery

1. Verify your sending domain in Resend and create a sending-only API key for it. [Resend domains](https://resend.com/docs/dashboard/domains/introduction) · [Resend API keys](https://resend.com/docs/dashboard/api-keys/introduction)
2. On an existing live installation, run `make live-update` to enable the web settings mount. New installations started with `make live` already include it.
3. Sign in as the installation owner. In **Notifications → Email delivery**, enter the verified sender email and the API key, then select **Save Resend settings**. To rotate the key, save a replacement from the same page. Leave the key field blank to keep the saved key when changing only the sender.

The worker reads changes before its next delivery attempt. **Disable Resend** removes the web-managed key and disables Resend even if a server-managed key is still present. The web configuration lives in the private `email-settings` directory under the live secrets directory. Keep any copy of that directory in protected secret storage. PostgreSQL backups do not include it.

For a manual Compose installation, create the `email-settings` directory under the deployment’s secrets directory with mode 0700 and include `-f compose.email-settings.yml` in the live Compose command. Existing server-managed Resend setups can continue using `compose.resend.yml` or the worker’s `EMAIL_PROVIDER=resend`, `RESEND_FROM` and `RESEND_API_KEY_FILE` settings. A web-saved configuration takes precedence.

The Notifications page records acceptance by Resend. Failed entries show an HTTP status where available. FareRadar reuses a delivery key and original sender on retries and honors the provider’s rate-limit delay. Demo alerts use local SMTP. [Resend idempotency keys](https://resend.com/docs/dashboard/emails/idempotency-keys)

### Daily price emails

Select **Daily price emails** when creating or editing a watch. FareRadar queues one update per watch on each day a fresh matching quote is collected, even when the fare is unchanged. The owner’s time zone determines the collection day and the watch’s quiet hours determine the earliest delivery time. An update can show a price with unverified fees or an outbound-only quote with a clear label. Verified fare-change alerts have their own rules and can also send that day.

### Missing email

Start with **Notifications → Delivery history**. If it is empty, check that the watch has **Daily price emails** selected and that the watch has a fresh matching result. Cached searches, stale results, and filters can leave a watch without an eligible quote. SerpApi quotes with unverified fees can trigger a daily email. Verified target and fare-change alerts require a complete itinerary and verified fees.

On the live Docker host, inspect the worker logs using the same Compose project as the live wizard.

```sh
docker compose -p fareradar-real logs --since 24h worker
```

Look for `notification_worker_started` to see the transport at startup. `notification_evaluation_skipped` reports cached or failed searches, and `notification_skipped` or `verified_alert_skipped` explains why a watch did not get an alert. `notification_outbox_created` records the scheduled send time. `notification_delivery` records the relay outcome, attempt number, response code when available, and the next attempt time for retries. If delivery is `accepted` and the email is missing, check the sending provider’s delivery activity and the recipient’s spam folder.

## SerpApi live setup

Use the API key from an active SerpApi Free account. FareRadar checks the account plan and available quota before searching. [SerpApi account API](https://serpapi.com/account-api) · [SerpApi pricing](https://serpapi.com/pricing)

### Setup and updates with the terminal wizard

Start Docker and run `make live` from the repository. The wizard uses Python 3.10+ on macOS or Linux. On first setup, accept port 8081 or pick a free port, enter the SerpApi Free account key at the hidden prompt, then enter your owner email and password. The wizard prints the portal address after Compose is ready. FareRadar checks the key and account when the first watch runs.

Run `make live-update` after updating the checked-out source. This rebuilds the live containers and runs migrations using the same database volume. It keeps the existing owner and key. Use the **Change port or SerpApi key** option in `make live` to make changes. Enter a blank key to keep the saved one.

The wizard uses the existing `fareradar-real` Compose project name and can recover the port and secret directory from an existing live API container. It remembers the selected settings in `.secrets/live-config.json`. If a live database volume exists and its password files are missing, restore those files or point `FARE_SECRETS_DIR` to the original directory before continuing. Back up the live database before applying significant migrations.

### Manual setup

Set these non-secret variables for every process in a separate real deployment:

```sh
export FARERADAR_MODE=real SERPAPI_ENABLED=1 SERPAPI_FIXTURE=0
```

For Compose, use a separate project name and volume, create the database secrets, and put the key in the ignored `.secrets/serpapi_key` file with mode 0600. The additional Compose file mounts the key in the worker and connects that process to the outbound network. The adapter uses the documented HTTPS host and endpoints. Set a different `APP_BASE_URL` and `FARE_PORT` if the demo also runs locally.

```sh
make configure
export FARE_UID="$(id -u)" FARE_GID="$(id -g)"
docker compose -p fareradar-real -f compose.yml -f compose.serpapi.yml up -d --build
docker compose -p fareradar-real -f compose.yml -f compose.serpapi.yml \
  exec api python -m app.cli bootstrap owner@example.test
```

For native worker development, pass `SERPAPI_KEY_FILE` or `SERPAPI_KEY` to the worker process. Start with two one-way watches and one return watch. Each search, including a return lookup, first checks the Account API and reserves a local attempt. Daily watch preferences are subject to the account renewal window and the separate manual allowance. A scheduled return search records outbound quotes as partial. A manual refresh can resolve one candidate’s return leg when the budget allows.

Operations shows account quota and estimated credits remaining after local reservations. A quoted price may omit seller and fee details. Such quotes are visible in history and do not drive verified fare-change emails. Start with one live watch and compare the itinerary, passenger count, cabin, currency and price with the provider display before relying on real quotes.
