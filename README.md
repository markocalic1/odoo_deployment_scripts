
# Odoo Deployment & Installation Scripts (Professional CI/CD)

This repository provides a complete automation system for installing, configuring, and deploying Odoo 19+ on Linux servers **without Docker**, including:

- Production-ready installation scripts  
- Automated Nginx + SSL setup  
- Cloudflare DNS integration  
- Full CI/CD deploy pipeline via GitHub Actions  
- Backup & rollback mechanisms  
- Multi-instance environment support  

Everything is built for professional Odoo consultants and teams who want **clean, repeatable, and safe deployments**.

---

# ✅ Quick Start (After Cloning This Repo)

```
git clone https://github.com/markocalic/odoo_deployment_scripts.git
cd odoo_deployment_scripts
```

Optional (recommended):
```
chmod +x odooctl.sh
sudo ./odooctl-link.sh
```

If you want autocomplete:
```
echo 'source /path/to/odoo_deployment_scripts/odooctl-completion.bash' >> ~/.bashrc
source ~/.bashrc
```

Then run:
```
odooctl --help
```

### Examples (odooctl)
```
odooctl deploy staging19
odooctl git-update staging19
odooctl git-update staging19 update -all
odooctl modules staging19 sale,stock,account
odooctl remove staging19 --dry-run
odooctl backup-restore 19
```

---

# 📦 Included Scripts

| Script | Purpose |
|--------|---------|
| `odoo_install.sh` | Full automated installation of Odoo 19+ on a fresh server |
| `install_nginx_ssl.sh` | Nginx reverse proxy + SSL certificate installer |
| `cloudflare_dns.sh` | Auto-create DNS A-records via Cloudflare API |
| `deploy_odoo.sh` | Zero-downtime deploy script with backup & rollback |
| `ssh_key_create.sh` | Generates SSH keys used for GitHub Actions deployment |
| `odoo-sync.sh` | Sync prod → staging (DB + filestore) |
| `odoo-backup-restore.sh` | Simple wrapper to run `odoo-sync.sh` with minimal args |
| `odoo-update-modules.sh` | Update modules on local DB via odoo-bin |
| `odoo-git-update.sh` | Git update with backup, stash, checks, and optional module update |
| `odoo-sync-env-create.sh` | Create prod/staging env files for backup-restore sync |
| `odoo-remove-instance.sh` | Remove one Odoo instance (service/config/env, optional DB/home/users) |
| `odooctl.sh` | Unified CLI entrypoint for daily operations |
| `odooctl-link.sh` | Create a global `odooctl` symlink in `/usr/local/bin` |
| `odooctl-completion.bash` | Bash autocomplete for `odooctl` |
| `docs.html` | Shareable HTML quick docs |
| `README.md` | Documentation |

---

# 🟥 1. Odoo Installation Script (`odoo_install.sh`)

The installer handles:

### ✅ Full Odoo installation
- Python3, pip, venv, build tools  
- PostgreSQL user autoconfiguration  
- Virtual environment creation  
- Installation of Odoo + custom addons  
- Requirements installation  
- System user creation  
- Systemd service creation  
- Log directory creation  

### ✅ Optional components
- `wkhtmltopdf` installation (patched Qt version)  
- Custom modules repository cloning  
- Environment validation  
- Safe re-run protections  
- Log rotation setup  

### 🧠 Instance-Agnostic Design
You can install multiple independent Odoo instances on the same server:

```
/opt/odoo19
/opt/odoo19-staging
/opt/odoo20
```

Each instance gets its own:
- user  
- virtualenv  
- config  
- service  
- logs  

### ▶️ Installation Example

```
sudo bash odoo_install.sh
```

The script will interactively ask:

- Odoo user  
- installation path  
- git repo URL (SSH or HTTPS, optional)  
- branch  
- PostgreSQL user  
- Odoo version  
- Systemd service name  
- Port  
- Whether to install wkhtmltopdf  

If you provide an SSH repository URL, the installer first tries `git` as the target Odoo system user. When the installer itself is run as `root`, it now falls back to `root`'s git credentials for the custom addons repository and then restores ownership to the Odoo user. For public repositories, prefer an HTTPS URL such as `https://github.com/owner/repo.git`.

