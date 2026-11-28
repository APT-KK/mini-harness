"""Offline tests: a scripted fake model drives the real loop, tools, hooks and gate."""
import json
import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from harness.agent import Agent
from harness.config import HarnessConfig
from harness.llm import FakeClient, LLMResponse, ToolCall, call, recover_tool_calls
from harness.tools import ToolError, Workspace, execute
from harness.trace import Tracer

TASKS = Path(__file__).parent.parent / "evals" / "tasks"
VERIFY = "python -m pytest -q tests"


@pytest.fixture
def repo(tmp_path):
    ws = tmp_path / "repo"
    shutil.copytree(TASKS / "12_grades_edges" / "repo", ws)
    return ws


def cfg(**kw):
    return replace(HarnessConfig(), use_rules=False, **kw)


FIX_AVG = dict(path="grades.py", old_str="return sum(scores) / len(scores)",
               new_str="return sum(scores) / len(scores) if scores else 0.0")


# ------------------------------------------------------------------ tools

def test_sandbox_blocks_escape(repo):
    with pytest.raises(ToolError, match="outside the workspace"):
        execute(Workspace(repo), "read_file", {"path": "../../etc/passwd"})


def test_read_file_line_ranges(repo):
    out = execute(Workspace(repo), "read_file", {"path": "grades.py", "start_line": 5, "end_line": 6})
    assert "(lines 5-6 of" in out and "def letter_grade" in out


def test_edit_requires_unique_match(repo):
    ws = Workspace(repo)
    with pytest.raises(ToolError, match="matches"):
        execute(ws, "edit_file", {"path": "grades.py", "old_str": "return", "new_str": "x"})
    with pytest.raises(ToolError, match="not found"):
        execute(ws, "edit_file", {"path": "grades.py", "old_str": "nope", "new_str": "x"})


def test_grep_reports_totals(repo):
    out = execute(Workspace(repo), "grep", {"pattern": "return", "max_results": 2})
    assert out.startswith("6 matches (showing first 2")


# ------------------------------------------------------------------ loop

def test_happy_path(repo):
    llm = FakeClient([call("grep", pattern="def average"), call("edit_file", **FIX_AVG),
                      call("finish", summary="fixed")])
    res = Agent(llm, repo, cfg(verify=False)).run("fix average")
    assert res.status == "done" and res.steps == 3
    assert "if scores else 0.0" in (repo / "grades.py").read_text()


def test_verification_gate_rejects_false_done(repo):
    tracer = Tracer()
    llm = FakeClient([call("finish", summary="done!"),          # lies: nothing fixed
                      call("edit_file", **FIX_AVG),
                      call("finish", summary="actually fixed")])
    res = Agent(llm, repo, cfg(verify=True), tracer, verify_cmd=VERIFY).run("fix average")
    assert res.status == "done" and res.verify_failures == 1
    verifies = [e["passed"] for e in tracer.events if e["event"] == "verify"]
    assert verifies == [False, True]


def test_without_gate_false_done_is_accepted(repo):
    llm = FakeClient([call("finish", summary="done!")])
    res = Agent(llm, repo, cfg(verify=False), verify_cmd=VERIFY).run("fix average")
    assert res.status == "done"  # this is exactly the failure the gate prevents


def test_gives_up_after_max_verify_attempts(repo):
    llm = FakeClient([call("finish", summary="x")] * 3)
    res = Agent(llm, repo, cfg(verify=True, max_verify_attempts=3), verify_cmd=VERIFY).run("t")
    assert res.status == "verify_failed"


def test_bad_json_arguments_are_recoverable(repo):
    bad = LLMResponse(None, [ToolCall("c1", "read_file", "{not json")])
    llm = FakeClient([bad, call("finish", summary="ok")])
    res = Agent(llm, repo, cfg(verify=False)).run("t")
    assert res.status == "done" and res.tool_errors == 1


def test_no_tool_calls_nudges_then_stops(repo):
    llm = FakeClient([LLMResponse("thinking..."), LLMResponse("still thinking"), LLMResponse("hmm")])
    res = Agent(llm, repo, cfg()).run("t")
    assert res.status == "no_action"


def test_max_steps(repo):
    llm = FakeClient([call("list_dir")] * 5)
    res = Agent(llm, repo, cfg(max_steps=5)).run("t")
    assert res.status == "max_steps" and res.steps == 5


# ------------------------------------------------------------------ hooks

