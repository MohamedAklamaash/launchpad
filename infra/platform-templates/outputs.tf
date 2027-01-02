output "bucket_name" {
  value = aws_s3_bucket.templates.id
}

output "bucket_arn" {
  value = aws_s3_bucket.templates.arn
}

output "templates_prefix" {
  value = var.templates_prefix
}

output "template_base_url" {
  value = "https://${aws_s3_bucket.templates.bucket_regional_domain_name}/${var.templates_prefix}"
}
