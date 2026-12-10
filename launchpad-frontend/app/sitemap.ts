import type { MetadataRoute } from 'next';
import { DOCS } from '@/lib/docs-nav';
import { absoluteUrl } from '@/lib/site-url';

const PUBLIC_PAGES = ['/', '/security', '/pricing', ...DOCS.map((d) => d.href)];

export default function sitemap(): MetadataRoute.Sitemap {
  return PUBLIC_PAGES.map((path) => ({
    url: absoluteUrl(path),
    changeFrequency: 'weekly',
    priority: path === '/' ? 1 : path.startsWith('/docs') ? 0.7 : 0.8,
  }));
}
