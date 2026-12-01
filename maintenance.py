"""Read-only health probe and consistent SQLite backup."""
import argparse
from contextlib import closing
import logging
import os
from pathlib import Path
import sqlite3
import tempfile
import time

HEARTBEAT_MAX_AGE = 600


def open_source(path, timeout=5):
    return sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True, timeout=timeout)


def healthy(path):
    try:
        with closing(open_source(path)) as db:
            heartbeat = db.execute("select value from config where key='heartbeat'").fetchone()
            return heartbeat is not None and 0 <= time.time()-float(heartbeat[0]) <= HEARTBEAT_MAX_AGE
    except (sqlite3.Error, TypeError, ValueError):
        return False


def backup(source, destination):
    if source.resolve() == destination.resolve():
        raise ValueError('Укажи другую папку или имя для резервной копии.')
    with tempfile.NamedTemporaryFile(dir=destination.parent, prefix='.radar-backup-', delete=False) as file:
        temporary = Path(file.name)
    try:
        deadline = time.monotonic() + 60

        def progress(status, remaining, total):
            if time.monotonic() > deadline:
                raise TimeoutError('SQLite не успела завершить резервное копирование.')

        with closing(open_source(source)) as db, closing(sqlite3.connect(temporary)) as snapshot:
            db.backup(snapshot, pages=128, progress=progress)
            if snapshot.execute('pragma quick_check').fetchall() != [('ok',)]:
                raise ValueError('Проверка резервной копии завершилась ошибкой.')
        os.replace(temporary,destination)
    finally:
        temporary.unlink(missing_ok=True)


def backup_if_due(source, destination, *, now=None):
    if now is None:
        now = time.time()
    try:
        age = now - destination.stat().st_mtime
    except FileNotFoundError:
        pass
    else:
        if 0 <= age < 86400:
            return False
    backup(source, destination)
    return True


def backup_worker(source, destination):
    logger = logging.getLogger("radar.backup")
    while True:
        try:
            if backup_if_due(source, destination):
                logger.info("Ежедневная копия SQLite обновлена: %s", destination.name)
        except (OSError, sqlite3.Error, ValueError):
            logger.exception("Не удалось обновить копию SQLite. Повтор через 5 минут.")
        time.sleep(300)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=('health','backup'))
    parser.add_argument('destination', type=Path, nargs='?')
    args = parser.parse_args()
    directory = Path(os.environ.get('RADAR_DATA',Path(__file__).resolve().parent))
    source = directory/'radar.sqlite'
    if args.action == 'health':
        raise SystemExit(0 if healthy(source) else 1)
    backup(source,args.destination or directory/'backup.sqlite')
