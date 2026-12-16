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
  policyVersion: 14,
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
      note: 'Every action in these services, on every resource in the account, not only the ones Launchpad created. An EC2 (Docker host) infrastructure needs nothing beyond these: its instance, Elastic IP and security group fall under ec2:*.',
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
      note: 'Used for custom domains and TLS. Certificates for CloudFront are requested in us-east-1, as CloudFront requires.',
    },
    {
      id: 'cloudfront',
      title: 'CloudFront, your app URLs',
      actions: [
        'cloudfront:CreateDistribution',
        'cloudfront:GetDistribution',
        'cloudfront:GetDistributionConfig',
        'cloudfront:UpdateDistribution',
        'cloudfront:DeleteDistribution',
        'cloudfront:TagResource',
        'cloudfront:UntagResource',
        'cloudfront:ListTagsForResource',
        'cloudfront:ListDistributions',
        'cloudfront:ListCachePolicies',
        'cloudfront:GetCachePolicy',
        'cloudfront:ListOriginRequestPolicies',
        'cloudfront:GetOriginRequestPolicy',
      ],
      resource: 'arn:aws:cloudfront::*:distribution/* (CreateDistribution, TagResource, the list and policy reads: *, since AWS scopes them to no resource)',
      note: 'A CloudFront distribution in your account gives every app an HTTPS URL (d<id>.cloudfront.net) with no domain needed, and serves your custom domains. The cache and origin-request policies are AWS-managed ones, read and never created.',
    },
    {
      id: 'route53',
      title: 'Route 53, only records for your custom domains',
      actions: [
        'route53:ListHostedZones',
        'route53:ListHostedZonesByName',
        'route53:GetHostedZone',
        'route53:ListResourceRecordSets',
        'route53:GetChange',
        'route53:ChangeResourceRecordSets',
      ],
      resource: '* (ChangeResourceRecordSets: arn:aws:route53:::hostedzone/*)',
      condition: 'Record changes only of type CNAME, TXT, A or AAAA',
      note: 'When a custom domain falls in one of your hosted zones, Launchpad writes its certificate validation, ownership and routing records there. Without a matching zone it shows you the records to add instead.',
    },
    {
      id: 'codebuild',
      title: 'CodeBuild, for image builds in your account',
      actions: [
        'codebuild:CreateProject',
        'codebuild:UpdateProject',
        'codebuild:DeleteProject',
        'codebuild:BatchGetProjects',
        'codebuild:StartBuild',
        'codebuild:StopBuild',
        'codebuild:BatchGetBuilds',
      ],
      resource: 'arn:aws:codebuild:*:*:project/infra-*',
      note: 'Your images are built by one CodeBuild project per infrastructure, in your account. Its role can only read that infrastructure\'s source bucket, write its build logs and push to its ECR repository.',
    },
    {
      id: 'codebuild-cleanup',
      title: 'CodeBuild cleanup',
      actions: ['codebuild:BatchGetProjects', 'codebuild:DeleteProject'],
      resource: '*',
      note: 'Lets teardown delete a build project left by a version before 8.',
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
    principal: 'Launchpad’s OIDC issuer, through an IAM OIDC identity provider in your account (sts:AssumeRoleWithWebIdentity)',
    condition: 'aud equals sts.amazonaws.com and sub equals infra:<your infrastructure id>; each token lives 5 minutes',
    legacy: {
      principal: 'One Launchpad platform IAM user (arn:aws:iam::<platform-account>:user/<platform-user>)',
      condition: 'sts:ExternalId equals your infrastructure id',
    },
  },
} as const;
