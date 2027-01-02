resource "aws_ecr_repository" "kaniko_mirror" {
  name                 = "launchpad-platform-builder-kaniko-mirror"
  image_tag_mutability = "IMMUTABLE"
  force_delete         = false

  image_scanning_configuration {
    scan_on_push = true
  }

  encryption_configuration {
    encryption_type = "AES256"
  }

  tags = {
    Name = "launchpad-platform-builder-kaniko-mirror"
  }
}
