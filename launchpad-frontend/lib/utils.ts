import { clsx, type ClassValue } from "clsx"
import { twMerge } from "tailwind-merge"

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

export function inSentence(label: string): string {
  const [first] = label.split(' ');
  return first === first.toUpperCase() ? label : label.charAt(0).toLowerCase() + label.slice(1);
}
