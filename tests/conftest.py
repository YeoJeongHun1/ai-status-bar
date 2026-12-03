import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate_applog(tmp_path_factory, monkeypatch):
    """테스트가 applog.warn 을 타도 실제 %LOCALAPPDATA%/AIStatusBar/logs 에 쓰지 않게 — 로그 위치를 tmp 로."""
    import logging
    import applog
    d = str(tmp_path_factory.getbasetemp() / "applog")
    monkeypatch.setattr(applog, "LOG_DIR", d)
    monkeypatch.setattr(applog, "LOG_PATH", os.path.join(d, "error.log"))
    monkeypatch.setattr(applog, "_logger", None)
    yield
    lg = logging.getLogger("aistatusbar")
    for h in list(lg.handlers):
        lg.removeHandler(h)
        h.close()
