import type { VercelRequest, VercelResponse } from '@vercel/node'
import { handleExperimentIngest } from '../server/experimentIngest.js'

export const config = {
  api: {
    bodyParser: {
      sizeLimit: '256kb',
    },
  },
}

export default function handler(req: VercelRequest, res: VercelResponse) {
  return handleExperimentIngest(req, res)
}
