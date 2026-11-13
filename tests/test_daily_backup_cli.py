"""CLI and unit-file checks without a database, root or systemd writes."""
import json
import importlib.util
import os
from pathlib import Path
import pwd
import shlex
import shutil
import subprocess
import stat
from types import SimpleNamespace
from unittest.mock import patch
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class DailyBackupCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='odooctl-cli-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.env_file = self.root / 'fixture.env'
        fs = self.root / 'filestore'
        fs.mkdir()
        password = self.root / 'password'
        password.write_text('not-a-real-secret\n')
        password.chmod(0o600)
        config = self.root / 'odoo.conf'
        config.write_text('[options]\ndb_name=fixture\n')
        self.env_file.write_text(f'DB_NAME=fixture\nOE_USER={pwd.getpwuid(os.getuid()).pw_name}\nCONFIG_PATH={shlex.quote(str(config))}\n')
        self.env_file.chmod(0o600)
        self.daily = self.root / 'fixture.daily.env'
        self.daily.write_text('\n'.join(f'{key}={shlex.quote(str(value))}' for key, value in {
            'BACKUP_ROOT': self.root / 'backup', 'FILESTORE_PATH': fs,
            'RESTIC_REPOSITORY': self.root / 'repo', 'RESTIC_PASSWORD_FILE': password,
        }.items()) + '\n')
        self.daily.chmod(0o600)

    def run_wrapper(self, flag='--dry-run'):
        return subprocess.run(['bash', str(ROOT / 'odoo-daily-backup.sh'), str(self.env_file), flag],
                              text=True, capture_output=True)

    def test_wrapper_dry_run_loads_companion_config_without_writes(self):
        result = self.run_wrapper()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(json.loads(result.stdout)['online'])
        self.assertNotIn('not-a-real-secret', result.stdout + result.stderr)
        self.assertFalse((self.root / 'backup').exists())

    def test_missing_config_and_unknown_flag_fail_without_writes(self):
        result = self.run_wrapper('--unknown')
        self.assertNotEqual(result.returncode, 0)
        self.daily.unlink()
        result = self.run_wrapper()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.root / 'backup').exists())

    def test_unsafe_instance_config_is_rejected_before_shell_execution(self):
        marker = self.root / 'executed'
        with self.env_file.open('a') as handle:
            handle.write(f'touch {shlex.quote(str(marker))}\n')
        for mode in (0o644, 0o620, 0o606, 0o660, 0o700):
            with self.subTest(mode=oct(mode)):
                self.env_file.chmod(mode)
                result = self.run_wrapper()
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(marker.exists())

    def test_unsafe_daily_config_is_rejected_before_shell_execution(self):
        marker = self.root / 'executed'
        with self.daily.open('a') as handle:
            handle.write(f'touch {shlex.quote(str(marker))}\n')
        self.daily.chmod(0o666)
        result = self.run_wrapper()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(marker.exists())

    def test_symlink_and_replaceable_parent_are_rejected(self):
        original = self.root / 'original.env'
        self.env_file.rename(original)
        self.env_file.symlink_to(original)
        self.assertNotEqual(self.run_wrapper().returncode, 0)
        self.env_file.unlink()
        original.rename(self.env_file)
        self.root.chmod(0o777)
        self.assertNotEqual(self.run_wrapper().returncode, 0)
        self.root.chmod(0o700)

    def test_read_only_private_configs_are_accepted(self):
        self.env_file.chmod(0o400)
        self.daily.chmod(0o400)
        result = self.run_wrapper()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_command_is_described_without_running_backup(self):
        result = subprocess.run(['bash', str(ROOT / 'odooctl.sh'), 'describe', 'daily-backup'],
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Online backup; no service stop or restart.', result.stdout)

    def test_systemd_units_validate_without_installation(self):
        units = self.root / 'etc/systemd/system'
        units.mkdir(parents=True)
        for source in (ROOT / 'systemd').glob('odoo-daily-backup@.*'):
            shutil.copy2(source, units / source.name)
        for name in ('sysinit.target', 'basic.target', 'shutdown.target', 'network-online.target'):
            (units / name).write_text('[Unit]\nDescription=Validation dependency\nDefaultDependencies=no\n')
        executable = self.root / 'usr/local/bin/odooctl'
        executable.parent.mkdir(parents=True)
        executable.write_text('#!/bin/sh\nexit 0\n')
        executable.chmod(0o755)
        zone = self.root / 'usr/share/zoneinfo/Europe'
        zone.mkdir(parents=True)
        shutil.copy2('/usr/share/zoneinfo/Europe/Zagreb', zone / 'Zagreb')
        result = subprocess.run(['systemd-analyze', 'verify', '--root', str(self.root), '--man=no',
                                 str(units / 'odoo-daily-backup@.service'), str(units / 'odoo-daily-backup@.timer')],
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)


class ConfigOwnershipTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location('config_validation', ROOT / 'odoo-daily-backup.py')
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)

    def validate_as_root(self, file_owner=0, parent_owner=0, mode=0o600):
        def metadata(path):
            if path.name == 'fixture.env':
                return SimpleNamespace(st_uid=file_owner, st_mode=stat.S_IFREG | mode)
            return SimpleNamespace(st_uid=parent_owner, st_mode=stat.S_IFDIR | 0o755)
        with patch.object(self.module.os, 'geteuid', return_value=0), patch.object(Path, 'lstat', metadata):
            self.module.validate_config('/etc/odoo_deploy/fixture.env')

    def test_root_accepts_only_root_owned_config(self):
        self.validate_as_root()
        with self.assertRaises(self.module.BackupError):
            self.validate_as_root(file_owner=1000)

    def test_root_rejects_replaceable_non_root_directory(self):
        with self.assertRaises(self.module.BackupError):
            self.validate_as_root(parent_owner=1000)

    def test_parent_traversal_is_rejected(self):
        with self.assertRaises(self.module.BackupError):
            self.module.validate_config('/etc/odoo_deploy/../fixture.env')


if __name__ == '__main__':
    unittest.main()
