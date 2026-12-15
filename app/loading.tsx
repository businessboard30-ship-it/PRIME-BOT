import { RingsLoader } from '@/components/RingsLoader'

export default function Loading() {
  return (
    <main className="min-h-screen grid place-items-center" style={{ background: 'var(--pb-bg, #0b0c0f)' }}>
      <RingsLoader size={120} label="Loading…" />
    </main>
  )
}
