import { BuildLogEvent } from '@/types/application';

export interface SeqEvent extends BuildLogEvent {
  seq: number;
  key: string;
}

export interface LogError {
  status: number | null;
  message: string;
}
