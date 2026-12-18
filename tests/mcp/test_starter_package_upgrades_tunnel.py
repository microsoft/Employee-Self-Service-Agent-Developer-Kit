# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Serve mode's Microsoft Dev Tunnels provider, against a fake devtunnel CLI: GitHub sign-in, the persistent
tunnel and its port, anonymous access only while hosting, and the provider registry."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _mcp_modules import load_starter_package_upgrades_modules  # noqa: E402

load_starter_package_upgrades_modules()
from starter_package_upgrades.errors import UpgradeError  # noqa: E402
from starter_package_upgrades.remote import tunnels  # noqa: E402
from starter_package_upgrades.remote.tunnels import TunnelContext  # noqa: E402
from starter_package_upgrades.remote.tunnels.devtunnel import DevTunnel, public_url  # noqa: E402

CLI = "/bin/devtunnel"
GH = "/bin/gh"
TUNNEL = "quiet-fox-ab12cd3.usw2"


def _ok(value: Any = None, code: int = 0, stderr: str = "") -> SimpleNamespace:
    stdout = "" if value is None else value if isinstance(value, str) else "Welcome to dev tunnels!\n" + json.dumps(value)
    return SimpleNamespace(returncode=code, stdout=stdout, stderr=stderr)


@dataclass
class FakeCli:
    """Just enough of the devtunnel CLI, as its JSON output looked in a live run. GitHub CLI is on the path, but
    the provider must never ask it which account to use."""

    who: tuple[str, str] | None = ("github", "octo")
    after_login: tuple[str, str] | None = ("github", "octo")
    login_code: int = 0
    tunnels: list[str] = field(default_factory=lambda: [TUNNEL])
    ports: dict[int, dict[str, str]] = field(default_factory=dict)
    anonymous: set[int] = field(default_factory=set)
    refuse_anonymous: bool = False
    calls: list[list[str]] = field(default_factory=list)

    def __call__(self, args: list[str], *, interactive: bool = False, timeout: float | None = None) -> Any:
        args = list(args)
        self.calls.append(args)
        assert args[0] == CLI, f"unexpected command: {args}"
        rest = args[1:]
        if interactive:
            assert rest == ["user", "login", "--github"]
            self.who = self.after_login if self.login_code == 0 else self.who
            return _ok(code=self.login_code)
        assert rest[-1] == "--json", rest
        rest = rest[:-1]
        handler = getattr(self, "_" + "_".join(rest[:2]).replace("-", "_"))
        return handler(*rest[2:])

    def _option(self, rest: tuple[str, ...], name: str) -> str:
        return rest[rest.index(name) + 1]

    def _user_show(self) -> Any:
        if self.who is None:
            return _ok({"status": "Not logged in"})
        return _ok({"status": "Logged in", "provider": self.who[0], "username": self.who[1]})

    def _user_logout(self) -> Any:
        self.who = None
        return _ok("Logged out.")

    def _list___labels(self, label: str) -> Any:
        if not self.tunnels:
            return _ok({"warning": "No tunnels found."})
        return _ok({"tunnels": [{"tunnelId": tunnel_id, "labels": [label], "portCount": len(self.ports)}
                                for tunnel_id in self.tunnels]})

    def _create___labels(self, *rest: str) -> Any:
        self.tunnels.append("brave-owl-zz99yy8.usw2")
        return _ok({"tunnel": {"tunnelId": "brave-owl-zz99yy8.usw2", "labels": [rest[0]], "accessControl": []}})

    def _port_list(self, tunnel_id: str) -> Any:
        return _ok({"ports": [{"portNumber": number, "protocol": port["protocol"]}
                              for number, port in self.ports.items()]})

    def _port_show(self, tunnel_id: str, *rest: str) -> Any:
        number = int(self._option(rest, "--port-number"))
        return _ok({"port": {"tunnelId": tunnel_id, "portNumber": number, **self.ports[number]}})

    def _port_delete(self, tunnel_id: str, *rest: str) -> Any:
        number = int(self._option(rest, "--port-number"))
        del self.ports[number]
        self.anonymous.discard(number)
        return _ok({"deletedPort": f"{tunnel_id}:{number}"})

    def _port_create(self, tunnel_id: str, *rest: str) -> Any:
        number = int(self._option(rest, "--port-number"))
        self.ports[number] = {"protocol": self._option(rest, "--protocol"),
                              "hostRequestHeader": self._option(rest, "--host-header"),
                              "originRequestHeader": self._option(rest, "--origin-header")}
        return _ok({"port": {"tunnelId": tunnel_id, "portNumber": number, **self.ports[number]}})

    def _access_list(self, tunnel_id: str, *rest: str) -> Any:
        number = int(self._option(rest, "--port-number"))
        entries = [{"type": "Anonymous", "subjects": [], "scopes": ["connect"]}] if number in self.anonymous else []
        return _ok({"accessControlEntries": entries})

    def _access_create(self, tunnel_id: str, *rest: str) -> Any:
        if self.refuse_anonymous:
            return _ok(code=1, stderr="Anonymous access is disabled by your organization's policy.")
        assert "--anonymous" in rest
        self.anonymous.add(int(self._option(rest, "--port-number")))
        return _ok({"accessControlEntry": {"type": "Anonymous", "scopes": ["connect"]}})

    def _access_reset(self, tunnel_id: str, *rest: str) -> Any:
        self.anonymous.discard(int(self._option(rest, "--port-number")))
        return _ok("Access control entries reset.")

    def commands(self) -> list[str]:
        return [" ".join(call[1:3]) for call in self.calls if call[0] == CLI]


