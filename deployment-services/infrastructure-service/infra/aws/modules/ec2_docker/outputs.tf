output "cluster_id" {
  description = "EC2 instance id."
  value       = aws_instance.host.id
}

output "endpoint" {
  description = "Public DNS name of the host's Elastic IP."
  value       = aws_eip.host.public_dns
}
