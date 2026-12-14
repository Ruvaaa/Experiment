begin;

create extension if not exists pgcrypto with schema public;

create table if not exists public.profiles (
  id uuid primary key,
  username text,
  full_name text,
  avatar_url text,
  created_at timestamptz default now(),
  updated_at timestamptz default now()
);

create table if not exists public.datasets (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid(),
  name text not null,
  description text,
  task_type text,
  num_samples integer,
  num_classes integer,
  source text,
  notes text,
  tags text[] default '{}',
  created_at timestamptz default now(),
  updated_at timestamptz default now()
);

create table if not exists public.models (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid(),
  name text not null,
  model_type text,
  framework text,
  description text,
  notes text,
  tags text[] default '{}',
  created_at timestamptz default now(),
  updated_at timestamptz default now()
);

create table if not exists public.projects (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid(),
  name text not null check (char_length(trim(name)) between 1 and 100),
  description text,
  created_at timestamptz default now(),
  updated_at timestamptz default now()
);

create table if not exists public.experiments (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid(),
  name text not null,
  description text,
  model_id uuid references public.models(id) on delete set null,
  dataset_id uuid references public.datasets(id) on delete set null,
  project_id uuid references public.projects(id) on delete set null,
  status text default 'active',
  is_favorite boolean default false,
  tags text[] default '{}',
  notes text,
  task_type text,
  git_repository text,
  git_commit text,
  random_seed bigint,
  framework text,
  hyperparameters jsonb not null default '{}'::jsonb,
  custom_metrics jsonb not null default '{}'::jsonb,
  source text not null default 'manual',
  created_at timestamptz default now(),
  updated_at timestamptz default now()
);

create table if not exists public.experiment_runs (
  id uuid primary key default gen_random_uuid(),
  experiment_id uuid references public.experiments(id) on delete cascade not null,
  user_id uuid not null default auth.uid(),
  run_number integer not null check (run_number > 0),
  accuracy numeric(6,4),
  precision_score numeric(6,4),
  recall numeric(6,4),
  f1_score numeric(6,4),
  loss numeric(10,6),
  epochs integer,
  learning_rate numeric(10,8),
  batch_size integer,
  training_time_seconds numeric,
  notes text,
  status text not null default 'completed'
    check (status in ('queued', 'running', 'completed', 'failed', 'cancelled')),
  started_at timestamptz,
  completed_at timestamptz,
  hyperparameters jsonb not null default '{}'::jsonb,
  custom_metrics jsonb not null default '{}'::jsonb,
  model_config jsonb not null default '{}'::jsonb,
  environment jsonb not null default '{}'::jsonb,
  random_seed bigint,
  error_message text,
  source text not null default 'manual',
  client_event_id text,
  created_at timestamptz default now(),
  updated_at timestamptz default now()
);

create table if not exists public.notes (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid(),
  title text not null,
  content text,
  tags text[] default '{}',
  created_at timestamptz default now(),
  updated_at timestamptz default now()
);

create table if not exists public.user_milestones (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid(),
  milestone_type text not null,
  achieved_at timestamptz default now()
);

create table if not exists public.run_metric_history (
  id uuid primary key default gen_random_uuid(),
  run_id uuid references public.experiment_runs(id) on delete cascade not null,
  user_id uuid not null default auth.uid(),
  step bigint not null check (step >= 0),
  epoch bigint check (epoch is null or epoch >= 0),
  metrics jsonb not null check (jsonb_typeof(metrics) = 'object'),
  client_event_id text,
  event_timestamp timestamptz,
  recorded_at timestamptz default now(),
  unique (run_id, client_event_id)
);

create table if not exists public.experiment_artifacts (
  id uuid primary key default gen_random_uuid(),
  experiment_id uuid references public.experiments(id) on delete cascade not null,
  run_id uuid references public.experiment_runs(id) on delete set null,
  user_id uuid not null default auth.uid(),
  name text not null,
  kind text not null default 'other',
  uri text not null,
  metadata jsonb not null default '{}'::jsonb,
  created_at timestamptz default now(),
  unique (experiment_id, uri)
);

