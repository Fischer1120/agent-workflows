"""Run a bounded task through the installed Codex app-server protocol."""
from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import threading
import time


LUNA_DEFAULTS = {'model': 'gpt-6-luna', 'requested_effort': 'max',
                 'requested_service_tier': 'fast'}
SANDBOX_TYPES = {'read-only': 'readOnly', 'workspace-write': 'workspaceWrite'}


def write_json(path: Path, data: dict) -> None:
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n')
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


class AppServer:
    def __init__(self, cwd: str, model: str, effort: str | None, service_tier: str):
        binary = shutil.which('codex')
        if not binary:
            raise RuntimeError('找不到已安装的 codex CLI')
        fast = service_tier == 'fast'
        args = [binary, 'app-server', '--stdio',
                '-c', f'service_tier={json.dumps(service_tier)}',
                '-c', f'model={json.dumps(model)}',
                '-c', f'features.fast_mode={json.dumps(fast)}',
                '-c', 'features.multi_agent=false']
        if effort is not None:
            args.extend(('-c', f'model_reasoning_effort={json.dumps(effort)}'))
        self.proc = subprocess.Popen(args, cwd=cwd, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     text=True, bufsize=1)
        self.inbox = queue.Queue()
        self.pending = []
        self.counter = 0
        def read():
            try:
                for line in self.proc.stdout:
                    try:
                        self.inbox.put(json.loads(line))
                    except json.JSONDecodeError:
                        continue
            finally:
                self.inbox.put(None)
        threading.Thread(target=read, daemon=True).start()

    def send(self, obj):
        self.proc.stdin.write(json.dumps(obj, ensure_ascii=False) + '\n')
        self.proc.stdin.flush()

    def receive(self, deadline):
        try:
            item = self.inbox.get(timeout=max(0.001, deadline - time.monotonic()))
        except queue.Empty:
            raise TimeoutError('Codex 请求超时')
        if item is None:
            raise RuntimeError('Codex app-server 已退出')
        return item

    def request(self, method, params, timeout=30):
        self.counter += 1
        request_id = self.counter
        self.send({'id': request_id, 'method': method, 'params': params})
        deadline = time.monotonic() + timeout
        while True:
            msg = self.receive(deadline)
            if msg.get('id') == request_id and ('result' in msg or 'error' in msg):
                if 'error' in msg:
                    raise RuntimeError(f'{method}: {msg["error"].get("message", "RPC error")}')
                return msg['result']
            self.pending.append(msg)

    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)


