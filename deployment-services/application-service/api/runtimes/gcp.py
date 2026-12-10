from typing import ClassVar

from api.runtimes.simulated import SimulatedRuntime


class GcpDemoRuntime(SimulatedRuntime):
    label = "Google Cloud"
    url_templates: ClassVar[dict] = {
        "cloud_run": "https://{slug}-{hash}-{region_code}.a.run.app",
        "gke_autopilot": "http://{endpoint}/{slug}",
    }
    service_templates: ClassVar[dict] = {
        "cloud_run": "projects/{project}/locations/{region}/services/{slug}",
        "gke_autopilot": "{cluster}/namespaces/{slug}/deployments/{slug}",
    }
    region_codes: ClassVar[dict] = {"us-central1": "uc", "europe-west1": "ew", "asia-south1": "el"}
