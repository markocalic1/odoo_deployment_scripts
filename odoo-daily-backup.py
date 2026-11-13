#!/usr/bin/env python3
"""Online, paired PostgreSQL/filestore backup with bounded, scoped retention."""
import configparser
import datetime as dt
import fcntl
import hashlib
import json
import logging
import os
from pathlib import Path
import pwd
import re
from contextlib import contextmanager
import shutil
import signal
import stat
import subprocess
import sys
import uuid


class BackupError(Exception):
    pass


def positive(settings, name, default):
    value = int(settings.get(name, default))
    if value < 1:
        raise BackupError(f'{name} must be positive')
    return value


def contains(parent, child):
    return parent == child or parent in child.parents


def validate_config(path):
    """Trust only private config files below non-replaceable directories.

    Root invocation requires root-owned files. Direct unprivileged invocation
    accepts that user's files for local development, never a different owner.
    """
    candidate = Path(path)
    if '..' in candidate.parts:
        raise BackupError('Configuration paths must not contain parent traversal')
    candidate = candidate.absolute()
    owner = os.geteuid()
    for parent in reversed(candidate.parents):
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, owner):
            raise BackupError('Configuration directory has an untrusted owner or type')
        writable = info.st_mode & 0o022
        root_sticky = info.st_uid == 0 and info.st_mode & stat.S_ISVTX
        if writable and not root_sticky:
            raise BackupError('Configuration directory is writable by other users')
    info = candidate.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != owner:
        raise BackupError('Configuration must be a regular file owned by the effective user')
    if stat.S_IMODE(info.st_mode) not in (0o400, 0o600):
        raise BackupError('Configuration must be private and readable (0400 or 0600)')


