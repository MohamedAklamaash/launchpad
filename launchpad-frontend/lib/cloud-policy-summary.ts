// What the GCP and Azure onboarding scripts grant Launchpad, for the /security page.
// Generated from the policy data by cloud_policy_generate.py --write; CI fails if it drifts.
// BEGIN GENERATED: cloud-policy-summary — source: deployment-services/infrastructure-service/api/cloud_providers/{azure,byo,gcp}/policy.json
export const AZURE_POLICY = {
  "version": 5,
  "scope": "one resource group",
  "actions": [
    {
      "action": "Microsoft.App/containerApps/read",
      "why": "Discovery: list the container apps already in the resource group and read their FQDN, revision and status. Read only; no secrets.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.App/managedEnvironments/read",
      "why": "Discovery: list the Container Apps environments already in the resource group. Read only.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.Authorization/roleAssignments/delete",
      "why": "Remove those same AcrPull and Network Contributor assignments on destroy (the same condition applies).",
      "computeTypes": []
    },
    {
      "action": "Microsoft.Authorization/roleAssignments/read",
      "why": "Read the role assignments Terraform made, to keep them in sync.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.Authorization/roleAssignments/write",
      "why": "Let your apps pull images (AcrPull) and the AKS cluster use its subnet and ingress IP (Network Contributor). A condition on Launchpad's own role assignment allows these two roles only.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.Cache/redis/*",
      "why": "Azure Cache for Redis instances you add.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.ContainerRegistry/registries/*",
      "why": "Private image registry for your apps.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.ContainerService/managedClusters/agentPools/read",
      "why": "Discovery: node pool sizes of those AKS clusters. Read only.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.ContainerService/managedClusters/read",
      "why": "Discovery: list the AKS clusters already in the resource group and read their version, node count and status. Read only; no cluster credentials.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.CostManagement/*/read",
      "why": "Show this resource group's cost in the dashboard. Read only.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.DBforMySQL/flexibleServers/*",
      "why": "Azure Database for MySQL servers you add.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.DBforPostgreSQL/flexibleServers/*",
      "why": "Azure Database for PostgreSQL servers you add.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.Insights/diagnosticSettings/*",
      "why": "Send resource logs to that workspace.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.Insights/metricDefinitions/read",
      "why": "List the metrics available. Read only.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.Insights/metrics/read",
      "why": "Read your apps' metrics. Read only.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.KeyVault/vaults/*",
      "why": "Create the Key Vault that holds your databases' connection secrets, and its access policies (management plane; secrets are written through those policies).",
      "computeTypes": []
    },
    {
      "action": "Microsoft.ManagedIdentity/userAssignedIdentities/*",
      "why": "The managed identity your apps run as.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.Network/applicationGateways/read",
      "why": "Discovery: list the application gateways already in the resource group. Read only.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.Network/loadBalancers/read",
      "why": "Discovery: list the load balancers already in the resource group. Read only.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.Network/networkSecurityGroups/*",
      "why": "Network security groups for those subnets.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.Network/privateDnsZones/*",
      "why": "Private DNS so apps reach databases over private addresses.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.Network/privateEndpoints/*",
      "why": "Private endpoints for databases.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.Network/publicIPAddresses/*",
      "why": "The public IP your apps are reached on.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.Network/virtualNetworks/*",
      "why": "Create the virtual network and subnets.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.OperationalInsights/workspaces/*",
      "why": "Log Analytics workspace for runtime logs.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.Resources/deployments/*",
      "why": "Run the ARM deployments that create resources in this resource group.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.Resources/subscriptions/resourceGroups/read",
      "why": "Read the resource group itself.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.Resources/subscriptions/resourceGroups/resources/read",
      "why": "Discovery: one call that lists every resource in the resource group with its type, so the inventory marks what Launchpad created and what was already there. Read only.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.Storage/storageAccounts/*",
      "why": "Create the Terraform state storage account (shared keys and public blob access off) and its tfstate container.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.Network/virtualNetworks/read",
      "why": "Discovery: list the virtual networks and subnets already in the resource group (address space, delegations, NAT). Read only.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.Network/networkSecurityGroups/read",
      "why": "Discovery: list the network security groups and summarize their rules (which ones admit the internet). Read only.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.Network/publicIPAddresses/read",
      "why": "Discovery: list public IP addresses and whether each is attached. Read only.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.ContainerService/managedClusters/*",
      "why": "Create the AKS cluster and deploy your apps into it.",
      "computeTypes": [
        "aks"
      ]
    },
    {
      "action": "Microsoft.App/managedEnvironments/*",
      "why": "The Container Apps environment.",
      "computeTypes": [
        "container_apps"
      ]
    },
    {
      "action": "Microsoft.App/containerApps/*",
      "why": "Create and update the container apps that run your apps.",
      "computeTypes": [
        "container_apps"
      ]
    },
    {
      "action": "Microsoft.Compute/virtualMachines/*",
      "why": "Create the Docker host VM, its Entra ID login extension and Run Command for deploys. Run Command runs code on the VM, so Launchpad can act as the VM's managed identity.",
      "computeTypes": [
        "azure_vm"
      ]
    },
    {
      "action": "Microsoft.Compute/disks/*",
      "why": "The VM's OS disk.",
      "computeTypes": [
        "azure_vm"
      ]
    },
    {
      "action": "Microsoft.Network/networkInterfaces/*",
      "why": "The VM's network interface.",
      "computeTypes": [
        "azure_vm"
      ]
    }
  ],
  "discovery": [
    {
      "service": "networks",
      "label": "Virtual networks and subnets",
      "api": "management.azure.com",
      "calls": [
        "Microsoft.Network/virtualNetworks (list by resource group)"
      ],
      "grant": "Microsoft.Network/virtualNetworks/read",
      "discards": []
    },
    {
      "service": "networks",
      "label": "Network security groups",
      "api": "management.azure.com",
      "calls": [
        "Microsoft.Network/networkSecurityGroups (list by resource group)"
      ],
      "grant": "Microsoft.Network/networkSecurityGroups/read",
      "discards": []
    },
    {
      "service": "networks",
      "label": "Public IP addresses",
      "api": "management.azure.com",
      "calls": [
        "Microsoft.Network/publicIPAddresses (list by resource group)"
      ],
      "grant": "Microsoft.Network/publicIPAddresses/read",
      "discards": []
    },
    {
      "service": "aks",
      "label": "AKS clusters",
      "api": "management.azure.com",
      "calls": [
        "Microsoft.ContainerService/managedClusters (list by resource group)",
        "Microsoft.ContainerService/managedClusters/agentPools (list)"
      ],
      "grant": "Microsoft.ContainerService/managedClusters/read",
      "discards": [
        "properties.linuxProfile",
        "properties.servicePrincipalProfile",
        "properties.windowsProfile"
      ]
    },
    {
      "service": "container_apps",
      "label": "Container Apps",
      "api": "management.azure.com",
      "calls": [
        "Microsoft.App/managedEnvironments (list by resource group)",
        "Microsoft.App/containerApps (list by resource group)"
      ],
      "grant": "Microsoft.App/containerApps/read",
      "discards": [
        "properties.template.containers.env",
        "properties.configuration.secrets",
        "properties.configuration.registries"
      ]
    },
    {
      "service": "databases",
      "label": "Azure Database and Cache servers",
      "api": "management.azure.com",
      "calls": [
        "Microsoft.DBforPostgreSQL/flexibleServers (list by resource group)",
        "Microsoft.DBforMySQL/flexibleServers (list by resource group)",
        "Microsoft.Cache/redis (list by resource group)"
      ],
      "grant": "Microsoft.DBforPostgreSQL/flexibleServers/*",
      "discards": [
        "properties.administratorLogin",
        "properties.accessKeys"
      ]
    },
    {
      "service": "load_balancers",
      "label": "Load balancers and application gateways",
      "api": "management.azure.com",
      "calls": [
        "Microsoft.Network/loadBalancers (list by resource group)",
        "Microsoft.Network/applicationGateways (list by resource group)"
      ],
      "grant": "Microsoft.Network/loadBalancers/read",
      "discards": [
        "properties.sslCertificates",
        "properties.authenticationCertificates"
      ]
    },
    {
      "service": "resources",
      "label": "Everything in the resource group (type and tags)",
      "api": "management.azure.com",
      "calls": [
        "resourceGroups/{name}/resources (list)"
      ],
      "grant": "Microsoft.Resources/subscriptions/resourceGroups/resources/read",
      "discards": []
    }
  ],
  "cannot": [
    "Cannot reach anything outside the one resource group you connect.",
    "Cannot assign any role but AcrPull and Network Contributor, and only inside the resource group: an ABAC condition on its own role assignment (Owner, Contributor, User Access Administrator and every other role are refused).",
    "Cannot read storage account data outside its Terraform state blobs. It can manage Key Vault access policies in the resource group, which is how Terraform stores your database secrets; keep other vaults out of that resource group.",
    "Cannot make subscription-level changes.",
    "Through Launchpad's own Azure app (consent), stores no secret for your tenant and only works in a resource group tagged for that infrastructure. Older connections hold one client secret, created by the script, sealed at rest (AES-256-GCM) and replaced every time you re-run the script."
  ]
} as const;

