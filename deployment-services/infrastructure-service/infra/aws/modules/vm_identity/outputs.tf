output "workload_identity" {
  description = "Instance profile the Docker host runs as (SSM agent, pull from this infrastructure repository, write its own log groups)."
  value       = aws_iam_instance_profile.host.name
}
