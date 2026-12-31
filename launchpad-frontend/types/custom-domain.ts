export type CustomDomainStatus = 'PENDING' | 'VALIDATED' | 'DISABLING' | 'DISABLED';

export interface DnsRecord {
  name: string;
  type: string;
  value: string | null;
  written?: boolean;
}

export interface CustomDomain {
  id: string;
  application_id: string | null;
  hostname: string;
  status: CustomDomainStatus;
  expires_at: string;
  last_verified_at: string | null;
  created_at: string;
  routing_mode: 'cdn' | 'alb';
  dns_mode: 'zone' | 'manual';
  ownership_txt: DnsRecord;
  acm_validation: DnsRecord | null;
  routing_record: DnsRecord;
}
