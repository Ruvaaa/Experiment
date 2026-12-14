import { useQuery } from '@tanstack/react-query'
import { neon } from '../supabase'

export function useDashboardStats() {
  return useQuery({
    queryKey: ['dashboard-stats'],
    queryFn: async () => {
      const sevenDaysAgo = new Date()
      sevenDaysAgo.setDate(sevenDaysAgo.getDate() - 7)

      const [expResult, runResult, weekResult] = await Promise.all([
        neon.from('experiments').select('id', { count: 'exact', head: true }),
        neon.from('experiment_runs').select('accuracy').not('accuracy', 'is', null),
        neon.from('experiments').select('id', { count: 'exact', head: true }).gte('created_at', sevenDaysAgo.toISOString()),
      ])
      const failedResult = [expResult, runResult, weekResult].find(result => result.error)
      if (failedResult?.error) throw failedResult.error

      const accuracies = (runResult.data ?? []).map(r => r.accuracy as number)
      const bestAccuracy = accuracies.length ? Math.max(...accuracies) : null
      const avgAccuracy = accuracies.length ? accuracies.reduce((a, b) => a + b, 0) / accuracies.length : null

      return {
        totalExperiments: expResult.count ?? 0,
        bestAccuracy,
        avgAccuracy,
        thisWeek: weekResult.count ?? 0,
      }
    },
  })
}

export function useRecentExperiments() {
  return useQuery({
    queryKey: ['recent-experiments'],
    queryFn: async () => {
      const { data, error } = await neon
        .from('experiments')
        .select('*, model:models(name), runs:experiment_runs(accuracy)')
        .neq('status', 'archived')
        .order('created_at', { ascending: false })
        .limit(5)
      if (error) throw error
      return data
    },
  })
}
