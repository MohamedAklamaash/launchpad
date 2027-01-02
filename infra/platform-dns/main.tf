terraform {
  required_version = ">= 1.5"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      ManagedBy = "terraform"
      Component = "platform-dns"
    }
  }
}

resource "aws_route53_zone" "platform" {
  name    = var.platform_base_domain
  comment = "Launchpad platform zone: per-infrastructure app hostnames and ACM validation records"
}

resource "aws_iam_user" "dns_writer" {
  name = "launchpad-platform-dns-writer"
}

data "aws_iam_policy_document" "dns_writer" {
  statement {
    sid    = "ReadZone"
    effect = "Allow"
    actions = [
      "route53:GetHostedZone",
      "route53:ListResourceRecordSets",
    ]
    resources = [aws_route53_zone.platform.arn]
  }

  statement {
    sid       = "PollChangeStatus"
    effect    = "Allow"
    actions   = ["route53:GetChange"]
    resources = ["*"]
  }

  statement {
    sid       = "WriteTenantRecordsOnly"
    effect    = "Allow"
    actions   = ["route53:ChangeResourceRecordSets"]
    resources = [aws_route53_zone.platform.arn]

    condition {
      test     = "ForAllValues:StringLike"
      variable = "route53:ChangeResourceRecordSetsNormalizedRecordNames"
      values   = ["*.*.${var.platform_base_domain}"]
    }

    condition {
      test     = "Null"
      variable = "route53:ChangeResourceRecordSetsNormalizedRecordNames"
      values   = ["false"]
    }

    condition {
      test     = "ForAllValues:StringEquals"
      variable = "route53:ChangeResourceRecordSetsRecordTypes"
      values   = ["CNAME"]
    }

    condition {
      test     = "Null"
      variable = "route53:ChangeResourceRecordSetsRecordTypes"
      values   = ["false"]
    }
  }
}

resource "aws_route53_record" "caa" {
  zone_id = aws_route53_zone.platform.zone_id
  name    = var.platform_base_domain
  type    = "CAA"
  ttl     = 3600
  records = [
    "0 issue \"amazon.com\"",
    "0 issuewild \"amazon.com\"",
  ]
}

resource "aws_iam_user_policy" "dns_writer" {
  name   = "launchpad-platform-dns-writer"
  user   = aws_iam_user.dns_writer.name
  policy = data.aws_iam_policy_document.dns_writer.json
}