### 🔧 Log Rotation

Automatically creates:

```
/etc/logrotate.d/odoo
```

Contents:

```
/opt/odoo/log/*.log {
    daily
    rotate 14
    compress
    missingok
    notifempty
    copytruncate
}
```

---

# 🟦 2. Nginx + SSL Installer (`install_nginx_ssl.sh`)

This script:

### ✅ Auto-detects:
- Odoo systemd service  
- Odoo config file  
- http_port  
- longpolling_port  

### ✅ Creates:
- Nginx reverse proxy configuration  
- HTTP → HTTPS redirect  
- Longpolling upstream  
- Static assets caching  
- gzip support  

### ✅ Automatically installs SSL using Let's Encrypt

```
bash install_nginx_ssl.sh
```

---

# 🟧 3. Cloudflare DNS Auto-Creator (`cloudflare_dns.sh`)

Automatically:

- Loads Cloudflare API token  
- Saves token to `/etc/cloudflare/api_token`  
- Validates zone  
- Checks if DNS record exists  
- Creates A-record if missing  

Usage:

```
./cloudflare_dns.sh staging.example.com
```

---

# 🟩 4. Zero-Downtime Deploy Script (`deploy_odoo.sh`)

This is the core deployment engine.

### 🚀 Features
- Pull latest code from Git  
- Backup database  
- Backup current code  
- Install updated Python dependencies  
- Restart Odoo  
- Health check `/web/login`  
- Auto rollback on failure  
- Instance-based `.env` configs  
- Deploy logs stored per environment  

### ▶️ Usage

```
bash deploy_odoo.sh staging19
bash deploy_odoo.sh prod19
```

---

# 🟫 4.1 Unified CLI (`odooctl.sh`)

Use this as the **single entrypoint** for daily operations.

### ▶️ Examples

```
./odooctl.sh deploy staging19
./odooctl.sh git-update staging19 update -all
./odooctl.sh modules staging19 sale,stock,account
./odooctl.sh backup-restore 19
./odooctl.sh backup-restore-env 19
./odooctl.sh describe deploy
```

### 🔎 What does a command do?
Use `describe` to see what a command does and which config/env files it reads:

```
./odooctl.sh describe git-update
```

---

# 🟩 Daily Usage (Quick Guide)

### 1) Safe deploy (recommended)
```
./odooctl.sh deploy <instance>
```
Does: DB + code backup → git reset to origin/<branch> → pip install → restart → health check → auto‑rollback on failure.

### 2) Git update + optional module update
```
./odooctl.sh git-update <instance>
./odooctl.sh git-update <instance> update -all
./odooctl.sh git-update <instance> update sale,stock,account
```

### 3) Update modules only
```
./odooctl.sh modules <instance> sale,stock,account
```

### 4) Backup/restore prod -> staging
```
./odooctl.sh backup-restore <suffix>
```

### 5) Remove old instance safely (dry-run first)
```
./odooctl.sh remove <instance> --dry-run
./odooctl.sh remove <instance> --drop-db --delete-home --yes
```

### 6) Need help fast
```
./odooctl.sh --help
./odooctl.sh describe deploy
```

---

# 🟦 Run Without `./odooctl.sh`

Use a PATH shortcut so you can run `odooctl` directly.

### ▶️ System-wide (recommended)
```
sudo ln -sf /path/to/odoo_deployment_scripts/odooctl.sh /usr/local/bin/odooctl
```

### ▶️ User-only
```
mkdir -p ~/bin
ln -sf /path/to/odoo_deployment_scripts/odooctl.sh ~/bin/odooctl
echo 'export PATH="$HOME/bin:$PATH"' >> ~/.bashrc
source ~/.bashrc
```

Then run:
```
odooctl deploy <instance>
```

---

# 🟦 7. Bash Autocomplete (`odooctl-completion.bash`)

Enable tab-completion for `odooctl` commands and instance names.

### ▶️ Install (per-user)

```
echo 'source /path/to/odoo_deployment_scripts/odooctl-completion.bash' >> ~/.bashrc
source ~/.bashrc
```

### ▶️ Install (system-wide)