export const BYO_POLICY = {
  "version": 4,
  "serviceAccount": "launchpad-deployer",
  "rules": [
    {
      "group": "apps",
      "resources": [
        "deployments"
      ],
      "verbs": [
        "create",
        "delete",
        "get",
        "list",
        "patch"
      ],
      "names": [],
      "why": "Run each app as a Deployment, roll it out, roll it back and delete it; list them to tear the namespace down."
    },
    {
      "group": "core",
      "resources": [
        "configmaps",
        "services"
      ],
      "verbs": [
        "create",
        "delete",
        "get",
        "list",
        "patch"
      ],
      "names": [],
      "why": "The routing sidecar's config and the Service in front of each app; listed at teardown so a LoadBalancer Service (and its cloud IP) is never left behind."
    },
    {
      "group": "networking.k8s.io",
      "resources": [
        "ingresses"
      ],
      "verbs": [
        "create",
        "delete",
        "get",
        "list",
        "patch"
      ],
      "names": [],
      "why": "Route traffic from your ingress controller to each app and read its public address."
    },
    {
      "group": "networking.k8s.io",
      "resources": [
        "networkpolicies"
      ],
      "verbs": [
        "create",
        "delete",
        "get",
        "list"
      ],
      "names": [],
      "why": "Deny ingress by default and admit only each app's serving port; remove an app's policy when it is deleted."
    },
    {
      "group": "core",
      "resources": [
        "events",
        "pods"
      ],
      "verbs": [
        "get",
        "list"
      ],
      "names": [],
      "why": "Explain a failed rollout (pod state and events) and find pods for logs; wait for pods to stop at teardown."
    },
    {
      "group": "core",
      "resources": [
        "pods/log"
      ],
      "verbs": [
        "get"
      ],
      "names": [],
      "why": "Show runtime logs in the dashboard."
    },
    {
      "group": "core",
      "resources": [
        "persistentvolumeclaims"
      ],
      "verbs": [
        "delete",
        "get",
        "list"
      ],
      "names": [],
      "why": "Teardown only: delete volume claims in the namespace so their volumes are released, and report which volume each one was bound to."
    },
    {
      "group": "apps",
      "resources": [
        "daemonsets",
        "statefulsets"
      ],
      "verbs": [
        "delete",
        "get",
        "list"
      ],
      "names": [],
      "why": "Teardown only: delete any workload left in the namespace."
    },
    {
      "group": "autoscaling",
      "resources": [
        "horizontalpodautoscalers"
      ],
      "verbs": [
        "delete",
        "get",
        "list"
      ],
      "names": [],
      "why": "Teardown only: delete autoscalers left in the namespace."
    },
    {
      "group": "batch",
      "resources": [
        "cronjobs",
        "jobs"
      ],
      "verbs": [
        "create",
        "delete",
        "get",
        "list"
      ],
      "names": [],
      "why": "Build images inside your cluster: a rootless BuildKit Job per build, read while it runs, removed afterwards; teardown also removes CronJobs and Jobs left in the namespace."
    },
    {
      "group": "core",
      "resources": [
        "serviceaccounts"
      ],
      "verbs": [
        "delete"
      ],
      "names": [
        "launchpad-deployer"
      ],
      "why": "Teardown only: revoke Launchpad's own access. Deleting the launchpad-deployer ServiceAccount also removes the Role, RoleBinding, token and pull secret it owns."
    },
    {
      "group": "metrics.k8s.io",
      "resources": [
        "pods"
      ],
      "verbs": [
        "get",
        "list"
      ],
      "names": [],
      "why": "Show CPU and memory of each app's pods in the dashboard when your cluster runs metrics-server."
    }
  ],
  "clusterRole": "launchpad-discovery",
  "discoveryRules": [
    {
      "group": "core",
      "resources": [
        "nodes"
      ],
      "verbs": [
        "get",
        "list"
      ],
      "names": [],
      "why": "Node count, Kubernetes version and capacity of the cluster."
    },
    {
      "group": "core",
      "resources": [
        "namespaces"
      ],
      "verbs": [
        "get",
        "list"
      ],
      "names": [],
      "why": "The namespaces that exist, so the inventory can say what else runs in the cluster."
    },
    {
      "group": "apps",
      "resources": [
        "daemonsets",
        "deployments",
        "statefulsets"
      ],
      "verbs": [
        "get",
        "list"
      ],
      "names": [],
      "why": "Workloads in every namespace: name, replicas, images and rollout status (environment variables are discarded)."
    },
    {
      "group": "core",
      "resources": [
        "services"
      ],
      "verbs": [
        "get",
        "list"
      ],
      "names": [],
      "why": "Services in every namespace, including LoadBalancer services and their addresses."
    },
    {
      "group": "networking.k8s.io",
      "resources": [
        "ingressclasses",
        "ingresses"
      ],
      "verbs": [
        "get",
        "list"
      ],
      "names": [],
      "why": "Ingresses and their hosts in every namespace, and the ingress classes installed."
    },
    {
      "group": "core",
      "resources": [
        "persistentvolumeclaims",
        "persistentvolumes"
      ],
      "verbs": [
        "get",
        "list"
      ],
      "names": [],
      "why": "Volumes and claims: size, storage class and what they are bound to."
    },
    {
      "group": "storage.k8s.io",
      "resources": [
        "storageclasses"
      ],
      "verbs": [
        "get",
        "list"
      ],
      "names": [],
      "why": "The storage classes available."
    }
  ],
  "discovery": [
    {
      "service": "cluster",
      "label": "Cluster (version, nodes)",
      "api": "kubernetes",
      "calls": [
        "GET /version",
        "GET /api/v1/nodes"
      ],
      "grant": "launchpad-discovery ClusterRole (nodes)",
      "discards": [
        "status.images",
        "metadata.annotations"
      ]
    },
    {
      "service": "namespaces",
      "label": "Namespaces",
      "api": "kubernetes",
      "calls": [
        "GET /api/v1/namespaces"
      ],
      "grant": "launchpad-discovery ClusterRole (namespaces)",
      "discards": [
        "metadata.annotations"
      ]
    },
    {
      "service": "workloads",
      "label": "Workloads",
      "api": "kubernetes",
      "calls": [
        "GET /apis/apps/v1/namespaces/{namespace}/deployments",
        "GET /apis/apps/v1/deployments (cluster-wide, optional)",
        "GET .../statefulsets",
        "GET .../daemonsets"
      ],
      "grant": "Role launchpad-deployer (own namespace); ClusterRole (cluster-wide)",
      "discards": [
        "spec.template.spec.containers.env",
        "spec.template.spec.volumes",
        "metadata.annotations"
      ]
    },
    {
      "service": "services_ingresses",
      "label": "Services and ingresses",
      "api": "kubernetes",
      "calls": [
        "GET /api/v1/namespaces/{namespace}/services",
        "GET /apis/networking.k8s.io/v1/namespaces/{namespace}/ingresses",
        "cluster-wide forms (optional)"
      ],
      "grant": "Role launchpad-deployer (own namespace); ClusterRole (cluster-wide)",
      "discards": [
        "metadata.annotations"
      ]
    },
    {
      "service": "volumes",
      "label": "Volumes",
      "api": "kubernetes",
      "calls": [
        "GET /api/v1/namespaces/{namespace}/persistentvolumeclaims",
        "GET /api/v1/persistentvolumes (optional)"
      ],
      "grant": "Role launchpad-deployer (own namespace); ClusterRole (cluster-wide)",
      "discards": [
        "metadata.annotations"
      ]
    }
  ],
  "cannot": [
    "Cannot touch any namespace except the one the script created, or create, list or delete namespaces.",
    "Cannot read, create or change Secrets through the Kubernetes API. A Deployment it creates could mount a Secret of that namespace, which is why the script insists on a new namespace that holds only Launchpad's objects.",
    "Cannot create or change Roles, RoleBindings, ClusterRoles or anything else that grants access. It can delete only its own ServiceAccount, by name, which removes its own access.",
    "Cannot exec into pods or port-forward. Without the optional --discovery ClusterRole it cannot read nodes, persistent volumes or anything outside its namespace; with it, it can list (never change) nodes, namespaces, workloads, services, ingresses, volumes and storage classes cluster-wide, and still no Secrets or ConfigMaps."
  ]
} as const;

