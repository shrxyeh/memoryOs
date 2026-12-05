import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from atlas_agent.cli import child_command, main, safe_evidence, save, verify
from atlas_agent.config import Config, ConfigError, load_env


CONFIG = Config('synthetic-key', 'https://api.memoryo.dev', 'atlas_test_user_01',
                'test-run', 5, 120)


class CommandTests(unittest.TestCase):
    def test_saved_receipt_prevents_resubmission_and_changed_payload(self):
        client = Mock()
        client.add.return_value = {'status': 'queued', 'job_id': 'original-job'}
        with tempfile.TemporaryDirectory() as directory, contextlib.chdir(directory):
            first = save(client, CONFIG, 'bullets')
            again = save(client, CONFIG, 'bullets')
            self.assertEqual(first['operation'], again['operation'])
            self.assertTrue(again['receipt_reused'])
            client.add.assert_called_once()
            with patch.dict('atlas_agent.cli.STATEMENTS', {'bullets': 'Changed payload'}):
                with self.assertRaises(ConfigError):
                    save(client, CONFIG, 'bullets')

    def test_lost_write_response_reuses_persisted_request_key(self):
        client = Mock()
        client.add.side_effect = [TimeoutError(), {'status': 'queued', 'job_id': 'original-job'}]
        with tempfile.TemporaryDirectory() as directory, contextlib.chdir(directory):
            with self.assertRaises(TimeoutError):
                save(client, CONFIG, 'paragraph')
            before = json.loads(Path('.local/test-run/paragraph.json').read_text())
            save(client, CONFIG, 'paragraph')
            self.assertEqual(client.add.call_args_list[0], client.add.call_args_list[1])
            self.assertEqual(before['idempotency_key'], client.add.call_args.kwargs['idempotency_key'])

    def test_explicit_restatement_preserves_original_operation_and_receipt(self):
        client = Mock()
        client.add.side_effect = [{'status': 'queued', 'job_id': 'original-job'},
                                  {'status': 'queued', 'job_id': 'restatement-job'}]
        with tempfile.TemporaryDirectory() as directory, contextlib.chdir(directory):
            original = save(client, CONFIG, 'paragraph')
            restated = save(client, CONFIG, 'paragraph', restate=True)
            self.assertNotEqual(original['operation']['idempotency_key'],
                                restated['operation']['idempotency_key'])
            self.assertEqual(json.loads(Path(original['receipt_file']).read_text())['receipt']['job_id'],
                             'original-job')
            self.assertEqual(restated['operation']['receipt']['job_id'], 'restatement-job')

    def test_resolved_clarification_does_not_pass_a_held_current_read(self):
        with patch('atlas_agent.cli.Config.from_env', return_value=CONFIG), \
             patch('atlas_agent.cli.MemoryClient') as client, \
             patch('atlas_agent.cli.answer_question', return_value={'gate': 'held'}), \
             contextlib.redirect_stdout(io.StringIO()) as output:
            client.return_value.answer_clarification.return_value = {'resolved': True}
            code = main(['clarify', 'synthetic-id', 'B'])
        self.assertEqual(code, 1)
        result = json.loads(output.getvalue())
        self.assertTrue(result['decision_resolved'])
        self.assertFalse(result['current_context_available'])

    def test_expected_style_only_checks_output_and_cannot_choose_it(self):
        answer = {'gate': 'available', 'style': 'bullets', 'reply': '- A fact.'}
        with patch('atlas_agent.cli.Config.from_env', return_value=CONFIG), \
             patch('atlas_agent.cli.MemoryClient'), \
             patch('atlas_agent.cli.answer_question', return_value=answer) as responder, \
             contextlib.redirect_stdout(io.StringIO()) as output:
            code = main(['recall', '--expect', 'paragraph'])
        self.assertEqual(code, 1)
        self.assertEqual(len(responder.call_args.args), 3)
        self.assertEqual(responder.call_args.kwargs, {})
        self.assertEqual(json.loads(output.getvalue())['style'], 'bullets')

    def test_report_does_not_call_simulations_live_verification(self):
        with patch('atlas_agent.cli.child_command', return_value={'ok': False, 'error': 'http_401'}) as child:
            report = verify(CONFIG)
        child.assert_called_once_with('check')
        self.assertFalse(report['ok'])
        self.assertEqual([step['status'] for step in report['steps']],
                         ['Blocked', 'Blocked', 'Blocked', 'Blocked', 'Pass'])
        self.assertEqual(report['evidence']['fallbacks']['kind'], 'simulated')

    def test_current_wrong_preference_is_failure_not_pass_or_blocked(self):
        admission = {'ok': True, 'operation': {'receipt': {'job_id': 'job-1'}}}
        outputs = [{'ok': True}, admission, {'ok': True},
                   {'ok': False, 'gate': 'available', 'style': 'paragraph'}]
        with patch('atlas_agent.cli.child_command', side_effect=outputs):
            report = verify(CONFIG)
        self.assertEqual(report['steps'][2]['status'], 'Fail')
        self.assertFalse(report['ok'])

    def test_fresh_process_only_receives_cli_arguments_not_context(self):
        with patch('atlas_agent.cli.subprocess.run') as run:
            run.return_value.stdout = '{"ok": true}'
            self.assertEqual(child_command('recall'), {'ok': True})
        self.assertEqual(run.call_args.args[0][1:], ['-m', 'atlas_agent', 'recall'])
        self.assertNotIn('input', run.call_args.kwargs)

    def test_credentials_are_redacted_in_nested_fields_and_values(self):
        raw = {'authorization': 'ApiKey secret', 'nested': ['reflected secret', 'mem_live_example'],
               'job_id': 'safe-id'}
        cleaned = safe_evidence(raw, 'secret')
        self.assertNotIn('secret', json.dumps(cleaned))
        self.assertNotIn('mem_live_example', json.dumps(cleaned))
        self.assertEqual(cleaned['job_id'], 'safe-id')

    def test_dotenv_is_not_executed_and_shell_environment_wins(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / '.env'
            path.write_text('MEMORYOS_API_KEY=file-value\nEXAMPLE="$(do-not-run)"\n')
            with patch.dict(os.environ, {'MEMORYOS_API_KEY': 'shell-value'}, clear=True):
                load_env(path)
                self.assertEqual(os.environ['MEMORYOS_API_KEY'], 'shell-value')
                self.assertEqual(os.environ['EXAMPLE'], '$(do-not-run)')

    def test_malformed_dotenv_error_does_not_echo_secret(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / '.env'
            path.write_text('MEMORYOS_API_KEY="secret\n')
            with self.assertRaises(ConfigError) as caught:
                load_env(path)
            self.assertNotIn('secret', str(caught.exception))


if __name__ == '__main__':
    unittest.main()
