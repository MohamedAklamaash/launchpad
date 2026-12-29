interface LogoMarkProps {
  size?: number;
  className?: string;
}

export function LogoMark({ size = 24, className = '' }: LogoMarkProps) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      aria-hidden="true"
      className={className}
    >
      <rect width="24" height="24" rx="6" fill="var(--foreground)" />
      <path
        d="M12 4.6 18 15.2 12 12.4 6 15.2Z"
        fill="var(--background)"
        stroke="var(--background)"
        strokeWidth="1.2"
        strokeLinejoin="round"
      />
      <rect x="6.5" y="18" width="11" height="1.8" rx="0.9" fill="var(--brand)" />
    </svg>
  );
}
