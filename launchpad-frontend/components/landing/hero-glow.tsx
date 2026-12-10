'use client';

import { useEffect, useRef } from 'react';

export function HeroGlow() {
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const glow = ref.current;
    const host = glow?.parentElement;
    if (!glow || !host) return;
    if (window.matchMedia('(prefers-reduced-motion: reduce), (pointer: coarse)').matches) return;

    let frame = 0;
    const move = (e: PointerEvent) => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        const box = host.getBoundingClientRect();
        glow.style.setProperty('--gx', `${e.clientX - box.left}px`);
        glow.style.setProperty('--gy', `${e.clientY - box.top}px`);
        glow.dataset.active = '';
      });
    };
    const leave = () => {
      cancelAnimationFrame(frame);
      delete glow.dataset.active;
    };
    host.addEventListener('pointermove', move);
    host.addEventListener('pointerleave', leave);
    return () => {
      cancelAnimationFrame(frame);
      host.removeEventListener('pointermove', move);
      host.removeEventListener('pointerleave', leave);
    };
  }, []);

  return <div ref={ref} aria-hidden="true" className="hero-glow -z-10" />;
}
