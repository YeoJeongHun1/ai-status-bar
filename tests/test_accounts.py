"""여러 계정: Orca 탐색·같은 계정 합치기·이전 판 설정 이행·조회 폴더 고르기·조회 단위·앱 폴더 지우기 가드·로그인 명세·사용량 캐시.

모든 계정 폴더·식별자·토큰은 tmp_path 아래의 가짜 값이다 (실제 계정 폴더를 읽거나 쓰지 않는다)."""
import base64
import json
import os
from datetime import datetime, timezone

import pytest

import accounts as acc
from providers import claude_code as cc
from providers import get as get_provider

CLAUDE = get_provider("claude_code")
CODEX = get_provider("codex")
FAR = 4102444800000          # 2100-01-01 (ms) — 만료 안 된 가짜 토큰
PAST = 946684800000          # 2000-01-01 (ms) — 만료된 가짜 토큰


@pytest.fixture
def home(tmp_path, monkeypatch):
    """홈·Orca 위치를 tmp 로 바꾼다. 환경변수 탐색 소스는 끈다."""
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.setattr(cc, "orca_root", lambda: str(tmp_path / "orca"))
    monkeypatch.setattr(cc, "IS_MAC", False)
    return tmp_path


def claude_dir(path, account="acc-1", org="org-A", expires=FAR, email=None, oauth_account=True):
    """가짜 Claude 설정 폴더: .credentials.json(가짜 토큰) + .claude.json(oauthAccount)."""
    os.makedirs(path, exist_ok=True)
    with open(os.path.join(path, ".credentials.json"), "w", encoding="utf-8") as f:
        json.dump({"claudeAiOauth": {"accessToken": "fake-access", "expiresAt": expires,
                                     "accountUuid": account, "organizationUuid": org}}, f)
    if oauth_account:
        oa = {"accountUuid": account, "organizationUuid": org}
        if email:
            oa["emailAddress"] = email
        with open(os.path.join(path, ".claude.json"), "w", encoding="utf-8") as f:
            json.dump({"oauthAccount": oa}, f)
    return str(path)


def orca_home(root, pid):
    return os.path.join(str(root), "orca", "claude-profiles", pid, "home")


def _jwt(claims):
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"x.{body}.y"


def codex_dir(path, account="ws-1", user="user-1", exp=4102444800):
    os.makedirs(path, exist_ok=True)
    tok = _jwt({"exp": exp, "https://api.openai.com/auth": {"chatgpt_user_id": user}})
    with open(os.path.join(path, "auth.json"), "w", encoding="utf-8") as f:
        json.dump({"tokens": {"account_id": account, "access_token": tok, "id_token": tok}}, f)
    return str(path)


def fresh_settings():
    return {"entries": [], "discovered": [], "seen_providers": []}


# ---------- 탐색 ----------

def test_orca_profiles_are_discovered_only_with_credentials(home):
    claude_dir(home / "home" / ".claude")
    p1 = claude_dir(orca_home(home, "1a2b3c4d-0000"), account="acc-2")
    os.makedirs(orca_home(home, "no-cred-profile"))                # 로그인 파일이 없는 프로필은 건너뛴다
    found = CLAUDE.discover_sources()
    assert [s for _, s in found] == ["home", "orca"]
    assert os.path.normcase(found[1][0]) == os.path.normcase(os.path.abspath(p1))
    assert CLAUDE.label(p1) == "orca-1a2b3c"                       # 이메일이 없으면 프로필 id 앞 6자
    assert cc.orca_profile_id(p1) == "1a2b3c4d-0000"
    assert cc.orca_profile_id(str(home / "home" / ".claude")) is None


def test_same_account_folders_merge_into_one_entry_but_other_org_is_separate(home):
    d = claude_dir(home / "home" / ".claude", account="acc-1", org="org-A")
    o1 = claude_dir(orca_home(home, "p1"), account="acc-1", org="org-A")
    claude_dir(orca_home(home, "p2"), account="acc-1", org="org-B")     # 같은 사람, 다른 조직 → 다른 계정
    s = fresh_settings()
    added, changed = acc.startup_discover(s, [CLAUDE])
    assert added == 2 and changed
    first, second = s["entries"]
    assert first["path"] == os.path.abspath(d) and [os.path.normcase(p) for p in first["alt_paths"]] == [os.path.normcase(os.path.abspath(o1))]
    assert first["acct"] and second["acct"] and first["acct"] != second["acct"]
    assert len(first["acct"]) == 16 and "acc-1" not in json.dumps(s)    # 식별자 원문은 설정에 남지 않는다


