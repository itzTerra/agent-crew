"""A thin driver for the Herdr app: spaces and tabs through ``herdr-app``, terminals through
``hc`` (herdr-core).

A space stands for a workspace and a tab's terminal address (``t7``) for a pane.
"""

import json
import shlex
import subprocess
from pathlib import Path

GONE_KIND = "not_found"


class HerdrError(Exception):
    """A Herdr call failed; the message is Herdr's own error text."""


class _Gone(HerdrError):
    """The terminal no longer exists."""


class Herdr:
    """Herdr app and herdr-core calls. ``run`` is injectable for tests."""

    def __init__(self, run=subprocess.run):
        self._run = run
        self._env: dict[str, dict[str, str]] = {}

    def create_workspace(self, cwd: Path, label: str) -> str:
        """Create a space without showing it; return its id."""
        data = self._app("space.new", "--name", label, "--folder", str(cwd), "--focus", "false")
        return str(data["space"])

    def open_tab(
        self, workspace: str, cwd: Path, label: str, env: dict[str, str] | None = None
    ) -> str:
        """Open a tab in space ``workspace`` without showing it; return its terminal address.

        A tab's shell doesn't inherit the caller's environment; ``env`` is exported before
        each command run in it.
        """
        data = self._app(
            "tab.new", "--space", workspace, "--name", label, "--folder", str(cwd),
            "--focus", "false",
        )  # fmt: skip
        pane = str(data["terminal"])
        if env:
            self._env[pane] = dict(env)
        return pane

    def run_command(self, pane: str, command: str) -> None:
        """Run a shell command in ``pane``, with the tab's environment exported first."""
        env = self._env.get(pane)
        if env:
            exports = " ".join(f"{key}={shlex.quote(value)}" for key, value in env.items())
            command = f"export {exports}; {command}"
        self._hc("send", pane, command)

    def status(self, pane: str) -> str | None:
        """The agent's status in ``pane``; None when no agent is there or the pane is gone."""
        try:
            data = self._json("get", pane, "--json")
        except _Gone:
            return None
        if data.get("state") != "live":
            return None
        foreground = data.get("foreground") or {}
        if foreground.get("pid") == data.get("pid"):
            return None  # only the tab's shell is running
        status = data.get("status")
        if not isinstance(status, dict):
            return None
        return str(status.get("state") or "unknown")

    def prompt(self, pane: str, text: str) -> None:
        """Submit ``text`` to the agent in ``pane`` without waiting for its turn."""
        self._hc("send", pane, text)

    def read(self, pane: str, lines: int = 40) -> str:
        """The last ``lines`` lines of the pane's output."""
        return self._hc("read", pane, "--lines", str(lines))

    def close(self, pane: str) -> None:
        """End the pane's terminal, which closes its tab; a gone terminal is fine."""
        self._env.pop(pane, None)
        try:
            self._hc("kill", pane)
            self._hc("rm", pane)
        except _Gone:
            pass

    def _app(self, command: str, *args: str) -> dict:
        out = self._call(["herdr-app", "do", command, *args], f"herdr-app {command}")
        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            raise HerdrError(f"herdr-app {command} returned invalid JSON") from None
        if "error" in data:
            raise HerdrError(f"herdr-app {command} failed: {data['error']}")
        return data

    def _json(self, *args: str) -> dict:
        out = self._hc(*args)
        try:
            return json.loads(out)
        except json.JSONDecodeError:
            raise HerdrError(f"hc {args[0]} returned invalid JSON") from None

    def _hc(self, *args: str) -> str:
        return self._call(["hc", *args], f"hc {args[0]}")

    def _call(self, argv: list[str], what: str) -> str:
        try:
            result = self._run(argv, capture_output=True, text=True, check=False)
        except FileNotFoundError:
            raise HerdrError(f"{argv[0]} is not installed or not on PATH") from None
        if result.returncode == 0:
            return result.stdout
        kind, message = _error(result.stdout or result.stderr or "")
        if kind == GONE_KIND:
            raise _Gone(message)
        raise HerdrError(f"{what} failed: {message}")


def _error(text: str) -> tuple[str, str]:
    try:
        error = json.loads(text)["error"]
    except (ValueError, KeyError, TypeError):
        return "", " ".join(text.split()) or "no output"
    if isinstance(error, str):
        return "", error or "no message"
    return str(error.get("kind", "")), str(error.get("message", "")) or "no message"
