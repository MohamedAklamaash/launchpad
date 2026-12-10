import type { ScriptEnvSource } from './types';

export function cloudShellScriptEnv(
  provider: string,
  idVar: string,
  infra: ScriptEnvSource,
  credential: { name: 'LAUNCHPAD_ONBOARDING_TOKEN' | 'LAUNCHPAD_API_KEY'; value: string },
  callbackUrl: string,
): string[] {
  const lines = [
    `export LAUNCHPAD_INFRA_ID=${infra.id}`,
    `export LAUNCHPAD_CALLBACK_URL=${callbackUrl}`,
    `export ${credential.name}=${credential.value}`,
    `export LAUNCHPAD_PROVIDER=${provider}`,
    `export ${idVar}=${infra.code}`,
    `export LAUNCHPAD_COMPUTE_TYPE=${infra.compute_type}`,
    `export LAUNCHPAD_REGION=${infra.region ?? ''}`,
  ];
  if (credential.name === 'LAUNCHPAD_ONBOARDING_TOKEN' && infra.is_mock) lines.push('export LAUNCHPAD_MOCK=1');
  return lines;
}
