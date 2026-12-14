import { createClient } from '@supabase/supabase-js'
import { fetchWithToken, NeonPostgrestClient } from '@neon/postgrest-js'

const supabaseUrl = import.meta.env.VITE_SUPABASE_URL
const supabaseAnonKey = import.meta.env.VITE_SUPABASE_ANON_KEY
const neonDataApiUrl = import.meta.env.VITE_NEON_DATA_API_URL

const missingConfiguration =
  !supabaseUrl ||
  !supabaseAnonKey ||
  supabaseUrl.includes('placeholder') ||
  supabaseAnonKey === '******'

if (missingConfiguration && import.meta.env.DEV) {
  console.error('Supabase is not configured. Set VITE_SUPABASE_URL and VITE_SUPABASE_ANON_KEY in .env, then restart Vite.')
}

if (!neonDataApiUrl) {
  throw new Error('Neon is not configured. Set VITE_NEON_DATA_API_URL, then restart the app.')
}

export const supabase = createClient(
  missingConfiguration ? 'https://placeholder.supabase.co' : supabaseUrl,
  missingConfiguration ? 'placeholder' : supabaseAnonKey,
)

export const neon = new NeonPostgrestClient({
  dataApiUrl: neonDataApiUrl,
  options: {
    global: {
      fetch: fetchWithToken(async () => {
        const { data: { session }, error } = await supabase.auth.getSession()
        if (error) throw error
        return session?.access_token ?? null
      }),
    },
  },
})
