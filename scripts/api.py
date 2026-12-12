"""Чтение API NASRAL и сверка локальных журналов. Только GET."""
import argparse
import json
import os
import shutil
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from .build_effects_db import build
else:
    from build_effects_db import build

BASE = "https://api.nasral.pro/api"
ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"


def session_cookie():
    token = os.environ.get("NASRAL_SESSION")
    if not token and (ROOT / ".env").is_file():
        for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            if key.strip() == "NASRAL_SESSION":
                token = value.strip().strip("'\"")
                break
    if not token or not token.isascii() or not token.isprintable() or ";" in token:
        raise ValueError("Проверьте NASRAL_SESSION в .env")
    return f"nasral_session={token}"


def get(path, *, session=False):
    headers = {"Accept": "application/json", "User-Agent": "nasral-stats/1.0"}
    request = urllib.request.Request(f"{BASE}/{path}", headers=headers)
    if session:
        # Не пересылаем куку при перенаправлении.
        request.add_unredirected_header("Cookie", session_cookie())
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)["data"]
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            if attempt == 2 or getattr(error, "code", None) not in (None, 429, 500, 502, 503, 504):
                raise OSError(f"{path} — {error}") from error
            time.sleep(2 ** (attempt + 1))


def index_logs(logs, pid):
    events = {}
    for event in logs:
        eid = event["id"]
        if type(eid) is not int or event["playerId"] != pid:
            raise ValueError(f"Некорректная запись для игрока {pid}, ID {eid}")
        if eid in events:
            raise ValueError(f"Повтор события {eid} у игрока {pid}")
        events[eid] = event
    return events


def fetch_logs(pid, *, session=False, local=None, full=False):
    """Read newest pages through the last known ID, checking the entire overlap."""
    prefix = "" if session else "public/"
    path = f"{prefix}player/{pid}/action-logs"
    local = local or {}
    latest = max(local, default=None)
    remote, cursors = {}, set()
    oldest = None
    url = path
    while True:
        page = get(url, session=session)
        batch, cursor = index_logs(page["logs"], pid), page["nextCursor"]
        for eid, event in batch.items():
            if oldest is not None and eid >= oldest:
                raise ValueError(f"Нарушен порядок событий игрока {pid}, ID {eid}")
            remote[eid] = event
            oldest = eid
        if cursor is None:
            break
        if not batch or not str(cursor).isdecimal() or str(cursor) in cursors:
            raise ValueError(f"Ошибка пагинации журнала игрока {pid}")
        if not full and latest is not None and oldest <= latest:
            break
        cursors.add(str(cursor))
        url = f"{path}?cursor={cursor}"
        time.sleep(0.3)

    # On a truncated fetch only IDs within the downloaded range can be checked.
    # A missing boundary must fail, even if an older event still matches.
    for eid, event in local.items():
        if cursor is not None and eid < oldest:
            continue
        if remote.get(eid) != event:
            raise ValueError(f"Событие {eid} изменилось или исчезло. Проверьте scripts/api.py check {pid}")
    return local | remote, len(cursors) + 1


def log_path(pid):
    return RAW / "action-logs" / f"player-{pid}.json"


def compare(local, remote):
    last = max(local, default=0)
    added = remote.keys() - local.keys()
    return {
        "Изменились": sorted(i for i in local.keys() & remote.keys() if local[i] != remote[i]),
        "Только локально": sorted(local.keys() - remote.keys()),
        "Пропуски до последнего ID": sorted(i for i in added if i <= last),
        "Новые": sorted(i for i in added if i > last),
    }


def read_logs(pid):
    saved = json.loads(log_path(pid).read_text(encoding="utf-8"))
    local = index_logs(saved["logs"], pid)
    if saved["playerId"] != pid or saved["total"] != len(local):
        raise ValueError("Некорректные метаданные локального журнала")
    return saved, local


def check(pid, session):
    saved, local = read_logs(pid)
    remote, pages = fetch_logs(pid, session=session)
    diff = compare(local, remote)
    same = len(local.keys() & remote.keys()) - len(diff["Изменились"])
    print(f'{saved["playerName"]} · снимок {saved["fetchedAt"]}')
    print(f"Локально {len(local)}, в API {len(remote)} ({pages} стр.), совпало {same}")
    for label, ids in diff.items():
        details = f" ({', '.join(map(str, ids))})" if ids else ""
        print(f"{label} — {len(ids)}{details}")
    for eid in diff["Новые"]:
        event = remote[eid]
        data = event.get("actionData") or {}
        effect = (data.get("effect") or {}).get("displayName", "")
        print(eid, event["createdAt"], data.get("kind", event["actionType"]), effect)
    return int(any(ids for key, ids in diff.items() if key != "Новые"))


