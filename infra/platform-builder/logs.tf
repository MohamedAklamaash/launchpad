resource "aws_cloudwatch_log_group" "builder" {
  name              = "/launchpad/platform-builder"
  retention_in_days = var.build_log_retention_days

  tags = {
    Name = "launchpad-platform-builder-logs"
  }
}
