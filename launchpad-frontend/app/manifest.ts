import type { MetadataRoute } from 'next';

export default function manifest(): MetadataRoute.Manifest {
  const base = process.env.NEXT_PUBLIC_BASE_PATH || '';
  return {
    name: 'Launchpad',
    short_name: 'Launchpad',
    description: 'Deploy apps from GitHub to your own cloud account.',
    start_url: `${base}/dashboard`,
    display: 'standalone',
    background_color: '#0f1013',
    theme_color: '#3959da',
    icons: [
      { src: `${base}/icons/icon-192.png`, sizes: '192x192', type: 'image/png' },
      { src: `${base}/icons/icon-512.png`, sizes: '512x512', type: 'image/png' },
      { src: `${base}/icons/maskable-512.png`, sizes: '512x512', type: 'image/png', purpose: 'maskable' },
    ],
  };
}
