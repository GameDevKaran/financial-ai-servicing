import pytest

from scripts.release_evidence import LIVE, STACK, render


def reports():
    live = {'checks': {key: {'status': 'pass'} for key in LIVE}}
    stack = {'checks': {key: {'status': 'pass'} for key in STACK}}
    ranking = {'recall_at_3': .75, 'mrr_at_3': .5, 'median_ms': 12.0}
    live['checks']['retrieval_comparison']['result'] = {
        'cases': [{'query': 'PRIVATE_RAW_CONTENT'}] * 36,
        'metrics': {'all': {key: ranking for key in ('bm25', 'dense', 'hybrid', 'adaptive')}},
    }
    live['checks']['model_audio_roundtrip']['result'] = {
        'stt_http_ms': 10, 'chat_ms': 20, 'tts_http_ms': 30, 'sum_stage_ms': 60,
        'transcript': 'PRIVATE_RAW_CONTENT',
    }
    load = {'samples': 100, 'concurrency': 4, 'p50_ms': 10, 'p95_ms': 20,
            'p99_ms': 30, 'requests_per_second': 40}
    stack['checks']['concurrent_account_reads']['result'] = load
    stack['checks']['concurrent_ai_turns']['result'] = {
        **load, 'samples': 4, 'successful_grounded_turns': 4, 'fallback_or_invalid_turns': 0,
    }
    stack['checks']['public_answer_cache']['result'] = {
        key: {'total_ms': 10, 'private': 'PRIVATE_RAW_CONTENT'}
        for key in ('first_metrics', 'second_metrics', 'direct_private_read_metrics')
    }
    return live, stack


def test_summary_excludes_raw_data():
    output = render(*reports())
    assert 'PRIVATE_RAW_CONTENT' not in output
    assert '| Adaptive RRF | 75.00% | 0.500 | 12.000 |' in output
    assert '| Account reads | 100 | 4 |' in output


def test_summary_rejects_failed_or_partial_run():
    live, stack = reports()
    stack['checks']['concurrent_ai_turns']['status'] = 'fail'
    with pytest.raises(ValueError):
        render(live, stack)
    stack['checks']['concurrent_ai_turns']['status'] = 'pass'
    stack['checks']['concurrent_ai_turns']['result']['successful_grounded_turns'] = 2
    with pytest.raises(ValueError):
        render(live, stack)


def test_summary_rejects_non_numeric_payload():
    live, stack = reports()
    stack['checks']['concurrent_account_reads']['result']['p95_ms'] = 'PRIVATE_RAW_CONTENT'
    with pytest.raises(ValueError):
        render(live, stack)
