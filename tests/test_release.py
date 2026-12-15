"""Verify the release checklist and source filters without contacting services."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import install
from check_public import check_release


class ReleaseTests(unittest.TestCase):
    def test_release_requires_current_case_review(self):
        docs = {name: (ROOT / name).read_bytes() for name in
                ('VERSION', 'bundle.json', 'CHANGELOG.md', 'docs/workflow-cases.md')}
        check_release(docs)
        docs['docs/workflow-cases.md'] = b'## 0.0.1\n'
        with self.assertRaises(RuntimeError):
            check_release(docs)

    def test_install_does_not_copy_local_material_or_follow_source_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / '.gitignore').write_bytes((ROOT / '.gitignore').read_bytes())
            base = root / '.agents/skills/example'
            base.mkdir(parents=True)
            for name in ('SKILL.md', 'config.toml', '.env', 'private.bak', 'private.log'):
                (base / name).write_bytes(b'example')
            with patch.object(install, 'SOURCE_ROOT', root), patch.object(
                    install, 'SOURCE_SKILLS', base.parent):
                self.assertEqual([str(path) for path, _ in install.source_skill_files('example')],
                                 ['SKILL.md'])
                (base / 'alias').symlink_to(root / '.gitignore')
                with self.assertRaises(install.InstallError):
                    install.source_skill_files('example')

    def test_role_defaults_and_managed_instructions_agree(self):
        skill = ROOT / '.agents/skills/codex-tiered-workflow'
        roles = json.loads((skill / 'scripts/workflow.json').read_bytes())
        self.assertEqual(roles['coordinator'], roles['final_reviewer'])
        self.assertEqual(roles['bundle_version'],(ROOT/'VERSION').read_text().strip())
        self.assertEqual(roles['coordinator_effort'],'medium')
        self.assertEqual(roles['review_effort'],'high')
        for doc in (ROOT / 'AGENTS.md', ROOT / 'templates/global.AGENTS.md',
                    ROOT / 'templates/project.AGENTS.md', skill / 'SKILL.md'):
            text = doc.read_text(encoding='utf-8')
            for key in ('coordinator', 'medium_model', 'fast_model'):
                self.assertIn(roles[key], text)