def run(job_dir: Path):
    job = json.loads((job_dir / 'job.json').read_text())
    backend = job.get('backend', 'luna')
    requested = {key: job.get(key, default if backend == 'luna' else None)
                 for key, default in LUNA_DEFAULTS.items()}
    model = requested['model']
    effort = requested['requested_effort']
    service_tier = requested['requested_service_tier']
    review = job.get('phase') == 'review'
    approval_policy = 'never' if review else 'on-request'
    state = {'status': 'running', 'backend': backend, **requested,
             'started_at': time.time()}
    write_json(job_dir / 'status.json', state)
    server = None
    try:
        if review and (backend != 'astra' or job['sandbox'] != 'read-only'
                       or model != job.get('final_reviewer') or not effort):
            raise RuntimeError('独立验收必须使用指定的审查模型、推理强度和只读沙箱')
        if backend == 'luna' and (effort != 'max' or service_tier != 'fast'):
            raise RuntimeError('Luna 派发需要 max 推理强度和 Fast 服务档')
        if backend != 'luna' and service_tier != 'default':
            raise RuntimeError('此派发路径需要默认服务档')
        expected_sandbox = SANDBOX_TYPES[job['sandbox']]
        server = AppServer(job['cwd'], model, effort, service_tier)
        server.request('initialize', {'clientInfo': {'name': 'codex_workflow',
                                                     'version': '1.0.0'}})
        server.send({'method': 'initialized', 'params': {}})
        config = {'features.multi_agent': False, 'features.fast_mode': service_tier == 'fast'}
        if effort is not None:
            config['model_reasoning_effort'] = effort
        response = server.request('thread/start', {
            'model': model, 'serviceTier': service_tier, 'cwd': job['cwd'],
            'sandbox': job['sandbox'], 'approvalPolicy': approval_policy,
            'approvalsReviewer': 'user',
            'ephemeral': True,
            'developerInstructions': '只完成给定简报，不重新分流、不启动子代理或 DSH。需要新权限或业务判断时停止并回报。',
            'config': config})
        actual = {key: response.get(key) for key in
                  ['model', 'reasoningEffort', 'serviceTier', 'cwd', 'sandbox',
                   'approvalPolicy', 'approvalsReviewer']}
        state['effective'] = actual
        state['thread_id'] = response['thread']['id']
        write_json(job_dir / 'status.json', state)
        if actual['model'] != model:
            raise RuntimeError(f'运行时未接受指定模型 {model}，任务未执行')
        accepted_tiers = ('fast', 'priority') if service_tier == 'fast' else ('default', None)
        if actual['serviceTier'] not in accepted_tiers:
            raise RuntimeError(f'运行时未接受指定服务档 {service_tier}，任务未执行')
        if effort is not None and actual['reasoningEffort'] != effort:
            raise RuntimeError(f'运行时未接受指定推理强度 {effort}，任务未执行')
        if (not isinstance(actual['sandbox'], dict) or
                actual['sandbox'].get('type') != expected_sandbox):
            raise RuntimeError('运行时未接受指定沙箱，任务未执行')
        if Path(actual['cwd']).resolve() != Path(job['cwd']).resolve():
            raise RuntimeError('运行时项目目录不匹配，任务未执行')
        if actual['approvalPolicy'] != approval_policy or actual['approvalsReviewer'] != 'user':
            raise RuntimeError('运行时审批策略不匹配，任务未执行')
        prompt = (job_dir / 'brief.txt').read_text(encoding='utf-8')
        # Use the verified thread settings without overriding them on the turn.
        turn = server.request('turn/start', {
            'threadId': state['thread_id'], 'input': [{'type': 'text', 'text': prompt}]})
        state['turn_id'] = turn['turn']['id']
        write_json(job_dir / 'status.json', state)
        deadline = time.monotonic() + job.get('timeout', 2700)
        messages = []
        while True:
            msg = server.pending.pop(0) if server.pending else server.receive(deadline)
            if 'id' in msg and 'method' in msg:
                # No approval or user-input channel exists in this detached worker.
                # End the worker and leave the decision with the dispatching parent.
                state['status'] = 'needs_attention'
                state['request_method'] = msg['method']
                state['error'] = '子任务需要权限或用户输入，请由派发的旗舰档接回处理'
                break
            method, params = msg.get('method'), msg.get('params', {})
            if params.get('threadId') != state['thread_id']:
                continue
            if method == 'item/completed' and params.get('turnId') == state['turn_id']:
                item = params.get('item', {})
                if item.get('type') == 'agentMessage' and item.get('phase') != 'commentary':
                    messages.append(item.get('text', ''))
            if method == 'turn/completed' and params.get('turn', {}).get('id') == state['turn_id']:
                final_turn = params['turn']
                state['turn_status'] = final_turn['status']
                state['status'] = 'completed' if final_turn['status'] == 'completed' else 'failed'
                if final_turn.get('error'):
                    state['error'] = final_turn['error'].get('message', 'Codex turn failed')
                break
        if state['status'] == 'completed':
            if any(message.strip() for message in messages):
                (job_dir / 'result.txt').write_text('\n\n'.join(messages) + '\n', encoding='utf-8')
                os.chmod(job_dir / 'result.txt', 0o600)
            else:
                state.update(status='needs_attention', error='Codex 轮次结束但未返回可验收的结果')
    except Exception as exc:
        state.update(status='failed', error=str(exc))
    finally:
        if server:
            server.close()
        state['finished_at'] = time.time()
        write_json(job_dir / 'status.json', state)
