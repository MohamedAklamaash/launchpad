import { ChoiceCard, ChoiceGroup } from '@/components/ui/choice-card';
import { CONNECT_MODE_COPY } from '@/lib/connect-mode-copy';
import type { ConnectModes } from '@/lib/providers/types';

/**
 * How Launchpad reaches the customer's account or cluster, when the provider offers more than one
 * way (ids on the provider adapter, wording in lib/connect-mode-copy.ts). Changes the connect command.
 */
export function ConnectModePicker({
  providerId,
  modes,
  value,
  onChange,
}: {
  providerId: string;
  modes: ConnectModes;
  value: string;
  onChange: (mode: string) => void;
}) {
  const copy = CONNECT_MODE_COPY[providerId];
  const current = modes.options.includes(value) ? value : modes.default;
  const needs = copy?.options[current]?.needs;
  return (
    <div className="space-y-2">
      <p id="connect-mode-question" className="text-sm font-medium text-foreground">
        {copy?.question ?? 'How should Launchpad connect?'}
      </p>
      <ChoiceGroup labelledBy="connect-mode-question" columns={2}>
        {modes.options.map((id) => (
          <ChoiceCard
            key={id}
            selected={id === current}
            onSelect={() => onChange(id)}
            title={copy?.options[id]?.label ?? id}
            description={copy?.options[id]?.description}
            recommended={id === modes.default}
          />
        ))}
      </ChoiceGroup>
      {needs && <p className="text-xs text-muted-foreground">{needs}</p>}
    </div>
  );
}
