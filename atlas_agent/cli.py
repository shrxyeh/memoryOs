"""Commands map to the five assessment tasks; every recall is a fresh process."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
import time
from uuid import NAMESPACE_URL, uuid5

from .agent import answer_question
from .client import MemoryAPIError, MemoryClient
from .config import Config, ConfigError


QUESTION = 'Give me a status update on Project Atlas.'
STATEMENTS = {
    'bullets': 'For project Atlas, send status updates as bullet points.',
    'paragraph': 'For project Atlas, use a short paragraph.',
}


def safe_evidence(value, key=''):
    """Redact credentials even if an upstream response unexpectedly echoes them."""
    if isinstance(value, dict):
        return {k: '[REDACTED]' if re.search(r'api.?key|authorization|secret|access_token', k, re.I)
                else safe_evidence(v, key) for k, v in value.items()}
    if isinstance(value, list):
        return [safe_evidence(v, key) for v in value]
    if isinstance(value, str):
        if key:
            value = value.replace(key, '[REDACTED]')
        return re.sub(r'\bmem_(?:live|test)_[A-Za-z0-9_-]+', '[REDACTED]', value)
    return value


def dump(value, path=None):
    content = json.dumps(safe_evidence(value, os.environ.get('MEMORYOS_API_KEY', '')),
                         indent=2, ensure_ascii=False) + '\n'
    if path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        # A crash must not truncate the only recorded admission receipt.
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8',
                                         dir=target.parent, delete=False) as temporary:
            temporary.write(content)
            temporary.flush()
            os.fsync(temporary.fileno())
        try:
            os.replace(temporary.name, target)
        finally:
            Path(temporary.name).unlink(missing_ok=True)
    return content


def runtime():
    return {'python': platform.python_version(), 'integration': 'REST /v1',
            'sdk': 'not used', 'dependencies': 'Python standard library', 'responder': 'mock'}


def save(client, config, style, *, restate=False, after_review=False):
    # Identical run, owner and operation produce the same key AND request body.
    # Changing either is a new experiment; do not do that to bypass a refused write.
    if (restate or after_review) and style != 'paragraph':
        raise ConfigError('Restatement options are only for the paragraph correction.')
    if restate and after_review:
        raise ConfigError('Choose one restatement operation.')
    operation_name = 'paragraph-reviewed' if after_review else 'paragraph-restated' if restate else style
    statement = STATEMENTS[style]
    if restate:
        statement = 'For all future Project Atlas status updates, I prefer a short paragraph.'
    if after_review:
        statement = ('I want to replace my saved preference for Project Atlas status updates. '
                     'For project Atlas, use a short paragraph.')
    identity = json.dumps([config.api_url.rstrip('/'), config.owner, config.run_id, operation_name])
    request_key = str(uuid5(NAMESPACE_URL, identity))
    operation = {'external_user_id': config.owner, 'run_id': config.run_id,
                 'api_url': config.api_url.rstrip('/'),
                 'style': style, 'statement': statement,
                 'idempotency_key': request_key,
                 'conversation_id': f'{config.run_id}-{operation_name}'}
    receipt_path = Path('.local') / config.run_id / f'{operation_name}.json'
    # Retain a known receipt instead of submitting again after replay retention ends.
    if receipt_path.exists():
        previous = json.loads(receipt_path.read_text())
        if {k: v for k, v in previous.items() if k != 'receipt'} != operation:
            raise ConfigError('This run already has a different saved operation. '
                              'Inspect .local before starting a separate experiment.')
        receipt = previous.get('receipt')
        if receipt is not None:
            return {'ok': receipt.get('status') == 'queued' and bool(receipt.get('job_id')),
                    'kind': 'live', 'operation': previous, 'receipt_file': str(receipt_path),
                    'receipt_reused': True}
    else:
        # Save before admission, including if the HTTP response is lost.
        dump(operation, receipt_path)
    receipt = client.add(config.owner, operation['statement'],
                         idempotency_key=request_key,
                         conversation_id=operation['conversation_id'])
    operation['receipt'] = receipt
    dump(operation, receipt_path)
    return {'ok': receipt.get('status') == 'queued' and bool(receipt.get('job_id')),
            'kind': 'live', 'operation': operation, 'receipt_file': str(receipt_path)}


def simulated_fallbacks():
    """Injected inputs exercise our handler only; these are not backend evidence."""
    memory = {'id': 'synthetic-memory-1', 'category': 'preference',
              'content': 'For project Atlas, send status updates as bullet points.'}
    available = {'data': [memory], 'system_prompt_addition': memory['content'],
                 'memory_visibility': None, 'is_passthrough': False}

    class InjectedClient:
        def __init__(self, response=None, error=None):
            self.response, self.error = response, error

        def retrieve(self, owner, query):
            if self.error:
                raise MemoryAPIError('Injected simulation; no network request.', code=self.error)
            return self.response

    cases = [('timeout', InjectedClient(error='request_timeout')),
             ('unreachable', InjectedClient(error='unavailable')),
             ('processing', InjectedClient({**available, 'memory_visibility': {'state': 'processing'}})),
             ('unavailable', InjectedClient({**available, 'memory_visibility': {'state': 'unavailable'}})),
             ('empty_visibility_object', InjectedClient({**available, 'memory_visibility': {}})),
             ('scope_required', InjectedClient({**available, 'preference_scope_request': {}})),
             ('choice_required', InjectedClient({**available, 'preference_decisions': [{'id': 'synthetic-choice'}]})),
             ('passthrough', InjectedClient({**available, 'is_passthrough': True})),
             ('empty', InjectedClient({'data': [], 'memory_visibility': None}))]
    results = []
    for name, client in cases:
        result = answer_question(client, 'atlas_simulated_user', QUESTION)
        results.append({'case': name, 'passed': 'generate' not in result['events']
                        and result['style'] is None and bool(result['reply']), **result})
    return {'kind': 'simulated', 'network_requests': 0, 'runtime': runtime(),
            'ok': all(case['passed'] for case in results), 'cases': results}


def child_command(*args, timeout=150):
    """Only environment configuration crosses the process boundary, never history."""
    try:
        result = subprocess.run([sys.executable, '-m', 'atlas_agent', *args],
                                capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return {'ok': False, 'error': 'command_timeout', 'command': list(args)}
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        # Do not forward unknown stderr: it could contain HTTP headers or credentials.
        return {'ok': False, 'error': 'invalid_command_output', 'exit_code': result.returncode,
                'command': list(args)}


def verify(config):
    report = {'kind': 'live_verification', 'started_at': datetime.now(timezone.utc).isoformat(),
              'runtime': runtime(), 'external_user_id': config.owner, 'run_id': config.run_id,
              'correction_path': 'follow-up user update; inspect any required review',
              'steps': [], 'evidence': {}}

    def record(task, name, status, detail):
        report['steps'].append({'task': task, 'name': name, 'status': status, 'detail': detail})

    def ingest(style):
        admission = child_command('save', style)
        report['evidence'][f'{style}_admission'] = admission
        if not admission.get('ok'):
            return False
        job_id = admission['operation']['receipt']['job_id']
        result = child_command('job', job_id, '--wait', timeout=config.job_timeout + 15)
        report['evidence'][f'{style}_job'] = result
        return result.get('ok', False)

    def current_read(style):
        # Publication may lag job completion. Only this verification harness waits;
        # the interactive `recall` command makes exactly one bounded retrieval.
        attempts = []
        for attempt in range(6):
            response = child_command('recall', '--expect', style)
            attempts.append(response)
            visibility = (response.get('retrieval') or {}).get('memory_visibility')
            processing = isinstance(visibility, dict) and visibility.get('state') == 'processing'
            if response.get('ok') or not (processing or response.get('gate') == 'empty'):
                break
            if attempt < 5:
                time.sleep(2)
        report['evidence'][f'{style}_read_attempts'] = attempts
        return attempts[-1]

    def read_status(response):
        if response.get('ok'):
            return 'Pass'
        # An available, recognized wrong value is a failed assertion, not a hold.
        return 'Fail' if response.get('gate') == 'available' else 'Blocked'

    connected = child_command('check')
    report['evidence']['connection'] = connected
    record(1, 'Connect & API key', 'Pass' if connected.get('ok') else 'Blocked',
           'Authenticated retrieve request.' if connected.get('ok') else 'See connection error; no successful authenticated request.')
    initial_done = connected.get('ok') and ingest('bullets')
    record(2, 'Save & job result', 'Pass' if initial_done else 'Blocked',
           'Original job completed; this alone does not establish active recall.' if initial_done
           else 'Write/job completion not verified. Reuse the recorded operation and job ID.')
    recall = current_read('bullets') if initial_done else {}
    report['evidence']['initial_recall'] = recall
    record(3, 'Fresh-session recall', read_status(recall),
           'New Python process; active Atlas preference produced bullet points.' if recall.get('ok')
           else 'Current bullet-point preference not verified; inspect retrieval/gate.')
    corrected = False
    correction = {}
    if recall.get('ok') and ingest('paragraph'):
        correction = current_read('paragraph')
        report['evidence']['corrected_recall'] = correction
        corrected = correction.get('ok', False)
    record(4, 'Preference correction', read_status(correction),
           'Follow-up update verified by paragraph response in a new Python process.' if corrected
           else 'Correction not verified. Inspect current retrieval and any clarification or dashboard review; do not force replacement.')
    fallbacks = simulated_fallbacks()
    report['evidence']['fallbacks'] = fallbacks
    record(5, 'Fallback & visibility', 'Pass' if fallbacks['ok'] else 'Fail',
           'Client-side simulations only; no live outage or withheld response claimed.')
    report['ok'] = all(step['status'] == 'Pass' for step in report['steps'])
    return report


def parser():
    result = argparse.ArgumentParser(description='Synthetic Atlas memory integration (mock responder).')
    result.add_argument('--output', help='Write the same sanitized JSON evidence to a file.')
    commands = result.add_subparsers(dest='command', required=True)
    commands.add_parser('check', help='Make one authenticated retrieval request.')
    write = commands.add_parser('save', help='Admit a synthetic preference; keep the receipt.')
    write.add_argument('style', choices=STATEMENTS)
    wording = write.add_mutually_exclusive_group()
    wording.add_argument('--restate', action='store_true',
                         help='New explicit ongoing paragraph preference; preserves the original attempt.')
    wording.add_argument('--after-review', action='store_true',
                         help='Explicit replacement statement after a source review requested add_memory.')
    job = commands.add_parser('job', help='Inspect the original extraction job.')
    job.add_argument('job_id')
    job.add_argument('--wait', action='store_true', help='Bounded verification-only polling.')
    recall = commands.add_parser('recall', help='Retrieve before generating; no transcript input.')
    recall.add_argument('--expect', choices=STATEMENTS, help='Assertion only; never passed to the responder.')
    clarify = commands.add_parser('clarify', help='Submit YOUR choice from a returned clarification, then retrieve.')
    clarify.add_argument('clarification_id')
    clarify.add_argument('answer', choices=['A', 'B', 'both', 'neither'])
    review = commands.add_parser('review', help='Submit YOUR offered source-review action; never assumes recall.')
    review.add_argument('review_id')
    review.add_argument('version', help='Exact opaque version from the current review card.')
    review.add_argument('action', choices=['keep_current', 'restate', 'dismiss'])
    commands.add_parser('fallback', help='Run clearly labelled offline failure simulations.')
    commands.add_parser('verify', help='Run the five tasks; each recall starts a new Python process.')
    return result


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command == 'fallback':
            result = simulated_fallbacks()
        else:
            config = Config.from_env()
            if args.command == 'verify':
                result = verify(config)
            else:
                client = MemoryClient(config.api_key, config.api_url, config.request_timeout)
                if args.command == 'check':
                    result = {'ok': True, 'kind': 'live', 'runtime': runtime(),
                              'external_user_id': config.owner,
                              'retrieval': client.retrieve(config.owner, QUESTION)}
                elif args.command == 'save':
                    result = save(client, config, args.style,
                                  restate=args.restate, after_review=args.after_review)
                elif args.command == 'job':
                    job = (client.wait_for_job(args.job_id, timeout=config.job_timeout)
                           if args.wait else client.job(args.job_id))
                    result = {'kind': 'live', 'job': job, 'ok': job.get('status') == 'completed'}
                elif args.command == 'recall':
                    result = answer_question(client, config.owner, QUESTION)
                    result['kind'] = 'live'
                    result['ok'] = result['gate'] == 'available'
                    if args.expect:
                        result['assertion'] = {'expected_style': args.expect, 'actual_style': result['style']}
                        result['ok'] = result['ok'] and result['style'] == args.expect
                elif args.command == 'clarify':
                    decision = client.answer_clarification(config.owner, args.clarification_id, args.answer)
                    current = answer_question(client, config.owner, QUESTION)
                    result = {'kind': 'live', 'decision': decision,
                              'current_read': current,
                              'decision_resolved': decision.get('resolved') is True,
                              'current_context_available': current['gate'] == 'available',
                              'ok': decision.get('resolved') is True and current['gate'] == 'available'}
                else:
                    decision = client.answer_source_review(config.owner, args.review_id,
                                                           args.version, args.action)
                    result = {'kind': 'live', 'decision': decision,
                              'ok': decision.get('resolved') is True,
                              'next_step': decision.get('next_step'),
                              'note': 'An accepted review action does not establish successful correction; retrieve again.'}
        # The report never includes the key, request headers, or raw transport errors.
        print(dump(result, args.output), end='')
        return 0 if result.get('ok') else 1
    except ConfigError as error:
        result = {'ok': False, 'kind': 'local_blocker', 'error': str(error), 'runtime': runtime()}
    except MemoryAPIError as error:
        result = {'ok': False, 'kind': 'live_error', 'error': error.code, 'http_status': error.status}
        if args.command == 'job':
            result['job_id'] = args.job_id
            result['next_step'] = 'Inspect this same job later; do not submit a new write.'
    except (OSError, ValueError):
        result = {'ok': False, 'kind': 'local_error', 'error': 'Check configuration, file permissions and JSON inputs.'}
    print(dump(result, args.output), end='')
    return 1
