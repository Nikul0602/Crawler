"""Server startup defaults must be safe for production use."""

import sys
import types


def test_main_server_reload_is_opt_in(monkeypatch):
    import main

    calls = []
    fake_uvicorn = types.SimpleNamespace(
        run=lambda *args, **kwargs: calls.append((args, kwargs))
    )
    monkeypatch.setitem(sys.modules, "uvicorn", fake_uvicorn)

    main.run_server()
    assert calls[-1][1]["reload"] is False

    main.run_server(reload=True)
    assert calls[-1][1]["reload"] is True
