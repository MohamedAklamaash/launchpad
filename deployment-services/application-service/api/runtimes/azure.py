from typing import ClassVar

from api.runtimes.simulated import SimulatedRuntime


class AzureDemoRuntime(SimulatedRuntime):
    label = "Azure"
    url_templates: ClassVar[dict] = {
        "container_apps": "https://{slug}.{endpoint}",
        "aks": "http://{endpoint}/{slug}",
    }
    service_templates: ClassVar[dict] = {
        "container_apps": "{scope}/providers/Microsoft.App/containerApps/{slug}",
        "aks": "{cluster}/namespaces/{slug}/deployments/{slug}",
    }
