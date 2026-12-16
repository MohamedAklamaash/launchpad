'use client';

import { useEffect, useMemo, useState, useSyncExternalStore } from 'react';

type Heading = { id: string; text: string };

const SEP = '\u0000';
const noSubscribe = () => () => {};
// A string snapshot keeps useSyncExternalStore stable; the array is derived below.
function readHeadings() {
  return Array.from(document.querySelectorAll<HTMLHeadingElement>('article h2[id]'))
    .map((n) => `${n.id}${SEP}${n.textContent?.trim() ?? n.id}`)
    .join('\n');
}

/** Right-hand rail listing the article's h2 headings; read from the DOM so pages need no manifest. */
export function OnThisPage() {
  const snapshot = useSyncExternalStore(noSubscribe, readHeadings, () => '');
  const headings = useMemo<Heading[]>(
    () => (snapshot ? snapshot.split('\n').map((line) => { const [id, text] = line.split(SEP); return { id, text }; }) : []),
    [snapshot],
  );
  const [current, setCurrent] = useState<string | null>(null);

  useEffect(() => {
    const nodes = Array.from(document.querySelectorAll<HTMLHeadingElement>('article h2[id]'));
    if (nodes.length === 0) return;
    const observer = new IntersectionObserver(
      (entries) => {
        const hit = entries.filter((e) => e.isIntersecting).sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top)[0];
        if (hit) setCurrent(hit.target.id);
      },
      { rootMargin: '-72px 0px -70% 0px', threshold: [0, 1] },
    );
    nodes.forEach((n) => observer.observe(n));
    return () => observer.disconnect();
  }, []);

  if (headings.length < 2) return null;
  return (
    <nav aria-label="On this page" className="text-xs">
      <p className="eyebrow mb-2">On this page</p>
      <ul className="space-y-1 border-l border-border">
        {headings.map((h) => (
          <li key={h.id}>
            <a
              href={`#${h.id}`}
              aria-current={current === h.id ? 'location' : undefined}
              className={
                current === h.id
                  ? '-ml-px block border-l-2 border-brand py-0.5 pl-3 text-foreground'
                  : '-ml-px block border-l-2 border-transparent py-0.5 pl-3 text-muted-foreground transition-colors hover:text-foreground'
              }
            >
              {h.text}
            </a>
          </li>
        ))}
      </ul>
    </nav>
  );
}
