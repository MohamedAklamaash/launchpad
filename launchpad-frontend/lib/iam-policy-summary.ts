// Human-readable summary of LaunchpadDeploymentPolicy, shown on / and /security.
// Source: deployment-services/infrastructure-service/api/cloud_providers/aws/iam_policy/policy.json
// api/tests/test_landing_policy_summary.py fails when policyVersion drifts from that file.

export type PolicyGroup = {
  id: string;
  title: string;
  actions: string[];
  resource: string;
  condition?: string;
  note: string;
  eksOnly?: boolean;
};

export const IAM_POLICY_SUMMARY = {
  policyVersion: 9,
  policyName: 'LaunchpadDeploymentPolicy',
  roleName: 'LaunchpadDeploymentRole',
  groups: [
    {
      id: 'services',
      title: 'Full access to the services Launchpad builds with',
      actions: [
        'ec2:*',
        'ecs:*',
        'elasticloadbalancing:*',
        'ecr:*',
        'logs:*',
        's3:*',
        'dynamodb:*',
        'rds:*',
        'elasticache:*',
        'secretsmanager:*',
      ],
      resource: '*',
      note: 'Every action in these services, on every resource in the account, not only the ones Launchpad created.',
    },
    {
      id: 'iam-kms',
      title: 'IAM and KMS',
      actions: ['iam:*', 'kms:*'],
      resource: '*',
      note: 'Needed to create task execution roles and encryption keys. iam:* lets the role create or change any IAM entity, so the role is effectively an administrator of the account.',
    },
    {
      id: 'reads',
      title: 'Cost, metrics and tag lookups',
      actions: [
        'ce:GetCostAndUsage',
        'ce:ListCostAllocationTags',
        'ce:UpdateCostAllocationTagsStatus',
        'cloudwatch:GetMetricData',
        'tag:GetResources',
      ],
      resource: '*',
      note: 'AWS offers no resource scoping for these, so the cost and metric reads cover the whole account. UpdateCostAllocationTagsStatus activates the launchpad:* cost tags.',
    },
    {
      id: 'acm',
      title: 'Certificates, limited by tag',
      actions: [
        'acm:RequestCertificate',
        'acm:AddTagsToCertificate',
        'acm:DeleteCertificate',
        'acm:DescribeCertificate',
        'acm:ListCertificates',
        'acm:ListTagsForCertificate',
      ],
      resource: '*',
      condition: 'Request, tag and delete only with the tag ManagedBy=launchpad',
      note: 'Used for custom domains and TLS.',
    },
    {
      id: 'codebuild',
      title: 'CodeBuild cleanup',
      actions: ['codebuild:BatchGetProjects', 'codebuild:DeleteProject'],
      resource: '*',
      note: 'Builds no longer run in your account. These two remain so teardown can delete a build project left by an older version.',
    },
    {
      id: 'cloudformation',
      title: 'CloudFormation, a fixed list',
      actions: [
        'cloudformation:DescribeStacks',
        'cloudformation:DescribeStackEvents',
        'cloudformation:DescribeStackResources',
        'cloudformation:GetTemplate',
        'cloudformation:GetTemplateSummary',
        'cloudformation:CreateChangeSet',
        'cloudformation:DescribeChangeSet',
        'cloudformation:ListChangeSets',
        'cloudformation:DeleteChangeSet',
        'cloudformation:UpdateStack',
      ],
      resource: 'arn:aws:cloudformation:*:*:stack/*/*',
      note: 'CreateStack, DeleteStack and ExecuteChangeSet are not granted.',
    },
    {
      id: 'eks',
      title: 'EKS, only when the infrastructure uses EKS',
      actions: ['eks:CreateCluster', 'eks:List*', 'eks:Describe*', 'eks:* on infra-* clusters'],
      resource: 'arn:aws:eks:*:<your-account>:cluster/infra-* (and its access entries, add-ons, node groups, pod identity associations)',
      condition: 'A Deny blocks access-entry and access-policy changes outside infra-* clusters',
      note: 'Added only when LAUNCHPAD_COMPUTE_TYPE=eks. The Deny is a backstop, not a boundary: iam:* above can work around it.',
      eksOnly: true,
    },
  ] satisfies PolicyGroup[],
  trust: {
    principal: 'One Launchpad platform IAM user (arn:aws:iam::<platform-account>:user/<platform-user>)',
    condition: 'sts:ExternalId equals your infrastructure id',
  },
} as const;
