import json
import re
from urllib.parse import urlparse

from django.conf import settings
from django.core.validators import RegexValidator, URLValidator
from rest_framework import serializers
from shared.buildpacks import (
    STRATEGIES,
    STRATEGY_AUTO,
    STRATEGY_BUILDPACKS,
    buildpacks_enabled,
)
from shared.cloud_catalog import (
    MACHINE,
    MANAGED_DEFAULT_CPU,
    MANAGED_DEFAULT_MEMORY,
    compute_sizing,
    default_machine_size,
    machine_size,
    machine_sizes,
)
from shared.enums.orchestrator import ComputeType

FARGATE_CPU_MEMORY = {
    0.25: (0.5, 2.0),
    0.5: (1.0, 4.0),
    1.0: (2.0, 8.0),
    2.0: (4.0, 16.0),
    4.0: (8.0, 30.0),
}

FARGATE_MAX_CPU = max(FARGATE_CPU_MEMORY)
FARGATE_MAX_MEMORY = max(hi for _lo, hi in FARGATE_CPU_MEMORY.values())

EKS_MAX_APP_CPU = settings.EKS_MAX_APP_CPU
EKS_MAX_APP_MEMORY = settings.EKS_MAX_APP_MEMORY

dns_label_validator = RegexValidator(
    regex=r'^[a-z0-9]([-a-z0-9]*[a-z0-9])?$',
    message='Name must be lowercase alphanumeric with hyphens, start and end with alphanumeric'
)

RESERVED_ENV_KEYS = frozenset({'AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY', 'AWS_SESSION_TOKEN', 'PORT'})
ENV_KEY_PATTERN = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')


def validate_envs_mapping(value):
    if not isinstance(value, dict):
        raise serializers.ValidationError("Environment variables must be a dictionary")

    if len(json.dumps(value)) > 4096:
        raise serializers.ValidationError("Environment variables too large (max 4KB)")

    for key in value:
        if key in RESERVED_ENV_KEYS:
            raise serializers.ValidationError(f"Cannot set reserved variable: {key}")
        if not ENV_KEY_PATTERN.match(key):
            raise serializers.ValidationError(f"Invalid environment variable name: {key}")

    return value


_GITHUB_HOSTS = frozenset({"github.com", "www.github.com"})
_SCP_GITHUB_RE = re.compile(r"^git@github\.com:([^/\s]+)/([^/\s]+?)(?:\.git)?/?$", re.IGNORECASE)


def is_github_repo_url(value) -> bool:
    url = (value or "").strip()
    if _SCP_GITHUB_RE.match(url):
        return True
    try:
        parsed = urlparse(url)
        hostname = (parsed.hostname or "").lower()
    except ValueError:
        return False
    if parsed.scheme.lower() not in ("http", "https", "ssh", "git") or hostname not in _GITHUB_HOSTS:
        return False
    return len([p for p in parsed.path.split("/") if p]) >= 2


