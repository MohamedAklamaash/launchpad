locals {
  zone = "${var.region}-${var.zone_suffix}"
}

resource "google_compute_address" "host" {
  project = var.scope
  name    = "${var.name}-host"
  region  = var.region
  labels  = var.labels
}

resource "google_compute_firewall" "web" {
  project       = var.scope
  name          = "${var.name}-host-web"
  network       = var.network_id
  direction     = "INGRESS"
  source_ranges = ["0.0.0.0/0"]
  target_tags   = ["${var.name}-host"]

  allow {
    protocol = "tcp"
    ports    = ["80", "443"]
  }
}

resource "google_compute_instance" "host" {
  project                   = var.scope
  name                      = "${var.name}-host"
  zone                      = local.zone
  machine_type              = var.instance_size
  tags                      = ["${var.name}-host"]
  labels                    = var.labels
  allow_stopping_for_update = true

  boot_disk {
    initialize_params {
      image = "ubuntu-os-cloud/ubuntu-2404-lts-amd64"
      size  = 30
      type  = "pd-balanced"
    }
  }

  network_interface {
    subnetwork = var.subnet_id

    access_config {
      nat_ip = google_compute_address.host.address
    }
  }

  service_account {
    email  = var.workload_identity
    scopes = ["https://www.googleapis.com/auth/cloud-platform"]
  }

  shielded_instance_config {
    enable_secure_boot          = true
    enable_vtpm                 = true
    enable_integrity_monitoring = true
  }

  metadata = {
    enable-oslogin         = "TRUE"
    serial-port-enable     = "TRUE"
    block-project-ssh-keys = "TRUE"
    user-data              = templatefile("${path.module}/cloud-init.yaml.tftpl", { proxy_image = var.proxy_image })
  }
}
