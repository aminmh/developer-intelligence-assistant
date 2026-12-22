from concurrent.futures import ThreadPoolExecutor

from code_quality import run_progress

RUN = "asr_" + "b" * 32


def test_an_agent_has_one_running_task_and_the_lines_end_with_the_run():
    with run_progress.tracking(RUN) as tracker:
        run_progress.step("Static analysis", "Reading")
        run_progress.step("Static analysis", "Rules")
        run_progress.step("Benchmark", "Load testing", 10)
        run_progress.step("Benchmark", "Load testing", 150)
        with ThreadPoolExecutor(1) as pool:  # a thread reports through the tracker taken before it
            pool.submit(run_progress.current().step, "Security reviewer", "Reviewing", 33.4).result()
        tracker.done("Benchmark")
        assert [(s["agent"], s["task"], s["percent"], s["state"]) for s in run_progress.steps(RUN)] == [
            ("Static analysis", "Reading", None, "done"), ("Static analysis", "Rules", None, "running"),
            ("Benchmark", "Load testing", 100, "done"), ("Security reviewer", "Reviewing", 33, "running")]
    assert run_progress.steps(RUN) == []
    run_progress.step("Anyone", "Outside a run nothing is kept")
    assert run_progress.steps(RUN) == []
