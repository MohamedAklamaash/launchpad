locals {
  location = "projects/${var.scope}/locations/${var.region}"
}

data "google_compute_subnetwork" "egress" {
  self_link = var.subnet_id
}