create table if not exists public.sdk_api_keys (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid(),
  project_id uuid references public.projects(id) on delete cascade not null,
  name text not null check (char_length(trim(name)) between 1 and 100),
  key_hash text not null unique check (key_hash ~ '^[0-9a-f]{64}$'),
  key_prefix text not null,
  last_used_at timestamptz,
  revoked_at timestamptz,
  created_at timestamptz default now(),
  unique (project_id, name)
);

create table if not exists public.sdk_api_key_usage (
  key_id uuid references public.sdk_api_keys(id) on delete cascade not null,
  bucket_start timestamptz not null,
  request_count integer not null default 0,
  primary key (key_id, bucket_start)
);

alter table public.profiles enable row level security;
alter table public.datasets enable row level security;
alter table public.models enable row level security;
alter table public.projects enable row level security;
alter table public.experiments enable row level security;
alter table public.experiment_runs enable row level security;
alter table public.notes enable row level security;
alter table public.user_milestones enable row level security;
alter table public.run_metric_history enable row level security;
alter table public.experiment_artifacts enable row level security;
alter table public.sdk_api_keys enable row level security;
alter table public.sdk_api_key_usage enable row level security;

drop policy if exists "Users can view own profile" on public.profiles;
create policy "Users can view own profile" on public.profiles
  for select to authenticated using (auth.uid() = id);
drop policy if exists "Users can update own profile" on public.profiles;
create policy "Users can update own profile" on public.profiles
  for update to authenticated using (auth.uid() = id) with check (auth.uid() = id);
drop policy if exists "Users can insert own profile" on public.profiles;
create policy "Users can insert own profile" on public.profiles
  for insert to authenticated with check (auth.uid() = id);

drop policy if exists "Users own datasets" on public.datasets;
create policy "Users own datasets" on public.datasets
  for all to authenticated using (auth.uid() = user_id) with check (auth.uid() = user_id);
drop policy if exists "Users own models" on public.models;
create policy "Users own models" on public.models
  for all to authenticated using (auth.uid() = user_id) with check (auth.uid() = user_id);
drop policy if exists "Users own projects" on public.projects;
create policy "Users own projects" on public.projects
  for all to authenticated using (auth.uid() = user_id) with check (auth.uid() = user_id);
drop policy if exists "Users own experiments" on public.experiments;
create policy "Users own experiments" on public.experiments
  for all to authenticated using (auth.uid() = user_id) with check (auth.uid() = user_id);
drop policy if exists "Users own runs" on public.experiment_runs;
create policy "Users own runs" on public.experiment_runs
  for all to authenticated using (auth.uid() = user_id) with check (auth.uid() = user_id);
drop policy if exists "Users own notes" on public.notes;
create policy "Users own notes" on public.notes
  for all to authenticated using (auth.uid() = user_id) with check (auth.uid() = user_id);
drop policy if exists "Users own milestones" on public.user_milestones;
create policy "Users own milestones" on public.user_milestones
  for all to authenticated using (auth.uid() = user_id) with check (auth.uid() = user_id);
drop policy if exists "Users own run metrics" on public.run_metric_history;
create policy "Users own run metrics" on public.run_metric_history
  for all to authenticated using (auth.uid() = user_id) with check (auth.uid() = user_id);
drop policy if exists "Users own artifacts" on public.experiment_artifacts;
create policy "Users own artifacts" on public.experiment_artifacts
  for all to authenticated using (auth.uid() = user_id) with check (auth.uid() = user_id);
drop policy if exists "Users view own SDK keys" on public.sdk_api_keys;
create policy "Users view own SDK keys" on public.sdk_api_keys
  for select to authenticated using (auth.uid() = user_id);

