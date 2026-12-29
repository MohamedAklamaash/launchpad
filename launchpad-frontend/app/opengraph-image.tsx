import { ImageResponse } from 'next/og';
import { PROVIDER_ADAPTERS } from '@/lib/providers';

export const alt = 'Launchpad: deploy from GitHub to your own cloud account';
export const size = { width: 1200, height: 630 };
export const contentType = 'image/png';

const INK = '#0e0d0b';
const PAPER = '#f0eeeb';
const MUTED = '#a5a19b';
const HAIRLINE = '#2f2d2b';
const COBALT = '#70adfb';

export default function OpengraphImage() {
  return new ImageResponse(
    (
      <div
        style={{
          width: '100%',
          height: '100%',
          display: 'flex',
          flexDirection: 'column',
          justifyContent: 'space-between',
          padding: '72px 80px',
          background: INK,
          color: PAPER,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 20 }}>
          <svg width="56" height="56" viewBox="0 0 24 24">
            <rect width="24" height="24" rx="6" fill={PAPER} />
            <path d="M12 4.6 18 15.2 12 12.4 6 15.2Z" fill={INK} stroke={INK} strokeWidth="1.2" strokeLinejoin="round" />
            <rect x="6.5" y="18" width="11" height="1.8" rx="0.9" fill={COBALT} />
          </svg>
          <div style={{ fontSize: 38, fontWeight: 600, letterSpacing: -1 }}>Launchpad</div>
        </div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 24 }}>
          <div style={{ fontSize: 80, fontWeight: 700, letterSpacing: -3, lineHeight: 1.04, maxWidth: 980 }}>
            Deploy to your own cloud account.
          </div>
          <div style={{ fontSize: 30, color: MUTED, maxWidth: 900 }}>
            Push to GitHub. Your apps, databases and cloud bill stay in an account you own.
          </div>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 32, paddingTop: 28, borderTop: `1px solid ${HAIRLINE}`, fontSize: 26 }}>
          {PROVIDER_ADAPTERS.map((a) => (
            <div key={a.id} style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
              <span style={{ color: PAPER }}>{a.label}</span>
              {a.status === 'beta' && <span style={{ color: MUTED, fontSize: 22 }}>Beta</span>}
            </div>
          ))}
        </div>
      </div>
    ),
    size,
  );
}
