"""Exercise catalog selection and safe updates without reaching a live account."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / ".agents/skills/codex-tiered-workflow/scripts"))
import resolve_models as resolver


class ResolverTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.settings = Path(root.name).resolve() / 'workflow.json'
        self.config = self.settings.with_name('config.toml')
        self.data = json.loads(Path(resolver.__file__).with_name('workflow.json').read_bytes())
        self.data['dsh_model'] = 'local-choice'
        self.settings.write_text(json.dumps(self.data), encoding='utf-8')
        self.original = ('model = "gpt-6.3-astra" # keep\r\nservice_tier="default"\r\n'
                         '[agents]\r\ndefault_subagent_model = "gpt-6.2-sol"\r\n'
                         '[profiles.other]\r\nmodel = "gpt-6.3-astra"\r\n').encode()
        self.config.write_bytes(self.original)
        self.catalog = [{'slug': 'gpt-' + slug, 'visibility': 'list'} for slug in (
            '6.3-astra', '6.4-astra', '6.2-sol', '6.9-sol', '6.10-sol', '7-sol-preview',
            '6.1-terra', '6-luna', '7-luna')]
        self.catalog.append({'slug': 'gpt-8-sol', 'visibility': 'hide'})
        mock = patch.object(subprocess, 'run')
        self.cli = mock.start()
        self.addCleanup(mock.stop)
        self.cli.return_value.stdout = json.dumps({'models': self.catalog})

    def test_preview_pins_and_fixed_fast_models(self):
        original = self.settings.read_bytes()
        info = resolver.run(self.settings)
        self.assertEqual(info['astra'],'gpt-6.4-astra')
        self.assertEqual(info['sol'],'gpt-6.10-sol')
        self.assertEqual(info['terra'],'gpt-6.1-terra')
        self.assertEqual(info['active_profile'],'sol')
        self.assertNotIn('luna',info)
        self.assertEqual(self.settings.read_bytes(), original)
        self.data['pinned_models'] = {'astra': 'gpt-6.3-astra'}
        self.settings.write_text(json.dumps(self.data))
        resolver.run(self.settings, apply=True)
        result = json.loads(self.settings.read_bytes())
        self.assertEqual(result['astra_model'], 'gpt-6.3-astra')
        self.assertEqual(result['medium_model'], 'gpt-6.10-sol')
        self.assertEqual(self.config.read_bytes(), self.original)

    def test_unavailable_pin_and_downgrade_do_not_write(self):
        for pins in ({'astra': 'gpt-8-astra'}, {'wrong': 'bad'}, {}):
            self.data.update(pinned_models=pins, coordinator='gpt-9-astra')
            raw = json.dumps(self.data).encode()
            self.settings.write_bytes(raw)
            with self.assertRaises(ValueError):
                resolver.run(self.settings, apply=True)
            self.assertEqual(self.settings.read_bytes(), raw)

    def test_symlinked_settings_are_rejected(self):
        alias = self.settings.with_name('alias')
        alias.symlink_to(self.settings)
        with self.assertRaises(ValueError):
            resolver.run(alias, apply=True)
        self.cli.assert_not_called()

    @unittest.skipIf(sys.version_info < (3, 11), 'Global TOML sync requires Python 3.11+')
    def test_global_upgrade_and_second_run_is_noop(self):
        resolver.run(self.settings, self.config, True)
        import tomllib
        config = tomllib.loads(self.config.read_text())
        self.assertEqual(config['model'], 'gpt-6.10-sol')
        self.assertEqual(config['model_reasoning_effort'], 'xhigh')
        self.assertEqual(config['agents']['default_subagent_model'], config['model'])
        self.assertEqual(config['agents']['default_subagent_reasoning_effort'], 'xhigh')
        self.assertIn(b'# keep\r\n',self.config.read_bytes())
        self.assertEqual(config['profiles']['other']['model'],'gpt-6.3-astra')
        result = json.loads(self.settings.read_bytes())
        self.assertEqual(result['coordinator'], result['final_reviewer'])
        self.assertEqual(result['dsh_model'], 'local-choice')
        with patch.object(os, 'replace') as replace:
            resolver.run(self.settings, self.config, True)
            replace.assert_not_called()

    @unittest.skipIf(sys.version_info < (3, 11), 'Global TOML sync requires Python 3.11+')
    def test_explicit_migration_and_provider_guard(self):
        sol = self.original.replace(b'6.3-astra', b'6.2-sol', 1)
        for raw in [sol.replace(b'6.2-sol',b'other'), b'model_provider="other"\n' + sol]:
            self.config.write_bytes(raw)
            with self.assertRaises(ValueError):
                resolver.run(self.settings, self.config, True, 'astra')
            self.assertEqual(self.config.read_bytes(), raw)
        self.config.write_bytes(sol)
        resolver.run(self.settings, self.config, True, 'astra')
        self.assertIn(b'gpt-6.4-astra', self.config.read_bytes())

    @unittest.skipIf(sys.version_info < (3, 11), 'Global TOML sync requires Python 3.11+')
    def test_second_failure_restores_both_files(self):
        original = self.settings.read_bytes()
        replace = os.replace

        def fail(source, target):
            if target == self.settings:
                raise PermissionError('denied')
            replace(source, target)
        with patch.object(os, 'replace', side_effect=fail), self.assertRaises(PermissionError):
            resolver.run(self.settings, self.config, True)
        self.assertEqual(self.config.read_bytes(), self.original)
        self.assertEqual(self.settings.read_bytes(), original)

    def test_auto_tie_manual_and_astra_returns(self):
        values = dict(astra='gpt-6.3-astra',sol='gpt-6.2-sol',terra='gpt-6.1-terra')
        for profile, active, effort in [('auto','astra','medium'),('sol','sol','xhigh')]:
            plan = resolver.plan(values,profile)
            self.assertEqual(plan['active_profile'], active)
            self.assertEqual(plan['coordinator_effort'], effort)
            self.assertEqual(plan['default_subagent_reasoning_effort'], effort)
        values['sol']='gpt-6.3-sol'
        self.assertEqual(resolver.plan(values)['active_profile'],'sol')
        values['astra']='gpt-6.4-astra'
        self.assertEqual(resolver.plan(values)['active_profile'],'astra')

    @unittest.skipIf(sys.version_info < (3,11),'Global TOML sync requires Python 3.11+')
    def test_profile_persists_and_can_return_to_auto(self):
        self.config.write_text('model="gpt-6.2-sol"\nmodel_reasoning_effort="max"\n[agents]')
        for profile, expected in [('astra','astra'),(None,'astra'),('auto','sol')]:
            result=resolver.run(self.settings,self.config,True,profile)
            self.assertEqual(result['active_profile'],expected)
            self.assertEqual(result['review_effort'],'high' if expected=='astra' else 'xhigh')
        resolver.run(self.settings,self.config,True,official=True)
        self.assertIsNone(json.loads(self.settings.read_bytes())['dsh_model'])
