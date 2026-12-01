variable "project_id" {
  description = "Google Cloud project ID"
  type        = string
}

variable "region" {
  type    = string
  default = "us-east1"
}

variable "github_repo" {
  description = "GitHub repository allowed to deploy, exactly owner/name (case-sensitive)"
  type        = string
}

variable "alert_email" {
  description = "Email address for alerts"
  type        = string
}

variable "schedule" {
  description = "When the daily pipeline runs (cron, in time_zone)"
  type        = string
  default     = "0 6 * * *"
}

variable "time_zone" {
  type    = string
  default = "America/New_York"
}
