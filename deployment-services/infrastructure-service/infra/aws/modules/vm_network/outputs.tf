output "network_id" {
  value = aws_vpc.this.id
}

output "subnet_id" {
  value = aws_subnet.public.id
}

output "data_subnet_ids" {
  description = "Subnets with no route to the internet, in two zones, for managed databases."
  value       = aws_subnet.data[*].id
}

output "app_security_group_id" {
  description = "Group attached to app instances that use a managed database; the only source a database port is open to."
  value       = one(aws_security_group.app_clients[*].id)
}