export const GCP_POLICY = {
  "version": 8,
  "apis": [
    {
      "api": "artifactregistry.googleapis.com",
      "why": "Private image registry for your apps."
    },
    {
      "api": "cloudbuild.googleapis.com",
      "why": "Cloud Build: your app images build in your project, as launchpad-builder."
    },
    {
      "api": "cloudresourcemanager.googleapis.com",
      "why": "Read project metadata and apply the role bindings below."
    },
    {
      "api": "compute.googleapis.com",
      "why": "VPC network, subnets, Cloud NAT and load balancers."
    },
    {
      "api": "iam.googleapis.com",
      "why": "The two service accounts this script creates."
    },
    {
      "api": "iamcredentials.googleapis.com",
      "why": "Launchpad turns its short-lived federated token into a 1-hour token of launchpad-deployer (service account impersonation)."
    },
    {
      "api": "logging.googleapis.com",
      "why": "Runtime logs in the dashboard."
    },
    {
      "api": "monitoring.googleapis.com",
      "why": "Metrics in the dashboard."
    },
    {
      "api": "redis.googleapis.com",
      "why": "Memorystore for Redis databases."
    },
    {
      "api": "secretmanager.googleapis.com",
      "why": "Secret Manager: your databases' connection secrets (lp-* secrets only)."
    },
    {
      "api": "servicenetworking.googleapis.com",
      "why": "Private IP connectivity for Cloud SQL and Memorystore."
    },
    {
      "api": "sqladmin.googleapis.com",
      "why": "Cloud SQL for PostgreSQL and MySQL databases."
    },
    {
      "api": "storage.googleapis.com",
      "why": "The Terraform state bucket the script creates for Launchpad in your project."
    },
    {
      "api": "sts.googleapis.com",
      "why": "Security Token Service: exchanges Launchpad's signed token through your workload identity provider (keyless, no service account key)."
    }
  ],
  "deployerRoles": [
    {
      "role": "roles/artifactregistry.admin",
      "why": "Create the app image repository and push built images.",
      "computeTypes": []
    },
    {
      "role": "roles/cloudbuild.builds.editor",
      "why": "Start, watch and cancel the Cloud Build builds of your app images.",
      "computeTypes": []
    },
    {
      "role": "roles/cloudsql.admin",
      "why": "Create, resize and delete the Cloud SQL databases you add.",
      "computeTypes": []
    },
    {
      "role": "roles/compute.networkAdmin",
      "why": "Create the VPC, subnets, Cloud NAT, load balancers and static addresses. This role cannot change firewall rules.",
      "computeTypes": []
    },
    {
      "role": "roles/container.clusterViewer",
      "why": "Discovery: list the GKE clusters already in your project and read their version, node count and status. Read only; no cluster credentials.",
      "computeTypes": []
    },
    {
      "role": "roles/iam.workloadIdentityPoolViewer",
      "why": "Read the workload identity pool, so Launchpad can refuse a provider that trusts its issuer without pinning one infrastructure.",
      "computeTypes": []
    },
    {
      "role": "roles/logging.viewer",
      "why": "Read your apps' logs for the dashboard. Read only.",
      "computeTypes": []
    },
    {
      "role": "roles/monitoring.viewer",
      "why": "Read your apps' metrics for the dashboard. Read only.",
      "computeTypes": []
    },
    {
      "role": "roles/redis.admin",
      "why": "Create, resize and delete the Memorystore databases you add.",
      "computeTypes": []
    },
    {
      "role": "roles/run.viewer",
      "why": "Discovery: list the Cloud Run services already in your project and read their URL, revision and status. Read only.",
      "computeTypes": []
    },
    {
      "role": "roles/secretmanager.admin",
      "why": "Store each database's connection secret (lp-* secrets only, by IAM condition).",
      "computeTypes": []
    },
    {
      "role": "roles/servicenetworking.networksAdmin",
      "why": "Peer the VPC with Google services so databases get private IPs.",
      "computeTypes": []
    },
    {
      "role": "roles/container.admin",
      "why": "Create the GKE Autopilot cluster and deploy your apps into it.",
      "computeTypes": [
        "gke_autopilot"
      ]
    },
    {
      "role": "roles/run.admin",
      "why": "Create and update the Cloud Run services that run your apps.",
      "computeTypes": [
        "cloud_run"
      ]
    },
    {
      "role": "projects/PROJECT_ID/roles/launchpadGceDeployer",
      "why": "Custom role: create, start, stop and delete the Docker host VM, its boot disk and its one firewall rule. Bound with a condition, so it reaches only VMs, disks and firewall rules whose names start with lp-. No snapshots, images, project metadata or IAM changes.",
      "computeTypes": [
        "gce"
      ]
    }
  ],
  "runtimeRoles": [
    {
      "role": "roles/artifactregistry.reader",
      "why": "Pull your app images.",
      "computeTypes": []
    },
    {
      "role": "roles/cloudsql.client",
      "why": "Connect your apps to their Cloud SQL databases.",
      "computeTypes": []
    },
    {
      "role": "roles/logging.logWriter",
      "why": "Write your apps' logs.",
      "computeTypes": []
    },
    {
      "role": "roles/monitoring.metricWriter",
      "why": "Write your apps' metrics.",
      "computeTypes": []
    },
    {
      "role": "roles/secretmanager.secretAccessor",
      "why": "Your apps read their database connection secrets (lp-* secrets only, by IAM condition).",
      "computeTypes": []
    },
    {
      "role": "roles/container.defaultNodeServiceAccount",
      "why": "Autopilot nodes run as launchpad-runtime.",
      "computeTypes": [
        "gke_autopilot"
      ]
    }
  ],
  "actAsOnlyOn": "launchpad-runtime and launchpad-builder",
  "discovery": [
    {
      "service": "networks",
      "label": "VPC networks, subnetworks, firewalls, Cloud Routers and addresses",
      "api": "compute.googleapis.com",
      "calls": [
        "networks.list",
        "subnetworks.list",
        "firewalls.list",
        "routers.list",
        "addresses.list"
      ],
      "grant": "roles/compute.networkAdmin",
      "discards": []
    },
    {
      "service": "gke",
      "label": "GKE clusters",
      "api": "container.googleapis.com",
      "calls": [
        "projects.locations.clusters.list"
      ],
      "grant": "roles/container.clusterViewer",
      "discards": [
        "masterAuth"
      ]
    },
    {
      "service": "cloud_run",
      "label": "Cloud Run services",
      "api": "run.googleapis.com",
      "calls": [
        "projects.locations.services.list"
      ],
      "grant": "roles/run.viewer",
      "discards": [
        "template.containers.env",
        "template.volumes"
      ]
    },
    {
      "service": "cloud_sql",
      "label": "Cloud SQL instances",
      "api": "sqladmin.googleapis.com",
      "calls": [
        "instances.list"
      ],
      "grant": "roles/cloudsql.admin",
      "discards": [
        "serverCaCert",
        "settings.databaseFlags"
      ]
    },
    {
      "service": "memorystore",
      "label": "Memorystore for Redis",
      "api": "redis.googleapis.com",
      "calls": [
        "projects.locations.instances.list"
      ],
      "grant": "roles/redis.admin",
      "discards": [
        "authString"
      ]
    },
    {
      "service": "load_balancers",
      "label": "Load balancers",
      "api": "compute.googleapis.com",
      "calls": [
        "forwardingRules.aggregatedList",
        "globalForwardingRules.list"
      ],
      "grant": "roles/compute.networkAdmin",
      "discards": []
    }
  ],
  "cannot": [
    "Cannot grant itself or anyone else more access: no Project IAM Admin, Owner or Editor role.",
    "Cannot act as any service account except launchpad-runtime (your apps) and launchpad-builder (image builds).",
    "Cannot read your billing account, nor Cloud Storage data outside its own Terraform state and build source buckets. Secret Manager: only lp-* secrets, the ones Terraform creates for your databases (an IAM condition), though it can list secret names.",
    "Cannot touch other projects.",
    "Holds no key for your project: Launchpad reaches it only with a 5-minute token its OIDC issuer signs for one infrastructure, exchanged through your workload identity provider. Deleting that provider (or the pool) ends new access; a token already issued expires within the hour.",
    "On a Compute Engine (Docker host) infrastructure, reaches only VMs, disks and firewall rules whose names start with lp- (an IAM condition on a custom role). It cannot snapshot disks, create images, change project metadata or change IAM on any VM. Anything of yours named lp-* in the project is in reach, so a dedicated project is still the cleanest choice.",
    "Every Launchpad infrastructure in a project shares launchpad-deployer, which holds the grants of every compute type the project serves."
  ]
} as const;
// END GENERATED