```
sudo cp /path/to/odoo_deployment_scripts/odooctl-completion.bash /etc/bash_completion.d/odooctl
```

---

# 🟨 6. Backup/Restore Env Helper (`odoo-sync-env-create.sh`)

Generate the `prod<suffix>.env` and `staging<suffix>.env` files used by
`odoo-backup-restore.sh` (and `./odooctl.sh backup-restore`).

### ▶️ Usage

```
sudo bash odoo-sync-env-create.sh 19
sudo bash odoo-sync-env-create.sh 19 --with-sync-env
```

### Master Passwords
You can set master passwords in:
- `/etc/odoo_deploy/odoo-sync.env` (recommended), or
- `prod*.env` / `staging*.env` using `MASTER_PASS` or `ODOO_MASTER_PASS`

### Database Passwords (non-interactive pg_dump)
If your DB user requires a password, add one of these keys to the instance env:
- `DB_PASSWORD`, or
- `DB_PASS`

If those keys are missing, `deploy_odoo.sh` and `odoo-git-update.sh` also fall back to
`db_password` from the Odoo config referenced by the systemd service.

### Custom Repo Path (REPO_DIR)
If your git repo is not in `$OE_HOME/src`, set:
```
REPO_DIR=/opt/odoo/src/your_repo
```
This is used by deploy and git-update scripts.

### Git submoduli

`deploy`, `git-update` i `mini-deploy` poravnavaju submodule na commitove
glavnog repozitorija prije restarta. Uz skripte prenijeti `odoo-git-common.sh`.
`deploy` i `git-update` poravnavaju submodule i pri povratku prethodnog commita.
Lokalne izmjene unutar submodula zaustavljaju postupak. `addons_path`, prva
instalacija modula i Python ovisnosti konfiguriraju se za konkretnu instancu.
Git povratak ne vraća stanje baze ni konfiguraciju.

### Repo Permissions Auto-Fix
By default, when run as root, deploy/git-update prepare the entire checkout for
`OE_USER`, including nested addon and migration directories, before changing Git
state. Symlinks are not followed when changing ownership:
```
FIX_REPO_PERMS=true
```
Set `FIX_REPO_PERMS=false` to disable auto-fix. The configured user must then
already have the required permissions; root credential fallback is disabled.

### Git Credentials During Deploy
`deploy_odoo.sh` and `odoo-git-update.sh` run Git as `OE_USER`. Only a failed
`fetch` may use root credentials when ownership repair is enabled. Ownership is
restored afterwards. Worktree operations are never retried as root, including
after partial failure. `git-update` fast-forwards the fetched `origin/<branch>`
with `merge --ff-only`; divergent history stops the deployment.

`git-update` checks tracked Python files, including initialized submodules, in
memory. It creates no `__pycache__` directories and ignores untracked local
scripts. Syntax errors stop the update before the service is restarted.

A configured instance needs one command, for example:
```bash
sudo odooctl git-update prod19 update zez_crm,zez_project_flow
```
This performs the configured backup, Git update, syntax check, selected module
upgrade and service restart. No manual cache-directory or ownership preparation
is required.

### Odoo Ports for Sync (optional)
`odoo-sync.sh` uses:
- `PROD_ODOO_PORT` (default 8069) for production HTTP backup
- `STAGING_ODOO_PORT` (default 8069) for staging drop/restore

### Odoo HTTP Backup (BACKUP_METHOD=odoo/auto)
When using Odoo HTTP backup, set one of:
- `MASTER_PASS`, or
- `ODOO_MASTER_PASS`
in the instance env so deploy/git-update can call `/web/database/backup`.

---

# 🟪 5. SSH Key Generator (`ssh_key_create.sh`)

Creates an SSH deploy key pair:

```
ssh_key_create.sh
```

Output:

```
id_ed25519
id_ed25519.pub
```

You upload `id_ed25519.pub` into GitHub Deploy Keys  
and store private key in GitHub Actions Secret:

```
SSH_PRIVATE_KEY
```

---

# 🔥 6. GitHub Actions CI/CD Setup

---

# 🟫 7. Production → Staging Sync (`odoo-sync.sh`)

This script can sync production DB + filestore to staging using:
- `pg_dump` (fast, default), or
- Odoo Web Backup endpoint (zip).

