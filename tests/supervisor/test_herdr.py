import json
import subprocess
from pathlib import Path

import pytest

from crew.supervisor.herdr import Herdr, HerdrError


class FakeRun:
    def __init__(self, answers=()):
        self.calls = []
        self.answers = list(answers)  # (argv prefix, returncode, stdout, stderr)

    def __call__(self, argv, **kwargs):
        self.calls.append(argv)
        for prefix, code, out, err in self.answers:
            if argv[: len(prefix)] == prefix:
                return subprocess.CompletedProcess(argv, code, out, err)
        return subprocess.CompletedProcess(argv, 0, "", "")


NOT_FOUND = json.dumps({"error": {"kind": "not_found", "message": 'no terminal "t9"'}})


def terminal(state="live", pid=10, fg_pid=11, status=None):
    return json.dumps({"state": state, "pid": pid, "foreground": {"pid": fg_pid}, "status": status})


def test_create_workspace_and_open_tab_return_ids():
    fake = FakeRun(
        [
            (["herdr-app", "do", "space.new"], 0,
             json.dumps({"space": "sp1", "tab": "tb1", "terminal": "t8"}), ""),
            (["herdr-app", "do", "tab.new"], 0,
             json.dumps({"space": "sp1", "tab": "tb2", "terminal": "t9"}), ""),
        ]
    )  # fmt: skip
    herdr = Herdr(run=fake)
    assert herdr.create_workspace(Path("/r"), "crew run") == "sp1"
    assert herdr.open_tab("sp1", Path("/r/wt"), "implement #5") == "t9"
    assert fake.calls == [
        ["herdr-app", "do", "space.new", "--name", "crew run", "--folder", "/r",
         "--focus", "false"],
        ["herdr-app", "do", "tab.new", "--space", "sp1", "--name", "implement #5",
         "--folder", "/r/wt", "--focus", "false"],
    ]  # fmt: skip


def test_open_tab_in_missing_space_is_herdr_error():
    answer = json.dumps({"error": 'no space "sp1"'})
    fake = FakeRun([(["herdr-app", "do", "tab.new"], 1, answer, "")])
    with pytest.raises(HerdrError, match='no space "sp1"'):
        Herdr(run=fake).open_tab("sp1", Path("/r"), "t")


def test_status_reads_agent_state():
    answer = terminal(status={"app": "claude-code", "state": "working"})
    fake = FakeRun([(["hc", "get"], 0, answer, "")])
    assert Herdr(run=fake).status("t9") == "working"
    assert fake.calls == [["hc", "get", "t9", "--json"]]


def test_status_none_without_agent():
    for answer in (
        terminal(fg_pid=10, status={"state": "idle"}),  # only the shell is running
        terminal(status=None),  # a program that reports no status yet
        terminal(state="finished", status={"state": "idle"}),
    ):
        fake = FakeRun([(["hc", "get"], 0, answer, "")])
        assert Herdr(run=fake).status("t9") is None


def test_status_none_when_terminal_gone():
    fake = FakeRun([(["hc", "get"], 3, NOT_FOUND, "")])
    assert Herdr(run=fake).status("t9") is None


def test_close_kills_and_removes_and_gone_is_fine():
    fake = FakeRun()
    Herdr(run=fake).close("t9")
    assert fake.calls == [["hc", "kill", "t9"], ["hc", "rm", "t9"]]
    Herdr(run=FakeRun([(["hc", "kill"], 3, NOT_FOUND, "")])).close("t9")


def test_failure_is_herdr_error():
    fake = FakeRun([(["hc", "send"], 1, "", "core not running")])
    with pytest.raises(HerdrError, match="core not running"):
        Herdr(run=fake).run_command("t9", "crew agent lead")

    def missing(argv, **kwargs):
        raise FileNotFoundError(2, "No such file", argv[0])

    with pytest.raises(HerdrError, match="hc is not installed"):
        Herdr(run=missing).status("t9")


def test_prompt_read_and_run_argv():
    fake = FakeRun([(["hc", "read"], 0, "line 1\nline 2\n", "")])
    herdr = Herdr(run=fake)
    herdr.run_command("t9", "crew agent lead --auto")
    herdr.prompt("t9", "Continue.")
    assert herdr.read("t9", lines=20) == "line 1\nline 2\n"
    assert fake.calls == [
        ["hc", "send", "t9", "crew agent lead --auto"],
        ["hc", "send", "t9", "Continue."],
        ["hc", "read", "t9", "--lines", "20"],
    ]


def test_open_tab_env_is_exported_before_commands():
    answer = json.dumps({"terminal": "t9"})
    fake = FakeRun([(["herdr-app", "do", "tab.new"], 0, answer, "")])
    herdr = Herdr(run=fake)
    herdr.open_tab("sp1", Path("/r"), "t", env={"A": "1", "B": "x y"})
    herdr.run_command("t9", "crew agent lead")
    assert fake.calls[-1] == ["hc", "send", "t9", "export A=1 B='x y'; crew agent lead"]
