-- ============================================================
-- Grain pricing engine persistence
-- Weekly price snapshot (powers the week-over-week diff) and the
-- generated text/email content (consumed by a separate delivery step).
-- GENERATION ONLY: nothing here sends or touches the messages/send queue.
-- ============================================================

-- 1. Weekly per-customer, per-grade price snapshot.
--    load_snapshot() filters on (iso_year, iso_week); the PK prefix covers it.
--    save_snapshot() upserts with NO on_conflict, so the PK below IS the conflict key.
create table grain_price_snapshot (
  iso_year    int  not null,
  iso_week    int  not null,
  customer_id text not null,
  grade       text not null,
  price       int  not null,
  created_at  timestamptz not null default now(),
  primary key (iso_year, iso_week, customer_id, grade)
);

alter table grain_price_snapshot enable row level security;
revoke all on grain_price_snapshot from anon, authenticated;
grant all on grain_price_snapshot to service_role;

-- 2. Generated per-customer content for a run (text block, or JSON-encoded email payload).
--    save_generated() upserts with NO on_conflict -> PK is the conflict key.
create table grain_generated (
  run_id      text not null,
  channel     text not null,
  customer_id text not null,
  sf_id       text,
  content     text not null,
  created_at  timestamptz not null default now(),
  primary key (run_id, channel, customer_id)
);

-- the delivery step looks content up per customer; PK leads with run_id, so index customer_id
create index idx_grain_generated_customer_id on grain_generated (customer_id);

alter table grain_generated enable row level security;
revoke all on grain_generated from anon, authenticated;
grant all on grain_generated to service_role;
