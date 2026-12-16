"""
계정 관리 — 순수 로직 (tkinter 없음, pytest 대상: tests/test_accounts.py).

- 같은 계정 판별: 제공자의 identity()(Claude: accountUuid+organizationUuid, Codex: account_id+chatgpt_user_id)를
  SHA-1 16자로 줄인 «acct». 설정 파일에는 이 해시만 남는다(식별자·이메일 원문 없음).
- 탐색 결과 합치기: 같은 acct 의 폴더가 또 나오면 새 항목을 만들지 않고 그 항목의 alt_paths 에 붙인다.
- 시작 시 탐색: settings["discovered"] = 탐색이 한 번이라도 내놓은 폴더. 여기 든 폴더는 다시 붙이지 않는다
  → 사용자가 지운 계정은 되살아나지 않고, 새로 생긴 폴더(Orca 새 프로필 등)만 붙는다.
  이 키가 없는 이전 판 설정은 «이전 판도 보던 소스»(env·home·keychain)를 이미 본 것으로 기록만 하고 새 소스(Orca)만 붙인다.
- 조회 폴더 고르기: 한 계정의 여러 폴더 중 토큰이 아직 유효한(만료가 가장 늦은) 폴더. **토큰은 갱신하지 않는다.**
- 폴더의 로그인 계정이 바뀐 경우 (같은 폴더에서 /login 으로 다른 계정에 들어감):
  항목 = 계정(acct). 조회·연결 정보 직전에 폴더마다 계정을 다시 계산해, 항목 계정과 **다른 계정이 된 폴더는 후보에서 뺀다**
  (다른 계정의 사용량이 이 항목에 섞이지 않게). 남은 폴더가 없으면 «err_account_changed».
  확정은 사용자가 누른 동작에서만(reconcile): «다시 탐색»·«다시 로그인» 때 — 주 폴더가 다른 계정이 됐으면 항목이 그 새 계정을
  따르고(항목 키 = 주 폴더라서 바의 줄·고정 항목·상태줄 연결이 그대로 유지된다; 라벨·값·캐시는 새 계정 것으로 다시),
  다른 계정이 된 alt 폴더는 떼어 내 그 계정의 항목에 붙이거나 새 항목으로 만든다.
- 조회 단위: 같은 계정을 가리키는 항목이 둘 이상이어도 요청은 한 번 (폭주 방지).
- 앱이 만든 계정 폴더(«계정 추가»): <설정 폴더>/accounts/<cli>-<시각>. 지우기는 이 폴더 바로 아래·링크 아님일 때만.
- 공식 CLI 로그인 실행 명세: 경로·문구는 환경변수로만 넘기고 명령 문자열에 끼워 넣지 않는다(셸 주입 없음).
- 사용량 캐시: 마지막 성공 값의 수치·리셋 시각·모델명·조회 시각만. 키는 항목 키+계정 해시의 SHA-1 (경로 원문 없음). 토큰·이메일 없음.
"""
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
from datetime import datetime

ACCOUNTS_SUBDIR = "accounts"
CACHE_NAME = os.path.join("cache", "usage.json")
CACHE_STR_MAX = 40


def norm(path):
    return os.path.normcase(os.path.abspath(str(path))).rstrip("\\/")


def acct_id(provider, path):
    """같은 계정이면 같은 16자 해시. 모르면 ""."""
    try:
        raw = provider.identity(path)
    except Exception:
        raw = None
    if not raw:
        return ""
    return hashlib.sha1(f"{provider.id}|{raw}".encode("utf-8")).hexdigest()[:16]


def entry_extras(raw):
    """설정 파일의 항목에서 이 판이 더한 필드만 정리: alt_paths(문자열 목록) · acct(16자 hex). (Windows·macOS 공용)"""
    alts = raw.get("alt_paths") if isinstance(raw.get("alt_paths"), list) else []
    acct = raw.get("acct") if isinstance(raw.get("acct"), str) else ""
    return {"alt_paths": [str(p) for p in alts if isinstance(p, str) and p][:16],
            "acct": acct if len(acct) <= 32 and all(c in "0123456789abcdef" for c in acct) else ""}


