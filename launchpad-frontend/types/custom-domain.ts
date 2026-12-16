export type CustomDomainStatus = 'PENDING' | 'VALIDATED' | 'DISABLING' | 'DISABLED';

export interface DnsRecord {
  name: string;
  type: string;
  value: string | null;
  /** Launchpad wrote it into the DNS zone in your own cloud account. */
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
  /** cdn: served by the domain's own CDN distribution in your account. alb: legacy. */
  routing_mode: 'cdn' | 'alb';
  /** zone: records are written into a DNS zone in your account. manual: you add them. */
  dns_mode: 'zone' | 'manual';
  ownership_txt: DnsRecord;
  acm_validation: DnsRecord | null;
  /** Where the hostname points. In cdn mode it is known once the domain is verified. */
  routing_record: DnsRecord;
}
