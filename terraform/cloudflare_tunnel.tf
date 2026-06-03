# ── Cloudflare Tunnel (fully automated) ────────────────────────────────────────
# Creates tunnel → configures ingress (vlog.domain → dozzle:9999) → DNS CNAME
# If cloudflare_api_token is empty, all resources are skipped.

terraform {
  required_providers {
    cloudflare = {
      source  = "cloudflare/cloudflare"
      version = "~> 4.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.0"
    }
    null = {
      source  = "hashicorp/null"
      version = "~> 3.0"
    }
  }
}

provider "cloudflare" {
  api_token = var.cloudflare_api_token != "" ? var.cloudflare_api_token : "placeholder-will-not-be-used"
}

locals {
  cf_enabled   = var.enable_cloudflare_tunnel && var.cloudflare_api_token != ""
  tunnel_token = local.cf_enabled ? cloudflare_zero_trust_tunnel_cloudflared.vlog[0].tunnel_token : "skip"
}

# ── Tunnel Secret ─────────────────────────────────────────────────────────────

resource "random_id" "tunnel_secret" {
  count       = local.cf_enabled ? 1 : 0
  byte_length = 32
}

# ── Tunnel ────────────────────────────────────────────────────────────────────

resource "cloudflare_zero_trust_tunnel_cloudflared" "vlog" {
  count      = local.cf_enabled ? 1 : 0
  account_id = var.cloudflare_account_id
  name       = "${var.function_name}-tunnel"
  secret     = local.cf_enabled ? random_id.tunnel_secret[0].b64_std : ""
}

# ── Tunnel Config (ingress rules) ─────────────────────────────────────────────

resource "cloudflare_zero_trust_tunnel_cloudflared_config" "vlog" {
  count      = local.cf_enabled ? 1 : 0
  account_id = var.cloudflare_account_id
  tunnel_id  = cloudflare_zero_trust_tunnel_cloudflared.vlog[0].id

  config {
    ingress_rule {
      hostname = "vlog.${var.cloudflare_domain}"
      service  = "http://localhost:9999"
    }
    ingress_rule {
      service = "http_status:404"
    }
  }
}

# ── DNS Record ────────────────────────────────────────────────────────────────

resource "cloudflare_record" "vlog_tunnel" {
  count   = local.cf_enabled && var.cloudflare_zone_id != "" ? 1 : 0
  zone_id = var.cloudflare_zone_id
  name    = "vlog"
  content = "${cloudflare_zero_trust_tunnel_cloudflared.vlog[0].id}.cfargotunnel.com"
  type    = "CNAME"
  proxied = true
  comment = "Managed by Terraform - ${var.function_name}"
}

# ── Output ────────────────────────────────────────────────────────────────────

output "cloudflare_tunnel_token" {
  value     = local.cf_enabled ? cloudflare_zero_trust_tunnel_cloudflared.vlog[0].tunnel_token : ""
  sensitive = true
}

output "cloudflare_tunnel_id" {
  value     = local.cf_enabled ? cloudflare_zero_trust_tunnel_cloudflared.vlog[0].id : ""
  sensitive = true
}

output "dozzle_url" {
  value     = local.cf_enabled ? "https://vlog.${var.cloudflare_domain}" : ""
  sensitive = true
}
