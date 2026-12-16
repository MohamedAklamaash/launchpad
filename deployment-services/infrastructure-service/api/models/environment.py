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
    https_listener_arn = models.CharField(max_length=512, null=True, blank=True)
    # Default HTTPS app domain served from the customer's account (AWS: d<id>.cloudfront.net),
    # the CDN resource behind it, and the header value its origin requests carry so the load
    # balancer can refuse anything else. Empty until the infrastructure's policy grants the CDN.
    app_domain = models.CharField(max_length=255, null=True, blank=True)
    cdn_distribution_id = models.CharField(max_length=64, null=True, blank=True)
    origin_verify_secret = models.CharField(max_length=128, null=True, blank=True)
    eks_ingress_tls_ready = models.BooleanField(default=False)
    eks_ingress_tls_cert_arn = models.CharField(max_length=255, null=True, blank=True)
    eks_ingress_tls_patch_attempted_at = models.DateTimeField(null=True, blank=True)

    status = models.CharField(
        max_length=50,
        choices=[
            ('PENDING', 'Pending'),
            ('PROVISIONING', 'Provisioning'),
            ('ACTIVE', 'Active'),
            ('UPDATING', 'Updating'),
            ('ERROR', 'Error'),
            ('DESTROYING', 'Destroying'),
            ('DESTROYED', 'Destroyed'),
        ],
        default='PENDING'
    )

    first_activated_at = models.DateTimeField(null=True, blank=True)

    logs = models.TextField(null=True, blank=True)
    error_message = models.TextField(null=True, blank=True)
    retry_count = models.IntegerField(default=0)
    locked_at = models.DateTimeField(null=True, blank=True)
    locked_by = models.CharField(max_length=255, null=True, blank=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'environments'
        indexes = [
            models.Index(fields=['status', 'locked_at']),
        ]