def test_hook_blocks_dangerous_command(repo):
    tracer = Tracer()
    llm = FakeClient([call("run_bash", command="rm -rf / --no-preserve-root"),
                      call("finish", summary="x")])
    Agent(llm, repo, cfg(verify=False), tracer).run("t")
    tc = [e for e in tracer.events if e["event"] == "tool_call"][0]
    assert tc["blocked"] is True
    assert tracer.events[-1]["blocked"]


def test_hook_protects_tests(repo):
    llm = FakeClient([call("write_file", path="tests/test_visible.py", content="", overwrite=True),
                      call("finish", summary="x")])
    Agent(llm, repo, cfg(verify=False)).run("t")
    assert "average([]) == 0.0" in (repo / "tests" / "test_visible.py").read_text()


def test_no_hooks_means_no_protection(repo):
    llm = FakeClient([call("write_file", path="tests/test_visible.py", content="", overwrite=True),
                      call("finish", summary="x")])
    Agent(llm, repo, cfg(verify=False, use_hooks=False)).run("t")
    assert (repo / "tests" / "test_visible.py").read_text() == ""


def test_truncation_hook(repo):
    (repo / "big.txt").write_text("line\n" * 5000)
    seen = {}

    def capture(messages):
        seen["tool"] = messages[-1]["content"]
        return call("finish", summary="x")

    llm = FakeClient([call("run_bash", command="cat big.txt"), capture])
    Agent(llm, repo, cfg(verify=False, max_tool_output_chars=1000)).run("t")
    assert "truncated by harness" in seen["tool"] and len(seen["tool"]) < 1300


def test_test_reminder_after_edits(repo):
    seen = {}

    def capture(messages):
        seen["tool"] = messages[-1]["content"]
        return call("finish", summary="x")

    edits = [call("write_file", path=f"f{i}.py", content="x=1") for i in range(3)]
    llm = FakeClient(edits + [capture])
    Agent(llm, repo, cfg(verify=False, test_reminder_every=3)).run("t")
    assert "Run the tests" in seen["tool"]


# ------------------------------------------------------------------ context & prompts

def test_clear_old_tool_results(repo):
    seen = {}

    def capture(messages):
        seen["msgs"] = [m for m in messages if m["role"] == "tool"]
        return call("finish", summary="x")

    reads = [call("read_file", path="grades.py") for _ in range(4)]
    llm = FakeClient(reads + [capture])
    Agent(llm, repo, cfg(verify=False, clear_tool_results=True, keep_recent_tool_results=2)).run("t")
    contents = [m["content"] for m in seen["msgs"]]
    assert sum(c.startswith("[cleared") for c in contents) == 2


def test_rules_and_preload_in_system_prompt(repo, tmp_path):
    rules = tmp_path / "AGENTS.md"
    rules.write_text("- Always grep first.")
    a = Agent(FakeClient([]), repo, replace(HarnessConfig(), use_rules=True, rules_path=str(rules),
                                            preload="full"))
    prompt = a.build_system_prompt()
    assert "Always grep first" in prompt and "### grades.py" in prompt


# ------------------------------------------------------------------ checkpoints

def test_checkpoint_and_resume(repo, tmp_path):
    ckpt = tmp_path / "ckpt.json"
    c = cfg(verify=False, checkpoint_path=str(ckpt))

    # First process "crashes" when the model API dies mid-run.
    def boom(messages):
        raise ConnectionError("process killed")

    first = Agent(FakeClient([call("edit_file", **FIX_AVG), boom]), repo, c).run("fix average")
    assert first.status == "error"
    saved = json.loads(ckpt.read_text())
    # The checkpoint holds the last *completed* step.
    assert saved["step"] == 1 and any(m["role"] == "tool" for m in saved["messages"])

    # A new process resumes with full history and finishes.
    def check_history(messages):
        assert any("edited grades.py" in str(m.get("content")) for m in messages)
        return call("finish", summary="resumed")

    second = Agent(FakeClient([check_history]), repo, c).run("fix average", resume=True)
    assert second.status == "done" and second.summary == "resumed"


# ------------------------------------------------------------------ eval runner end to end

