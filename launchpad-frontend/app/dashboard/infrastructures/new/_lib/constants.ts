import { ComputeType } from '@/types/infrastructure';

export const API_GATEWAY_URL = process.env.NEXT_PUBLIC_API_GATEWAY_URL || 'http://localhost:8000';

export const STEPS = [
  { title: 'Account', blurb: 'Name this environment and enter the 12-digit ID of the AWS account it will live in.' },
  { title: 'Region', blurb: 'Pick the region Launchpad deploys into.' },
  { title: 'Compute', blurb: 'Choose ECS Fargate or Kubernetes, then set CPU and memory ceilings. The compute target can’t be changed later.' },
] as const;

export const COMPUTE_OPTIONS: { value: ComputeType; label: string; blurb: string }[] = [
  { value: 'ecs_fargate', label: 'ECS Fargate', blurb: 'Serverless containers on ECS' },
  { value: 'eks', label: 'Kubernetes', blurb: 'EKS Auto Mode cluster' },
];
