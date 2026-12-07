import asyncio
from types import SimpleNamespace

import httpx

from backend.services import code_runner


class _FakeAsyncClient:
    def __init__(self, handler, *args, **kwargs):
        self._handler = handler

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def post(self, url, json=None):
        return self._handler(url, json)


def test_python_hello_world(monkeypatch):
    captured = {}

    def handler(url, payload):
        captured["url"] = url
        captured["payload"] = payload
        return SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"run": {"stdout": "hello world\n", "stderr": "", "code": 0}},
        )

    monkeypatch.setattr(
        code_runner.httpx,
        "AsyncClient",
        lambda *args, **kwargs: _FakeAsyncClient(handler, *args, **kwargs),
    )

    result = asyncio.run(code_runner.execute_code("python", "print('hello world')"))
    assert result.stdout == "hello world\n"
    assert result.stderr == ""
    assert result.exit_code == 0
    assert result.timed_out is False
    assert captured["payload"]["language"] == "python"
    assert captured["payload"]["run_timeout"] == 3000


def test_infinite_loop_times_out_at_3s(monkeypatch):
    def handler(url, payload):
        raise httpx.ReadTimeout("timed out")

    monkeypatch.setattr(
        code_runner.httpx,
        "AsyncClient",
        lambda *args, **kwargs: _FakeAsyncClient(handler, *args, **kwargs),
    )

    result = asyncio.run(code_runner.execute_code("python", "while True: pass", timeout_ms=3000))
    assert result.timed_out is True
    assert result.exit_code == 124
    assert result.runtime_ms == 3000


def test_javascript_execution(monkeypatch):
    captured = {}

    def handler(url, payload):
        captured["payload"] = payload
        return SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"run": {"stdout": "42\n", "stderr": "", "code": 0}},
        )

    monkeypatch.setattr(
        code_runner.httpx,
        "AsyncClient",
        lambda *args, **kwargs: _FakeAsyncClient(handler, *args, **kwargs),
    )

    result = asyncio.run(code_runner.execute_code("javascript", "console.log(42);"))
    assert result.stdout == "42\n"
    assert result.exit_code == 0
    assert result.timed_out is False
    assert captured["payload"]["language"] == "javascript"
    assert captured["payload"]["files"][0]["name"] == "main.js"


def test_wrong_answer_exit_code(monkeypatch):
    def handler(url, payload):
        return SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                "run": {
                    "stdout": "wrong\n",
                    "stderr": "AssertionError",
                    "code": 1,
                }
            },
        )

    monkeypatch.setattr(
        code_runner.httpx,
        "AsyncClient",
        lambda *args, **kwargs: _FakeAsyncClient(handler, *args, **kwargs),
    )

    result = asyncio.run(code_runner.execute_code("python", "assert False"))
    assert result.exit_code == 1
    assert result.stderr == "AssertionError"
    assert result.timed_out is False