def sanitize_discovered(raw):
    """discovered 목록 — 이 키가 없던 이전 판 설정이면 None (startup_discover 가 이행 규칙을 쓴다)."""
    if not isinstance(raw, list):
        return None
    return [str(x) for x in raw if isinstance(x, str)][:2000]


def path_accts(provider, paths):
    """폴더마다 지금 로그인된 계정의 해시 ("" = 알 수 없음)."""
    return {p: acct_id(provider, p) for p in paths}


def usable_paths(provider, acct, paths, ids=None):
    """조회·연결 정보에 쓸 폴더 — 지금 계정이 acct 와 같거나 알 수 없는 폴더. 다른 계정이 된 폴더는 뺀다 (acct 가 비면 전부)."""
    paths = list(paths)
    if not acct:
        return paths
    ids = ids if ids is not None else path_accts(provider, paths)
    return [p for p in paths if ids.get(p, "") in ("", acct)]


def foreign_paths(provider, e, ids=None):
    """항목의 폴더 중 다른 계정이 된 것 (행 표시·reconcile 용)."""
    if not e.get("acct"):
        return []
    paths = entry_paths(e)
    ids = ids if ids is not None else path_accts(provider, paths)
    return [p for p in paths if ids.get(p) and ids[p] != e["acct"]]


def reconcile(entries, providers, only=None, origins=None):
    """폴더의 계정이 바뀐 것을 확정한다 («다시 탐색»·«다시 로그인», 그리고 조회 직전의 follow_accounts).
    only: 이 폴더(정규화 경로)들을 가진 항목만. → (adopted, detached)
      adopted  = 주 폴더가 다른 계정이 되어 그 새 계정을 따르게 된 항목들 (호출자가 라벨·값·캐시를 새로 한다)
      detached = 떼어 낸 (provider, 폴더) — 호출자가 add_found 로 다시 붙인다.
    origins: dict 를 주면 {정규화 폴더: (떼기 전 항목의 계정, 그 폴더의 지금 계정)} 를 채운다."""
    by_id = {p.id: p for p in providers}
    adopted, detached = [], []
    for e in entries:
        p = by_id.get(e["provider"])
        if not p:
            continue
        paths = entry_paths(e)
        if only is not None and not ({norm(x) for x in paths} & set(only)):
            continue
        ids = path_accts(p, paths)
        prim = ids.get(paths[0], "")
        before = e.get("acct") or ""
        if prim and prim != e.get("acct"):
            if e.get("acct"):
                adopted.append(e)
            e["acct"] = prim
        keep = []
        for x in list(e.get("alt_paths") or []):
            if e.get("acct") and ids.get(x) and ids[x] != e["acct"]:   # 항목 계정을 모르면 떼지 않는다
                detached.append((p, x))
                if origins is not None:
                    origins[norm(x)] = (before, ids[x])
            else:
                keep.append(x)
        e["alt_paths"] = keep
    return adopted, detached


def follow_accounts(entries, providers):
    """조회 직전 자동으로: 폴더의 로그인 계정이 바뀐 것을 따른다 («다시 탐색» 을 누르지 않아도).
    - 주 폴더가 다른 계정이 되면 항목이 그 계정을 따른다 (항목 키 = 주 폴더 → 바의 줄·고정 항목 참조는 그대로).
    - 다른 계정이 된 다른 폴더는 떼어 낸다: 그 계정의 항목이 있으면 거기 붙이고, 그 폴더가 **원래 이 항목의 계정**
      그대로면(주 폴더만 바뀐 경우) 그 계정의 새 항목으로 남긴다 — 목록에 있던 계정이 사라지지 않게.
      그 밖(목록에 없는 다른 계정 — 사용자가 지운 계정일 수 있음)은 되살리지 않고 떼기만 한다 («다시 탐색» 이 붙인다).
    항목 수는 폴더 수를 넘지 않는다 (전환이 잦아도 불어나지 않음). → (adopted, added, changed)"""
    before = json.dumps([(e["provider"], e["path"], e.get("acct"), e.get("alt_paths")) for e in entries])
    origins = {}
    adopted, detached = reconcile(entries, providers, origins=origins)
    added = []
    for p, x in detached:
        prev, cur = origins.get(norm(x), ("", ""))
        if any(e["provider"] == p.id and e.get("acct") == cur for e in entries):
            add_found(entries, p, x, cur)                  # 그 계정의 항목에 붙인다
        elif cur == prev:
            st, e = add_found(entries, p, x, cur)          # 원래 이 항목의 계정 — 새 항목으로 남긴다
            if st == "added":
                added.append(e)
    after = json.dumps([(e["provider"], e["path"], e.get("acct"), e.get("alt_paths")) for e in entries])
    return adopted, added, before != after


