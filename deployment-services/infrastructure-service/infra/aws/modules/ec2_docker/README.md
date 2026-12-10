# ec2_docker: Launchpad Docker host on EC2 (Preview, never applied)

`ec2` compute (F10 *VM compute kind*). Rendered by the shared layout renderer together with
`vm_network` (VPC, one public subnet, IGW), `vm_identity` (instance profile with only
`AmazonSSMManagedInstanceCore` and ECR read) and `vm_registry` (ECR). ECS and EKS keep the
pinned generator in `terraform_config.py`.

- Ubuntu 24.04 LTS: the newest Canonical-owned (`099720109477`) noble gp3 AMI. IMDSv2 is required and the root volume is encrypted.
- The security group allows 80/443 in and has no SSH rule. Operators use SSM Session Manager.
- An Elastic IP gives a stable endpoint (`endpoint` = its public DNS name).
- Cloud-init installs Docker and a Caddy proxy that reads `/etc/launchpad/Caddyfile`, the same template as `gce_docker` and `vm_docker`.

Not applied anywhere. Every call these modules make is already covered by the base
`LaunchpadDeploymentPolicy` (`ec2:*`, `iam:*`, `ecr:*`). That is deliberate: the role is one per
account, and the script installs one document per account, so an ec2-only statement would be
lost on an account that also serves EKS. policy.json records `ec2` with no extra statements
(lp-mc-refresh's catalog change).
