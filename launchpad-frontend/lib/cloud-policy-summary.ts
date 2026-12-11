// What the GCP and Azure onboarding scripts grant Launchpad, for the /security page.
// Generated from the policy data by cloud_policy_generate.py --write; CI fails if it drifts.
// BEGIN GENERATED: cloud-policy-summary — source: deployment-services/infrastructure-service/api/cloud_providers/{azure,byo,gcp}/policy.json
export const AZURE_POLICY = {
  "version": 2,
  "scope": "one resource group",
  "actions": [
    {
      "action": "Microsoft.Resources/subscriptions/resourceGroups/read",
      "why": "Read the resource group itself.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.Resources/deployments/*",
      "why": "Run the ARM deployments that create resources in this resource group.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.Network/virtualNetworks/*",
      "why": "Create the virtual network and subnets.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.Network/networkSecurityGroups/*",
      "why": "Network security groups for those subnets.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.Network/publicIPAddresses/*",
      "why": "The public IP your apps are reached on.",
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
      "action": "Microsoft.ContainerRegistry/registries/*",
      "why": "Private image registry for your apps.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.ManagedIdentity/userAssignedIdentities/*",
      "why": "The managed identity your apps run as.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.OperationalInsights/workspaces/*",
      "why": "Log Analytics workspace for runtime logs.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.Insights/diagnosticSettings/*",
      "why": "Send resource logs to that workspace.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.Insights/metrics/read",
      "why": "Read your apps' metrics. Read only.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.Insights/metricDefinitions/read",
      "why": "List the metrics available. Read only.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.DBforPostgreSQL/flexibleServers/*",
      "why": "Azure Database for PostgreSQL servers you add.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.DBforMySQL/flexibleServers/*",
      "why": "Azure Database for MySQL servers you add.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.Cache/redis/*",
      "why": "Azure Cache for Redis instances you add.",
      "computeTypes": []
    },
    {
      "action": "Microsoft.CostManagement/*/read",
      "why": "Show this resource group's cost in the dashboard. Read only.",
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
  "cannot": [
    "Cannot reach anything outside the one resource group you connect.",
    "Cannot assign roles or change access: the role has no Microsoft.Authorization action.",
    "Cannot read Key Vault secrets or storage account data.",
    "Cannot make subscription-level changes.",
    "Through Launchpad's own Azure app (consent), stores no secret for your tenant and only works in a resource group tagged for that infrastructure. Older connections hold one client secret, created by the script, sealed at rest (AES-256-GCM) and replaced every time you re-run the script."
  ]
} as const;

export const BYO_POLICY = {
  "version": 1,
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
        "patch"
      ],
      "why": "Run each app as a Deployment, roll it out, roll it back and delete it."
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
        "patch"
      ],
      "why": "The routing sidecar's config and the Service in front of each app."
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
        "patch"
      ],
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
        "get"
      ],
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
      "why": "Explain a failed rollout (pod state and events) and find pods for logs."
    },
    {
      "group": "core",
      "resources": [
        "pods/log"
      ],
      "verbs": [
        "get"
      ],
      "why": "Show runtime logs in the dashboard."
    }
  ],
  "cannot": [
    "Cannot touch any namespace except the one the script created, or create, list or delete namespaces.",
    "Cannot read, create or change Secrets through the Kubernetes API. A Deployment it creates could mount a Secret of that namespace, which is why the script insists on a new namespace that holds only Launchpad's objects.",
    "Cannot create Roles, RoleBindings, ClusterRoles or anything else that grants access.",
    "Cannot exec into pods, port-forward, or read nodes, persistent volumes or cluster-wide resources."
  ]
} as const;

export const GCP_POLICY = {
  "version": 2,
  "apis": [
    {
      "api": "artifactregistry.googleapis.com",
      "why": "Private image registry for your apps."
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
      "api": "servicenetworking.googleapis.com",
      "why": "Private IP connectivity for Cloud SQL and Memorystore."
    },
    {
      "api": "sqladmin.googleapis.com",
      "why": "Cloud SQL for PostgreSQL and MySQL databases."
    }
  ],
  "deployerRoles": [
    {
      "role": "roles/artifactregistry.admin",
      "why": "Create the app image repository and push built images.",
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
      "role": "roles/compute.instanceAdmin.v1",
      "why": "Create the Docker host VM and its boot disk. Project-wide: it covers every VM and disk in the project.",
      "computeTypes": [
        "gce"
      ]
    },
    {
      "role": "roles/compute.securityAdmin",
      "why": "Create the one firewall rule that opens ports 80 and 443 to the VM. Project-wide: it covers every firewall rule in the project.",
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
      "role": "roles/container.defaultNodeServiceAccount",
      "why": "Autopilot nodes run as launchpad-runtime.",
      "computeTypes": [
        "gke_autopilot"
      ]
    }
  ],
  "actAsOnlyOn": "launchpad-runtime",
  "cannot": [
    "Cannot grant itself or anyone else more access, except on a Compute Engine (Docker host) infrastructure (last line): no Project IAM Admin, Owner or Editor role.",
    "Cannot act as any service account except launchpad-runtime, except on a Compute Engine (Docker host) infrastructure (last line).",
    "Cannot read Secret Manager secrets, Cloud Storage data or your billing account, except on a Compute Engine (Docker host) infrastructure (last line).",
    "Cannot touch other projects.",
    "Holds no credential for your project yet, so Launchpad cannot act in it until keyless access ships.",
    "On a Compute Engine (Docker host) infrastructure the granted roles reach the whole project: roles/compute.instanceAdmin.v1 and roles/compute.securityAdmin cover every VM, disk and firewall rule in the project. That is enough to read any disk, to run code on any VM and so act as its service account, and to share disk images and snapshots. Launchpad itself creates one VM, its disk and one firewall rule for ports 80 and 443. Give a Compute Engine infrastructure its own project."
  ]
} as const;
// END GENERATED
