import { ChoiceCard, ChoiceGroup } from '@/components/ui/choice-card';
import type { ConnectModes } from '@/lib/providers/types';

/**
 * How Launchpad reaches the customer's account or cluster, when the provider offers more than one
 * way (data on the provider adapter, `onboarding.connectModes`). Changes the connect command.
 */
export function ConnectModePicker({
  modes,
  value,
  onChange,
}: {
  modes: ConnectModes;
  value: string;
  onChange: (mode: string) => void;
}) {
  const current = modes.options.find((o) => o.id === value) ?? modes.options[0];
  return (
    <div className="space-y-2">
      <p id="connect-mode-question" className="text-sm font-medium text-foreground">{modes.question}</p>
      <ChoiceGroup labelledBy="connect-mode-question" columns={2}>
        {modes.options.map((option) => (
          <ChoiceCard
            key={option.id}
            selected={option.id === current.id}
            onSelect={() => onChange(option.id)}
            title={option.label}
            description={option.description}
            recommended={option.id === modes.default}
          />
        ))}
      </ChoiceGroup>
      {current.needs && <p className="text-xs text-muted-foreground">{current.needs}</p>}
    </div>
  );
}