class FakeHost:
    """`devtunnel host`: prints its lines, then keeps running until it's stopped or `exit` is called."""

    def __init__(self, lines: list[str], *, keeps_running: bool = True, code: int = 1) -> None:
        self._lines = lines
        self._done = threading.Event()
        self._code: int | None = None
        self.terminated = False
        if not keeps_running:
            self.exit(code)

    @property
    def stdout(self):
        yield from self._lines
        self._done.wait(10)

    def exit(self, code: int) -> None:
        self._code = code
        self._done.set()

    def poll(self) -> int | None:
        return self._code

    def wait(self, timeout: float | None = None) -> int:
        self._done.wait(timeout)
        return self._code if self._code is not None else 0

    def terminate(self) -> None:
        self.terminated = True
        self.exit(0)

    def kill(self) -> None:
        self.exit(-9)


READY = ["Hosting port: 8765\n", f"Ready to accept connections for tunnel: {TUNNEL}\n"]


def make(cli: FakeCli, *, account: str | None = None, answer: bool = False, host: FakeHost | None = None,
         installed: bool = True, **options: Any):
    logs: list[str] = []
    questions: list[str] = []
    spawned: list[list[str]] = []

    def ask(question: str) -> bool:
        questions.append(question)
        return answer

    def spawn(args: list[str]) -> FakeHost:
        spawned.append(list(args))
        return host or FakeHost(READY)

    paths = {"devtunnel": CLI if installed else None, "gh": GH}
    tunnel = DevTunnel(TunnelContext(log=logs.append, ask=ask, account=account), run=cli, spawn=spawn,
                       which=paths.get, label="ess-adk-test", **options)
    return tunnel, SimpleNamespace(logs=logs, questions=questions, spawned=spawned)


def test_the_public_url_is_the_tunnel_name_and_port_under_its_cluster():
    assert public_url("Quiet-Fox-ab12cd3.usw2", 8765) == "https://quiet-fox-ab12cd3-8765.usw2.devtunnels.ms"


def test_a_cached_github_sign_in_reuses_the_tunnel_and_adds_one_port_that_keeps_host_and_origin():
    cli = FakeCli()
    tunnel, seen = make(cli)

    url = tunnel.prepare(8765)

    assert url == "https://quiet-fox-ab12cd3-8765.usw2.devtunnels.ms"
    assert cli.commands() == ["user show", "list --labels", "port list", "port create"]
    assert cli.ports == {8765: {"protocol": "http", "hostRequestHeader": "unchanged", "originRequestHeader": "unchanged"}}
    assert cli.anonymous == set() and seen.questions == [] and seen.spawned == []
    assert ("tunnel   Dev Tunnels is signed in as octo (GitHub). To use another GitHub account, start the server "
            "with --tunnel-account <username>.") in seen.logs
    assert f"tunnel   using persistent tunnel {TUNNEL}" in seen.logs
    assert "signed in as octo on GitHub" in tunnel.summary and TUNNEL in tunnel.summary


def test_the_next_start_keeps_a_matching_port_and_removes_any_other():
    cli = FakeCli(ports={
        8765: {"protocol": "http", "hostRequestHeader": "unchanged", "originRequestHeader": "unchanged"},
        9000: {"protocol": "http"},
    })
    tunnel, _seen = make(cli)

    tunnel.prepare(8765)

    assert cli.commands() == ["user show", "list --labels", "port list", "port delete", "port show"]
    assert list(cli.ports) == [8765]


def test_a_port_that_rewrites_host_or_origin_is_recreated():
    cli = FakeCli(ports={8765: {"protocol": "http"}})
    tunnel, _seen = make(cli)

    tunnel.prepare(8765)

    assert cli.commands()[-3:] == ["port show", "port delete", "port create"]
    assert cli.ports[8765]["hostRequestHeader"] == "unchanged"


