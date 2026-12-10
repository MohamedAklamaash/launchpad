from api.common.naming import app_slug
from api.runtimes.simulated import SimulatedRuntime, _hash

HOST_PORT_BASE = 20000
HOST_PORT_SPAN = 10000


class VmDemoRuntime(SimulatedRuntime):
    """One Docker host per infrastructure, any provider: the app runs as a container and
    Caddy routes /<slug> to it. Simulated; the real runtime goes over the provider's channel."""

    label = "VM (Docker host) compute"

    @staticmethod
    def host_port(application) -> int:
        return HOST_PORT_BASE + int(_hash(f"port:{application.id}", 8), 16) % HOST_PORT_SPAN

    def app_url(self, application, environment) -> str:
        return f"http://{environment.alb_dns}/{app_slug(application.name)}"

    def service_ref(self, application, environment) -> str:
        return f"{environment.cluster_arn}/containers/{app_slug(application.name)}"

    def deploy_lines(self, application, build_id) -> list[str]:
        slug = app_slug(application.name)
        port = application.port or 80
        host_port = self.host_port(application)
        image = f"{slug}:{str(build_id)[:12]}"
        return [
            "Deploying to the Docker host (simulated): nothing runs on a real VM.",
            f"docker pull <registry>/{image}",
            f"docker rm -f {slug}",
            f"docker run -d --name {slug} --restart unless-stopped -p 127.0.0.1:{host_port}:{port} <registry>/{image}",
            f"caddy: route /{slug}/* -> 127.0.0.1:{host_port}, reloaded",
            f"Health check on 127.0.0.1:{host_port} passed",
        ]
