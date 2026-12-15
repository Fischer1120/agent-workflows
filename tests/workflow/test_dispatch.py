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

    def test_text_speed_and_repetition_use_dsh_and_independent_review(self):
        for kind in ('speed_priority', 'simple'):
            with self.subTest(kind=kind):
                result = self.run_submit(self.args(backend=None, **{kind: True}))
                job = self.read_job(result)
                self.assertEqual(job['backend'], 'dsh')
                self.assertEqual(job['final_reviewer'], 'gpt-6.3-astra')
                self.assertEqual(job['review_effort'], 'high')
                self.assertEqual(job['session_id'], result['job_id'])
                self.assertIn('由主窗口接收并安排独立验收', self.read_prompt(result))
                self.assertEqual(self.calls[-1][3]['sandbox'], 'read-only')
                self.finish(result)

    def finish(self, result):
        directory = Path(result['job_file']).parent
        with mock.patch.object(dsh_bridge, 'status', return_value=self.answer(result)):
            state = dispatch.refresh_dsh(directory)
        dispatch.accept(directory, state['result_sha256'])

    @staticmethod
    def answer(result, answer='done', **overrides):
        state = dict(sessionId=result['job_id'], status='idle', terminal=True,
                     outcome='done', turnId='one', answer=answer)
        state.update(overrides)
        return state

    def test_daily_context_and_challenge(self):
        args = self.args(backend=None, command='route')
        for profile, backend, effort, review_effort in (
            ('auto','astra','medium','high'), ('sol','sol','xhigh','xhigh')):
            settings = {'profile':profile}
            daily = dispatch.route(args, settings)
            self.assertEqual((daily['backend'],daily['requested_effort']), (backend,effort))
            self.assertFalse(daily['new_agent'])
            review = dispatch.route(self.args(backend=None, phase='review', speed_priority=True), settings)
            self.assertEqual((review['backend'],review['requested_effort']), (backend,review_effort))
            self.assertTrue(review['new_agent'])
            hard = dispatch.route(self.args(backend=None, challenge=True),settings)
            self.assertEqual((hard['backend'],hard['requested_effort']),('astra','xhigh'))
        with self.assertRaisesRegex(ValueError, '主窗口'):
            dispatch.submit(self.args(backend='astra'))
        with self.assertRaises(ValueError):
            dispatch.submit(self.args(backend='astra',effort='max'))
        with mock.patch.object(dispatch.subprocess,'Popen'):
            result = dispatch.submit(self.args(backend='astra',current_model='gpt-6.2-sol',
                                              challenge=True,effort='max'))
        self.assertEqual(result['requested_effort'],'max')

    def test_native_routes_override_speed_and_never_submit_text(self):
        for flag, backend in [('computer_use','terra'),('multimodal','astra')]:
            args = self.args(backend=None,speed_priority=True,simple=True,**{flag:True})
            route = dispatch.route(args, {'profile':'sol'})
            self.assertTrue(route['native_only'])
            self.assertEqual(route['backend'],backend)
            with self.assertRaisesRegex(ValueError,'原生'):
                dispatch.submit(args)
        self.assertEqual(dispatch.route(self.args(backend=None, multimodal=True, effort='high'),
                                        {})['requested_effort'], 'high')
        for flags in (dict(multimodal=True,computer_use=True),dict(computer_use=True,phase='review'),
                      dict(computer_use=True,challenge=True)):
            with self.assertRaises(ValueError):
                dispatch.submit(self.args(backend=None,**flags))
        self.assertFalse(self.runs.exists())

    def test_missing_settings_and_legacy_receipts(self):
        with mock.patch.object(dispatch, '__file__', str(self.root/'dispatch.py')):
            result = self.run_submit(self.args())
            job = self.read_job(result)
            del job['final_reviewer']
            path = Path(result['job_file'])
            path.write_text(json.dumps(job))
            self.assertEqual(dispatch.summary(path.parent)['final_reviewer'],'gpt-6.3-astra')
            job['final_reviewer'] = 'historic'
            path.write_text(json.dumps(job))
            self.assertEqual(dispatch.summary(path.parent)['final_reviewer'],'historic')

    def test_configured_pin_and_sol_review(self):
        with mock.patch.object(dispatch,'read_workflow_settings', return_value={
                'profile':'sol','dsh_model':'pinned'}), mock.patch.object(dispatch.subprocess,'Popen'):
            job = self.run_submit(self.args())
            self.assertEqual(self.calls[-1][3]['model'],'pinned')
            self.finish(job)
            review = dispatch.submit(self.args(backend=None,phase='review'))
            self.assertEqual(review['model'],'gpt-6.2-sol')
            self.assertEqual(review['requested_effort'],'xhigh')

    def test_rejected_combinations(self):
        for backend, flags in [('luna',{}),('terra',{}),('astra',{'speed_priority':True}),
                ('dsh',{'multimodal':True}),('dsh',{'phase':'review','speed_priority':True}),
                ('sol',{'phase':'review'}),('sol',{'dsh_model':'other'})]:
            with self.subTest(backend=backend,flags=flags), self.assertRaises(ValueError):
                dispatch.submit(self.args(backend=backend, **flags))
        self.assertFalse(self.runs.exists())

    def test_resuming_does_not_redispatch_unknown_submission_or_skip_acceptance(self):
        with mock.patch.object(dsh_bridge,'submit',side_effect=TimeoutError('unknown')) as send:
            result = dispatch.submit(self.args())
            self.assertEqual(result['status'],'submission_unknown')
            directory = Path(result['job_file']).parent
            for flags in ({}, {'runs_dir':None}, {'task_title':'changed','backend':'sol'}):
                self.assertEqual(dispatch.submit(self.args(**flags))['status'],'pending')
            send.assert_called_once()
        root = self.project/'.workflow-runs'
        with mock.patch.object(dsh_bridge,'status',side_effect=dsh_bridge.BridgeError('offline')):
            self.assertEqual(dispatch.resume(self.project, root)['tasks'][0]['status'],'needs_attention')
        with mock.patch.object(dsh_bridge, 'status', return_value=self.answer(result)) as poll:
            ready = dispatch.resume(self.project, root)['tasks'][0]
            self.assertEqual(ready['status'],'completed')
            self.assertEqual(Path(ready['result_file']).read_text(),'done')
            self.assertEqual(dispatch.submit(self.args())['status'],'pending')
            with self.assertRaises(ValueError):
                dispatch.accept(directory,'wrong')
            dispatch.accept(directory, ready['result_sha256'])
            self.assertEqual(dispatch.resume(self.project,root)['status'],'clear')
            poll.assert_called_once_with(result['job_id'])
            Path(ready['result_file']).write_text('replacement')
            with self.assertRaises(ValueError):
                dispatch.accept(directory,ready['result_sha256'])
            self.assertEqual(dispatch.resume(self.project,root)['status'],'clear')
            self.assertEqual(Path(ready['result_file']).read_text(),'done')
            self.assertEqual(poll.call_count,2)

    def test_incomplete_cached_answer_requires_verified_original_turn(self):
        result = self.run_submit(self.args())
        job_dir = Path(result['job_file']).parent
        old = dict(sessionId=result['job_id'], turnId='one', status='completed',
                   outcome='done', terminal=True, snapshotComplete=False)
        (job_dir/'status.json').write_text(json.dumps(old))
        body = job_dir/'result.txt'
        body.write_text('incomplete')
        with self.assertRaises(ValueError):
            dispatch.accept(job_dir, dispatch._digest(body))
        self.assertEqual(dispatch.summary(job_dir)['status'],'needs_attention')
        with mock.patch.object(dsh_bridge,'status', return_value=self.answer(
                result,'complete',snapshotComplete=True)) as poll:
            ready=dispatch.resume(self.project,self.runs)['tasks'][0]
            poll.assert_called_once_with(result['job_id'])
        self.assertEqual(body.read_text(),'complete')
        dispatch.accept(job_dir,ready['result_sha256'])
        self.assertEqual(dispatch.resume(self.project,self.runs)['status'],'clear')

    def test_legacy_rejection_does_not_block_but_unknown_remains_pending(self):
        result = self.run_submit(self.args())
        directory = Path(result['job_file']).parent
        path = directory/'status.json'
        with mock.patch.object(dsh_bridge,'status') as poll:
            path.write_text(json.dumps({'status':'failed','error':'rejected'}))
            self.assertEqual(dispatch.resume(self.project,self.runs)['status'],'clear')
            poll.assert_not_called()
            path.write_text(json.dumps({'status':'submission_unknown','error':'offline'}))
            self.assertEqual(self.run_submit(self.args())['status'],'pending')
            self.assertEqual(len(self.calls),1)

    def test_missing_blank_and_damaged_results_are_restored_from_original_session(self):
        result = self.run_submit(self.args())
        directory = Path(result['job_file']).parent
        body = directory/'result.txt'
        with mock.patch.object(dsh_bridge,'status',return_value=self.answer(result)) as poll:
            dispatch.refresh_dsh(directory)
            for problem in ('missing','blank','tampered'):
                if problem == 'missing':
                    body.rename(directory/'old-result.txt')
                else:
                    body.write_text('  ' if problem=='blank' else 'changed')
                self.assertEqual(dispatch.submit(self.args())['status'],'pending')
                self.assertEqual(dispatch.resume(self.project,self.runs)['tasks'][0]['status'],'completed')
                self.assertEqual(body.read_text(),'done')
            self.assertEqual(poll.call_count,4)
            self.assertEqual(len(list(directory.glob('result-*.bak'))),2)
            body.write_text('preserve')
            poll.return_value=self.answer(result,'different remote answer')
            self.assertEqual(dispatch.resume(self.project,self.runs)['tasks'][0]['status'],'needs_attention')
            self.assertEqual(body.read_text(),'preserve')
        self.assertEqual(len(self.calls),1)

    def test_overlapping_submissions_only_send_once(self):
        from concurrent.futures import ThreadPoolExecutor
        with mock.patch.object(dsh_bridge,'submit',side_effect=self.fake_submit) as send:
            with ThreadPoolExecutor(2) as pool:
                results = list(pool.map(dispatch.submit,[self.args(),self.args()]))
            self.assertEqual(sorted(r['status'] for r in results),['pending','running'])
            send.assert_called_once()

    def test_late_answer_and_identity_check(self):
        result = self.run_submit(self.args())
        directory = Path(result['job_file']).parent
        (directory/'result.txt').write_text('stale')
        with mock.patch.object(dsh_bridge,'status',side_effect=[
            self.answer(result,' ',terminal=False), self.answer(result,'  '),
            self.answer(result,turnId='another'),self.answer(result,sessionId='another'),
            self.answer(result,'verified')]) as poll:
            self.assertEqual(dispatch.refresh_dsh(directory)['status'],'running')
            self.assertEqual(dispatch.refresh_dsh(directory)['status'],'needs_attention')
            self.assertNotIn('result_preview',dispatch.summary(directory))
            for _ in range(2):
                with self.assertRaises(ValueError):
                    dispatch.refresh_dsh(directory)
            for _ in range(2):
                self.assertEqual(dispatch.refresh_dsh(directory)['status'],'completed')
            self.assertEqual(dispatch.summary(directory)['result_preview'],'verified')
            self.assertEqual(poll.call_count,5)

    def test_invalid_settings_leave_no_job_or_backend_call(self):
        fake_dispatch_path = self.root / 'dispatch.py'
        fake_dispatch_path.with_name('workflow.json').write_text('{broken')
        with mock.patch.object(dispatch, '__file__', str(fake_dispatch_path)):
            with self.assertRaises(json.JSONDecodeError):
                self.run_submit(self.args())
        self.assertFalse(self.runs.exists())
        self.assertEqual(self.calls, [])

    def test_cli_multimodal_flag_rejects_before_creating_job(self):
        result = subprocess.run(
            [sys.executable, str(Path(dispatch.__file__).resolve()), 'submit',
             '--backend', 'dsh', '--multimodal', '--cwd', str(self.project),
             '--task-title', '测试', '--brief-file', str(self.root / 'missing'),
             '--runs-dir', str(self.runs)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn('astra', json.loads(result.stderr)['error'])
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
                    self.assertEqual(job['requested_effort'], 'high')
                    self.assertEqual(job['requested_service_tier'], 'default')
                    self.assertIn('只依据成品和任务要求进行独立验收', self.read_prompt(result))
        self.assertEqual(popen.call_count, 2)
        self.assertEqual(self.calls, [])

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
