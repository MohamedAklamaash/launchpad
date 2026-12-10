# ec2_docker: Launchpad Docker host on EC2 (Preview, never applied)

`ec2` compute (F10 *VM compute kind*). Rendered by the shared layout renderer together with
`vm_network` (VPC, one public subnet, IGW), `vm_identity` (instance profile with only
`AmazonSSMManagedInstanceCore` and ECR read) and `vm_registry` (ECR). ECS and EKS keep the
pinned generator in `terraform_config.py`.

- Ubuntu 24.04 LTS AMI from Canonical's SSM parameter. IMDSv2 is required and the root volume is encrypted.
- The security group allows 80/443 in and has no SSH rule. Operators use SSM Session Manager.
- An Elastic IP gives a stable endpoint (`endpoint` = its public DNS name).
- Cloud-init installs Docker and a Caddy proxy that reads `/etc/launchpad/Caddyfile`, the same template as `gce_docker` and `vm_docker`.

Not applied anywhere. `LaunchpadDeploymentPolicy` needs EC2 instance, EIP and instance-profile
actions, plus `iam:PassRole` on `<name>-host`, before a real run. That means a policy version bump
together with a `NEXT_PUBLIC_LAUNCHPAD_SCRIPT_REF` bump.