create or replace function public.enforce_core_tracking_owner()
returns trigger language plpgsql security invoker set search_path = public, pg_temp
as $$
begin
  if new.project_id is not null and not exists (
    select 1 from public.projects where id = new.project_id and user_id = new.user_id
  ) then
    raise exception 'project owner does not match experiment owner';
  end if;
  if new.model_id is not null and not exists (
    select 1 from public.models where id = new.model_id and user_id = new.user_id
  ) then
    raise exception 'model owner does not match experiment owner';
  end if;
  if new.dataset_id is not null and not exists (
    select 1 from public.datasets where id = new.dataset_id and user_id = new.user_id
  ) then
    raise exception 'dataset owner does not match experiment owner';
  end if;
  return new;
end;
$$;
drop trigger if exists enforce_core_tracking_owner_trigger on public.experiments;
create trigger enforce_core_tracking_owner_trigger
  before insert or update on public.experiments
  for each row execute function public.enforce_core_tracking_owner();

create or replace function public.enforce_run_owner()
returns trigger language plpgsql security invoker set search_path = public, pg_temp
as $$
begin
  if not exists (
    select 1 from public.experiments e
    where e.id = new.experiment_id and e.user_id = new.user_id
  ) then
    raise exception 'run owner does not match experiment owner';
  end if;
  return new;
end;
$$;
drop trigger if exists enforce_run_owner_trigger on public.experiment_runs;
create trigger enforce_run_owner_trigger
  before insert or update on public.experiment_runs
  for each row execute function public.enforce_run_owner();

create or replace function public.enforce_metric_owner()
returns trigger language plpgsql security invoker set search_path = public, pg_temp
as $$
begin
  if not exists (
    select 1 from public.experiment_runs r
    where r.id = new.run_id and r.user_id = new.user_id
  ) then
    raise exception 'metric owner does not match run owner';
  end if;
  return new;
end;
$$;
drop trigger if exists enforce_metric_owner_trigger on public.run_metric_history;
create trigger enforce_metric_owner_trigger
  before insert or update on public.run_metric_history
  for each row execute function public.enforce_metric_owner();

create or replace function public.enforce_run_lifecycle()
returns trigger language plpgsql security invoker set search_path = public, pg_temp
as $$
begin
  if old.status in ('completed', 'failed', 'cancelled')
     and new.status not in ('completed', 'failed', 'cancelled') then
    raise exception 'terminal run status cannot be changed to %', new.status;
  end if;
  if new.status in ('completed', 'failed', 'cancelled') then
    new.completed_at := coalesce(old.completed_at, new.completed_at, now());
  else
    new.completed_at := null;
  end if;
  return new;
end;
$$;
drop trigger if exists enforce_run_lifecycle_trigger on public.experiment_runs;
create trigger enforce_run_lifecycle_trigger
  before update on public.experiment_runs
  for each row execute function public.enforce_run_lifecycle();

create or replace function public.assign_run_number()
returns trigger language plpgsql security invoker set search_path = public, pg_temp
as $$
begin
  if new.run_number is null then
    perform pg_advisory_xact_lock(hashtextextended(new.experiment_id::text, 0));
    select coalesce(max(run_number), 0) + 1 into new.run_number
    from public.experiment_runs where experiment_id = new.experiment_id;
  end if;
  return new;
end;
$$;
drop trigger if exists assign_run_number_trigger on public.experiment_runs;
create trigger assign_run_number_trigger
  before insert on public.experiment_runs
  for each row execute function public.assign_run_number();

create or replace function public.create_sdk_api_key(p_project_id uuid, p_name text)
returns table(id uuid, plaintext_key text, key_prefix text)
language plpgsql security definer set search_path = public, pg_temp
as $$
declare
  v_user uuid := auth.uid();
  v_secret text;
  v_hash text;
  v_id uuid := gen_random_uuid();
