locals {
  apis = [
    "run.googleapis.com", "artifactregistry.googleapis.com", "bigquery.googleapis.com", "storage.googleapis.com",
    "cloudscheduler.googleapis.com", "logging.googleapis.com", "monitoring.googleapis.com", "iam.googleapis.com",
    "iamcredentials.googleapis.com", "sts.googleapis.com", "cloudresourcemanager.googleapis.com",
  ]
  bucket  = "${var.project_id}-pulsecast"
  dataset = "pulsecast"
  table   = "${var.project_id}.${local.dataset}"
}

resource "google_project_service" "apis" {
  for_each           = toset(local.apis)
  service            = each.value
  disable_on_destroy = false
}

# ---------------- storage ----------------
resource "google_artifact_registry_repository" "images" {
  location      = var.region
  repository_id = "pulsecast"
  format        = "DOCKER"
  depends_on    = [google_project_service.apis]
}

resource "google_storage_bucket" "reports" {
  name                        = local.bucket
  location                    = var.region
  uniform_bucket_level_access = true
  force_destroy               = true
  depends_on                  = [google_project_service.apis]
}

resource "google_bigquery_dataset" "main" {
  dataset_id                 = local.dataset
  location                   = "US"
  delete_contents_on_destroy = true
  depends_on                 = [google_project_service.apis]
}

resource "google_bigquery_table" "actuals" {
  dataset_id          = google_bigquery_dataset.main.dataset_id
  table_id            = "actuals"
  deletion_protection = false
  description         = "Daily emergency-department visits that passed the data-quality checks"
  schema = jsonencode([
    { name = "hospital", type = "STRING", mode = "REQUIRED" },
    { name = "date", type = "DATE", mode = "REQUIRED" },
    { name = "visits", type = "INTEGER", mode = "REQUIRED" },
    { name = "scenario", type = "STRING", mode = "NULLABLE" },
    { name = "ingested_at", type = "TIMESTAMP", mode = "NULLABLE" },
  ])
}

resource "google_bigquery_table" "forecasts" {
  dataset_id          = google_bigquery_dataset.main.dataset_id
  table_id            = "forecasts"
  deletion_protection = false
  schema = jsonencode([
    { name = "run_id", type = "STRING", mode = "REQUIRED" },
    { name = "made_at", type = "TIMESTAMP", mode = "REQUIRED" },
    { name = "origin_date", type = "DATE", mode = "REQUIRED" },
    { name = "target_date", type = "DATE", mode = "REQUIRED" },
    { name = "hospital", type = "STRING", mode = "REQUIRED" },
    { name = "horizon", type = "INTEGER", mode = "REQUIRED" },
    { name = "p10", type = "FLOAT", mode = "REQUIRED" },
    { name = "p50", type = "FLOAT", mode = "REQUIRED" },
    { name = "p90", type = "FLOAT", mode = "REQUIRED" },
    { name = "model_version", type = "STRING", mode = "NULLABLE" },
  ])
}

resource "google_bigquery_table" "quarantine" {
  dataset_id          = google_bigquery_dataset.main.dataset_id
  table_id            = "quarantine"
  deletion_protection = false
  description         = "Incoming records rejected by the data-quality checks, with the reason"
  schema = jsonencode([
    { name = "hospital", type = "STRING", mode = "NULLABLE" },
    { name = "date", type = "STRING", mode = "NULLABLE" },
    { name = "visits", type = "FLOAT", mode = "NULLABLE" },
    { name = "reason", type = "STRING", mode = "NULLABLE" },
    { name = "scenario", type = "STRING", mode = "NULLABLE" },
    { name = "ingested_at", type = "TIMESTAMP", mode = "NULLABLE" },
    { name = "run_id", type = "STRING", mode = "NULLABLE" },
  ])
}

# ---------------- service accounts ----------------
resource "google_service_account" "runtime" {
  account_id   = "pulsecast-runtime"
  display_name = "PulseCast daily pipeline"
  depends_on   = [google_project_service.apis]
}

resource "google_service_account" "deployer" {
  account_id   = "pulsecast-deployer"
  display_name = "PulseCast GitHub Actions"
  depends_on   = [google_project_service.apis]
}

resource "google_service_account" "scheduler" {
  account_id   = "pulsecast-scheduler"
  display_name = "Starts the PulseCast daily pipeline"
  depends_on   = [google_project_service.apis]
}

resource "google_bigquery_dataset_iam_member" "runtime" {
  dataset_id = google_bigquery_dataset.main.dataset_id
  role       = "roles/bigquery.dataEditor"
  member     = "serviceAccount:${google_service_account.runtime.email}"
}

resource "google_project_iam_member" "runtime" {
  for_each = toset(["roles/bigquery.jobUser", "roles/logging.logWriter"])
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.runtime.email}"
}

resource "google_storage_bucket_iam_member" "runtime" {
  bucket = google_storage_bucket.reports.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.runtime.email}"
}

# deployer: push images, update + run the job, read actuals for retraining, read reports
resource "google_project_iam_member" "deployer" {
  for_each = toset(["roles/run.admin", "roles/bigquery.jobUser", "roles/logging.viewer"])
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.deployer.email}"
}

resource "google_bigquery_dataset_iam_member" "deployer" {
  dataset_id = google_bigquery_dataset.main.dataset_id
  role       = "roles/bigquery.dataViewer"
  member     = "serviceAccount:${google_service_account.deployer.email}"
}

resource "google_storage_bucket_iam_member" "deployer" {
  bucket = google_storage_bucket.reports.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${google_service_account.deployer.email}"
}