### ✅ Recommended simple usage (no long args)

Use the wrapper `odoo-backup-restore.sh` and store secrets in a separate file:

Create `/etc/odoo_deploy/odoo-sync.env` (chmod 600):
```
PROD_HOST="23.88.117.155"
PROD_SSH_USER="root"
BACKUP_METHOD="odoo"   # or "pg"
RESTORE_METHOD="odoo"  # or "pg"
DROP_METHOD="auto"     # auto | odoo | pg
NO_FILESTORE="false"
RUN_NEUTRALIZE="true"

# Master passwords (optional, avoids prompt)
PROD_MASTER_PASS="your_production_master_password"
STAGING_MASTER_PASS="your_staging_master_password"
```

Then run:
```
sudo bash odoo-backup-restore.sh 19
```

### ✅ Direct usage (full control)
```
sudo bash odoo-sync.sh \
  --prod-env /etc/odoo_deploy/prod19.env \
  --staging-env /etc/odoo_deploy/staging19.env \
  --prod-host 23.88.117.155 \
  --prod-ssh root \
  --backup-method odoo \
  --method odoo \
  --drop-method auto
```

### ⚠ Notes
- If `--method odoo` is used, Odoo service on staging must be running.
- If DB is locked, the script will stop the service and terminate sessions before drop.
- If restore fails, check Odoo logs: `journalctl -u odoo -n 200`.

### ✅ Optional neutralization after restore

If `RUN_NEUTRALIZE="true"` is set, `odoo-sync.sh` will stop staging Odoo after restore, run Odoo's built-in CLI neutralization, optionally update `web.base.url`, and then start Odoo again.

Useful variables in `/etc/odoo_deploy/staging19.env`:
```
STAGING_BASE_URL="https://greenpork-stage.example.com"
```

You can also run it manually:
```
./odooctl.sh neutralize staging19
```

Equivalent low-level command:
```
/path/to/odoo-bin neutralize -c /path/to/odoo.conf -d your_database
```

---

# 🟦 8. Update Modules (`odoo-update-modules.sh`)

Update modules on a local instance database using `odoo-bin`.

Usage:
```
sudo bash odoo-update-modules.sh <instance_name> <module1,module2>
```

Example:
```
sudo bash odoo-update-modules.sh staging19 sale,stock,account
```

Notes:
- The script reads `/etc/odoo_deploy/<instance>.env` for `DB_NAME` and `OE_HOME`.
- It stops the Odoo service, runs update, then starts the service.

Triggers deployment:

- When pushing to `19.0-staging` → deploy to staging  
- When pushing to `19.0` → deploy to production  

### `.github/workflows/deploy.yml`

```yaml
name: Odoo CI/CD Deploy

on:
  push:
    branches:
      - "19.0-staging"
      - "19.0"

jobs:
  deploy:
    runs-on: ubuntu-latest

    steps:
      - uses: actions/checkout@v4

      - name: Setup SSH
        uses: webfactory/ssh-agent@v0.9.0
        with:
          ssh-private-key: ${{ secrets.SSH_PRIVATE_KEY }}

      - name: Determine Environment
        id: env
        run: |
          if [[ "${GITHUB_REF##*/}" == "19.0-staging" ]]; then
            echo "target=staging" >> $GITHUB_OUTPUT
          else
            echo "target=prod" >> $GITHUB_OUTPUT
          fi

      - name: Deploy to Staging
        if: steps.env.outputs.target == 'staging'
        run: |
          ssh -o StrictHostKeyChecking=no ${{ secrets.SSH_USER }}@${{ secrets.SSH_HOST_STAGING }}           "bash /opt/odoo/deploy_odoo.sh staging19"

      - name: Deploy to Production
        if: steps.env.outputs.target == 'prod'
        run: |
          ssh -o StrictHostKeyChecking=no ${{ secrets.SSH_USER }}@${{ secrets.SSH_HOST_PROD }}           "bash /opt/odoo/deploy_odoo.sh prod19"
```

---

# 📁 Environment Configs

Located in:

```
/etc/odoo_deploy/*.env
```

Example:

