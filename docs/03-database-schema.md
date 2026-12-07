# 03 — Database schema

Umumiy qoidalar:
- Har jadval: `id UUID PK (uuid7/uuid4)`, `created_at timestamptz NOT NULL DEFAULT now()`, `updated_at timestamptz`.
- Barcha vaqtlar UTC'da saqlanadi; UI va reja Asia/Tashkent'da ko'rsatiladi.
- Enum'lar PostgreSQL native enum emas, `VARCHAR + CHECK` (migratsiya osonroq).
- Maxfiy qiymatlar faqat `*_encrypted BYTEA` (MultiFernet) + `key_version`.
- `ON DELETE`: egalik munosabatlari `CASCADE`, tarixiy yozuvlar (log, cost, published) `RESTRICT` yoki `SET NULL`.

```mermaid
erDiagram
    User ||--o| AdminAccount : owns
    AdminAccount ||--o{ InstagramAccount : has
    InstagramAccount ||--o{ OAuthCredential : auth
    InstagramAccount ||--|| BrandProfile : brand
    BrandProfile ||--o{ BrandVoice : voice
    InstagramAccount ||--o{ MarketingStrategy : strategy
    MarketingStrategy ||--o{ AudienceSegment : segments
    InstagramAccount ||--o{ ContentPillar : pillars
    InstagramAccount ||--o{ DailyPlan : plans
    DailyPlan ||--o{ ContentItem : items
    DailyPlan ||--o{ AgentTask : tasks
    Agent ||--o{ AgentTask : runs
    AgentTask ||--o{ AgentExecution : attempts
    ContentItem ||--o{ ContentVariant : versions
    ContentItem ||--o{ HookUsage : hooks
    HookType ||--o{ HookUsage : used
    ContentItem ||--o{ MediaAsset : media
    ContentItem ||--o| ScheduledPost : schedule
    ScheduledPost ||--o| PublishedPost : result
    PublishedPost ||--o{ InstagramInsight : metrics
    InstagramAccount ||--o{ Competitor : tracks
    Competitor ||--o{ CompetitorSnapshot : history
    AgentExecution ||--o{ APIUsage : calls
    APIUsage ||--o| CostRecord : cost
```

## Identity va akkauntlar

**User** — `email` UNIQUE (lowercase), `google_sub` UNIQUE, `name`, `avatar_url`, `role` CHECK(`super_admin|admin|editor|viewer`), `is_active`, `last_login_at`.
- Partial unique index: `role='super_admin'` — faqat bitta qator. Super admin faqat `email == GOOGLE_ADMIN_EMAIL` va Google `email_verified=true` bo'lganda beriladi; boshqa hisoblar avtomatik yaratilmaydi (invite kerak).

**AdminAccount** (workspace) — `owner_user_id` FK→User UNIQUE RESTRICT, `name`, `timezone` default `Asia/Tashkent`, `auto_publish_enabled` bool, `daily_ai_budget_usd` numeric(10,2).

**InstagramAccount** — `admin_account_id` FK CASCADE, `ig_user_id` UNIQUE, `username`, `account_type`, `name`, `profile_picture_url`, `login_type` CHECK(`instagram_login|facebook_login`), `status` CHECK(`connected|token_expiring|reauth_required|disconnected`), `connected_at`, `last_synced_at`. Index: `(admin_account_id, status)`.

**OAuthCredential** — `provider` CHECK(`instagram|facebook`), `instagram_account_id` FK CASCADE, `access_token_encrypted` BYTEA, `token_type`, `scopes` TEXT[], `expires_at`, `last_refreshed_at`, `key_version` int, `status`. UNIQUE `(instagram_account_id, provider)`. Index `expires_at` (refresh job uchun).
> Google tokenlari saqlanmaydi — login'dan keyin faqat sessiya kerak.

## Brend va strategiya

**BrandProfile** — `instagram_account_id` FK UNIQUE CASCADE, `niche`, `description`, `default_language` (default `uz`), `target_locations` TEXT[], `default_cta`, `default_hashtags` TEXT[], `posting_windows` JSONB (hafta kuni → vaqtlar), `banned_topics` TEXT[], `compliance_rules` JSONB, `story_sticker_policy` CHECK(`manual|publish_without_sticker`), `ai_label_default` bool.

**BrandVoice** — `brand_profile_id` FK CASCADE, `tone`, `style_rules` TEXT, `do_list` TEXT[], `dont_list` TEXT[], `examples` JSONB, `is_active`. Partial UNIQUE `(brand_profile_id) WHERE is_active`.

