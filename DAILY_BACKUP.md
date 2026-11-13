# Online daily database and incremental filestore backup

Status: prepared locally, not deployed or enabled on any server.

## Command and compatibility

```bash
odooctl daily-backup prod19 --dry-run
odooctl daily-backup prod19
```

The existing `backup`, `restore`, `git-update` and deployment backup commands are unchanged. The existing `backup` command still creates a full ZIP and stops Odoo. The new `daily-backup` command never stops or restarts Odoo, and does not require systemctl.

This workflow targets the standard local Odoo 19 content-addressed filestore and PostgreSQL. It does not cover custom S3 attachment storage or addons that mutate attachment files in place. Before enabling another Odoo version, verify its attachment garbage collection locking protocol.

## Consistency while Odoo is running

1. Acquire a per-backup lock, validate settings and access to both initialized repositories.
2. Use a short `ROW EXCLUSIVE` table lock on `ir_attachment`. Normal PostgreSQL INSERT, UPDATE and DELETE operations use compatible locks. Odoo 19 attachment garbage collection requires an incompatible SHARE lock.
3. Export a repeatable-read PostgreSQL snapshot and enumerate its referenced `store_fname` values.
4. Pin exactly those files using hardlinks. This adds directory entries, not a second full copy of their contents. Fail if any referenced file is missing or cannot be pinned. No symlink-based snapshot is used.
5. Release the garbage collection guard immediately after pinning. A concurrent unlink cannot remove an inode held by a hardlink. The guard is not held during the dump, Restic scan, network transfer or pruning.
6. Run `pg_dump --format=custom --snapshot ...` while the exported snapshot transaction remains open. Close it when the dump is finished.
7. Validate the dump table of contents, generate SHA-256 and a manifest, then save the dump and pinned filestore together in one Restic snapshot. The database dump remains a separate, independently usable file locally. Stable staging paths and `--ignore-ctime` allow Restic to reuse unchanged file metadata despite hardlink-related ctime changes; this relies on the standard immutable filestore.
8. Optionally copy that completed snapshot into a second encrypted Restic repository. Verify repository structure before retention.
9. Rotate only this workflow's completed local dump sets and tagged Restic snapshots. Existing deployment backups are not touched.

No Odoo service outage is introduced. There is still CPU/disk load. The brief GC guard can contend with garbage collection or schema maintenance; its acquisition times out after one second and fails the job instead of waiting indefinitely. A queued SHARE lock from GC can temporarily delay attachment writes due to PostgreSQL lock queue ordering. This is not a zero-latency guarantee. Do not schedule maintenance/GC at the same time.

`BACKUP_ROOT`, `FILESTORE_PATH` and the local Restic repository must be separate paths. Backup root and filestore must be on the same filesystem, because hardlinks are required. Pinned local snapshots retain deleted attachments until their local dump set expires. Disk capacity must cover the first Restic copy, dump retention and retained deleted files.

## Prepare settings and secrets

The command loads `/etc/odoo_deploy/prod19.env` and `/etc/odoo_deploy/prod19.daily.env` (or `DAILY_BACKUP_CONFIG` from the instance env). Both are administrator-owned shell configuration, so their contents are executable shell code. Before sourcing either file, the wrapper checks that it is a regular, non-symlink file owned by the effective user with mode 0400 or 0600. Production root execution requires root ownership. Parent directories must be owned by root or the effective user and must not be writable by other users, except root-owned sticky directories such as /tmp. Symlink directory components and parent traversal are rejected. Direct unprivileged invocation accepts that developer's private files, without bypassing the root policy. Start from `daily-backup.env.example`; review actual Odoo `data_dir` and filestore path rather than copying the example blindly. PostgreSQL settings are read from `CONFIG_PATH`, default `/etc/odoo.conf`. Database commands run under `OE_USER` to preserve local peer authentication. The dump client must be compatible with the server version.

Dependencies: Python 3, PostgreSQL `psql`, `pg_dump`, `pg_restore`, and Restic (tested with 0.16.4). No additional Python libraries are required. The repositories are never automatically initialized by a scheduled job.

Create a strong Restic password file outside all backup source paths, owned by root with mode 0600. Keep a secure recovery copy elsewhere. Loss of this password means loss of access to encrypted backups. Do not commit credentials.

Initialize the dedicated local repository once, after reviewing the target:

```bash
restic --repo /opt/odoo/backups/restic-prod19 \
  --password-file /etc/odoo_deploy/prod19.restic-password init
```

For a second repository, initialize it separately with `restic init --from-repo <local-repo> --from-password-file <local-password-file> --copy-chunker-params`, then set `BACKUP_REMOTE_REPOSITORY` and `BACKUP_REMOTE_PASSWORD_FILE`. Restic supports local directories, SFTP and object storage backends. Configure backend credentials and verified SSH host keys separately. The implementation copies the exact paired snapshot, including the DB dump; it does not mirror remote deletion back to the source. Real remote connectivity and credentials must be tested before activation. An empty destination disables all network transfer.

