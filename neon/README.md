# Neon database setup

The app keeps Supabase Auth for email/password and GitHub sign-in. Neon stores application data and SDK-ingested runs. The dedicated Neon project is `experiment-dashboard` (`still-sunset-52717975`) in `aws-us-east-2`.

## Local configuration

Link the project without changing `.env` and pull its pooled and direct database URLs into the ignored `.env.local` file:

```powershell
neon link --project-id still-sunset-52717975 -y --no-env-pull --no-config
neon env pull --env DATABASE_URL --env DATABASE_URL_UNPOOLED --file .env.local
```

Set these additional values in `.env.local`:

```dotenv
VITE_SUPABASE_URL=https://<supabase-project-ref>.supabase.co
VITE_SUPABASE_ANON_KEY=<supabase-anon-key>
VITE_NEON_DATA_API_URL=<neon-data-api-url>/neondb/rest/v1
```

`VITE_NEON_DATA_API_URL` is public. Never use a `VITE_` prefix for either Postgres connection string.

The Neon Data API must validate Supabase Auth tokens as an external provider:

- JWKS URL: `https://<supabase-project-ref>.supabase.co/auth/v1/.well-known/jwks.json`
- JWT audience: `authenticated`
- Exposed schema: `public`

The Supabase JWT must use a signing key published by its JWKS endpoint and include `role: authenticated` and a UUID `sub`. The current Supabase project uses ES256. If the provider or signing key changes, verify the Data API configuration before deploying.

Apply the schema and refresh the API cache:

```powershell
npm run db:neon:migrate
neon data-api refresh-schema --project-id still-sunset-52717975 --branch main --database neondb
```

## Copy existing Supabase rows

The data copy is explicit and non-destructive to Supabase. It copies only the `public` application tables; it does not migrate Supabase Auth users, credentials, or schemas.

1. Pause writes to the app while copying.
2. Add the **direct** Supabase Postgres connection string to the ignored `.env.local` file:

   ```dotenv
   SUPABASE_DB_URL=<direct-supabase-postgres-url>
   ```

3. Ensure the Neon application schema is applied and the Neon target tables are empty.
4. Run:

   ```powershell
   npm run db:neon:copy-supabase
   ```

The script opens a read-only repeatable-read transaction on Supabase, streams rows into Neon in foreign-key order, and checks row counts. It wraps the Neon import in a transaction and refuses to copy if any target application table is non-empty. The source database is never modified.

After the copy, keep Supabase data intact until the Neon-backed app has been validated. Supabase Auth remains active, and the original user UUIDs continue to own their migrated rows.

## Deploy the app and SDK endpoint

The Vercel deployment needs these environment variables:

- `VITE_SUPABASE_URL`
- `VITE_SUPABASE_ANON_KEY`
- `VITE_NEON_DATA_API_URL`
- `DATABASE_URL` (the pooled Neon connection string, server-side only)

Do not deploy `SUPABASE_DB_URL` or `DATABASE_URL_UNPOOLED` for normal runtime. The SDK endpoint is `/api/experiment-ingest`; the Settings page displays its URL for SDK configuration. `npm run dev` serves the Vite frontend only; use the Vercel development runtime when testing the API locally.

Apply `supabase/migrations/006_auth_user_deletion.sql` to Supabase. The account deletion flow first deletes the user's Neon data and then deletes their Supabase Auth identity.
