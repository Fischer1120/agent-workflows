#!/usr/bin/env python3
"""Run offline checks for the public workflow bundle without calling models."""
from pathlib import Path
import argparse
import json
import os
import re
import subprocess
import sys

from check_public import inspect_public

ROOT = Path(__file__).resolve().parents[1]

def inspect():
    errors = []
    count = inspect_public(ROOT)
    skills = sorted((ROOT / '.agents/skills').glob('*/SKILL.md'))
    if len(skills) != 4:
        errors.append('Expected four deployable workflow skills')
    for skill in skills:
        text = skill.read_text(encoding='utf-8')
        frontmatter = re.match(r'^---\n([\s\S]*?)\n---(?:\n|$)', text)
        if (not frontmatter or
                not re.search(r'^name:\s*\S', frontmatter[1], re.M) or
                not re.search(r'^description:\s*\S', frontmatter[1], re.M)):
            errors.append(f'Missing skill frontmatter: {skill.relative_to(ROOT)}')
    for name in ('humanizer', 'humanizer-zh'):
        if not (ROOT / '.agents/skills' / name / 'LICENSE').is_file():
            errors.append(f'Missing upstream license: {name}')
    optional = sorted((ROOT / 'optional/superpowers/skills').glob('*/SKILL.md'))
    if len(optional) != 15 or not (ROOT / 'optional/superpowers/LICENSE').is_file():
        errors.append('Expected complete licensed Superpowers skill snapshot')
    if errors:
        raise RuntimeError('\n'.join(errors))
    print(json.dumps({'public_files_checked': count, 'skills': len(skills),
                      'optional_skills': len(optional),
                      'personal_paths': 0, 'credential_patterns': 0}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--staged', action='store_true',
                        help='scan the contents to be committed from the Git index')
    args = parser.parse_args()
    try:
        if args.staged:
            count = inspect_public(ROOT, staged=True)
            print(f'Publication check passed for {count} Git index files.', flush=True)
            return 0
        inspect()
    except (OSError, RuntimeError, ValueError) as error:
        if not isinstance(error, RuntimeError):
            error = 'Unable to read the publication inputs.'
        print(error, file=sys.stderr)
        return 1
    subprocess.run([sys.executable,
                    '.agents/skills/humanizer/scripts/validate-package.py'],
                   cwd=ROOT, check=True)
    for folder in ('tests/workflow', 'tests'):
        subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', folder,
                        '-p', 'test_*.py', '-v'], cwd=ROOT, check=True,
                       env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
    for script in ('test_install.py', 'test_read_catalog.py'):
        subprocess.run([sys.executable, str(Path('tools/dsh-codex-import') / script), '-v'],
                       cwd=ROOT, check=True,
                       env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
    print('Offline workflow checks passed.', flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
