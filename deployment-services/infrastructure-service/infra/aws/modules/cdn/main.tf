# The default app URL: an HTTPS CloudFront distribution (d<id>.cloudfront.net) in the
# customer's own account, in front of the environment's ALB. No domain, zone or certificate
# is needed; CloudFront's default certificate covers *.cloudfront.net.
#
# The ALB is reachable only through CloudFront: its security group admits only CloudFront's
# origin-facing prefix list (the vpc module's public rules are turned off alongside), and
# every request CloudFront sends carries a secret header that the ALB's listener rules
# require, so another CloudFront distribution pointed at the ALB is not enough.
# CloudFront reaches the ALB over HTTP: the ALB's own name is *.elb.amazonaws.com, for which
# no certificate can be issued.

variable "environment" {
  type = string
}

variable "alb_dns" {
  type = string
}

variable "alb_security_group_id" {
  type = string
}

variable "price_class" {
  type    = string
  default = "PriceClass_100"
}

data "aws_ec2_managed_prefix_list" "cloudfront_origin_facing" {
  name = "com.amazonaws.global.cloudfront.origin-facing"
}

data "aws_cloudfront_cache_policy" "caching_disabled" {
  name = "Managed-CachingDisabled"
}

data "aws_cloudfront_origin_request_policy" "all_viewer" {
  name = "Managed-AllViewer"
}

resource "random_password" "origin_verify" {
  length  = 48
  special = false
}

resource "aws_cloudfront_distribution" "app" {
  enabled             = true
  comment             = "${var.environment} (Launchpad)"
  is_ipv6_enabled     = true
  http_version        = "http2and3"
  price_class         = var.price_class
  wait_for_deployment = false

  origin {
    origin_id   = "alb"
    domain_name = var.alb_dns

    custom_origin_config {
      http_port                = 80
      https_port               = 443
      origin_protocol_policy   = "http-only"
      origin_ssl_protocols     = ["TLSv1.2"]
      origin_read_timeout      = 60
      origin_keepalive_timeout = 5
    }

    custom_header {
      name  = "X-Launchpad-Origin-Verify"
      value = random_password.origin_verify.result
    }
  }

  default_cache_behavior {
    target_origin_id         = "alb"
    viewer_protocol_policy   = "redirect-to-https"
    allowed_methods          = ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"]
    cached_methods           = ["GET", "HEAD"]
    compress                 = true
    cache_policy_id          = data.aws_cloudfront_cache_policy.caching_disabled.id
    origin_request_policy_id = data.aws_cloudfront_origin_request_policy.all_viewer.id
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  viewer_certificate {
    cloudfront_default_certificate = true
  }

  tags = {
    Name = "${var.environment}-app"
  }
}

resource "aws_security_group_rule" "alb_from_cloudfront" {
  type              = "ingress"
  description       = "CloudFront origin-facing addresses only"
  security_group_id = var.alb_security_group_id
  from_port         = 80
  to_port           = 80
  protocol          = "tcp"
  prefix_list_ids   = [data.aws_ec2_managed_prefix_list.cloudfront_origin_facing.id]
}

output "domain_name" {
  value = aws_cloudfront_distribution.app.domain_name
}

output "distribution_id" {
  value = aws_cloudfront_distribution.app.id
}

output "origin_verify_header" {
  value     = random_password.origin_verify.result
  sensitive = true
}
