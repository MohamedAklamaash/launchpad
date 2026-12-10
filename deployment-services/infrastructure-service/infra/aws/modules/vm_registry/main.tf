resource "aws_ecr_repository" "apps" {
  name                 = var.name
  image_tag_mutability = "MUTABLE"
  force_delete         = true
  tags                 = var.labels

  image_scanning_configuration {
    scan_on_push = true
  }

  encryption_configuration {
    encryption_type = "AES256"
  }
}
