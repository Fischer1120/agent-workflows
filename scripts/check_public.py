"""Check source files or the Git index for material that must stay local."""
import ast
from fnmatch import fnmatchcase
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess


# These two published documents are the installer templates. Pin their
# contents so notes without a formal correction ID are also rejected.
EMPTY_TEMPLATES = {
    'docs/corrections/index.md':
        'ba0bcc5a9699642ca8d0f47069d86c13b056c44568e031d5db147ef912517654',
    'docs/corrections/records.md':
        'b24d065188733f4de696b169d46ac87e93579efee246637c71f7ed4dcbfe9db6',
}
WORKFLOW = '.agents/skills/codex-tiered-workflow/scripts/workflow.json'
LOCAL_DSH_FIELDS = ('dsh_model', 'dsh_model_name', 'dsh_reasoning_effort', 'dsh_provider')
PERSONAL_PATH = re.compile(
    r'(?i)(?<![\w/.-])'
    r'(?:/(?:users|home)/|/[a-z]/users/|[a-z]:[\\/]+users[\\/]+)[^\W]'
)
CREDENTIAL = re.compile(
    r'(?:gh[opusr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}'
    r'|sk-[A-Za-z0-9_-]{32,}|-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----'
    r'|(?:AKIA|ASIA)[A-Z0-9]{16}|xox[baprs]-[A-Za-z0-9-]{16,}'
    r'|AIza[0-9A-Za-z_-]{35})'
)
CREDENTIAL_VALUE = re.compile(
    r'''(?i)(?:^|[\s{"'])(?:[\w-]+[_-])?'''
    r'''(?:api[_-]?key|(?:access|auth|refresh)[_-]?token|client[_-]?secret|password|secret[_-]?key)'''
    r'''["']?\s*[:=]\s*["']?([A-Za-z0-9+/_=-]{16,})'''
)
IMAGES = {
    '.png': b'\x89PNG\r\n\x1a\n',
    '.jpg': b'\xff\xd8\xff',
    '.jpeg': b'\xff\xd8\xff',
    '.gif': b'GIF8',
}


def read_rules(data):
    rules = []
    for line in data.decode('utf-8').splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        rule = line.removeprefix('!')
        pattern = rule.rstrip('/')
        parent, separator, name = pattern.rpartition('/')
        if ('\\' in pattern or '**' in pattern or any(char in parent for char in '*?[')):
            raise RuntimeError('Use .gitignore globs only in the final path component.')
        rules.append((parent.lstrip('/') if separator else None, name,
                      rule.endswith('/'), line.startswith('!')))
    return rules


def ignored_path(path, rules, directory=False):
    parts = PurePosixPath(path).parts
    for index, basename in enumerate(parts):
        parent = '/'.join(parts[:index])
        is_directory = index + 1 < len(parts) or directory
        match = False
        for rule_parent, name_pattern, directory_only, negated in rules:
            if directory_only and not is_directory:
                continue
            if (rule_parent is None or rule_parent == parent) and fnmatchcase(basename, name_pattern):
                match = not negated
        if match:
            return True
    return False


