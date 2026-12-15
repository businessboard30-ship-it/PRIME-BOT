export function RingsLoader({ size = 96, label = 'Loading…' }: { size?: number; label?: string }) {
  const spin = (s: string, extra = '') => ({ transformOrigin: '60px 60px', animation: `pbspin ${s} linear infinite ${extra}` })
  return (
    <div className="flex flex-col items-center gap-4 py-16" role="status" style={{ color: 'var(--pb-accent, #3b82f6)' }}>
      <svg viewBox="0 0 120 120" width={size} height={size} aria-hidden="true">
        <polygon points="115,60 87.5,107.6 32.5,107.6 5,60 32.5,12.4 87.5,12.4" fill="none" stroke="currentColor" strokeWidth="2" opacity=".55" />
        <circle cx="60" cy="60" r="46" fill="none" stroke="currentColor" strokeWidth="3" strokeDasharray="70 18 30 14 110 20" style={spin('3.2s')} />
        <circle cx="60" cy="60" r="35" fill="none" stroke="currentColor" strokeWidth="2" strokeDasharray="20 6 6 6 90 8" style={spin('2.2s', 'reverse')} />
        <circle cx="60" cy="60" r="24" fill="none" stroke="currentColor" strokeWidth="4" strokeDasharray="60 30 40 21" style={spin('4.6s')} />
        <circle cx="60" cy="60" r="6" fill="currentColor" />
      </svg>
      {label && <p className="text-sm" style={{ color: 'var(--pb-text-muted, #8b909a)' }}>{label}</p>}
      <style>{`@keyframes pbspin{to{transform:rotate(360deg)}}@media (prefers-reduced-motion:reduce){svg *{animation:none!important}}`}</style>
    </div>
  )
}
