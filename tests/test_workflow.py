"""Local HTTP contract fixture, NOT evidence of a successful MemoryOS integration."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest


class LocalContractWorkflowTests(unittest.TestCase):
    def test_complete_cli_against_local_contract_fixture(self):
        statements = {
            'bullets': 'For project Atlas, send status updates as bullet points.',
            'paragraph': 'For project Atlas, use a short paragraph.',
        }
        jobs = {style: f'00000000-0000-4000-8000-00000000000{i}'
                for i, style in enumerate(statements, 1)}
        state = {'style': None}
        requests = []
        owner, key = 'atlas_contract_fixture', 'synthetic-contract-key'

        class FixtureHandler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def respond(self, value, status=200):
                body = json.dumps(value).encode()
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                requests.append(('POST', self.path, dict(self.headers), body))
                if self.headers.get('Authorization') != f'ApiKey {key}':
                    return self.respond({'error': 'fixture_auth_failed'}, 401)
                if self.path == '/v1/memories/add':
                    content = body['messages'][0]['content']
                    style = next((s for s, text in statements.items() if text == content), None)
                    if style is None:
                        return self.respond({'error': 'fixture_unknown_statement'}, 422)
                    state['style'] = style
                    return self.respond({'status': 'queued', 'job_id': jobs[style]}, 202)
                if self.path == '/v1/memories/retrieve':
                    style = state['style']
                    records = [] if style is None else [{
                        'id': f'fixture-memory-{style}', 'category': 'preference',
                        'content': statements[style],
                    }]
                    return self.respond({'data': records, 'memory_visibility': None,
                                         'is_passthrough': False,
                                         'system_prompt_addition': statements.get(style, '')})
                self.respond({'error': 'fixture_unknown_path'}, 404)

            def do_GET(self):
                requests.append(('GET', self.path, dict(self.headers), None))
                job_id = self.path.removeprefix('/v1/memories/jobs/')
                if job_id not in jobs.values():
                    return self.respond({'error': 'fixture_unknown_job'}, 404)
                self.respond({'data': {'job_id': job_id, 'status': 'completed',
                                      'memories_created': 1,
                                      'created_memory_ids': [f'fixture-memory-{state["style"]}']}})

        server = ThreadingHTTPServer(('127.0.0.1', 0), FixtureHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as directory:
                report_path = Path(directory) / 'fixture-report.json'
                environment = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1]),
                               'MEMORYOS_API_KEY': key, 'MEMORYOS_TEST_OWNER': owner,
                               'MEMORYOS_RUN_ID': 'contract-fixture', 'MEMORYOS_JOB_TIMEOUT': '3',
                               'MEMORYOS_REQUEST_TIMEOUT': '2', 'NO_PROXY': '127.0.0.1,localhost',
                               'no_proxy': '127.0.0.1,localhost',
                               'MEMORYOS_API_URL': f'http://127.0.0.1:{server.server_port}'}
                process = subprocess.run(
                    [sys.executable, '-m', 'atlas_agent', '--output', str(report_path), 'verify'],
                    cwd=directory, env=environment, capture_output=True, text=True, timeout=30,
                )
                self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
                report = json.loads(report_path.read_text())
                self.assertEqual(report, json.loads(process.stdout))
                self.assertNotIn(key, report_path.read_text())
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

        self.assertEqual([step['status'] for step in report['steps']], ['Pass'] * 5)
        writes = [r for r in requests if r[1] == '/v1/memories/add']
        self.assertEqual(len(writes), 2)
        self.assertEqual({path for method, path, _, _ in requests if method == 'GET'},
                         {f'/v1/memories/jobs/{job}' for job in jobs.values()})
        keys = [headers['Idempotency-Key'] for _, _, headers, _ in writes]
        self.assertEqual(len(set(keys)), 2)
        for _, _, headers, body in requests:
            self.assertEqual(headers['Authorization'], f'ApiKey {key}')
            if body is not None:
                self.assertEqual(body['external_user_id'], owner)
                self.assertEqual(headers['Content-Type'], 'application/json')
        for (_, _, _, body), request_key in zip(writes, keys):
            self.assertEqual(body['messages'][0]['external_turn_id'], request_key + ':0')
            self.assertEqual(body['messages'][0]['role'], 'user')
            self.assertEqual(body['messages'][0]['source_kind'], 'direct_user_input')
        for _, path, _, body in requests:
            if path == '/v1/memories/retrieve':
                self.assertEqual(set(body), {'external_user_id', 'query'})
        evidence = report['evidence']
        first, second = evidence['initial_recall'], evidence['corrected_recall']
        self.assertNotEqual(first['session_id'], second['session_id'])
        self.assertEqual((first['style'], second['style']), ('bullets', 'paragraph'))
        for recall in (first, second):
            self.assertEqual(recall['history_messages'], 0)
            self.assertEqual(recall['events'], ['retrieve', 'gate', 'generate'])
        self.assertEqual(evidence['fallbacks']['kind'], 'simulated')
        self.assertEqual(evidence['fallbacks']['network_requests'], 0)


if __name__ == '__main__':
    unittest.main()