def test_without_a_labelled_tunnel_one_is_created_and_then_reused():
    cli = FakeCli(tunnels=[])
    tunnel, seen = make(cli)

    first = tunnel.prepare(8765)
    again, _ = make(cli)
    second = again.prepare(8765)

    create = next(call for call in cli.calls if call[1] == "create")
    assert create[2:] == ["--labels", "ess-adk-test", "--description", "ESS Agent Developer Kit MCP servers",
                          "--expiration", "30d", "--json"]
    assert first == second == "https://brave-owl-zz99yy8-8765.usw2.devtunnels.ms"
    assert cli.commands().count("create --labels") == 1
    assert any("created persistent tunnel brave-owl-zz99yy8.usw2" in line for line in seen.logs)


def test_a_named_account_is_matched_without_regard_to_case():
    cli = FakeCli(who=("github", "Octo-Org"))
    tunnel, seen = make(cli, account="@octo-org")

    tunnel.prepare(8765)

    assert tunnel.account == "octo-org" and seen.questions == []
    assert "tunnel   Dev Tunnels is signed in as octo-org (GitHub)." in seen.logs


def test_a_named_account_must_be_a_github_username():
    tunnel, _seen = make(FakeCli(), account="not a login!")
    with pytest.raises(UpgradeError) as invalid:
        tunnel.prepare(8765)
    assert invalid.value.code == "invalid_setting"


def test_signed_out_dev_tunnels_keeps_whichever_github_account_the_browser_signs_in_with():
    cli = FakeCli(who=None, after_login=("github", "octo_contoso"))
    tunnel, seen = make(cli)

    tunnel.prepare(8765)

    assert [CLI, "user", "login", "--github"] in cli.calls
    assert tunnel.account == "octo_contoso" and cli.who == ("github", "octo_contoso")
    assert seen.questions == [] and "user logout" not in cli.commands()
    assert any("sign in to Dev Tunnels with GitHub in the browser" in line for line in seen.logs)


def test_a_named_account_is_asked_for_in_the_browser():
    cli = FakeCli(who=None)
    tunnel, seen = make(cli, account="octo")

    tunnel.prepare(8765)

    assert any("sign in to Dev Tunnels as GitHub account octo in the browser" in line for line in seen.logs)


def test_another_account_is_replaced_only_when_the_maker_agrees():
    cli = FakeCli(who=("microsoft", "maker@contoso.com"))
    tunnel, seen = make(cli, answer=False)

    with pytest.raises(UpgradeError) as declined:
        tunnel.prepare(8765)

    assert declined.value.code == "tunnel_account_mismatch" and "Nothing is published" in declined.value.message
    assert seen.questions == ["Dev Tunnels is signed in as maker@contoso.com (Microsoft), not a GitHub account. "
                              "Sign it out and sign in with GitHub?"]
    assert cli.who == ("microsoft", "maker@contoso.com") and cli.commands() == ["user show"]

    agreed, _seen = make(cli, answer=True)
    agreed.prepare(8765)
    assert cli.commands()[1:4] == ["user show", "user logout", "user login"]
    assert cli.who == ("github", "octo")


def test_a_named_account_replaces_another_github_sign_in_only_when_the_maker_agrees():
    cli = FakeCli(who=("github", "octo-personal"))
    tunnel, seen = make(cli, account="octo", answer=False)

    with pytest.raises(UpgradeError) as declined:
        tunnel.prepare(8765)

    assert declined.value.code == "tunnel_account_mismatch" and "--tunnel-account" in declined.value.message
    assert seen.questions == ["Dev Tunnels is signed in as octo-personal (GitHub), not GitHub account octo. "
                              "Sign it out and sign in as octo?"]


def test_a_browser_sign_in_with_another_github_account_than_the_named_one_is_signed_out_again():
    cli = FakeCli(who=None, after_login=("github", "octo-personal"))
    tunnel, _seen = make(cli, account="octo")

    with pytest.raises(UpgradeError) as wrong:
        tunnel.prepare(8765)

    assert wrong.value.code == "tunnel_account_mismatch"
    assert "pass --tunnel-account octo-personal" in wrong.value.message
    assert cli.who is None and cli.commands()[-1] == "user logout"
    assert not any(call[1] in ("list", "create", "port") for call in cli.calls if call[0] == CLI)


def test_a_browser_sign_in_that_isnt_github_publishes_nothing():
    cli = FakeCli(who=None, after_login=("microsoft", "maker@contoso.com"))
    tunnel, _seen = make(cli)

    with pytest.raises(UpgradeError) as failed:
        tunnel.prepare(8765)

    assert failed.value.code == "tunnel_sign_in_failed"
    assert cli.who is None and cli.commands() == ["user show", "user login", "user show", "user logout"]


