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
| Engagement | Optional one-time welcome with official profile buttons, non-disruptive pin check, weekly verified recap |
| Dynamic research | QuranEnc and Sahih-only HadeethEnc, bounded requests, verified source attribution |
| Reliability | Independent fallback, retry-after cooldowns, HMAC deduplication, guarded recovery |
| Operations | Read-only credential preflight, offline regression tests, scheduled maintainer |

Media updates contain exact original-platform buttons and a photo/thumbnail when available. Video playback opens the original platform; video/audio is never downloaded or reuploaded. A definitive thumbnail rejection falls back to a text announcement. Confidently matching cross-platform publications are collected into one Telegram message; unrelated or ambiguous content remains separate. Carousel posts without an approved image preview use their original link.

## Schedule

All daily text slots use India Standard Time.

| Time | Content |
| --- | --- |
| Every 30 minutes | YouTube RSS and enabled social sources |
| 09:00, 14:00 | Islamic reminders |
| 11:30, 17:30 | Quizzes |
| 19:00 | Quran dua: Arabic, transliteration, English → Hindi → Bengali |
| 20:00 | Nasihat |
| Sunday 18:00 | Optional weekly confirmed-source recap |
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
| `YOUTUBE_PROFILE_URL` | Welcome optional | Explicit public channel URL; defaults to the configured YouTube channel |
| `FACEBOOK_PROFILE_URL` | Welcome optional | Explicit public Facebook Page profile URL |
| `INSTAGRAM_PROFILE_URL` | Welcome optional | Explicit public Instagram profile URL |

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
| `WELCOME_ENABLED` | `1` to publish one channel welcome post |
| `WELCOME_PIN_ENABLED` | `1` to attempt to pin that newly sent welcome only, when permissions permit |
| `WEEKLY_ROUNDUP_ENABLED` | `1` for Sunday 18:00 IST recap |

Run preflight before enabling a lane. Set `META_CUTOVER_UTC` to its actual activation time, not an earlier date; older items are not replayed. If enabling a later lane, set its individual cutoff so the previously active lane keeps its own start time. Only public material from authorized owned accounts should be mirrored.

## Activate delivery

1. Configure secrets and pass the read-only preflight. Leave delivery OFF.
2. If replacing an existing deployment, stop its delivery and maintenance schedules and allow running jobs to finish. Never operate two complete publishers targeting the same channel simultaneously. Reconcile uncertain sends first.
3. Set `CUTOVER_UTC` to the actual cutover. Keep `BOT_ENABLED` OFF; set `MIGRATION_ENABLED=1` and dispatch **Public Islamic Telegram — Delivery** with `dry_run=0` and `bootstrap_only=1`. This initializes redacted identity/state using the visible RSS feed without Telegram credentials or sending any messages. Verify the successful checkpoint.
4. Alternatively, generate redacted dedup state from a quiesced prior deployment offline via `python3 -B scripts/migrate_state.py --source PRIVATE_STATE_DIR --output NEW_REDACTED_DIR`. Run with the same securely configured state key in the local environment. Inspect the generated files and commit only the redacted `state/*.json`; never stage the raw private inputs.
5. Unset `MIGRATION_ENABLED`, then enable `BOT_ENABLED` and optionally `WATCHDOG_ENABLED`. Allow the next scheduled run. To stop, unset both and wait for running jobs to settle.

Pre-cutover YouTube videos and daily slots are skipped. The private/offline image queue is not part of this public deployment; preserve any confidential scheduled assets in an isolated private image-only workflow.

## Cross-platform media grouping

The live delivery run collects the authorized YouTube and enabled Meta feeds before publishing media. Existing religious text slots remain independent. One combined announcement contains the exact available YouTube, Facebook and Instagram publication buttons, with a single thumbnail/photo when suitable.

Matching is deliberately conservative: the same media kind, original publication times within 60 minutes, at most one unambiguous candidate per platform, and one of these pieces of common evidence:

- A shared explicit content marker, e.g. `#mirror_20270101_a` (recommended).
- The same explicitly linked canonical YouTube video.
- An identical distinctive normalized sentence/title/description.
- The same normalized Quran verse/range or Sahih Hadith collection/number, plus a shared distinctive canonical topic/person and another independently meaningful shared term or two exact non-generic terms. A citation, broad religious topic or timestamp alone is **not** sufficient.

For reliable future cross-posting with platform-specific titles, add the **same unique marker** to each platform's caption or description for that content only. Use a new marker for every different video/photo. The marker is removed from the human-facing Telegram caption. The marker is optional; existing separately worded publications may still match through strong common evidence. If evidence is missing or conflicts, separate announcements are safer than linking unrelated media.

If all enabled relevant platforms are represented, publish the group immediately. Otherwise wait up to 75 minutes after the earliest publication while feeds remain available, then publish only the available confirmed links. A confidently matched late arrival is suppressed rather than sent as a duplicate; no automatic edit is attempted because Telegram message IDs are not retained publicly. An exact marker or explicit canonical video link remains reliable within the bounded recent receipt history; other late matches use a time-bounded HMAC fingerprint. A late suppressed link was **not** included and is not falsely marked published. If metadata differ too much to establish a match, separate announcements may still occur after the bounded window. Collection is limited to current available provider feeds; no archive crawling or exact-on-time guarantee.

