from typing import ClassVar

from api.runtimes.simulated import SimulatedRuntime


class AzureDemoRuntime(SimulatedRuntime):
    label = "Azure"
    url_templates: ClassVar[dict] = {
        "container_apps": "https://{slug}.{endpoint}",
        "aks": "http://{endpoint}/{slug}",
    }