def test_identity_falls_back_to_credentials_fields(home):
    a = claude_dir(home / "a", account="acc-9", org="org-9", oauth_account=False)
    b = claude_dir(home / "b", account="acc-9", org="org-9")
    assert acc.acct_id(CLAUDE, a) == acc.acct_id(CLAUDE, b) != ""
    assert acc.acct_id(CLAUDE, str(home / "missing")) == ""


def test_codex_identity_uses_account_and_user(home):
    a = codex_dir(home / "c1", account="team", user="u1")
    b = codex_dir(home / "c2", account="team", user="u2")              # 팀 워크스페이스 공유 → 사람이 다르면 다른 계정
    c = codex_dir(home / "c3", account="team", user="u1")
    assert acc.acct_id(CODEX, a) != acc.acct_id(CODEX, b)
    assert acc.acct_id(CODEX, a) == acc.acct_id(CODEX, c)
    assert CODEX.token_expiry(a) == datetime.fromtimestamp(4102444800)


def test_legacy_settings_get_new_orca_accounts_but_deleted_ones_stay_deleted(home):
    claude_dir(home / "home" / ".claude", account="acc-1")               # 이전 판이 보여 줬고 사용자가 지운 계정
    o = claude_dir(orca_home(home, "p1"), account="acc-2")               # 새 소스(Orca)
    legacy = {"entries": [], "discovered": None, "seen_providers": ["claude_code", "codex"]}
    added, changed = acc.startup_discover(legacy, [CLAUDE])
    assert added == 1 and changed
    assert [os.path.normcase(e["path"]) for e in legacy["entries"]] == [os.path.normcase(os.path.abspath(o))]
    assert isinstance(legacy["discovered"], list) and len(legacy["discovered"]) == 2
    # 다음 실행: 바뀐 것 없음
    assert acc.startup_discover(legacy, [CLAUDE]) == (0, False)
    # Orca 항목도 지우면 다음 시작 때 되살아나지 않는다
    legacy["entries"] = []
    assert acc.startup_discover(legacy, [CLAUDE])[0] == 0 and legacy["entries"] == []
    # «다시 탐색» 은 사용자가 누른 것 — 지운 계정도 다시 붙인다(같은 계정은 한 항목)
    assert acc.rescan(legacy["entries"], [CLAUDE]) == (2, 0)


def test_legacy_settings_keep_existing_entries_and_fill_acct(home):
    d = claude_dir(home / "home" / ".claude", account="acc-1")
    o = claude_dir(orca_home(home, "p1"), account="acc-1")              # 같은 계정의 Orca 사본 → 기존 항목에 붙는다
    legacy = {"entries": [{"provider": "claude_code", "path": os.path.abspath(d), "label": "me", "enabled": True,
                           "windows": {"5h": True, "7d": False}}],
              "discovered": None, "seen_providers": ["claude_code", "codex"]}
    added, _ = acc.startup_discover(legacy, [CLAUDE])
    assert added == 0 and len(legacy["entries"]) == 1
    e = legacy["entries"][0]
    assert e["label"] == "me" and e["windows"] == {"5h": True, "7d": False} and e["acct"]
    assert [os.path.normcase(p) for p in e["alt_paths"]] == [os.path.normcase(os.path.abspath(o))]


def test_first_run_discovers_everything(home):
    claude_dir(home / "home" / ".claude", account="acc-1")
    codex_dir(home / "home" / ".codex")
    s = fresh_settings()
    s["discovered"] = None          # 이전 판 설정이라도 처음 보는 제공자(seen_providers 에 없음)의 폴더는 다 붙는다
    added, _ = acc.startup_discover(s, [CLAUDE, CODEX])
    assert added == 2 and sorted(s["seen_providers"]) == ["claude_code", "codex"]


# ---------- 합치기 · 조회 ----------

def test_merge_duplicates_remaps_keys(home):
    entries = [
        {"provider": "claude_code", "path": "A", "label": "a", "enabled": False, "windows": {}, "alt_paths": [], "acct": "aaaa"},
        {"provider": "claude_code", "path": "B", "label": "b", "enabled": True, "windows": {}, "alt_paths": ["C"], "acct": "aaaa"},
        {"provider": "codex", "path": "D", "label": "d", "enabled": True, "windows": {}, "alt_paths": [], "acct": "aaaa"},
    ]
    assert acc.duplicate_groups(entries) == [[0, 1]]
    remap = acc.merge_duplicates(entries)
    assert remap == {"claude_code|B": "claude_code|A"}
    assert [e["path"] for e in entries] == ["A", "D"]
    assert entries[0]["alt_paths"] == ["B", "C"] and entries[0]["enabled"] is True


