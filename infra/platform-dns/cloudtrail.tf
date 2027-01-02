provider "aws" {
  alias  = "us_east_1"
  region = "us-east-1"

  default_tags {
    tags = {
      ManagedBy = "terraform"
      Component = "platform-dns"
    }
  }
}

data "aws_caller_identity" "current" {}

resource "aws_s3_bucket" "cloudtrail" {
  bucket        = "launchpad-platform-dns-cloudtrail-${data.aws_caller_identity.current.account_id}"
  force_destroy = false
}

resource "aws_s3_bucket_public_access_block" "cloudtrail" {
  bucket                  = aws_s3_bucket.cloudtrail.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

data "aws_iam_policy_document" "cloudtrail_bucket" {
  statement {
    sid    = "AWSCloudTrailAclCheck"
    effect = "Allow"
    principals {
      type        = "Service"
      identifiers = ["cloudtrail.amazonaws.com"]
    }
    actions   = ["s3:GetBucketAcl"]
    resources = [aws_s3_bucket.cloudtrail.arn]
  }

  statement {
    sid    = "AWSCloudTrailWrite"
    effect = "Allow"
    principals {
      type        = "Service"
      identifiers = ["cloudtrail.amazonaws.com"]
    }
    actions   = ["s3:PutObject"]
    resources = ["${aws_s3_bucket.cloudtrail.arn}/*"]
    condition {
      test     = "StringEquals"
      variable = "s3:x-amz-acl"
      values   = ["bucket-owner-full-control"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceArn"
      values   = ["arn:aws:cloudtrail:us-east-1:${data.aws_caller_identity.current.account_id}:trail/launchpad-platform-dns-trail"]
    }
  }
}

resource "aws_s3_bucket_policy" "cloudtrail" {
  bucket = aws_s3_bucket.cloudtrail.id
  policy = data.aws_iam_policy_document.cloudtrail_bucket.json
}

resource "aws_cloudtrail" "platform_dns" {
  provider                      = aws.us_east_1
  name                          = "launchpad-platform-dns-trail"
  s3_bucket_name                = aws_s3_bucket.cloudtrail.id
  include_global_service_events = true
  is_multi_region_trail         = false
  enable_log_file_validation    = true

  depends_on = [aws_s3_bucket_policy.cloudtrail]
}

resource "aws_sns_topic" "dns_write_denied" {
  provider = aws.us_east_1
  name     = "launchpad-platform-dns-write-denied"
}

resource "aws_cloudwatch_event_rule" "dns_write_denied" {
  provider    = aws.us_east_1
  name        = "launchpad-platform-dns-write-denied"
  description = "Fires on a denied route53:ChangeResourceRecordSets in the platform DNS account"

  event_pattern = jsonencode({
    source      = ["aws.route53"]
    detail-type = ["AWS API Call via CloudTrail"]
    detail = {
      eventSource = ["route53.amazonaws.com"]
      eventName   = ["ChangeResourceRecordSets"]
      errorCode   = [{ prefix = "AccessDenied" }]
    }
  })

  depends_on = [aws_cloudtrail.platform_dns]
}

resource "aws_cloudwatch_event_target" "dns_write_denied_to_sns" {
  provider = aws.us_east_1
  rule     = aws_cloudwatch_event_rule.dns_write_denied.name
  arn      = aws_sns_topic.dns_write_denied.arn
}

data "aws_iam_policy_document" "dns_write_denied_sns" {
  statement {
    sid    = "AllowEventBridgePublish"
    effect = "Allow"
    principals {
      type        = "Service"
      identifiers = ["events.amazonaws.com"]
    }
    actions   = ["sns:Publish"]
    resources = [aws_sns_topic.dns_write_denied.arn]
    condition {
      test     = "ArnEquals"
      variable = "aws:SourceArn"
      values   = [aws_cloudwatch_event_rule.dns_write_denied.arn]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }
  }
}

resource "aws_sns_topic_policy" "dns_write_denied" {
  provider = aws.us_east_1
  arn      = aws_sns_topic.dns_write_denied.arn
  policy   = data.aws_iam_policy_document.dns_write_denied_sns.json
}
