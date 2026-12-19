"""Offline safety tests. Never load a local Hermes installation or sign-in."""
import json
from contextlib import contextmanager, nullcontext
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from core import keeper as k


class Fallback(list):
    pass


class Provider:
    CuratedFallbackModels = Fallback
    _PROVIDER_MODELS_CACHE_TTL = 3600
    fp = 'account'
    answer: object = ['first', 'second']
    probes = 0

    def _credential_fingerprint(self, slug):
        return self.fp

    def provider_model_ids(self, slug, *, force_refresh):
        assert force_refresh
        self.probes += 1
        return self.answer


class Core(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / k.CACHE
        self.p = Provider()
        self.row = dict(models=['old'], at=time.time() - 3000, fp=self.p.fp)
        k.atomic(self.path, {'test': self.row})

    def refresh(self, lock=nullcontext, force=False):
        return k.renew(self.path, 'test', self.p, lock, force)

    def test_existing_good_data_survives_fallback_even_forced(self):
        original = self.path.read_bytes()
        self.p.answer = Fallback(['curated'])
        self.assertEqual(self.refresh(force=True), 'unavailable')
        self.assertEqual(self.path.read_bytes(), original)

    def test_no_placeholder_on_cold_failure(self):
        self.path.unlink()
        for ids in (None, [], [' '], ['a', None], ['x\n'], Fallback(['x'])):
            self.p.answer = ids
            self.assertEqual(self.refresh(), 'unavailable')
            self.assertFalse(self.path.exists())

    def test_live_replaces_fallback_and_skips_second_probe(self):
        k.atomic(self.path, {'test': dict(self.row, fallback=True, at=time.time())})
        self.assertEqual(self.refresh(), 'renewed')
        self.assertEqual(self.refresh(), 'fresh')
        self.assertEqual(self.p.probes, 1)
        row = k.read_cache(self.path)['test']
        self.assertNotIn('fallback', row)
        self.assertEqual(row['models'], self.p.answer)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_other_provider_race_is_merged(self):
        @contextmanager
        def lock(path):
            k.atomic(path, {**k.read_cache(path), 'other': {'a': 42}})
            yield
        self.assertEqual(self.refresh(lock), 'renewed')
        self.assertEqual(k.read_cache(self.path)['other'], {'a': 42})

    def test_concurrent_same_provider_wins(self):
        @contextmanager
        def lock(path):
            k.atomic(path, {'test': {'models': ['newer']}})
            yield
        self.assertEqual(self.refresh(lock), 'changed')
        self.assertEqual(k.read_cache(self.path)['test']['models'], ['newer'])

    def test_rotated_identity_does_not_get_old_results(self):
        @contextmanager
        def lock(path):
            self.p.fp = 'other'
            yield
        self.assertEqual(self.refresh(lock), 'changed')
        self.assertEqual(k.read_cache(self.path)['test'], self.row)

    def test_failure_during_replace(self):
        with patch.object(k.os, 'replace', side_effect=OSError):
            with self.assertRaises(OSError):
                self.refresh()
        self.assertEqual(k.read_cache(self.path)['test'], self.row)
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_bad_cache_is_not_recreated(self):
        for content in ('[1]', '{'):
            self.path.write_text(content)
            with self.assertRaises(ValueError):
                self.refresh()
            self.assertEqual(self.path.read_text(), content)
        linked = self.root / 'linked'
        linked.symlink_to(self.path)
        with self.assertRaises(ValueError):
            k.read_cache(linked)

    def test_local_only(self):
        folder = self.root / 'profiles'
        folder.mkdir()
        (self.root / 'config.yaml').touch()
        for name in ['valid', 'default', '.hidden', 'no config']:
            (folder / name).mkdir()
            (folder / name / 'config.yaml').touch()
        (folder / 'link').symlink_to(self.root)
        (folder / 'empty').mkdir()
        self.assertEqual(list(dict(k.homes(self.root))), ['default', 'valid'])

    def test_legacy_conflict(self):
        for old in [{'ActiveState': 'active'}, {'UnitFileState': 'enabled'}]:
            with patch.object(k, 'unit_state', side_effect=[old, {}, {}]):
                self.assertFalse(k.available(False, True, 1))
        with patch.object(k, 'unit_state', side_effect=[{}, {'ActiveState': 'activating'}]):
            self.assertFalse(k.available(True, False, 1))

    def test_legacy_trial_needs_time(self):
        timer = {'ActiveState': 'active', 'NextElapseUSecRealtime': 'soon'}
        with patch.object(k, 'unit_state', side_effect=[timer, {}, {}]), \
             patch.object(subprocess, 'check_output', return_value=str(time.time() + 30)):
            self.assertFalse(k.available(True, False, 16))

    def test_stale_and_wrong_account(self):
        row = dict(self.row, at=time.time())
        self.assertFalse(k.fresh(row, 'another', 3600))
        self.assertFalse(k.fresh(dict(row, at=time.time()+300), self.p.fp, 3600))
        self.assertFalse(k.fresh(dict(row, fallback=True), self.p.fp, 3600))

    def test_worker_timeout_is_not_success(self):
        (self.root / 'config.yaml').touch()
        args = unittest.mock.Mock(profile=None, trial=False, scheduled=False, force=True)
        with patch.object(k, 'ROOT', self.root), patch.object(k, 'STATE', self.root), \
             patch.object(k, 'available', return_value=True), \
             patch.object(subprocess, 'check_output', return_value=b'["python3"]'), \
             patch.object(subprocess, 'run', side_effect=subprocess.TimeoutExpired('worker', 1)):
            self.assertEqual(k.run(args), 1)
        data = json.loads((self.root / 'status.json').read_bytes())
        self.assertEqual(data['profiles']['default']['_worker'], 'TimeoutExpired')
        self.assertEqual(data['errors'], 1)


    def test_expiring_anthropic_token_is_recovered_before_workers(self):
        (self.root / 'config.yaml').touch()
        args = unittest.mock.Mock(profile=None, trial=False, scheduled=False, force=True)
        events = []

        def recover(*a):
            events.append('recover')
            return True

        def worker(*a, **kw):
            events.append('worker')
            raise subprocess.TimeoutExpired('worker', 1)

        with patch.object(k, 'ROOT', self.root), patch.object(k, 'STATE', self.root), \
             patch.object(k, 'available', return_value=True), \
             patch.object(subprocess, 'check_output', return_value=b'["python3"]'), \
             patch.object(k, 'recover_anthropic_token', side_effect=recover), \
             patch.object(subprocess, 'run', side_effect=worker):
            k.run(args)
        self.assertEqual(events, ['recover', 'worker'])

    def test_recover_anthropic_token_is_bounded_and_never_raises(self):
        with patch.object(subprocess, 'run',
                          return_value=subprocess.CompletedProcess(['p'], 0)) as run:
            self.assertTrue(k.recover_anthropic_token('p', {'HOME': '/x'}))
            cmd = run.call_args.args[0]
            self.assertEqual(cmd[:4], ['p', '-I', '-B', '-c'])
            self.assertIn('refresh_anthropic_token_for_failed_key', cmd[4])
        for rc in (1, 3):
            with patch.object(subprocess, 'run',
                              return_value=subprocess.CompletedProcess(['p'], rc)):
                self.assertFalse(k.recover_anthropic_token('p', {}))
        with patch.object(subprocess, 'run', side_effect=subprocess.TimeoutExpired('p', 1)):
            self.assertFalse(k.recover_anthropic_token('p', {}))


if __name__ == '__main__':
    unittest.main()