def git(root, *arguments, data=None):
    try:
        return subprocess.run(
            ['git', *arguments], cwd=root, input=data, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        raise RuntimeError(f'Unable to read Git data ({arguments[0]}).') from None


def index_files(root):
    entries = {}
    for record in git(root, 'ls-files', '--stage', '-z').split(b'\0'):
        if not record:
            continue
        metadata, path = record.split(b'\t', 1)
        mode, object_id, stage = metadata.split()
        if stage != b'0':
            raise RuntimeError('Resolve unmerged Git index entries before publishing.')
        if mode not in (b'100644', b'100755'):
            raise RuntimeError('Git index contains a link or another non-regular file.')
        entries[os.fsdecode(path)] = object_id
    if not entries:
        raise RuntimeError('The Git index has no public files.')

    objects = dict.fromkeys(entries.values())
    batch = BytesIO(git(root, 'cat-file', '--batch', data=b'\n'.join(objects) + b'\n'))
    for object_id in objects:
        header = batch.readline().split()
        if len(header) != 3 or header[:2] != [object_id, b'blob']:
            raise RuntimeError('Unable to read a staged file from the Git index.')
        size = int(header[2])
        objects[object_id] = batch.read(size)
        if len(objects[object_id]) != size or batch.read(1) != b'\n':
            raise RuntimeError('Incomplete staged file in Git output.')
    return {path: objects[object_id] for path, object_id in entries.items()}


def working_paths(root, rules):
    if (root / '.git').exists():
        paths = git(root, 'ls-files', '--cached', '--others', '--exclude-standard', '-z')
        return sorted({os.fsdecode(path) for path in paths.split(b'\0') if path})

    paths = []
    for folder, directories, filenames in os.walk(root):
        folder = Path(folder)
        for name in directories[:]:
            child = folder / name
            relative = child.relative_to(root).as_posix()
            if name == '.git' or ignored_path(relative, rules, directory=True):
                directories.remove(name)
            elif child.is_symlink():
                paths.append(relative)
                directories.remove(name)
        paths.extend(
            relative for name in filenames
            if not ignored_path(relative := (folder / name).relative_to(root).as_posix(), rules)
        )
    return sorted(paths)


def contains_credential(text):
    return CREDENTIAL.search(text) or any(
        not match[1].lower().startswith(('example', 'placeholder', 'replace', 'your_', 'dummy'))
        for match in CREDENTIAL_VALUE.finditer(text)
    )


def inspect_content(relative, data):
    suffix = PurePosixPath(relative).suffix.lower()
    errors = []
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        is_webp = suffix == '.webp' and data[:4] == b'RIFF' and data[8:12] == b'WEBP'
        if not is_webp and (suffix not in IMAGES or not data.startswith(IMAGES[suffix])):
            return ['File must be UTF-8 text or a supported image']
        text = data.decode('utf-8', errors='replace')
    if PERSONAL_PATH.search(text):
        errors.append('Personal absolute path')
    if contains_credential(text):
        errors.append('Possible credential')
    if relative in EMPTY_TEMPLATES:
        normalized = text.replace('\r\n', '\n').encode('utf-8')
        if sha256(normalized).hexdigest() != EMPTY_TEMPLATES[relative]:
            errors.append('Correction template must contain only the published blank template')
    if suffix == '.json':
        try:
            config = json.loads(text)
        except ValueError:
            errors.append('Invalid JSON')
        else:
            if isinstance(config, dict) and config.get('token') and 'host' in config and 'port' in config:
                errors.append('Private bridge endpoint in JSON')
            if relative == WORKFLOW and (
                not isinstance(config, dict) or
                any(config.get(field) is not None for field in LOCAL_DSH_FIELDS)
            ):
                errors.append('Live DSH selection in published configuration')
            if re.search(r'"selectionId"\s*:\s*"[^"<][^"]*"', text):
                errors.append('Live DSH selection in JSON')
    if suffix == '.py':
        try:
            ast.parse(text)
        except (SyntaxError, ValueError):
            errors.append('Invalid Python syntax')
    return errors


RELEASE_DOCS = ('VERSION', 'bundle.json', 'CHANGELOG.md', 'docs/workflow-cases.md')


def check_release(docs):
    if any(name not in docs for name in RELEASE_DOCS):
        raise RuntimeError('Missing release metadata or case review.')
    version = docs['VERSION'].decode('utf-8').strip()
    bundle = json.loads(docs['bundle.json'])
    if not re.fullmatch(r'\d+\.\d+\.\d+', version) or bundle.get('version') != version:
        raise RuntimeError('VERSION and bundle.json must name the same release.')
    if not isinstance(bundle.get('update_summary'), str) or not bundle['update_summary'].strip():
        raise RuntimeError('Missing user-facing update summary for the current release.')
    changelog = docs['CHANGELOG.md'].decode('utf-8').splitlines()
    if f"## {version} - {bundle.get('snapshot_date')}" not in changelog:
        raise RuntimeError('Missing dated changelog entry for the current release.')
    cases = docs['docs/workflow-cases.md'].decode('utf-8')
    review = re.search(r'^## ' + re.escape(version) + r' 一览[ \t]*\r?\n(.+?)(?=^## |\Z)',
                       cases, re.M | re.S)
    if not review or not review[1].strip():
        raise RuntimeError('Review workflow cases for the current release.')


def inspect_public(root, staged=False):
    if staged:
        if not (root / '.git').exists():
            raise RuntimeError('The staged check requires a Git checkout.')
        files = index_files(root)
        ignore_data = files.get('.gitignore')
        if ignore_data is None:
            raise RuntimeError('Missing .gitignore in the Git index.')
        paths = files
    else:
        ignore_file = root / '.gitignore'
        if ignore_file.is_symlink():
            raise RuntimeError('The publication rules must be a regular .gitignore file.')
        ignore_data = ignore_file.read_bytes()
    rules = read_rules(ignore_data)
    if not staged:
        paths = working_paths(root, rules)

    errors = []
    count = 0
    checked = set()
    release_docs = {}
    for relative in paths:
        if ignored_path(relative, rules):
            errors.append('Forbidden publication path (name omitted)')
            continue
        if PERSONAL_PATH.search('/' + relative) or contains_credential(relative):
            errors.append('Sensitive publication filename (name omitted)')
            continue
        label = ascii(relative)
        if staged:
            data = files[relative]
        else:
            path = root / relative
            try:
                linked = path.is_symlink() or path.resolve() != path
            except (OSError, RuntimeError):
                linked = True
            if linked:
                errors.append(f'Non-regular public file: {label}')
                continue
            if not path.exists():
                continue
            if not path.is_file():
                errors.append(f'Non-regular public file: {label}')
                continue
            data = path.read_bytes()
        count += 1
        checked.add(relative)
        if relative in RELEASE_DOCS:
            release_docs[relative] = data
        errors.extend(f'{error}: {label}' for error in inspect_content(relative, data))

    for required in (*EMPTY_TEMPLATES, WORKFLOW):
        if required not in checked:
            errors.append(f'Missing public file: {required}')
    if errors:
        raise RuntimeError('\n'.join(dict.fromkeys(errors)))
    check_release(release_docs)
    return count