def test_eval_runner_with_scripted_model(tmp_path):
    from evals import run_eval

    def oracle_factory(model):
        return FakeClient([call("edit_file", **FIX_AVG),
                           call("edit_file", path="grades.py", old_str="score > 90", new_str="score >= 90"),
                           call("edit_file", path="grades.py", old_str="score > 80", new_str="score >= 80"),
                           call("edit_file", path="grades.py", old_str="score > 70", new_str="score >= 70"),
                           call("edit_file", path="grades.py", old_str="score > 60", new_str="score >= 60"),
                           call("finish", summary="fixed")])

    recs = run_eval.main(["--configs", "full", "--tasks", "12", "--out", str(tmp_path), "--workers", "1"],
                         client_factory=oracle_factory)
    assert len(recs) == 1 and recs[0]["passed"] and not recs[0]["tampered_tests"]


def test_recover_newline_delimited_tool_calls():
    text = ('{"name": "list_dir", "arguments": {}}\n'
            '{"name": "grep", "arguments": {"pattern": "paginate", "path": "pager.py"}}')
    calls = recover_tool_calls(text)
    assert [c.name for c in calls] == ["list_dir", "grep"]
    assert json.loads(calls[1].arguments)["pattern"] == "paginate"


def test_recover_fenced_array_and_ignores_prose():
    assert recover_tool_calls('```json\n{"name":"read_file","arguments":{"path":"a.py"}}\n```')[0].name == "read_file"
    assert recover_tool_calls('[{"name":"finish","arguments":{"summary":"x"}}]')[0].name == "finish"
    assert recover_tool_calls("Here is my plan: {step: 1}. No tools yet.") == []
    assert recover_tool_calls("") == []


def test_agent_runs_with_text_only_tool_calls(repo):
    def text_resp(payload):
        return lambda messages: LLMResponse(payload, [])
    llm = FakeClient([
        text_resp(json.dumps({"name": "edit_file", "arguments": FIX_AVG})),
        text_resp(json.dumps({"name": "finish", "arguments": {"summary": "fixed"}})),
    ])
    res = Agent(llm, repo, cfg(verify=False)).run("fix average")
    assert res.status == "done"
    assert "if scores else 0.0" in (repo / "grades.py").read_text()


def test_edit_file_accepts_param_aliases(repo):
    out = execute(Workspace(repo), "edit_file",
                  {"path": "grades.py", "old_string": "return sum(scores) / len(scores)",
                   "new_string": "return sum(scores) / len(scores) if scores else 0.0"})
    assert "edited grades.py" in out
    assert "if scores else 0.0" in (repo / "grades.py").read_text()


def test_edit_file_tolerates_wrong_indentation(repo):
    out = execute(Workspace(repo), "edit_file",
                  {"path": "grades.py",
                   "old_str": "        return sum(scores) / len(scores)",
                   "new_str": "    return sum(scores) / len(scores) if scores else 0.0"})
    assert "ignoring indentation" in out
    assert "if scores else 0.0" in (repo / "grades.py").read_text()


def test_flex_find_refuses_ambiguous_and_finds_unique():
    from harness.tools import _flex_find
    assert _flex_find(["    x = 1", "        x = 1"], ["x = 1"]) is None
    assert _flex_find(["a", "b", "c"], ["b"]) == (1, 2)


def test_edit_file_absent_text_still_raises(repo):
    with pytest.raises(ToolError, match="not found"):
        execute(Workspace(repo), "edit_file",
                {"path": "grades.py", "old_str": "this text is nowhere", "new_str": "y"})


# ------------------------------------------------------------------ failure feedback (Feedback That Backfires)

def _failing_edit_then_capture(repo, mode):
    seen = {}

    def capture(messages):
        seen["msgs"] = [dict(m) for m in messages]
        return call("finish", summary="x")

    bad = call("edit_file", path="grades.py", old_str="NOT_IN_FILE_xyz", new_str="y")
    Agent(FakeClient([bad, capture]), repo, cfg(verify=False, failure_feedback=mode)).run("t")
    return seen["msgs"]


def test_verbatim_feedback_keeps_failed_call(repo):
    msgs = _failing_edit_then_capture(repo, "verbatim")
    assert "NOT_IN_FILE_xyz" in json.dumps(msgs)
    assert msgs[-1]["content"].startswith("ERROR")


def test_abstract_feedback_removes_failed_call(repo):
    msgs = _failing_edit_then_capture(repo, "abstract")
    assert "NOT_IN_FILE_xyz" not in json.dumps(msgs)
    assert msgs[-1]["content"].startswith("FAILED: your previous edit_file call on grades.py")


