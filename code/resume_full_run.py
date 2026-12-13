import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "code"))

from fairshare.evaluator import evaluate_run
from fairshare.freeze import assert_manifest
from fairshare.provider import DailyQuotaExceeded, OpenAICompatibleProvider
from fairshare.run_order import resume_priority, unresolved_fallback_term_cases
from fairshare.scorer import OUTPUT_FIELDS
from fairshare.store import EvidenceStore
from fairshare.tracing import usage_from_trace
from main import run_requests

def run_full() -> None:
    TRACE = ROOT / 'code/traces/full-run'
    CHECKPOINTS = ROOT / 'code/.cache/full-run/checkpoints'
    WORK = ROOT / 'code/.cache/full-run'
    CASE_OUTPUTS = WORK / 'case-outputs'
    BATCH_OUTPUTS = WORK / 'batch-outputs'
    EVALS = WORK / 'evaluation/checkpoints'
    RPD_LIMIT = 480
    CASE_RESERVE = 24  # six turns, each with one initial attempt and up to three retries
    JUDGE_RESERVE = 4  # one judge request with up to three retries

    for directory in (CASE_OUTPUTS, BATCH_OUTPUTS, EVALS):
        directory.mkdir(parents=True, exist_ok=True)
    provider = OpenAICompatibleProvider.from_env(ROOT / '.env')
    identity = f'{provider.provider_name}/{provider.model}@{provider.base_url}'
    assert_manifest(ROOT / 'code/.cache/fairshare-freeze.json', identity)
    store = EvidenceStore(ROOT)
    requests = store.list_requests()
    initial_usage = usage_from_trace(TRACE)
    initial_agent_attempts = initial_usage['agent_attempts']
    initial_judge_attempts = initial_usage['judge_calls']
    fallback_term_cases = unresolved_fallback_term_cases(
        requests, ROOT / 'code/.cache/fallback-current/traces')
    requests.sort(key=lambda row: resume_priority(row, TRACE, fallback_term_cases))
    pending_judges = []
    batch_number = len(list(EVALS.glob('batch-[0-9][0-9][0-9]'))) + 1
    stop_reason = 'all_cases_processed'
    processed_now = 0
    cached_now = 0
    new_case_ids = []


    def daily_attempts():
        path = provider.usage_path
        if path is None or not path.exists():
            return 0
        state = json.loads(path.read_text(encoding='utf-8'))
        if state.get('day') != provider._day_key():
            return 0
        return int(state.get('requests_today', 0))


    def retry_rate():
        usage = usage_from_trace(TRACE)
        return (usage['total_retries'] + usage.get('judge_parse_retry_requests', 0)) / max(1, usage['total_attempts']), usage


    def batch_csv(case_ids, number):
        rows = []
        for case_id in case_ids:
            path = CASE_OUTPUTS / f'{case_id}.csv'
            with path.open(newline='', encoding='utf-8') as handle:
                rows.extend(csv.DictReader(handle))
        path = BATCH_OUTPUTS / f'batch-{number:03d}.csv'
        with path.open('w', newline='', encoding='utf-8') as handle:
            writer = csv.DictWriter(handle, fieldnames=OUTPUT_FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        return path


    def judge_batch(case_ids, number):
        output = batch_csv(case_ids, number)
        result = evaluate_run(ROOT, output, trace_dir=TRACE, use_llm_judge=True, provider=provider,
                              judge_cost_cap_usd=0, evaluation_dir=EVALS / f'batch-{number:03d}',
                              case_ids=case_ids)
        verdicts = {item['case_id']: item['llm_judge'] for item in result['verdicts']}
        statuses = {case_id: verdict.get('status', 'not_run') for case_id, verdict in verdicts.items()}
        failures = [case_id for case_id, status in statuses.items() if status != 'judged']
        nonparse_failures = [case_id for case_id in failures
                             if not str(verdicts[case_id].get('reason', '')).startswith('parse_error:')
                             and status_not_quota(verdicts[case_id].get('status'))]
        if len(nonparse_failures) >= 2:
            return statuses, 'judge_failure_pattern'
        if len(nonparse_failures) == 1:
            case_id = nonparse_failures[0]
            retry_result = evaluate_run(ROOT, output, trace_dir=TRACE, use_llm_judge=True, provider=provider,
                                        judge_cost_cap_usd=0, evaluation_dir=EVALS / f'batch-{number:03d}-retry',
                                        case_ids=[case_id])
            retried = retry_result['verdicts'][0]['llm_judge']
            verdicts[case_id] = retried
            statuses[case_id] = retried.get('status', 'not_run')
            if statuses[case_id] != 'judged' and not str(retried.get('reason', '')).startswith('parse_error:'):
                return statuses, 'single_judge_failure'
        rate, usage = retry_rate()
        print(json.dumps({'event': 'judge_batch_complete', 'batch': number, 'cases': case_ids,
                          'statuses': statuses, 'attempts_today': daily_attempts(),
                          'retries': usage['total_retries'], 'judge_parse_retries': usage.get('judge_parse_retry_requests', 0), 'retry_rate': rate,
                          'parse_failure_batches': usage['judge_parse_failure_groups']}, ensure_ascii=False), flush=True)
        if rate > 0.05:
            return statuses, 'retry_rate_over_5_percent'
        if usage['judge_parse_failure_groups'] >= 3:
            return statuses, 'three_judge_parse_failure_batches'
        if any(status == 'daily_quota_exhausted' or status == 'not_run_due_to_quota' for status in statuses.values()):
            return statuses, 'daily_quota_exhausted'
        return statuses, None


    def status_not_quota(status):
        return status not in {'daily_quota_exhausted', 'not_run_due_to_quota'}


    for request in requests:
        case_id = request['case_id']
        if daily_attempts() >= RPD_LIMIT - CASE_RESERVE:
            stop_reason = 'safe_quota_boundary'
            break
        output = CASE_OUTPUTS / f'{case_id}.csv'
        try:
            result = run_requests(ROOT, provider=provider, case_ids=[case_id], output_path=output,
                                  trace_dir=TRACE, checkpoint_dir=CHECKPOINTS, resume=True,
                                  max_case_cost_usd=0)
        except DailyQuotaExceeded:
            stop_reason = 'daily_quota_exhausted'
            break
        if result['failed']:
            trace_file = TRACE / f'{case_id}.jsonl'
            successful_calls = 0
            if trace_file.exists():
                successful_calls = sum(json.loads(line).get('event') == 'model_response'
                                       for line in trace_file.read_text(encoding='utf-8').splitlines())
            if successful_calls:
                stop_reason = f'case_failed_after_{successful_calls}_successful_calls:{case_id}'
                break
            # A single safe retry is allowed only when no model response succeeded for this case.
            retry = run_requests(ROOT, provider=provider, case_ids=[case_id], output_path=output,
                                 trace_dir=TRACE, checkpoint_dir=CHECKPOINTS, resume=True,
                                 max_case_cost_usd=0)
            if retry['failed']:
                stop_reason = f'repeated_case_failure:{case_id}'
                break
        pending_judges.append(case_id)
        if result.get('resumed'):
            cached_now += 1
        else:
            processed_now += 1
            new_case_ids.append(case_id)
        rate, usage = retry_rate()
        print(json.dumps({'event': 'case_checkpointed', 'case_id': case_id,
                          'attempts_today': daily_attempts(), 'total_retries': usage['total_retries'],
                          'retry_rate': rate, 'new_cases_this_window': processed_now,
                          'cached_cases_this_window': cached_now}, ensure_ascii=False), flush=True)
        if rate > 0.05:
            stop_reason = 'retry_rate_over_5_percent'
            break
        if len(pending_judges) == 5:
            statuses, reason = judge_batch(pending_judges, batch_number)
            batch_number += 1
            pending_judges = []
            if reason:
                stop_reason = reason
                break
        if processed_now == 25:
            progress_judge_statuses = {}
            if pending_judges:
                statuses, reason = judge_batch(pending_judges, batch_number)
                progress_judge_statuses = statuses
                batch_number += 1
                pending_judges = []
                if reason:
                    stop_reason = reason
                    break
            rate, usage = retry_rate()
            print(json.dumps({'event': 'first_25_progress_report', 'new_cases': processed_now,
                              'new_case_ids': new_case_ids,
                              'cached_cases': cached_now, 'attempts_today': daily_attempts(),
                              'valid_model_output_cases': sum(
                                  1 for path in TRACE.glob('case_*.jsonl')
                                  if any(json.loads(line).get('event') == 'validated_final'
                                         for line in path.read_text(encoding='utf-8').splitlines())),
                              'agent_attempts_this_window': usage['agent_attempts'] - initial_agent_attempts,
                              'judge_attempts_this_window': usage['judge_calls'] - initial_judge_attempts,
                              'retry_rate': rate, 'last_judge_statuses': progress_judge_statuses}, ensure_ascii=False), flush=True)
        if daily_attempts() >= RPD_LIMIT - CASE_RESERVE:
            stop_reason = 'safe_quota_boundary'
            break

    if pending_judges and daily_attempts() <= RPD_LIMIT - JUDGE_RESERVE:
        statuses, reason = judge_batch(pending_judges, batch_number)
        if reason:
            stop_reason = reason

    rate, usage = retry_rate()
    print(json.dumps({'event': 'run_window_stop', 'reason': stop_reason, 'processed_this_window': processed_now,
                      'pending_judges': pending_judges, 'attempts_today': daily_attempts(),
                      'remaining_daily_attempts': max(0, RPD_LIMIT-daily_attempts()),
                      'total_retries': usage['total_retries'], 'judge_parse_retries': usage.get('judge_parse_retry_requests', 0), 'retry_rate': rate,
                      'agent_attempts': usage['agent_attempts'], 'judge_attempts': usage['judge_calls'],
                      'judge_cases': usage['judge_cases']}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    run_full()