**MarketingStrategy** — `instagram_account_id` FK CASCADE, `period_type` CHECK(`weekly|monthly`), `period_start` date, `period_end` date, `goal`, `audience_summary`, `topics` JSONB, `formats` JSONB, `frequency` JSONB, `cta`, `kpis` JSONB, `measurement_method`, `status` CHECK(`draft|active|archived`), `created_by_execution_id` FK→AgentExecution SET NULL. Partial UNIQUE `(instagram_account_id, period_type) WHERE status='active'`. CHECK `period_end >= period_start`.

**AudienceSegment** — `strategy_id` FK CASCADE, `name`, `description`, `pains` TEXT[], `desires` TEXT[], `demographics` JSONB, `priority` int.

**ContentPillar** — `instagram_account_id` FK CASCADE, `strategy_id` FK SET NULL, `name`, `description`, `weight` numeric(4,2), `is_active`. UNIQUE `(instagram_account_id, name)`.

## Agentlar

**Agent** — `key` UNIQUE (masalan `hook_specialist`), `name`, `role`, `system_prompt` TEXT, `prompt_version` int, `model_override` NULL, `input_schema` JSONB, `output_schema` JSONB, `permissions` TEXT[], `max_attempts` int, `token_budget` int, `timeout_seconds` int, `is_enabled`.

**AgentTask** — `agent_id` FK RESTRICT, `daily_plan_id` FK CASCADE NULL, `parent_task_id` FK self SET NULL, `content_item_id` FK CASCADE NULL, `status` CHECK(`pending|running|succeeded|failed|cancelled|retry_scheduled`), `idempotency_key` UNIQUE, `input` JSONB, `output` JSONB, `attempts`, `max_attempts`, `last_error` JSONB, `next_attempt_at`, `started_at`, `finished_at`. Indexlar: `(status, next_attempt_at)`, `(daily_plan_id)`.

