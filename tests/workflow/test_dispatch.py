"""Offline tests for workflow routing, independent review, and job receipts."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / ".agents/skills/codex-tiered-workflow/scripts"))

import argparse
import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from unittest import mock

import dispatch
import dsh_bridge


class DispatchSubmitTests(unittest.TestCase):
    def setUp(self):
        # Dedicated per-test root; cleanup never removes anything recursively.
        self.root = Path(tempfile.mkdtemp(prefix='dispatch-tests-')).resolve()
        self.addCleanup(self.cleanup)
        self.project = self.root / 'project'
        self.project.mkdir()
        self.runs = self.root / 'runs'
        self.brief = self.root / 'brief.txt'
        self.brief.write_text('完成任务。', encoding='utf-8')
        self.calls = []

    def cleanup(self):
        root = self.root
        for path in sorted(root.rglob('*'), key=lambda item: len(item.parts), reverse=True):
            resolved = path.resolve()
            if root not in resolved.parents:
                raise AssertionError(f'temporary path escaped test root: {resolved}')
            if resolved.is_dir():
                resolved.rmdir()
            else:
                resolved.unlink()
        root.rmdir()

    def args(self, **overrides):
        values = {
            'backend': 'dsh', 'speed_priority': False, 'phase': 'execute',
            'cwd': str(self.project), 'project_title': '测试项目',
            'task_title': '测试子任务', 'brief_file': str(self.brief),
            'runs_dir': str(self.runs), 'sandbox': 'read-only', 'timeout': 2700,
            'dsh_model': None, 'dsh_preset': None,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def fake_submit(self, cwd, content, session_id, client_message_id, **kwargs):
        self.calls.append(('submit', session_id, content, kwargs))
        return {'accepted': True, 'sessionId': session_id,
                'clientMessageId': client_message_id}

    def run_submit(self, args):
        with mock.patch.object(dsh_bridge, 'submit', side_effect=self.fake_submit):
            return dispatch.submit(args)

    def read_job(self, result):
        return json.loads(Path(result['job_file']).read_text())

    def read_prompt(self, result):
        return (Path(result['job_file']).parent / 'brief.txt').read_text()

    def test_speed_priority_defaults_to_terra_and_astra_reviewer(self):
        with mock.patch.object(dispatch.subprocess, 'Popen') as popen:
            result = self.run_submit(self.args(backend=None, speed_priority=True))
        job = self.read_job(result)
        self.assertEqual(job['backend'], 'terra')
        self.assertIs(job['speed_priority'], True)
        self.assertEqual(job['phase'], 'execute')
        self.assertEqual(job['final_reviewer'], 'gpt-6.3-astra')
        self.assertEqual(job['model'], 'gpt-6.1-terra')
        self.assertEqual(result['model'], job['model'])
        self.assertIn('由未参与实现的旗舰档子代理独立验收', self.read_prompt(result))
        self.assertEqual(self.calls, [])
        popen.assert_called_once()

    def test_explicit_speed_priority_dsh_marks_dsh_reviewer(self):
        result = self.run_submit(self.args(backend='dsh', speed_priority=True))

        job = self.read_job(result)
        self.assertEqual(job['backend'], 'dsh')
        self.assertIs(job['speed_priority'], True)
        self.assertEqual(job['phase'], 'execute')
        self.assertEqual(job['final_reviewer'], 'dsh')
        for key in ('speed_priority', 'phase', 'final_reviewer'):
            self.assertEqual(result[key], job[key])
        prompt = self.read_prompt(result)
        self.assertIn('另一 DSH 会话独立验收', prompt)
        self.assertIn('未参与实现', prompt)
        self.assertNotIn('由未参与实现的旗舰档子代理独立验收', prompt)
        submits = [call for call in self.calls if call[0] == 'submit']
        self.assertEqual(len(submits), 1)
        self.assertEqual(submits[0][1], job['session_id'])
        self.assertEqual(submits[0][3]['sandbox'], 'read-only')

    def test_ordinary_dsh_keeps_existing_prompt_with_astra_review(self):
        result = self.run_submit(self.args())

        job = self.read_job(result)
        self.assertEqual(job['backend'], 'dsh')
        self.assertIs(job['speed_priority'], False)
        self.assertEqual(job['final_reviewer'], 'gpt-6.3-astra')
        expected = (f'Codex 项目：测试项目\n子任务：测试子任务\n'
                    f'共享项目目录：{self.project}\n'
                    '你接受旗舰档主模型的任务分派，只执行这份简报，不启动其他模型或重新分配任务。'
                    '保留用户与其他执行者的修改。只操作简报允许的文件；需要新权限或关键判断时停止并回报。'
                    '完成后给出结果、实际文件路径、验证证据和未解决事项，由未参与实现的旗舰档子代理独立验收。\n\n'
                    '完成任务。')
        self.assertEqual(self.read_prompt(result), expected)
        self.assertEqual(result['final_reviewer'], 'gpt-6.3-astra')

    def test_ordinary_luna_behavior_is_preserved(self):
        with mock.patch.object(dispatch.subprocess, 'Popen') as popen:
            result = dispatch.submit(self.args(backend='luna'))

        job = self.read_job(result)
        self.assertEqual(job['backend'], 'luna')
        self.assertIs(job['speed_priority'], False)
        self.assertEqual(job['final_reviewer'], 'gpt-6.3-astra')
        self.assertEqual(job['model'], 'gpt-6-luna')
        self.assertEqual(job['requested_effort'], 'max')
        self.assertEqual(job['requested_service_tier'], 'fast')
        self.assertIn('由未参与实现的旗舰档子代理独立验收', self.read_prompt(result))
        self.assertEqual([call for call in self.calls if call[0] == 'submit'], [])
        self.assertEqual(popen.call_count, 1)
        self.assertIn('_codex-worker', popen.call_args.args[0])

    def test_explicit_execution_uses_configured_tier_models(self):
        settings = {'coordinator': 'custom-coordinator', 'coordinator_effort': 'high',
                    'medium_model': 'custom-medium', 'fast_model': 'custom-fast'}
        with mock.patch.object(dispatch, 'read_workflow_settings', return_value=settings), \
                mock.patch.object(dispatch.subprocess, 'Popen'):
            for backend, model, effort in [('astra', 'custom-coordinator', 'high'),
                                           ('sol', 'custom-medium', None),
                                           ('terra', 'custom-fast', None)]:
                with self.subTest(backend=backend):
                    result = self.run_submit(self.args(backend=backend))
                    job = self.read_job(result)
                    self.assertEqual(job['model'], model)
                    self.assertEqual(job['requested_effort'], effort)
                    self.assertEqual(job['requested_service_tier'], 'default')
        self.assertEqual(self.calls, [])

    def test_missing_settings_keep_default_reviewer_for_submit_and_old_receipt(self):
        fake_dispatch_path = self.root / 'dispatch.py'
        with mock.patch.object(dispatch, '__file__', str(fake_dispatch_path)), \
                mock.patch.object(dispatch.subprocess, 'Popen'):
            for backend in dispatch.BACKENDS:
                with self.subTest(backend=backend):
                    result = self.run_submit(self.args(backend=backend))
                    self.assertEqual(result['final_reviewer'], 'gpt-6.3-astra')
                    job_path = Path(result['job_file'])
                    job = self.read_job(result)
                    del job['final_reviewer']
                    job_path.write_text(json.dumps(job))
                    self.assertEqual(dispatch.summary(job_path.parent)['final_reviewer'],
                                     'gpt-6.3-astra')

    def test_legacy_dsh_speed_receipt_keeps_dsh_reviewer(self):
        result = self.run_submit(self.args(backend='dsh', speed_priority=True))
        job_path = Path(result['job_file'])
        job = self.read_job(result)
        del job['final_reviewer']
        job_path.write_text(json.dumps(job))
        self.assertEqual(dispatch.summary(job_path.parent)['final_reviewer'], 'dsh')

    def test_configured_reviewer_is_saved_without_changing_old_receipts(self):
        fake_dispatch_path = self.root / 'dispatch.py'
        settings = fake_dispatch_path.with_name('workflow.json')
        settings.write_text(json.dumps({'final_reviewer': 'gpt-6.2-sol',
                                        'dsh_model': 'configured-model'}))
        with mock.patch.object(dispatch, '__file__', str(fake_dispatch_path)), \
                mock.patch.object(dispatch.subprocess, 'Popen'):
            result = self.run_submit(self.args())
            self.assertEqual(self.read_job(result)['final_reviewer'], 'gpt-6.2-sol')
            self.assertEqual(self.calls[-1][3]['model'], 'configured-model')
            review = self.run_submit(self.args(backend=None, phase='review'))
            self.assertEqual(review['model'], 'gpt-6.2-sol')
            self.assertEqual(review['requested_effort'], 'xhigh')
            self.assertEqual(review['requested_service_tier'], 'default')
            settings.write_text('{broken')
            self.assertEqual(dispatch.summary(Path(result['job_file']).parent)['final_reviewer'],
                             'gpt-6.2-sol')

    def test_invalid_settings_leave_no_job_or_backend_call(self):
        fake_dispatch_path = self.root / 'dispatch.py'
        fake_dispatch_path.with_name('workflow.json').write_text('{broken')
        with mock.patch.object(dispatch, '__file__', str(fake_dispatch_path)):
            with self.assertRaises(json.JSONDecodeError):
                self.run_submit(self.args())
        self.assertFalse(self.runs.exists())
        self.assertEqual(self.calls, [])

    def test_luna_multimodal_is_rejected_before_worker_starts(self):
        with mock.patch.object(dispatch.subprocess, 'Popen') as popen:
            with self.assertRaisesRegex(ValueError, '交回旗舰档'):
                self.run_submit(self.args(backend='luna', multimodal=True))
        popen.assert_not_called()
        self.assertEqual(self.calls, [])
        self.assertFalse(self.runs.exists())

    def test_incompatible_tiers_are_rejected_before_any_backend_call(self):
        with mock.patch.object(dispatch.subprocess, 'Popen') as popen:
            for backend, phase, speed in [('luna', 'execute', True),
                                          ('astra', 'execute', True),
                                          ('sol', 'execute', True),
                                          ('sol', 'review', False),
                                          ('terra', 'review', True),
                                          ('luna', 'review', False)]:
                with self.subTest(backend=backend, phase=phase):
                    with self.assertRaises(ValueError):
                        self.run_submit(self.args(backend=backend, phase=phase, speed_priority=speed))
        popen.assert_not_called()
        self.assertEqual(self.calls, [])
        self.assertFalse(self.runs.exists())

    def test_dsh_options_never_select_dsh_implicitly(self):
        with mock.patch.object(dispatch.subprocess, 'Popen') as popen:
            with self.assertRaisesRegex(ValueError, '--backend dsh'):
                self.run_submit(self.args(backend=None, speed_priority=True, dsh_model='dsh-option'))
        popen.assert_not_called()
        self.assertEqual(self.calls, [])
        self.assertFalse(self.runs.exists())

    def test_ordinary_dsh_multimodal_is_rejected_before_read_or_backend(self):
        with mock.patch.object(dispatch.subprocess, 'Popen') as popen:
            with self.assertRaisesRegex(ValueError, '交回旗舰档'):
                self.run_submit(self.args(multimodal=True, brief_file=str(self.root / 'missing')))
        self.assertEqual(self.calls, [])
        popen.assert_not_called()
        self.assertFalse(self.runs.exists())

    def test_speed_priority_multimodal_rejects_execute_and_review(self):
        with mock.patch.object(dispatch.subprocess, 'Popen') as popen:
            for phase in ('execute', 'review'):
                with self.subTest(phase=phase):
                    with self.assertRaisesRegex(ValueError, '交回旗舰档'):
                        self.run_submit(self.args(backend=None, speed_priority=True,
                                                  phase=phase, multimodal=True,
                                                  brief_file=str(self.root / 'missing')))
                    self.assertEqual(self.calls, [])
                    self.assertFalse(self.runs.exists())
        popen.assert_not_called()

    def test_cli_multimodal_flag_rejects_before_creating_job(self):
        result = subprocess.run(
            [sys.executable, str(Path(dispatch.__file__).resolve()), 'submit',
             '--backend', 'dsh', '--multimodal', '--cwd', str(self.project),
             '--task-title', '测试', '--brief-file', str(self.root / 'missing'),
             '--runs-dir', str(self.runs)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn('交回旗舰档', json.loads(result.stderr)['error'])
        self.assertFalse(self.runs.exists())

    def test_dsh_review_without_speed_priority_is_rejected(self):
        with self.assertRaises(ValueError):
            self.run_submit(self.args(backend='dsh', speed_priority=False, phase='review'))
        self.assertEqual(self.calls, [])
        self.assertFalse(self.runs.exists())

    def test_review_rejects_writable_sandbox(self):
        with self.assertRaises(ValueError):
            self.run_submit(self.args(backend=None, speed_priority=True, phase='review',
                                      sandbox='workspace-write'))
        self.assertEqual(self.calls, [])
        self.assertFalse(self.runs.exists())

    def test_astra_review_defaults_to_read_only_and_speed_does_not_change_model(self):
        with mock.patch.object(dispatch.subprocess, 'Popen') as popen:
            for speed in (False, True):
                with self.subTest(speed=speed):
                    result = self.run_submit(self.args(backend=None, phase='review', speed_priority=speed))
                    job = self.read_job(result)
                    self.assertEqual(job['backend'], 'astra')
                    self.assertEqual(job['model'], 'gpt-6.3-astra')
                    self.assertEqual(job['sandbox'], 'read-only')
                    self.assertEqual(job['requested_effort'], 'xhigh')
                    self.assertEqual(job['requested_service_tier'], 'default')
                    self.assertIn('只依据成品和任务要求进行独立验收', self.read_prompt(result))
        self.assertEqual(popen.call_count, 2)
        self.assertEqual(self.calls, [])

    def test_explicit_dsh_review_prompt_is_independent(self):
        result = self.run_submit(self.args(backend='dsh', speed_priority=True,
                                           phase='review', sandbox='read-only'))

        job = self.read_job(result)
        self.assertEqual(job['backend'], 'dsh')
        self.assertIs(job['speed_priority'], True)
        self.assertEqual(job['phase'], 'review')
        self.assertEqual(job['final_reviewer'], 'dsh')
        self.assertEqual(job['sandbox'], 'read-only')
        prompt = self.read_prompt(result)
        self.assertIn('通过/不通过', prompt)
        self.assertIn('不修改文件', prompt)
        self.assertIn('不追加旗舰档或低端档复核', prompt)
        self.assertNotIn('Sol 独立验收', prompt)
        self.assertNotIn('由未参与实现的旗舰档子代理独立验收', prompt)

    def test_two_submits_use_independent_sessions_without_history(self):
        first = self.run_submit(self.args(backend='dsh', speed_priority=True))
        second = self.run_submit(self.args(backend='dsh', speed_priority=True,
                                           phase='review', sandbox='read-only'))

        first_job = self.read_job(first)
        second_job = self.read_job(second)
        self.assertNotEqual(first_job['session_id'], second_job['session_id'])
        self.assertNotEqual(first['job_id'], second['job_id'])
        submits = [call for call in self.calls if call[0] == 'submit']
        self.assertEqual(len(submits), 2)
        self.assertNotEqual(submits[0][1], submits[1][1])
        second_prompt = self.read_prompt(second)
        self.assertNotIn(first['job_id'], second_prompt)
        self.assertNotIn('旗舰档子代理独立验收', second_prompt)

    def test_legacy_cli_backend_form_still_works(self):
        argv = ['dispatch.py', 'submit', '--backend', 'dsh', '--cwd', str(self.project),
                '--project-title', '测试项目', '--task-title', '测试子任务',
                '--brief-file', str(self.brief), '--runs-dir', str(self.runs)]
        stdout = io.StringIO()
        with mock.patch.object(sys, 'argv', argv), \
                mock.patch.object(dsh_bridge, 'submit', side_effect=self.fake_submit), \
                contextlib.redirect_stdout(stdout):
            dispatch.main()
        result = json.loads(stdout.getvalue())
        self.assertEqual(result['backend'], 'dsh')
        self.assertIs(result['speed_priority'], False)
        self.assertEqual(result['phase'], 'execute')
        self.assertEqual(result['final_reviewer'], 'gpt-6.3-astra')

    def test_dsh_preflight_rejection_is_terminal(self):
        with mock.patch.object(dsh_bridge, 'submit',
                                  side_effect=dsh_bridge.SubmissionRejected('permission changed')), \
                mock.patch.object(dsh_bridge, 'status') as status:
            result = dispatch.submit(self.args())
            self.assertEqual(result['status'], 'failed')
            self.assertEqual(result['error'], 'permission changed')
            dispatch.refresh_dsh(Path(result['job_file']).parent)
        status.assert_not_called()

    def test_codex_worker_launch_error_does_not_leave_a_starting_job(self):
        with mock.patch.object(dispatch.subprocess, 'Popen', side_effect=OSError('launch failed')):
            result = self.run_submit(self.args(backend='sol'))
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['error'], 'launch failed')

    def test_dsh_requires_an_answer_and_does_not_refetch_terminal_result(self):
        for answer in ('独立验收通过', ' \n '):
            with self.subTest(answer=answer):
                result = self.run_submit(self.args(backend='dsh', speed_priority=True, phase='review'))
                job_dir = Path(result['job_file']).parent
                previous_result = job_dir / 'result.txt'
                previous_result.write_text('旧结果', encoding='utf-8')
                self.assertNotIn('result_preview', dispatch.summary(job_dir))
                remote = {'status': 'idle', 'terminal': True, 'outcome': 'done', 'answer': answer}
                with mock.patch.object(dsh_bridge, 'status', return_value=remote) as status:
                    first = dispatch.refresh_dsh(job_dir)
                    self.assertEqual(dispatch.refresh_dsh(job_dir), first)
                status.assert_called_once()
                result = dispatch.summary(job_dir)
                if answer.strip():
                    self.assertEqual(result['status'], 'completed')
                    self.assertEqual(result['result_preview'], answer)
                else:
                    self.assertEqual(result['status'], 'needs_attention')
                    self.assertNotIn('result_preview', result)
                    self.assertNotIn('result_file', result)

    def test_ordinary_cli_without_backend_still_fails(self):
        argv = ['dispatch.py', 'submit', '--cwd', str(self.project),
                '--task-title', '测试子任务', '--brief-file', str(self.brief)]
        stderr = io.StringIO()
        with mock.patch.object(sys, 'argv', argv), contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as raised:
                dispatch.main()
        self.assertEqual(raised.exception.code, 1)
        error = json.loads(stderr.getvalue())
        self.assertEqual(error['status'], 'error')
        self.assertIn('--backend', error['error'])
        self.assertFalse(self.runs.exists())


if __name__ == '__main__':
    unittest.main()
