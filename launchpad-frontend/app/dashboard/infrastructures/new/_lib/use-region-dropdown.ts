import { useState, useEffect, useRef } from 'react';
import { AwsRegion } from '@/lib/api/infrastructures';

export function useRegionDropdown(regions: AwsRegion[]) {
  const [regionSearch, setRegionSearch] = useState('');
  const [dropdownOpen, setDropdownOpen] = useState(false);
  const dropdownRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const handler = (e: MouseEvent) => {
      if (dropdownRef.current && !dropdownRef.current.contains(e.target as Node)) {
        setDropdownOpen(false);
      }
    };
    document.addEventListener('mousedown', handler);
    return () => document.removeEventListener('mousedown', handler);
  }, []);

  const filteredRegions = regions.filter(
    (r) =>
      r.label.toLowerCase().includes(regionSearch.toLowerCase()) ||
      r.value.toLowerCase().includes(regionSearch.toLowerCase())
  );

  return { regionSearch, setRegionSearch, dropdownOpen, setDropdownOpen, dropdownRef, filteredRegions };
}

export type RegionDropdown = ReturnType<typeof useRegionDropdown>;