# ---------- 표시 이름 (계정 ID / 직접 입력) ----------
# 직접 입력한 이름은 폴더가 아니라 **계정**(acct = provider+identity 해시)에 묶는다 → settings["names"] = {이름 키: 이름}.
# 폴더의 계정이 바뀌면 새 계정의 이름(없으면 그 계정의 ID), 이전 계정으로 돌아오면 이전 이름이 돌아온다.
# 계정을 모르는 폴더(identity 없음)는 그 폴더에 묶는다 ("dir:" + 항목 키 해시 — 경로 원문은 남기지 않는다).

NAMES_MAX = 64
NAME_MAX = 40


def name_key(e):
    if e.get("acct"):
        return e["acct"]
    return "dir:" + hashlib.sha1(f"{e['provider']}|{norm(e['path'])}".encode("utf-8")).hexdigest()[:16]


def _valid_name_key(k):
    h = k[4:] if k.startswith("dir:") else k
    return isinstance(k, str) and 0 < len(h) <= 32 and all(c in "0123456789abcdef" for c in h)


def sanitize_names(raw):
    """settings["names"] — 이 키가 없던 이전 판 설정이면 None (migrate_names 가 채운다)."""
    if not isinstance(raw, dict):
        return None
    out = {}
    for k, v in raw.items():
        if _valid_name_key(k) and isinstance(v, str) and v.strip():
            out[k] = v.strip()[:NAME_MAX]
    return dict(list(out.items())[-NAMES_MAX:])


def set_name(names, key, name):
    """직접 입력 이름을 넣거나(맨 뒤로 — 최근 것) 비운다(계정 ID 로). 개수는 NAMES_MAX 까지 (오래된 것부터 버림)."""
    name = (name or "").strip()[:NAME_MAX]
    names.pop(key, None)
    if name:
        names[key] = name
        while len(names) > NAMES_MAX:
            names.pop(next(iter(names)))
    return names


def account_id_label(provider, e):
    """«계정 ID» — 지금 로그인된 계정의 ID (이메일 @ 앞부분, 모르면 폴더 이름)."""
    try:
        return provider.label(e["path"])
    except Exception:
        return os.path.basename(os.path.normpath(e["path"]))


def display_name(provider, e, names):
    return (names or {}).get(name_key(e)) or account_id_label(provider, e)


def apply_names(entries, providers, names):
    """항목의 label(표시 이름 — 저장 파일에도 남는 캐시)을 계정 기준으로 다시 정한다. 바뀐 개수."""
    by_id = {p.id: p for p in providers}
    n = 0
    for e in entries:
        p = by_id.get(e["provider"])
        if not p:
            continue
        name = display_name(p, e, names)
        if e.get("label") != name:
            e["label"] = name
            n += 1
    return n


def migrate_names(entries, providers):
    """이전 판 설정(names 키 없음) → names. 저장 label 이 그 계정의 ID 와 같으면 «계정 ID», 다르면 «직접 입력»으로
    **저장된 acct** 에 묶는다. 폴더가 그사이 다른 계정이 됐으면 옛 이름은 옛 계정(저장 acct)에 남고 새 계정에는 붙지 않는다.
    옛 계정의 ID 를 지금 알 수 없으면(폴더가 다른 계정) 폴더 기본 이름과 같을 때만 «계정 ID» 로 본다."""
    by_id = {p.id: p for p in providers}
    names = {}
    for e in entries:
        p = by_id.get(e["provider"])
        label = (e.get("label") or "").strip()
        if not p or not label:
            continue
        saved = e.get("acct") or ""
        ref = None                                         # 저장 acct 로 지금도 로그인된 폴더
        for x in entry_paths(e):
            if not saved or acct_id(p, x) == saved:
                ref = x
                break
        if ref is not None:
            try:
                is_id = label == p.label(ref)
            except Exception:
                is_id = False
        else:
            try:
                is_id = label == p.folder_label(e["path"])
            except Exception:
                is_id = False
        if not is_id:
            set_name(names, saved or name_key(e), label)
    return names


