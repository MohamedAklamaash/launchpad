from django.db import models
from shared.utils.uuid import uuid7_pk


class Environment(models.Model):
    id = models.UUIDField(
        primary_key=True,
        default=uuid7_pk,
        editable=False,
    )
    infrastructure = models.ForeignKey(
        'Infrastructure',
        on_delete=models.CASCADE,
        related_name='environments',
    )
    
    vpc_id = models.CharField(max_length=255, null=True, blank=True)
    cluster_arn = models.CharField(max_length=512, null=True, blank=True)
    alb_arn = models.CharField(max_length=512, null=True, blank=True)
    alb_dns = models.CharField(max_length=512, null=True, blank=True)
    alb_security_group_id = models.CharField(max_length=255, null=True, blank=True)
    target_group_arn = models.CharField(max_length=512, null=True, blank=True)
    ecr_repository_url = models.CharField(max_length=512, null=True, blank=True)
    ecs_task_execution_role_arn = models.CharField(max_length=512, null=True, blank=True)
    build_project = models.CharField(max_length=255, null=True, blank=True)
    build_source_bucket = models.CharField(max_length=255, null=True, blank=True)
    build_log_group = models.CharField(max_length=512, null=True, blank=True)
    # Default HTTPS app domain from a CDN in the customer's account (AWS: d<id>.cloudfront.net)
    # and the header value the CDN sends, which every forward rule on the ALB then requires.
    app_domain = models.CharField(max_length=255, null=True, blank=True)
    origin_verify_secret = models.CharField(max_length=128, null=True, blank=True)
    
    status = models.CharField(
        max_length=50,
        choices=[
            ('PENDING', 'Pending'),
            ('PROVISIONING', 'Provisioning'),
            ('ACTIVE', 'Active'),
            ('ERROR', 'Error'),
            ('DESTROYING', 'Destroying'),
            ('DESTROYED', 'Destroyed'),
        ],
        default='PENDING'
    )
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'environments'
