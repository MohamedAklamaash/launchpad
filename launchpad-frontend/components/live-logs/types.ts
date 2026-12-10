import { RuntimeLogEvent } from '@/types/application';

export interface SeqEvent extends RuntimeLogEvent {
  seq: number;
  key: string;
}

export interface LogError {
  status: number | null;
  message: string;
  retryAfterSeconds?: number;
  policyRefresh?: boolean;
}
