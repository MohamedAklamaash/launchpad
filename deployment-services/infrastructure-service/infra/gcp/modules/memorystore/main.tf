locals {
  tiers = {
    BASIC_M1    = { tier = "BASIC", memory_size_gb = 1 }
    STANDARD_M1 = { tier = "STANDARD_HA", memory_size_gb = 1 }
  }
}

resource "google_redis_instance" "this" {
  project                 = var.scope
  name                    = var.name
  region                  = var.region
  tier                    = local.tiers[var.instance_class].tier
  memory_size_gb          = local.tiers[var.instance_class].memory_size_gb
  redis_version           = "REDIS_${replace(var.engine_version, ".", "_")}"
  authorized_network      = var.network_id
  connect_mode            = "PRIVATE_SERVICE_ACCESS"
  auth_enabled            = true
  transit_encryption_mode = "SERVER_AUTHENTICATION"
  labels                  = var.labels

  depends_on = [var.private_services_connection]
}

resource "google_secret_manager_secret" "credentials" {
  project   = var.scope
  secret_id = "${var.name}-credentials"
  labels    = var.labels

  replication {
    auto {}
  }
}

resource "google_secret_manager_secret_version" "credentials" {
  secret = google_secret_manager_secret.credentials.id
  secret_data = jsonencode({
    engine   = "redis"
    host     = google_redis_instance.this.host
    port     = google_redis_instance.this.port
    password = google_redis_instance.this.auth_string
    tls      = true
  })
}
