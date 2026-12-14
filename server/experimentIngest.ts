import { createHash } from 'node:crypto'
import { Pool, type PoolClient, type QueryResultRow } from 'pg'
import { attachDatabasePool } from '@vercel/functions'
import type { VercelRequest, VercelResponse } from '@vercel/node'

const MAX_BODY_BYTES = 256 * 1024
const API_KEY_PATTERN = /^exp_[a-f0-9]{64}$/
const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i
const TERMINAL_STATUSES = ['completed', 'failed', 'cancelled']
const RUN_STATUSES = ['queued', 'running', ...TERMINAL_STATUSES]

const pool = process.env.DATABASE_URL
  ? new Pool({
      connectionString: process.env.DATABASE_URL,
      max: 1,
      idleTimeoutMillis: 5000,
      connectionTimeoutMillis: 5000,
    })
  : null

if (pool) attachDatabasePool(pool)

type JsonObject = Record<string, unknown>
type ApiResponse = { status: number; body: unknown; headers?: Record<string, string> }

interface ApiKeyRow extends QueryResultRow {
  id: string
  project_id: string
  user_id: string
}

interface ExperimentRow extends QueryResultRow {
  id: string
  user_id: string
}

interface RunOwnershipRow extends QueryResultRow {
  id: string
  experiment_id: string
  project_id: string | null
}

class HttpError extends Error {
  constructor(message: string, readonly status: number) {
    super(message)
  }
}

const isObject = (value: unknown): value is JsonObject =>
  value !== null && typeof value === 'object' && !Array.isArray(value)

const isFiniteNumber = (value: unknown): value is number =>
  typeof value === 'number' && Number.isFinite(value)

const isValidTimestamp = (value: unknown) =>
  typeof value === 'string' && value.length <= 64 && !Number.isNaN(Date.parse(value))

function parseBody(req: VercelRequest): JsonObject {
  let value: unknown = req.body
  if (typeof value === 'string') {
    try {
      value = JSON.parse(value)
    } catch {
      throw new HttpError('Malformed JSON', 400)
    }
  }
  if (!isObject(value)) throw new HttpError('JSON body must be an object', 400)
  if (Buffer.byteLength(JSON.stringify(value), 'utf8') > MAX_BODY_BYTES) {
    throw new HttpError('Request body too large', 413)
  }
  return value
}

function validateStringFields(body: JsonObject, names: string[]) {
  for (const name of names) {
    const value = body[name]
    if (value !== undefined && (typeof value !== 'string' || !value.trim() || value.length > 200)) {
      throw new HttpError(`${name} must be a non-empty string up to 200 characters`, 400)
    }
  }
}

function validateObjectFields(body: JsonObject, names: string[]) {
  for (const name of names) {
    if (body[name] !== undefined && !isObject(body[name])) {
      throw new HttpError(`${name} must be an object`, 400)
    }
  }
}

function applyRunMetrics(update: Record<string, unknown>, metrics: JsonObject) {
  const normalized = new Map(Object.entries(metrics).map(([name, value]) => [name.toLowerCase(), value]))
  const aliases: Record<string, string[]> = {
    accuracy: ['val_accuracy', 'eval_accuracy', 'val_accuracy_score', 'eval_accuracy_score', 'accuracy', 'accuracy_score', 'acc', 'val_acc'],
    precision_score: ['val_precision', 'eval_precision', 'val_precision_score', 'eval_precision_score', 'precision_score', 'precision'],
    recall: ['val_recall', 'eval_recall', 'val_recall_score', 'eval_recall_score', 'recall'],
    f1_score: ['val_f1', 'eval_f1', 'val_f1_score', 'eval_f1_score', 'f1_score', 'f1'],
    loss: ['val_loss', 'eval_loss', 'loss', 'train_loss'],
    learning_rate: ['learning_rate', 'lr'],
  }

  for (const [field, names] of Object.entries(aliases)) {
    const metricName = names.find(name => isFiniteNumber(normalized.get(name)))
    const value = metricName ? normalized.get(metricName) : undefined
    if (isFiniteNumber(value)) update[field] = value
  }
}

async function resolveCatalogEntry(
  client: PoolClient,
  table: 'models' | 'datasets',
  userId: string,
  name: string,
  framework?: string,
) {
  const { rows } = await client.query<{ id: string }>(
    `select id from public.${table} where user_id = $1 and name = $2 order by created_at asc limit 1`,
    [userId, name],
  )
  if (rows[0]) return rows[0].id

  const values: unknown[] = [userId, name]
  let query = `insert into public.${table} (user_id, name) values ($1, $2)`
  if (table === 'models' && framework) {
    values.push(framework)
    query = `insert into public.models (user_id, name, framework) values ($1, $2, $3)`
  }
  const created = await client.query<{ id: string }>(`${query} returning id`, values)
  return created.rows[0].id
}

