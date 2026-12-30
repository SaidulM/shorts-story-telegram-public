# Islamic Telegram Automation

**Source-backed reminders, quizzes, supplications and social-media updates on Telegram.** A lightweight Python application using GitHub Actions, official public content APIs and the Telegram Bot API.

> **Deployment is opt-in.** Scheduled publishing, maintenance and all Meta integrations are disabled until their corresponding repository variables are explicitly enabled.

## Features

| Capability | Implementation |
| --- | --- |
| YouTube updates | Channel RSS, video thumbnail, exact video button |
| Facebook Page updates | Optional official Graph API; published native photos/videos and supported Reels |
| Instagram updates | Optional official Graph API; linked professional account photos, videos and Reels |
| Daily Islamic content | Reviewed trilingual reminders, factual quizzes, Quran dua, Nasihat |
| Dynamic research | QuranEnc and Sahih-only HadeethEnc, bounded requests, verified source attribution |
| Reliability | Independent fallback, retry-after cooldowns, HMAC deduplication, guarded recovery |
| Operations | Read-only credential preflight, offline regression tests, scheduled maintainer |

Media updates contain a source-specific clickable button and a photo/thumbnail when the provider supplies a suitable image. Video playback always opens the original platform; the application does not download or reupload video/audio. A definitive thumbnail rejection falls back to text and the direct link. Posts on different platforms are tracked independently; the application does not guess that two captions represent the same video. Carousel posts without an approved image preview use their original link.

## Schedule

All daily text slots use India Standard Time.

| Time | Content |
| --- | --- |
| Every 30 minutes | YouTube RSS and enabled social sources |
| 09:00, 14:00 | Islamic reminders |
| 11:30, 17:30 | Quizzes |
| 19:00 | Quran dua: Arabic, transliteration, English → Hindi → Bengali |
| 20:00 | Nasihat |
| Every three hours, minute 17 UTC | Independent maintenance check |

Current-day published YouTube metadata is a topic hint, not religious evidence. Friday is recognized in IST. Religious facts and quiz answers come from qualifying sources; Ramadan/Eid dates are not inferred without verified local evidence. If a provider fails, reviewed fallbacks are used rather than invented claims.

## Architecture

```mermaid
flowchart LR
    S[GitHub Actions] --> Y[YouTube RSS]
    S --> M[Optional Meta Graph API]
    S --> R[Verified religious sources]
    Y --> D[Redacted HMAC deduplication]
    M --> D
    R --> D
    D --> T[Telegram Bot API]
    W[Guarded watchdog] --> S
```

Python standard library only; no runtime AI service or paid API is required. Public GitHub repositories using standard hosted runners have free Actions compute under GitHub's terms. Platform/API quotas, approval, availability and scheduler timing still apply.

## Configure repository secrets

In **Settings → Secrets and variables → Actions → Secrets**, add the following values. Never place credentials in code, issues, logs or repository variables.

| Secret | Required | Purpose |
| --- | --- | --- |
| `TELEGRAM_BOT_TOKEN` | Yes | Bot token |
| `TELEGRAM_CHAT_ID` | Yes | Authorized Telegram channel |
| `YOUTUBE_CHANNEL_ID` | Yes | YouTube channel ID |
| `STATE_HASH_KEY` | Yes | Stable cryptographically random 32-byte key encoded as 64 hex characters |
| `META_PAGE_ID` | Meta only | Owned Facebook Page ID |
| `META_PAGE_ACCESS_TOKEN` | Meta only | Authorized Page access token |
| `META_IG_USER_ID` | Instagram only | Linked Instagram professional account ID |
| `META_IG_USER_ACCESS_TOKEN` | Instagram only | Authorized Facebook User access token for Instagram API with Facebook Login |

Use a trusted local cryptographic random generator or password manager for the state key. Keep it securely backed up and unchanged; the public identity fingerprint detects accidental key rotation. The Telegram bot must be an administrator of the target channel with permission to post.

## Read-only credential validation

In **Actions → Credential preflight (read-only) → Run workflow**, select the main branch. Leave Meta checks unchecked unless the Meta app and permissions are ready and all account restrictions have been resolved.

The preflight performs Telegram `getMe`, `getChat` and `getChatMember` reads, confirms YouTube RSS channel identity and validates the hash-key format. Optional Meta checks query the owned Page and linked professional media endpoints. It reports PASS/FAIL/SKIPPED, including the precise failed Telegram read stage, safe HTTP status and format/permission/network/XML/identity categories, without displaying IDs, tokens, API responses or message bodies. It cannot send messages or commit state. A root YouTube Atom channel identity may omit the UC prefix; video entries must still use the complete configured channel ID. Publishing does not need to be enabled for this check.

## Optional Meta integration

A Meta developer account and appropriately configured Meta app are required. For Facebook, use an authorized Page access token with `pages_read_engagement`; `pages_show_list` is typically used in the official account/Page selection flow. The Page may require additional Meta review/feature access. For Instagram API with Facebook Login, connect a professional Business/Creator account to a Facebook Page and use a Facebook User token with `instagram_basic` plus `pages_read_engagement` or `pages_show_list`. Some Business Manager role setups also require `business_management` or another officially documented dependency. Request only the read permissions appropriate to the application; no publishing, messaging, advertising or comment-management permission is needed by this implementation.

Use official token issuance and app-permission flows; access can expire, be revoked, or be limited by Meta. App review, Advanced Access or Business Verification may be necessary depending on app mode, roles and accounts. No separate paid Meta API service is used, but eligibility and approval are not guaranteed. Do not enable while a Page/account is restricted and do not attempt to circumvent a restriction. If a provider rejects access, the integration pauses and other features continue.