The redacted group receipt records only HMAC identifiers/fingerprints, media kind, platform names and confirmed/uncertain status. It is checkpointed before individual platform ledgers and retains the latest 128 groups. Exact per-platform HMAC delivery records remain intact. No raw video/post/message IDs, citations/captions, URLs, markers or publication timestamps are stored in the group ledger. Ambiguous Telegram delivery is terminal and never blindly resent. Exactly-once delivery cannot be guaranteed if a runner terminates before a checkpoint is committed.

## Optional engagement

The welcome message is a single quiet channel post, not a message sent to each new subscriber. It includes validated, explicitly configured profile buttons (YouTube defaults to the verified configured channel). It is skipped in dry-run and bootstrap modes, and terminal or uncertain delivery is never automatically repeated. Turning the feature off and on does not reset its dedup record.

Pinning is a separate opt-in. The bot verifies the target is a channel, checks that no pinned message is present, checks its `can_edit_messages` administrator permission, and checks again immediately before pinning the newly sent message. It never calls an unpin method, replaces a known existing pin or retries an ambiguous pin. An administrator can manually pin the welcome if the automatic attempt is skipped or fails. Telegram does not provide an atomic compare-and-pin operation, so a simultaneous human action cannot be ruled out; the two checks reduce that race. The welcome message ID exists only in memory during the initial attempt, never in public state or logs.

The optional weekly recap runs once per ISO week on Sunday at or after 18:00 IST on the same date. It includes up to five distinct source links from confirmed published religious slots in the preceding seven days, plus up to three media links visible in the current authorized feeds whose HMAC delivery records are confirmed published. No extra API crawl, new religious interpretation, guessed cross-platform matching, uncertain/unpublished item or historical backlog is added. If no qualifying religious source was confirmed, it skips the recap. It is a useful digest, not a complete archive.

To limit bursts, YouTube and enabled Meta lanes share a maximum of **three grouped or standalone media announcements per run**, and at most one optional engagement message is sent in a run. Remaining eligible media is deferred to a subsequent poll where the source still exposes it. The existing daily reminder, quiz, dua and Nasihat slots are unchanged. No bots, fake members, bulk outreach or claims of guaranteed audience growth.

The engagement ledger records only welcome/weekly status, retry metadata, ISO week and a pin outcome. It never stores message IDs, profile URLs, content text or raw platform identifiers.

## Privacy and delivery safety

Public state stores keyed HMAC identifiers, approved public religious source identifiers, date/slot, status, retry counters and rate-limit timestamps. It contains no raw platform IDs, message IDs, media URLs, titles, captions, secret values or unpublished queue. Workflow logs suppress API response bodies and outgoing payloads. Repository identity and operational timing remain publicly visible. For confidential activity, use private runtime/state.

Source outages are isolated. Meta rate-limit and permission errors pause that integration rather than scraping or retrying aggressively. Ambiguous Telegram responses are terminal `UNCERTAIN` records and are never blindly resent. No system can guarantee exactly-once if a runner crashes after a send but before state is committed. Deterministic maintenance is deliberately used instead of an external LLM with unrestricted code-writing access. GitHub Models' former inference service was [retired in July 2026](https://docs.github.com/en/github-models); external free-tier APIs have their own keys, quotas, availability and data-processing terms, so no model dependency is introduced. The watchdog may recover a confirmed safe pre-send failure or a missed schedule following a confirmed checkpoint, at most once per rolling 24 hours; it never changes application code or automatically fixes authorization.

## Development

```sh
python3 -B -m unittest discover -s tests -v
```

All regression tests are offline and use mocked APIs. Manual dry-run defaults to `dry_run=1`; production credentials and ledger writes are withheld. Workflows check out trusted main, pin the checkout action to a verified upstream revision, and have no untrusted pull-request triggers. The watchdog only uses same-repository GitHub permissions and guarded workflow dispatch.

## Official documentation

- [Telegram Bot API](https://core.telegram.org/bots/api), [channel pin permissions](https://core.telegram.org/bots/api#pinchatmessage)
- [Meta Page published posts](https://developers.facebook.com/docs/graph-api/reference/page/published_posts/)
- [Meta Reels Publishing guide – Get a List of Reels](https://developers.facebook.com/docs/video-api/guides/reels-publishing/)
- [Meta Instagram with Facebook Login](https://developers.facebook.com/docs/instagram-platform/instagram-api-with-facebook-login/)
- [Meta Instagram Media fields](https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-media/)
- [Meta IG User media edge](https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/media/)
- [QuranEnc API terms](https://quranenc.com/en/home/api/terms), [HadeethEnc API documentation](https://hadeethenc.com/en/api-docs)
- [GitHub Actions billing](https://docs.github.com/en/actions/concepts/billing-and-usage), [secure workflows](https://docs.github.com/en/actions/reference/security/secure-use)

Religious translations are attributed to their providers and editions. Platform terms and content rights apply. Scheduled GitHub workflows can be delayed or dropped, and the watchdog shares the GitHub failure domain; service availability and timely delivery cannot be guaranteed.
