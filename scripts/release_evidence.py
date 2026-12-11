"""Print a public aggregate from the two local verification reports.

No free-text fields from either report are copied to the output.
"""
import json
import math
from pathlib import Path

LIVE = ('provider_chat', 'grounded_application_turn', 'model_summary_verifier',
        'input_guard', 'model_audio_roundtrip', 'retrieval_comparison')
STACK = ('infrastructure', 'postgres_customer_isolation', 'compound_servicing',
         'live_qdrant_grounded_turn', 'public_answer_cache',
         'concurrent_account_reads', 'concurrent_ai_turns')


def successful(report, names):
    checks = report['checks']
    if any(checks.get(name, {}).get('status') != 'pass' for name in names):
        raise ValueError('Required verification checks are missing or failed')
    if any(check.get('status') != 'pass' for check in checks.values()):
        raise ValueError('Report contains a failed check')
    return checks


def number(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError('Expected a finite nonnegative numeric metric')
    return value


def render(live, stack):
    lc, sc = successful(live, LIVE), successful(stack, STACK)
    account = sc['concurrent_account_reads']['result']
    ai = sc['concurrent_ai_turns']['result']
    if (account['samples'], account['concurrency'], ai['samples'], ai['concurrency'],
            ai['successful_grounded_turns'], ai['fallback_or_invalid_turns']) != (100, 4, 4, 4, 4, 0):
        raise ValueError('Expected the documented 100-read / four-AI workload')
    retrieval = lc['retrieval_comparison']['result']
    if len(retrieval['cases']) != 36:
        raise ValueError('Expected the documented 36-question retrieval set')
    lines = ['## Final measured run', '',
             'All six required live checks and seven required Compose checks passed.', '',
             '| HTTP experiment | Samples | Concurrency | p50 (ms) | p95 (ms) | p99 (ms) | req/s |',
             '|---|---:|---:|---:|---:|---:|---:|']
    for label, row in [('Account reads', account), ('Grounded AI turns', ai)]:
        fields = [number(row[k]) for k in ('samples', 'concurrency', 'p50_ms', 'p95_ms', 'p99_ms', 'requests_per_second')]
        lines.append(f'| {label} | {fields[0]:g} | {fields[1]:g} | {fields[2]:.3f} | {fields[3]:.3f} | {fields[4]:.3f} | {fields[5]:.2f} |')
    lines += ['', '| Retrieval (all 36 questions) | Recall@3 | MRR@3 | Median (ms) |',
              '|---|---:|---:|---:|']
    for key, label in [('bm25', 'BM25'), ('dense', 'Dense'), ('hybrid', 'Equal-weight RRF'), ('adaptive', 'Adaptive RRF')]:
        row = retrieval['metrics']['all'][key]
        recall, mrr, latency = (number(row[k]) for k in ('recall_at_3', 'mrr_at_3', 'median_ms'))
        if recall > 1 or mrr > 1:
            raise ValueError('Ranking metrics must be in [0, 1]')
        lines.append(f'| {label} | {recall:.2%} | {mrr:.3f} | {latency:.3f} |')
    audio = lc['model_audio_roundtrip']['result']
    lines += ['', '| Recorded audio (isolated HTTP stages) | ms |', '|---|---:|']
    for key, label in [('stt_http_ms', 'Transcription'), ('chat_ms', 'Verified chat'), ('tts_http_ms', 'Eligible speech synthesis'), ('sum_stage_ms', 'Sum of stages')]:
        lines.append(f'| {label} | {number(audio[key]):.3f} |')
    cache = sc['public_answer_cache']['result']
    lines += ['', '| Cache / direct read (internal backend timing) | ms |', '|---|---:|']
    for key, label in [('first_metrics', 'First policy request (not guaranteed cold)'), ('second_metrics', 'Repeated public answer'), ('direct_private_read_metrics', 'Direct private read')]:
        lines.append(f'| {label} | {number(cache[key]["total_ms"]):.3f} |')
    lines += ['', 'These are synthetic, small-sample measurements, not production or acoustic performance guarantees.']
    return '\n'.join(lines) + '\n'


if __name__ == '__main__':
    root = Path('evidence')
    print(render(json.loads((root / 'live-verification.json').read_text(encoding='utf-8')),
                 json.loads((root / 'stack-verification.json').read_text(encoding='utf-8'))), end='')
