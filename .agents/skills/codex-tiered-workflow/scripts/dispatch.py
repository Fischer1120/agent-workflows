#!/usr/bin/env python3
"""Dispatch bounded tasks to a Codex model tier or an explicitly selected DSH bridge."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

from luna_worker import LUNA_DEFAULTS, write_json


DEFAULT_COORDINATOR = 'gpt-6.3-astra'
DEFAULT_REVIEWER = DEFAULT_COORDINATOR
DEFAULT_MEDIUM_MODEL = 'gpt-6.2-sol'
DEFAULT_FAST_MODEL = 'gpt-6.1-terra'
BACKENDS = ('astra', 'sol', 'terra', 'luna', 'dsh')


def read_workflow_settings() -> dict:
    try:
        settings = json.loads(Path(__file__).with_name('workflow.json').read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}
    if not isinstance(settings, dict):
        raise ValueError('workflow.json 必须是 JSON 对象')
    return settings


def project_title(cwd: Path) -> str:
    """Use the matching Codex project name; never infer from the focused UI."""
    path = Path.home() / '.codex/.codex-global-state.json'
    matches = []
    try:
        projects = json.loads(path.read_text()).get('local-projects', {})
        for project in projects.values():
            for root in project.get('rootPaths', []):
                resolved = Path(root).resolve()
                if cwd == resolved or resolved in cwd.parents:
                    matches.append((len(resolved.parts), project.get('name') or resolved.name))
    except (OSError, ValueError, TypeError):
        pass
    return max(matches, default=(0, cwd.name))[1]


def resolve_backend(args) -> str:
    """Choose defaults only for phases with a defined workflow route."""
    speed_priority = bool(getattr(args, 'speed_priority', False))
    phase = getattr(args, 'phase', 'execute')
    backend = getattr(args, 'backend', None)
    if backend is None:
        if phase == 'review':
            return 'astra'
        if speed_priority:
            return 'terra'
        raise ValueError('普通执行任务必须显式指定 --backend（astra、sol、terra、luna 或 dsh）')
    if backend not in BACKENDS:
        raise ValueError(f'不支持的后端：{backend}')
    return backend


def validate_phase(args, backend: str) -> None:
    """Reject unsupported combinations before a job directory or backend call exists."""
    speed_priority = bool(getattr(args, 'speed_priority', False))
    phase = getattr(args, 'phase', 'execute')
    if backend != 'dsh' and (getattr(args, 'dsh_model', None) or getattr(args, 'dsh_preset', None)):
        raise ValueError('--dsh-model 和 --dsh-preset 需要显式指定 --backend dsh')
    if phase == 'execute':
        if speed_priority and backend not in ('terra', 'dsh'):
            raise ValueError('速度优先执行只支持 Terra 或显式指定的 DSH 后端')
        return
    if phase != 'review':
        raise ValueError(f'不支持的任务阶段：{phase}')
    if backend != 'astra' and not (backend == 'dsh' and speed_priority):
        raise ValueError('review 阶段使用 Astra，显式 DSH 只支持速度优先验收')
    if args.sandbox != 'read-only':
        raise ValueError('review 阶段只允许 read-only 沙箱')


def setting(settings: dict, key: str, default: str) -> str:
    value = settings.get(key)
    if value is None:
        return default
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'workflow.json 的 {key} 必须是非空字符串')
    return value


def codex_settings(settings: dict, backend: str, phase: str, reviewer: str) -> dict:
    if backend == 'luna':
        effort = setting(settings, 'luna_effort', LUNA_DEFAULTS['requested_effort'])
        tier = setting(settings, 'luna_service_tier', LUNA_DEFAULTS['requested_service_tier'])
        if effort != 'max' or tier != 'fast':
            raise ValueError('Luna 派发需要 max 推理强度和 Fast 服务档')
        return {
            'model': setting(settings, 'luna_model', LUNA_DEFAULTS['model']),
            'requested_effort': effort,
            'requested_service_tier': tier,
        }

    effort = None
    if backend == 'astra':
        model = reviewer if phase == 'review' else setting(settings, 'coordinator', DEFAULT_COORDINATOR)
        effort = setting(settings, 'coordinator_effort', 'xhigh')
    elif backend == 'sol':
        model = setting(settings, 'medium_model', DEFAULT_MEDIUM_MODEL)
    else:
        model = setting(settings, 'fast_model', DEFAULT_FAST_MODEL)
    return {'model': model, 'requested_effort': effort, 'requested_service_tier': 'default'}


def build_prompt(title: str, task_title: str, cwd: Path, brief: str,
                 backend: str, speed_priority: bool, phase: str) -> str:
    base = (f'Codex 项目：{title}\n子任务：{task_title}\n'
            f'共享项目目录：{cwd}\n')
    if phase == 'review':
        review = (base +
                '你接受旗舰档主模型的任务分派，只执行这份独立验收简报，不启动其他模型或重新分配任务，'
                '也不自动派发后续任务。只依据成品和任务要求进行独立验收，不修改文件；'
                '给出通过/不通过结论和必要证据。')
        if backend == 'dsh':
            review += '不追加旗舰档或低端档复核。'
        return review + '\n\n' + brief
    header = base + '你接受旗舰档主模型的任务分派，只执行这份简报，不启动其他模型或重新分配任务。'
    if speed_priority and backend == 'dsh':
        return (header +
                '保留用户与其他执行者的修改。只操作简报允许的文件；需要新权限或关键判断时停止并回报。'
                '完成后给出结果、实际文件路径、验证证据和未解决事项，交给未参与实现的另一 DSH 会话独立验收，'
                '不再要求旗舰档复核。\n\n' + brief)
    return (header +
            '保留用户与其他执行者的修改。只操作简报允许的文件；需要新权限或关键判断时停止并回报。'
            '完成后给出结果、实际文件路径、验证证据和未解决事项，由未参与实现的旗舰档子代理独立验收。\n\n' + brief)


def summary(job_dir: Path) -> dict:
    job = json.loads((job_dir / 'job.json').read_text())
    state_path = job_dir / 'status.json'
    state = json.loads(state_path.read_text()) if state_path.exists() else {'status': 'starting'}
    speed_priority = bool(job.get('speed_priority', False))
    result = {k: job.get(k) for k in ['job_id', 'backend', 'cwd', 'project_title', 'task_title']}
    result['speed_priority'] = speed_priority
    result['phase'] = job.get('phase', 'execute')
    result['final_reviewer'] = job.get('final_reviewer') or (
        'dsh' if speed_priority and job['backend'] == 'dsh'
        else setting(read_workflow_settings(), 'final_reviewer', DEFAULT_REVIEWER)
    )
    for key in ('model', 'requested_effort', 'requested_service_tier'):
        if key in job:
            result[key] = job[key]
    result.update(state)
    result['job_file'] = str(job_dir / 'job.json')
    if result['status'] == 'completed':
        result_path = job_dir / 'result.txt'
        answer = result_path.read_text(encoding='utf-8') if result_path.is_file() else ''
        if answer.strip():
            result['result_file'] = str(result_path)
            result['result_preview'] = answer[-6000:]
        else:
            result.update(status='needs_attention', error='回执没有可验收的结果')
    return result


def refresh_dsh(job_dir: Path) -> dict:
    from fcntl import LOCK_EX, flock

    # Polls may overlap. Keep the previous-state check and all writes under one lock.
    with (job_dir / '.status.lock').open('a') as lock:
        flock(lock, LOCK_EX)
        return _refresh_dsh_locked(job_dir)


def _refresh_dsh_locked(job_dir: Path) -> dict:
    from dsh_bridge import status
    previous = json.loads((job_dir / 'status.json').read_text())
    if previous.get('terminal') or previous['status'] in ('completed', 'failed'):
        return previous

    job = json.loads((job_dir / 'job.json').read_text())
    current = status(job['session_id'])
    # The adapter only reports completion after observing this session's turn.end.
    if current['terminal']:
        status_name = 'completed' if current['outcome'] == 'done' else 'failed'
    else:
        status_name = 'needs_attention' if current.get('needsAttention') else 'running'
    state = {**current, 'dsh_status': current['status'], 'status': status_name}
    if previous.get('accepted'):
        state['accepted'] = previous['accepted']
    answer = state.pop('answer', '')
    if status_name == 'completed':
        if isinstance(answer, str) and answer.strip():
            (job_dir / 'result.txt').write_text(answer, encoding='utf-8')
            os.chmod(job_dir / 'result.txt', 0o600)
        else:
            state.update(status='needs_attention', error='DSH 轮次结束但未返回可验收的结果')
    write_json(job_dir / 'status.json', state)
    return state


def submit(args):
    if getattr(args, 'multimodal', False):
        raise ValueError('多模态任务请交回旗舰档，使用支持所需模态的宿主原生执行者')
    backend = resolve_backend(args)
    validate_phase(args, backend)
    speed_priority = bool(getattr(args, 'speed_priority', False))
    phase = getattr(args, 'phase', 'execute')
    cwd = Path(args.cwd).expanduser().resolve(strict=True)
    if not cwd.is_dir():
        raise ValueError('cwd 必须是项目目录')
    brief_path = Path(args.brief_file).expanduser().resolve(strict=True)
    brief = brief_path.read_text(encoding='utf-8').strip()
    if not brief:
        raise ValueError('任务简报为空')
    if len(brief.encode()) > 1024 * 1024:
        raise ValueError('简报超过 1 MiB，请改用必要资料的文件路径')
    settings = read_workflow_settings()
    reviewer = ('dsh' if backend == 'dsh' and speed_priority
                else setting(settings, 'final_reviewer', DEFAULT_REVIEWER))
    model_settings = {} if backend == 'dsh' else codex_settings(settings, backend, phase, reviewer)
    title = args.project_title or project_title(cwd)
    job_id = 'cw-' + uuid.uuid4().hex
    base = Path(args.runs_dir).expanduser().resolve() if args.runs_dir else cwd / '.workflow-runs'
    base.mkdir(parents=True, exist_ok=True)
    job_dir = base / job_id
    job_dir.mkdir(mode=0o700)
    job = {'job_id': job_id, 'backend': backend, 'cwd': str(cwd),
           'project_title': title, 'task_title': args.task_title,
           'speed_priority': speed_priority, 'phase': phase,
           'final_reviewer': reviewer,
           'parent_thread_id': os.environ.get('CODEX_THREAD_ID'),
           'sandbox': args.sandbox, 'timeout': args.timeout,
           'session_id': job_id, 'client_message_id': job_id + '-initial',
           'created_at': time.time(), **model_settings}
    write_json(job_dir / 'job.json', job)
    prompt = build_prompt(title, args.task_title, cwd, brief, backend, speed_priority, phase)
    (job_dir / 'brief.txt').write_text(prompt, encoding='utf-8')
    os.chmod(job_dir / 'brief.txt', 0o600)
    if backend != 'dsh':
        write_json(job_dir / 'status.json', {'status': 'starting'})
        try:
            with (job_dir / 'worker.log').open('a') as log:
                subprocess.Popen([sys.executable, str(Path(__file__).resolve()),
                                  '_codex-worker', str(job_dir)],
                                 stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                 start_new_session=True)
        except OSError as exc:
            write_json(job_dir / 'status.json', {'status': 'failed', 'error': str(exc)})
    else:
        from dsh_bridge import SubmissionRejected, submit as dsh_submit
        model = args.dsh_model or settings.get('dsh_model')
        # Persist identifiers before RPC: uncertain delivery is never retried with a new id.
        write_json(job_dir / 'status.json', {'status': 'submitting'})
        try:
            response = dsh_submit(str(cwd), prompt, job_id, job['client_message_id'],
                                  model=model, preset=args.dsh_preset, sandbox=args.sandbox)
            write_json(job_dir / 'status.json', {'status': 'running', 'accepted': response})
        except SubmissionRejected as exc:
            write_json(job_dir / 'status.json', {'status': 'failed', 'error': str(exc)})
        except Exception as exc:
            write_json(job_dir / 'status.json', {'status': 'submission_unknown', 'error': str(exc)})
    return summary(job_dir)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('submit')
    p.add_argument('--backend', choices=BACKENDS,
                   help='普通执行须显式指定档位；速度优先执行默认 terra；验收默认 astra')
    p.add_argument('--speed-priority', action='store_true',
                   help='速度优先执行使用 Terra；显式 DSH 时由另一 DSH 会话独立验收')
    p.add_argument('--multimodal', action='store_true',
                   help='任务需要图片、音频、视频或视觉判断，应使用宿主原生入口')
    p.add_argument('--phase', choices=['execute', 'review'], default='execute',
                   help='review 强制 read-only；DSH 验收需要同时显式指定 DSH 和速度优先')
    p.add_argument('--cwd', default=str(Path.cwd()))
    p.add_argument('--project-title')
    p.add_argument('--task-title', required=True)
    p.add_argument('--brief-file', required=True)
    p.add_argument('--runs-dir')
    p.add_argument('--sandbox', choices=['read-only', 'workspace-write'], default='read-only',
                   help='指定沙箱权限；DSH 从实时目录匹配权限预设')
    p.add_argument('--timeout', type=int, default=2700)
    p.add_argument('--dsh-model')
    p.add_argument('--dsh-preset')
    p = sub.add_parser('status')
    p.add_argument('--job-file', required=True)
    p = sub.add_parser('discover')
    sub.add_parser('_codex-worker', aliases=['_luna-worker']).add_argument('job_dir')
    args = parser.parse_args()
    try:
        if args.command in ('_codex-worker', '_luna-worker'):
            from luna_worker import run
            run(Path(args.job_dir))
            return
        if args.command == 'submit':
            result = submit(args)
        elif args.command == 'discover':
            from dsh_bridge import discover
            result = discover()
        else:
            job_file = Path(args.job_file).expanduser().resolve(strict=True)
            job = json.loads(job_file.read_text())
            if job['backend'] == 'dsh':
                refresh_dsh(job_file.parent)
            result = summary(job_file.parent)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except Exception as exc:
        print(json.dumps({'status': 'error', 'error': str(exc)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)


if __name__ == '__main__':
    main()
