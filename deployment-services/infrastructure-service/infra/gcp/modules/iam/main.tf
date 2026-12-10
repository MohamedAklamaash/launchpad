data "google_service_account" "runtime" {
  project    = var.scope
  account_id = var.runtime_account_id
}
