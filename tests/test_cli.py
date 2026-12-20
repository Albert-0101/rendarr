"""Tests for the Rendarr CLI."""

import socket

import pytest

from rendarr.cli import build_parser, main


@pytest.mark.parametrize("flag", ["-h", "--h", "--help"])
def test_cli_help_flags(flag: str, capsys: pytest.CaptureFixture[str]) -> None:
    parser = build_parser()
    with pytest.raises(SystemExit) as exc_info:
        parser.parse_args([flag])

    assert exc_info.value.code == 0
    out = capsys.readouterr().out
    assert "usage: rendarr" in out
    assert "-h, --h, --help" in out
    assert "--host" in out
    assert "--port" in out
    assert "--reload" in out


def test_cli_main_accepts_double_dash_h(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(["--h"])

    assert exc_info.value.code == 0
    assert "Run the Rendarr unified media stack." in capsys.readouterr().out


def test_cli_refuses_duplicate_instance_on_bound_port(capsys: pytest.CaptureFixture[str]) -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    port = sock.getsockname()[1]
    try:
        with pytest.raises(SystemExit) as exc_info:
            main(["--host", "0.0.0.0", "--port", str(port)])
        assert exc_info.value.code == 1
        assert f"already listening on port {port}" in capsys.readouterr().err
    finally:
        sock.close()
