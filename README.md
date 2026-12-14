# Experiment

A polished, production-quality ML experiment tracking and analytics platform. Record experiments, track runs, compare models, and analyze performance over time — all in one clean dashboard.

![Stack](https://img.shields.io/badge/React-19-blue?style=flat-square) ![TypeScript](https://img.shields.io/badge/TypeScript-strict-blue?style=flat-square) ![Neon](https://img.shields.io/badge/Neon-Postgres-green?style=flat-square) ![Supabase](https://img.shields.io/badge/Supabase-Auth-green?style=flat-square) ![Tailwind](https://img.shields.io/badge/Tailwind-CSS-38bdf8?style=flat-square)

---

## Features

- **Experiments** — create, edit, duplicate, archive, and favorite experiments
- **Runs** — track multiple runs per experiment with full metrics and hyperparameters
- **Compare** — side-by-side comparison of experiments/runs with best-value highlighting
- **Analytics** — charts for accuracy over time, performance by model, training time, and more
- **Datasets & Models** — manage reusable dataset and model records
- **Notes** — lightweight workspace notes with tagging and search
- **Authentication** — Supabase Auth with persistent sessions; application data is protected by Neon Postgres RLS
- **Dashboard** — greeting, summary stats, recent activity, quick-add modal, day streak

---

## Quick Start

### Prerequisites

- Node.js 20.19+
- Existing Supabase Auth project
- Neon CLI signed in to the organization containing the linked project

### 1. Install dependencies

```bash
npm install
```

### 2. Configure Supabase Auth

Use the existing Supabase Auth project. Copy its **Project URL** and **anon public** key from **Project Settings → API**.

### 3. Link Neon and configure environment variables

Link the dedicated Neon project and pull its database URLs into the ignored local environment file:

```powershell
neon link --project-id still-sunset-52717975 -y --no-env-pull --no-config
neon env pull --env DATABASE_URL --env DATABASE_URL_UNPOOLED --file .env.local
```

Set these values in `.env.local`:

```env
VITE_SUPABASE_URL=https://your-project-ref.supabase.co
VITE_SUPABASE_ANON_KEY=your_supabase_anon_key
VITE_NEON_DATA_API_URL=https://your-neon-data-api-url/neondb/rest/v1
```

The Neon Data API must use **Supabase** as an external JWT provider, with the Supabase JWKS URL and `authenticated` audience. The target project is already configured this way. Keep `DATABASE_URL` server-side and never expose it through a `VITE_` variable.

### 4. Create the Neon schema

```powershell
npm run db:neon:migrate
neon data-api refresh-schema --project-id still-sunset-52717975 --branch main --database neondb
```

To copy existing Supabase application rows, add the direct Supabase Postgres URL as `SUPABASE_DB_URL` in the ignored `.env.local` file, pause app writes during the cutover, and run `npm run db:neon:copy-supabase`. The copy is read-only on Supabase and refuses to write into non-empty Neon tables. See [Neon migration and deployment](neon/README.md).

### 5. Enable email authentication

In your Supabase dashboard:

1. Go to **Authentication → Providers**
2. Confirm **Email** is enabled (it is by default)
3. Optionally disable **Confirm email** during development so you can sign up and log in immediately without clicking a confirmation link

> To disable email confirmation: **Authentication → Email Templates → Confirm signup** → toggle off "Enable email confirmations" in **Authentication → Settings**.

Apply `supabase/migrations/006_auth_user_deletion.sql` to Supabase so account deletion removes the Supabase Auth user after deleting that user's Neon data.

### 6. Start the dev server

```bash
npm run dev
```

Open [http://localhost:5173](http://localhost:5173) and sign in. Supabase still handles authentication; the app creates a Neon profile on the user's first sign-in.

---

## Environment Variables

| Variable | Description |
|---|---|
| `VITE_SUPABASE_URL` | Your Supabase project URL (from Project Settings → API) |
| `VITE_SUPABASE_ANON_KEY` | Your Supabase anon/public key (from Project Settings → API) |
| `VITE_NEON_DATA_API_URL` | Neon Data API URL ending in `/neondb/rest/v1` |
| `DATABASE_URL` | Pooled Neon connection string, used only by the Vercel SDK ingestion function |
| `DATABASE_URL_UNPOOLED` | Direct Neon connection string, used for schema/data migrations |
| `SUPABASE_DB_URL` | Direct Supabase connection string, used only to copy existing app rows |

Never commit `.env`, `.env.local`, or database connection strings. Only the `VITE_` values are public.

---

## Project Structure

```
src/
  components/
    auth/         # ProtectedRoute
    layout/       # Sidebar, PageLayout
    ui/           # Button, Card, Badge, Input, Modal, EmptyState, etc.
  contexts/
    AuthContext   # Supabase session plus Neon profile
    ToastContext  # Global toast notifications
  lib/
    supabase.ts   # Supabase Auth and Neon Data API clients
    utils.ts      # Formatting, date helpers
    hooks/        # React Query hooks for every entity
  pages/
    auth/         # LoginPage, SignUpPage, ResetPasswordPage
    DashboardPage, ExperimentsPage, ExperimentDetailPage
    ComparePage, AnalyticsPage, DatasetsPage
    ModelsPage, NotesPage, SettingsPage
  types/
    index.ts      # All domain types (no `any`)
supabase/
  migrations/
    006_auth_user_deletion.sql
neon/
  migrations/
    001_application_schema.sql
server/
  experimentIngest.ts        # Vercel SDK ingestion backed by Neon
```

---

## Tech Stack

| Tool | Purpose |
|---|---|
| React 18 + Vite | UI framework and build tool |
| TypeScript (strict) | Type safety |
| Tailwind CSS | Styling and design system |
| Supabase Auth | Sign-in, OAuth, and user identity |
| Neon Postgres + Data API | Application data, RLS, and SDK ingestion |
| @tanstack/react-query | Data fetching, caching, and mutations |
| React Router v6 | Client-side routing |
| Recharts | Analytics charts |
| React Hook Form + Zod | Form handling and validation |
| Lucide React | Icon library |
| date-fns | Date formatting |

---

## Database Schema

All application tables in Neon have Row Level Security enabled. Supabase user UUIDs are retained as row owners, without foreign keys to Supabase's private `auth.users` schema.

```
profiles          — extends auth.users (full_name, username, avatar_url)
experiments       — core experiment records (links to models + datasets)
experiment_runs   — individual runs with metrics + hyperparameters
datasets          — reusable dataset records
models            — reusable model records
notes             — workspace notes
user_milestones   — milestone tracking (first experiment, etc.)
```

The app creates a Neon `profiles` row from Supabase user metadata on the user's first sign-in. Neon Data API validates Supabase JWTs and applies the database policies.

---

## Building for Production

```bash
npm run build
```

Output lands in `dist/`. The bundle is ~1.1 MB unminified — if you want to reduce it, add route-based code splitting with `React.lazy()`.

---

## Troubleshooting

**"NetworkError when attempting to fetch resource" on signup/login**
→ Your `.env` file is missing or has placeholder values. Follow step 3 above.

**Sign up succeeds but I can't log in / data doesn't appear**
→ Email confirmation is enabled. Check your inbox for a confirmation email, or disable email confirmations in Supabase Authentication settings for development.

**Tables don't exist / queries fail**
→ The SQL migration hasn't been run yet. Follow step 4 above.

**Profile not created after signup**
→ The `handle_new_user` trigger requires the migration to have been run. Re-run the SQL migration, then create a new account.

---

## Python SDK

The complete beginner's guide to installation, every public argument, metrics, framework integrations, errors, retries, security, and troubleshooting is in [USAGE.md](USAGE.md).
