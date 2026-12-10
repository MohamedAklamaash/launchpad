output "workload_identity" {
  description = "Instance profile the Docker host runs as (SSM Session Manager + ECR pull, nothing else)."
  value       = aws_iam_instance_profile.host.name
}