class ApplicationCreateSerializer(serializers.Serializer):
    name = serializers.CharField(
        max_length=63,
        validators=[dns_label_validator],
        help_text='Application name (DNS-compatible)'
    )
    description = serializers.CharField(
        max_length=500,
        required=False,
        allow_blank=True
    )
    infrastructure_id = serializers.UUIDField(required=True)
    
    project_remote_url = serializers.URLField(
        max_length=255,
        validators=[URLValidator(schemes=['http', 'https'])],
        help_text='Repository URL on the chosen source provider'
    )
    source_provider = serializers.CharField(max_length=16, default='github')
    project_branch = serializers.CharField(max_length=255, default='main')
    project_commit_hash = serializers.CharField(max_length=40, required=False, allow_blank=True)
    
    dockerfile_path = serializers.CharField(max_length=255, default='Dockerfile')
    build_strategy = serializers.ChoiceField(choices=STRATEGIES, default=STRATEGY_AUTO)
    build_context = serializers.CharField(max_length=255, required=False, allow_blank=True, default='',
        help_text='Build context path relative to repo root. Defaults to Dockerfile directory. Use for monorepos.')
    port = serializers.IntegerField(min_value=1024, max_value=65535, default=8080)
    
    # Managed compute is sized by the platform: both are optional and default to the catalog size.
    # Callers that still send them keep them (validated below). A VM target picks `machine_size`.
    alloted_cpu = serializers.FloatField(min_value=0.25, max_value=EKS_MAX_APP_CPU, required=False)
    alloted_memory = serializers.FloatField(min_value=0.5, max_value=EKS_MAX_APP_MEMORY, required=False)
    machine_size = serializers.CharField(max_length=40, required=False, allow_blank=True)
    alloted_storage = serializers.FloatField(min_value=0.0, max_value=200.0, default=0.0)
    
    envs = serializers.JSONField(required=False, default=dict)
    
    def validate_name(self, value):
        if len(value) < 3:
            raise serializers.ValidationError("Name must be at least 3 characters")
        if len(value) > 63:
            raise serializers.ValidationError("Name must be at most 63 characters")
        return value.lower()
    
    def validate_source_provider(self, value):
        from api.sources.registry import enabled_provider

        if enabled_provider(value) is None:
            raise serializers.ValidationError(f"Source provider '{value}' is not available on this Launchpad")
        return value

    def validate_project_remote_url(self, value):
        from api.sources.registry import enabled_provider

        provider = enabled_provider(self.initial_data.get('source_provider') or 'github')
        if provider is not None and not provider.owns_url(value):
            raise serializers.ValidationError(provider.url_hint)
        return value
    
    def validate_envs(self, value):
        return validate_envs_mapping(value)

    def validate_build_strategy(self, value):
        if value == STRATEGY_BUILDPACKS and not buildpacks_enabled():
            raise serializers.ValidationError("Buildpacks are not enabled on this Launchpad")
        return value

    def validate(self, data):
        compute_type = self.context.get('compute_type')

        if compute_sizing(compute_type) == MACHINE:
            return self._with_machine_size(data, compute_type)

        data.pop('machine_size', None)
        cpu = data.setdefault('alloted_cpu', MANAGED_DEFAULT_CPU)
        memory = data.setdefault('alloted_memory', MANAGED_DEFAULT_MEMORY)

        if compute_type == ComputeType.EKS:
            if cpu <= 0 or memory <= 0:
                raise serializers.ValidationError("CPU and memory must be greater than zero")
            return data

        if cpu > FARGATE_MAX_CPU or memory > FARGATE_MAX_MEMORY:
            raise serializers.ValidationError(
                f"ECS Fargate applications are limited to {FARGATE_MAX_CPU} vCPU and "
                f"{FARGATE_MAX_MEMORY}GB. Use a Kubernetes infrastructure for larger apps."
            )

        if cpu not in FARGATE_CPU_MEMORY:
            raise serializers.ValidationError(
                f"Invalid CPU value. Must be one of: {list(FARGATE_CPU_MEMORY.keys())}"
            )

        min_mem, max_mem = FARGATE_CPU_MEMORY[cpu]
        if not (min_mem <= memory <= max_mem):
            raise serializers.ValidationError(
                f"For {cpu} vCPU, memory must be between {min_mem}GB and {max_mem}GB"
            )

        return data

    @staticmethod
    def _with_machine_size(data, compute_type):
        size_id = data.get('machine_size') or default_machine_size(compute_type).id
        size = machine_size(compute_type, size_id)
        if size is None:
            offered = [m.id for m in machine_sizes(compute_type)]
            raise serializers.ValidationError(f"Unknown machine size '{size_id}'. Choose one of: {offered}")
        data['machine_size'] = size.id
        data['alloted_cpu'], data['alloted_memory'] = size.vcpu, size.memory_gb
        return data


class ApplicationUpdateSerializer(serializers.Serializer):
    description = serializers.CharField(max_length=500, required=False, allow_blank=True, allow_null=True)
    envs = serializers.JSONField(required=False)

    def validate_envs(self, value):
        return validate_envs_mapping(value)
