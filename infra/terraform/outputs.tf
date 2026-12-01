output "github_variables" {
  description = "Copied to GitHub Actions variables by scripts/github_setup.sh"
  value = {
    GCP_PROJECT_ID   = var.project_id
    GCP_REGION       = var.region
    IMAGE_REPO       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.images.repository_id}"
    DEPLOYER_SA      = google_service_account.deployer.email
    WIF_PROVIDER     = google_iam_workload_identity_pool_provider.github.name
    JOB_NAME         = google_cloud_run_v2_job.daily.name
    BUCKET           = local.bucket
    ACTUALS_TABLE    = "${local.table}.actuals"
    FORECASTS_TABLE  = "${local.table}.forecasts"
    QUARANTINE_TABLE = "${local.table}.quarantine"
  }
}
