"""Local integration tests with disposable PostgreSQL and actual Restic repositories."""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / 'odoo-daily-backup.py'
spec = importlib.util.spec_from_file_location('daily_backup', SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


@unittest.skipUnless(shutil.which('restic') and shutil.which('initdb'), 'Requires restic and PostgreSQL binaries')
class DailyBackupIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cluster = tempfile.TemporaryDirectory(prefix='odooctl-pg-')
        cls.pg = Path(cls.cluster.name)
        cls.pg_env = dict(os.environ, PGHOST=str(cls.pg), PGPORT='55439', PGUSER=pwd.getpwuid(os.getuid()).pw_name)
        subprocess.run(['initdb', '-D', str(cls.pg / 'data'), '--auth=trust', '--no-locale'], check=True, stdout=subprocess.DEVNULL)
        subprocess.run(['pg_ctl', '-D', str(cls.pg / 'data'), '-l', str(cls.pg / 'postgres.log'),
                        '-o', f'-k {cls.pg} -p 55439 -c listen_addresses=', '-w', 'start'], check=True, stdout=subprocess.DEVNULL)
        cls.addClassCleanup(cls.stop_postgres)

    @classmethod
    def stop_postgres(cls):
        subprocess.run(['pg_ctl', '-D', str(cls.pg / 'data'), '-m', 'immediate', '-w', 'stop'], check=True, stdout=subprocess.DEVNULL)
        cls.cluster.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='odooctl-backup-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.fs = self.root / 'filestore'
        self.fs.mkdir()
        self.password = self.root / 'password'
        self.password.write_text('local-test-only\n')
        self.password.chmod(0o600)
        self.database = 'fixture_' + self.root.name.replace('-', '_')
        subprocess.run(['createdb', self.database], env=self.pg_env, check=True)
        self.addCleanup(lambda: subprocess.run(['dropdb', '--if-exists', self.database], env=self.pg_env, check=True))
        self.config = self.root / 'odoo.conf'
        self.config.write_text(f'[options]\ndb_name={self.database}\ndb_host={self.pg}\ndb_port=55439\ndb_user={self.pg_env["PGUSER"]}\n')
        self.settings = dict(os.environ, DB_NAME=self.database, OE_USER=self.pg_env['PGUSER'],
                             BACKUP_ID='local-fixture', BACKUP_ROOT=str(self.root / 'backups'),
                             FILESTORE_PATH=str(self.fs), RESTIC_REPOSITORY=str(self.root / 'repo'),
                             RESTIC_PASSWORD_FILE=str(self.password), CONFIG_PATH=str(self.config),
                             BACKUP_LOG=str(self.root / 'backup.log'), BACKUP_KEEP_LOCAL='1')
        self.sql('CREATE TABLE ir_attachment(id serial PRIMARY KEY, store_fname text, checksum text);')
        self.common = self.attachment(os.urandom(2 * 1024 * 1024))
        self.old = self.attachment(b'old attachment')
        self.restic('init')

    def sql(self, query, database=None):
        return subprocess.check_output(['psql', '-XAt', '-v', 'ON_ERROR_STOP=1', '-d', database or self.database,
                                        '-c', query], env=self.pg_env, text=True).strip()

    def attachment(self, payload):
        checksum = hashlib.sha1(payload).hexdigest()
        name = f'{checksum[:2]}/{checksum}'
        path = self.fs / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(payload)
        self.sql(f"INSERT INTO ir_attachment(store_fname,checksum) VALUES('{name}','{checksum}');")
        return name

    def restic(self, *args, remote=False):
        repo = self.settings['BACKUP_REMOTE_REPOSITORY'] if remote else self.settings['RESTIC_REPOSITORY']
        return subprocess.check_output(['restic', '-r', repo, '-p', str(self.password), *args], text=True,
                                       stderr=subprocess.DEVNULL)

    def backup(self):
        backup = module.Backup(self.settings)
        self.addCleanup(backup.close)
        return backup

    def run_backup(self, backup=None):
        backup = backup or self.backup()
        with contextlib.redirect_stdout(io.StringIO()) as output:
            backup.run()
        backup.close()
        return json.loads(output.getvalue())

    def test_online_pair_restore_incremental_transfer_and_rotation(self):
        self.settings.update(BACKUP_REMOTE_REPOSITORY=str(self.root / 'remote'),
                             BACKUP_REMOTE_PASSWORD_FILE=str(self.password))
        self.restic('init', remote=True)
        # An unrelated snapshot in the same repository must survive retention.
        self.restic('backup', '--tag', 'unrelated', str(self.config))
        backup = self.backup()
        original = backup.command
        def concurrent_activity(args, **kwargs):
            if args[0] == 'pg_dump':
                # Executed after the DB snapshot and hardlink pinning, before the dump.
                self.attachment(b'new attachment after the snapshot')
                self.sql(f"DELETE FROM ir_attachment WHERE store_fname='{self.old}';")
                (self.fs / self.old).unlink()  # Simulate Odoo GC after the guard was released.
            return original(args, **kwargs)
        with patch.object(backup, 'command', side_effect=concurrent_activity):
            first = self.run_backup(backup)
        restore = self.root / 'restored'
        self.restic('restore', first['remote_snapshot_id'], '--target', str(restore), remote=True)
        pair = restore / first['snapshot_capture_path'].lstrip('/')
        restored_dump = pair / 'database.dump'
        self.assertEqual(hashlib.sha256(restored_dump.read_bytes()).hexdigest(), first['database_sha256'])
        target = self.database + '_restore'
        subprocess.run(['createdb', target], env=self.pg_env, check=True)
        try:
            subprocess.run(['pg_restore', '--exit-on-error', '--no-owner', '-d', target, str(restored_dump)], env=self.pg_env, check=True)
            names = self.sql('SELECT store_fname FROM ir_attachment ORDER BY store_fname', target).splitlines()
            self.assertEqual(set(names), {self.common, self.old})
            for name in names:
                self.assertEqual(hashlib.sha1((pair / 'filestore' / name).read_bytes()).hexdigest(), name.split('/')[1])
        finally:
            subprocess.run(['dropdb', target], env=self.pg_env, check=True)
        second = self.run_backup()
        self.assertLess(second['data_added'], second['total_bytes_processed'] / 2)
        runs = list((Path(self.settings['BACKUP_ROOT']) / 'runs').iterdir())
        self.assertEqual(len(runs), 1)
        self.assertTrue((runs[0] / 'completed.json').is_file())
        snapshots = json.loads(self.restic('snapshots', '--json'))
        self.assertTrue(any('unrelated' in item.get('tags', []) for item in snapshots))
        self.assertTrue(second['remote_copied'])
        # The implementation has no service stop/restart operation at all.
        self.assertNotIn('systemctl', SCRIPT.read_text())

    def test_missing_attachment_fails_without_pruning_or_publishing(self):
        (self.fs / self.old).unlink()
        backup = self.backup()
        original = backup.restic
        with patch.object(backup, 'restic', wraps=original) as restic:
            with self.assertRaises(FileNotFoundError):
                backup.run()
        self.assertFalse(any(call.args[0][0] == 'forget' for call in restic.call_args_list))
        self.assertEqual(list((Path(self.settings['BACKUP_ROOT']) / 'runs').iterdir()), [])
        self.assertFalse((Path(self.settings['BACKUP_ROOT']) / '.capture').exists())

    def test_failed_remote_copy_preserves_previous_backups(self):
        first = self.run_backup()
        self.settings.update(BACKUP_REMOTE_REPOSITORY=str(self.root / 'remote'),
                             BACKUP_REMOTE_PASSWORD_FILE=str(self.password))
        self.restic('init', remote=True)
        backup = self.backup()
        original = backup.restic
        calls = []
        def failing_copy(args, **kwargs):
            calls.append(args[0])
            if args[0] == 'copy':
                raise module.BackupError('simulated destination failure')
            return original(args, **kwargs)
        with patch.object(backup, 'restic', side_effect=failing_copy):
            with self.assertRaises(module.BackupError):
                backup.run()
        self.assertNotIn('forget', calls)
        self.assertTrue((Path(self.settings['BACKUP_ROOT']) / 'runs' / first['run_id'] / 'database.dump').exists())

    def test_snapshot_guard_allows_writes_and_times_out_if_gc_active(self):
        backup = self.backup()
        with tempfile.TemporaryDirectory(dir=self.root) as capture:
            real_link = os.link
            wrote_during_pinning = []
            def write_while_pinning(*args):
                if not wrote_during_pinning:
                    self.sql("INSERT INTO ir_attachment(store_fname) VALUES(NULL)")
                    wrote_during_pinning.append(True)
                return real_link(*args)
            with patch.object(module.os, 'link', side_effect=write_while_pinning), backup.pinned_snapshot(Path(capture) / 'pinned'):
                # A second connection can write and pinning survives concurrent unlink.
                self.attachment(b'normal concurrent upload')
                self.sql(f"DELETE FROM ir_attachment WHERE store_fname='{self.old}';")
                (self.fs / self.old).unlink()
                self.assertTrue((Path(capture) / 'pinned' / self.old).is_file())
                self.assertTrue(wrote_during_pinning)
        # GC already holding SHARE must make the backup fail, not wait indefinitely.
        with backup.pg_session() as gc:
            list(backup.sql_lines(gc, 'BEGIN; LOCK TABLE ir_attachment IN SHARE MODE;'))
            with tempfile.TemporaryDirectory(dir=self.root) as capture:
                with self.assertRaises(module.BackupError):
                    with backup.pinned_snapshot(Path(capture) / 'pinned'):
                        self.fail('GC guard unexpectedly acquired')

    def test_dry_run_has_no_backup_side_effects_and_rejects_overlap(self):
        backup = self.backup()
        with contextlib.redirect_stdout(io.StringIO()):
            backup.run(dry_run=True)
        self.assertFalse(Path(self.settings['BACKUP_ROOT']).exists())
        self.settings['RESTIC_REPOSITORY'] = str(self.fs / 'repo')
        with self.assertRaisesRegex(module.BackupError, 'overlap'):
            self.backup()

    def test_existing_lock_rejects_concurrent_backup(self):
        backup = self.backup()
        root = Path(self.settings['BACKUP_ROOT'])
        root.mkdir()
        with (root / '.daily-backup.lock').open('a') as lock:
            module.fcntl.flock(lock, module.fcntl.LOCK_EX | module.fcntl.LOCK_NB)
            with self.assertRaisesRegex(module.BackupError, 'is running'):
                backup.run()


class TimerTests(unittest.TestCase):
    def test_schedule_tracks_zagreb_summer_and_winter(self):
        timer = SCRIPT.parent / 'systemd/odoo-daily-backup@.timer'
        self.assertIn('OnCalendar=*-*-* 16:00:00 Europe/Zagreb', timer.read_text())
        for base, expected in [('2026-11-13 00:00:00 UTC', '15:00:00 UTC'),
                               ('2026-07-13 00:00:00 UTC', '14:00:00 UTC')]:
            result = subprocess.check_output(['systemd-analyze', 'calendar', '--base-time', base,
                                              '*-*-* 16:00:00 Europe/Zagreb'], text=True)
            self.assertIn(expected, result)


if __name__ == '__main__':
    unittest.main()