def entry_paths(e):
    """항목의 폴더들 — 기본 폴더(path) 먼저, 그다음 같은 계정의 다른 폴더(alt_paths)."""
    out, seen = [], set()
    for p in [e["path"]] + list(e.get("alt_paths") or []):
        if norm(p) not in seen:
            seen.add(norm(p))
            out.append(p)
    return out


def known_dirs(entries):
    return {(e["provider"], norm(p)) for e in entries for p in entry_paths(e)}


def new_entry(provider, path, acct=""):
    return {"provider": provider.id, "path": path, "label": provider.label(path), "enabled": True,
            "windows": {}, "alt_paths": [], "acct": acct}


def add_found(entries, provider, path, acct=None):
    """폴더 하나를 목록에 반영 → ("known" | "attached" | "added", 항목).
    같은 계정(acct)인 항목이 있으면 그 항목의 alt_paths 에 붙이고, 없으면 새 항목을 뒤에 붙인다."""
    if (provider.id, norm(path)) in known_dirs(entries):
        for e in entries:
            if e["provider"] == provider.id and norm(path) in {norm(p) for p in entry_paths(e)}:
                return "known", e
        return "known", None
    acct = acct_id(provider, path) if acct is None else acct
    if acct:
        for e in entries:
            if e["provider"] == provider.id and e.get("acct") == acct:
                e.setdefault("alt_paths", []).append(path)
                return "attached", e
    e = new_entry(provider, path, acct)
    entries.append(e)
    return "added", e


def fill_acct(entries, providers):
    """acct 가 비어 있는 항목(이전 판 설정)에 계정 해시를 채운다. 바뀐 개수."""
    by_id = {p.id: p for p in providers}
    n = 0
    for e in entries:
        p = by_id.get(e["provider"])
        if p and not e.get("acct"):
            for path in entry_paths(e):
                a = acct_id(p, path)
                if a:
                    e["acct"] = a
                    n += 1
                    break
    return n


def startup_discover(settings, providers):
    """시작할 때마다 돈다. 처음 보는 폴더만 목록에 붙이고(같은 계정이면 alt_paths 로), 본 폴더는 discovered 에 기록한다.
    돌려주는 값: (새 항목 수, 설정이 바뀌었나)."""
    before = json.dumps([settings.get("entries"), settings.get("discovered"), settings.get("seen_providers")], sort_keys=True, default=str)
    discovered = settings.get("discovered")
    legacy = discovered is None
    seen = set(discovered or [])
    seen_providers = set(settings.get("seen_providers") or [])
    entries = settings["entries"]
    fill_acct(entries, providers)
    added = 0
    for p in providers:
        try:
            found = p.discover_sources()
        except Exception:
            found = []
        for d, src in found:
            k = f"{p.id}|{norm(d)}"
            if k in seen:
                continue
            seen.add(k)
            if legacy and p.id in seen_providers and src != "orca":
                continue            # 이전 판이 이미 보여 준 폴더 — 목록에 없다면 사용자가 지운 것
            st, _ = add_found(entries, p, d)
            added += st == "added"
    for e in entries:
        for path in entry_paths(e):
            seen.add(f"{e['provider']}|{norm(path)}")
    settings["discovered"] = sorted(seen)
    settings["seen_providers"] = sorted(seen_providers | {p.id for p in providers})
    after = json.dumps([settings.get("entries"), settings.get("discovered"), settings.get("seen_providers")], sort_keys=True, default=str)
    return added, before != after


