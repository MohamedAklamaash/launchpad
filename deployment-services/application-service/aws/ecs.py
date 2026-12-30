import base64
import logging
import os

from aws.container_config import (
    generate_nginx_config,
    inject_routing_envs,
    sidecar_port,
)
from aws.tags import as_lower_tags

logger = logging.getLogger(__name__)

NGINX_SIDECAR_IMAGE = 'public.ecr.aws/nginx/nginx:alpine'


class ECSClient:
    def __init__(self, session):
        self.client = session.client('ecs')
        self.health_check_grace_period = int(os.environ.get('ECS_HEALTH_CHECK_GRACE_PERIOD', '240'))
        self.service_stable_timeout = int(os.environ.get('ECS_SERVICE_STABLE_TIMEOUT', '300'))
        self.service_stable_poll_interval = int(os.environ.get('ECS_SERVICE_STABLE_POLL_INTERVAL', '10'))
        self.failed_tasks_threshold = int(os.environ.get('ECS_FAILED_TASKS_THRESHOLD', '3'))
    
    def create_task_definition(self, family, image, cpu, memory, envs, execution_role_arn, container_port=8000, app_name=None, secrets=None, tags=None, host_mode=False, app_hostname=None, log_group=None, serves_http=True, command=None):
        log_group = log_group or f'/ecs/{family}'
        env_vars = [{'name': k, 'value': str(v)} for k, v in (envs or {}).items()]
        logger.info(f"Creating task definition with {len(env_vars)} environment variables: {list(envs.keys()) if envs else []}")
        
        if cpu <= 0.25:
            cpu_str = "256"
            memory = max(0.5, memory)
            memory = min(2, memory)
        elif cpu <= 0.5:
            cpu_str = "512"
            memory = max(1, memory)
            memory = min(4, memory)
        elif cpu <= 1:
            cpu_str = "1024"
            memory = max(2, memory)
            memory = min(8, memory)
        elif cpu <= 2:
            cpu_str = "2048"
            memory = max(4, memory)
            memory = min(16, memory)
        else:
            cpu_str = "4096"
            memory = max(8, memory)
            memory = min(30, memory)
        
        memory_str = str(int(memory * 1024))
        
        nginx_port = sidecar_port(container_port)
        nginx_config = (
            self._generate_nginx_config(app_name, container_port, nginx_port, host_mode=host_mode, app_hostname=app_hostname)
            if app_name and serves_http else None
        )

        if app_name and serves_http:
            env_vars = inject_routing_envs(env_vars, app_name, host_mode=host_mode)
        
        container_definitions = []
        
        container_definitions.append({
            'name': family,
            'image': image,
            'essential': True,
            'environment': env_vars,
            **({'secrets': secrets} if secrets else {}),
            **({'command': command} if command else {}),
            **(self._http_container_settings(container_port) if serves_http else {}),
            'logConfiguration': {
                'logDriver': 'awslogs',
                'options': {
                    'awslogs-group': log_group,
                    'awslogs-region': self.client.meta.region_name,
                    'awslogs-stream-prefix': 'app'
                }
            }
        })
        
        if nginx_config:
            nginx_config_b64 = base64.b64encode(nginx_config.encode()).decode()
            
            container_definitions.append({
                'name': f'{family}-nginx',
                'image': NGINX_SIDECAR_IMAGE,
                'essential': True,
                'portMappings': [{
                    'containerPort': nginx_port,
                    'protocol': 'tcp'
                }],
                'environment': [
                    {'name': 'NGINX_CONFIG_B64', 'value': nginx_config_b64}
                ],
                'command': [
                    '/bin/sh', '-c',
                    (
                    'echo "$NGINX_CONFIG_B64" | base64 -d > /etc/nginx/nginx.conf || exit 1; '
                    'if ! nginx -t; then echo "ERROR: nginx config test failed"; exit 1; fi; '
                    'nginx -g "daemon off;" & '
                    'NGINX_PID=$! && '
                    f'for port in {container_port} 8080 8000 3000 5000 4000; do '
                    '  i=0; while [ $i -lt 90 ]; do '
                    '    if nc -z 127.0.0.1 $port 2>/dev/null; then '
                    '      APP_PORT=$port; break 2; '
                    '    fi; '
                    '    sleep 2; i=$((i+1)); '
                    '  done; '
                    'done && '
                    'if [ -z "$APP_PORT" ]; then '
                    '  echo "ERROR: App not reachable on any port after 180s"; kill $NGINX_PID; exit 1; '
                    'fi && '
                    'echo "App ready on port $APP_PORT" && '
                    f'if [ "$APP_PORT" != "{container_port}" ]; then '
                    f'  sed -i "s/127\\.0\\.0\\.1:{container_port}/127.0.0.1:$APP_PORT/g" /etc/nginx/nginx.conf && '
                    '  nginx -s reload; '
                    'fi && '
                    'while kill -0 $NGINX_PID 2>/dev/null; do '
                    '  if ! nc -z 127.0.0.1 $APP_PORT 2>/dev/null; then '
                    '    echo "ERROR: App on port $APP_PORT is no longer reachable — stopping container"; '
                    '    kill $NGINX_PID; exit 1; '
                    '  fi; '
                    '  sleep 15; '
                    'done'
                    )
                ],
                'logConfiguration': {
                    'logDriver': 'awslogs',
                    'options': {
                        'awslogs-group': log_group,
                        'awslogs-region': self.client.meta.region_name,
                        'awslogs-stream-prefix': 'nginx'
                    }
                }
            })
        
        response = self.client.register_task_definition(
            family=family,
            networkMode='awsvpc',
            requiresCompatibilities=['FARGATE'],
            cpu=cpu_str,
            memory=memory_str,
            executionRoleArn=execution_role_arn,
            containerDefinitions=container_definitions,
            **({'tags': as_lower_tags(tags)} if tags else {}),
        )
        return response['taskDefinition']['taskDefinitionArn']
    
    @staticmethod
    def _http_container_settings(container_port):
        return {
            'portMappings': [{
                'containerPort': container_port,
                'protocol': 'tcp'
            }],
            'healthCheck': {
                'command': ['CMD-SHELL', f'nc -z 127.0.0.1 {container_port} || exit 1'],
                'interval': 10,
                'timeout': 5,
                'retries': 3,
                'startPeriod': 60,
            },
        }

    def _generate_nginx_config(self, app_name, backend_port, listen_port=80, host_mode=False, app_hostname=None):
        return generate_nginx_config(app_name, backend_port, listen_port=listen_port, host_mode=host_mode, app_hostname=app_hostname)
    
    def create_service(self, cluster_arn, service_name, task_definition_arn, target_group_arn, subnet_ids, security_group_ids, container_name, container_port=8000, use_nginx=False, tags=None):
        lb_container_name = f"{container_name}-nginx" if use_nginx else container_name
        lb_container_port = sidecar_port(container_port) if use_nginx else container_port
        try:
            try:
                response = self.client.describe_services(
                    cluster=cluster_arn,
                    services=[service_name]
                )
                if response['services'] and response['services'][0]['status'] != 'INACTIVE':
                    existing_service = response['services'][0]
                    logger.info(f"Service {service_name} already exists, updating it")

                    if tags:
                        self.client.tag_resource(
                            resourceArn=existing_service['serviceArn'], tags=as_lower_tags(tags),
                        )

                    self.client.update_service(
                        cluster=cluster_arn,
                        service=service_name,
                        taskDefinition=task_definition_arn,
                        desiredCount=1,
                        forceNewDeployment=True,
                        **self._changed_load_balancer(existing_service, target_group_arn, lb_container_name, lb_container_port),
                        networkConfiguration={
                            'awsvpcConfiguration': {
                                'subnets': subnet_ids,
                                'securityGroups': security_group_ids,
                                'assignPublicIp': 'DISABLED'
                            }
                        },
                        deploymentConfiguration={
                            'deploymentCircuitBreaker': {'enable': True, 'rollback': True},
                            'maximumPercent': 200,
                            'minimumHealthyPercent': 100,
                        },
                        enableECSManagedTags=True,
                        propagateTags='SERVICE',
                    )
                    return existing_service['serviceArn']
            except Exception as e:
                logger.debug(f"Service doesn't exist, creating new: {e}")

            response = self.client.create_service(
                cluster=cluster_arn,
                serviceName=service_name,
                taskDefinition=task_definition_arn,
                desiredCount=1,
                launchType='FARGATE',
                networkConfiguration={
                    'awsvpcConfiguration': {
                        'subnets': subnet_ids,
                        'securityGroups': security_group_ids,
                        'assignPublicIp': 'DISABLED'
                    }
                },
                deploymentConfiguration={
                    'deploymentCircuitBreaker': {'enable': True, 'rollback': True},
                    'maximumPercent': 200,
                    'minimumHealthyPercent': 100,
                },
                **self._load_balancer_settings(target_group_arn, lb_container_name, lb_container_port),
                enableECSManagedTags=True,
                propagateTags='SERVICE',
                **({'tags': as_lower_tags(tags)} if tags else {}),
            )
            return response['service']['serviceArn']
        except Exception as e:
            if 'not idempotent' in str(e).lower() or 'already exists' in str(e).lower():
                logger.warning("Service creation conflict, fetching existing service")
                response = self.client.describe_services(
                    cluster=cluster_arn,
                    services=[service_name]
                )
                if response['services']:
                    return response['services'][0]['serviceArn']
            raise
    
    def _changed_load_balancer(self, existing_service, target_group_arn, container_name, container_port):
        wanted = self._load_balancer_settings(target_group_arn, container_name, container_port)
        if not wanted or 'loadBalancers' not in existing_service:
            return {}
        current = [
            {'targetGroupArn': lb.get('targetGroupArn'), 'containerName': lb.get('containerName'), 'containerPort': lb.get('containerPort')}
            for lb in existing_service['loadBalancers']
        ]
        return {} if current == wanted['loadBalancers'] else wanted

    def _load_balancer_settings(self, target_group_arn, container_name, container_port):
        if not target_group_arn:
            return {}
        return {
            'loadBalancers': [{
                'targetGroupArn': target_group_arn,
                'containerName': container_name,
                'containerPort': container_port,
            }],
            'healthCheckGracePeriodSeconds': self.health_check_grace_period,
        }

    def wait_for_service_stable(self, cluster_arn, service_name, timeout=None, expected_task_definition_arn=None):
        import time
        if timeout is None:
            timeout = self.service_stable_timeout

        logger.info(f"Waiting for service {service_name} to become stable...")
        start_time = time.time()
        last_primary_failed = 0

        while time.time() - start_time < timeout:
            response = self.client.describe_services(
                cluster=cluster_arn,
                services=[service_name]
            )

            if not response['services']:
                raise Exception(f"Service {service_name} not found")

            service = response['services'][0]
            deployments = service.get('deployments', [])
            primary = next((d for d in deployments if d['status'] == 'PRIMARY'), None)

            if primary is None:
                logger.info(f"Service {service_name}: no PRIMARY deployment yet, waiting...")
                time.sleep(self.service_stable_poll_interval)
                continue

            primary_running = primary.get('runningCount', 0)
            primary_desired = primary.get('desiredCount', 0)
            rollout = primary.get('rolloutState', '')
            failed = primary.get('failedTasks', 0)
            last_primary_failed = failed
            primary_task_def = primary.get('taskDefinition')

            if (
                expected_task_definition_arn
                and primary_task_def
                and primary_task_def != expected_task_definition_arn
            ):
                raise Exception(
                    "new version failed and ECS rolled back to the previous one — "
                    "check runtime logs"
                )

            if rollout == 'FAILED':
                raise Exception(
                    f"Service {service_name} deployment failed (circuit breaker triggered). "
                    f"Failed tasks: {failed}. Check CloudWatch logs for the task family."
                )
            if failed >= self.failed_tasks_threshold:
                raise Exception(
                    f"Service {service_name} has {failed} failed tasks — app is crash-looping. "
                    "Check CloudWatch logs for the task family."
                )

            old_deployments_drained = all(
                d.get('runningCount', 0) == 0 for d in deployments if d is not primary
            )
            primary_converged = rollout == 'COMPLETED' or (
                primary_running >= primary_desired and primary_running > 0
            )

            if primary_converged and old_deployments_drained:
                logger.info(
                    f"Service {service_name} is stable: PRIMARY {primary_running}/{primary_desired} "
                    "running, old deployments drained"
                )
                return True

            logger.info(
                f"Service {service_name}: PRIMARY {primary_running}/{primary_desired} running "
                f"(rollout={rollout}), waiting..."
            )
            time.sleep(self.service_stable_poll_interval)

        if last_primary_failed > 0:
            raise Exception("new tasks failed to start — check runtime logs")
        raise Exception(f"Service {service_name} did not become stable within {timeout} seconds")