begin
  if v_user is null then
    raise exception 'Authentication required';
  end if;
  if p_project_id is null or not exists (
    select 1 from public.projects where projects.id = p_project_id and projects.user_id = v_user
  ) then
    raise exception 'Project not found or you do not own it';
  end if;
  if p_name is null or char_length(trim(p_name)) not between 1 and 100 then
    raise exception 'Key name must contain 1-100 characters';
  end if;

  v_secret := 'exp_' || encode(public.gen_random_bytes(32), 'hex');
  v_hash := encode(public.digest(v_secret, 'sha256'), 'hex');
  insert into public.sdk_api_keys(id, user_id, project_id, name, key_hash, key_prefix)
  values (v_id, v_user, p_project_id, trim(p_name), v_hash, left(v_secret, 12));
  id := v_id;
  plaintext_key := v_secret;
  key_prefix := left(v_secret, 12);
  return next;
end;
$$;

create or replace function public.revoke_sdk_api_key(p_key_id uuid)
returns void language sql security definer set search_path = public, pg_temp
as $$
  update public.sdk_api_keys set revoked_at = now()
  where id = p_key_id and user_id = auth.uid();
$$;

create or replace function public.record_sdk_ingest_request(p_key_id uuid, p_limit integer default 120)
returns boolean language plpgsql security definer set search_path = public, pg_temp
as $$
declare
  v_bucket timestamptz := date_trunc('minute', now());
  v_count integer;
begin
  insert into public.sdk_api_key_usage(key_id, bucket_start, request_count)
  values (p_key_id, v_bucket, 1)
  on conflict (key_id, bucket_start)
  do update set request_count = public.sdk_api_key_usage.request_count + 1
  returning request_count into v_count;
  return v_count <= greatest(p_limit, 1);
end;
$$;

create or replace function public.delete_user_data()
returns void language plpgsql security definer set search_path = public, pg_temp
as $$
declare
  v_user uuid := auth.uid();
begin
  if v_user is null then
    raise exception 'Authentication required';
  end if;
  delete from public.notes where user_id = v_user;
  delete from public.user_milestones where user_id = v_user;
  delete from public.experiment_artifacts where user_id = v_user;
  delete from public.experiment_runs where user_id = v_user;
  delete from public.experiments where user_id = v_user;
  delete from public.models where user_id = v_user;
  delete from public.datasets where user_id = v_user;
  delete from public.sdk_api_keys where user_id = v_user;
  delete from public.projects where user_id = v_user;
  delete from public.profiles where id = v_user;
end;
$$;

create index if not exists experiments_project_idx on public.experiments(project_id);
create index if not exists runs_status_idx on public.experiment_runs(status);
create index if not exists runs_experiment_created_idx on public.experiment_runs(experiment_id, created_at);
create unique index if not exists experiment_runs_client_event_unique
  on public.experiment_runs(experiment_id, client_event_id) where client_event_id is not null;
create unique index if not exists experiment_runs_experiment_number_unique
  on public.experiment_runs(experiment_id, run_number);
create index if not exists metric_history_run_step_idx
  on public.run_metric_history(run_id, step);

grant usage on schema public to authenticated;
grant select, insert, update, delete on
  public.profiles,
  public.datasets,
  public.models,
  public.projects,
  public.experiments,
  public.experiment_runs,
  public.notes,
  public.user_milestones,
  public.run_metric_history,
  public.experiment_artifacts
to authenticated;
grant select on public.sdk_api_keys to authenticated;

revoke all on function public.create_sdk_api_key(uuid, text) from public;
revoke all on function public.revoke_sdk_api_key(uuid) from public;
revoke all on function public.record_sdk_ingest_request(uuid, integer) from public, authenticated;
revoke all on function public.delete_user_data() from public;
grant execute on function public.create_sdk_api_key(uuid, text) to authenticated;
grant execute on function public.revoke_sdk_api_key(uuid) to authenticated;
grant execute on function public.delete_user_data() to authenticated;
alter default privileges revoke execute on functions from public;

commit;
