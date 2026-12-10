from typing import ClassVar

from api.runtimes.simulated import SimulatedRuntime


class ByoKubernetesDemoRuntime(SimulatedRuntime):
    label = "Your Kubernetes cluster"
    url_templates: ClassVar[dict] = {"byo_k8s": "http://{endpoint}/{slug}"}
    service_templates: ClassVar[dict] = {"byo_k8s": "{cluster}/deployments/{slug}"}