def now():
    return datetime.now(timezone.utc).isoformat()


def catalog(endpoint):
    data = get(f"public/{endpoint}")
    if len(data["array"]) != data["count"]:
        raise ValueError(f"Неполный ответ {endpoint}")
    return {"endpoint": endpoint, "fetchedAt": now(), "array": data["array"]}


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding="utf-8")


def publish(staged, database):
    # Сначала готовим резервные копии, затем меняем файлы, базу последней.
    files = sorted((staged / "raw").rglob("*.json")) + [database]
    with TemporaryDirectory(dir=RAW.parent) as tmp:
        backups = {}
        for i, path in enumerate(files):
            target = RAW.parent / path.relative_to(staged)
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                backups[target] = shutil.copy2(target, Path(tmp) / str(i))
        replaced = []
        try:
            for path in files:
                target = RAW.parent / path.relative_to(staged)
                path.replace(target)
                replaced.append(target)
        except BaseException:
            for target in reversed(replaced):
                if target in backups:
                    backups[target].replace(target)
                else:
                    target.unlink()
            raise


def sync(*, full=False):
    players = catalog("player/list")
    effects = catalog("effect/list")
    roster = [item["player"] for item in players["array"]]
    if not roster or not effects["array"]:
        raise ValueError("Пустой список игроков или эффектов")
    if (RAW / "players.json").exists():
        old = json.loads((RAW / "players.json").read_text(encoding="utf-8"))
        missing = {item["player"]["id"] for item in old["array"]} - {p["id"] for p in roster}
        if missing:
            raise ValueError(f"В ответе API отсутствуют игроки {sorted(missing)}")
    total = added = log_pages = auctions = 0
    RAW.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=RAW.parent) as tmp:
        staged = Path(tmp)
        raw = staged / "raw"
        write_json(raw / "players.json", players)
        write_json(raw / "effects.json", effects)
        for i, player in enumerate(sorted(roster, key=lambda p: p["id"]), 1):
            pid, name = player["id"], player["name"]
            print(f"[{i}/{len(roster)}] {name}", end=" ", flush=True)
            local = read_logs(pid)[1] if log_path(pid).exists() else {}
            logs, pages = fetch_logs(pid, local=local, full=full)
            log_pages += pages
            write_json(raw / "action-logs" / f"player-{pid}.json", {
                "playerId": pid, "playerName": name, "fetchedAt": now(),
                "pages": pages, "total": len(logs), "logs": [logs[i] for i in sorted(logs)],
            })
            new = len(logs) - len(local)
            history_path = Path("auction-history") / f"player-{pid}.json"
            if full or not local or new or not (RAW / history_path).is_file():
                history = catalog(f"player/{pid}/auction-results-history")
                write_json(raw / history_path, history)
                auctions += 1
            else:
                (raw / history_path).parent.mkdir(exist_ok=True)
                shutil.copyfile(RAW / history_path, raw / history_path)
            added += new
            total += len(logs)
            print(f"— {len(logs)} событий (+{new}), загружено страниц {pages}", flush=True)
        database = build(staged)
        publish(staged, database)
    print(f"Загружено страниц журналов {log_pages}, историй аукционов {auctions}.")
    print(f"JSON и SQLite обновлены. Игроков {len(roster)}, событий {total}, новых {added}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    verify = commands.add_parser("check", help="сверить все события без записи на диск")
    verify.add_argument("player", type=int)
    verify.add_argument("--session", action="store_true", help="использовать сессионный журнал")
    commands.add_parser("me", help="проверить сессию из NASRAL_SESSION")
    update = commands.add_parser("sync", help="обновить данные всех игроков и пересобрать SQLite")
    update.add_argument("--full", action="store_true", help="полностью сверить журналы и обновить все аукционы")
    args = parser.parse_args()
    if args.command == "me":
        print("Тип сессии —", get("auth/me", session=True)["kind"])
    elif args.command == "check":
        return check(args.player, args.session)
    else:
        sync(full=args.full)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, KeyError, ValueError, TypeError, sqlite3.Error) as error:
        sys.exit(f"Ошибка загрузки или проверки данных — {error}")