**AgentExecution** — `agent_task_id` FK CASCADE, `attempt_no`, `model`, `prompt_version`, `input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_write_tokens`, `cost_usd` numeric(12,6), `latency_ms`, `provider_request_id`, `status`, `validation_errors` JSONB, `output_excerpt` TEXT (qisqartirilgan, secret'siz). UNIQUE `(agent_task_id, attempt_no)`.

## Reja va kontent

**DailyPlan** — `instagram_account_id` FK CASCADE, `plan_date` date, `raw_prompt` TEXT, `parsed` JSONB (sana, mavzu, maqsad, soni/format, til, auditoriya, vaqtlar, hashtag, CTA, auto_publish), `status` CHECK(`pending|researching|planning|generating|quality_checking|scheduled|publishing|published|failed|cancelled`), `budget_usd`, `spent_usd`, `created_by_user_id` FK SET NULL. Index `(instagram_account_id, plan_date)`.

**ContentItem** — `instagram_account_id` FK CASCADE, `daily_plan_id` FK SET NULL, `pillar_id` FK SET NULL, `format` CHECK(`image_post|carousel|reel|story`), `subtype` (educational, promotional, personal_brand, informational, question, poll, quiz, behind_the_scenes, interactive ...), `topic`, `goal`, `language`, `status` (DailyPlan statuslari bilan bir xil to'plam + `manual_action_required`), `selected_variant_id` FK→ContentVariant SET NULL (use_alter), `qc_score` smallint CHECK 0–100, `qc_report` JSONB, `auto_publish_allowed` bool, `planned_publish_at` timestamptz. Index `(instagram_account_id, status)`, `(planned_publish_at)`.

**ContentVariant** — `content_item_id` FK CASCADE, `version` int, `caption` TEXT, `hashtags` TEXT[], `cta`, `slides` JSONB (carousel), `reel_script` JSONB (sahnalar, VO, subtitrlar, cover matni), `story_spec` JSONB, `created_by_execution_id` FK SET NULL. UNIQUE `(content_item_id, version)`. CHECK caption uzunligi ≤ 2200, hashtag soni ≤ 30 (IG cheklovlari, publish'dan oldin yana tekshiriladi).

**HookType** — `number` smallint UNIQUE CHECK 1–29, `key` UNIQUE, `name`, `description`, `best_for` TEXT[], `patterns` TEXT[], `risk_notes` (masalan Statistics/Social Proof — faqat tasdiqlangan ma'lumot bilan).

**HookUsage** — `content_item_id` FK CASCADE, `hook_type_id` FK RESTRICT, `rank` smallint (1–3, tanlangan top-3), `score` smallint CHECK 0–100, `criteria` JSONB (audience_relevance, topic_relevance, clarity, curiosity, authenticity, promise_accuracy), `hook_text`, `rationale`, `is_selected`. UNIQUE `(content_item_id, hook_type_id)`; partial UNIQUE `(content_item_id) WHERE is_selected`. Barcha 29 ta baho `content_items.qc_report`/`agent_task.output`da saqlanadi; jadvalga top-3 yoziladi.

**MediaAsset** — `instagram_account_id` FK CASCADE, `content_item_id` FK SET NULL, `kind` CHECK(`image|video|audio|subtitle|cover`), `source` CHECK(`upload|generated_image|generated_video|rendered`), `storage_key` UNIQUE, `mime_type`, `size_bytes` bigint, `width`, `height`, `duration_ms`, `sha256` (index), `provider`, `position` smallint (carousel tartibi), `status` CHECK(`processing|ready|failed`), `meta` JSONB, `uploaded_by_user_id` FK SET NULL.

## Nashr va statistika

**ScheduledPost** — `content_item_id` FK CASCADE, `variant_id` FK RESTRICT, `instagram_account_id` FK CASCADE, `scheduled_at` timestamptz, `timezone` (default `Asia/Tashkent`), `status` CHECK(`scheduled|queued|container_created|publishing|published|failed|cancelled|manual_action_required`), `idempotency_key` UNIQUE, `ig_container_id`, `child_container_ids` TEXT[], `attempts`, `max_attempts`, `next_attempt_at`, `locked_until`, `last_error` JSONB. Partial UNIQUE `(content_item_id) WHERE status NOT IN ('cancelled','failed')`. Index `(status, scheduled_at)`.

**PublishedPost** — `scheduled_post_id` FK UNIQUE RESTRICT, `instagram_account_id` FK RESTRICT, `ig_media_id` UNIQUE, `media_product_type`, `permalink`, `published_at`.

**InstagramInsight** — `instagram_account_id` FK CASCADE, `published_post_id` FK CASCADE NULL (NULL = akkaunt darajasi), `metric` (API qaytargan nom, masalan `views`, `reach`, `saved`, `shares`, `profile_visits`), `period`, `value` numeric, `breakdown` JSONB, `end_time` timestamptz, `collected_at`. UNIQUE index `(instagram_account_id, COALESCE(published_post_id, '00000000-0000-0000-0000-000000000000'), metric, period, end_time)`.
> Metrikalar "dinamik" saqlanadi: API qaysi metrikani qaytarsa, shuni yozamiz. Qaytarilmagan metrika UI'da "mavjud emas" bo'ladi, taxmin qilinmaydi.

**Competitor** — `instagram_account_id` FK CASCADE, `username`, `ig_user_id` NULL, `status` CHECK(`active|not_found|not_business|requires_facebook_login`), `last_checked_at`, `notes`. UNIQUE `(instagram_account_id, lower(username))`.

**CompetitorSnapshot** *(qo'shimcha model — vaqt bo'yicha taqqoslash uchun)* — `competitor_id` FK CASCADE, `followers_count`, `media_count`, `recent_media` JSONB (Business Discovery qaytargan ochiq maydonlar), `captured_at`. Index `(competitor_id, captured_at)`.

## Tizim

**ActivityLog** — `actor_type` CHECK(`user|agent|system`), `actor_id`, `action`, `entity_type`, `entity_id`, `level` CHECK(`debug|info|warning|error|critical`), `message`, `data` JSONB (maskalangan), `created_at`. Indexlar `(created_at DESC)`, `(entity_type, entity_id)`, `(level)`.

**Notification** — `user_id` FK CASCADE, `type`, `severity`, `title`, `body`, `entity_type`, `entity_id`, `read_at`. Index `(user_id, read_at)`.

**APIUsage** — `provider` CHECK(`anthropic|meta|google|image|video|storage`), `operation`, `status_code`, `latency_ms`, `provider_request_id`, `input_units`, `output_units`, `agent_execution_id` FK SET NULL, `created_at`. Index `(provider, created_at)`.

**CostRecord** — `api_usage_id` FK UNIQUE SET NULL, `provider`, `amount_usd` numeric(12,6), `unit`, `quantity`, `pricing_version`, `cost_date` date (index), `daily_plan_id` FK SET NULL.

**SystemSetting** — `key` UNIQUE, `value` JSONB NULL, `value_encrypted` BYTEA NULL, `is_secret` bool, `updated_by_user_id` FK SET NULL. CHECK: `is_secret` bo'lsa `value IS NULL`.

**AuditEvent** (append-only) — `actor_user_id` FK SET NULL, `event_type` (login_success, login_denied, oauth_connected, token_refreshed, token_revoked, setting_changed, auto_publish_toggled, publish_succeeded, publish_failed ...), `ip_hash`, `user_agent`, `data` JSONB, `created_at`. Migratsiyada UPDATE/DELETE'ni taqiqlovchi trigger.
