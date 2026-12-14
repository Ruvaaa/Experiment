create or replace function public.delete_user()
returns void
language sql
security definer
set search_path = auth, pg_temp
as $$
  delete from auth.users where id = auth.uid();
$$;

revoke all on function public.delete_user() from public;
grant execute on function public.delete_user() to authenticated;
