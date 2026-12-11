variable "environment" {
  description = "Environment name"
  type        = string
}

variable "vpc_cidr" {
  description = "CIDR block for the VPC"
  type        = string
  default     = "10.0.0.0/16"
}

variable "enable_elb_subnet_tags" {
  description = "Tag subnets for load balancer discovery by the AWS Load Balancer Controller"
  type        = bool
  default     = false
}

variable "alb_public_ingress" {
  description = "Open the ALB to the internet on 80/443. False when a CDN fronts it: the cdn module then allows only the CDN's origin-facing addresses"
  type        = bool
  default     = true
}
