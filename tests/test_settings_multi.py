"""v1.4 설정 키(bar · discovered · 항목 alt_paths/acct): 이전 판 파일 이행, 왕복 저장, macOS 판이 저장해도 지워지지 않음."""
import json
import sys

import pytest

import bar_model as bm
from mac import settings as MS
from mac import settings_model as MM

CUSTOM_BAR = {"layout": "custom", "look": {"reset": "left", "bar_w": 60, "font": 120, "warn": 40, "danger": 70},
              "blocks": [{"id": "b1", "label": "Claude", "tail": True,
                          "lines": [{"account": "claude_code|A", "metric": "7d", "text": "{account}",
                                     "show": {"label": True, "bar": False, "pct": True, "reset": True}},
                                    {"account": "claude_code|B", "metric": "7d", "text": "{account}"}]},
                         {"id": "b2", "lines": [{"account": "codex|gone", "metric": "5h"}]}]}
ENTRIES = [{"provider": "claude_code", "path": "A", "label": "work", "enabled": True, "windows": {},
            "alt_paths": ["A2"], "acct": "0123456789abcdef"},
           {"provider": "claude_code", "path": "B", "label": "home", "enabled": True, "windows": {"5h": False}}]


if sys.platform == "win32":
    import ai_status_bar as B      # tkinter·ctypes.windll — Windows 판 전용
else:
    B = None


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    if B is None:
        pytest.skip("Windows 판 전용")
    monkeypatch.setattr(B, "CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(B, "SETTINGS_PATH", str(tmp_path / "settings.json"))
    monkeypatch.setattr(B, "OLD_SETTINGS_PATH", str(tmp_path / "old" / "settings.json"))
    return tmp_path


def test_previous_version_file_migrates_to_auto_layout(cfg):
    (cfg / "settings.json").write_text(json.dumps({
        "entries": [{"provider": "claude_code", "path": "A", "label": "work", "enabled": True, "windows": {"5h": True}}],
        "display_mode": "click", "fixed_entry": "claude_code|A", "seen_providers": ["claude_code", "codex"]}), encoding="utf-8")
    s = B.load_settings()
    assert s["bar"] == bm.DEFAULT_BAR                              # 이전 판과 같은 모습
    assert s["discovered"] is None                                 # → 시작 때 이행 규칙(지운 계정 안 살림)
    assert s["entries"][0]["alt_paths"] == [] and s["entries"][0]["acct"] == ""
    assert s["fixed_entry"] == "claude_code|A"


def test_no_file_means_fresh_discovery(cfg):
    s = B.load_settings()
    assert s["discovered"] == [] and s["bar"]["layout"] == "auto"


def test_new_keys_round_trip_and_unknown_accounts_dropped(cfg):
    (cfg / "settings.json").write_text(json.dumps({"entries": ENTRIES, "bar": CUSTOM_BAR, "discovered": ["claude_code|x"]}),
                                       encoding="utf-8")
    s = B.load_settings()
    assert [b["id"] for b in s["bar"]["blocks"]] == ["b1"]          # 지워진 계정만 가리키던 블록은 빠진다
    assert s["bar"]["look"]["bar_w"] == 60 and s["bar"]["blocks"][0]["lines"][0]["show"]["bar"] is False
    assert s["entries"][0]["alt_paths"] == ["A2"] and s["entries"][0]["acct"] == "0123456789abcdef"
    B.save_settings(s)
    again = B.load_settings()
    assert again["bar"] == s["bar"] and again["discovered"] == ["claude_code|x"] and again["entries"] == s["entries"]


def test_mac_load_keeps_new_keys(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text(json.dumps({"entries": ENTRIES, "bar": CUSTOM_BAR, "discovered": ["claude_code|x"]}), encoding="utf-8")
    s = MS.load_settings(str(p))
    assert s["bar"]["layout"] == "custom" and [b["id"] for b in s["bar"]["blocks"]] == ["b1"]
    assert s["entries"][0]["alt_paths"] == ["A2"] and s["discovered"] == ["claude_code|x"]
    MS.save_settings(s, str(p))
    assert MS.load_settings(str(p)) == s


def test_mac_settings_window_save_preserves_new_keys(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text(json.dumps({"entries": ENTRIES, "bar": CUSTOM_BAR, "discovered": ["claude_code|x"]}), encoding="utf-8")
    s = MS.load_settings(str(p))
    form, rows = MM.form_from_settings(s), MM.rows_from_settings(s)
    form["display_mode"] = "slide"
    out = MM.form_to_settings(form, rows)
    assert out["bar"] == s["bar"] and out["entries"][0]["alt_paths"] == ["A2"] and out["entries"][0]["acct"] == s["entries"][0]["acct"]
    assert "claude_code|x" in out["discovered"] and any(k.startswith("claude_code|") and k.lower().endswith("a2") for k in out["discovered"])
    # macOS 창에서 계정 B 를 지우면 그 계정을 가리키던 줄도 빠진다
    out2 = MM.form_to_settings(form, rows[:1])
    assert [ln["account"] for b in out2["bar"]["blocks"] for ln in b["lines"]] == ["claude_code|A"]
    # 저장한 파일을 다시 읽어도 같다 (Windows 판도 같은 sanitize_bar 로 읽는다)
    p.write_text(json.dumps(out), encoding="utf-8")
    assert MS.load_settings(str(p))["bar"] == out["bar"]


def test_mac_keeps_legacy_discovered_none(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text(json.dumps({"entries": ENTRIES}), encoding="utf-8")
    s = MS.load_settings(str(p))
    assert s["discovered"] is None
    out = MM.form_to_settings(MM.form_from_settings(s), MM.rows_from_settings(s))
    assert out["discovered"] is None and out["bar"]["layout"] == "auto"


def test_mac_preserves_names_v141(tmp_path):
    """v1.4.1 표시 이름(names) — macOS 판이 읽고 저장해도 그대로, 없던 파일은 None 그대로(Windows 가 이행)."""
    p = tmp_path / "settings.json"
    p.write_text(json.dumps({"entries": ENTRIES, "names": {"0123456789abcdef": "회사", "bad key": "x"}}), encoding="utf-8")
    s = MS.load_settings(str(p))
    assert s["names"] == {"0123456789abcdef": "회사"}
    out = MM.form_to_settings(MM.form_from_settings(s), MM.rows_from_settings(s))
    assert out["names"] == {"0123456789abcdef": "회사"}
    p.write_text(json.dumps({"entries": ENTRIES}), encoding="utf-8")
    s2 = MS.load_settings(str(p))
    assert s2["names"] is None
    assert MM.form_to_settings(MM.form_from_settings(s2), MM.rows_from_settings(s2))["names"] is None


def test_windows_migrates_names_once(cfg, monkeypatch):
    """이전 판 파일(names 없음) → 시작 때 한 번 이행. 이행 뒤 파일에는 names 가 생긴다."""
    (cfg / "settings.json").write_text(json.dumps({"entries": ENTRIES}), encoding="utf-8")
    s = B.load_settings()
    assert s["names"] is None
    B.prepare_accounts(s, [])                 # 제공자 없이: 이행 규칙만 (계정을 못 읽으면 폴더 기본 이름과 비교)
    assert s["names"] == {} or isinstance(s["names"], dict)
    B.save_settings(s)
    assert B.load_settings()["names"] == s["names"]