def rescan(entries, providers, dismissed=None, skipped=None):
    """«다시 탐색» — 목록에 없는 계정을 다시 붙인다. 사용자가 **삭제한 계정**(dismissed)은 건너뛴다
    («삭제한 계정 복원» 을 눌러야 돌아온다 — 지운 계정이 다시 탐색 때마다 되살아나지 않게).
    skipped: 리스트를 주면 건너뛴 (제공자, 폴더) 를 담는다. → (새 항목 수, alt 로 붙인 수)."""
    added = attached = 0
    dismissed = set(dismissed or [])
    for p in providers:
        try:
            found = p.discover_sources()
        except Exception:
            found = []
        for d, _src in found:
            if is_dismissed(dismissed, p, d):
                if skipped is not None:
                    skipped.append((p, d))
                continue
            st, _ = add_found(entries, p, d)
            added += st == "added"
            attached += st == "attached"
    return added, attached


# ---------- 삭제한 계정 (다시 탐색이 되살리지 않는다) ----------
# settings["dismissed"] = ["<제공자>|<정규화 폴더>", "acct:<제공자>|<계정 해시>", ...]  (경로·해시만 — 토큰·이메일 없음)

DISMISSED_MAX = 200


def sanitize_dismissed(raw):
    if not isinstance(raw, list):
        return []
    return [str(x)[:1024] for x in raw if isinstance(x, str) and x][-DISMISSED_MAX:]


def dismiss_keys(e):
    """항목 하나(삭제됨)를 가리키는 키들 — 그 항목의 모든 폴더 + 계정 해시."""
    keys = [f"{e['provider']}|{norm(p)}" for p in entry_paths(e)]
    if e.get("acct"):
        keys.append(f"acct:{e['provider']}|{e['acct']}")
    return keys


def is_dismissed(dismissed, provider, path, acct=None):
    """이 폴더(또는 이 폴더의 로그인 계정)가 삭제된 것인가."""
    if f"{provider.id}|{norm(path)}" in dismissed:
        return True
    acct = acct_id(provider, path) if acct is None else acct
    return bool(acct) and f"acct:{provider.id}|{acct}" in dismissed


def dismiss(dismissed, e):
    """항목을 삭제 목록에 올린다 (순서 유지·중복 없음·상한)."""
    out = [k for k in dismissed if k not in set(dismiss_keys(e))] + dismiss_keys(e)
    return out[-DISMISSED_MAX:]


def undismiss(dismissed, provider, path, acct=None):
    """사용자가 직접 추가한 폴더·계정은 삭제 목록에서 뺀다."""
    acct = acct_id(provider, path) if acct is None else acct
    drop = {f"{provider.id}|{norm(path)}"}
    if acct:
        drop.add(f"acct:{provider.id}|{acct}")
    return [k for k in dismissed if k not in drop]


# ---------- 보이는 계정 고르기 (모두 / 서비스별 하나씩 전환) ----------
# settings["view_mode"] = "all" | "switch", settings["active"] = {제공자 id: 항목 키}.
# switch: 켜 둔 계정 중 서비스마다 «활성» 하나만 바에 보인다 (조회는 켜 둔 전부 — 전환하면 바로 값이 보이게).

VIEW_MODES = ("all", "switch")


def sanitize_view_mode(v):
    return v if v in VIEW_MODES else "all"


def sanitize_active(raw):
    if not isinstance(raw, dict):
        return {}
    return {str(k)[:64]: str(v)[:2048] for k, v in raw.items() if isinstance(k, str) and isinstance(v, str) and v}


def shown_entries(entries, mode, active, key_of):
    """바에 그릴 항목. all 이면 그대로, switch 면 서비스마다 활성 항목 하나 (활성이 없거나 꺼졌으면 그 서비스의 첫 항목)."""
    entries = list(entries)
    if mode != "switch":
        return entries
    active = active or {}
    pick = {}
    for e in entries:
        pid = e["provider"]
        if pid not in pick or key_of(e) == active.get(pid):
            pick[pid] = e
    return [e for e in entries if pick.get(e["provider"]) is e]


def duplicate_groups(entries):
    """같은 acct 를 가진 항목 묶음 (2개 이상인 것만) — «같은 계정 합치기» 대상."""
    groups = {}
    for i, e in enumerate(entries):
        if e.get("acct"):
            groups.setdefault((e["provider"], e["acct"]), []).append(i)
    return [ix for ix in groups.values() if len(ix) > 1]


