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
    models['terra'] = select(catalog, 'terra', settings['fast_model'])
    return models


def plan(models, profile='auto'):
    if profile not in ('auto', 'astra', 'sol'):
        raise ValueError('Unknown profile')
    # A new Sol that has caught up with Astra restores the Sol daily profile.
    daily = profile
    if daily == 'auto':
        daily = ('sol' if version(models['sol'], 'sol') >= version(models['astra'], 'astra')
                 else 'astra')
    effort = 'medium' if daily == 'astra' else 'xhigh'
    return dict(profile=profile, active_profile=daily, coordinator=models[daily],
                coordinator_effort=effort, default_subagent_model=models[daily],
                default_subagent_reasoning_effort=effort, final_reviewer=models[daily],
                review_effort='high' if daily == 'astra' else 'xhigh',
                astra_model=models['astra'], medium_model=models['sol'], fast_model=models['terra'])


def upgrade(current, family, models, pins):
    if not version(current, family):
        raise ValueError(f'Unexpected model family for {family}, refusing to overwrite')
    if family not in pins and version(current, family) > version(models[family], family):
        raise ValueError(f'Refusing catalog downgrade for {family}')
    return models[family]


def check_managed(slug, models, pins):
    for family in ('astra', 'sol'):
        if version(slug, family):
            upgrade(slug, family, models, pins)
            return
    raise ValueError('Unmanaged model family, refusing to overwrite')


def update_config(raw, models, pins, route):
    import tomllib
    source = raw.decode('utf-8')
    expected = tomllib.loads(source)
    if expected.get('model_provider', 'openai') != 'openai':
        raise ValueError('Custom provider, keeping existing defaults')
    agents = expected.setdefault('agents', {})
    for slug in (expected.get('model'), agents.get('default_subagent_model')):
        if slug is not None:
            check_managed(slug, models, pins)
    main = {'model': route['coordinator'], 'model_reasoning_effort': route['coordinator_effort']}
    sub = {key: route[key] for key in ('default_subagent_model', 'default_subagent_reasoning_effort')}
    expected.update(main)
    agents.update(sub)
    newline = '\r\n' if '\r\n' in source else '\n'
    lines = source.splitlines(keepends=True)
    table, agents_index = '', None
    for i, line in enumerate(lines):
        if line.lstrip().startswith('['):
            table = line.split('#', 1)[0].strip()
            if table == '[agents]':
                agents_index = i + 1
        remaining = main if table == '' else sub if table == '[agents]' else {}
        for key in list(remaining):
            pattern = r"""^(\s*""" + key + r"""\s*=\s*)(['"])[^'"]*\2"""
            line, count = re.subn(pattern, lambda m: m[1]+m[2]+remaining[key]+m[2], line)
            if count:
                lines[i] = line
                remaining.pop(key)
                break
    if sub and agents_index is None:
        lines.append(newline + '[agents]' + newline)
        agents_index = len(lines)
    if sub and not lines[agents_index-1].endswith('\n'):
        lines[agents_index-1] += newline
    for index, fields in ((agents_index, sub), (0, main)):
        if fields:
            lines[index:index] = [f'{key} = "{val}"{newline}' for key, val in fields.items()]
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


def run(settings_path, config=None, apply=False, profile=None, official=False):
    raw = read_file(settings_path)
    settings = json.loads(raw)
    models = resolve(settings)
    pins = settings.get('pinned_models', {})
    route = plan(models, profile or settings.get('profile', 'auto'))
    for key in ('coordinator', 'final_reviewer', 'medium_model', 'astra_model'):
        if key in settings:
            check_managed(settings[key], models, pins)
    if not apply:
        return {**models, **route}
    changes = []
    if config is not None:
        original = read_file(config)
        changes.append((config, original, update_config(original, models, pins, route)))
    settings.update(route)
    if official:
        settings.update(dsh_model=None, dsh_provider=None, dsh_model_name=None,
                        dsh_reasoning_effort=None, dsh_default_source='official-first',
                        dsh_target='v4.1f1214', dsh_alias='1017')
    updated = (json.dumps(settings, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    commit(changes + [(settings_path, raw, updated)])
    return {**models, **route}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--apply-workflow', action='store_true', help='Only update adjacent workflow.json')
    mode.add_argument('--apply-defaults', action='store_true', help='Also sync Codex model and effort defaults')
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument('--profile', choices=('auto', 'astra', 'sol'))
    choice.add_argument('--migrate-sol', action='store_true', help='Legacy alias for --profile astra')
    parser.add_argument('--prefer-official', action='store_true', help='Clear the old DSH provider pin')
    args = parser.parse_args()
    if args.prefer_official and not (args.apply_defaults or args.apply_workflow):
        parser.error('--prefer-official requires an apply mode')
    home = Path(os.environ.get('CODEX_HOME') or '~/.codex').expanduser().absolute()
    try:
        result = run(Path(__file__).absolute().with_name('workflow.json'),
                     home / 'config.toml' if args.apply_defaults else None,
                     args.apply_workflow or args.apply_defaults,
                     'astra' if args.migrate_sol else args.profile, args.prefer_official)
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, AttributeError,
            ImportError, subprocess.SubprocessError) as exc:
        parser.exit(1, f'Model synchronization failed: {exc}\n')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
