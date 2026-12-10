import { ImageResponse } from 'next/og';

export const alt = 'Launchpad: deploy from GitHub to your own cloud account';
export const size = { width: 1200, height: 630 };
export const contentType = 'image/png';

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
          background: '#0f1013',
          color: '#f4f4f6',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 20 }}>
          <svg width="64" height="64" viewBox="0 0 24 24">
            <rect width="24" height="24" rx="6" fill="#3959da" />
            <path d="M12 5.5 17.5 14h-11L12 5.5Z" fill="#fff" />
            <rect x="6.5" y="16.5" width="11" height="1.75" rx="0.875" fill="#fff" fillOpacity="0.7" />
          </svg>
          <div style={{ fontSize: 40, fontWeight: 600, letterSpacing: -1 }}>Launchpad</div>
        </div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 24 }}>
          <div style={{ fontSize: 76, fontWeight: 700, letterSpacing: -2.5, lineHeight: 1.05, maxWidth: 980 }}>
            Deploy from GitHub to your own cloud account.
          </div>
          <div style={{ fontSize: 32, color: '#a1a4ae', maxWidth: 960 }}>
            AWS, with Google Cloud and Azure in Preview. The infrastructure and the cloud bill stay yours.
          </div>
        </div>
        <div style={{ display: 'flex', gap: 16, fontSize: 26, color: '#a9b4ff' }}>
          <span>Bring your own cloud</span>
          <span style={{ color: '#4b4f5c' }}>·</span>
          <span>Source on GitHub</span>
        </div>
      </div>
    ),
    size,
  );
}
