resource "aws_ecs_cluster" "builder" {
  name = "launchpad-platform-builder"

  setting {
    name  = "containerInsights"
    value = "disabled"
  }

  tags = {
    Name = "launchpad-platform-builder-cluster"
  }
}

resource "aws_ecs_cluster_capacity_providers" "builder" {
  cluster_name       = aws_ecs_cluster.builder.name
  capacity_providers = ["FARGATE"]
}

resource "aws_ecs_task_definition" "kaniko" {
  family                   = "launchpad-platform-builder-kaniko"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = var.task_cpu
  memory                   = var.task_memory
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.build_task.arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }

  volume {
    name = "docker-config"
  }

  container_definitions = jsonencode([
    {
      name  = "init"
      image = "public.ecr.aws/aws-cli/aws-cli@${var.aws_cli_image_digest}"

      command = ["--version"]

      essential = false

      mountPoints = [
        {
          sourceVolume  = "docker-config"
          containerPath = "/kaniko/.docker"
          readOnly      = false
        }
      ]

      logConfiguration = {
        logDriver = "awslogs"
        options = {
          "awslogs-group"         = aws_cloudwatch_log_group.builder.name
          "awslogs-region"        = data.aws_region.current.name
          "awslogs-stream-prefix" = "build"
        }
      }
    },
    {
      name  = "kaniko"
      image = "${aws_ecr_repository.kaniko_mirror.repository_url}@${var.kaniko_image_digest}"

      command = ["--help"]

      essential = true

      dependsOn = [
        {
          containerName = "init"
          condition     = "SUCCESS"
        }
      ]

      mountPoints = [
        {
          sourceVolume  = "docker-config"
          containerPath = "/kaniko/.docker"
          readOnly      = true
        }
      ]

      logConfiguration = {
        logDriver = "awslogs"
        options = {
          "awslogs-group"         = aws_cloudwatch_log_group.builder.name
          "awslogs-region"        = data.aws_region.current.name
          "awslogs-stream-prefix" = "build"
        }
      }
    }
  ])

  tags = {
    Name = "launchpad-platform-builder-kaniko-taskdef"
  }
}
