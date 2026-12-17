/** Wording for the connect-mode picker, keyed by provider id. Imported only by the picker (a page-level
 * component), so it stays out of the chunk every route shares. Mode ids come from the adapter. */
export interface ConnectModeCopy {
  question: string;
  options: Record<string, { label: string; description: string; needs?: string }>;
}

export const CONNECT_MODE_COPY: Record<string, ConnectModeCopy> = {
  byo: {
    question: 'Is your cluster reachable from the internet?',
    options: {
      direct: {
        label: 'Yes, Launchpad can reach my API server',
        description: 'A public endpoint, or one Launchpad reaches over your VPN or tunnel. Launchpad dials it over HTTPS and keeps the ServiceAccount token encrypted.',
        needs: 'The API server needs a certificate valid for that address; private, loopback and link-local addresses are refused.',
      },
      agent: {
        label: 'No, it is private or on-prem',
        description: 'Nothing dials in. The script installs a small agent in your Launchpad namespace that connects out to Launchpad and runs signed commands. No token leaves the cluster.',
        needs: 'Outbound HTTPS from the cluster to Launchpad. The agent runs as the same ServiceAccount and opens no port.',
      },
    },
  },
};