async function createRun(
  database: Pool,
  key: ApiKeyRow,
  body: JsonObject,
): Promise<ApiResponse> {
  const experimentName = typeof body.experiment_name === 'string' ? body.experiment_name.trim() : ''
  if (!experimentName || experimentName.length > 200) {
    throw new HttpError('experiment_name must contain 1-200 characters', 400)
  }
  validateStringFields(body, ['model_name', 'dataset_name', 'framework'])
  validateObjectFields(body, ['hyperparameters', 'model_config', 'environment', 'custom_metrics'])
  if (body.description !== undefined && (typeof body.description !== 'string' || body.description.length > 2000)) {
    throw new HttpError('description must be a string up to 2000 characters', 400)
  }
  if (
    body.tags !== undefined
    && (!Array.isArray(body.tags) || body.tags.length > 20 || !body.tags.every(value => typeof value === 'string' && value.length <= 50))
  ) {
    throw new HttpError('tags must contain at most 20 strings of 50 characters', 400)
  }
  if (body.started_at !== undefined && !isValidTimestamp(body.started_at)) {
    throw new HttpError('started_at must be a valid ISO timestamp', 400)
  }
  if (body.completed_at !== undefined && !isValidTimestamp(body.completed_at)) {
    throw new HttpError('completed_at must be a valid ISO timestamp', 400)
  }

  const status = body.status ?? 'running'
  if (typeof status !== 'string' || !RUN_STATUSES.includes(status)) {
    throw new HttpError('Invalid run status', 400)
  }
  const eventId = typeof body.client_event_id === 'string' && body.client_event_id.length <= 128
    ? body.client_event_id
    : null
  const client = await database.connect()

  try {
    await client.query('begin')

    let experimentResult = await client.query<ExperimentRow>(
      `select id, user_id from public.experiments
       where project_id = $1 and name = $2 and user_id = $3 limit 1`,
      [key.project_id, experimentName, key.user_id],
    )
    if (!experimentResult.rows[0]) {
      experimentResult = await client.query<ExperimentRow>(
        `select id, user_id from public.experiments
         where project_id is null and source = 'sdk' and name = $1 and user_id = $2
         order by created_at asc limit 1`,
        [experimentName, key.user_id],
      )
      if (experimentResult.rows[0]) {
        await client.query(
          'update public.experiments set project_id = $1 where id = $2',
          [key.project_id, experimentResult.rows[0].id],
        )
      }
    }

    const modelId = typeof body.model_name === 'string'
      ? await resolveCatalogEntry(
          client,
          'models',
          key.user_id,
          body.model_name,
          typeof body.framework === 'string' ? body.framework : undefined,
        )
      : null
    const datasetId = typeof body.dataset_name === 'string'
      ? await resolveCatalogEntry(client, 'datasets', key.user_id, body.dataset_name)
      : null

    let experiment = experimentResult.rows[0]
    if (!experiment) {
      const created = await client.query<ExperimentRow>(
        `insert into public.experiments
          (user_id, project_id, name, description, model_id, dataset_id, framework, status, is_favorite, tags, source)
         values ($1, $2, $3, $4, $5, $6, $7, 'active', false, $8, 'sdk')
         returning id, user_id`,
        [
          key.user_id,
          key.project_id,
          experimentName,
          body.description ?? null,
          modelId,
          datasetId,
          body.framework ?? null,
          body.tags ?? [],
        ],
      )
      experiment = created.rows[0]
    } else if (modelId || datasetId || body.framework) {
      await client.query(
        `update public.experiments
         set model_id = coalesce($2, model_id),
             dataset_id = coalesce($3, dataset_id),
             framework = coalesce($4, framework)
         where id = $1`,
        [experiment.id, modelId, datasetId, body.framework ?? null],
      )
    }

    const run = await client.query<JsonObject>(
      `insert into public.experiment_runs
        (experiment_id, user_id, run_number, status, source, started_at, completed_at,
         hyperparameters, model_config, environment, custom_metrics, random_seed,
         error_message, notes, client_event_id)
       values ($1, $2, null, $3, 'sdk', $4, $5, $6::jsonb, $7::jsonb, $8::jsonb,
         $9::jsonb, $10, $11, $12, $13)
       on conflict (experiment_id, client_event_id) where client_event_id is not null do nothing
       returning *`,
      [
        experiment.id,
        key.user_id,
        status,
        body.started_at ?? new Date().toISOString(),
        TERMINAL_STATUSES.includes(status) ? body.completed_at ?? new Date().toISOString() : null,
        JSON.stringify(body.hyperparameters ?? {}),
        JSON.stringify(body.model_config ?? {}),
        JSON.stringify(body.environment ?? {}),
        JSON.stringify(body.custom_metrics ?? {}),
        Number.isInteger(body.random_seed) ? body.random_seed : null,
        typeof body.error_message === 'string' ? body.error_message.slice(0, 4000) : null,
        typeof body.notes === 'string' ? body.notes.slice(0, 4000) : null,
        eventId,
      ],
    )

    if (run.rows[0]) {
      await client.query('commit')
      return { status: 201, body: { run: run.rows[0] } }
    }

    const duplicate = await client.query<JsonObject>(
      `select * from public.experiment_runs
       where experiment_id = $1 and client_event_id = $2 limit 1`,
      [experiment.id, eventId],
    )
    await client.query('commit')
    return { status: 200, body: { run: duplicate.rows[0], duplicate: true } }
  } catch (error) {
    try {
      await client.query('rollback')
    } catch (rollbackError) {
      console.error('Failed to roll back SDK run creation', rollbackError)
    }
    throw error
  } finally {
    client.release()
  }
}