class Backup:
    def __init__(self, settings):
        self.settings = settings
        for name in ('DB_NAME', 'OE_USER', 'BACKUP_ROOT', 'RESTIC_REPOSITORY',
                     'RESTIC_PASSWORD_FILE', 'FILESTORE_PATH'):
            if not settings.get(name):
                raise BackupError(f'Missing {name}')
        self.db = settings['DB_NAME']
        if not self.db or self.db.startswith('-') or '/' in self.db:
            raise BackupError('Invalid DB_NAME')
        self.host = settings.get('BACKUP_ID', self.db)
        if not self.host or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-' for c in self.host):
            raise BackupError('BACKUP_ID must use letters, digits, underscore or hyphen')
        self.tag = f'odooctl:{self.host}'
        self.root = Path(settings['BACKUP_ROOT']).resolve()
        self.filestore = Path(settings['FILESTORE_PATH']).resolve()
        self.repo = Path(settings['RESTIC_REPOSITORY']).resolve()
        if not all(Path(settings[k]).is_absolute() for k in ('BACKUP_ROOT', 'FILESTORE_PATH', 'RESTIC_REPOSITORY')):
            raise BackupError('Local paths must be absolute')
        paths = (self.root, self.filestore, self.repo)
        if any(contains(a, b) or contains(b, a) for i, a in enumerate(paths) for b in paths[i + 1:]):
            raise BackupError('Backup, repository and filestore paths must not overlap')
        if not self.filestore.is_dir():
            raise BackupError('Filestore directory does not exist')
        self.password = Path(settings['RESTIC_PASSWORD_FILE']).resolve()
        self.remote = settings.get('BACKUP_REMOTE_REPOSITORY', '')
        self.remote_password = settings.get('BACKUP_REMOTE_PASSWORD_FILE', '')
        if self.remote and not self.remote_password:
            raise BackupError('Remote repository requires BACKUP_REMOTE_PASSWORD_FILE')
        if self.remote and self.remote.startswith('/'):
            remote_path = Path(self.remote).resolve()
            if any(contains(p, remote_path) or contains(remote_path, p) for p in paths):
                raise BackupError('Remote repository must be separate from local paths')
        for secret in (self.password, Path(self.remote_password) if self.remote else None):
            if secret and (not secret.is_file() or secret.stat().st_mode & 0o077):
                raise BackupError('Restic password files must exist and be private (0600)')
            if secret and any(contains(p, secret.resolve()) for p in (self.root, self.filestore)):
                raise BackupError('Password files must not be inside backup sources')
        self.keep = positive(settings, 'BACKUP_KEEP_LOCAL', 7)
        self.remote_days = positive(settings, 'BACKUP_KEEP_REMOTE_DAILY', 30)
        self.remote_months = positive(settings, 'BACKUP_KEEP_REMOTE_MONTHLY', 12)
        self.log_path = Path(settings.get('BACKUP_LOG', f'/var/log/maxcode/daily-backup-{self.host}.log'))
        self.pg_env = dict(os.environ)
        config = configparser.ConfigParser(interpolation=None)
        config_path = settings.get('CONFIG_PATH', '/etc/odoo.conf')
        if not config.read(config_path) or not config.has_section('options'):
            raise BackupError('Odoo configuration is missing')
        options = config['options']
        for option, variable in (('db_host', 'PGHOST'), ('db_port', 'PGPORT'),
                                 ('db_user', 'PGUSER'), ('db_password', 'PGPASSWORD')):
            # Do not inherit an unrelated database connection from the shell.
            self.pg_env.pop(variable, None)
            value = options.get(option, '')
            if value and value.lower() not in ('false', 'none'):
                self.pg_env[variable] = value
        databases = options.get('db_name', '')
        if databases and databases.lower() not in ('false', 'none') and self.db not in databases.replace(' ', '').split(','):
            raise BackupError('DB_NAME does not match Odoo configuration')
        self.user = pwd.getpwnam(settings['OE_USER'])
        self.lock = None
        self.output = None

    def as_user(self):
        os.initgroups(self.user.pw_name, self.user.pw_gid)
        os.setgid(self.user.pw_gid)
        os.setuid(self.user.pw_uid)

    @contextmanager
    def pg_session(self):
        # Persistent psql sessions avoid a new Python PostgreSQL dependency.
        process = subprocess.Popen(
            ['psql', '--no-psqlrc', '--no-password', '--quiet', '--tuples-only',
             '--no-align', '--set', 'ON_ERROR_STOP=1', '--dbname', self.db],
            env=self.pg_env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=self.output, text=True, bufsize=1,
            preexec_fn=self.as_user if os.geteuid() == 0 else None)
        try:
            yield process
        finally:
            try:
                process.communicate('ROLLBACK;\n\\q\n', timeout=10)
            except (BrokenPipeError, subprocess.TimeoutExpired):
                process.kill()
                process.communicate()

    @staticmethod
    def sql_lines(process, sql):
        marker = 'ODOOCTL_END_' + uuid.uuid4().hex
        process.stdin.write(sql + '\n\\echo ' + marker + '\n')
        process.stdin.flush()
        for line in process.stdout:
            if line.rstrip('\n') == marker:
                return
            yield line.rstrip('\n')
        raise BackupError('PostgreSQL snapshot session failed; see backup log')

    @contextmanager
    def pinned_snapshot(self, target):
        # Odoo 19 GC takes SHARE; ROW EXCLUSIVE blocks GC but permits normal
        # INSERT/UPDATE/DELETE. Keep this guard only while pinning hardlinks.
        # Afterwards unlink by GC cannot remove the pinned inode.
        with self.pg_session() as guard, self.pg_session() as snapshot:
            list(self.sql_lines(guard,
                "BEGIN; SET LOCAL lock_timeout = '1s'; "
                "LOCK TABLE ir_attachment IN ROW EXCLUSIVE MODE;"))
            values = list(self.sql_lines(snapshot,
                'BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY; '
                'SELECT pg_export_snapshot();'))
            if len(values) != 1 or not re.fullmatch(r'[0-9A-Fa-f-]+', values[0]):
                raise BackupError('Invalid exported PostgreSQL snapshot')
            snapshot_id = values[0]
            target.mkdir()
            for line in self.sql_lines(snapshot,
                    "SELECT to_json(store_fname)::text FROM ir_attachment "
                    "WHERE store_fname IS NOT NULL AND store_fname <> '' GROUP BY store_fname;"):
                name = json.loads(line)
                relative = Path(name)
                if relative.is_absolute() or '..' in relative.parts:
                    raise BackupError('Unsafe attachment path')
                source = self.filestore / relative
                if source.is_symlink() or not contains(self.filestore, source.resolve()):
                    raise BackupError('Attachment must be inside the standard filestore')
                destination = target / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                # Fail closed for missing files or a different filesystem.
                os.link(source, destination)
            list(self.sql_lines(guard, 'ROLLBACK;'))
            yield snapshot_id

    @contextmanager
    def capture_dir(self):
        # Stable paths let Restic reuse file metadata from the prior snapshot.
        capture = self.root / '.capture'
        try:
            capture.mkdir(mode=0o700)
        except FileExistsError as exc:
            raise BackupError('Stale capture directory exists; inspect it before retrying') from exc
        try:
            yield capture
        finally:
            if capture.exists():
                shutil.rmtree(capture)

    def command(self, args, *, capture=False, pg=False, stdout=None):
        env = self.pg_env if pg else dict(os.environ)
        # Do not allow inherited alternate credentials to override the configured files.
        if not pg:
            env.pop('RESTIC_PASSWORD', None)
            env.pop('RESTIC_PASSWORD_COMMAND', None)
        result = subprocess.run(args, env=env,
                                preexec_fn=self.as_user if pg and os.geteuid() == 0 else None,
                                stdout=subprocess.PIPE if capture else (stdout or self.output),
                                stderr=self.output, text=capture)
        if result.returncode:
            raise BackupError(f'{Path(args[0]).name} failed (exit {result.returncode}); see backup log')
        return result.stdout if capture else None

    def restic(self, args, *, remote=False, capture=False):
        repo = self.remote if remote else str(self.repo)
        password = self.remote_password if remote else str(self.password)
        return self.command(['restic', '--repo', repo, '--password-file', password, *args], capture=capture)

    def retain(self, remote=False):
        policy = ['--keep-last', str(self.keep if not remote else 1),
                  '--keep-daily', str(self.remote_days if remote else self.keep)]
        if remote:
            policy += ['--keep-monthly', str(self.remote_months)]
        self.restic(['forget', '--tag', self.tag, '--host', self.host, '--group-by', 'host',
                     *policy, '--prune'], remote=remote)
        self.restic(['check'], remote=remote)

    def rotate_dumps(self):
        # Only directories published by this workflow, never deployment backups.
        complete = []
        for path in (self.root / 'runs').iterdir():
            marker = path / 'completed.json'
            if path.is_symlink() or not path.is_dir() or not marker.is_file():
                continue
            data = json.loads(marker.read_text())
            if data.get('backup_id') == self.host and data.get('database') == self.db:
                complete.append(path)
        for path in sorted(complete, reverse=True)[self.keep:]:
            shutil.rmtree(path)

    def run(self, dry_run=False):
        if dry_run:
            print(json.dumps({'backup_id': self.host, 'database': self.db,
                              'local_dump_keep': self.keep, 'remote_enabled': bool(self.remote),
                              'online': True,
                              'schedule': '*-*-* 16:00:00 Europe/Zagreb'}))
            return
        os.umask(0o077)
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = (self.root / '.daily-backup.lock').open('a')
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise BackupError('Another daily backup is running') from exc
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.output = self.log_path.open('a')
        logging.basicConfig(stream=self.output, level=logging.INFO, format='%(asctime)s %(message)s', force=True)
        logging.info('Starting backup %s', self.host)
        run_id = dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%S%f') + '-' + uuid.uuid4().hex[:8]
        runs = self.root / 'runs'
        runs.mkdir(exist_ok=True)
        # Check dependencies and repositories before capturing any data.
        for binary in ('pg_dump', 'pg_restore', 'psql', 'restic'):
            if not shutil.which(binary):
                raise BackupError(f'Missing dependency: {binary}')
        self.restic(['snapshots', '--json'], capture=True)
        if self.remote:
            self.restic(['snapshots', '--json'], remote=True, capture=True)
        if self.root.stat().st_dev != self.filestore.stat().st_dev:
            raise BackupError('Backup root and filestore must share a filesystem for hardlinks')
        with self.capture_dir() as capture:
            with self.pinned_snapshot(capture / 'filestore') as snapshot_id:
                dump = capture / 'database.dump'
                with dump.open('wb') as handle:
                    self.command(['pg_dump', '--no-password', '--format=custom',
                                  '--snapshot', snapshot_id, '--dbname', self.db], pg=True, stdout=handle)
            if not dump.stat().st_size:
                raise BackupError('Empty database dump')
            self.command(['pg_restore', '--list', str(dump)])
            digest = hashlib.sha256()
            with dump.open('rb') as handle:
                for block in iter(lambda: handle.read(1024 * 1024), b''):
                    digest.update(block)
            checksum = digest.hexdigest()
            (capture / 'database.dump.sha256').write_text(f'{checksum}  database.dump\n')
            manifest = {'backup_id': self.host, 'database': self.db, 'run_id': run_id,
                        'created_utc': dt.datetime.now(dt.timezone.utc).isoformat(),
                        'database_sha256': checksum, 'filestore_path': str(self.filestore),
                        'consistent_capture': 'exported-pg-snapshot-and-pinned-filestore'}
            (capture / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
            # Store both sources in one snapshot to preserve the restore pair.
            response = self.restic(['backup', '--json', '--ignore-ctime', '--host', self.host, '--tag', self.tag,
                                    str(capture)], capture=True)
            summaries = [json.loads(line) for line in response.splitlines() if line.strip()]
            summary = next((item for item in summaries if item.get('message_type') == 'summary'), None)
            if not summary or not summary.get('snapshot_id'):
                raise BackupError('Restic did not return a completed snapshot')
            manifest['snapshot_id'] = summary['snapshot_id']
            manifest['snapshot_capture_path'] = str(capture)
            manifest['data_added'] = summary.get('data_added')
            manifest['total_bytes_processed'] = summary.get('total_bytes_processed')
            final = runs / run_id
            (capture / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
            os.rename(capture, final)
            # capture_dir cleanup tolerates the renamed capture directory.
            if self.remote:
                self.restic(['copy', '--from-repo', str(self.repo), '--from-password-file', str(self.password),
                             manifest['snapshot_id']], remote=True)
                remote_snapshots = json.loads(self.restic(
                    ['snapshots', '--json', '--host', self.host, '--tag', self.tag], remote=True, capture=True))
                copied = [item for item in remote_snapshots
                          if item.get('original') == manifest['snapshot_id']
                          or item.get('id') == manifest['snapshot_id']]
                if len(copied) != 1:
                    raise BackupError('Cannot identify copied snapshot in destination')
                manifest['remote_snapshot_id'] = copied[0]['id']
                self.restic(['check'], remote=True)
                manifest['remote_copied'] = True
            else:
                manifest['remote_copied'] = False
            # No pruning after a capture, copy or verification failure.
            self.restic(['check'])
            if self.remote:
                self.retain(remote=True)
            self.retain()
            (final / 'completed.json').write_text(json.dumps(manifest, indent=2) + '\n')
            self.rotate_dumps()
            logging.info('Completed backup %s, snapshot %s', run_id, manifest['snapshot_id'])
            print(json.dumps(manifest))

    def close(self):
        if self.output:
            self.output.close()
        if self.lock:
            self.lock.close()


def main():
    if len(sys.argv) == 3 and sys.argv[1] == '--check-config':
        validate_config(sys.argv[2])
        return
    def interrupted(signum, frame):
        raise BackupError(f'Interrupted by signal {signum}')
    signal.signal(signal.SIGTERM, interrupted)
    if sys.argv[1:] not in ([], [''], ['--dry-run']):
        raise BackupError('Only --dry-run is supported')
    backup = Backup(os.environ)
    try:
        backup.run('--dry-run' in sys.argv)
    finally:
        backup.close()


if __name__ == '__main__':
    try:
        main()
    except (BackupError, OSError, ValueError, KeyError) as error:
        print(f'Daily backup failed: {error}', file=sys.stderr)
        sys.exit(1)
