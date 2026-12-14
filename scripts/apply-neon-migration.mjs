import { readFile } from 'node:fs/promises'
import { Client } from 'pg'

const connectionString = process.env.DATABASE_URL_UNPOOLED
if (!connectionString) {
  throw new Error('DATABASE_URL_UNPOOLED is required in .env.local to apply Neon migrations.')
}

const migrationUrl = new URL('../neon/migrations/001_application_schema.sql', import.meta.url)
const migration = await readFile(migrationUrl, 'utf8')
const client = new Client({ connectionString })

try {
  await client.connect()
  await client.query(migration)
  console.log('Applied neon/migrations/001_application_schema.sql.')
} catch (error) {
  console.error('Failed to apply the Neon application schema.', error)
  process.exitCode = 1
} finally {
  await client.end()
}