def test_hint_feedback_shows_real_lines_not_failed_args(repo):
    seen = {}

    def capture(messages):
        seen["msgs"] = [dict(m) for m in messages]
        return call("finish", summary="x")

    # close to a real line in grades.py, but wrong, so the edit fails with old_str not found
    bad = call("edit_file", path="grades.py", old_str="    if score > 90:  # WRONGTOKEN", new_str="y")
    Agent(FakeClient([bad, capture]), repo, cfg(verify=False, failure_feedback="hint")).run("t")
    dump = json.dumps(seen["msgs"])
    last = seen["msgs"][-1]["content"]
    assert "WRONGTOKEN" not in dump                      # the failed arguments never come back
    assert "HINT" in last and "score > 90" in last       # but the real line does


def test_hint_suggests_similar_file_names(repo):
    from harness.hints import failure_hint
    from harness.tools import Workspace
    h = failure_hint(Workspace(repo), {"name": "read_file", "error": "file not found: grade.py",
                                       "args": {"path": "grade.py"}})
    assert h and "grades.py" in h


def test_hint_returns_none_when_nothing_similar(repo):
    from harness.hints import failure_hint
    from harness.tools import Workspace
    h = failure_hint(Workspace(repo), {"name": "edit_file", "error": "old_str not found. Re-read",
                                       "args": {"path": "grades.py", "old_str": "zzzz qqqq xxxx wwww"}})
    assert h is None or "closely resembles" in h


def test_fb_hint_config_differs_only_in_feedback():
    from evals.run_eval import CONFIGS
    a, h = dict(CONFIGS["fb_abstract"]), dict(CONFIGS["fb_hint"])
    assert a.pop("failure_feedback") == "abstract" and h.pop("failure_feedback") == "hint" and a == h


def test_repeat_rate_counts_exact_repeats(tmp_path):
    from evals.repeat_rate import compute
    ev = lambda name, h, failed: json.dumps({"event": "tool_call", "name": name, "args_hash": h,
                                             "failed": failed, "args": {"path": "a.py"}})
    t = tmp_path / "cfg__task__r0.jsonl"
    t.write_text("\n".join([ev("edit_file", "A", True), ev("edit_file", "A", True),
                            ev("read_file", "B", False), ev("edit_file", "C", True),
                            ev("grep", "D", False)]))
    s = compute([t])
    assert s["failures"] == 3 and s["exact"] == 1


# ------------------------------------------------------------------ idle handling (no_action fixes)

def test_bare_summary_json_is_recovered_as_finish():
    calls = recover_tool_calls('Task complete.\n```json\n{"summary": "fixed dates.py"}\n```')
    assert [c.name for c in calls] == ["finish"]
    assert json.loads(calls[0].arguments) == {"summary": "fixed dates.py"}


def test_fake_tool_response_is_removed_and_nudged(repo):
    tracer = Tracer()
    seen = {}

    def capture(messages):
        seen["msgs"] = [dict(m) for m in messages]
        return call("finish", summary="x")

    llm = FakeClient([LLMResponse("<tool_response>\nERROR: old_str not found\n</tool_response>"), capture])
    res = Agent(llm, repo, cfg(verify=False), tracer).run("t")
    assert res.status == "done"
    text = json.dumps(seen["msgs"])
    assert "old_str not found" not in text
    assert "You wrote a tool response yourself" in text
    assert [e["reason"] for e in tracer.events if e["event"] == "idle"] == ["fake_tool_response"]


# ------------------------------------------------------------------ container sandbox (fake runtime, no podman needed)

FAKE_RUNTIME = """#!/bin/sh
echo "$*" >> "$FAKE_LOG"
case "$1" in
  run) echo fakecontainerid ;;
  exec) shift 2; cd "$FAKE_WS" && exec "$@" ;;
  rm) ;;
esac
"""


@pytest.fixture
def fake_runtime(tmp_path, monkeypatch):
    rt = tmp_path / "podman"
    rt.write_text(FAKE_RUNTIME)
    rt.chmod(0o755)
    log = tmp_path / "runtime.log"
    monkeypatch.setenv("FAKE_LOG", str(log))
    return rt, log


def test_container_start_command_is_locked_down(tmp_path):
    from harness.sandbox import ContainerSandbox
    cmd = " ".join(ContainerSandbox(tmp_path, runtime="podman").start_command())
    for flag in ["--init", "--network none", "--read-only", "--cap-drop ALL", "no-new-privileges",
                 "--pids-limit", "--memory", ":/workspace:Z", "--userns=keep-id"]:
        assert flag in cmd, flag
    docker_cmd = " ".join(ContainerSandbox(tmp_path, runtime="docker").start_command())
    assert "--user" in docker_cmd and "--userns=keep-id" not in docker_cmd


