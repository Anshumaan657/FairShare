from fairshare.tracing import TraceWriter, usage_from_trace


def test_usage_separates_agent_judge_attempts_retries_and_tokens(tmp_path):
    agent = TraceWriter(tmp_path, "case_a")
    agent.append("model_response", provider="gemini-free", model="gemini-3.5-flash-lite",
                 attempts=2, retries=1, input_tokens=10, output_tokens=4)
    judge = TraceWriter(tmp_path, "judge-case_a")
    judge.append("model_response", phase="judge", provider="gemini-free", model="gemini-3.5-flash-lite",
                 attempts=2, retries=1, input_tokens=7, output_tokens=3)
    judge.append("judge_error", attempts=0, retries=0, error="JSONDecodeError")
    usage = usage_from_trace(tmp_path)
    assert usage["total_calls"] == 2
    assert usage["total_attempts"] == 4
    assert usage["total_retries"] == 2
    assert usage["agent_calls"] == 1 and usage["judge_completed_calls"] == 1
    assert usage["agent_attempts"] == 2 and usage["judge_calls"] == 2
    assert usage["agent_input_tokens"] == 10 and usage["judge_input_tokens"] == 7


def test_usage_does_not_double_count_parse_failure_after_model_response(tmp_path):
    trace = TraceWriter(tmp_path, "judge-batch-0001")
    trace.append("judge_batch_request", batch_id="judge-batch-0001", case_ids=["case_x"],
                 request_kind="batch", failure_group_id="judge-batch-0001")
    trace.append("model_response", phase="judge_batch", batch_id="judge-batch-0001", attempts=1,
                 retries=0, input_tokens=20, output_tokens=10, provider="mock", model="test")
    trace.append("judge_error", phase="judge_batch", batch_id="judge-batch-0001", case_ids=["case_x"],
                 error="ValueError", attempts=1, retries=0)
    usage = usage_from_trace(tmp_path)
    assert usage["total_attempts"] == 1
    assert usage["judge_calls"] == 1
    assert usage["judge_parse_attempts"] == 1
    assert usage["judge_parse_failure_groups"] == 1
