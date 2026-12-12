#!/usr/bin/env python3
"""Check the live Codex catalog. Only explicit apply modes write settings."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile


def version(slug, family):
    match = re.fullmatch(r'gpt-(\d+(?:\.\d+)*)-' + family, slug)
    return tuple(map(int, match[1].split('.'))) if match else ()


def select(models, family, pin=None):
    candidates = [item['slug'] for item in models
                  if item.get('visibility') == 'list'
                  and version(item.get('slug', ''), family)
                  and (pin is None or pin == item['slug'])]
    if not candidates:
        raise ValueError(f'No listed stable {family} matching the requested version')
    return max(candidates, key=lambda slug: version(slug, family))


def resolve(settings):
    proc = subprocess.run(['codex', 'debug', 'models'], capture_output=True,
                          encoding='utf-8', timeout=45, check=True)
    data = json.loads(proc.stdout)
    catalog = data if isinstance(data, list) else data['models']
    pins = settings.get('pinned_models', {})
    if not isinstance(pins, dict) or set(pins) - {'astra', 'sol'} or not all(
            isinstance(value, str) and value for value in pins.values()):
        raise ValueError('Invalid pinned_models')
    models = {family: select(catalog, family, pins.get(family))
              for family in ('astra', 'sol')}
    for family, key in [('terra', 'fast_model'), ('luna', 'luna_model')]:
        models[family] = select(catalog, family, settings[key])
        if models[family] != settings[key]:
            raise ValueError(f'Invalid {key}')
    return models


def upgrade(current, family, models, pins):
    if not version(current, family):
        raise ValueError(f'Unexpected model family for {family}, refusing to overwrite')
    if family not in pins and version(current, family) > version(models[family], family):
        raise ValueError(f'Refusing catalog downgrade for {family}')
    return models[family]


def update_config(raw, models, pins, migrate):
    import tomllib  # Only global writes require Python 3.11+.
    source = raw.decode('utf-8')
    expected = tomllib.loads(source)
    if expected.get('model_provider', 'openai') != 'openai':
        raise ValueError('Custom provider, keeping existing defaults')
    main = expected.get('model', '')
    if migrate and version(main, 'sol'):
        expected['model'] = models['astra']
    else:
        expected['model'] = upgrade(main, 'astra', models, pins)
    agents = expected.get('agents', {})
    sub = agents.get('default_subagent_model', '')
    if version(sub, 'sol'):
        agents['default_subagent_model'] = upgrade(sub, 'sol', models, pins)
    lines = source.splitlines(keepends=True)
    table = ''
    for i, line in enumerate(lines):
        if line.lstrip().startswith('['):
            table = line.split('#', 1)[0].strip()
        if table == '':
            key, value = 'model', expected['model']
        elif table == '[agents]' and version(sub, 'sol'):
            key, value = 'default_subagent_model', agents['default_subagent_model']
        else:
            continue
        pattern = r"""^(\s*""" + key + r"""\s*=\s*)(['"])gpt-[\d.]+-(?:sol|astra)\2"""
        lines[i] = re.sub(pattern, lambda m: m[1] + m[2] + value + m[2], line)
    result = ''.join(lines)
    if tomllib.loads(result) != expected:
        raise ValueError('Unrecognized TOML layout, nothing changed')
    return result.encode('utf-8')


def read_file(path):
    if not path.is_file() or any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError(f'Expected a regular file without symlinks: {path.name}')
    return path.read_bytes()


def stage(path, data, suffix, mode):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.' + path.name + '.',
                                     suffix=suffix, delete=False) as tmp:
        os.fchmod(tmp.fileno(), mode)
        tmp.write(data)
        tmp.flush()
        os.fsync(tmp.fileno())
        return Path(tmp.name)


def commit(changes):
    pending, done = [], []
    try:
        for path, old, new in changes:
            if read_file(path) != old:
                raise RuntimeError(f'{path.name} changed concurrently')
            if old != new:
                mode = path.stat().st_mode & 0o777
                backup = stage(path, old, '.bak', 0o600)
                pending.append((path, old, new, mode, backup, stage(path, new, '.tmp', mode)))
        for path, old, new, mode, backup, tmp in pending:
            if read_file(path) != old:
                raise RuntimeError(f'{path.name} changed concurrently')
            os.replace(tmp, path)
            done.append((path, new, mode, backup))
    except BaseException:
        for path, new, mode, backup in reversed(done):
            if read_file(path) == new:
                os.replace(stage(path, backup.read_bytes(), '.tmp', mode), path)
        raise
    finally:
        for *_, tmp in pending:
            if tmp.is_file() and not tmp.is_symlink():
                tmp.unlink()


def run(settings_path, config=None, apply=False, migrate=False):
    raw = read_file(settings_path)
    settings = json.loads(raw)
    models = resolve(settings)
    if not apply:
        return models
    pins = settings.get('pinned_models', {})
    changes = []
    if config is not None:
        original = read_file(config)
        changes.append((config, original, update_config(original, models, pins, migrate)))
    for key, family in [('coordinator', 'astra'), ('final_reviewer', 'astra'),
                        ('medium_model', 'sol')]:
        settings[key] = upgrade(settings[key], family, models, pins)
    updated = (json.dumps(settings, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    commit(changes + [(settings_path, raw, updated)])
    return models


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--apply-workflow', action='store_true', help='Only update adjacent workflow.json')
    mode.add_argument('--apply-defaults', action='store_true', help='Also sync existing Codex defaults')
    parser.add_argument('--migrate-sol', action='store_true', help='Explicitly move the main model from Sol to Astra')
    args = parser.parse_args()
    if args.migrate_sol and not args.apply_defaults:
        parser.error('--migrate-sol requires --apply-defaults')
    home = Path(os.environ.get('CODEX_HOME') or '~/.codex').expanduser().absolute()
    try:
        result = run(Path(__file__).absolute().with_name('workflow.json'),
                     home / 'config.toml' if args.apply_defaults else None,
                     args.apply_workflow or args.apply_defaults, args.migrate_sol)
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, AttributeError,
            ImportError, subprocess.SubprocessError) as exc:
        parser.exit(1, f'Model synchronization failed: {exc}\n')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
