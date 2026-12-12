"""Exercise source-archive and staged publication checks with synthetic data."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from check_public import EMPTY_TEMPLATES, WORKFLOW, RELEASE_DOCS, inspect_public


class PublicCheckTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        for relative in ('.gitignore', *EMPTY_TEMPLATES, WORKFLOW, *RELEASE_DOCS):
            target = self.root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / relative, target)
        # The fixture reserves these fields for deployment-machine values.
        self.write(WORKFLOW, '{"dsh_model": null}')

    def write(self, relative, content):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')
        return path

    def git(self, *args):
        subprocess.run(['git', *args], cwd=self.root, check=True, capture_output=True)

    def init_git(self):
        if shutil.which('git') is None:
            self.skipTest('Git is unavailable')
        self.git('init', '-q')
        self.git('add', '.')

    def test_source_archive_ignores_local_material(self):
        for relative in ('.env.production', 'auth.json', 'config.toml',
                         'docs/corrections/records.private.md', '.checks/run.txt',
                         'docs/corrections/unpublished.md',
                         '.workflow-runs/job.json', 'docs/private/item.md',
                         'docs/status.bak', 'docs/status.tmp',
                         'tools/dsh-codex-import/manifest.json'):
            path = self.write(relative, 'local data')
            path.write_bytes(b'\xff')
        self.write('.env.example', 'API_KEY=<placeholder>')
        self.assertEqual(inspect_public(self.root), 5 + len(RELEASE_DOCS))

    def test_detects_staged_value_hidden_by_clean_worktree(self):
        self.init_git()
        secret = 'gh' + 'p_' + 'Z' * 36
        locations = (
            '/'.join(('', 'Users', 'private-person', 'project')),
            '/'.join(('', 'home', 'private-person', 'project')),
            '\\'.join(('C:', 'Users', 'private-person', 'project')),
        )
        self.write('notes.md', '\n'.join((secret, *locations)))
        self.git('add', 'notes.md')
        self.write('notes.md', 'Published note.')
        self.assertEqual(inspect_public(self.root), 5 + len(RELEASE_DOCS))
        with self.assertRaisesRegex(RuntimeError, 'Personal absolute path') as failure:
            inspect_public(self.root, staged=True)
        message = str(failure.exception)
        self.assertIn('Possible credential', message)
        self.assertNotIn(secret, message)
        self.assertNotIn('private-person', message)

    def test_blocks_force_added_local_paths(self):
        self.init_git()
        paths = ('.checks/local-results.txt', 'docs/corrections/unpublished.md')
        for relative in paths:
            self.write(relative, 'local data')
        self.assertEqual(inspect_public(self.root), 4 + len(RELEASE_DOCS))
        self.git('add', '-f', *paths)
        for staged in (False, True):
            with self.subTest(staged=staged), self.assertRaisesRegex(
                RuntimeError, 'Forbidden publication path'
            ):
                inspect_public(self.root, staged=staged)

    def test_custom_runs_and_bridge_files_stay_private(self):
        self.init_git()
        for name in ('.agents-anywhere/dsh-bridge/endpoint.json', 'endpoint.json',
                     'custom/cw-example/content.md', 'brief.txt', 'job.json',
                     'status.json', 'result.txt', 'review-brief.txt'):
            with self.subTest(name=name):
                self.write(name, 'local content')
                self.git('check-ignore', name)
                self.assertEqual(inspect_public(self.root), 4 + len(RELEASE_DOCS))
                self.git('add', '-f', name)
                with self.assertRaisesRegex(RuntimeError, 'Forbidden publication path'):
                    inspect_public(self.root, staged=True)
                self.git('update-index', '--force-remove', name)

    def test_renamed_private_endpoint_is_detected(self):
        self.write('connection.json', json.dumps({'host': 'localhost', 'port': 1, 'token': 'synthetic'}))
        with self.assertRaisesRegex(RuntimeError, 'Private bridge endpoint'):
            inspect_public(self.root)

    def test_rejects_additions_to_either_blank_template(self):
        for relative in EMPTY_TEMPLATES:
            with self.subTest(relative=relative):
                original = (self.root / relative).read_text(encoding='utf-8')
                self.write(relative, original + '\nPrivate notes without an index entry.\n')
                with self.assertRaisesRegex(RuntimeError, 'published blank template'):
                    inspect_public(self.root)
                self.write(relative, original)

    def test_rejects_live_dsh_selection_in_index(self):
        self.init_git()
        local_selection = 'machine-specific-model'
        self.write(WORKFLOW, json.dumps({'dsh_model': local_selection}))
        self.git('add', WORKFLOW)
        self.write(WORKFLOW, '{"dsh_model": null}')
        self.assertEqual(inspect_public(self.root), 4 + len(RELEASE_DOCS))
        with self.assertRaisesRegex(RuntimeError, 'Live DSH selection') as failure:
            inspect_public(self.root, staged=True)
        self.assertNotIn(local_selection, str(failure.exception))


if __name__ == '__main__':
    unittest.main()