def test_pick_folder_prefers_valid_token(home):
    expired = claude_dir(home / "x", expires=PAST)
    valid = claude_dir(home / "y", expires=FAR)
    assert acc.pick_folder(CLAUDE, [expired, valid]) == valid
    assert acc.pick_folder(CLAUDE, [expired, claude_dir(home / "z", expires=PAST)]) == expired     # 다 만료 → 첫 폴더
    assert acc.pick_folder(CLAUDE, [valid]) == valid and acc.pick_folder(CLAUDE, []) is None


def test_fetch_units_dedupe_same_account():
    key = lambda e: f"{e['provider']}|{e['path']}"
    entries = [
        {"provider": "claude_code", "path": "A", "alt_paths": ["A2"], "acct": "x"},
        {"provider": "claude_code", "path": "B", "alt_paths": [], "acct": "x"},
        {"provider": "claude_code", "path": "C", "alt_paths": [], "acct": ""},
        {"provider": "claude_code", "path": "D", "alt_paths": [], "acct": ""},
        {"provider": "codex", "path": "E", "alt_paths": [], "acct": "x"},
    ]
    units = acc.fetch_units(entries, key)
    assert [u["key"] for u in units] == ["claude_code|A", "claude_code|C", "claude_code|D", "codex|E"]
    assert units[0]["entry_keys"] == ["claude_code|A", "claude_code|B"] and units[0]["paths"] == ["A", "A2", "B"]


# ---------- 앱이 만든 폴더 ----------

def test_managed_folder_guard(tmp_path):
    cfg = tmp_path / "cfg"
    d = acc.make_managed_dir(str(cfg), CLAUDE, now=datetime(2026, 12, 3, 9, 0, 0))
    assert os.path.basename(d) == "claude-20261203-090000"
    d2 = acc.make_managed_dir(str(cfg), CLAUDE, now=datetime(2026, 12, 3, 9, 0, 0))
    assert os.path.basename(d2) == "claude-20261203-090000-2"
    assert acc.is_managed(d, str(cfg))
    other = tmp_path / "elsewhere"
    other.mkdir()
    (other / "keep.txt").write_text("x")
    nested = os.path.join(d2, "sub")
    os.makedirs(nested)
    assert not acc.is_managed(str(other), str(cfg))
    assert not acc.is_managed(nested, str(cfg))                       # 바로 아래가 아니면 아님
    assert not acc.is_managed(acc.accounts_dir(str(cfg)), str(cfg))   # accounts 폴더 자체도 아님
    with pytest.raises(ValueError):
        acc.remove_managed(str(other), str(cfg))
    assert (other / "keep.txt").exists()
    with open(os.path.join(d, ".credentials.json"), "w") as f:
        f.write("{}")
    os.chmod(os.path.join(d, ".credentials.json"), 0o444)             # 읽기 전용 파일도 지운다
    acc.remove_managed(d, str(cfg))
    assert not os.path.exists(d)


def test_managed_guard_rejects_junction(tmp_path):
    _winapi = pytest.importorskip("_winapi")
    cfg = tmp_path / "cfg"
    target = tmp_path / "real-account"
    target.mkdir()
    (target / "keep.txt").write_text("x")
    os.makedirs(acc.accounts_dir(str(cfg)))
    link = os.path.join(acc.accounts_dir(str(cfg)), "claude-junction")
    try:
        _winapi.CreateJunction(str(target), link)
    except Exception as e:      # 권한·파일시스템 문제면 건너뛴다
        pytest.skip(f"junction not available: {e}")
    try:
        assert not acc.is_managed(link, str(cfg))
        with pytest.raises(ValueError):
            acc.remove_managed(link, str(cfg))
        assert (target / "keep.txt").exists()
    finally:
        os.rmdir(link)


# ---------- 로그인 명세 ----------

NASTY = r'C:\Users\me\AI Status Bar\accounts\a b&c"d%PATH%;$(x)`e'