async function updateRun(
  database: Pool,
  key: ApiKeyRow,
  runId: string,
  action: string,
  req: VercelRequest,
): Promise<ApiResponse> {
  const ownership = await database.query<RunOwnershipRow>(
    `select r.id, r.experiment_id, e.project_id
     from public.experiment_runs r
     join public.experiments e on e.id = r.experiment_id
     where r.id = $1 and r.user_id = $2 limit 1`,
    [runId, key.user_id],
  )
  const run = ownership.rows[0]
  if (!run || run.project_id !== key.project_id) return { status: 404, body: { error: 'Run not found' } }

  if (req.method === 'PATCH' && action === '') {
    const body = parseBody(req)
    validateObjectFields(body, ['hyperparameters', 'model_config', 'environment'])
    validateStringFields(body, ['model_name', 'dataset_name', 'framework'])

    const client = await database.connect()
    try {
      await client.query('begin')
      const updateColumns: string[] = ['updated_at = now()']
      const values: unknown[] = [runId, key.user_id]
      for (const name of ['hyperparameters', 'model_config', 'environment']) {
        if (body[name] !== undefined) {
          values.push(JSON.stringify(body[name]))
          updateColumns.push(`${name} = $${values.length}::jsonb`)
        }
      }
      const updated = await client.query<JsonObject>(
        `update public.experiment_runs set ${updateColumns.join(', ')}
         where id = $1 and user_id = $2 returning *`,
        values,
      )

      const experimentColumns: string[] = []
      const experimentValues: unknown[] = [run.experiment_id]
      if (typeof body.model_name === 'string') {
        const modelId = await resolveCatalogEntry(
          client,
          'models',
          key.user_id,
          body.model_name,
          typeof body.framework === 'string' ? body.framework : undefined,
        )
        experimentValues.push(modelId)
        experimentColumns.push(`model_id = $${experimentValues.length}`)
      }
      if (typeof body.dataset_name === 'string') {
        const datasetId = await resolveCatalogEntry(client, 'datasets', key.user_id, body.dataset_name)
        experimentValues.push(datasetId)
        experimentColumns.push(`dataset_id = $${experimentValues.length}`)
      }
      if (typeof body.framework === 'string') {
        experimentValues.push(body.framework)
        experimentColumns.push(`framework = $${experimentValues.length}`)
      }
      if (experimentColumns.length > 0) {
        await client.query(
          `update public.experiments set ${experimentColumns.join(', ')} where id = $1`,
          experimentValues,
        )
      }
      await client.query('commit')
      return { status: 200, body: { run: updated.rows[0] } }
    } catch (error) {
      try {
        await client.query('rollback')
      } catch (rollbackError) {
        console.error('Failed to roll back SDK run update', rollbackError)
      }
      throw error
    } finally {
      client.release()
    }
  }

  if (req.method === 'PATCH' && action === '/status') {
    const body = parseBody(req)
    if (typeof body.status !== 'string' || !RUN_STATUSES.includes(body.status)) {
      throw new HttpError('Invalid run status', 400)
    }
    const values: unknown[] = [runId, key.user_id, body.status]
    const columns = ['status = $3', 'updated_at = now()']
    if (body.status === 'running' && !body.started_at) columns.push('started_at = now()')
    if (TERMINAL_STATUSES.includes(body.status)) columns.push('completed_at = now()')
    if (typeof body.error_message === 'string') {
      values.push(body.error_message.slice(0, 4000))
      columns.push(`error_message = $${values.length}`)
    }
    const updated = await database.query<JsonObject>(
      `update public.experiment_runs set ${columns.join(', ')}
       where id = $1 and user_id = $2 returning *`,
      values,
    )
    if (!updated.rows[0]) return { status: 404, body: { error: 'Run not found' } }
    return { status: 200, body: { run: updated.rows[0] } }
  }

  if (req.method === 'POST' && action === '/metrics') {
    const body = parseBody(req)
    if (!Array.isArray(body.points) || body.points.length === 0 || body.points.length > 500) {
      throw new HttpError('points must contain 1-500 metric events', 400)
    }
    const points = body.points.map((point, index) => {
      if (!isObject(point) || !Number.isInteger(point.step) || Number(point.step) < 0) {
        throw new HttpError(`points[${index}] requires a non-negative integer step`, 400)
      }
      if (point.epoch !== undefined && (!Number.isInteger(point.epoch) || Number(point.epoch) < 0)) {
        throw new HttpError(`points[${index}] epoch must be a non-negative integer`, 400)
      }
      if (!isObject(point.metrics) || Object.keys(point.metrics).length === 0) {
        throw new HttpError(`points[${index}] metrics must be a non-empty object`, 400)
      }
      for (const [name, value] of Object.entries(point.metrics)) {
        if (!name || name.length > 200 || !isFiniteNumber(value)) {
          throw new HttpError(`points[${index}] has an invalid metric`, 400)
        }
      }
      if (point.recorded_at !== undefined && !isValidTimestamp(point.recorded_at)) {
        throw new HttpError(`points[${index}] recorded_at must be a valid timestamp`, 400)
      }
      return {
        step: point.step,
        epoch: point.epoch ?? null,
        metrics: point.metrics,
        client_event_id: typeof point.client_event_id === 'string' && point.client_event_id.length <= 128
          ? point.client_event_id
          : null,
        event_timestamp: point.recorded_at ?? null,
        recorded_at: point.recorded_at ?? new Date().toISOString(),
      }
    })
    const inserted = await database.query(
      `insert into public.run_metric_history
        (run_id, user_id, step, epoch, metrics, client_event_id, event_timestamp, recorded_at)
       select $1, $2, (point->>'step')::bigint, (point->>'epoch')::bigint,
         point->'metrics', nullif(point->>'client_event_id', ''),
         (point->>'event_timestamp')::timestamptz, (point->>'recorded_at')::timestamptz
       from jsonb_array_elements($3::jsonb) as points(point)
       on conflict (run_id, client_event_id) do nothing
       returning id`,
      [runId, key.user_id, JSON.stringify(points)],
    )
    return { status: 200, body: { inserted: inserted.rowCount ?? 0 } }
  }

  if (req.method === 'POST' && action === '/finish') {
    const body = parseBody(req)
    const status = body.status ?? 'completed'
    if (typeof status !== 'string' || !TERMINAL_STATUSES.includes(status)) {
      throw new HttpError('Finish status must be completed, failed, or cancelled', 400)
    }
    if (body.final_metrics !== undefined) {
      if (!isObject(body.final_metrics) || Object.values(body.final_metrics).some(value => !isFiniteNumber(value))) {
        throw new HttpError('final_metrics must be a finite numeric object', 400)
      }
    }
    if (body.epochs !== undefined && (!Number.isInteger(body.epochs) || Number(body.epochs) < 0)) {
      throw new HttpError('epochs must be a non-negative integer', 400)
    }
    if (body.training_time_seconds !== undefined && (!isFiniteNumber(body.training_time_seconds) || body.training_time_seconds < 0)) {
      throw new HttpError('training_time_seconds must be a non-negative finite number', 400)
    }
    if (body.learning_rate !== undefined && (!isFiniteNumber(body.learning_rate) || body.learning_rate < 0)) {
      throw new HttpError('learning_rate must be a non-negative finite number', 400)
    }
    if (body.batch_size !== undefined && (!Number.isInteger(body.batch_size) || Number(body.batch_size) < 1)) {
      throw new HttpError('batch_size must be a positive integer', 400)
    }
    if (body.completed_at !== undefined && !isValidTimestamp(body.completed_at)) {
      throw new HttpError('completed_at must be a valid timestamp', 400)
    }

    const update: Record<string, unknown> = {
      status,
      completed_at: body.completed_at ?? new Date().toISOString(),
      updated_at: new Date().toISOString(),
    }
    if (typeof body.error_message === 'string') update.error_message = body.error_message.slice(0, 4000)
    if (body.final_metrics !== undefined) {
      update.custom_metrics = body.final_metrics
      if (isObject(body.final_metrics)) applyRunMetrics(update, body.final_metrics)
    }
    for (const name of ['epochs', 'training_time_seconds', 'learning_rate', 'batch_size']) {
      if (body[name] !== undefined) update[name] = body[name]
    }

    const columns: string[] = []
    const values: unknown[] = [runId, key.user_id]
    for (const [name, value] of Object.entries(update)) {
      values.push(name === 'custom_metrics' ? JSON.stringify(value) : value)
      columns.push(`${name} = $${values.length}${name === 'custom_metrics' ? '::jsonb' : ''}`)
    }
    const updated = await database.query<JsonObject>(
      `update public.experiment_runs set ${columns.join(', ')}
       where id = $1 and user_id = $2 returning *`,
      values,
    )
    if (!updated.rows[0]) return { status: 404, body: { error: 'Run not found' } }
    return { status: 200, body: { run: updated.rows[0] } }
  }

  return { status: 404, body: { error: 'Not found' } }
}

