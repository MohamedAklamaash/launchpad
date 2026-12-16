import { ChevronDown, Search } from 'lucide-react';
import { Field, fieldHintId } from '@/components/ui/field';
import { cn } from '@/lib/utils';
import { RegionDropdown } from '../_lib/use-region-dropdown';

type RegionFieldProps = {
  dropdown: RegionDropdown;
  selectedRegion: string;
  selectedRegionLabel: string;
  set: (k: string, v: string | number) => void;
};

export function RegionField({ dropdown, selectedRegion, selectedRegionLabel, set }: RegionFieldProps) {
  const { regionSearch, setRegionSearch, dropdownOpen, setDropdownOpen, dropdownRef, filteredRegions } = dropdown;
  return (
    <Field id="infra-region" label="Region" hint="Can’t be changed later">
      <div className="relative" ref={dropdownRef} onKeyDown={(e) => {
        if (e.key === 'Escape') { setDropdownOpen(false); return; }
        if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
        const items = Array.from(dropdownRef.current?.querySelectorAll<HTMLElement>('[role="option"]') ?? []);
        if (items.length === 0) return;
        e.preventDefault();
        const i = items.indexOf(document.activeElement as HTMLElement);
        const next = e.key === 'ArrowDown' ? Math.min(i + 1, items.length - 1) : i - 1;
        if (next < 0) (dropdownRef.current?.querySelector('input') as HTMLElement | null)?.focus();
        else items[next].focus();
      }}>
        <button
          id="infra-region"
          type="button"
          aria-haspopup="listbox"
          aria-expanded={dropdownOpen}
          aria-describedby={fieldHintId('infra-region')}
          onClick={() => { setDropdownOpen((o) => !o); setRegionSearch(''); }}
          className="flex h-8 w-full items-center justify-between rounded-md border border-input px-2.5 text-sm text-foreground outline-none transition-colors focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/40"
        >
          <span className="font-mono text-sm">{selectedRegionLabel}</span>
          <ChevronDown className={cn('size-3.5 text-muted-foreground transition-transform', dropdownOpen && 'rotate-180')} />
        </button>

        {dropdownOpen && (
          <div className="absolute left-0 right-0 top-full z-50 mt-1.5 overflow-hidden rounded-md bg-popover shadow-popover">
            <div className="flex items-center gap-2 border-b border-border px-3 py-2">
              <Search className="size-3.5 shrink-0 text-muted-foreground" />
              <input
                autoFocus
                aria-label="Search regions"
                value={regionSearch}
                onChange={(e) => setRegionSearch(e.target.value)}
                placeholder="Search regions"
                className="flex-1 bg-transparent text-sm text-foreground outline-none placeholder:text-muted-foreground"
              />
            </div>
            {filteredRegions.length === 0 ? (
              <p className="px-4 py-3 text-xs text-muted-foreground">No regions found</p>
            ) : (
              <ul role="listbox" aria-label="Regions" className="max-h-52 overflow-y-auto p-1">
                {filteredRegions.map((r) => (
                  <li key={r.value} role="presentation">
                    <button
                      type="button"
                      role="option"
                      aria-selected={selectedRegion === r.value}
                      onClick={() => { set('region', r.value); setDropdownOpen(false); }}
                      className={cn(
                        'flex w-full items-center justify-between rounded-sm px-2 py-1.5 text-left transition-colors hover:bg-accent focus-visible:bg-accent focus-visible:outline-none',
                        selectedRegion === r.value ? 'text-brand' : 'text-foreground',
                      )}
                    >
                      <span className="text-sm">{r.label}</span>
                      <span className="font-mono text-xs text-muted-foreground">{r.value}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>
      <p className="text-xs text-muted-foreground">
        Pick the region closest to your users. If your organization restricts regions, pick one it allows: the setup command checks it before changing anything.
      </p>
    </Field>
  );
}