resource "google_artifact_registry_repository_iam_member" "deployer" {
  location   = google_artifact_registry_repository.images.location
  repository = google_artifact_registry_repository.images.name
  role       = "roles/artifactregistry.writer"
  member     = "serviceAccount:${google_service_account.deployer.email}"
}

resource "google_service_account_iam_member" "deployer_acts_as_runtime" {
  service_account_id = google_service_account.runtime.name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${google_service_account.deployer.email}"
}

# ---------------- GitHub sign-in (Workload Identity Federation, no keys) ----------------
resource "google_iam_workload_identity_pool" "github" {
  workload_identity_pool_id = "github-pulsecast"
  display_name              = "GitHub Actions (PulseCast)"
  depends_on                = [google_project_service.apis]
}

resource "google_iam_workload_identity_pool_provider" "github" {
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = "github"
  display_name                       = "GitHub"
  attribute_mapping = {
    "google.subject"       = "assertion.sub"
    "attribute.repository" = "assertion.repository"
  }
  attribute_condition = "assertion.repository == '${var.github_repo}'"
  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
}

resource "google_service_account_iam_member" "github_impersonates_deployer" {
  service_account_id = google_service_account.deployer.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github.name}/attribute.repository/${var.github_repo}"
}

# ---------------- the daily pipeline: Cloud Run Job + schedule ----------------
# Created with a placeholder image; the Release workflow sets the real image.
resource "google_cloud_run_v2_job" "daily" {
  name                = "pulsecast-daily"
  location            = var.region
  deletion_protection = false

  template {
    task_count = 1
    template {
      service_account = google_service_account.runtime.email
      max_retries     = 1
      timeout         = "900s"
      containers {
        image = "us-docker.pkg.dev/cloudrun/container/job"
        env {
          name  = "ACTUALS_TABLE"
          value = "bigquery:${local.table}.actuals"
        }
        env {
          name  = "FORECASTS_TABLE"
          value = "bigquery:${local.table}.forecasts"
        }
        env {
          name  = "QUARANTINE_TABLE"
          value = "bigquery:${local.table}.quarantine"
        }
        env {
          name  = "REPORTS_URI"
          value = "gs://${local.bucket}/reports"
        }
        resources {
          limits = { cpu = "1", memory = "2Gi" }
        }
      }
    }
  }

  lifecycle {
    ignore_changes = [template[0].template[0].containers[0].image, client, client_version]
  }
  depends_on = [google_project_service.apis]
}

resource "google_cloud_run_v2_job_iam_member" "scheduler" {
  name     = google_cloud_run_v2_job.daily.name
  location = var.region
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.scheduler.email}"
}

resource "google_cloud_scheduler_job" "daily" {
  name      = "pulsecast-daily"
  region    = var.region
  schedule  = var.schedule
  time_zone = var.time_zone
  http_target {
    http_method = "POST"
    uri         = "https://run.googleapis.com/v2/projects/${var.project_id}/locations/${var.region}/jobs/${google_cloud_run_v2_job.daily.name}:run"
    oauth_token {
      service_account_email = google_service_account.scheduler.email
      scope                 = "https://www.googleapis.com/auth/cloud-platform"
    }
  }
  depends_on = [google_cloud_run_v2_job_iam_member.scheduler]
}

# ---------------- alerts ----------------
resource "google_monitoring_notification_channel" "email" {
  display_name = "PulseCast alerts"
  type         = "email"
  labels = {
    email_address = var.alert_email
  }
  depends_on = [google_project_service.apis]
}

resource "google_logging_metric" "forecast_alerts" {
  name   = "pulsecast_forecast_alerts"
  filter = "resource.type=\"cloud_run_job\" AND jsonPayload.message=\"pulsecast daily run\" AND severity=\"WARNING\""
  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"
  }
  depends_on = [google_project_service.apis]
}

resource "google_monitoring_alert_policy" "forecast" {
  display_name = "PulseCast: forecasts are off"
  combiner     = "OR"
  conditions {
    display_name = "Daily run raised an accuracy alert"
    condition_threshold {
      filter          = "metric.type=\"logging.googleapis.com/user/${google_logging_metric.forecast_alerts.name}\" AND resource.type=\"cloud_run_job\""
      comparison      = "COMPARISON_GT"
      threshold_value = 0
      duration        = "0s"
      aggregations {
        alignment_period   = "300s"
        per_series_aligner = "ALIGN_SUM"
      }
    }
  }
  documentation {
    content   = "Read gs://${local.bucket}/reports/daily/latest.md: it shows which hospitals are off and the likely cause."
    mime_type = "text/markdown"
  }
  notification_channels = [google_monitoring_notification_channel.email.name]
}

resource "google_logging_metric" "job_failures" {
  name   = "pulsecast_job_failures"
  filter = "resource.type=\"cloud_run_job\" AND resource.labels.job_name=\"pulsecast-daily\" AND severity>=ERROR"
  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"
  }
  depends_on = [google_project_service.apis]
}

resource "google_monitoring_alert_policy" "job_failed" {
  display_name = "PulseCast: daily pipeline errors"
  combiner     = "OR"
  conditions {
    display_name = "Errors logged by the daily job"
    condition_threshold {
      filter          = "metric.type=\"logging.googleapis.com/user/${google_logging_metric.job_failures.name}\" AND resource.type=\"cloud_run_job\""
      comparison      = "COMPARISON_GT"
      threshold_value = 0
      duration        = "0s"
      aggregations {
        alignment_period   = "300s"
        per_series_aligner = "ALIGN_SUM"
      }
    }
  }
  notification_channels = [google_monitoring_notification_channel.email.name]
}