async function routeRequest(
  database: Pool,
  key: ApiKeyRow,
  req: VercelRequest,
): Promise<ApiResponse> {
  const path = req.query.path
  if (typeof path !== 'string' || path.length > 512 || !path.startsWith('/')) {
    return { status: 404, body: { error: 'Not found' } }
  }
  if (req.method === 'POST' && path === '/runs') {
    return createRun(database, key, parseBody(req))
  }

  const match = path.match(/^\/runs\/([^/]+)(\/metrics|\/finish|\/status)?$/)
  if (!match || !UUID_PATTERN.test(match[1])) return { status: 404, body: { error: 'Not found' } }
  return updateRun(database, key, match[1], match[2] ?? '', req)
}

const CORS_HEADERS = {
  'Access-Control-Allow-Origin': '*',
  'Access-Control-Allow-Headers': 'authorization, x-api-key, content-type',
  'Access-Control-Allow-Methods': 'POST, PATCH, OPTIONS',
}

function sendResponse(res: VercelResponse, response: ApiResponse) {
  for (const [name, value] of Object.entries({ ...CORS_HEADERS, ...response.headers })) {
    res.setHeader(name, value)
  }
  return res.status(response.status).json(response.body)
}

export async function handleExperimentIngest(req: VercelRequest, res: VercelResponse) {
  for (const [name, value] of Object.entries(CORS_HEADERS)) res.setHeader(name, value)
  if (req.method === 'OPTIONS') return res.status(204).end()
  if (!pool) {
    console.error('SDK ingestion requires the server-side DATABASE_URL environment variable')
    return sendResponse(res, { status: 500, body: { error: 'SDK ingestion is not configured' } })
  }

  try {
    const apiKeyHeader = req.headers['x-api-key']
    const apiKey = typeof apiKeyHeader === 'string' ? apiKeyHeader : ''
    if (!API_KEY_PATTERN.test(apiKey)) {
      return sendResponse(res, { status: 401, body: { error: 'Invalid API key' } })
    }

    const keyHash = createHash('sha256').update(apiKey).digest('hex')
    const keyResult = await pool.query<ApiKeyRow>(
      `select id, project_id, user_id from public.sdk_api_keys
       where key_hash = $1 and revoked_at is null limit 1`,
      [keyHash],
    )
    const key = keyResult.rows[0]
    if (!key) return sendResponse(res, { status: 401, body: { error: 'Invalid or revoked API key' } })

    await pool.query('update public.sdk_api_keys set last_used_at = now() where id = $1', [key.id])
    const rateLimit = await pool.query<{ allowed: boolean }>(
      'select public.record_sdk_ingest_request($1, $2) as allowed',
      [key.id, 120],
    )
    if (!rateLimit.rows[0]?.allowed) {
      const retryAfter = Math.max(1, 60 - new Date().getUTCSeconds())
      return sendResponse(res, {
        status: 429,
        body: { error: 'Rate limit exceeded', retry_after_seconds: retryAfter },
        headers: { 'Retry-After': String(retryAfter) },
      })
    }

    return sendResponse(res, await routeRequest(pool, key, req))
  } catch (error) {
    const status = error instanceof HttpError ? error.status : 500
    if (status >= 500) {
      const code = typeof error === 'object' && error !== null && 'code' in error
        ? String(error.code)
        : 'UNKNOWN'
      console.error('SDK ingestion request failed', { code })
    }
    const message = error instanceof HttpError ? error.message : 'Internal server error'
    return sendResponse(res, { status, body: { error: message } })
  }
}