def merge_duplicates(entries):
    """같은 계정 항목을 첫 항목 하나로 합친다(나머지의 폴더는 alt_paths 로). → {지운 항목 키: 남긴 항목 키}."""
    remap = {}
    drop = set()
    for ix in duplicate_groups(entries):
        keep = entries[ix[0]]
        for i in ix[1:]:
            e = entries[i]
            for p in entry_paths(e):
                if norm(p) not in {norm(q) for q in entry_paths(keep)}:
                    keep.setdefault("alt_paths", []).append(p)
            keep["enabled"] = keep["enabled"] or e["enabled"]
            remap[f"{e['provider']}|{e['path']}"] = f"{keep['provider']}|{keep['path']}"
            drop.add(i)
    entries[:] = [e for i, e in enumerate(entries) if i not in drop]
    return remap


def pick_folder(provider, paths, now=None):
    """조회에 쓸 폴더: 토큰 만료가 아직 안 지난 것 중 가장 늦게 만료되는 것. 없으면 첫 폴더(조회가 «만료» 를 낸다)."""
    paths = list(paths)
    if len(paths) <= 1:
        return paths[0] if paths else None
    now = now or datetime.now()
    best, best_exp = None, None
    for p in paths:
        try:
            exp = provider.token_expiry(p)
        except Exception:
            exp = None
        if exp and exp > now and (best_exp is None or exp > best_exp):
            best, best_exp = p, exp
    return best or paths[0]


def fetch_units(entries, key_of):
    """같은 계정(acct)을 가리키는 항목들을 한 조회 단위로 묶는다.
    → [{"key": 첫 항목 키, "provider", "acct", "paths": 폴더 합집합, "entry_keys": [...]}]
    조회 직전에 usable_paths(provider, acct, paths) 로 다른 계정이 된 폴더를 뺀다."""
    units, by_acct = [], {}
    for e in entries:
        k = key_of(e)
        ga = (e["provider"], e.get("acct")) if e.get("acct") else None
        if ga and ga in by_acct:
            u = by_acct[ga]
            u["entry_keys"].append(k)
            for p in entry_paths(e):
                if norm(p) not in {norm(q) for q in u["paths"]}:
                    u["paths"].append(p)
            continue
        u = {"key": k, "provider": e["provider"], "acct": e.get("acct") or "", "paths": entry_paths(e), "entry_keys": [k]}
        units.append(u)
        if ga:
            by_acct[ga] = u
    return units


# ---------- 앱이 만든 계정 폴더 ----------

def accounts_dir(config_dir):
    return os.path.join(config_dir, ACCOUNTS_SUBDIR)


def make_managed_dir(config_dir, provider, now=None):
    """<config>/accounts/<cli>-YYYYmmdd-HHMMSS (겹치면 -2, -3…). 이름에는 영숫자·하이픈만."""
    now = now or datetime.now()
    base = accounts_dir(config_dir)
    os.makedirs(base, exist_ok=True)
    stem = f"{provider.cli_name}-{now:%Y%m%d-%H%M%S}"
    path, n = os.path.join(base, stem), 1
    while os.path.exists(path):
        n += 1
        path = os.path.join(base, f"{stem}-{n}")
    os.makedirs(path)
    return path


def _is_link_or_junction(path):
    try:
        if os.path.islink(path):
            return True
        st = os.lstat(path)
        return bool(getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))
    except OSError:
        return True


def is_managed(path, config_dir):
    """앱이 만든 계정 폴더인가 — <config>/accounts 의 **바로 아래** 실제 폴더일 때만 True.
    폴더 자신·accounts 폴더·설정 폴더 중 하나라도 링크·정션이면 False (다른 곳의 폴더를 지우게 되지 않게)."""
    try:
        cfg = os.path.abspath(config_dir)
        base = os.path.abspath(accounts_dir(cfg))
        p = os.path.abspath(path)
        if not os.path.isdir(p) or any(_is_link_or_junction(x) for x in (p, base, cfg)):
            return False
        if os.path.normcase(os.path.dirname(p)) != os.path.normcase(base):
            return False
        return os.path.normcase(os.path.dirname(os.path.realpath(p))) == os.path.normcase(os.path.realpath(base))
    except Exception:
        return False


