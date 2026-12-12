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
