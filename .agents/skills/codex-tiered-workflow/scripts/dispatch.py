#!/usr/bin/env python3
"""Route bounded work and reconcile DSH receipts between turns."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

from luna_worker import write_json


DEFAULT_COORDINATOR = 'gpt-6.3-astra'
DEFAULT_REVIEWER = DEFAULT_COORDINATOR
DEFAULT_MEDIUM_MODEL = 'gpt-6.2-sol'
DEFAULT_FAST_MODEL = 'gpt-6.1-terra'
BACKENDS = ('astra', 'sol', 'terra', 'dsh')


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


def route(args, settings):
    from resolve_models import plan, version
    models = {'astra': settings.get('astra_model', settings.get('coordinator', DEFAULT_COORDINATOR)),
              'sol': settings.get('medium_model', DEFAULT_MEDIUM_MODEL),
              'terra': settings.get('fast_model', DEFAULT_FAST_MODEL)}
    if any(not version(value, name) for name, value in models.items()):
        raise ValueError('工作流模型与指定系列不符')
    profile = plan(models, settings.get('profile', 'auto'))
    review = args.phase == 'review'
    backend = args.backend
    speed = args.speed_priority or getattr(args, 'simple', False)
    challenge = getattr(args, 'challenge', False)
    visual = getattr(args, 'multimodal', False)
    computer = getattr(args, 'computer_use', False)
    if challenge and computer:
        raise ValueError('将攻坚判断与电脑操控分开执行')
    if computer and visual:
        raise ValueError('拆分电脑操控与素材判断，分别使用原生 Terra 和 Astra')
    if review and args.sandbox != 'read-only':
        raise ValueError('review 阶段只允许 read-only 沙箱')
    if review and challenge:
        raise ValueError('独立验收使用固定验收强度')
    if review and computer:
        raise ValueError('Terra 负责交互操作，交互证据交独立 Astra 验收')
    daily = profile['active_profile']
    required = ('terra' if computer else 'astra' if visual or challenge else
                daily if review else 'dsh' if speed else None)
    if required and backend and backend != required:
        raise ValueError(f'此任务必须使用 {required}，不能指定 {backend}')
    backend = required or backend or (daily if getattr(args, 'command', '') == 'route' else None)
    if backend not in BACKENDS:
        raise ValueError('日常任务留在当前窗口。确需切换模型才指定 --backend')
    if backend == 'terra':
        computer = True
    if backend != 'dsh' and (getattr(args, 'dsh_model', None) or getattr(args, 'dsh_preset', None)):
        raise ValueError('DSH 参数只适用于 DSH 执行任务')
    effort = ('high' if backend == 'astra' and review else 'xhigh' if backend == 'sol'
              else 'xhigh' if challenge else 'medium' if backend in ('astra', 'terra') else None)
    override = getattr(args, 'effort', None)
    if override:
        allowed = ('xhigh', 'max', 'ultra') if challenge else ('medium', 'high') if visual else ()
        if review or backend != 'astra' or override not in allowed:
            raise ValueError('仅多模态或攻坚任务可以调整 Astra 强度')
        effort = override
    reviewer = models['astra'] if visual or computer else profile['final_reviewer']
    return dict(backend=backend, model=models.get(backend), requested_effort=effort,
                final_reviewer=reviewer, review_effort='high' if reviewer == models['astra'] else 'xhigh',
                native_only=visual or computer, phase=args.phase,
                new_agent=review or models.get(backend, 'dsh') != (getattr(args, 'current_model', None) or models[daily]))


def build_prompt(title, task_title, cwd, brief, phase):
    base = (f'Codex 项目：{title}\n子任务：{task_title}\n共享项目目录：{cwd}\n'
            '只执行这份简报，不启动其他模型，不递归派发。')
    if phase == 'review':
        return (base + '只依据成品和任务要求进行独立验收，不修改文件。给出通过或不通过的结论和必要证据。\n\n' + brief)
    return (base + '保留其他修改，只操作简报允许的文件。需要新权限或关键判断时停止并回报。'
            '完成后给出结果、实际文件路径、验证证据和未解决事项，由主窗口接收并安排独立验收。\n\n' + brief)


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _receipt(job_dir):
    job = json.loads((job_dir / 'job.json').read_bytes())
    state = json.loads((job_dir / 'status.json').read_bytes())
    if job['backend'] != 'dsh' or job['job_id'] != job_dir.name or job['session_id'] != job['job_id']:
        raise ValueError('任务标识与 DSH 回执目录不匹配')
    if state.get('sessionId', job['session_id']) != job['session_id']:
        raise ValueError('DSH 会话标识与任务不匹配')
    return job, state


def _result(job_dir, state):
    path = job_dir / 'result.txt'
    if (state['status'] != 'completed' or state.get('terminal') is not True
            or state.get('snapshotComplete') is False
            or state.get('outcome') != 'done' or not state.get('turnId')
            or path.is_symlink() or not path.is_file() or not path.read_bytes().strip()):
        return None
    digest = _digest(path)
    if state.get('result_sha256', digest) != digest:
        return None
    return digest


def _acknowledged(job_dir, job, state):
    path = job_dir / 'acceptance.json'
    if not path.is_file() or path.is_symlink():
        return False
    ack = json.loads(path.read_bytes())
    return (ack.get('job_id') == job['job_id'] and ack.get('turn_id') == state.get('turnId')
            and ack.get('sha256') and ack['sha256'] == _result(job_dir, state))


def accept(job_dir, digest):
    with locked(job_dir / '.status.lock'):
        job, state = _receipt(job_dir)
        if not digest or _result(job_dir, state) != digest:
            raise ValueError('没有与已读内容匹配的同轮 DSH 成果，请核对原任务')
        ack = dict(job_id=job['job_id'], turn_id=state['turnId'], sha256=digest)
        if not _acknowledged(job_dir, job, state):
            write_json(job_dir / 'acceptance.json', {**ack, 'checked_at': time.time()})
        return dict(status='acknowledged', **ack)


@contextmanager
def locked(path):
    from fcntl import LOCK_EX, flock
    with os.fdopen(os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), 'a') as lock:
        flock(lock, LOCK_EX)
        yield


def failed_before_or_after_turn(state):
    # In 1.3 only rejection before createAndStart had this exact two-field shape.
    legacy_rejection = set(state) == {'status', 'error'} and bool(state.get('error'))
    return state['status'] == 'failed' and (
        state.get('terminal') is True or state.get('rejected') is True or legacy_rejection)


def pending(cwd, base, refresh, only=None):
    """Reconcile persisted jobs before allocating a second session."""
    tasks = []
    for job_dir in ([only] if only else sorted(base.glob('cw-*'))):
        if job_dir.is_symlink():
            raise ValueError('回执目录不能是符号链接')
        if not job_dir.is_dir():
            continue
        try:
            if any((job_dir / name).is_symlink() for name in (
                    'job.json', 'status.json', 'result.txt', 'acceptance.json')):
                raise ValueError('回执文件不能是符号链接')
            job = json.loads((job_dir / 'job.json').read_bytes())
            if job['backend'] != 'dsh' or Path(job['cwd']) != cwd:
                continue
            job, state = _receipt(job_dir)
            if failed_before_or_after_turn(state):
                continue
            if _acknowledged(job_dir, job, state):
                continue
            if refresh and not _result(job_dir, state):
                state = refresh_dsh(job_dir)
                if _acknowledged(job_dir, job, state):
                    continue
            info = summary(job_dir)
            if info['status'] == 'failed' and state.get('terminal'):
                continue
            info.pop('result_preview', None)
            tasks.append(info)
        except (OSError, ValueError, KeyError, RuntimeError, TypeError) as exc:
            tasks.append(dict(status='needs_attention', job_file=str(job_dir / 'job.json'),
                              error=str(exc)))
    return tasks


def resume(cwd, base):
    root = runs_path(cwd, None)
    if not root.exists() and not base.exists():
        return dict(status='clear', tasks=[])
    with locked((root if root.exists() else base) / '.dispatch.lock'):
        tasks = reconcile(cwd, root, base, True)
    return dict(status='pending' if tasks else 'clear', tasks=tasks)


def reconcile(cwd, root, base, refresh):
    # Keep a per-project pointer to custom runs, so a resumed thread can find them.
    # Only inspect the exact job created for this project, never scan an external tree.
    tasks = pending(cwd, root, refresh)
    if root != base:
        tasks.extend(pending(cwd, base, refresh))
    for pointer in sorted(root.glob('dsh-*.json')):
        if pointer.is_symlink():
            raise ValueError('无效的回执索引')
        path = Path(json.loads(pointer.read_bytes())['job_dir'])
        if path.parent in (root, base):
            continue
        if (not path.is_absolute() or path.resolve() != path or not path.name.startswith('cw-')
                or pointer.name != f'dsh-{path.name}.json' or not path.is_dir()
                or path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077):
            raise ValueError('自定义回执目录缺失或权限异常，请核对原任务')
        tasks.extend(pending(cwd, path.parent, refresh, only=path))
    return tasks


def summary(job_dir: Path) -> dict:
    job = json.loads((job_dir / 'job.json').read_text())
    state_path = job_dir / 'status.json'
    state = json.loads(state_path.read_text()) if state_path.exists() else {'status': 'starting'}
    speed_priority = bool(job.get('speed_priority', False))
    result = {k: job.get(k) for k in ['job_id', 'backend', 'cwd', 'project_title', 'task_title']}
    result['speed_priority'] = speed_priority
    result['phase'] = job.get('phase', 'execute')
    result['final_reviewer'] = (job.get('final_reviewer') or
                                read_workflow_settings().get('final_reviewer', DEFAULT_REVIEWER))
    for key in ('model', 'requested_effort', 'requested_service_tier', 'review_effort', 'dsh_target'):
        if key in job:
            result[key] = job[key]
    result.update(state)
    result['job_file'] = str(job_dir / 'job.json')
    if result['status'] == 'completed':
        result_path = job_dir / 'result.txt'
        valid = result_path.is_file() and not result_path.is_symlink()
        if job['backend'] == 'dsh':
            _, checked = _receipt(job_dir)
            result['result_sha256'] = _result(job_dir, checked)
            result['acknowledged'] = bool(_acknowledged(job_dir, job, checked))
            if not result['result_sha256']:
                valid = False
        answer = result_path.read_text(encoding='utf-8') if valid else ''
        if answer.strip():
            result['result_file'] = str(result_path)
            result['result_preview'] = answer[-6000:]
        else:
            result.update(status='needs_attention', error='回执没有可验收的结果')
    return result


def refresh_dsh(job_dir: Path) -> dict:
    with locked(job_dir / '.status.lock'):
        return _refresh_dsh_locked(job_dir)


def _refresh_dsh_locked(job_dir: Path) -> dict:
    from dsh_bridge import status
    job, previous = _receipt(job_dir)
    if failed_before_or_after_turn(previous) or _result(job_dir, previous):
        return previous
    current = status(job['session_id'])
    # The adapter only reports completion after observing this session's turn.end.
    if (current.get('sessionId') != job['session_id']
            or (previous.get('turnId') and previous['turnId'] != current.get('turnId'))):
        raise ValueError('DSH 返回了不同的会话或轮次，保留原回执')
    if previous['status'] == 'completed':
        # Restore the same answer only. A different remote digest needs investigation.
        expected = previous.get('result_sha256')
        answer = current.get('answer')
        if (not current['terminal'] or current.get('outcome') != 'done'
                or not isinstance(answer, str) or not answer.strip()
                or current.get('needsAttention') or not current.get('turnId')
                or (expected and hashlib.sha256(answer.encode('utf-8')).hexdigest() != expected)):
            raise ValueError('无法从原轮次恢复匹配的正文，保留原回执')
    if current['terminal']:
        status_name = {'done': 'completed', 'failed': 'failed', 'interrupted': 'failed'}.get(
            current.get('outcome'), 'needs_attention')
    else:
        status_name = 'needs_attention' if current.get('needsAttention') else 'running'
    if current.get('needsAttention'):
        status_name = 'needs_attention'
    if previous['status'] == 'submission_unknown' and not current.get('turnId'):
        status_name = 'submission_unknown'
    state = {**current, 'dsh_status': current['status'], 'status': status_name}
    if previous.get('accepted'):
        state['accepted'] = previous['accepted']
    answer = state.pop('answer', '')
    if status_name == 'completed':
        if current.get('turnId') and isinstance(answer, str) and answer.strip():
            result = job_dir / 'result.txt'
            if result.is_symlink():
                raise ValueError('结果路径不能是符号链接')
            if result.exists() and result.read_bytes() != answer.encode('utf-8'):
                # Preserve any unexpected local bytes before restoring the original.
                backup = job_dir / ('result-' + uuid.uuid4().hex + '.bak')
                with backup.open('xb') as output:
                    os.fchmod(output.fileno(), 0o600)
                    output.write(result.read_bytes())
            temp = job_dir / ('result-' + uuid.uuid4().hex + '.tmp')
            with temp.open('x', encoding='utf-8', newline='') as output:
                os.fchmod(output.fileno(), 0o600)
                output.write(answer)
            os.replace(temp, result)
            state['result_sha256'] = _digest(job_dir / 'result.txt')
        else:
            state.update(status='needs_attention', error='DSH 轮次结束但未返回可验收的结果')
    write_json(job_dir / 'status.json', state)
    return state


def submit(args):
    settings = read_workflow_settings()
    decision = route(args, settings)
    backend = decision['backend']
    if decision['native_only']:
        raise ValueError('此任务必须使用宿主原生 ' + ('Terra' if backend == 'terra' else 'Astra'))
    if not decision['new_agent']:
        raise ValueError('同模型执行留在主窗口。仅切换时提供 --current-model')
    cwd = Path(args.cwd).expanduser().resolve(strict=True)
    if not cwd.is_dir():
        raise ValueError('cwd 必须是项目目录')
    base = runs_path(cwd, args.runs_dir)
    root = runs_path(cwd, None)
    root.mkdir(exist_ok=True, mode=0o700)
    with locked(root / '.dispatch.lock'):
        tasks = reconcile(cwd, root, base, False)
        if tasks:
            return dict(status='pending', tasks=tasks)
        return _submit(args, settings, decision, cwd, base)


def runs_path(cwd, runs_dir):
    base = Path(runs_dir).expanduser().absolute() if runs_dir else cwd / '.workflow-runs'
    if base.is_symlink():
        raise ValueError('回执目录不能是符号链接')
    return base.resolve()


def _submit(args, settings, decision, cwd, base):
    backend = decision['backend']
    phase = args.phase
    speed_priority = args.speed_priority
    brief_path = Path(args.brief_file).expanduser().resolve(strict=True)
    brief = brief_path.read_text(encoding='utf-8').strip()
    if not brief:
        raise ValueError('任务简报为空')
    if len(brief.encode()) > 1024 * 1024:
        raise ValueError('简报超过 1 MiB，请改用必要资料的文件路径')
    reviewer = decision['final_reviewer']
    model_settings = (dict(dsh_target=settings.get('dsh_target', 'v4.1f1214'))
                      if backend == 'dsh' else dict(model=decision['model'],
                      requested_effort=decision['requested_effort'], requested_service_tier='default'))
    title = args.project_title or project_title(cwd)
    job_id = 'cw-' + uuid.uuid4().hex
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    job_dir = base / job_id
    job_dir.mkdir(mode=0o700)
    job = {'job_id': job_id, 'backend': backend, 'cwd': str(cwd),
           'project_title': title, 'task_title': args.task_title,
           'speed_priority': speed_priority, 'phase': phase,
           'final_reviewer': reviewer, 'review_effort': decision['review_effort'],
           'parent_thread_id': os.environ.get('CODEX_THREAD_ID'),
           'sandbox': args.sandbox, 'timeout': args.timeout,
           'session_id': job_id, 'client_message_id': job_id + '-initial',
           'created_at': time.time(), **model_settings}
    write_json(job_dir / 'job.json', job)
    prompt = build_prompt(title, args.task_title, cwd, brief, phase)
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
        model = args.dsh_model or settings.get('dsh_model')
        # Persist identifiers before RPC: uncertain delivery is never retried with a new id.
        root = runs_path(cwd, None)
        if root != base:
            write_json(root / f'dsh-{job_id}.json', {'job_dir': str(job_dir)})
        with locked(job_dir / '.status.lock'):
            _send_dsh(args, job, job_dir, prompt, model)
    return summary(job_dir)


def _send_dsh(args, job, job_dir, prompt, model):
    from dsh_bridge import SubmissionRejected, submit as dsh_submit
    cwd = job['cwd']
    job_id = job['job_id']
    write_json(job_dir / 'status.json', {'status': 'submitting'})
    try:
        response = dsh_submit(str(cwd), prompt, job_id, job['client_message_id'],
                              model=model, preset=args.dsh_preset, sandbox=args.sandbox)
        write_json(job_dir / 'status.json', {'status': 'running', 'accepted': response})
    except SubmissionRejected as exc:
        write_json(job_dir / 'status.json', {'status': 'failed', 'rejected': True, 'error': str(exc)})
    except Exception as exc:
        write_json(job_dir / 'status.json', {'status': 'submission_unknown', 'error': str(exc)})



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    for command in ('submit', 'route'):
        p = sub.add_parser(command)
        p.add_argument('--backend', choices=BACKENDS)
        p.add_argument('--speed-priority', action='store_true', help='速度优先文本交 DSH')
        p.add_argument('--simple', action='store_true', help='重复文本工作交 DSH')
        p.add_argument('--computer-use', action='store_true', help='仅限原生 Terra')
        p.add_argument('--multimodal', action='store_true', help='仅限原生 Astra')
        p.add_argument('--challenge', action='store_true', help='Astra 攻坚')
        p.add_argument('--effort', choices=['medium', 'high', 'xhigh', 'max', 'ultra'])
        p.add_argument('--phase', choices=['execute', 'review'], default='execute')
        p.add_argument('--sandbox', choices=['read-only', 'workspace-write'], default='read-only')
        p.add_argument('--current-model')
        if command == 'submit':
            submit_parser = p
    p = submit_parser
    p.add_argument('--cwd', default=str(Path.cwd()))
    p.add_argument('--project-title')
    p.add_argument('--task-title', required=True)
    p.add_argument('--brief-file', required=True)
    p.add_argument('--runs-dir')
    p.add_argument('--timeout', type=int, default=2700)
    p.add_argument('--dsh-model')
    p.add_argument('--dsh-preset')
    p = sub.add_parser('resume')
    p.add_argument('--cwd', default=str(Path.cwd()))
    p.add_argument('--runs-dir')
    p = sub.add_parser('accept')
    p.add_argument('--job-file', required=True)
    p.add_argument('--sha256', required=True)
    p = sub.add_parser('status')
    p.add_argument('--job-file', required=True)
    p = sub.add_parser('discover')
    sub.add_parser('_codex-worker').add_argument('job_dir')
    args = parser.parse_args()
    try:
        if args.command == '_codex-worker':
            from luna_worker import run
            run(Path(args.job_dir))
            return
        if args.command == 'submit':
            result = submit(args)
        elif args.command == 'route':
            result = route(args, read_workflow_settings())
        elif args.command == 'resume':
            cwd = Path(args.cwd).expanduser().resolve(strict=True)
            result = resume(cwd, runs_path(cwd, args.runs_dir))
        elif args.command == 'accept':
            result = accept(Path(args.job_file).expanduser().resolve(strict=True).parent, args.sha256)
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