```
INSTANCE_NAME="staging19"
OE_USER="odoo"
OE_HOME="/opt/odoo"
SERVICE_NAME="odoo"
BRANCH="19.0-staging"

DB_NAME="staging19"
DB_USER="odoo"

ODOO_PORT="8069"
LONGPOLLING_PORT="8072"
```

---

# 📌 Final Notes

This repository gives you:

- A fully reusable, multi-environment Odoo deployment system  
- Safe rollback on error  
- Cloudflare DNS automation  
- SSL + reverse proxy automation  
- GitHub CI/CD for push-to-deploy  

Everything follows modern DevOps & Odoo best practices.

---

# 📄 License

MIT License  
Feel free to use, modify, and improve!


## Independent ZIP backup and local restore

These commands are separate from `backup-restore`. Backup creates an Odoo 19
ZIP containing the database and filestore, validates it, and prints its path.
It does not transfer files or restore any database. Run it on the server:

```bash
sudo bash ./odooctl.sh backup prod19
```

The env is `/etc/odoo_deploy/prod19.env`; see `backup-prod.env.example`.
You can also pass an explicit env file path and an output directory:

```bash
sudo bash ./odooctl.sh backup /etc/odoo_deploy/prod19.env /opt/odoo/backups/prod19
```

Backup briefly stops the active Odoo systemd service to keep database and
filestore consistent. The service is restarted if dumping fails. The ZIP and
its adjacent `.sha256` file are private and belong to `OE_USER`; download them
using root or that SSH user. Stop any separate writers during the backup.
The archive contains data, not Odoo code or server configuration. Restore with
compatible Odoo community, enterprise and custom-addon versions.

On your own computer, copy the exact paths printed by the backup command:

```bash
mkdir -p "$HOME/Backups/odoo"
chmod 700 "$HOME/Backups/odoo"
scp root@SERVER:/printed/path/backup.zip "$HOME/Backups/odoo/"
scp root@SERVER:/printed/path/backup.zip.sha256 "$HOME/Backups/odoo/"
```

Restore uses the target env, not the production env. See
`restore-local.env.example` for Docker Compose. For a systemd target provide
`ENVIRONMENT=local`, `RUNTIME=systemd`, `DB_NAME`, `OE_HOME`, `OE_USER`,
`SERVICE_NAME`, `CONFIG_PATH` and `DATA_DIR`. Env files are trusted Bash
configuration, use absolute paths and mode 0600.

```bash
sudo bash ./odooctl.sh restore /path/to/local.env /path/to/backup.zip
```

To replace an existing target database explicitly:

```bash
sudo bash ./odooctl.sh restore /path/to/local.env /path/to/backup.zip --replace
```

Restore validates the ZIP and, when present beside it, its checksum before
stopping the target. It requires `ENVIRONMENT=local` or `staging`, uses Odoo's
`load --neutralize`, and does not upgrade modules. Neutralization is not a
substitute for isolating custom integrations. On successful restore it starts
the target service. On restore failure it leaves it stopped for inspection;
it does not roll back an overwritten database. Save a backup of the current
local database before `--replace` if you need its contents.

All script deployment remains through Git. These commands do not copy code
or scripts to servers.


### Use the repository Docker env directly

For deployment Docker repositories containing `docker/env` (or `.env`),
Compose next to it and `etc/odoo.conf`, no separate restore env is required:

```bash
sudo bash ./odooctl.sh restore /path/to/project/docker/env /path/to/backup.zip --replace
```

Compose resolves its own env syntax. The command selects the single Odoo
service with a mounted `/venv`, reads the target database and data directory
from the repository Odoo config, and verifies that data_dir is mounted.
Ambiguous service/config layouts require an explicit restore env instead.
The selected Docker repository is the local restore target. Passwords are
not printed. Backup on a systemd server remains a separate command.

## Online daily backups

`odooctl daily-backup` adds separate PostgreSQL dumps, incremental Restic filestore snapshots, optional secondary-repository transfer and scoped retention without stopping Odoo. See [DAILY_BACKUP.md](DAILY_BACKUP.md). The supplied timer runs at 16:00 Europe/Zagreb after explicit installation and activation. Existing ZIP backups and deployment commands are unchanged.
