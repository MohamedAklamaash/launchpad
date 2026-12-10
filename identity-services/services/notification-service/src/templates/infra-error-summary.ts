const ERROR_SUMMARIES: { test: RegExp; message: string }[] = [
    {
        test: /access\s?entr(y|ies)|\beks\b[\s\S]*(access\s?denied|not\s?authorized|unauthorized|forbidden)|(access\s?denied|not\s?authorized|unauthorized|forbidden)[\s\S]*\beks\b/i,
        message:
            'Launchpad could not access the Kubernetes cluster in your cloud account. Re-run the onboarding script to refresh the deployment role, then retry.',
    },
    {
        test: /kubernetes\s?api|k8s\s?api|unable\s?to\s?connect\s?to\s?the\s?server|\.eks\.amazonaws\.com|api\s?server[\s\S]*(unreachable|refused|timed?\s?out)/i,
        message:
            "Launchpad could not reach your Kubernetes cluster's API. This is usually temporary — retry from the dashboard.",
    },
    {
        test: /\beks\b[\s\S]*cluster[\s\S]*(timed?\s?out|timeout|did\s?not\s?become)|\beks\b[\s\S]*cluster\s?creat(e|ion)?[\s\S]*(timed?\s?out|timeout)/i,
        message:
            'The Kubernetes cluster did not finish creating in time. Cluster creation can take up to 20 minutes — retry from the dashboard.',
    },
    {
        test: /\baddons?\b|add-on|vpc-cni|aws-node|coredns|kube-proxy/i,
        message:
            'A Kubernetes cluster component failed to install. Retry from the dashboard and Launchpad will reconcile the cluster add-ons.',
    },
    {
        test: /nodepool|node\s?pool|nodeclass|karpenter|failedscheduling|unschedulable|\bnodes?\b[\s\S]*(capacity|insufficient)|insufficient[\s\S]*\bnodes?\b/i,
        message:
            'Your cloud provider could not provide compute capacity for the cluster nodes. Retry, optionally in a different region.',
    },
    {
        test: /dbinstancealreadyexists|dbclusteralreadyexistsfault|replicationgroupalreadyexists/i,
        message:
            'A database with this name already exists in your account from a previous run. Delete it manually in your cloud console, or retry with a different name.',
    },
    {
        test: /storagetypenotsupported|storagequotaexceeded|provisionedthroughputexceeded/i,
        message:
            'The requested storage size isn’t supported for this database configuration. Adjust the storage size and retry.',
    },
    {
        test: /dbsubnetgroupnotfoundfault|cachesubnetgroupnotfoundfault|dbclusterparametergroupnotfound|invalidvpcnetworkstatefault/i,
        message:
            'Launchpad could not find the private subnets for this database. This is usually transient — retry from the dashboard.',
    },
    {
        test: /insufficientcacheclustercapacity|insufficientdbinstancecapacity|insufficientstorageclustercapacity/i,
        message:
            'Your cloud provider did not have capacity for this database’s instance size in your account’s region. Retry with a smaller instance class, or a different region.',
    },
    {
        test: /secretsmanager.*(resourceexistsexception|invalidrequestexception)|scheduled\s?for\s?deletion/i,
        message:
            'A credential secret from a previous run is still pending deletion in Secrets Manager. This resolves itself within a day — retry then.',
    },
    {
        test: /access\s?denied|not\s?authorized|unauthorized|assume\s?role|forbidden|\biam\b|permission/i,
        message:
            'Launchpad could not access your cloud account. Re-run the onboarding script to refresh the deployment role, then retry.',
    },
    {
        test: /expired|invalidclienttokenid|signature|credential|\btoken\b/i,
        message:
            "Launchpad's credentials for your cloud account have expired. Re-run the onboarding script to refresh them, then retry.",
    },
    {
        test: /\blimit\b|quota|throttl|toomanyrequests/i,
        message:
            'A cloud service quota was reached in your account. Request a limit increase for the affected service, then retry.',
    },
    {
        test: /timed?\s?out|timeout|deadline/i,
        message:
            'The operation timed out before your cloud provider finished. This is usually temporary — retry from the dashboard.',
    },
    {
        test: /already\s?exists|duplicate|conflict|in\s?use/i,
        message:
            'A resource from a previous run is still present in your account. Retry and Launchpad will reconcile it.',
    },
    {
        test: /cidr|\bvpc\b|subnet|network|route\s?table/i,
        message:
            'A networking conflict stopped the run, often an overlapping VPC or CIDR range. Adjust the configuration and retry.',
    },
    {
        test: /insufficient|capacity|unavailable/i,
        message:
            'Your cloud provider did not have capacity for the requested resources. Retry, optionally in a different region.',
    },
];

export const summarizeInfraError = (raw?: string): string | undefined => {
    if (!raw || !raw.trim()) return undefined;
    const match = ERROR_SUMMARIES.find(({ test }) => test.test(raw));
    return match
        ? match.message
        : 'The run did not complete. Open the dashboard for the full log, then retry.';
};
