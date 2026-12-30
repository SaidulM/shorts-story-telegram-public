# Public Islamic Telegram Automation

A standalone, zero-dependency Python/GitHub Actions implementation for verified Islamic reminders and YouTube updates. **Delivery is OFF by default.** This repository is a clean implementation snapshot, not a deployment or historical mirror. No personal account identifiers, production credentials, old message history, private image queue, media, or logs are included.

## Features

- Checks the configured YouTube channel RSS every 30 minutes; publishes only new videos after the explicit cutover time, with a link/thumbnail and safe photo-to-text fallback.
- India time: 09:00 and 14:00 reviewed reminders, 11:30 and 17:30 quiz, 19:00 Quran dua (Arabic + Roman transliteration + EN/HI/BN meanings), 20:00 Nasihat.
- Uses today's published video only as a topic hint; Friday is recognized in India time. Does not infer Ramadan/Eid dates without verified local evidence.
- Fetches official QuranEnc translations with full source attribution; Sahih-only HadeethEnc verification limits Hadith to Bukhari/Muslim. Text falls back to the independent provider, then a reviewed generic bank. Quran dua and quiz have reviewed offline fallbacks. No runtime LLM or invented religious interpretation.
- Bounded API requests, provider cooldowns, Telegram Retry-After handling, and no automatic resend after uncertain delivery.
- Independent GitHub-only watchdog checks every three hours at minute 17, or after a failed scheduled delivery; at most one guarded normal recovery per rolling 24h. It never blindly resends messages, rewrites arbitrary code, re-enables a disabled workflow, or uses a paid AI service.

The private image queue and any cross-platform mirrors are deliberately excluded. Do not put unpublished content, old production assets or raw state into a public repository. An image-only private service could be designed separately with explicit approval; do not keep two full delivery bots running.

## Privacy and public state

Configure the four repository **Actions secrets**, not visible repository variables, workflow source, chat messages or command history:

- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_CHAT_ID`
- `YOUTUBE_CHANNEL_ID` (the actual YouTube channel ID)
- `STATE_HASH_KEY` (a new random 32-byte key encoded as 64 hex characters; keep it unchanged and store it securely)

Use a trusted local password manager or local cryptographic random generator for the hash key. Never paste these values into an issue, README, code, or chat. GitHub Actions secrets are injected only when needed; dry runs have no production credentials and logs suppress payloads. The maintainer does not receive Telegram secrets.

Public YouTube dedup records contain only keyed HMAC identifiers, status and bounded retry metadata. The identity file contains a keyed fingerprint to refuse accidental key changes. The daily ledger contains ISO date/slot, public religious source ID, source provider and status/retry metadata only. It never stores Telegram message IDs, raw video IDs, titles, descriptions, personal URLs, or raw error messages. Rate-limit files contain only timestamps and permitted source hosts. **Activity times, public religious source selections, status and GitHub repository ownership are still public after publication.** For confidential activity, keep runtime/state private rather than using public Actions.

## Activation (separate, explicit owner approval)

Publishing the source does not activate delivery. Repository Actions variables `BOT_ENABLED`, `WATCHDOG_ENABLED`, and `MIGRATION_ENABLED` default to absent, which is OFF. `CUTOVER_UTC` must be the actual UTC cutover timestamp in ISO 8601 format (e.g. a timestamp ending in Z). Dates used in unit tests are synthetic.

1. Keep this repository disabled; verify the code and offline tests. Configure the secret values privately, but do not dispatch production jobs.
2. At the approved cutover, disable both delivery and maintenance in the predecessor system and let any running delivery complete. Do not activate this system while the predecessor can still post. Reconcile unknown deliveries against the original channel; neither system guarantees exactly-once after a crash before the ledger commit.
3. Only after the old sender has stopped, set `CUTOVER_UTC` to that UTC time. For a fresh start, keep `BOT_ENABLED` off and set `MIGRATION_ENABLED=1`. Manually dispatch delivery with `dry_run=0`, `bootstrap_only=1`. This marks currently visible RSS items without sending a message, initializes the key identity and creates the redacted state. It never sends to Telegram. Verify successful ledger persistence. This intentionally prevents old-video backfill and skips daily slots earlier than cutover; older source-topic rotation may begin fresh.
4. Optionally migrate the **dedup metadata only** instead of bootstrap: export the original state into a private, separate workspace after the old workflow is quiesced. With the same `STATE_HASH_KEY` available locally via a secure environment, use `python3 -B scripts/migrate_state.py --source PRIVATE_STATE_DIR --output NEW_REDACTED_DIR`. It reads the private inputs but writes only allowlisted redacted records: HMAC video IDs, terminal/retry status, public source IDs, cooldowns and identity. No image queue migration. Review the output and commit only the generated redacted JSON under `state/` in this repository; never stage the private input. If validation refuses data, resolve it privately, do not weaken the schema.
5. Unset `MIGRATION_ENABLED`. After the owner approves activation, set `BOT_ENABLED=1` and `WATCHDOG_ENABLED=1`. Let the next natural scheduled run occur. Do not trigger a live job simply for testing. To stop, unset both variables and wait for any ongoing delivery to finish.

If the key is lost or changed, delivery refuses to proceed until the identity/ledger is reconciled. Do not clear the state files. A previous uncertain remote delivery is treated as consumed rather than risking a duplicate. No historical YouTube backlog or pre-cutover daily text slots are automatically republished.

## Testing and security

```
python3 -B -m unittest discover -s tests -v
```

Tests are offline and mock HTTP and Telegram. A manual dry run defaults to `dry_run=1`; it suppresses outgoing messages, state writes and production credentials, and can use generic fallback content. All execution checks out trusted main; no pull request workflows, fork artifacts, or untrusted code with secrets. Actions checkout is pinned to a verified upstream full commit SHA. Keep main and workflow code restricted to trusted writers. Public GitHub workflow logs are visible, so do not add debug dumps or secrets to logs. The watchdog uses only same-repository Actions write/contents read and guarded workflow dispatch.

Standard GitHub-hosted runners in public repositories are free under GitHub's usage terms; private staging consumes account allowance. GitHub's scheduler can delay/drop runs, and the watchdog shares its failure domain. External service outages, revoked credentials, quotas and arbitrary bugs still require review. No claims of guaranteed publication or unlimited sources.

Source providers: [QuranEnc API terms](https://quranenc.com/en/home/api/terms), [HadeethEnc API documentation](https://hadeethenc.com/en/api-docs). Religious reference links and edition attribution are preserved. Official GitHub docs: [Actions billing](https://docs.github.com/en/actions/concepts/billing-and-usage), [secure workflows](https://docs.github.com/en/actions/reference/security/secure-use), [scheduler and event behavior](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows).
