import { Client } from 'pg'
import copyStreams from 'pg-copy-streams'
import { pipeline } from 'node:stream/promises'

const sourceUrl = process.env.SUPABASE_DB_URL
const targetUrl = process.env.DATABASE_URL_UNPOOLED
if (!sourceUrl || !targetUrl) {
  throw new Error('Set SUPABASE_DB_URL and DATABASE_URL_UNPOOLED in the ignored .env.local file.')
}

function connectionAddress(value, label) {
  try {
    const url = new URL(value)
    return { host: url.host, database: url.pathname }
  } catch {
    throw new Error(`${label} must be a valid Postgres connection URL.`)
  }
}

const sourceAddress = connectionAddress(sourceUrl, 'SUPABASE_DB_URL')
const targetAddress = connectionAddress(targetUrl, 'DATABASE_URL_UNPOOLED')
if (sourceAddress.host === targetAddress.host && sourceAddress.database === targetAddress.database) {
  throw new Error('The Supabase source and Neon target must be different databases.')
}

const tables = [
  'profiles',
  'datasets',
  'models',
  'projects',
  'experiments',
  'experiment_runs',
  'notes',
  'user_milestones',
  'run_metric_history',
  'experiment_artifacts',
  'sdk_api_keys',
  'sdk_api_key_usage',
]
const source = new Client({ connectionString: sourceUrl })
const target = new Client({ connectionString: targetUrl })
const { to: copyTo, from: copyFrom } = copyStreams
let sourceTransactionOpen = false
let targetTransactionOpen = false

async function rowCount(client, table) {
  const result = await client.query(`select count(*)::text as count from public.${table}`)
  return BigInt(result.rows[0].count)
}

try {
  await source.connect()
  await target.connect()
  await source.query('begin transaction isolation level repeatable read read only')
  sourceTransactionOpen = true

  const sourceCounts = new Map()
  for (const table of tables) {
    const count = await rowCount(source, table)
    sourceCounts.set(table, count)
  }
  if ([...sourceCounts.values()].every(count => count === 0n)) {
    throw new Error('The Supabase public application tables are empty; no data was copied.')
  }

  for (const table of tables) {
    const count = await rowCount(target, table)
    if (count !== 0n) {
      throw new Error(`Neon table public.${table} is not empty. Refusing to duplicate or overwrite data.`)
    }
  }

  await target.query('begin')
  targetTransactionOpen = true
  for (const table of tables) {
    const sourceCount = sourceCounts.get(table)
    if (sourceCount === 0n) continue

    await pipeline(
      source.query(copyTo(`copy public.${table} to stdout with (format csv)`)),
      target.query(copyFrom(`copy public.${table} from stdin with (format csv)`)),
    )
    const copiedCount = await rowCount(target, table)
    if (copiedCount !== sourceCount) {
      throw new Error(`Row count mismatch for public.${table}; expected ${sourceCount}, copied ${copiedCount}.`)
    }
  }
  await target.query('commit')
  targetTransactionOpen = false
  await source.query('commit')
  sourceTransactionOpen = false

  const totalRows = [...sourceCounts.values()].reduce((sum, count) => sum + count, 0n)
  console.log(`Copied ${totalRows} public application rows into Neon. The Supabase source was not modified.`)
} catch (error) {
  if (targetTransactionOpen) {
    try {
      await target.query('rollback')
    } catch (rollbackError) {
      console.error('Failed to roll back the Neon data copy.', rollbackError)
    }
  }
  if (sourceTransactionOpen) {
    try {
      await source.query('rollback')
    } catch (rollbackError) {
      console.error('Failed to release the Supabase read transaction.', rollbackError)
    }
  }
  console.error('Supabase-to-Neon data copy failed.', error)
  process.exitCode = 1
} finally {
  await Promise.all([source.end(), target.end()])
}
