# ── Alicloud ──────────────────────────────────────────────────────────────────

variable "alicloud_access_key" {
  description = "Alicloud access key ID"
  type        = string
  sensitive   = true
}

variable "alicloud_secret_key" {
  description = "Alicloud access key secret"
  type        = string
  sensitive   = true
}

variable "function_name" {
  description = "Project name used for resource naming"
  type        = string
  default     = "vlog-pipeline"
}

# ── SSH ───────────────────────────────────────────────────────────────────────

variable "ssh_private_key" {
  description = "SSH private key for provisioning"
  type        = string
  sensitive   = true
}

variable "instance_ip" {
  description = "Alicloud lightweight server public IP (already purchased)"
  type        = string
  default     = ""
}

# ── Deploy Artifact ──────────────────────────────────────────────────────────

variable "deployment_zip_path" {
  description = "Path to deploy.zip (built in CI)"
  type        = string
}

# ── Credentials (packed into deploy.zip by CI, not passed as TF vars) ────────
# All API keys are written to .env and .dreamina_cli/ during CI packaging.
# This keeps the remote-exec provisioner free of sensitive vars → visible logs.

# ── Cloudflare Tunnel ────────────────────────────────────────────────────────

variable "enable_cloudflare_tunnel" {
  description = "Enable Cloudflare tunnel for Dozzle access"
  type        = bool
  default     = true
}

variable "cloudflare_api_token" {
  description = "Cloudflare API token (Account:Tunnel:Edit + Zone:DNS:Edit)"
  type        = string
  sensitive   = true
  default     = ""
}

variable "cloudflare_account_id" {
  description = "Cloudflare account ID"
  type        = string
  default     = ""
}

variable "cloudflare_zone_id" {
  description = "Cloudflare zone ID for DNS records"
  type        = string
  default     = ""
}

variable "cloudflare_domain" {
  description = "Domain for tunnel hostnames"
  type        = string
  default     = "example.com"
}