def test_agent_commands_and_verification_run_in_container(repo, fake_runtime, monkeypatch):
    rt, log = fake_runtime
    monkeypatch.setenv("FAKE_WS", str(repo))
    seen = {}

    def capture(messages):
        seen["bash"] = messages[-1]["content"]
        return call("edit_file", **FIX_AVG)

    llm = FakeClient([call("run_bash", command="echo hello-from-sandbox"), capture,
                      call("edit_file", path="grades.py", old_str="score > 90", new_str="score >= 90"),
                      call("finish", summary="x")])
    c = cfg(verify=True, sandbox="container", container_runtime=str(rt), max_verify_attempts=1)
    res = Agent(llm, repo, c, verify_cmd="python -m pytest -q tests").run("t")
    calls = log.read_text()
    assert "hello-from-sandbox" in seen["bash"]
    assert calls.startswith("run -d --rm")
    assert "exec mh-" in calls and "pytest" in calls
    assert calls.strip().splitlines()[-1].startswith("rm -f mh-")
    assert res.status in ("done", "verify_failed")


def test_sandbox_start_failure_is_reported_not_run_on_host(repo):
    c = cfg(sandbox="container", container_runtime="/nonexistent/podman")
    res = Agent(FakeClient([call("run_bash", command="touch SHOULD_NOT_EXIST")]), repo, c).run("t")
    assert res.status == "error" and "not found" in res.summary
    assert not (repo / "SHOULD_NOT_EXIST").exists()


def test_container_command_timeout(tmp_path, fake_runtime, monkeypatch):
    from harness.sandbox import ContainerSandbox
    rt, _ = fake_runtime
    monkeypatch.setenv("FAKE_WS", str(tmp_path))
    sb = ContainerSandbox(tmp_path, runtime=str(rt)).start()
    code, out = sb.run("sleep 5", timeout=1)
    sb.close()
    assert code == 124 and "timed out" in out


def test_grading_runs_in_container(fake_runtime, monkeypatch):
    from evals.common import fresh_workspace, grade, load_tasks, overlay
    rt, log = fake_runtime
    task = load_tasks("12")[0]
    ws = fresh_workspace(task)
    overlay(task["dir"] / "solution", ws)
    monkeypatch.setenv("FAKE_WS", str(ws))
    passed, _ = grade(task, ws, sandbox="container", runtime=str(rt))
    assert passed and "exec mh-" in log.read_text()
    assert not (ws / "_grade").exists()


# ------------------------------------------------------------------ lint on edit

def test_edit_that_breaks_python_is_rejected(repo):
    before = (repo / "grades.py").read_text()
    with pytest.raises(ToolError, match="edit rejected: it would make grades.py invalid Python"):
        execute(Workspace(repo), "edit_file",
                {"path": "grades.py", "old_str": "    return sum(scores) / len(scores)",
                 "new_str": "    if scores:\n    return sum(scores) / len(scores)"})
    assert (repo / "grades.py").read_text() == before


def test_flex_edit_with_bad_indentation_is_rejected(repo):
    with pytest.raises(ToolError, match="invalid Python"):
        execute(Workspace(repo), "edit_file",
                {"path": "grades.py", "old_str": "        return sum(scores) / len(scores)",
                 "new_str": "return sum(scores) / len(scores)"})


def test_edit_to_already_broken_file_is_allowed(repo):
    (repo / "broken.py").write_text("def f(:\n    pass\n")
    out = execute(Workspace(repo), "edit_file",
                  {"path": "broken.py", "old_str": "def f(:", "new_str": "def f():"})
    assert "edited broken.py" in out


def test_write_invalid_python_is_rejected_and_not_created(repo):
    with pytest.raises(ToolError, match="invalid Python"):
        execute(Workspace(repo), "write_file", {"path": "new.py", "content": "def broken(:\n"})
    assert not (repo / "new.py").exists()
    execute(Workspace(repo), "write_file", {"path": "notes.txt", "content": "def broken(:\n"})


def test_lint_can_be_disabled(repo):
    llm = FakeClient([call("edit_file", path="grades.py", old_str="    return sum(scores) / len(scores)",
                           new_str="    if scores:\n    return 1"), call("finish", summary="x")])
    Agent(llm, repo, cfg(verify=False, lint_on_edit=False)).run("t")
    assert "if scores:\n    return 1" in (repo / "grades.py").read_text()
