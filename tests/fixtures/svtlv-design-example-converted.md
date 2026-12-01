# Multi-user digest generation — design

| | |
|---|---|
| Status | Step 1 (crawler source catalog) is **done** (2026-11-05, plan `docs/plans/completed/20261104-crawler-source-catalog.md`). Step 2 (Distributor digest setups) is **done** (2026-11-16, plan `docs/plans/completed/20261114-distributor-digest-model.md`). Step 3 (UserService) is **done** (2026-11-19, plan `docs/plans/completed/20261118-user-service-step-3.md`; the owner simplified it on 2026-11-18: UserService owns people in its own DB, and step 3 has no Keycloak, merge or admin API; see [§14](#14-userservice-step-3)). Steps 4–8 are not implemented. Steps 2–5 were reordered on 2026-11-13/14: 2 Distributor, 3 UserService ([§14](#14-userservice-step-3)), 4 Scheduler, 5 CoreAI connects everything (see [§11](#11-implementation-steps)). |
| Date | 2026-11-04 |
| Scope | CrawlerService, DistributorService, SchedulerService, CoreAI, GatewayService (PublisherService only lightly) |
| How it was made | A two-agent design debate (Claude Opus 5.5 and Codex `gpt-6.1-sol`). The decision log at the end lists what was argued and why it landed where it did. |
| Next step | Each item in [Implementation steps](#11-implementation-steps) becomes its own plan under `docs/plans/`, and the owner settles that step's [open questions](#12-open-questions-settled-per-step) while the plan is written. This file lives in `docs/designs/` on purpose: ralphex treats every file in `docs/plans/` as a plan to run. |

## 1. Goal

Today the system builds one digest for one person. The channel list is hardcoded in the crawler's appsettings, the delivery addresses come from Distributor's config, and the Scheduler has one recurring job.

The goal is many users and many chats. The bot can sit in a private chat, a group or a channel, and **the chat is what owns subscriptions**: each chat subscribes to and unsubscribes from the sources it wants, and gets a digest built from exactly those sources. People do it in plain language through the Telegram bot, or with commands. They can also ask for a one-off digest with a custom date range, city and sections, and the system can remember things about a person. Access stays restricted to an allowlist, as it is now.

The person is still recorded. Every person who acts gets a user in UserService ([§14](#14-userservice-step-3)) with all their logins and metadata. Memory belongs to that user. (The audit log of the first design is dropped in v1, see 1.1.) That keeps a later user ↔ chat link (one person managing many chats, one profile across Telegram, Keycloak and WhatsApp) purely additive.

Everything must be easy to extend in five ways:

| Extension | Example |
|---|---|
| New **content source type** | RSS, websites, WhatsApp channels |
| New **destination channel** | WhatsApp, other messengers (email already works) |
| New **chat provider** | WhatsApp groups, Slack channels, each with its own chat kinds |
| New **identity provider** | Keycloak login, email, WhatsApp number, all merged into one profile |
| New **user or chat metadata** | time zone, interests, memory kinds, provider-specific fields |

### Non-goals (v1)

- No web UI for subscriptions (Svtlv.Web can add one later on top of the same gRPC APIs).
- No free-text dialog inside a group or channel. There, only explicit `/commands` run. Setup, recommendations and memory dialogs happen in a private chat, including when an admin manages a channel or group from there (8.3).
- No persisted user ↔ chat link. Who may manage a group or channel is checked live with Telegram on every action. Observed admin rows are stored for audit and for the later link, but never trusted (6.1).
- No shared per-post evidence cache across feeds. Each feed runs the full pipeline (see [cost](#93-cost-and-capacity)).
- No automatic memory inferred from chat. Memory is written only when the user explicitly asks.

### 1.1 v1 simplifications (owner, 2026-11-14)

Settled while planning step 2 (`docs/plans/completed/20261114-distributor-digest-model.md`). **Where a later section says otherwise, this list wins**; those sections are rewritten as each step is planned.

| Topic | Simplified rule | Replaces |
|---|---|---|
| Naming | The thing that subscribes is a **digest setup** (`DigestSetup`, id `digest_setup_id`). The existing `Digest` table keeps meaning one generated digest. | `Feed` everywhere below; read it as `DigestSetup` |
| Who owns a digest | **The person who created it**, stored as a login reference (`DigestSetup.OwnerProvider` + `OwnerExternalId`, e.g. `telegram:100000001`; later `user:{uuid}`). Only the owner may change or delete it. Chats and mailboxes only receive. | Chat-owned feeds, `OwnerChatId` (4, 6.1, 8.3, 9.2) |
| Digests per person | **Many**, each with a `Name` unique per owner. A person sees "my digests" (`ListDigestSetups`) and "digests I receive" (`ListReceivedDigestSetups`, by delivery address). | `IsDefault`, one default feed per chat (6.1, 8.2) |
| Destinations | Several per setup (the creating chat plus email or other chats and channels), asked for in setup dialogs. A setup is generated **once per run** and copied to each. One address may receive several different setups. One `DigestSetupDestination` row per destination with its own `Status` (Pending, Verified, Disabled), never hard-deleted. | `Destination` + `DestinationGrant` (6.1, 9.1) |
| What a setup holds | **Owner, name, content sources, destinations, and how it is written** (language, city, sections). Nothing about **when** it runs. | `Feed` preferences + `FeedSchedule` (6.1) |
| Schedule | **Owned by the Scheduler** (Hangfire), set by CoreAI with the setup id: `SetDigestSchedule(digest_setup_id, cron, time_zone, enabled)`, job `digest-setup:{id}`. Distributor stores no cron, time zone or window. | Distributor-owned `FeedSchedule` reconciled through CoreAI (7.2) |
| Who may talk to the bot | Gateway's allowlist (`AllowedUserIds`), unchanged. No live `getChatMember` admin checks, no managing chat X from a private chat. | 8.3 authorization table, `/chats`, `/manage`, `manage_chat`, `list_chats`, `TargetAuthorizationRequired` |
| Dropped tables | `Chat`, `ChatMembership`, `ConversationTarget`, `AuditEntry`, `DestinationGrant`, `FeedSchedule`, `SourceDemandOutbox`, `DigestDeliveryOutbox`, `DigestRunContext`. Distributor has three new tables (`DigestSetup`, `DigestSetupSource`, `DigestSetupDestination`) and two changed ones (`ContentSource`, `Digest`). | 6.1 |
| Runs | **One `Digest` row per run.** `StartDigestRun` creates it with the frozen sources, destinations, window and settings (no text yet); `SaveDigest(run_id)` fills the text and publishes directly, one Kafka message per destination, then sets `PublishedAt`. A retry with `PublishedAt` empty publishes again. No delivery outbox: a crash between saving and publishing waits for the run's retry, and a retry after a partial publish can repeat a message (accepted). | `DigestRunContext`, `DigestDeliveryOutbox` and its worker (6.1, 6.1.1) |
| Crawl demand | **The crawler owns wanted / not wanted.** Distributor only reports usage (`RemoveSource.still_used`, `ListUsedSources`); CoreAI calls `Crawler.ApplyDemand` with versions it issues itself (UTC ticks; one CoreAI instance) and sends a periodic full list built from `ListUsedSources`. | Distributor-owned versioned demand with an outbox (6.3) |
| Chats | A destination is just `Channel` + `Address`. A Telegram group → supergroup change calls `UpdateDestinationAddress(channel, old, new)`; a blocked chat is a `Disabled` destination. | `Chat` table, `MigrateChat` (6.1, 6.2) |
| Limits | No feed or source caps (open question 1). | 9.3 |
| Seed | An EF migration with today's values (owner `telegram:100000001`, feed `Daily digest`, the 16 crawler-seed channels, Telegram only, `0 4 * * *` UTC), like the crawler's; `Delivery:Destinations` config deleted in step 2. | 6.5 startup seeder, `Seed:*` settings, 6.4 config fallback |
| People | **Not in Distributor.** **UserService** ([§14](#14-userservice-step-3), step 3) is the source of people, their logins and their memory, in its own DB `svtlv_users` (owner, 2026-11-18; it supersedes the 2026-11-14 rule "Keycloak is the source of truth for people"). It creates users itself, from the caller's own login. Keycloak (lookup on a miss and a periodic sync), merge and an admin API come in a later plan (§14.7). Because feeds store identity references, it changes no Distributor data: ownership becomes "owner identity ∈ caller's identities". Personalization stays empty until CoreAI connects it (step 5). | `User`, `UserIdentity`, `UserMemory`, `UserService`, `MemoryService` in Distributor (6.1, 6.2) |

## 2. Today

```
appsettings SourceThreads ─▶ Crawler (1 Telegram account, joins at startup) ─[Kafka]─▶ Distributor (Content, ContentSource)
                                                                                            │
Scheduler RecurringJobs[digest:{userId}] ─TriggerDigest─▶ CoreAI ─StreamContent(all)──────┘
                                                            └─SaveDigest─▶ Distributor ─(Delivery:Destinations config)─▶ Kafka ─▶ Publisher
Gateway /digest ─TriggerDigest(destinations={Telegram: chat})─▶ CoreAI (1h deadline)
```
**Note:** this is the state before step 1 and step 2. There is one channel list (in the crawler's config), one digest over every crawled post, and one set of delivery addresses (in Distributor's config). `user_id` travels with the digest request but nothing reads it.

Facts the design depends on (checked against the code):

- The crawler uses one WTelegram `Client`, but **three** provider instances: news, blogs and metadata (`CrawlerService.Service/IoC/ProvidersConfigurator.cs:16-28`). Each one calls `SubscribeAsync` once when its processor starts. A channel is News or Blog because of **which config list it appears in**. The provider adds channel ids and never removes them (`Business/Providers/Telegram/TelegramProviderBase.cs`). It has 750 ms pacing and FLOOD_WAIT retries that must be kept.
- On the wire a source is identified by its Telegram external id, and Kafka keys are `sourceId-postId` / `sourceId` (`KafkaContentManager.cs`, `KafkaContentSourceManager.cs`). Distributor's `ContentSource` is unique by `ExternalId` alone.
- `ContentService.StreamContent` filters only by date and content type, never by source (`DistributorService.Business/Providers/Database/ContentDataProvider.cs`). `SaveDigest` routes by `request.Destinations` and otherwise by `Delivery:Destinations` config (`Business/GrpcServices/DigestGrpcService.cs`, `ResolveDestinations`). The architecture doc already calls that config "a temporary stand-in for a per-user database lookup".
- CoreAI's `TriggerDigest` reads language, city and date range from its own `DigestSettings` (`Core.AI.Service/GrpcServices/SchedulerTriggerGrpcService.cs`). `userProfile` in the context step is always `null`.
- Scheduler's `EnqueueDigest` is a **recurring** `AddOrUpdate`, not a one-off (`Scheduler.Service/GrpcServices/JobSchedulerGrpcService.cs`). One Hangfire server serves all four queues (`IoC/HangfireConfigurator.cs`). `DigestHangfireJob` saves `DigestTriggeredAt` per job so retries reuse the same window, and the sliding invisibility timeout must stay.
- Gateway already separates the person from the conversation: `from.Id` is the actor and `message.Chat.Id` is the reply target (`Gateway.Service/Adapters/Telegram/TelegramMessageAdapter.cs`). It does not read the chat type. It **drops every update that has no `Message` or no `From`** (`TelegramMessageAdapter.cs:10-11`), so channel posts (`channel_post`, no `from`), button clicks (`callback_query`) and the bot's own membership changes (`my_chat_member`) never get in today. A missing ACL entry, or an empty list, **allows everyone** (`Gateway.Business/Processors/MessageProcessor.cs`, `IsAllowed`). `/digest` dedupe is in memory and keyed by `UserId` (`MessageProcessor.cs:47`), so a restart loses it and two admins of one channel would not share it.
- Chat is digest-only and has no tools. Codex runs in a read-only sandbox, and the image has no secrets, MCP servers or admin skills (`docs/architecture/content-summarize-hub.md`, *Digest-only chat*). **This design keeps all of that.**

## 3. Target architecture

```
      Telegram private chat / group / channel (message, channel_post, callback_query, my_chat_member)
                                        │
                                        ▼
      GatewayService ── gRPC: ActorContext + text, chat bookkeeping, target, verification ──▶ CoreAI  (entry point of this design)
      (allowlist, chat kind,                                                                    ├ chat skill → proposes an action (JSON)
       live getChatMember checks)                                                               ├ ActionExecutor (C#): check → authorize → call APIs
                                                                                                ├ SourceDemandSync (C#): Distributor demand → Crawler
                                                                                                └ DigestPipeline (by feed)
                     ┌─────────────── gRPC ──────────────┬─────────────── gRPC ───────────────────┤
                     ▼                                    ▼                                         ▼   ▲ TriggerDigest
              CrawlerService                      DistributorService                         SchedulerService
              SourceCatalogService                Chats, Users, Identities, Feeds,           Hangfire projection of feed
              own DB: svtlv_csh_crawler           Destinations, Memory,                      schedules, one-off DigestRuns
                     │                            versioned source demand (outbox)
                     └── Kafka posts + metadata (catalog_source_id) ──▶ Distributor ──[Kafka]──▶ Publisher
```
**Note:** CoreAI is the entry point of this design: it is the one that calls Crawler, Distributor and Scheduler for every flow here, and Gateway and Scheduler reach them only through it. Crawler and Distributor exchange data on Kafka, not by calling each other. The AI model never calls a service either. It only suggests an action as JSON, and CoreAI's C# code checks it, takes the caller's identity and manageable chats from the trusted request (never from the model's text), and makes the calls. Gateway is the only service with the bot token, so it asks Telegram who is an admin. Distributor holds every chat- and user-facing fact, the crawler only knows what to crawl, and the Scheduler only knows when.

### 3.1 Who owns what

| Fact | Source of truth | Others hold |
|---|---|---|
| Which sources exist and how to crawl them | **Crawler** catalog | Distributor copies `ContentSource` (keyed by `catalog_source_id`) |
| What a user's link or forwarded post points at | **Gateway** parses it into a `SourceReference` | The crawler only verifies the reference and saves it (5.4) |
| Whether a source is wanted (demand) | **Distributor** (count of feeds that subscribe to it) | Crawler stores the last versioned demand CoreAI forwarded to it (6.3) |
| Chats (owners), their settings and the bot's membership in them | **Distributor** `Chat` | Gateway reports changes (`my_chat_member`, `migrate_to_chat_id`) through CoreAI |
| People and their logins | **UserService**: tables `UserProfiles` and `UserIdentities` in `svtlv_users` (§14). Keycloak comes in a later plan (§14.7) | Distributor stores only login references (digest owners) |
| Profile metadata, memory | **UserService**: `UserProfiles` (language, city, time zone, metadata) and `UserMemory` (§14) | CoreAI reads them per request; nothing is cached. Distributor stores only identity references (digest owners). |
| Who is an admin of a group or channel **right now** | **Telegram** (live `getChatMember`, asked by Gateway) | Distributor `ChatMembership` keeps observations for audit only |
| Digest setups: owner, sources, destinations, language/city/sections | **Distributor** | — |
| Digest schedule (cron, time zone, enabled) | **Scheduler** (Hangfire recurring job `digest-setup:{id}`), set by CoreAI | — |
| Run history and state | **Scheduler** (Hangfire job) + Distributor `Digest.RunId` | — |
| Who may use the bot at all | **Gateway** appsettings allowlists (`AllowedUserIds`, `AllowedChatIds`) | A disabled user (`UserProfiles.Enabled` false, in UserService, §14) is a second gate that step 5 applies in CoreAI; it is not the allowlist. (The first design's `Chat.Status = Blocked` is superseded by 1.1: Distributor has no chat table.) |
| Transport secrets, rendering | **Publisher** | — |

### 3.2 Service dependencies after the change

| Caller → callee | Why | Compose `depends_on` |
|---|---|---|
| Gateway → CoreAI | chat, commands, actions, and the chat bookkeeping CoreAI forwards to Distributor: chat lifecycle (`my_chat_member`, migration), the conversation's selected target, `ListBotChats`, membership observations, destination verification and recheck (9.1) | existing |
| CoreAI → Distributor | feeds, users, content, SaveDigest, the forwarded chat bookkeeping, demand outbox and snapshots, feed schedules | existing |
| CoreAI → Crawler | resolve/register a source, forward demand (6.3) | **no** (calls fail softly; demand sync retries) |
| CoreAI → UserService | resolve a caller's identities, profile, memory (§14) | **no** (calls fail softly; a request that needs the caller's identities is refused until it answers) |
| CoreAI → Scheduler | set/remove digest schedules, enqueue one-off runs | **no**: Scheduler already depends on CoreAI, so a reverse `depends_on` would deadlock startup |
| Scheduler → CoreAI | TriggerDigest (by `digest_setup_id`) | existing |

**CoreAI is the entry point of this design** (owner's rule, matching the system diagram). Any service may expose a gRPC endpoint. What this design fixes is who calls whom **for its flows**: CoreAI calls Crawler, Distributor and Scheduler, and the new flows add no direct call between Gateway, Crawler, Distributor and Scheduler. Kafka stays the data path (Crawler → Distributor → Publisher), unchanged. The calls CoreAI forwards for Gateway and Scheduler are thin C# pass-throughs with no model call. Calls this design doesn't touch stay as they are: Scheduler → Backup `TriggerBackup`, Monitoring → Publisher `SendNotification`, Svtlv.Web → Monitoring state API.

**BackupService works as is.** It talks to no service in these flows: it reads every database directly with `pg_dump`, triggered by the Scheduler's backup job as today. The new `svtlv_csh_crawler` DB only joins its `BackupSettings:Databases` list (step 1).

The cost is that CoreAI being down pauses Gateway's bookkeeping, the Scheduler's schedule sync and the demand sync. Each caller retries, and Distributor's demand outbox keeps every change until CoreAI drains it, so nothing is lost.

**Services never probe siblings in health checks**, so none of these calls adds a health dependency. A reconciler that cannot reach its peer logs, backs off and retries.

### 3.3 Transport: gRPC inside, HTTP at the edges

The real comparison is **gRPC + Protobuf vs HTTP + JSON**. gRPC itself runs over HTTP/2, and an OpenAPI-based HTTP API can also have generated clients and cancellation. So the choice rests on fit, not on features only gRPC has.

| Where | Transport | Why |
|---|---|---|
| Service ↔ service (every new API in this doc) | **gRPC** | Every internal call is already gRPC: dedicated HTTP/2 Kestrel ports and `GrpcChannel.ForAddress` singleton clients (e.g. `Core.AI.Service/IoC/DistributorGrpcConfigurator.cs`, `Scheduler.Service/IoC/CoreAIGrpcConfigurator.cs`, `Gateway.Service/IoC/GrpcConfigurator.cs`). The new APIs reuse the `*.Contracts` projects, generated clients, SMock tests and proto field-number evolution the repo already uses, and the existing `StreamContent` stream. A second transport would add a second error model, serializer setup and client style for no gain. Speed isn't the reason: LLM time dominates every flow. |
| The AI model → anything | **none** | The model never calls an API (section 8.2), so "REST is easier for an LLM to call" doesn't apply. |
| Browser / future admin UI | HTTP (GraphQL or REST) **on Svtlv.Web** | The SPA never calls a service directly. Svtlv.Web's backend calls gRPC and exposes its own API, like today's Monitoring proxy. |
| Inbound webhooks from providers | **HTTP**, in the adapter that owns the provider | Imposed by the provider (Telegram webhook if long polling is ever dropped, WhatsApp Cloud API, email bounce callbacks). |
| Health | HTTP on 8081 | Unchanged. |

**Error model.** Expected domain outcomes are typed result fields (`Pending`, `Unjoinable`, `AlreadySubscribed`, `NotOwner` as a result the user sees), so the action layer can write a human reply. Real RPC failures use canonical status codes: `InvalidArgument`, `NotFound`, `PermissionDenied`, `Unauthenticated`, `Unavailable`. Not everything is squeezed into `OK` with `success = false`. Deadlines and cancellation don't roll back side effects, so `RunId`, idempotency keys and outboxes are needed whatever the transport.

**Tooling.** `grpcurl` works from the checked-in `.proto` files, so server reflection is optional. Enable it in Development only. Add `Microsoft.AspNetCore.Grpc.JsonTranscoding` to a service only when a real HTTP consumer appears, never as a second hand-written implementation.

**Trust boundary (transport-independent).** Today `devops/docker-compose.yaml` publishes CoreAI `5100`, Distributor `5300` and Scheduler `5400` on every host interface, and the Hangfire dashboard on 5400 has `Authorization = []` (`Scheduler.Service/Program.cs`). There's no service-to-service authentication, and the actor and target ids are data the caller supplies, not proof of who it is. Anything that can reach those ports can act as any user or chat once the new mutating RPCs exist. v1 therefore:
- publishes **no host port** for the new Crawler API, or for any new RPC;
- removes the unneeded production host bindings for 5100/5300/5400, or binds them to `127.0.0.1` so operators reach them over SSH tunnel or `docker exec`. This is done in step 2, before the first mutating RPC ships, and `ComposeContractTests` pins it;
- states the v1 trust assumption plainly: every container on the private compose network is trusted;
- adds **no shared secret to CoreAI**, because its CLI child could read it (the env scrub is not isolation; see *Digest-only chat*). If service authentication is needed later, it is a separate infrastructure decision: workload identity or mTLS through a sidecar or proxy that holds the credentials outside the CLI container, with per-caller RPC roles. That applies equally to gRPC and HTTP.

## 4. Core concepts

| Term | Meaning |
|---|---|
| **Catalog source** | A thing the crawler fetches: a Telegram channel, an RSS feed, a site. It lives in the crawler DB. |
| **ContentSource** | Distributor's existing copy of a source, now linked to its catalog source by `CatalogSourceId`. |
| **Chat** | **The principal.** A conversation the bot is in: a Telegram private chat, group, supergroup or channel (later a WhatsApp group, a Slack channel). It owns feeds and their settings. Identified by `(Provider, ExternalChatId)`, with a stable internal `Id` that survives a Telegram group → supergroup migration. |
| **User** | A person: someone who acted. Kept by UserService (§14), not by Distributor. Holds the profile and the memory, independent of how they log in or which chats they use. |
| **UserIdentity** | One way to recognize a user (`telegram:100000001`, later `keycloak:…`, `email:…`, `whatsapp:+972…`). A row of UserService's `UserIdentities` (§14). Several identities can belong to one user, which is how profiles merge in the later plan. |
| **Actor** | Who performed one action: a **User** (`from`), or a **Chat** acting as itself (a channel post, an anonymous group admin, both seen as `sender_chat`). A tagged identity, never a bare id. |
| **Conversation / target** | Where the command was typed, and which owner chat it changes. The same in a private chat about itself; different when an admin manages a channel from their private chat. |
| **Destination** | An address a digest is delivered to: a Telegram chat (every Telegram `Chat` is its own destination), an email address. It has a `DeliveryChannel` key (the Publisher's wire key) and must be verified before it receives anything. |
| **Feed** | **The thing that subscribes.** Owned by one chat. A feed has a set of sources, one or more destinations, digest preferences (language, city, sections) and an optional schedule. One feed produces one digest per run. |
| **Who may edit a feed** | Whoever may manage its owner chat: in a private chat, that person; in a group or channel, its creator and administrators, checked live (9.2). There is no `FeedMember` table. |
| **DigestRun** | One execution: a recurring occurrence or a one-off. Its id is the Hangfire job id. |
| **Memory item** | Something a person asked the bot to remember, stored on the **user**. |

### 4.1 Why a feed, not "the destination subscribes"

The request said subscriptions belong to the chat (a channel, a group or a private chat), because the bot can be added to any of them, and that the user id is for profile data, memory and audit. A chat-owned feed whose one destination is that chat is exactly that. The feed generalizes it for a case that already exists: today one digest goes to Telegram **and** email together. If the chat itself were the subscriber, sending one digest to both would need either duplicated generation or a hidden grouping rule. With a feed, the chat stays the owner and the subscription is attached to what gets delivered.

```
Chat "private 100000001" ──owns──▶ Feed "Morning news" ──sources──▶ {meduzalive, varlamov_news, …}
      │                                   └─destinations──▶ {that private chat, Email a@b.c}
      └─ is the private chat of ─▶ User ──identities──▶ telegram:100000001, keycloak:…
                                    │                    ──memory──▶ "prefers short stories"
                                    └─ admin of (live check) ─▶ Chat "channel -100…" ──owns──▶ Feed "Tech" ──▶ {that channel}
```
**Note:** chats own feeds; a user owns only their profile and memory. A user reaches a channel's feed only because Telegram says, at that moment, that they are its admin. Nothing in the database grants it.

## 5. CrawlerService

### 5.1 Database (`svtlv_csh_crawler`, new)

| Table | Columns (main) | Notes |
|---|---|---|
| `Sources` | `Id` (guid), `SourceType` (Telegram, Rss, Site, WhatsApp…), `Handle` (the join reference: the channel's current username, or its invite hash when it has none), `ExternalId` (the Telegram numeric channel id; required, write-once), `Title`, `About` (the channel's own Telegram description, read by the crawler; input for classification), `ContentType` (News, Blog), `Visibility` (Public, Private — an invite-link source is Private), `Settings` (jsonb, type-specific: invite hash, poll interval, selectors), `CreatedAt`, `ModifiedAt` | **`(SourceType, ExternalId)` is the source's only identity**: unique with no filter, and write-once (EF throws on a change after insert). The id is known before the row is written (an unseen invite is joined during `RegisterSource` to learn it, see 5.4), so one channel can never get two rows and nothing needs merging. `Handle`, `Title` and `About` are plain fields, refreshed from Telegram on register and on start; a username, invite or title never decides which row. Settled by `docs/plans/completed/20261112-crawler-source-identity.md`. |
| `SourceMetadata` | `SourceId`, `Description`, `Languages` (ISO 639-1 list, main first; a channel can post in several, e.g. `ru` + `he`), `Tags` (keys from the taxonomy, see 8.5), `UpdatedAt` | Used for recommendations. Written by the classifier, last write wins. Just the tags: no version, origin or starter flag (settled in step 1). |
| `SourceDemand` | `SourceId`, `Wanted` (bool), `Version` (long), `ReceivedAt` | The last demand received (Distributor's versions, forwarded by CoreAI). An older version never overwrites a newer one. |
| `SourceState` | `SourceId`, `Status` (Pending, Active, Unjoinable, Released, Failed), `LastError`, `JoinedAt`, `LastContentAt` | Observed state, kept apart from demand. `Released` = crawl stopped; the account **never leaves** a channel (settled in step 1). |

**Content type stays a property of the source.** It drives Kafka topic routing (`csh-content-message` vs `csh-blog-content-message`). A per-feed section override is a possible later addition, not v1.

### 5.2 Source adapters (extensibility)

```csharp
public interface ISourceAdapter           // one per SourceType, keyed DI by SourceType
{
    SourceType SourceType { get; }
    Task<SourceVerificationData> VerifyAsync(SourceReferenceData reference, CancellationToken ct); // exists + can be subscribed? never joins
    Task<SourceVerificationData> JoinToResolveAsync(SourceReferenceData reference, CancellationToken ct); // registration only: join an unseen invite to learn its id
    Task<SourceStartResultData> StartCrawlAsync(SourceData source, CancellationToken ct); // Telegram: join if needed + register; RSS: start polling
    Task StopCrawlAsync(SourceData source, CancellationToken ct);                         // Telegram: unregister, stay joined; RSS: stop polling
}
```

Telegram is the first adapter, built from today's `PublicTelegramChannelManager`/`PrivateTelegramChannelManager`. Push-based sources (Telegram updates) and pull-based ones (RSS, sites) both end in the same `ContentData` and Kafka envelope. A pull-based adapter adds its own polling `BackgroundService` and needs no change to shared code. Adding a source type means a new `SourceType` member, an adapter, its settings record and one registration. That's the same shape as Publisher's per-channel modules.

### 5.3 Runtime reconciler (replaces start-time `SubscribeAsync`)

- **One** `SourceReconcilerHostedService` (in `*.Service/HostedServices/`) owns the joined set for the whole Telegram account. The three providers stop calling `SubscribeAsync`. The news and blog content providers become a single update stream. It routes each post to the News or Blog topic by the catalog row's `ContentType`, instead of keeping a channel-id filter per provider.
- Loop: read desired (`Wanted = true`) against observed (`Status`). Every crawl-affecting change signals it, so it runs at once, not on the next tick. It stops crawling what is no longer wanted first (`Released`, posts dropped, account stays joined), then re-routes changed content types, then starts what is missing, keeping the 750 ms pacing and FLOOD_WAIT retry. Every wait between joins wakes on a new change, so a stop never queues behind a join.
- A resubscribe reuses the **same** catalog row: `Released` goes back to `Active` with no join call, since the account never left.
- The `telegram-subscriptions` health check switches from config lists to `SourceState`. It is **advisory**: one unjoinable channel is not a restart reason. It reports desired vs observed counts.

### 5.4 gRPC `SourceCatalogService` (new, internal port)

| RPC | Called by | Behaviour |
|---|---|---|
| `RegisterSource(SourceReference)` | CoreAI subscribe workflow, with the reference Gateway parsed | Takes a **structured** reference (source type + username or invite hash, optional channel id), never free text or a URL. Checks its shape, **verifies** with the crawler's account that it exists and can be subscribed for its source type (a channel, not a user or bot; an invite that is valid and needs no approval), and saves it by its id: the existing row (handle, title and description refreshed), or a new one with no demand. Returns `Registered`, `NotSubscribable(reason)` or `NotFound` as typed outcomes. Idempotent. **"Nothing is joined until demand arrives" does not hold for an unseen invite:** a joinable invite the account can neither see nor preview hides its channel id, so `RegisterSource` joins it to learn the id before saving (permanent, like every join). It is still not crawled until demand arrives. FLOOD_WAIT or the account's channel limit during that join answers `Unavailable` and saves nothing. |
| `GetSources(ids[])` / `ListSources(filter, page)` | CoreAI (list/search), operators | Read-only. |
| `ApplyDemand(entries[{catalog_source_id, wanted, version}], is_full_snapshot)` | CoreAI: the subscribe/unsubscribe workflow at once, and `SourceDemandSyncHostedService` (6.3) | Version-gated upsert. On a full snapshot an entry that is **absent** means nothing. Only an explicit `wanted = false` tombstone releases a source, and only after the snapshot is marked complete. |
| `SetSourceContentType(id, type)` | operator / admin action, through CoreAI | Reclassifies News vs Blog. |
| `SetSourceMetadata(id, description, languages[], tags)` | CoreAI classifier | Writes the metadata; last write wins. |
| `ListRecommendable(languages[], tags[], exclude_ids[], page)` | CoreAI recommendation | Public sources only, with status and metadata. Private sources never appear. |

**Validation in the crawler too.** Gateway parses and CoreAI checks, but every `SourceCatalogService` RPC validates its own input again (reference shape, ids, demand versions, metadata language and tag shape, paging) before any DB write or Telegram call, and answers `InvalidArgument` naming the field. The crawler can check tag shape but not tag meaning, because the taxonomy lives in CoreAI.

### 5.5 Kafka envelope

`catalog_source_id` is added to **both** the post (`Content`) and the metadata (`ContentSource`) envelopes in `Svtlv.Kafka.Data`. Legacy external ids stay for the migration window. Keys are unchanged.

### 5.6 Seed

Today's channels are seeded **once, by an EF migration** (`SeedInitialSources`), not by startup code. It inserts the 16 channels of today's `Processors[].SourceThreads` (news list → `ContentType.News`, blogs list → `ContentType.Blog`) with fixed ids and each channel's real Telegram channel id (read from Distributor's stored `ContentSources`; a channel with no stored id would be left out, and none was), `Status = Pending`, **predefined `SourceMetadata`** (language, tags, description, so they can be recommended before any classifier exists) and `SourceDemand(Wanted = true, Version = 0)`, so the crawler keeps crawling them until the first complete demand snapshot arrives (6.3). The config lists are **deleted in the same step**, so from step 1 on the database is the only list.

**Deployment note:** `devops/sql/init_db.sh` re-runs on every db container start (compose `post_start` hook), so an idempotent `CREATE DATABASE svtlv_csh_crawler` there reaches existing hosts with no manual step. The new DB must also be added to `BackupSettings:Databases` and the compose connection-string passthroughs (`ComposeContractTests` and a backup-list contract test pin these).

## 6. DistributorService

### 6.1 New entities

| Entity | Columns (main) | Notes |
|---|---|---|
| `Chat` | `Id` (guid, stable), `Provider` (string key: `telegram`, later `whatsapp`, `slack`…), `ExternalChatId` (Telegram `chat.id`), `Kind` (Private, Group, Supergroup, Channel, … — provider kinds mapped to a shared enum), `Title`, `Username` (public `@handle`, nullable), `IsForum`, `PrivateUserId` (nullable: for `Kind = Private`, the `User` this chat is with), `BotStatus` (Member, Administrator, Left, Kicked), `BotCanPost`, `BotStatusAt`, `Status` (Active, Blocked), `Language`, `City`, `TimeZone` (IANA), `MigratedFromExternalChatId`, `Metadata` (jsonb: raw provider fields not yet promoted, e.g. linked discussion chat, slow mode), `FirstSeenAt`, `LastSeenAt`, `ModifiedAt` | **The owner of feeds.** Unique `(Provider, ExternalChatId)`. On Telegram's `migrate_to_chat_id` (group → supergroup) the row keeps its `Id`; `ExternalChatId` and the chat's own `Destination.Address` change together in one transaction, so its feeds are never stranded. `Language`/`City`/`TimeZone` are the chat's defaults for its feeds. |
| ~~`User`~~ | — | **Moved to UserService (superseded 2026-11-18).** A person and the profile are one table, `UserProfiles`, in `svtlv_users` ([§14.1](#141-what-lives-where)). Distributor holds no user row: it keeps only the opaque owner string of a digest setup, so it creates no user for an actor. |
| ~~`UserIdentity`~~ | — | **Moved to UserService (superseded 2026-11-18).** Table `UserIdentities` in `svtlv_users`, unique `(Provider, ExternalId)`; a later provider is one more row ([§14.1](#141-what-lives-where)). Distributor stores no identity row. |
| `ChatMembership` | `ChatId`, `UserId`, `Role` (Creator, Administrator, Member, Left), `CanManage` (the admin rights that matter: post, edit, invite), `ObservedAt` | **Observations, never authorization.** `Role` is written **only from an actual `getChatMember` answer**. The `from` of a `my_chat_member` update is who performed the change, not proof of their current role, so it goes to `AuditEntry` instead. Used to suggest which chats a user may manage, for audit, and as the seed of a later user ↔ chat link. Every action still re-asks Telegram (9.2). |
| `ConversationTarget` | `Provider`, `ActorUserId`, `ConversationChatId`, `TargetChatId`, `SelectedAt`, `ExpiresAt` | Which chat a private conversation is currently managing. Set only by Gateway after a live admin check (8.3), so it survives restarts and works across messages. Missing or expired means the private chat itself. Never trusted on its own: the target is re-verified on every message. |
| `Destination` | `Id`, `Channel` (DeliveryChannel wire key, string), `Address`, `ChatId` (nullable: set when the destination **is** a chat), `Label`, `Kind` (PrivateChat, Group, Channel, Mailbox…), `Capability` (Unknown, CanReceive, CannotReceive: can the bot or mailbox actually receive there), `Metadata` (jsonb: channel-specific routing, e.g. forum `message_thread_id`, email display name), `LastCheckedAt` | **An address and whether it can receive**, nothing about who may use it. Unique `(Channel, Address)`. Every Telegram `Chat` gets exactly one destination row pointing at itself. |
| `DestinationGrant` | `Id`, `OwnerChatId`, `DestinationId`, `Status` (Pending, Verified, Denied, Revoked), `RequestedBy` (tagged actor), `VerifiedBy` (tagged actor, nullable), `VerifiedAt`, `RevokedAt`, `LastCheckedAt` | **Permission for one owner chat to route to one destination.** Unique `(OwnerChatId, DestinationId)`. A chat's grant to its own self-destination is created `Verified`. A grant for another chat's address, or a mailbox, is verified separately (9.1), so chat Y reusing X's address can neither skip verification nor change X's rows. Only a `Verified` grant on a `CanReceive` destination receives digests, and **both** are checked again when each outbox row is sent (6.1.1). |
| `Feed` | `Id`, `OwnerChatId`, `Name`, `Language`, `City`, `Sections` (content types to include), `ContentDateRange`, `IsDefault` (one per chat), `Revision`, `CreatedBy`, `ModifiedBy` (tagged actors, so a channel or anonymous-admin action is recorded too), timestamps | Nullable preferences fall back to the owner chat's defaults, then CoreAI's `DigestSettings`. `OwnerChatId` is the one unambiguous owner (used for authorization and personalization, see 8.4). |
| `FeedSource` | `FeedId`, `ContentSourceId`, `AddedAt`, `AddedBy` (tagged actor) | The many-to-many subscription. |
| `FeedDestination` | `FeedId`, `DestinationGrantId` | Many-to-many, through the owner chat's grant. |
| `FeedSchedule` | `FeedId`, `Cron`, `TimeZone`, `Enabled`, `Revision` | Source of truth for recurring runs (see 7.2). |
| ~~`UserMemory`~~ | — | **Moved to UserService (superseded 2026-11-18).** Table `UserMemory` in `svtlv_users`, capped per user (50 items, 500 characters each, in UserService's settings). Memory is a person's, not a chat's ([§14.1](#141-what-lives-where)). |
| `AuditEntry` | `Id`, `ActorKind` (User, Chat, System), `ActorId`, `ConversationChatId`, `TargetChatId`, `Action`, `Payload` (jsonb), `CreatedAt` | One row per mutating action. Keeps per-person history for channels, where the feed row alone would only show the chat. |
| `SourceDemandOutbox` | `Id`, `ContentSourceId`, `Wanted`, `Version`, `CreatedAt`, `SentAt` | Written in the same transaction as a `FeedSource` change. Drained by CoreAI (6.3); Distributor never calls the crawler. |
| `DigestRunContext` | `RunId` (PK), `FeedId`, `SourceIds` (frozen set), `DestinationIds` (frozen intended recipients), `Language`, `City`, `TimeZone`, `Sections`, `ContentFrom`, `ContentTo`, `Personalization` (profile + memory snapshot or empty), `CreatedAt` | Created on the first `GetRunContext` call for a run and returned unchanged on every retry. Every value is the **final effective** one (override, then feed, then the owner chat's defaults, then CoreAI's `DigestSettings` defaults, which CoreAI sends with the first call), so neither a feed edit nor a config deploy changes a run in progress. The frozen recipients are an upper bound: revocation still wins at send time. |
| `DigestDeliveryOutbox` | `Id` (= `{digestId}:{destinationId}`, stable), `DigestId`, `DestinationId`, `Channel`, `Address`, `CreatedAt`, `SentAt`, `Attempts`, `LastError` | Written in the same transaction as the `Digest` row. One row per destination. |
| `PendingInteraction` | `Id`, `Token` (short, opaque, unique), `ActorKind`, `ActorId`, `ConversationChatId`, `TargetChatId`, `Kind` (Confirm, PickList, SetupStep), `Revision`, `Payload` (jsonb: the typed action and its arguments), `ExpiresAt`, `Status` (Open, Consumed, Expired) | Generic store behind every button and every pending confirmation (built in step 6a). Setup steps (6b) use it with `Kind = SetupStep` and the `SetupId` in the payload. Bound to actor **and** conversation **and** target, so admin B cannot finish admin A's confirmation. |

**Tagged actors.** Every "who did it" column (`CreatedBy`, `ModifiedBy`, `AddedBy`, `RequestedBy`, `VerifiedBy`, `PendingInteraction.Actor*`, `AuditEntry.Actor*`) is an `ActorRef { Kind (User, Chat, System), Id }`, never a bare user id, because a channel post or an anonymous group admin acts as a chat.

**Provider-neutral by construction.** Every provider-specific thing is a string key plus a `Metadata` jsonb column: `Chat.Provider`, `UserIdentity.Provider` (now a column of UserService's `UserIdentities`, §14), `Destination.Channel`, and on the crawler side `Sources.SourceType` + `Settings`. Gateway stores every field the provider sends that the design does not yet use in those `Metadata` columns, so a later feature can read history instead of starting empty. A field moves to a real column only when something queries it.

Changes to existing entities:

- `ContentSource` gains `CatalogSourceId` (unique once backfilled). Uniqueness by `ExternalId` alone is replaced with `(SourceType, ExternalId)`, so a second adapter can reuse an id space.
- `Digest` gains `FeedId` and `RunId` (unique). `JobName` stays.

### 6.1.1 Delivery guarantee (what `RunId` does and does not buy)

Today `SaveDigest` saves the row and then publishes to Kafka in two steps (`DigestGrpcService.cs:64-78`). A crash between them loses the publish, and with a `RunId` check a retry would return the saved digest without publishing it. So the digest row and its `DigestDeliveryOutbox` rows are written in **one transaction**, and a `DigestDeliveryPublisherHostedService` sends unsent rows to Kafka and marks them sent. Before sending each row it re-reads the destination and the feed's owner chat: a grant no longer `Verified`, a destination no longer `CanReceive`, or an owner chat now `Blocked`, gets its row marked skipped instead of sent. A snapshot never overrides a revocation.

The guarantee is **one logical digest per run** (the unique `RunId`) and **at-least-once transport**. A Kafka message can be sent twice after a crash between the send and the "sent" mark. And Telegram and SMTP can't promise exactly-once, because an ambiguous send (timeout after the provider accepted it) may be retried. Each outbox row carries a stable delivery id, so a duplicate is detectable in logs. Rare duplicate delivery after an ambiguous external send is an accepted risk in v1.

**One Kafka message per destination.** Publisher's routing map is `Dictionary<channel, address>` (`Svtlv.Kafka.Data/Delivery/IDeliverableContent.cs`), so one message can't carry two Telegram destinations. Each outbox row is published as its own `AggregatedContent` with a single-entry `Destinations` map. Publisher, its renderers and the Kafka DTO stay unchanged, and a feed can have any number of destinations per channel.

### 6.2 gRPC services (new, on :5300 beside the existing two)

| Service.RPC | Purpose |
|---|---|
| `ContextService.ResolveContext(ActorContext)` | Turns a trusted Gateway context into internal ids: `{ actor (User or Chat id), user_id?, conversation_chat_id, target_chat_id }`. The `user_id` is the UserService id that CoreAI got from `UserService.ResolveUser` (§14); Distributor never stores a user or an identity (superseded 2026-11-18). Upserts the conversation `Chat` and its self-destination, and writes `ChatMembership` observations for the roles Gateway verified. On the first allowed contact in a private chat it also creates the personal default feed delivered there. Idempotent. |
| `ChatService.UpsertChat(provider, external_chat_id, kind, title, username, metadata)` / `SetBotMembership(chat, status, can_post)` / `MigrateChat(old_external_id, new_external_id)` / `ListBotChats(provider, page)` | Chat lifecycle, driven by Gateway through CoreAI (`my_chat_member`, `migrate_to_chat_id`). `ListBotChats` is paginated and backs `/chats` discovery (8.3). A chat the bot left keeps its feeds but its self-destination becomes `CannotReceive`. |
| `ChatService.GetConversationTarget(actor, conversation)` / `SetConversationTarget(actor, conversation, target)` / `ClearConversationTarget(...)` | The persisted `ConversationTarget`. Called only on Gateway's behalf, through CoreAI, and `Set` only after Gateway's live admin check. |
| ~~`UserService.GetProfile(user_id)` / `UpdateProfile(user_id, fields)`~~ and ~~`MemoryService.Remember` / `Forget` / `List`~~ | **Moved out of Distributor (2026-11-18). There is no separate `MemoryService`.** The acting user's profile and memory are the caller-scoped RPCs of **`UserService` on :5900**: `GetMe(caller)`, `UpdateProfile(caller, fields)`, `GetMemory(caller)`, `Remember(caller, kind, text)`, `Forget(caller, memory_id \| match)`. They take no user id and act only on the user that `caller` resolves to ([§14.3](#143-rpcs)). |
| *(moved)* | The memory RPCs are in the row above: one `UserService`, not a second `MemoryService`. |
| `FeedService.ListFeeds(owner_chat_id)` / `GetFeed(feed_id)` / `CreateFeed` / `UpdateFeed` / `DeleteFeed` | Feed management. Every write takes the `ActorRef` and the `target_chat_id`; Distributor checks the feed belongs to that target and writes an `AuditEntry`. Whether the actor may manage the target was already decided from Gateway's verified context (9.2). |
| `FeedService.AddSource(feed_id, catalog_source_id)` / `RemoveSource(...)` | Subscribe / unsubscribe. Writes the outbox row in the same transaction. |
| `FeedService.AddDestination` / `RemoveDestination` / `StartVerification` / `CompleteVerification` | Destination and grant lifecycle (see 9.1). `AddDestination` finds or creates the `Destination` and creates a `Pending` grant for the target chat. |
| ~~`FeedService.SetSchedule` / `ListSchedules`~~ | **Superseded (1.1, 7.2):** schedules live in the Scheduler (`SetDigestSchedule`), not in Distributor. |
| `FeedService.GetRunContext(feed_id, run_id, overrides, defaults)` | Creates the run's frozen `DigestRunContext` on the first call (overrides, then feed preferences, then the owner chat's defaults, then the CoreAI `defaults`; deliverable destinations only, i.e. a `Verified` grant on a `CanReceive` destination; personalization per 8.4) and returns the same snapshot on every later call with that `run_id`, ignoring the `overrides` and `defaults` sent by the retry. |
| `ContentService.StreamContent` (changed) | Gains `run_id`. When set, Distributor filters by that run's frozen `SourceIds`, not the live `FeedSource` rows. Empty `run_id` keeps today's behaviour. |
| `ContentService.ReadSourceSample(catalog_source_id, limit, since)` (new) | A bounded sample of one source's recent posts, for the source classifier (8.5). Internal only, needs no feed or run. |
| `DigestService.SaveDigest` (changed) | Gains `run_id`. Routing comes from the run's frozen `DestinationIds`; the old `destinations` map is ignored when `run_id` is set. Writes the digest and one `DigestDeliveryOutbox` row per destination in one transaction (6.1.1). A repeated `run_id` returns the existing digest id and writes nothing new. |
| `FeedService.ListTelegramGrantsToCheck(page)` / `SetGrantStatus(id, Verified \| Denied \| Revoked, reason)` / `SetDestinationCapability(id, CanReceive \| CannotReceive)` | Used by Gateway's verification worker, through CoreAI, for first checks of cross-chat grants and rechecks of both (9.1). |
| `FeedService.GetPendingDemand(page)` / `AckDemand(outbox_ids[])` / `GetDemandSnapshot(page)` | Read by CoreAI's `SourceDemandSyncHostedService` (6.3). |

**Subscribe and unsubscribe are phrased for humans at the CoreAI layer, not here.** These RPCs take ids. Resolving "@meduzalive" or "the second one in my list" to an id is CoreAI's job (section 8).

### 6.3 Source demand (superseded 2026-11-14: the crawler owns it, CoreAI decides)

The crawler keeps wanted / not wanted (`SourceDemand`, version-gated, step 1). Distributor stores no demand; it only reports whether a source is used ([1.1](#11-v1-simplifications-owner-2026-11-14)).

```
subscribe:    CoreAI ─RegisterSource─▶ Crawler ─AddSource─▶ Distributor ─ApplyDemand(wanted, v=now)─▶ Crawler
unsubscribe:  CoreAI ─RemoveSource─▶ Distributor → still_used?  no ─ApplyDemand(not wanted, v=now)─▶ Crawler
every N min:  CoreAI ─ListUsedSources─▶ Distributor ─full snapshot (used = wanted, others = tombstones)─▶ Crawler
```
**Note:** CoreAI issues the versions (UTC ticks), so the crawler's "older version never overwrites newer" rule still holds. A rare race between two concurrent changes is repaired by the next full snapshot, which also clears the crawler's `Version = 0` seed demand.

### 6.4 Multi-user changes to existing logic

- `ContentDataProvider.GetContentSnapshotAsync` gains an optional source-id set, taken from the run's `DigestRunContext`.
- `DigestGrpcService.ResolveDestinations` reads the run context instead of `AppSettings.DeliveryDestinations`. The config fallback stays only while `run_id` is empty (old callers during rollout) and is removed in cleanup. **Superseded (step 2):** `Delivery:Destinations` was deleted outright; a save with no `run_id` and no request map routes to the seeded setup's `Verified` destinations.
- Citation resolution (`IDigestDocumentProcessor`) is unchanged. It already works per content id.

### 6.5 Seed

An idempotent startup seeder runs when there are no chats. Reading config, it creates:

1. the **operator user**, its Telegram identity and its private `Chat` (from a new `Seed:OperatorTelegramId` setting, today's `RecurringJobs` `UserId`), with its self-destination and a `Verified` self-grant;
2. the **default feed** (`IsDefault = true`, a fixed well-known id), owned by the operator's private chat, `CreatedBy` = the operator;
3. its Telegram destination from today's `Delivery:Destinations`. Production today delivers to `100000001` (`DistributorService.Service/appsettings.Production.json:12`), which **is** the operator's private chat, so the seed reuses that chat instead of creating a second one. Any other address gets its own `Chat` row with `Kind = Unknown`, a grant marked `Verified` because the operator configured it, and its real kind is filled in by Gateway (`getChat`) before any action can target it;
4. `FeedSource` rows for **every** existing `ContentSource`, which pins all currently crawled channels through ordinary demand;
5. the email destination from `Delivery:Destinations`, when set, with a `Verified` grant for the operator's chat;
6. a `FeedSchedule` from the Scheduler's current digest cron (copied into a `Seed:DefaultFeedCron` setting).

After the seed, the default feed has the same sources, content window and routing as today's digest. This is the compatibility anchor for every step below. The output text is not reproducible (it is LLM prose), so compatibility is checked on inputs and routing, never on the text.

### 6.6 Source-identity migration

The order matters, and each part is a separate deploy inside step 2:

1. Distributor consumes `catalog_source_id` when present and stores it on `ContentSource`.
2. The backfill needs no call to the crawler. On every start the crawler republishes a `ContentSource` metadata message (with `catalog_source_id`) for every `Active` source, so step 1 links every crawled row by `(SourceType, ExternalId)` from Kafka alone. Rows still unlinked after that belong to channels the crawler no longer crawls, and stay unlinked until one is subscribed again.
3. The unique index switches from `ExternalId` to `(SourceType, ExternalId)`, and `CatalogSourceId` becomes unique.

## 7. SchedulerService

### 7.1 Workers

The single Hangfire server is split in two: a **digest server** that serves only the `digest` queue with `WorkerCount = 1` in v1, and a **maintenance server** for `cli-update`, `backup` and `default`. A digest backlog can then never delay backups. More digest workers is a config change once the host can carry them, and the cap applies to the whole deployment, because v1 runs a single Scheduler replica.

### 7.2 Recurring digests (the Scheduler owns the schedule)

Owner's decision (2026-11-14, 1.1): a digest setup in Distributor holds no schedule. The Scheduler is the only place a digest's cron lives, and CoreAI sets it there by the setup id.

```
CoreAI ─CreateDigestSetup─▶ Distributor → digest_setup_id
CoreAI ─SetDigestSchedule(digest_setup_id, cron, time_zone, enabled)─▶ Scheduler ─AddOrUpdate("digest-setup:{id}")─▶ Hangfire
cron fires ─▶ DigestHangfireJob(DigestRunArgs { DigestSetupId }) ─TriggerDigest(digest_setup_id, run_id)─▶ CoreAI
```
**Note:** the Scheduler stores only the setup id and when to run it. Sources, destinations and owner are read from Distributor at run time, through CoreAI.

- **RPCs on `JobSchedulerService`:** `SetDigestSchedule(digest_setup_id, cron, time_zone, enabled)` (validates the cron and the IANA zone, `AddOrUpdate` with that zone, or `RemoveIfExists` when disabled), `RemoveDigestSchedule(digest_setup_id)`, `GetDigestSchedule(digest_setup_id)`, `ListDigestSchedules(page)`. All idempotent.
- **Job:** id `digest-setup:{digestSetupId}`; `DigestHangfireJob.ExecuteAsync(DigestRunArgs args, PerformContext? ctx, CancellationToken)`, where `DigestRunArgs { DigestSetupId, Overrides? }` is serialized by Hangfire, so the args **are** the job metadata. `DigestTriggeredAt` keeps its meaning (stamped on the first execution, replayed on retries).
- **Order and orphans.** CoreAI creates the setup first and the schedule second, and on delete removes the schedule first and the setup second. If a step fails in between, the job's next run gets `FailedPrecondition`/`NotFound` from `GetRunContext` (through CoreAI), and the job **removes its own recurring entry** instead of retrying forever.
- **The dashboard is not hidden truth any more:** an edit there is the real schedule. CoreAI reads it back with `GetDigestSchedule` when a person asks "when does my digest run?".
- `RecurringJobs` config keeps only `CliUpdate` and `Backup`. Step 5 removes the legacy `digest:{userId}` id and creates `digest-setup:{seeded id}` in the same deploy (renaming a recurring job leaves the old one running otherwise).

### 7.3 One-off runs (new)

| RPC | Behaviour |
|---|---|
| `EnqueueDigestRun(feed_id, requested_by (ActorRef), idempotency_key, from?, to?, city?, language?, sections[]?, destination_ids[]?)` | `BackgroundJob.Enqueue<DigestHangfireJob>` on the `digest` queue. Returns `run_id` (the Hangfire job id). The `idempotency_key` (e.g. `gateway:{chatId}:{messageId}`) is stored as a job parameter and indexed, so a repeated request returns the existing `run_id` instead of a second run. |
| `GetDigestRun(run_id)` | State from Hangfire's monitoring API (Enqueued, Processing, Succeeded, Failed, with attempt count and last error), plus the digest id on success. |
| `ListDigestRuns(feed_id, page)` | Recent runs for a feed, for `/digest_status` and later the web UI. |
| `CancelDigestRun(run_id)` | `BackgroundJob.Delete`. |

`DigestTriggeredAt` keeps its meaning: it is stamped on the first execution and replayed on retries. When `from`/`to` are given, they replace the computed window and the anchor only drives the title date.

The old `EnqueueDigest`/`RemoveDigestJob` RPCs are deprecated, kept for one release, then removed in cleanup.

## 8. CoreAI and GatewayService

### 8.1 Digest by feed

`TriggerDigestRequest` gains `feed_id`, `run_id`, and optional `content_from`, `content_to`, `city`, `language`, `sections[]`, `destination_ids[]`. CoreAI calls `Distributor.FeedService.GetRunContext(feed_id, run_id, overrides, defaults)` once at the start, where `defaults` are its current `DigestSettings` and the computed default window. Distributor resolves each value in order (the request override, then the feed preference, then the owner chat's default, then CoreAI's default) and persists the result. CoreAI uses only what comes back, and passes `run_id` to `StreamContent` and `SaveDigest`. A retry gets the same frozen context, even after a CoreAI config change. The context step finally gets a real `userProfile`: the run's `Personalization` snapshot, as data. `Constants/DigestSections` still decides section order. `sections[]` only filters which content types are fetched.

### 8.2 The action layer (how "skills use the APIs" without tools)

```
Gateway ─ ActorContext{actor, conversation, verified target} + text ─▶ CoreAI ChatService
   CoreAI: ResolveContext → user_id, conversation/target chat ids (trusted)
           chat CLI (no tools) + svtlv-assistant skill + profile/memory as data
           ◀─ {"type":"reply","text":…}   or   {"type":"action","action":"subscribe","args":{"source":"@meduzalive"}}
           ActionExecutor: schema check → authorize(actor, target chat, feed) → workflow → gRPC calls → result
           result ─▶ C# reply template (localized) ─▶ Gateway
Gateway ─ /subscribe @meduzalive ─▶ CoreAI AssistantService.ExecuteAction ─▶ same ActionExecutor (no model call)
```
**Note:** the model's only power is choosing an action name and filling its arguments. Who is asking, which feeds they may touch, and every API call are decided by C# code, the same way the digest pipeline lets the model write prose while C# owns ids and links.

- **Skill.** A new step-style skill, `svtlv-assistant`, lives in `assets/claude/skills/`. It explains the action catalog and the output envelope, keeps the digest-only scope rule, and has a contract test that runs every example through the same validator as production (the pattern the `svtlv-digest-*` skills use). The existing chat guards stay: `OUT_OF_SCOPE`, `ApplyChatRestrictions`, env scrub, and no secrets in the image.
- **Action catalog (v1).** Each action is one class implementing `IAssistantAction` with its own arguments record and validator, registered keyed by name. Adding an action is new files only.

| Action | Arguments | Calls |
|---|---|---|
| `list_chats` | — | Returns `TargetDiscoveryRequired`; Gateway runs the bounded `/chats` discovery (8.3) |
| `manage_chat` | `chat` (title, `@handle` or a pick from `/chats`) | Returns `TargetAuthorizationRequired { chat }`; Gateway checks it live, stores it, and resubmits (8.3) |
| `list_feeds` | — | Distributor |
| `list_subscriptions` | `feed?` | Distributor (+ Crawler `GetSources` for crawl status: Pending, Active, Unjoinable) |
| `search_source` | `query` | Crawler `ListSources` (public sources only) |
| `recommend_sources` | `feed?`, `interests?` | Crawler `ListRecommendable` + Distributor popularity; ranking in C# (8.5; the Jev idea is open question 12) |
| `subscribe` | `source` (a Gateway-parsed `SourceReference`, picked by index, or a catalog id from a list), `feed?`, `content_type?` | Crawler `RegisterSource` → Distributor `AddSource` → Crawler `ApplyDemand` |
| `unsubscribe` | `source`, `feed?` | Distributor `RemoveSource` |
| `unsubscribe_all`* | `feed` | Distributor: clears that feed's `FeedSource` rows and pauses its schedule. |
| `stop_all_my_digests`* | — | Distributor: `unsubscribe_all` on every feed of the **target chat**. Never touches another chat's feeds, never deletes profile, memory or identities. |
| `setup_start` / `setup_answer` / `setup_back` / `setup_skip` / `setup_cancel` / `setup_finish` | step answer | Distributor `SetupService` (8.5) |
| `create_feed` / `rename_feed` / `delete_feed`* | name, … | Distributor |
| `add_destination`* / `remove_destination`* / `verify_destination` | channel, address / code | Distributor (+ Gateway membership check, see 9.1) |
| `set_schedule` / `pause_schedule` | `digest?`, time + days or cron, tz | Scheduler `SetDigestSchedule(digest_setup_id, …)` (7.2) |
| `run_digest` | `feed?`, `from?`, `to?`, `city?`, `sections?` | Scheduler `EnqueueDigestRun` |
| `digest_status` | `run?` | Scheduler `GetDigestRun` / `ListDigestRuns` |
| `remember` / `forget` / `show_memory` | text / id | `UserService.Remember` / `Forget` / `GetMemory` with `caller` (§14) |
| `update_profile` | language, city, time zone | `UserService.UpdateProfile(caller, …)` (§14) |

  \* Destructive actions need a confirmation turn. For `unsubscribe_all` and `stop_all_my_digests` the confirmation lists every affected feed and how many sources each loses.
  The executor stores the pending confirmation as a `PendingInteraction` (6.1), not in the in-memory chat session, and only an explicit "yes" (or a `/confirm` command) runs it.

- **Workflows.** Multi-call sequences such as subscribe (register in Crawler, add in Distributor, forward demand to Crawler) are C# classes, never sequenced by the model. Each step is idempotent (`RegisterSource`, `AddSource` and `ApplyDemand` all are), so a retry after a partial failure is safe. The user gets a clear reply when the source is unjoinable.
- **Feed resolution.** When `feed` is omitted, the action targets the default feed of the **target chat**. Names match that chat's feeds, and nothing else. In a private chat the target is the private chat itself until `manage_chat` switches it.
- **Two front doors, one result.** Every subscription task works both in plain-language dialog (the model picks the action) and through Telegram commands and buttons (no model call). Both end in the same `IAssistantAction`, so the result, the confirmation rules and the stored data are identical.

| Task | Dialog example | Command |
|---|---|---|
| First setup / re-setup | "set me up", "let's redo my settings" | `/setup` |
| What am I subscribed to | "what do I get?" | `/subscriptions` |
| Subscribe to one source | "add @meduzalive" | `/subscribe @meduzalive` |
| Unsubscribe from one source | "drop varlamov" | `/unsubscribe @varlamov_news` |
| Unsubscribe fully from one feed | "clear my morning feed" | `/unsubscribe all [feed]` (`unsubscribe_all`; with one feed, the feed can be omitted) |
| Unsubscribe fully from everything | "unsubscribe me from everything" | `/unsubscribe everywhere` (`stop_all_my_digests`) |
| Browse / get suggestions | "what tech channels do you have?" | `/sources [query]`, `/recommend` |
| Manage a channel or group from a private chat | "let's set up my Tech channel" | `/chats`, `/manage <chat>` |
| Step controls | "skip", "go back", "cancel", "yes" | buttons, `/cancel`, `/confirm` |

- **Gateway commands.** `/chats`, `/manage <chat>`, `/setup`, `/subscriptions`, `/subscribe`, `/unsubscribe <source | all [feed] | everywhere>`, `/sources [query]`, `/recommend`, `/feeds`, `/digest [args]`, `/digest_status`, `/schedule`, `/remember`, `/forget`, `/confirm`, `/cancel`. They are parsed in Gateway and sent to `AssistantService.ExecuteAction` without a model call. `/digest` stops calling `TriggerDigest` directly with a 1-hour deadline. It becomes a `run_digest` action that enqueues and replies at once with the run id. The persistent `idempotency_key` replaces the in-memory per-user dedupe, and the "a digest is already running" check keys on the target feed, so two admins of one channel share it.

### 8.3 Gateway trusted context

Gateway stops dropping updates that are not plain messages. It handles four Telegram update kinds, listed explicitly in `allowed_updates` so the set is pinned (only `chat_member` is excluded by default, and v1 does not need it; [getUpdates](https://core.telegram.org/bots/api#getupdates)):

| Update | What Gateway does |
|---|---|
| `message` (private, group, supergroup) | Normal entry. A `migrate_to_chat_id` service message calls `ChatService.MigrateChat` instead. |
| `channel_post` | Only an explicit `/command` reaches CoreAI. Every other post is ignored, so published content is never read as configuration. |
| `callback_query` | Acknowledged at once (8.5), then dispatched with the **clicker** as actor. |
| `my_chat_member` | The bot was added, promoted, demoted or removed. Calls `ChatService.SetBotMembership`, which also updates the chat's self-destination capability (9.1). The user who made the change goes to `AuditEntry` as the performer; their role is not inferred from it. |

`ChatMessageRequest` gains an `ActorContext`, built only by Gateway:

```
ActorContext {
  provider: "telegram", update_kind, update_id, message_id?, callback_query_id?,
  actor:        { kind: User, external_id: from.id, username, first_name, last_name, language_code, is_bot, is_premium }
              | { kind: Chat, external_id: sender_chat.id },
  conversation: { external_chat_id: chat.id, kind, title, username, is_forum, message_thread_id? },
  target:       { external_chat_id, kind, title, actor_role, verified_at }
                  (= conversation, unless a ConversationTarget selects another chat and it passed the live check),
  source_refs:  [ { source_type, telegram: { username | invite_hash }, external_id?, title_hint? } ],
  raw_metadata: { every other provider field, stored, never trusted }
}
```

**Source references are parsed in Gateway.** Gateway reads the links in a message from Telegram's own message entities (`url`, `text_link`, `mention`), the argument of `/subscribe`, and the origin of a **forwarded channel post** (which gives the channel id, and its username when public). It turns them into `source_refs`: `t.me/name`, `https://t.me/s/name` and `@name` become `username`; `t.me/+HASH` and `t.me/joinchat/HASH` become `invite_hash`. For a public username it may call the Bot API `getChat(@name)` to fill `external_id` and reject a user or bot early. The model never parses a link. In dialog it refers to a reference by index (`"source": "ref:1"`), and CoreAI maps that back to Gateway's parsed value. A forwarded post from a private channel with no username gives no subscribable reference, so Gateway asks for an invite link. The crawler then verifies and saves (5.4).

**The selected target is authorized lazily.** Gateway never scans every chat the bot is in on an ordinary message. Per message it reads the conversation's `ConversationTarget` (through CoreAI) and checks only that one chat (cached). If the check fails, Gateway clears the target and **aborts the request** with a message saying access to that chat was lost. It never falls back and runs the request against the private chat, because `/unsubscribe everywhere` meant for a channel must not empty the user's own feed. A new selection applies from the next request on.

| How the target changes | What happens |
|---|---|
| `/chats` | Gateway pages `ListBotChats` through CoreAI, checks the user in each page (bounded, cached), records each answer as a `ChatMembership` observation, and shows the manageable ones as buttons. |
| `/manage <chat>` or a `/chats` button | Gateway checks that one chat live, then calls `SetConversationTarget`. |
| "let's set up my Tech channel" (dialog) | The model proposes `manage_chat`. CoreAI cannot ask Telegram, so it returns `TargetAuthorizationRequired { chat }` instead of acting. Gateway checks it, stores the target and **resubmits** the original request with the new verified target. Gateway still needs no inbound API. |

**Response contract.** Today `ChatResponse` is `(ResponseText, Success)` only (`Gateway.Business/Models/ChatResponse.cs:3`). Step 6a replaces it with a typed result: `{ text, success, choices[] (label, token), edit_message_id?, outcome }`, where `outcome` is `Done`, `TargetAuthorizationRequired { chat }` or `TargetDiscoveryRequired`. The same contract serves dialog and `AssistantService.ExecuteAction`.

**Idempotency comes from the provider's update identity.** Run and action idempotency keys are built from `update_id` (and, for a button, the consumed `PendingInteraction` token), never from `message_id`: many callbacks arrive on one bot message, and a channel post and a group message can share message ids across chats.

**Authorization by chat kind.** All of it is decided in Gateway from Telegram's answers, never from the model or from stored rows:

| Where the command comes from | Allowed when | Notes |
|---|---|---|
| Private chat, about itself | `from.id == chat.id` and `from.id` is in `AllowedUserIds` | The person is the chat. |
| Private chat, managing chat X | as above, **and** live `getChatMember(X, from.id)` is creator or administrator | X must be a chat the bot is in. This is how channels are set up: setup dialogs, buttons and recommendations stay out of the public channel. |
| Channel post | `sender_chat.id == chat.id`, the chat is in `AllowedChatIds`, and the text is a `/command` | Only admins can post in a channel. This branch never calls `getChatMember`: that call takes a **user** id, and here the actor is the channel. |
| Group / supergroup, named user | the chat is in `AllowedChatIds`, the bot is an admin of the group, live `getChatMember(chat, from.id)` is creator or administrator, and the text is a `/command` | Bot admin is required because `getChatMember` is only reliable then ([getChatMember](https://core.telegram.org/bots/api#getchatmember)). Anyone else gets **nothing**: no assistant, no digest chat, no actions. |
| Group, anonymous admin | `sender_chat.id == chat.id`, the chat is in `AllowedChatIds`, the bot is an admin of the group, and the text is a `/command` | Telegram shows the group itself as sender. Allowed for **that** group only. |
| Anything else with `sender_chat` | rejected | Linked-channel auto-forwards (`is_automatic_forward`), posts sent "as a channel" into a group. A `sender_chat` actor can never manage a different target. |
| Button click | the clicker passes the same check again for the bound target | In a channel or group any reader can click (9.2). |

A failed or ambiguous `getChatMember` lookup **fails closed**. Admin answers are cached briefly (e.g. 60 s) per `(chat, user)`, and every answer is also sent to Distributor as a `ChatMembership` observation.

**Allowlists.** `AllowedUserIds` keeps today's meaning for people. A new `AllowedChatIds` gates commands typed **inside** a group or channel, and an empty `AllowedChatIds` means none, not all. Managing a chat from a private chat needs only an allowed user who is a live admin of it.

**Keys, by what they protect.**

| What | Keyed by | Why |
|---|---|---|
| Chat sessions, setup drafts, `PendingInteraction` | `(provider, actor kind + id, conversation, target, mode)` | Admin A's private dialog about channel X must never resume for admin B, or inside the channel. Today `InMemoryChatSessionManager` keys `{sourceType}:{userId}` only. |
| "Digest already running", run quotas, feed caps | target chat / feed | Two admins of one channel share one run. |
| Memory and profile injection | the acting **user**, only when the target **is** that user's private chat | Never injected into a group or channel call, and never while managing another chat from a private chat, so the model cannot copy personal memory into a channel's sources or preferences. Channel management sees only the target chat's settings. |

### 8.4 Whose profile personalizes a digest

Memory belongs to a user, and feeds belong to chats, so the rule joins the two. A digest is personalized with user U's profile and memory only when:

1. the feed's owner chat is U's **private** chat (`Chat.PrivateUserId == U`), and
2. **every** destination of the feed is that private chat or a mailbox U verified.

Any other feed (one owned by a group or channel, or one that also delivers somewhere else) uses only the feed's and owner chat's preferences (language, city, sections), and `Personalization` is empty. Being an admin of a channel never brings that admin's memory into the channel's digest. One user's memory never ends up in a digest someone else reads.

### 8.5 Setup, re-setup and recommendations

Setup is a guided flow for a new user, and the same flow lets an existing user review and change everything. It's a **C# state machine**. The model never decides the next step. In dialog, the model only turns a free-text answer into the current step's structured answer, and C# validates it. With commands, each step is a message with inline buttons.

```
/setup or "set me up"
  └▶ language ─▶ city / time zone ─▶ interests ─▶ recommended sources ─▶ schedule ─▶ review diff ─▶ confirm
        every step: [skip] [back] [cancel]          (pick / unpick)                    (+added −removed)
  confirm ─▶ ONE atomic commit: profile + FeedSource diff + FeedSchedule + demand outbox
  cancel / expiry / back ─▶ nothing is written
```
**Note:** nothing changes until the final confirm. Until then the user is editing a draft. On confirm, everything is saved together in one transaction, so a half-finished setup never leaves half the subscriptions applied.

**Setup state (Distributor, persisted).** `SetupState { SetupId, ActorUserId, ConversationChatId, TargetChatId, FeedId, Step, Revision, BaseFeedRevision, Draft (jsonb), CreatedAt, ExpiresAt }`. **Setup always edits the target's profile.** For a user's own private chat that is the `User` (language, city, time zone, `User.Metadata.interestsText`). For a group or channel, managed from an admin's private chat, it is the `Chat` (`Chat.Language`/`City`/`TimeZone`, `Chat.Metadata.interestsText`); the admin's own profile and memory are neither read nor written. Setup can span hours, so it can't live in CoreAI's in-memory chat session (30-minute sliding TTL, `InMemoryChatSessionManager.cs`). A `SetupService` gRPC on Distributor exposes `Start`, `Answer`, `Back`, `Skip`, `Cancel`, `Finish`. Each one takes the expected `Revision` and returns the new one, so a stale or duplicated answer is rejected. `Finish` also checks `BaseFeedRevision`: if the feed changed meanwhile (say a `/subscribe` from another chat), it shows the new diff instead of overwriting.

- **First setup.** After the allowlist check, a new user's first message or `/start` creates their user, private chat, its destination and its default feed (`ResolveContext`), and offers setup. When the bot is added to a channel or group, Gateway tries to tell the admin who added it, in their private chat, that `/manage <chat>` sets it up. That is **best-effort**: a bot cannot message someone who never started it, so where it can post, it also leaves a short note in the chat with a `t.me/<bot>?start=manage_<token>` deep link ([sending messages](https://core.telegram.org/bots/tutorial#sending-messages)) that opens the private chat with `/manage` for that chat preselected. The link is a convenience only: the live admin check still runs. The generic `/start` greeting still answers before the ACL check, as today (`MessageProcessor.cs`), but nothing personalized does.
- **Re-setup.** `/setup` starts the draft from the target's current profile, subscriptions and schedule. Every step shows the current value as the default. The review step shows only the diff (`+ added`, `− removed`), and "start over" (an empty draft) needs its own confirmation.
- **Unsubscribe fully** means `unsubscribe_all` on one feed, or `stop_all_my_digests` on every feed of the target chat. It clears subscriptions and pauses schedules. It never deletes the profile, memory or identities, and it never changes another chat's feeds. Deleting a user's or chat's data is a separate, later feature.

**Interests and the taxonomy.** Recommendations match the **target's** interests (the user's for a private chat, the chat's for a group or channel) against source tags. The tag vocabulary is a **configurable taxonomy** (a list of tag keys with labels per language). It lives in CoreAI config, is passed to the model as input, and is never hardcoded as an enum. The model maps the user's free text to taxonomy keys, and C# drops unknown keys without rejecting the whole answer. The raw interest text is kept on the target too (`User.Metadata.interestsText` or `Chat.Metadata.interestsText`), so a later taxonomy can re-map it.

**Classifying catalog sources.** A no-tools CoreAI step skill, `svtlv-source-classify`, reads a source's title, `About` and a bounded sample of recent posts. It returns `{ languages[], tags[], description }` (every language in at least 20 % of the sample, main first, at most 3), validated against the taxonomy, and CoreAI writes the result with `Crawler.SetSourceMetadata`. Rules:
- It is **eventual**. A new source may have no posts until demand makes the crawler start it, so subscribe and setup never wait for it. Until then, ranking uses title and `About` only. The classifier runs again once a sample exists.
- Posts come from Distributor (`ContentService.ReadSourceSample`), so the crawler gains no AI dependency.
- Last write wins. After the tag list, prompt or model changes, the operator triggers a re-classification of **every** source (at most ~500), a bounded Scheduler job that only calls CoreAI.
- A one-time backfill classifies the seeded sources.

**Ranking (C#, deterministic).** Candidates come from `Crawler.ListRecommendable`: public sources only, excluding ones the feed already has. **`Released` sources are included**: the account never leaves a channel, so they are still joined and a resubscribe is instant. Only `Unjoinable` and `Failed` sources are left out. Order:
1. tag overlap with the target's interests;
2. language: the target's language is the source's **main** language (full match), or only one of its other languages (half match);
3. popularity: the number of feeds subscribing, a public aggregate that never names subscribers.

The model only writes the short "why" line for each suggestion. Private (invite-link) sources are never recommended.

**Idea to discuss in the 6b plan, not decided: TypeSafe Jev as the decision engine.** Instead of the CLI skill above, classification, interest mapping and recommendations could use TypeSafe's **Jev** decision model (the provider agrouter already uses, `api.typesafe.ai/v1/systemone`) through a C# `IDecisionClient` in CoreAI. Jev is type-safe: CoreAI sends a **state** (facts) and **closed questions with option lists**, and every answer is one of the listed options, so a made-up tag, language or source id can't happen at all. It gets no tools and writes no prose.

```
CoreAI ── state + questions(options) ──▶ Jev ── chosen options ──▶ CoreAI (C#) ──▶ gRPC writes
```
**Note:** in this idea the model only chooses among options C# built; C# still checks the answer and makes every write.

| Decision | State sent | Questions (options) | Result |
|---|---|---|---|
| Interest mapping | the target's free-text interests, its language | which taxonomy keys apply | interest tags |
| Source classification | title, `About`, a bounded sample of posts | languages (main first); topics (taxonomy keys) | `SetSourceMetadata(languages, tags)` |
| Recommendation | interests, language, current sources, candidates with tags and popularity | which candidates to suggest, in order, at most K; which interests each matches | ordered suggestions; the "why" line becomes a C# template from the matched tags |

Points the 6b plan has to settle if this idea is taken: the API key would be the first secret CoreAI holds (its CLI child can read the parent's environment); Jev's request limits (32k per question / 64k per request without long-context mode) bound the post sample; it writes no `Description`; and the deterministic C# ranking above stays as the fallback. See open question 12.

**Defaults.** The recommendations step shows the top results **preselected**, so one "Subscribe all" accepts them. If the user skips interests, the step offers the **most popular** public sources (by the number of feeds subscribing), capped at the top K within the feed's source limit. Nothing is subscribed without the final confirm.

**Telegram buttons and callbacks.** Gateway today drops every update that isn't a message (`TelegramBotHostedService.cs`, `if (update.Message is not { } message) return;`), and its reply type is text only (`ChatResponse(string ResponseText, bool Success)`). So step 6a adds (and 6b reuses):
- a response contract that carries **choices** (`ChatResponse` gains a list of `{ label, token }` button rows and an optional "edit previous message" id), used by both doors, so dialog answers can also offer buttons;
- `CallbackQuery` handling: **every** callback is acknowledged at once with `answerCallbackQuery`, since the client shows a progress state until it is ([CallbackQuery](https://core.telegram.org/bots/api#callbackquery)), even an invalid or expired one, and then dispatched as the same typed action;
- opaque button tokens, because Telegram limits `callback_data` to 1–64 **bytes** ([InlineKeyboardButton](https://core.telegram.org/bots/api#inlinekeyboardbutton)) (capped on UTF-8 bytes, not characters). A token maps to a `PendingInteraction` row (6.1) bound to actor, chat, kind, `Revision` (for setup, the `SetupId` and step revision) and expiry. It is consumed idempotently. Every callback rechecks the allowlist, that the clicker (`callback_query.from`, always a real user) is the bound actor, and, for a group or channel target, that the clicker is still its admin (8.3). Buttons are therefore offered only on **User-bound** interactions. A confirmation bound to a **Chat** actor (a channel post, an anonymous group admin) has no clicker who can match it, so it is confirmed by `/confirm` from the same conversation and target, or by an admin through `/manage` in their private chat. A button from an old step can't apply a stale draft.

## 9. Security and access

### 9.1 Destination verification

| Destination | Verified when |
|---|---|
| Telegram private chat | Created by `ResolveContext` from a message whose `Chat.Type == Private` and `Chat.Id == from.Id`. The user just wrote to the bot, so its destination starts `CanReceive` and its self-grant `Verified`. If the user later blocks the bot, delivery just fails in Publisher as today; feeding that failure back into `Capability` is a later addition, not v1. |
| Telegram channel or group, for **its own** feeds | Two separate facts. *Capability:* the destination is `CanReceive` when a `my_chat_member` update makes the bot an admin with `can_post_messages` (channel) or a member allowed to send (group), confirmed with `getChatMember(chat, bot)`; a `my_chat_member` that removes or demotes the bot sets `CannotReceive` at once. *Permission:* the chat's self-grant is `Verified` from the start, because a chat routing to itself needs no one's consent. Being added only proves the bot is there, not who wanted it, so the **feed** is still created only by a verified admin (8.3). |
| Telegram chat used by **another** chat's feed | `add_destination` creates a `Pending` grant for the requesting chat. Gateway's `DestinationVerificationHostedService` (it owns the bot) polls `ListTelegramGrantsToCheck` through CoreAI and checks that the destination can receive **and** that the requester is a live administrator of it. It writes `Verified` or `Denied` with `SetGrantStatus` and tells the requester in their private chat. The other chat's own rows are never touched. |
| Rechecks | The same worker rechecks `Verified` cross-chat grants and every `CanReceive` chat destination e.g. hourly, catching anything a missed `my_chat_member` would have. The two checks are separate: a grant recheck asks again whether its requester is still an administrator of the destination chat and revokes the grant if not, even while the bot can still post there, so a receivable address never keeps alive a routing right its admin lost. Once noticed, revocation takes effect at once, because the outbox rechecks both before every send (6.1.1). |
| Email | `StartVerification` stores a short-lived hashed code and sends it through Publisher `SendNotification`. `CompleteVerification` succeeds within a bounded number of attempts and time window and marks **that chat's** grant `Verified` and the destination `CanReceive`; another chat adding the same mailbox verifies again. |
| Seeded addresses | The seed (6.5) marks the operator-configured Telegram and email destinations `CanReceive` with `Verified` grants, so today's routing works from the first run. Rechecks then keep the Telegram one honest. |
| Future channels | Each destination channel brings its own `IDestinationVerifier`, next to its Publisher module. |

Publisher stays delivery-only. It never decides who may receive what.

### 9.2 Access control

- The Gateway allowlist stays the gate. `AllowedUserIds` keeps today's semantics, as requested. Because an empty or missing list means "allow all", the Production config must list ids. A startup warning (and a contract test over `appsettings.Production.json`) flags an empty list. `AllowedChatIds` is new and fails closed (8.3).
- **Who may change a chat's feeds** is decided per action, from Telegram's live answer, by the rules in 8.3. No stored row grants it, so an admin removed in Telegram loses access within the cache window, and a `ChatMembership` observation can never be replayed into access.
- Every Distributor write takes the `ActorRef` and the `target_chat_id`, checks the feed belongs to that target, and writes an `AuditEntry`. CoreAI never sends an id taken from model output; the target comes from Gateway's verified `ActorContext.target`, which only Gateway can change after a live check (8.3).
- A disabled user (`UserProfiles.Enabled` false, in UserService, §14) cuts one person off without a config deploy; step 5 decides how CoreAI applies it. (`Chat.Status = Blocked` for one chat is superseded by 1.1.)
- The CoreAI image still holds no secrets or DB strings. Its new gRPC clients use internal compose addresses only, like `StreamContent` today. The documented Codex accepted risk (its read-only shell can read local files) is unchanged, and the model still cannot reach the network or any gRPC endpoint.

### 9.3 Cost and capacity

N feeds means N full pipeline runs over overlapping content. v1 accepts this, with three limits: a per-chat cap on feeds (default 3) and on sources per feed (default 50), the single digest worker (7.1), and one-off runs taking the same queue. The Telegram account join limit (about 500 channels) is a hard ceiling on the catalog, and the crawler never leaves a channel, so it only grows. An advisory crawler check, `telegram-join-limit`, counts every channel the account is in and goes Degraded at 80 % of the cap. MonitoringService's existing `crawler-service` target turns that into a Telegram + email alert. At the cap, Telegram's `CHANNELS_TOO_MUCH` pauses joining. A shared per-post evidence cache across feeds is the obvious later optimization. It is not a step here.

## 10. Extensibility checklists

| To add | You add (new files, plus one enum member or registration) |
|---|---|
| Source type (e.g. RSS) | `SourceType` member; `ISourceAdapter` + settings; a polling `BackgroundService` if pull-based; one registration. Distributor link provider (`IContentLinkProvider`) for its URLs. |
| Destination channel (e.g. WhatsApp) | Publisher's existing 8-item checklist (`content-summarize-hub.md`, *Adding a destination*) plus an `IDestinationVerifier`. Distributor needs no code: `Destination.Channel` is the wire key string. |
| Identity provider (e.g. Keycloak, WhatsApp) | One `ILoginProvider` class and one registration line in UserService (§14.2), plus an adapter in the caller that produces a trusted caller identity. No schema change, no proto change. |
| Chat provider (e.g. WhatsApp groups) | A `Chat.Provider` key, a mapping of its chat kinds onto `ChatKind`, an `IChatAuthorizer` (the provider's "is this person an admin" call) in the adapter that owns the provider, and its self-destination channel. No schema change. |
| User ↔ chat link (later) | A `UserChat(UserId, ChatId, Role)` table seeded from `ChatMembership` observations, for "my chats" across providers. Additive: authorization keeps asking the provider live. |
| User or chat metadata | A key in `UserProfiles.Metadata` or `UserIdentities.Metadata` (UserService) or `Chat.Metadata`, promoted to a column when it is queried. |
| Assistant action | One `IAssistantAction` class + args record + validator, a skill catalog entry, and a contract-test example. |

## 11. Implementation steps

Each step ships on its own and keeps today's behaviour until the step that turns the new behaviour on. Steps 1–4 each prepare **one service**; step 5 is where CoreAI connects them. Every step updates the matching `docs/architecture/*.md`, and AGENTS.md when a cross-service rule or start order changes.

```
1 Crawler catalog ──▶ 2 Distributor ──┬──▶ 5 CoreAI wiring ──▶ 6a Actions + commands ──▶ 6b Setup + recommendations ──▶ 8 Cleanup
                      3 UserService ──┤                         └──▶ 7 Memory in chat ───────────────────────────────────┘
                      4 Scheduler ────┘
```
**Note:** steps 2, 3 and 4 each prepare one service with no caller and change nothing users see; they don't depend on each other. Step 5 needs all three and is the first to turn new behaviour on. 6b builds on 6a's actions and buttons. Memory in chat (7) only needs 6a's chat plumbing and can run alongside 6b. Cleanup (8) waits for everything.

### Step 1 — Crawler source catalog
**Depends on:** none

**Status: done** (2026-11-05). Plan: `docs/plans/completed/20261104-crawler-source-catalog.md`; how it works now: `docs/architecture/content-summarize-hub.md`, *Crawler source catalog*. Nothing calls `SourceCatalogService` in production until step 5.

- New `Svtlv.CSH.CrawlerService.Data` project (EF Core, `IDbContextFactory`), DB `svtlv_csh_crawler`, migrations, `Sources`/`SourceDemand`/`SourceState`/`SourceMetadata` (columns only; filled in 6b). A follow-up, `docs/plans/completed/20261112-crawler-source-identity.md`, made the Telegram id the only, write-once key and removed the alias table and merges. `SetSourceMetadata` and `ListRecommendable` RPCs.
- `ISourceAdapter` + Telegram adapter from the existing managers. One reconciler replaces the three start-time `SubscribeAsync` calls, with central News/Blog routing by catalog `ContentType`, desired vs observed state, and start/stop of the real crawl on every change (never leaving a channel).
- One-time seed in an EF migration from today's `SourceThreads`, with `Version = 0` demand that the first complete snapshot (step 5) clears. `Processors[].SourceThreads` is deleted from config in this step.
- `SourceCatalogService` gRPC + Contracts project. `catalog_source_id` on both Kafka envelopes.
- Ops: `init_db.sh`, compose connection string, backup DB list, `ComposeContractTests`.
- **Done when:** the crawler runs from the DB with the same channels as before and no channel list in config, a channel registered through `RegisterSource` + demand is joined without a restart, and Kafka messages carry `catalog_source_id`.

### Step 2 — Distributor: digest setups, APIs, seed
**Depends on:** 1

**Status: done** (2026-11-16). Plan: `docs/plans/completed/20261114-distributor-digest-model.md` (it applies [1.1](#11-v1-simplifications-owner-2026-11-14)); how it works now: `docs/architecture/content-summarize-hub.md`, *Distributor digest setups*. Nothing calls `DigestSetupService` or `StartDigestRun` in production until step 5; today's digest reads its Telegram address from the seeded setup. Not yet checked on a real Postgres copy of production or after the deploy: the plan's *Post-Completion* lists those checks.

Distributor only. Every new table and RPC lands here with no caller yet; CoreAI connects them in step 5. Nothing changes for users.

- Tables: `DigestSetup` (owned by a **login reference**, many per person, named, with language/city/sections; **no schedule**), `DigestSetupSource`, `DigestSetupDestination`; `ContentSource.CatalogSourceId`; `Digest` becomes one row per run (setup id, run id, frozen sources and destinations, `PublishedAt`). No chat, demand, outbox or user tables.
- gRPC: `DigestSetupService` (setups, sources with usage answers, destinations); `DigestService.StartDigestRun`, `run_id` on `StreamContent` and `SaveDigest`. Every setup write takes `caller_identities` (a list) and checks the owner is in it.
- Seed by EF migration: today's digest as setup `Daily digest` owned by `telegram:100000001`, the 16 crawler-seed channels, Telegram delivery. `Delivery:Destinations` config is deleted; today's digest path reads the seeded setup.
- Host bindings for 5100/5300/5400 moved to `127.0.0.1`, pinned by `ComposeContractTests` (3.3).
- **Done when:** after the seed the setup holds every current source and the operator's destination; every new RPC is tested (owner check, frozen run, one `Digest` per `run_id`, re-publish when `PublishedAt` is empty); today's digest, crawl and delivery run unchanged.

### Step 3 — UserService
**Depends on:** none

**Status: done** (2026-11-19). Plan: `docs/plans/completed/20261118-user-service-step-3.md`. The owner simplified it on 2026-11-18: UserService is the only source of people, and step 3 has no Keycloak, merge or admin API. How it works now: `docs/architecture/user-service.md`. Nothing calls `UserService` in production until step 5.

UserService only ([§14](#14-userservice-step-3)). A new service with no caller yet; CoreAI connects it in step 5. Nothing changes for users.

- **The Keycloak experiment** (done 2026-11-18, bootstrap plan Task 6) settled open question 13 for the later plan: user attribute `telegram_id`, username `telegram-{id}`. It changes no step 3 code. The realm settings it needs (the `svtlv-user-service` client and the `telegram_id` attribute) are hand-set, recorded in `.github/DEPLOYMENT.md`, and unused in step 3.
- New `src/Services/UserService/` projects (`Svtlv.User.{Business,Contracts,Data,Service}`), DB `svtlv_users` (`UserProfiles`, `UserIdentities`, `UserMemory`) with EF migrations at startup, gRPC `UserService` on **5900** (container-internal, no host port, no reflection), health checks on 8081.
- A login provider registry (`ILoginProvider`; only `telegram` is built in). A later provider is one class plus one registration line.
- **Seed** (added 2026-11-22): the migration `SeedOperatorUser` writes the operator as a user (`Example Operator`, `ru`, `Tel Aviv-Yafo`, `Asia/Jerusalem`), the login `telegram:100000001` and 7 memory items, with fixed ids (`OperatorUserSeed`). Step 5's owner sweep resolves the seeded `Daily digest` owner to this user.
- Seven caller-scoped RPCs (14.3): `ResolveUser`, `CreateUser` (from the caller's own login, idempotent, guarded by a lock and a unique index), `GetMe`, `UpdateProfile`, `GetMemory`, `Remember`, `Forget` (caps 50 × 500). No request has a user id. `Caller` field 3 and the name `actor_token` are reserved for the step 5/6a actor token (14.5).
- Ops: `init_db.sh`, compose service with the DB connection string only, one deploy secret (`SVTLV_USERS_DB_CONNECTION_STRING`), `BackupSettings:Databases`, a Monitoring target, `ComposeContractTests`, `BackupDatabasesContractTests` and a target pin test.
- **Done when:** the service runs in compose with no host port, migrates, is backed up and monitored; `CreateUser`, `ResolveUser` and `GetMe` work for `telegram:100000001`; one Telegram id gives one user under repeats and 20 parallel calls; memory caps hold; every RPC acts only on its caller (caller-scope tests and the proto contract test); a fake provider works end to end; every RPC has error-path tests; nothing else changes.

### Step 4 — Scheduler: split servers, digest schedules, one-off runs
**Depends on:** none

Scheduler only. The Scheduler never calls Distributor or UserService, so steps 2, 3 and 4 do not depend on each other and can be built in any order.

- Split digest and maintenance Hangfire servers (7.1). This part is live at once.
- `SetDigestSchedule` / `RemoveDigestSchedule` / `GetDigestSchedule` / `ListDigestSchedules`, `DigestRunArgs { DigestSetupId }` and the `digest-setup:{id}` job (7.2); `EnqueueDigestRun` / `GetDigestRun` / `ListDigestRuns` / `CancelDigestRun` with idempotency keys (7.3); the self-removing job when its setup is gone.
- CoreAI's contract gains the new `TriggerDigestRequest` fields (8.1) as proto only. Nothing calls `SetDigestSchedule` or `EnqueueDigestRun` until step 5, so no setup job exists yet and nothing needs a switch: until CoreAI reads `digest_setup_id`, such a run would build today's full digest.
- The legacy `digest:{userId}` job keeps running.
- **Done when:** backups and CLI updates run on their own server while a digest runs; setting, changing, disabling and removing a schedule gives exactly one `digest-setup:*` job or none, with the given time zone; a job whose setup is gone removes itself; a one-off run is visible and retryable in the dashboard with its original window; and the legacy digest job runs as before.

### Step 5 — CoreAI connects everything
**Depends on:** 2, 3, 4

The first step where the new pieces run in production. CoreAI starts calling Distributor's new APIs, carries demand to the crawler and serves the Scheduler's schedules.

- `TriggerDigest` by setup (8.1): `digest_setup_id`/`run_id`/overrides, `GetRunContext` once at the start (with the schedule's time zone and window as defaults), `run_id` passed to `StreamContent` and `SaveDigest`. The context step receives the owner's profile from UserService under the 8.4 rule as restated in §14.6 (profile fields only; memory arrives in step 7).
- Every setup call carries the caller's identities, resolved by `UserService.ResolveUser` (§14.4), with `user:{uuid}` first; the Scheduler's runs carry none and need none (they only read). New setups are created under `user:{uuid}`. Creating a setup is two calls in order: `CreateDigestSetup` in Distributor, then `SetDigestSchedule` in the Scheduler (7.2).
- **Owners move to the general user id.** Distributor gains the operator RPC `DigestSetupService.ReassignOwner(from_owners[], to_owner)`: every setup (live and deleted) owned by any string in `from_owners` goes to `to_owner` in one unit (one `SaveChanges`); a name clash gets a deterministic suffix (`Daily digest (2)`); a dry run first; idempotent. It is **not a caller-scoped call**: it does not use the `caller_identities` ownership rule on its `from` side, because after a merge the survivor's identities no longer list the deleted user's `user:{uuid}`. It is authorized as an operator action (14.7), and the sweep below uses it with one `from` string. Then a **one-time sweep** in CoreAI: list the distinct login owners in Distributor, resolve or create each owner's user in UserService from the owner's own login (`CreateUser(caller)`; for `telegram:100000001` that is the operator's own user; there is no Keycloak user in this step), and reassign `telegram:{id}` → `user:{uuid}`; the same reassign runs whenever CoreAI later resolves a person who still owns setups under a login. After it, the seeded setup is owned by the operator's `user:{uuid}`.
- **Open item: actor token** (14.5). UserService trusts its caller in step 3. The step 5 plan decides, with step 6a, how Gateway signs `{caller identity, chat, expiry}`, how CoreAI forwards it in `Caller` field 3, and whether UserService needs a chat check and where its second value comes from.
- **Open item: UserService calls that have no Gateway caller.** The one-time owner sweep above, and the Scheduler run that reads the setup owner's profile for 14.6, have no Gateway actor. The owner of that setup is a `user:{uuid}`, which a caller-scoped RPC cannot name. The step 5 plan settles how these calls are made (for example a service principal in the later admin API, 14.7).
- **Demand to the crawler** (6.3), the first production caller of `SourceCatalogService`: the subscribe/unsubscribe workflows call `ApplyDemand` from `AddSource` / `RemoveSource.still_used`, and a `SourceDemandSyncHostedService` sends a full snapshot every N minutes from `ListUsedSources`; the first one clears the seed's `Version = 0` demand.
- **The seeded setup gets its schedule.** In one deploy CoreAI calls `SetDigestSchedule(seeded digest_setup_id, "0 4 * * *", "Etc/UTC", enabled)` and the config-seeded legacy `digest:{userId}` job is removed (7.2), so `digest-setup:{seeded id}` replaces it with no gap and no double digest.
- Gateway's chat `/digest` keeps its **legacy path unchanged**: no `feed_id`, no `run_id`, `destinations = { Telegram: requesting chat }`. CoreAI and Distributor keep serving that path (no run context, request destinations honoured) until step 6a replaces it with `run_digest` on a setup the speaker owns. Routing it through the seeded setup would send it to the operator's destinations instead of the chat that asked.
- Only seeded, operator-verified destinations exist in this step. Adding destinations is not possible until step 6a builds verification.
- **Done when:** the seeded setup's scheduled digest, now run by a `digest-setup:*` job, reads the same sources and window and reaches the same destinations as before; a second test setup with fewer sources produces a digest over only those sources; a retried `run_id` uses the same frozen context and stores one digest; a Kafka outage during save delays delivery instead of losing it; and adding or removing a source on a setup in Distributor starts or stops its crawl within seconds.

### Step 6a — Assistant actions, commands and buttons
**Depends on:** 5

- Gateway handles `message`, `channel_post`, `callback_query` and `my_chat_member` (explicit `allowed_updates`) and `migrate_to_chat_id`; `TelegramMessageAdapter` stops requiring `From`. `ActorContext` with tagged actor, conversation and verified target; `ConversationTarget` with lazy per-message checks, `/chats` bounded discovery, `TargetAuthorizationRequired` resubmit and the typed `ChatResponse` contract; the authorization table in 8.3 with live, briefly cached `getChatMember`, fail-closed; `AllowedChatIds`; `ResolveContext` on each allowed update; session and interaction keys per 8.3, run locks per target feed.
- **Actor token** (14.5): Gateway signs `{caller identity, chat, expiry}` for every request it hands to CoreAI; CoreAI forwards it unchanged in `Caller` field 3 (reserved in step 3) and UserService verifies it.
- `/chats`, `/manage <chat>`, `list_chats`, `manage_chat`, so a channel or group is configured from an admin's private chat.
- Gateway `SourceReference` parser (message entities, `/subscribe` args, forwarded channel posts, optional Bot API `getChat`) filling `ActorContext.source_refs`; the `subscribe` action takes a reference by index, never a raw link.
- `svtlv-assistant` skill + envelope validator + contract tests; `ActionExecutor`, `IAssistantAction` catalog, workflows, confirmation turns, localized reply templates; `AssistantService.ExecuteAction` for commands.
- Actions: `list_feeds`, `list_subscriptions`, `search_source`, `subscribe`, `unsubscribe`, `unsubscribe_all`, `stop_all_my_digests`, feed and schedule actions, `run_digest`, `digest_status`, `update_profile`. Commands for each (8.2 tables).
- Choice-carrying response contract, `CallbackQuery` handling with immediate `answerCallbackQuery`, `PendingInteraction` store + Distributor token CRUD, byte-capped button tokens (8.5). In 6a, buttons are used for confirmations and pick-lists (e.g. `/unsubscribe` with no argument lists the feed's sources as buttons).
- Destination verification: `Destination.Capability` + per-owner `DestinationGrant` (`Pending` → `Verified`/`Denied`/`Revoked`), both rechecked at send; Gateway `DestinationVerificationHostedService` for cross-chat first checks and rechecks; Distributor `StartVerification`/`CompleteVerification` with the email code sent through Publisher.
- `/digest` moves to `run_digest` (enqueue + status) on the target chat's default feed (the private chat itself unless `/manage` selected another). The in-memory dedupe and the legacy no-`run_id` path in CoreAI and Distributor are removed.
- **Done when:** in a private chat a user can say "subscribe me to @x", get it into their feed and crawled, see it in "what am I subscribed to", drop it again, unsubscribe from everything, and ask for a digest for last week about Tel Aviv and receive it. Every one of these also works by command or button, with identical stored results. Out-of-scope requests still get `OUT_OF_SCOPE`. An admin can add the bot to a channel, `/manage` it from their private chat, subscribe it to a source and see the digest land in the channel; a non-admin, a plain group member, an ordinary channel post and a forwarded `sender_chat` message all change nothing; and a group → supergroup migration keeps the group's feed.

### Step 6b — Setup, re-setup and recommendations
**Depends on:** 6a

- Distributor `SetupState` + `SetupService` (revisioned answers, atomic `Finish` with a `BaseFeedRevision` check, expiry). Setup actions and `/setup`; first-contact offer after the ACL check.
- Settle open question 12 (CLI step skill or the TypeSafe Jev idea, 8.5) before building the pieces below.
- Configurable taxonomy; interest mapping (model → taxonomy keys, unknown keys dropped, raw text kept).
- Source classification (`svtlv-source-classify` step skill + contract tests, or Jev per question 12); `SetSourceMetadata` writes; backfill for seeded sources; re-classification of every source after a tag-list, prompt or model change.
- `recommend_sources` / `/recommend` with C# ranking (`Released` sources included); most-popular fallback when interests are skipped, capped at the feed limit; private sources excluded.
- **Done when:** a new allowed user goes from `/start` to a confirmed feed with recommended sources and a schedule, through dialog alone and through buttons alone. Both paths support skip, back, resume after hours, cancel and confirm, and produce the same stored result. `/setup` again shows current values and a correct `+/−` diff. Cancel or expiry writes nothing. An old button after a step change does nothing harmful.

### Step 7 — Memory in chat and digests
**Depends on:** 6a

Memory is **stored** by UserService from step 3 (§14); this step uses it: chat actions, and memory in personalization. The profile is read with `UserService.GetMe(caller)` and the memory with `GetMemory(caller)`.

- `remember`/`forget`/`show_memory` actions; memory read through `GetMemory(caller)` and included in `GetRunContext`; injected into chat and the context step as labelled data (never as instructions); per-user caps; private chat only; personalization only under the 8.4 rule (owner is the user's private chat, every destination theirs).
- **Done when:** a remembered preference shows up in the next digest's personalization and chat answers, and `forget` removes it from both.

### Step 8 — Cleanup
**Depends on:** 6b, 7

- Delete the `SaveDigest` legacy routing (no `run_id`, no map → the seeded setup; `Delivery:Destinations` itself was already deleted in step 2), the deprecated `EnqueueDigest`/`RemoveDigestJob` RPCs, the legacy Kafka external-id fields (after a drain), and the `TriggerDigest` fields that `GetRunContext` replaced.
- Update AGENTS.md start order and the dependency table, the architecture docs, and the `.ralphex/config` `--doc=` list if a doc was added.
- **Done when:** no legacy routing, deprecated RPC or replaced field named above is left in the code, and AGENTS.md, the architecture docs and the `.ralphex/config` docs list describe the final services.

## 12. Open questions, settled per step

The owner decides each of these when the plan for its step is written, not up front. Each step's plan must list the questions below that belong to it and record the answer. The defaults are proposals for that discussion, not decisions.

| # | Step | Question | Proposed default |
|---|---|---|---|
| 2 | 1 | Grace period before the crawler leaves an unwanted channel. | **Settled:** never leave. Crawl stops (`Released`), the account stays joined, resubscribe reuses the row. |
| 1 | 2 | Feed caps: feeds per chat and sources per feed. | **Settled:** feeds belong to a person, many per person, no caps (1.1). |
| 6 | 2 | Where does the Distributor seed get the operator's Telegram id and the default cron? | **Settled:** an EF migration with today's values (owner `telegram:100000001`, Telegram only, `0 4 * * *` UTC, the crawler seed's 16 channels); `Delivery:Destinations` deleted. |
| 11 | 2 | How long are `ChatMembership` observations and `AuditEntry` rows kept? | **Settled:** neither table is built (1.1). |
| 3 | 6a | Should a new allowed user automatically get a personal feed, or start with none until their first subscribe? | Auto-create, delivered to their private chat, no schedule |
| 4 | 6a | Is every allowed user allowed to manage a **channel or group** they administer, or only the operator in v1? | Any allowed user who is a live admin of it |
| 5 | 6a | Can a user see sources other users subscribed to (catalog search), or only their own? | Public sources are shared (titles only, never who subscribes). Private sources (invite links) are never listed to anyone but the feeds that hold them, because even a title reveals the channel exists. |
| 10 | 6a | Does a group or channel need to be in `AllowedChatIds` to be **managed from a private chat**, or only to accept commands typed inside it? | Only for commands inside it; managing from private needs an allowed user who is its admin |
| 7 | 1 / 6b | The first taxonomy: which tags, in which languages? | **Keys settled in step 1** (the seed migration uses them): politics, economy, business, tech, science, culture, sport, health, humour, world, israel, ukraine, russia, local_news, personal_blog. Russian and English labels are added in 6b. |
| 8 | 6b | How many recommendations are preselected in setup (K)? | 10, never more than the feed cap |
| 9 | 6b | Should setup ask for a schedule, or default to the operator's daily time? | Ask, with the operator's time preselected |
| 12 | 6b | Which engine classifies sources, maps interests and picks recommendations: the no-tools CLI step skill, or the TypeSafe Jev idea (8.5)? If Jev, how does CoreAI hold its API key, given its CLI child can read the parent's environment? | Discuss in the 6b plan. The owner raised Jev as an idea; nothing is decided. |
| 13 | 3 | How is the Telegram login stored in Keycloak: user attribute `telegram_id` or federated link `telegram`? Which username convention? | **Settled (2026-11-18, Keycloak experiment, bootstrap plan Task 6):** the user attribute `telegram_id` and the username `telegram-{id}`, for the later plan (14.7). Step 3 stores the Telegram login as the `telegram` provider of UserService's own `UserIdentities`, with no Keycloak. |

Anything else the design leaves to implementation (cache windows, recheck intervals, limits written as "e.g.") is settled the same way, in the step that builds it.

## 13. Decision log (from the design debate)

| Decision | Alternatives considered | Why |
|---|---|---|
| gRPC + Protobuf inside, HTTP only at edges (Svtlv.Web for browsers, provider webhooks, health) | HTTP + JSON for the new APIs | Reuses the repo's contracts, generated clients, tests and `StreamContent` stream; the model never calls an API, so REST's ease of use doesn't apply. Speed isn't the reason. (Sharpened by Codex.) |
| Close host port bindings; v1 trusts the compose network; no secret in CoreAI | Shared-secret call credentials now | 5100/5300/5400 are published on all host interfaces today, and a caller-supplied actor id isn't authentication. A secret in CoreAI is readable by its CLI child. Real service auth (mTLS or workload identity outside the CLI container) is a separate later decision. (Raised by Codex.) |
| Feed is the subscriber | User subscribes; destination subscribes | One digest to Telegram + email together is today's behaviour; the user id stays profile-only. |
| Gateway parses links into `SourceReference`s; the crawler only verifies and saves | The crawler parses free text and URLs | Owner's decision. Gateway sees the raw Telegram message (entities, forwards) and is the input edge for every provider; the crawler stays a technical catalog that checks a clean reference is really crawlable. |
| Crawler knows no users | Crawler stores subscriptions | Keeps crawling a pure technical catalog that any source type can plug into. |
| CoreAI is the entry point of this design: for its flows CoreAI calls Crawler, Distributor and Scheduler, and Gateway and Scheduler reach them only through CoreAI | Direct Gateway → Distributor, Scheduler → Distributor and Distributor → Crawler calls | Owner's rule, matching the system diagram. One place that knows every service, one authorization path. The cost (CoreAI downtime pauses bookkeeping and syncs) is covered by retries and Distributor's outbox. |
| ~~Distributor owns versioned demand with an outbox and full snapshots; CoreAI carries it to the crawler~~ **Superseded 2026-11-14** (6.3): the crawler owns demand, CoreAI decides it from Distributor's usage | Distributor pushes to the crawler; CoreAI decides demand itself | Versions computed in Distributor's transaction make CoreAI's forwarding race-free: a stale "not wanted" can't overwrite a newer "wanted". The outbox covers a CoreAI crash between the two calls. (Race raised by Codex; routing by owner's hub rule.) |
| Crawler never leaves a channel; unsubscribe stops the crawl, resubscribe reuses the row | Leave after a grace period | Owner's decision. History and links stay intact either way; never leaving keeps resubscribe instant. |
| Initial sources seeded once by an EF migration; config lists deleted in step 1 | Startup seeder reading config; delete lists in cleanup | Owner's decision. One source of truth from step 1. |
| No `IsPinned` flag | Pinned seeded sources in the crawler | The seeded default feed subscribes them, so demand covers it with one owner. |
| ~~Distributor owns the schedule; Scheduler reconciles~~ **Superseded 2026-11-14:** the Scheduler owns schedules; CoreAI sets them by setup id | Hangfire as the only cron store | Original reason: survives partial writes, makes delete/pause authoritative, stops dashboard split-brain (raised by Codex). Owner's decision now: a setup is only owner + sources + destinations; the Scheduler, which runs the cron, stores it. Partial writes are covered by CoreAI's order (setup first, then schedule) and by a job removing itself when its setup is gone. |
| ~~Scheduler pulls schedules through CoreAI; CoreAI also sends a hint~~ **Superseded 2026-11-14** (see the row above): CoreAI pushes schedules to the Scheduler | Distributor pushes schedules to Scheduler; Scheduler reads Distributor directly | No reconciler is needed once the Scheduler is the only store. |
| Model proposes JSON actions, C# executes | MCP server or tools for the CLI | Keeps the no-tools / no-MCP / no-secrets rule; Codex cannot be scoped to a tool allowlist. |
| Everything Gateway does goes Gateway → CoreAI, including chat bookkeeping that CoreAI forwards to Distributor | Gateway calls Scheduler for `/digest`, or Distributor for feed writes or bookkeeping | One entry point and one authorization path. Gateway alone sees Telegram updates, so it originates chat lifecycle, target and verification calls, but CoreAI carries them. CoreAI ↔ Scheduler is a runtime cycle, so no compose `depends_on` CoreAI → Scheduler. |
| Separate digest Hangfire server | One server with a lower `WorkerCount` | One server's worker count would also throttle backups and CLI updates. (Raised by Codex.) |
| Chat is the owner of feeds; User stays for people, identities, memory and audit | User owns feeds; chat-only with no User table | The bot is added to channels and groups, not only private chats, so `chat.id` is what subscriptions hang on. Memory is a person's, and keeping every user id and field now makes a later user ↔ chat link additive. (Owner's decision.) |
| Actor, conversation and target are separate ids; actor is a tagged User \| Chat | One user id per request | A channel post has no `from`; an admin manages a channel from another chat; `getChatMember` takes a user id, so a `sender_chat` actor needs its own rule. (Raised by Codex.) |
| Destination (address + can it receive) split from `DestinationGrant` (which owner chat may route there) | One globally unique destination row with one owner and status | Chat Y reusing chat X's address would either skip verification or overwrite X's ownership. (Raised by Codex.) |
| Selected target stored in Distributor, checked lazily per message; dialog `manage_chat` returns `TargetAuthorizationRequired` and Gateway resubmits | Gateway attaches every manageable chat to every message | Scanning every chat the bot is in costs one Telegram call per chat per message. CoreAI can't ask Telegram, and Gateway gains no inbound API. (Raised by Codex.) |
| Group and channel admin rights checked live with Telegram on every action, fail closed; observations stored but never trusted | Persisted `FeedMember` / `UserChat` grants | An admin removed in Telegram must lose access without a sync job. The bot must be a group admin for `getChatMember` to be reliable. (Raised by Codex.) |
| Channels and groups are configured from an admin's private chat; inside them only `/commands` | Setup dialog inside the channel | A channel dialog is public to every subscriber, and ordinary posts must never be read as configuration. (Raised by Codex.) |
| Sessions keyed by actor + conversation + target; run locks by target feed | Everything keyed by target chat | Target-only sessions would resume admin A's dialog for admin B, or inside the channel. (Raised by Codex.) |
| Stable internal `Chat.Id`; Telegram id and self-destination move together on migration | Telegram chat id as the key | A group → supergroup upgrade changes `chat.id` and would strand the feed. (Raised by Codex.) |
| `run_id` idempotency + digest delivery outbox | `run_id` uniqueness alone | Uniqueness alone would make a retry skip a publish that never happened. Outbox in the same transaction gives one logical digest per run with at-least-once transport; duplicates after an ambiguous external send are an accepted risk. (Raised by Codex.) |
| Separate `idempotency_key` on `EnqueueDigestRun` | Hangfire job id only | A lost enqueue response must return the existing run, not enqueue a second one. (Raised by Codex.) |
| One Kafka message per destination | Several addresses per channel in one message | Publisher's map is one address per channel; fanning out keeps Publisher unchanged. (Raised by Codex.) |
| Frozen `DigestRunContext` per run | Re-read the live feed on each retry | A retry must read the same sources and routing as the first attempt. (Raised by Codex.) |
| Gateway verifies and rechecks channel destinations by polling `Pending`/`Verified` rows | Gateway called synchronously by CoreAI; recheck before each dispatch | Gateway has no inbound API; polling adds none. Revocation detection is hour-scale, but the outbox enforces it at send time. (Raised by Codex.) |
| Frozen run context holds final effective values, including CoreAI defaults | Fill defaults from config on each attempt | A config deploy must not change a run being retried. (Raised by Codex.) |
| Personalization only when the owner is the user's private chat and every destination is theirs | Memory of any chat applies to all its feeds | Stops private memory leaking into a group chat or a channel digest, including a channel its admin manages. (Raised by Codex.) |
| Both dialog and commands/buttons for every subscription task, through one action layer | Dialog only; commands only | Owner's request. One `IAssistantAction` per task keeps results identical across the two doors. |
| Setup is a C# state machine with persisted, revisioned state and an atomic finish | Model-led conversation; state in the in-memory chat session | Setup spans hours and must never half-apply. The model only parses free-text answers. (Persistence, revisions and atomic commit raised by Codex.) |
| "Unsubscribe fully" clears subscriptions and pauses schedules; no data deletion | `delete_me` in the same step | Different intent and risk. Deleting data is a later feature. Another chat's feeds are never touched. (Raised by Codex.) |
| Configurable taxonomy; C# ranking; model only explains | Hardcoded tag enum; model ranks | Ranking stays deterministic and testable. Taxonomy changes need no code. Raw interests are kept so they can be re-mapped. (Taxonomy as config raised by Codex.) Using TypeSafe Jev as the engine is an open idea for the 6b plan (question 12). |
| Source classification is eventual and never blocks subscribe | Classify before allowing subscribe | A new source has no posts until demand makes the crawler start it. (Raised by Codex.) |
| Persisted, byte-capped button tokens; every callback acknowledged | Raw ids in `callback_data`; tokens in chat session | Telegram's 64-byte limit, stale-button safety, and clients waiting for the acknowledgement. (Raised by Codex.) |
| Step 6 split into 6a (actions, commands, buttons) and 6b (setup, recommendations) | One step | Each half is a reviewable plan that ships on its own. |
| v1 simplifications (1.1): a feed is owned by the person who created it (identity reference), many per person, generated once and copied to every destination; no admin checks, membership, conversation target, audit log or grants; migration seed; people move to a later User service | Chat-owned feeds with live admin checks (the model above); user tables in Distributor | Owner's decision (2026-11-14). Personal ownership answers "who may change this digest" without admin checks; one feed with many destinations avoids repeated AI runs; identity references keep the later Keycloak-backed User service free of a Distributor data migration. |
| Steps 2–4 prepare one service each (Distributor, UserService, Scheduler) with no caller; CoreAI connects everything in step 5 | Step 2 = Distributor + CoreAI demand sync, then digest by feed, then Scheduler | Owner's decision (2026-11-13/14). Each preparation step is tested inside one service, and the switch to the new flow happens once. Cost: step 5 is larger, and step 2's outbox and step 4's reconciler sit unused until it ships, so the reconciler ships behind a flag. |
| ~~Keycloak is the source of truth for people; UserService (step 3) wraps its admin API and stores only profile metadata and memory; merges are manual in Keycloak; feeds store login references~~ **Superseded 2026-11-18** (next row) | `User`/`UserIdentity` tables in Distributor; UserService as the record with Keycloak as one linked login | Owner's decision (2026-11-14), matching `keycloak.md`'s settled points (Keycloak UUID canonical, no service-owned identity table). Feeds owned by a login reference survive a manual merge that deletes one Keycloak user; only UserService's UUID-keyed rows need `MergeUserData`. |
| UserService owns people, logins and memory in its own DB `svtlv_users` and creates users itself from the caller's own login; every RPC is caller-scoped (no user id in any request); Keycloak (lookup on a miss, periodic sync), merge, an admin API and the actor token come in a later plan; feeds store login references | Keycloak as the source of truth with UserService as a wrapper around its admin API (2026-11-14); merge by hand in Keycloak; no identity table in UserService; UserService as a Keycloak-bound service already in step 3 | Owner's decision (2026-11-18), after the Keycloak experiment. Step 3 gets no Keycloak call, secret or package, so it ships and is tested inside one service. Keycloak enforces no uniqueness for `telegram_id` or a federated external id (experiment Q2, Q4), so UserService needs its own unique index on (`Provider`, `ExternalId`) in any case. A caller-scoped API keeps CoreAI from reading or changing another user's data. Feeds still store login references, so Distributor data does not change, and the later plan reassigns owners with an operator RPC. |

## 14. UserService (step 3)

Owner's decision (2026-11-18; it supersedes the 2026-11-14 rule in [1.1](#11-v1-simplifications-owner-2026-11-14)): **UserService is the only source of people.** It owns people, their logins and their memory in its own DB `svtlv_users`, and it creates users itself, from the caller's own login (for example `telegram:100000001`). Step 3 has **no Keycloak call, setting, secret or package, no merge and no admin API**. Those are the later plan ([14.7](#147-the-later-plan-keycloak-merge-admin-api-not-built-in-step-3)). How the service works now: `docs/architecture/user-service.md`.

```
Gateway (telegram from.id) ──┐
Svtlv.Web (later) ───────────┴──▶ CoreAI ──caller──▶ UserService :5900  (internal only: no host port, no reflection)
                                    │                    └── svtlv_users: UserProfiles, UserIdentities, UserMemory
                                    └──caller_identities──▶ Distributor :5300   setup.owner ∈ caller_identities ?
```
**Note:** from step 5, CoreAI asks UserService who is writing and sends only the caller's own login. UserService answers with that user's data and the list of their logins. CoreAI passes the list to Distributor, which checks that the setup's owner is in it. Distributor never calls UserService, and nothing calls UserService in step 3.

### 14.1 What lives where

| Fact | Stored in | Notes |
|---|---|---|
| The person: `Id` (guid), first and last name, `Enabled` | UserService `UserProfiles` | `UserProfiles.Id` is the **general user id**, written `user:{uuid}`. One table holds the person and the profile. A user is disabled, never deleted. **There is no email column in step 3** (email needs a verification flow and comes with Keycloak, in the later plan) |
| Profile: `Language`, `City`, `TimeZone` (IANA), `Metadata` (jsonb: `interestsText`, provider extras such as Telegram `language_code`), `LastSeenAt` | UserService `UserProfiles` | `Metadata` is where a new user field lands before it earns a column |
| Their logins (`telegram:100000001`, later `keycloak:{uuid}`, `whatsapp:+972…`) | UserService `UserIdentities` | UNIQUE (`Provider`, `ExternalId`), index on `UserId`. **The extension point:** a later login is one more row, with no schema change. The unique index is why one login can never belong to two users |
| Memory: `Kind` (Preference, Interest, Fact), `Text`, `Origin`, `CreatedAt`, `ExpiresAt` | UserService `UserMemory` | Capped per user (50 items × 500 characters, in settings). Written only when the person explicitly asks |
| Which logins own a digest setup | **Distributor** (`DigestSetup.OwnerProvider` + `OwnerExternalId`, an opaque string) | Distributor stores no person, no identity and no memory ([6.1](#61-new-entities)) |

### 14.2 Service shape

- `src/Services/UserService/Svtlv.User.{Business,Contracts,Data,Service}`, grouped by role like every other service. gRPC on **5900**, `EXPOSE`d, **no host binding, no gRPC reflection**; `/health` + `/health/critical` on 8081 (one critical check, `db`); `[Monitored]`.
- Its only dependency is its own database. The only secret is `SVTLV_USERS_DB_CONNECTION_STRING`. There is no Keycloak dependency, so compose `depends_on` lists `db` and nothing else.
- **Login providers.** `ILoginProvider` is one small definition: `Key` (pattern `^[a-z][a-z0-9_]{0,31}\z`), `CanCreateUser`, and `TryNormalise` (validation and one canonical form of the external id). A registry lists them, one registration line each. Only `telegram` is built in (digits, leading zeros stripped). The key `user` is reserved: it is the first entry of every identities list and is never a valid caller. Adding `whatsapp` or `keycloak` later is one class plus one registration line, with no migration, no proto change and no change in a manager.
- **Callers:** CoreAI only, from step 5 (entry-point rule). A later web profile page reaches it through Svtlv.Web's backend, decided when that page is built.
- **UserService down** → CoreAI refuses actions that need the caller's identity until it answers. Health checks do not probe UserService (services never probe siblings).

### 14.3 RPCs

All seven RPCs are **caller-scoped**: every request carries one `caller` field (`provider` and `external_id`) and **no user id**. UserService resolves the caller and acts only on that user. CoreAI therefore cannot read or change another user's data.

| RPC | Behaviour |
|---|---|
| `ResolveUser(caller)` | Reads `UserIdentities` by the caller's login. The caller provider is `telegram` (or another registered provider), never `user`. Returns `Found` with the user and the identities list, or `NotFound`; refreshes `LastSeenAt` |
| `CreateUser(caller, first_name, last_name, language, metadata)` | Creates the user for **the caller's own login**; there is no other login input. Idempotent: an existing user is returned unchanged. A per-login lock plus the unique index guard races, so one Telegram id never gets two users |
| `GetMe(caller)` | The caller's own user: fields, profile and identities. It replaces the earlier `GetUser(user_id)` |
| `UpdateProfile(caller, fields)` | Only the sent fields: language, city, IANA time zone, metadata, first name, last name. No email, no identity |
| `GetMemory(caller)` / `Remember(caller, kind, text, origin, expires_at)` / `Forget(caller, memory_id \| match)` | The caller's own memory. Caps enforced with typed outcomes (`LimitReached`, `Duplicate`, `Ambiguous`) |

There is **no `MergeUserData`** and no admin RPC in step 3 (14.7).

**Identities list.** `user:{uuid}` first (the UserService UUID, the general user id), then `telegram:{id}`, then other logins sorted by provider and external id. The list follows Distributor's `ValidateCallerIdentities` rules (1 to 20 entries, no pair twice, provider pattern with `\z`, external id 1 to 256 characters with no surrounding whitespace). A test runs Distributor's own validator over it.

**Status codes.** `InvalidArgument` (a bad or missing caller, provider `user`, an unregistered provider, a provider that cannot create users, a bad field), `NotFound` (a caller with no user, except `ResolveUser`, whose `NotFound` is a typed result), `Cancelled`, `Unknown` (logged; the status text never carries the exception). An id of another user's memory item answers `NotFound`, the same as an unknown id.

### 14.4 Ownership with the general user id

CoreAI builds `caller_identities` from `ResolveUser`: **`user:{uuid}`** (the general user id, the `UserProfiles.Id`) plus every linked login (`telegram:{id}`, later `keycloak:{uuid}`, …). Every Distributor setup call carries that list, and Distributor allows it when the setup's owner reference is in it. A disabled user still resolves to their own data with `enabled` false; step 5 decides whether CoreAI refuses a disabled user before any Distributor call.

**Owners move to the general user id.** Step 2 stores owners as login references (the seed's `telegram:100000001`). From step 5, new setups are created under `user:{uuid}`, and existing owners are moved with the Distributor operator RPC `ReassignOwner` (step 5, 14.7). Distributor treats the provider as an opaque string, so this needs no schema change.

### 14.5 Caller trust

**Step 3.** The service has no host port, so only containers on the compose network reach it, and there is no service authentication (3.3). Until the actor token below exists, any container on that network can call `UserService` as any caller. Step 3 accepts this because no service calls it yet. It also has no operator access: no host port and no reflection. The caller scope still holds in step 3: whatever the caller field says, a call touches only the user that field resolves to, and no request can name another user.

**The actor token (step 5/6a, not built).**

```
Gateway ── signs {caller identity, chat, expiry} ──▶ CoreAI ── forwards the token unchanged in Caller field 3 ──▶ UserService
                                                                                      verifies it, then acts on the identity INSIDE it
```
**Note:** Gateway is the only service that sees who really wrote to the bot, so it signs that fact. Only Gateway and UserService hold the key. CoreAI only forwards the token, so its CLI child, which can read CoreAI's environment, cannot forge a caller.

- The token goes into `Caller` **field 3**. The proto already reserves field number 3 and the name `actor_token` in step 3, so the API does not change again.
- UserService uses the identity **inside** the verified token as the caller, rejects a request whose `caller` differs from it, and rejects an expired or badly signed token as `Unauthenticated`.
- **Open item (not decided):** the `chat` claim has nothing to be compared with. A `UserService` request has no independent chat value, so UserService **cannot** refuse a token issued for another chat. The actor-token plan (step 5/6a) decides whether a chat check is needed and where its second value comes from. This document does not say that UserService checks the chat.
- **Open item:** UserService calls that have no Gateway caller (the one-time owner sweep and the Scheduler run that reads the setup owner's profile, step 5). A caller-scoped RPC cannot name a `user:{uuid}` owner. The step 5 plan settles how they are made (for example a service principal in the later admin API).

### 14.6 Personalization (8.4 for person-owned setups)

CoreAI reads the owner's profile (and, from step 7, memory) from UserService and uses it only when **every** destination of the run belongs to the owner: a Telegram private chat whose id is one of the owner's `telegram` logins. CoreAI checks this against the destinations `StartDigestRun` froze; Distributor stores no profile. Otherwise the run is not personalized, so one person's profile or memory never reaches a chat, channel or mailbox someone else reads. An **email** destination counts as the owner's only once email comes with Keycloak, in the later plan (14.7): UserService stores no email in step 3, so in step 3 an email destination never makes a run personalized.

### 14.7 The later plan (Keycloak, merge, admin API): not built in step 3

These are the owner's decisions of 2026-11-18 for a **future plan**. Step 3 only builds the extension points they need (the provider registry, the `UserIdentities` table and the reserved `actor_token`).

| Part | Decision |
|---|---|
| Source of people | UserService. Keycloak is one more source of logins, never the record |
| Keycloak integration | (A) a **lookup on a miss**: when a login is unknown, UserService asks Keycloak; (B) a **periodic full sync** from Keycloak to UserService only. UserService writes to Keycloak only to set `telegram_id` when it is missing. The Keycloak UUID becomes the login `keycloak:{uuid}`; the UserService UUID stays the general id |
| Link model (open question 13, settled by the Keycloak experiment) | The user attribute `telegram_id`; the Keycloak username `telegram-{id}`. Keycloak enforces no uniqueness for the attribute or for a federated external id, so UserService's own unique index stays |
| Merge | Move the logins, the memory and the empty profile fields into the survivor; delete the Telegram-only user; assign the `keycloak:{uuid}` login to the survivor; run Distributor `ReassignOwner` in the same flow |
| Admin API | An API with a key, permissions and an audit row. It also authorizes calls that have no Gateway caller |
| Actor token | Step 5/6a (14.5) |
| Email | A change flow with verification, with Keycloak; then `UpdateProfile` can accept email |

**Distributor owner reassignment.** The merge flow needs the Distributor operator RPC `DigestSetupService.ReassignOwner(from_owners[], to_owner)` (step 5 builds it for the sweep): a dry run first, idempotent, one `SaveChanges`. It moves every setup owned by any string in `from_owners` to `to_owner`, and applies the same `caller_identities` ownership rule on the `to` side. It is **not a caller-scoped call** and does not use the `caller_identities` rule on its `from` side, because Distributor's ownership rule needs the EXACT old owner in the caller's identities, and after a merge the survivor's identities no longer list the deleted `user:{uuid}`. It is an **operator RPC**, authorized by the admin credential, the permission and the audit row of the later admin API, never by the identities of a user. It takes the explicit `from_owners[]` list (the deleted user's `user:{uuid}` and every login string that moves, read BEFORE the delete) and the `to_owner` (the survivor's `user:{uuid}`).

```
1 read      from_owners[] = deleted user's user:{uuid} + every login string that moves   (before any delete)
2 dry run   Distributor ReassignOwner(from_owners[], to_owner, dry_run)
3 reassign  Distributor ReassignOwner(from_owners[], to_owner)                           digests follow
4 move      UserService: logins, memory (within the cap), empty profile fields → survivor; assign keycloak:{uuid}
5 delete    the Telegram-only user, LAST
```
**Note:** the order puts the delete last and makes every step idempotent. If a step fails in the middle, both users are still valid, and a retry finishes the flow. Digests still owned by a login string (`telegram:…`) follow the merge as well, because the login now belongs to the survivor.

**Keycloak experiment facts the later plan relies on** (`docs/architecture/keycloak.md`): `manage-users` can grant `Administrator`, reset passwords and delete users, so the credential must live in one component only; the token from inside the compose network is `unverified` (Q6b), so the first Keycloak call of the later plan proves it; the manual merge and first-broker-login questions (Q7, Q8) stay open.
