# vm_identity: instance profile for the EC2 (Docker host) apps

One profile per infrastructure, shared by every app instance: the SSM agent (`AmazonSSMManagedInstanceCore`), image
pull from this infrastructure's ECR repository only, and log writes under `/launchpad/<environment>/*`. Rendered by
`TerraformConfigMixin._generate_config_ec2` together with `vm_network` (VPC, one public subnet, internet gateway), the
shared `ecr` and `build` modules. The instances and their security groups are launched per application by
application-service (`api/runtimes/ec2.py`), not by Terraform.
