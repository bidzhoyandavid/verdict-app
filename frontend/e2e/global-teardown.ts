import { stopWorker } from './helpers.ts'

export default async function globalTeardown(): Promise<void> {
  await stopWorker()
}
