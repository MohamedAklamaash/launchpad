locals {
  versions = {
    postgres = "POSTGRES_${replace(var.engine_version, ".", "_")}"
    mysql    = "MYSQL_${replace(var.engine_version, ".", "_")}"
  }
  ports = {
    postgres = 5432
    mysql    = 3306
  }
}

resource "random_password" "admin" {
  length  = 32
  special = false
}

resource "google_sql_database_instance" "this" {
  project             = var.scope
  name                = var.name
  region              = var.region
  database_version    = local.versions[var.engine]
  deletion_protection = var.deletion_protection

  settings {
    tier        = var.instance_class
    disk_size   = var.storage_gb
    user_labels = var.labels

    ip_configuration {
      ipv4_enabled    = false
      private_network = var.network_id
    }

    backup_configuration {
      enabled = true
    }
  }

  depends_on = [var.private_services_connection]
}

resource "google_sql_database" "this" {
  project  = var.scope
  name     = var.db_name
  instance = google_sql_database_instance.this.name
}

resource "google_sql_user" "admin" {
  project  = var.scope
  name     = "launchpad"
  instance = google_sql_database_instance.this.name
  password = random_password.admin.result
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
    engine   = var.engine
    host     = google_sql_database_instance.this.private_ip_address
    port     = local.ports[var.engine]
    username = google_sql_user.admin.name
    password = random_password.admin.result
    dbname   = var.db_name
  })
}
