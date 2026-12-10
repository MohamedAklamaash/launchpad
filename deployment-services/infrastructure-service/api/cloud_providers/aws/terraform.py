from api.cloud_providers.terraform_layout import Block, FromContext, TerraformLayout

LAYOUT = TerraformLayout(
    provider_id="aws",
    required_providers={"aws": ("hashicorp/aws", ">= 5.13, < 6.0")},
    backend_type="s3",
    backend={
        "bucket": "{state_bucket}",
        "key": "infra/{infra_id}/terraform.tfstate",
        "region": "{region}",
        "dynamodb_table": "{state_table}",
        "encrypt": True,
    },
    provider_name="aws",
    provider={"region": "{region}", "default_tags": Block({"tags": FromContext("aws_tags")})},
    roles={"network": "vm_network", "identity": "vm_identity", "registry": "vm_registry"},
    compute={"ec2": "ec2_docker"},
    databases={},
)
