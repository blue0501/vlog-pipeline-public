# ── Vlog Pipeline — Alicloud Lightweight Server ───────────────────────────────
# Server details are supplied through Terraform variables.
# Flow: CI packages code → SCP zip → server builds image with China mirrors

terraform {
  required_version = ">= 1.5.0"

  backend "s3" {
    # Configured via -backend-config in CI
  }
}

# ── Provision (one-time: cloudflared only) ────────────────────────────────────

resource "null_resource" "provision" {
  triggers = {
    instance_ip = var.instance_ip
  }

  provisioner "remote-exec" {
    inline = [
      "set -e",
      "echo '=== Provisioning vlog-pipeline server ==='",
      "cloudflared --version && echo 'cloudflared already installed' || (yum install -y yum-utils && yum-config-manager --add-repo https://pkg.cloudflare.com/cloudflared-ascii.repo && yum install -y cloudflared)",
      "${local.cf_enabled ? "cloudflared service install ${local.tunnel_token} || true" : "echo 'Cloudflare tunnel disabled'"}",
      "echo '=== Provision complete ==='",
    ]

    connection {
      type        = "ssh"
      user        = "root"
      private_key = var.ssh_private_key
      host        = var.instance_ip
    }
  }
}

# ── Deploy (every push) ──────────────────────────────────────────────────────

resource "null_resource" "deploy" {
  depends_on = [null_resource.provision]

  triggers = {
    always_run = timestamp()
  }

  # 1. SCP deploy.zip to server (~1MB code, not 400MB image)
  provisioner "file" {
    source      = var.deployment_zip_path
    destination = "/root/deploy.zip"

    connection {
      type        = "ssh"
      user        = "root"
      private_key = var.ssh_private_key
      host        = var.instance_ip
    }
  }

  # 2. Unpack, install secrets, build, start (no sensitive TF vars → logs visible)
  provisioner "remote-exec" {
    inline = [
      "set -e",
      "echo '=== Deploying vlog-pipeline ==='",

      # Unpack (clean app/ first so deleted files don't linger)
      "mkdir -p /root/vlog-pipeline",
      "rm -rf /root/vlog-pipeline/app /root/vlog-pipeline/Dockerfile /root/vlog-pipeline/requirements.txt /root/vlog-pipeline/docker-compose.yml",
      "cd /root/vlog-pipeline && unzip -o /root/deploy.zip",
      "rm -f /root/deploy.zip",

      # Install secrets from zip (CI packed .env and .dreamina_cli/)
      "mv /root/vlog-pipeline/.env /root/vlog-pipeline/.env.new 2>/dev/null && chmod 600 /root/vlog-pipeline/.env.new && mv /root/vlog-pipeline/.env.new /root/vlog-pipeline/.env || true",
      "mkdir -p /root/.dreamina_cli && mv /root/vlog-pipeline/.dreamina_cli/credential.json /root/.dreamina_cli/credential.json 2>/dev/null && chmod 600 /root/.dreamina_cli/credential.json || true",
      "rm -rf /root/vlog-pipeline/.dreamina_cli",

      # Check if app code changed
      "NEW_CS=$(cat /root/vlog-pipeline/vlog-pipeline.checksum 2>/dev/null || echo ''); OLD_CS=$(cat /opt/vlog-pipeline/image.checksum 2>/dev/null || echo 'none'); if [ \"$NEW_CS\" != \"$OLD_CS\" ]; then touch /tmp/vlog_need_reload; echo \"App changed: $OLD_CS -> $NEW_CS\"; elif ! docker image inspect vlog-pipeline:latest > /dev/null 2>&1; then touch /tmp/vlog_need_reload; echo 'Image missing, forcing rebuild'; else echo 'App unchanged, skipping rebuild'; fi",

      # Build image on server only if changed
      "if [ -f /tmp/vlog_need_reload ]; then cd /root/vlog-pipeline && docker compose down --remove-orphans || true; fi",
      "if [ -f /tmp/vlog_need_reload ]; then cd /root/vlog-pipeline && docker compose build; fi",
      "if [ -f /tmp/vlog_need_reload ]; then mkdir -p /opt/vlog-pipeline && cp /root/vlog-pipeline/vlog-pipeline.checksum /opt/vlog-pipeline/image.checksum; fi",
      "rm -f /tmp/vlog_need_reload",

      # Docker compose up
      "cd /root/vlog-pipeline && docker compose up -d",

      # Clean up
      "docker image prune -f 2>/dev/null || true",
      "docker builder prune --keep-storage 1GB -f 2>/dev/null || true",

      "echo '=== Deploy complete ==='",
    ]

    connection {
      type        = "ssh"
      user        = "root"
      private_key = var.ssh_private_key
      host        = var.instance_ip
      timeout     = "10m"
    }
  }
}

# ── Outputs ───────────────────────────────────────────────────────────────────

output "server_ip" {
  value = var.instance_ip
}

output "ssh_command" {
  value = var.instance_ip != "" ? "ssh root@${var.instance_ip}" : ""
}