def remove_managed(path, config_dir, _before_rmtree=None):
    """앱이 만든 폴더만 지운다. 그 밖의 폴더면 ValueError (아무것도 지우지 않음).
    rmtree 바로 앞에서 한 번 더 검사한다. 다 지우지 못하면 OSError (실패를 삼키지 않는다)."""
    if not is_managed(path, config_dir):
        raise ValueError("not an app-managed account folder")
    if _before_rmtree:
        _before_rmtree()                       # 테스트용: 검사와 삭제 사이에 바뀌는 상황을 흉내
    if not is_managed(path, config_dir):
        raise ValueError("not an app-managed account folder")
    errors = []

    def _retry(func, p, exc):
        try:
            os.chmod(p, stat.S_IWRITE)
            func(p)
        except Exception as e:
            errors.append(e)
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_retry)
    else:
        shutil.rmtree(path, onerror=_retry)
    if os.path.exists(path):
        raise OSError(f"could not delete: {errors[0] if errors else 'unknown'}")


# ---------- 공식 CLI 로그인 ----------

def cred_stamp(provider, folder):
    """로그인 파일의 (수정 시각 ns, 크기). 없으면 None — 로그인 전후 비교용."""
    try:
        st = os.stat(os.path.join(folder, provider.cred_file))
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def login_finished(provider, folder, before_stamp, now=None):
    """로그인이 끝났나 — 로그인 파일이 새로 생겼거나 바뀌었고(수정 시각·크기), **그 안의 토큰 만료가 아직 미래**일 때만 True.
    파일을 건드리기만 했거나(만료된 토큰 그대로) 쓰는 도중이면 아직 아니다."""
    cur = cred_stamp(provider, folder)
    if cur is None or (before_stamp is not None and cur == before_stamp):
        return False
    try:
        exp = provider.token_expiry(folder)
    except Exception:
        exp = None
    return bool(exp and exp > (now or datetime.now()))


def powershell_exe():
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    p = os.path.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    return p if os.path.isfile(p) else "powershell.exe"


def login_spec(provider, folder, message="", title="", which=shutil.which, platform=None):
    """새 터미널에서 공식 CLI 로그인을 띄울 명세 {"argv", "env", "cwd", "exe"}. CLI 가 없으면 None.
    - 계정 폴더는 환경변수(CLAUDE_CONFIG_DIR / CODEX_HOME)로만, CLI 경로·안내 문구·창 제목도 환경변수로만 넘긴다.
      PowerShell 명령 문자열은 상수(제공자의 고정 하위 명령만) — 폴더 이름의 공백·따옴표·&·% 가 명령으로 해석되지 않는다.
    - -NoExit: 로그인이 끝나거나 실패해도 창이 남아 메시지를 읽을 수 있다(사용자가 닫는다).
    - 앱은 자격증명을 다루지 않는다 — 로그인은 CLI 가 하고, 앱은 로그인 파일이 생겼는지만 본다."""
    platform = platform or sys.platform
    if platform != "win32" or not provider.cli_name or not provider.login_args:
        return None
    exe = which(provider.cli_name)
    if not exe:
        return None
    env = dict(os.environ)
    env.pop(provider.env_var, None)            # 이 앱이 물려받은 값(예: Orca 터미널의 CLAUDE_CONFIG_DIR)은 버린다
    if not provider.is_default_dir(folder):
        env[provider.env_var] = folder         # 기본 폴더(홈\.claude · 홈\.codex)면 설정하지 않는다 — CLI 가 홈의 .claude.json 등을 쓰게
    env["AISB_CLI"] = exe
    env["AISB_MSG"] = message or ""
    env["AISB_TITLE"] = title or ""
    command = ("$Host.UI.RawUI.WindowTitle = $env:AISB_TITLE; Write-Host $env:AISB_MSG; & $env:AISB_CLI "
               + " ".join(provider.login_args))
    argv = [powershell_exe(), "-NoLogo", "-NoProfile", "-NoExit", "-Command", command]
    return {"argv": argv, "env": env, "cwd": os.path.expanduser("~"), "exe": exe}