Supported Graph API version: **v27.0**. Facebook uses the owned Page's `published_posts` edge, and the optional Reels reader uses the Reels Publishing guide's documented `video_reels` GET endpoint. Meta's current reference inconsistently describes Reel reading as unsupported; enable that lane only if its preflight succeeds. Only records with a qualifying original timestamp and valid direct permalink are mirrored. Instagram uses the linked professional account's `media` edge. Stories, unpublished/private media, unknown access states, expired posts and unsupported fields may not be available. A bounded latest-page read is used; no full archive crawling or unlimited backlog promise.

### Repository variables

All switches default to OFF when absent. Set **Settings → Secrets and variables → Actions → Variables** only when ready.

| Variable | Value |
| --- | --- |
| `CUTOVER_UTC` | Actual UTC start time, ISO 8601 ending in Z |
| `MIGRATION_ENABLED` | `1` only during dedup bootstrap |
| `BOT_ENABLED` | `1` for scheduled delivery |
| `WATCHDOG_ENABLED` | `1` for independent maintenance |
| `META_CUTOVER_UTC` | Default UTC start time for Meta mirroring |
| `META_FB_CUTOVER_UTC`, `META_REELS_CUTOVER_UTC`, `META_IG_CUTOVER_UTC` | Optional per-lane UTC activation times overriding the default |
| `META_FACEBOOK_ENABLED` | `1` for Facebook Page post mirroring |
| `META_FACEBOOK_REELS_ENABLED` | `1` for the separately verified Facebook Reels lane |
| `META_INSTAGRAM_ENABLED` | `1` for Instagram professional media |

Run preflight before enabling a lane. Set `META_CUTOVER_UTC` to its actual activation time, not an earlier date; older items are not replayed. If enabling a later lane, set its individual cutoff so the previously active lane keeps its own start time. Only public material from authorized owned accounts should be mirrored.

## Activate delivery

1. Configure secrets and pass the read-only preflight. Leave delivery OFF.
2. If replacing an existing deployment, stop its delivery and maintenance schedules and allow running jobs to finish. Never operate two complete publishers targeting the same channel simultaneously. Reconcile uncertain sends first.
3. Set `CUTOVER_UTC` to the actual cutover. Keep `BOT_ENABLED` OFF; set `MIGRATION_ENABLED=1` and dispatch **Public Islamic Telegram — Delivery** with `dry_run=0` and `bootstrap_only=1`. This initializes redacted identity/state using the visible RSS feed without Telegram credentials or sending any messages. Verify the successful checkpoint.
4. Alternatively, generate redacted dedup state from a quiesced prior deployment offline via `python3 -B scripts/migrate_state.py --source PRIVATE_STATE_DIR --output NEW_REDACTED_DIR`. Run with the same securely configured state key in the local environment. Inspect the generated files and commit only the redacted `state/*.json`; never stage the raw private inputs.
5. Unset `MIGRATION_ENABLED`, then enable `BOT_ENABLED` and optionally `WATCHDOG_ENABLED`. Allow the next scheduled run. To stop, unset both and wait for running jobs to settle.

Pre-cutover YouTube videos and daily slots are skipped. The private/offline image queue is not part of this public deployment; preserve any confidential scheduled assets in an isolated private image-only workflow.

## Privacy and delivery safety

Public state stores keyed HMAC identifiers, approved public religious source identifiers, date/slot, status, retry counters and rate-limit timestamps. It contains no raw platform IDs, message IDs, media URLs, titles, captions, secret values or unpublished queue. Workflow logs suppress API response bodies and outgoing payloads. Repository identity and operational timing remain publicly visible. For confidential activity, use private runtime/state.

Source outages are isolated. Meta rate-limit and permission errors pause that integration rather than scraping or retrying aggressively. Ambiguous Telegram responses are terminal `UNCERTAIN` records and are never blindly resent. No system can guarantee exactly-once if a runner crashes after a send but before state is committed. The watchdog may recover a confirmed safe pre-send failure or a missed schedule following a confirmed checkpoint, at most once per rolling 24 hours; it never changes application code or automatically fixes authorization.

## Development

```sh
python3 -B -m unittest discover -s tests -v
```

All regression tests are offline and use mocked APIs. Manual dry-run defaults to `dry_run=1`; production credentials and ledger writes are withheld. Workflows check out trusted main, pin the checkout action to a verified upstream revision, and have no untrusted pull-request triggers. The watchdog only uses same-repository GitHub permissions and guarded workflow dispatch.

## Official documentation

- [Telegram Bot API](https://core.telegram.org/bots/api)
- [Meta Page published posts](https://developers.facebook.com/docs/graph-api/reference/page/published_posts/)
- [Meta Reels Publishing guide – Get a List of Reels](https://developers.facebook.com/docs/video-api/guides/reels-publishing/)
- [Meta Instagram with Facebook Login](https://developers.facebook.com/docs/instagram-platform/instagram-api-with-facebook-login/)
- [Meta Instagram Media fields](https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-media/)
- [Meta IG User media edge](https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/media/)
- [QuranEnc API terms](https://quranenc.com/en/home/api/terms), [HadeethEnc API documentation](https://hadeethenc.com/en/api-docs)
- [GitHub Actions billing](https://docs.github.com/en/actions/concepts/billing-and-usage), [secure workflows](https://docs.github.com/en/actions/reference/security/secure-use)

Religious translations are attributed to their providers and editions. Platform terms and content rights apply. Scheduled GitHub workflows can be delayed or dropped, and the watchdog shares the GitHub failure domain; service availability and timely delivery cannot be guaranteed.