def test_login_spec_passes_values_only_through_env():
    spec = acc.login_spec(CLAUDE, NASTY, message="msg \"&", title="t;x", which=lambda name: r"C:\bin\claude.exe", platform="win32")
    cmd = spec["argv"][-1]
    assert spec["argv"][1:5] == ["-NoLogo", "-NoProfile", "-NoExit", "-Command"]
    assert cmd == "$Host.UI.RawUI.WindowTitle = $env:AISB_TITLE; Write-Host $env:AISB_MSG; & $env:AISB_CLI auth login"
    assert NASTY not in " ".join(spec["argv"])
    assert spec["env"]["CLAUDE_CONFIG_DIR"] == NASTY and spec["env"]["AISB_CLI"] == r"C:\bin\claude.exe"
    assert spec["env"]["AISB_MSG"] == "msg \"&" and spec["env"]["AISB_TITLE"] == "t;x"
    cx = acc.login_spec(CODEX, NASTY, which=lambda name: "codex.cmd", platform="win32")
    assert cx["env"]["CODEX_HOME"] == NASTY and cx["argv"][-1].endswith("& $env:AISB_CLI login")


def test_login_spec_none_without_cli_or_off_windows():
    assert acc.login_spec(CLAUDE, "x", which=lambda name: None, platform="win32") is None
    assert acc.login_spec(CLAUDE, "x", which=lambda name: "/usr/bin/claude", platform="darwin") is None


def test_launch_login_never_uses_shell(monkeypatch):
    seen = {}

    def fake_popen(argv, **kw):
        seen["argv"], seen["kw"] = argv, kw
        return "proc"
    monkeypatch.setattr(acc.subprocess, "Popen", fake_popen)
    spec = acc.login_spec(CLAUDE, NASTY, which=lambda name: "claude.exe", platform="win32")
    assert acc.launch_login(spec) == "proc"
    assert seen["kw"]["shell"] is False and isinstance(seen["argv"], list)


def test_login_finished_detects_new_or_changed_file(tmp_path):
    d = str(tmp_path)
    before = acc.cred_stamp(CLAUDE, d)
    assert before is None and not acc.login_finished(CLAUDE, d, before)
    p = tmp_path / ".credentials.json"
    p.write_text("{}")
    assert acc.login_finished(CLAUDE, d, before)
    stamp = acc.cred_stamp(CLAUDE, d)
    assert not acc.login_finished(CLAUDE, d, stamp)
    os.utime(p, (stamp + 5, stamp + 5))
    assert acc.login_finished(CLAUDE, d, stamp)


# ---------- 사용량 캐시 ----------

def test_cache_round_trip_keeps_only_numbers(tmp_path):
    reset = datetime(2026, 12, 3, 12, 9, tzinfo=timezone.utc)
    fetched = datetime(2026, 12, 3, 10, 0, 0)
    usage = {"windows": [{"key": "5h", "pct": 42.0, "resets_at": reset}, {"key": "7d", "pct": 71.0, "resets_at": None}],
             "scoped": [{"model": "Fable", "pct": 56.0}], "fetched_at": fetched,
             "token": "fake-secret", "email": "someone@example.com"}
    key = r"claude_code|C:\Users\me\.claude"
    path = acc.cache_path(str(tmp_path))
    acc.save_cache(path, {key: usage, "codex|x": None})
    raw = open(path, encoding="utf-8").read()
    assert "fake-secret" not in raw and "@" not in raw and "Users" not in raw and ".claude" not in raw
    back = acc.load_cache(path)
    assert list(back) == [acc.cache_key(key)]
    u = back[acc.cache_key(key)]
    assert u["fetched_at"] == fetched
    assert u["windows"][0]["pct"] == 42.0 and u["windows"][0]["resets_at"] == reset.astimezone().replace(tzinfo=None)
    assert u["windows"][1]["resets_at"] is None and u["scoped"] == [{"model": "Fable", "pct": 56.0}]
    assert set(u) == {"windows", "scoped", "fetched_at"}


def test_cache_tolerates_garbage(tmp_path):
    p = tmp_path / "usage.json"
    assert acc.load_cache(str(p)) == {}
    p.write_text("not json")
    assert acc.load_cache(str(p)) == {}
    p.write_text(json.dumps({"items": {"k": {"fetched_at": "x"}, "j": {"fetched_at": 1.0, "windows": [{"key": "5h", "pct": "9"}]}}}))
    out = acc.load_cache(str(p))
    assert list(out) == ["j"] and out["j"]["windows"] == []


def test_entry_extras_and_discovered_sanitize():
    assert acc.entry_extras({}) == {"alt_paths": [], "acct": ""}
    assert acc.entry_extras({"alt_paths": ["a", 3, ""], "acct": "XYZ"}) == {"alt_paths": ["a"], "acct": ""}
    assert acc.entry_extras({"alt_paths": "a", "acct": "0123abcd"}) == {"alt_paths": [], "acct": "0123abcd"}
    assert acc.sanitize_discovered(None) is None and acc.sanitize_discovered(["a", 1]) == ["a"]