def test_an_unfinished_browser_sign_in_publishes_nothing():
    cli = FakeCli(who=None, login_code=1)
    tunnel, _seen = make(cli)

    with pytest.raises(UpgradeError) as failed:
        tunnel.prepare(8765)

    assert failed.value.code == "tunnel_sign_in_failed"
    assert cli.commands() == ["user show", "user login"]


def test_a_missing_cli_names_the_install_command_for_this_platform():
    for platform, command in (("win32", "winget install Microsoft.devtunnel"),
                              ("darwin", "brew install --cask devtunnel"),
                              ("linux", "curl -sL https://aka.ms/DevTunnelCliInstall | bash")):
        tunnel, _seen = make(FakeCli(), installed=False, platform=platform)
        with pytest.raises(UpgradeError) as missing:
            tunnel.prepare(8765)
        assert missing.value.code == "tunnel_cli_missing" and command in missing.value.message


def test_hosting_allows_anonymous_access_only_while_it_runs():
    cli = FakeCli()
    host = FakeHost(READY)
    tunnel, seen = make(cli, host=host)
    tunnel.prepare(8765)

    tunnel.start()
    hosting = set(cli.anonymous)
    tunnel.stop()
    tunnel.stop()

    assert hosting == {8765} and cli.anonymous == set()
    assert seen.spawned == [[CLI, "host", TUNNEL]] and host.terminated
    assert cli.commands().count("access reset") == 1
    assert "tunnel   forwarding https://quiet-fox-ab12cd3-8765.usw2.devtunnels.ms to port 8765" in seen.logs
    assert "tunnel   stopped; anonymous access to port 8765 is off" in seen.logs
    assert not any("stopped forwarding" in line for line in seen.logs)


def test_an_anonymous_entry_left_by_an_earlier_run_is_reused_and_still_removed_on_stop():
    cli = FakeCli(anonymous={8765})
    tunnel, _seen = make(cli)
    tunnel.prepare(8765)

    tunnel.start()
    tunnel.stop()

    assert "access create" not in cli.commands() and cli.anonymous == set()


def test_a_policy_that_refuses_anonymous_access_publishes_nothing():
    cli = FakeCli(refuse_anonymous=True)
    tunnel, seen = make(cli)
    tunnel.prepare(8765)

    with pytest.raises(UpgradeError) as refused:
        tunnel.start()

    assert refused.value.code == "tunnel_access_refused"
    assert "disabled by your organization's policy" in refused.value.message
    assert seen.spawned == [] and cli.anonymous == set()


def test_a_host_that_exits_before_it_is_ready_turns_access_off_and_says_why():
    cli = FakeCli()
    host = FakeHost(["Connecting to host tunnel relay...\n", "Tunnel host is blocked by policy.\n"], keeps_running=False)
    tunnel, _seen = make(cli, host=host)
    tunnel.prepare(8765)

    with pytest.raises(UpgradeError) as failed:
        tunnel.start()

    assert failed.value.code == "tunnel_failed"
    assert "Tunnel host is blocked by policy." in failed.value.message and "Nothing is published" in failed.value.message
    assert cli.anonymous == set()


def test_a_host_that_never_gets_ready_is_stopped():
    cli = FakeCli()
    host = FakeHost([])
    tunnel, _seen = make(cli, host=host, ready_seconds=0.05)
    tunnel.prepare(8765)

    with pytest.raises(UpgradeError) as failed:
        tunnel.start()

    assert "no answer within 0.05 seconds" in failed.value.message
    assert host.terminated and cli.anonymous == set()


def test_a_host_that_stops_while_serving_is_reported():
    cli = FakeCli()
    host = FakeHost(READY)
    tunnel, seen = make(cli, host=host)
    tunnel.prepare(8765)
    tunnel.start()

    host.exit(3)
    deadline = time.monotonic() + 5
    while not any("stopped forwarding" in line for line in seen.logs) and time.monotonic() < deadline:
        time.sleep(0.01)
    tunnel.stop()

    assert any("stopped forwarding (devtunnel exited with code 3)" in line for line in seen.logs)


def test_the_registry_loads_a_provider_by_name():
    context = TunnelContext(log=lambda _line: None, ask=lambda _question: False, account="octo")

    assert tunnels.names() == ["devtunnel"]
    loaded = tunnels.load("devtunnel", context)
    assert isinstance(loaded, DevTunnel) and loaded.context is context and loaded.label == "ess-adk-mcp"
    with pytest.raises(UpgradeError) as unknown:
        tunnels.load("frp", context)
    assert unknown.value.code == "invalid_setting"