def launch_login(spec):
    """명세대로 새 콘솔 창을 띄운다 (shell=False). Popen 을 돌려준다."""
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    return subprocess.Popen(spec["argv"], env=spec["env"], cwd=spec["cwd"], creationflags=flags, shell=False,
                            stdin=None, stdout=None, stderr=None, close_fds=True)


def ps_quote(s):
    """PowerShell 작은따옴표 문자열 — 안의 ' 는 '' 로. ($ · ` · " 는 작은따옴표 안에서 해석되지 않는다)"""
    return "'" + str(s).replace("'", "''") + "'"


def manual_login_command(provider, folder):
    """CLI 를 못 찾았을 때 안내용으로 «보여 주기만» 하는 명령 (실행하지 않는다). 기본 폴더면 환경변수 없이."""
    cmd = f'{provider.cli_name} {" ".join(provider.login_args)}'
    if provider.is_default_dir(folder):
        return f'Remove-Item Env:{provider.env_var} -ErrorAction SilentlyContinue; {cmd}'
    return f'$env:{provider.env_var} = {ps_quote(folder)}; {cmd}'


# ---------- 사용량 캐시 (마지막 성공 값) ----------

def cache_path(config_dir):
    return os.path.join(config_dir, CACHE_NAME)


def cache_key(entry_key, acct=""):
    """항목 키(+ 계정 해시)의 SHA-1. 같은 폴더가 다른 계정이 되면 키가 달라져 이전 계정의 값이 섞이지 않는다."""
    raw = f"{entry_key}|{acct}" if acct else str(entry_key)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _ts(dt):
    return dt.timestamp() if isinstance(dt, datetime) else None


def _dt(v):
    try:
        return datetime.fromtimestamp(float(v)) if v is not None else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def usage_to_cache(usage):
    """usage → 캐시 한 칸. 수치·리셋 시각·창 키·모델명·조회 시각만 (그 밖의 키는 버린다)."""
    return {
        "fetched_at": _ts(usage.get("fetched_at")),
        "windows": [{"key": str(w.get("key"))[:CACHE_STR_MAX], "pct": float(w.get("pct") or 0), "resets_at": _ts(w.get("resets_at"))}
                    for w in usage.get("windows") or []],
        "scoped": [{"model": str(s.get("model"))[:CACHE_STR_MAX], "pct": float(s.get("pct") or 0)} for s in usage.get("scoped") or []],
    }


def usage_from_cache(item):
    if not isinstance(item, dict):
        return None
    fetched = _dt(item.get("fetched_at"))
    if fetched is None:
        return None
    wins, scoped = [], []
    for w in item.get("windows") or []:
        if isinstance(w, dict) and isinstance(w.get("pct"), (int, float)) and w.get("key"):
            wins.append({"key": str(w["key"])[:CACHE_STR_MAX], "pct": float(w["pct"]), "resets_at": _dt(w.get("resets_at"))})
    for s in item.get("scoped") or []:
        if isinstance(s, dict) and isinstance(s.get("pct"), (int, float)) and s.get("model"):
            scoped.append({"model": str(s["model"])[:CACHE_STR_MAX], "pct": float(s["pct"])})
    return {"windows": wins, "scoped": scoped, "fetched_at": fetched}


def load_cache(path):
    """{캐시 키: usage}. 없거나 깨졌으면 {}."""
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:
        return {}
    out = {}
    for k, item in ((raw or {}).get("items") or {}).items() if isinstance(raw, dict) else []:
        u = usage_from_cache(item)
        if u:
            out[str(k)] = u
    return out


def save_cache(path, usages_by_entry_key, accts=None):
    """{항목 키: usage} 를 원자적으로 쓴다. 지금 목록에 있는 항목만 (지운 계정의 값은 남기지 않는다).
    accts: {항목 키: 계정 해시} — 캐시 키에 넣는다. 메인 스레드에서만 부른다(임시 파일 이름이 하나라서)."""
    accts = accts or {}
    items = {cache_key(k, accts.get(k, "")): usage_to_cache(u) for k, u in usages_by_entry_key.items() if u}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"v": 1, "items": items}, f, ensure_ascii=False)
    os.replace(tmp, path)