## Retention and failures

Defaults:

- Separate local dump sets: last 7 successful runs, including their pinned filestore links and metadata.
- Local Restic: last 7 snapshots plus 7 daily snapshots (the union may exceed 7).
- Remote Restic: latest snapshot plus 30 daily and 12 monthly snapshots.

Restic retention is scoped to the configured backup tag and host ID, using `--group-by host` to avoid treating each capture path as a separate history. Dedicated repositories per database are recommended. Repository-wide `prune` only reclaims data unreferenced by any retained snapshot. Structural `restic check` runs around retention; it is not a complete read of all stored data or a restore test.

Capture, missing-file, transfer or pre-retention integrity failure prevents retention for that run. A transfer failure leaves the new local dump set and local snapshot for diagnosis; old copies are preserved. Incomplete runs are not automatically deleted, so recurring failures need operator attention. An unclean process kill may leave `.capture`; a later run refuses to overwrite it until an operator has inspected and removed that staging directory. Do not manually remove Restic pack files.

The scheduled service fails with a nonzero exit status on errors. Details are written to `BACKUP_LOG` and systemd records job status. This package does not configure email, Slack or another external alert destination. Connect the service to existing monitoring before enabling unattended operation. Rotate `/var/log/maxcode/daily-backup-*.log` through the host logrotate policy.

Existing `/opt/odoo/backups/prod19/<deployment timestamp>` backups are outside this retention scope. Their separate cleanup requires review and approval.

## Daily schedule at 16:00 Europe/Zagreb

Prepared templates are in `systemd/odoo-daily-backup@.service` and `.timer`. No activation happens when adding the files to Git or when running `--dry-run`.

After an approved deployment and successful manual backup/restore check:

```bash
install -m 0644 systemd/odoo-daily-backup@.service systemd/odoo-daily-backup@.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now odoo-daily-backup@prod19.timer
systemctl list-timers odoo-daily-backup@prod19.timer
```

The calendar explicitly uses Europe/Zagreb, independent of a server's UTC setting, including summer/winter time. Accuracy is one minute. `Persistent=false` deliberately avoids starting a missed 16:00 backup unexpectedly on reboot.

Disable scheduling with `systemctl disable --now odoo-daily-backup@prod19.timer`. This does not stop an already running backup service. Stopping that service releases PostgreSQL sessions and removes temporary hardlink staging; Odoo itself is unaffected. Do not deploy, restore a database or manually garbage-collect the filestore during a backup.

## Restore procedure

Choose a completed set in `BACKUP_ROOT/runs/<run-id>` and read `completed.json`. It identifies the exact Restic snapshot and the original capture path inside it. Snapshot-internal `manifest.json` identifies the run/database/checksum; the local completed manifest also records the local `snapshot_id` and optional `remote_snapshot_id`. Restic copy can change the ID; use the ID for the repository from which you are restoring.

Restore to a separate staging directory, never over the live filestore:

```bash
restic --repo <repository> --password-file <password-file> restore <snapshot-id> --target <staging-directory>
```

The restored tree retains the original absolute capture path below the target. Its capture directory contains `database.dump`, `database.dump.sha256`, `manifest.json`, and `filestore/`. Verify `sha256sum -c database.dump.sha256` from that directory. Restore the dump with `pg_restore --exit-on-error --no-owner` into an explicitly selected isolated database, and put the paired `filestore/` under the target Odoo data directory using the restored database's name. Neutralize the target before starting Odoo. PostgreSQL roles, source code, config and encryption credentials are separate recovery dependencies.

The existing `odooctl restore` command accepts Odoo ZIP archives, not this format. No automatic production restore is added here.

## Local verification

```bash
PATH=<restic-directory>:/usr/lib/postgresql/16/bin:$PATH \
  python3 -m unittest discover -s tests -p 'test_daily_backup*.py' -v
python3 -m unittest test_db_archive -v
bash -n odooctl.sh odoo-daily-backup.sh odooctl-completion.bash
```

The integration tests initialize only a temporary synthetic PostgreSQL cluster and local Restic repositories under `/tmp`. They exercise real dump/restore, concurrent attachment changes, pinned file survival after deletion, deduplication, remote-copy behavior using a second local repository, scoped retention and failure paths. They do not use a production database, stop an Odoo service, install timers or contact a real remote backup destination.

Sources:

- Odoo 19: `odoo/addons/base/models/ir_attachment.py`, `_gc_file_store`, `_file_write`, `_file_delete`.
- https://www.postgresql.org/docs/16/explicit-locking.html
- https://www.postgresql.org/docs/16/app-pgdump.html
- https://restic.readthedocs.io/en/stable/045_working_with_repos.html
- https://restic.readthedocs.io/en/stable/060_forget.html
