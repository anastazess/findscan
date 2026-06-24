import sqlite3
import hashlib
import os
import sys
from datetime import datetime

DB = "file_index.db"


def init_db():
    with sqlite3.connect(DB) as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS scans (
                id INTEGER PRIMARY KEY,
                path TEXT,
                timestamp TEXT
            );
            CREATE TABLE IF NOT EXISTS files (
                id INTEGER PRIMARY KEY,
                scan_id INTEGER,
                path TEXT,
                size INTEGER,
                mtime REAL,
                hash TEXT,
                FOREIGN KEY (scan_id) REFERENCES scans(id)
            );
            CREATE INDEX IF NOT EXISTS idx_hash ON files(hash);
            CREATE INDEX IF NOT EXISTS idx_path ON files(path);
        """)


def hash_file(path, quick=False):
    try:
        h = hashlib.md5()
        with open(path, 'rb') as f:
            if quick:
                h.update(f.read(65536))
            else:
                for chunk in iter(lambda: f.read(65536), b''):
                    h.update(chunk)
        return h.hexdigest()
    except (IOError, PermissionError):
        return None


def scan(folder, use_hash=True):
    folder = os.path.abspath(folder)
    if not os.path.isdir(folder):
        print(f"Папка не найдена: {folder}")
        return None

    init_db()
    with sqlite3.connect(DB) as conn:
        cur = conn.execute("INSERT INTO scans (path, timestamp) VALUES (?, ?)",
                           (folder, datetime.now().isoformat()))
        scan_id = cur.lastrowid

        count = 0
        for root, _, files in os.walk(folder):
            for name in files:
                path = os.path.join(root, name)
                try:
                    stat = os.stat(path)
                    file_hash = hash_file(path) if use_hash else None
                    conn.execute(
                        "INSERT INTO files (scan_id, path, size, mtime, hash) VALUES (?, ?, ?, ?, ?)",
                        (scan_id, path, stat.st_size, stat.st_mtime, file_hash)
                    )
                    count += 1
                    if count % 100 == 0:
                        print(f"\rОбработано: {count}", end="", flush=True)
                except (IOError, PermissionError):
                    pass

        print(f"\nСкан #{scan_id}: {count} файлов в {folder}")
        return scan_id


def find_duplicates(scan_id=None):
    init_db()
    with sqlite3.connect(DB) as conn:
        where = f"WHERE scan_id = {scan_id}" if scan_id else ""
        rows = conn.execute(f"""
            SELECT hash, GROUP_CONCAT(path, '|'), COUNT(*), SUM(size)
            FROM files {where}
            WHERE hash IS NOT NULL
            GROUP BY hash HAVING COUNT(*) > 1
            ORDER BY SUM(size) DESC
        """).fetchall()

        if not rows:
            print("Дубликаты не найдены")
            return

        total_waste = 0
        for hash_, paths, count, size in rows:
            files = paths.split('|')
            waste = size - (size // count)
            total_waste += waste
            print(f"\n[{hash_[:8]}] {count} копий, можно освободить: {waste // 1024}KB")
            for f in files[:5]:
                print(f"  {f}")
            if len(files) > 5:
                print(f"  ... и ещё {len(files) - 5}")

        print(f"\n{'=' * 50}\nВсего можно освободить: {total_waste // 1024 // 1024}MB")


def compare_scans(id1, id2):
    init_db()
    with sqlite3.connect(DB) as conn:
        def get_files(sid):
            return {row[0]: row[1:] for row in
                    conn.execute("SELECT path, size, hash FROM files WHERE scan_id = ?", (sid,))}

        files1, files2 = get_files(id1), get_files(id2)

        base1 = conn.execute("SELECT path FROM scans WHERE id = ?", (id1,)).fetchone()[0]
        base2 = conn.execute("SELECT path FROM scans WHERE id = ?", (id2,)).fetchone()[0]

        norm1 = {p.replace(base1, ''): (p, *v) for p, v in files1.items()}
        norm2 = {p.replace(base2, ''): (p, *v) for p, v in files2.items()}

        only1 = set(norm1) - set(norm2)
        only2 = set(norm2) - set(norm1)
        common = set(norm1) & set(norm2)

        changed = [(k, norm1[k], norm2[k]) for k in common if norm1[k][2] != norm2[k][2]]

        print(f"Сравнение скана #{id1} и #{id2}")
        print(f"{'=' * 50}")
        print(f"Только в #{id1}: {len(only1)} файлов")
        print(f"Только в #{id2}: {len(only2)} файлов")
        print(f"Изменено: {len(changed)} файлов")
        print(f"Совпадает: {len(common) - len(changed)} файлов")

        if only1 and len(only1) <= 10:
            print(f"\nОтсутствуют в #{id2}:")
            for p in list(only1)[:10]:
                print(f"  {norm1[p][0]}")

        if changed and len(changed) <= 10:
            print(f"\nИзменённые файлы:")
            for k, v1, v2 in changed[:10]:
                print(f"  {k}")


def list_scans():
    init_db()
    with sqlite3.connect(DB) as conn:
        rows = conn.execute("""
            SELECT s.id, s.path, s.timestamp, COUNT(f.id), SUM(f.size)
            FROM scans s LEFT JOIN files f ON s.id = f.scan_id
            GROUP BY s.id ORDER BY s.id DESC
        """).fetchall()

        if not rows:
            print("Нет сохранённых сканов")
            return

        print(f"{'ID':<4} {'Файлов':<10} {'Размер':<12} {'Дата':<20} {'Путь'}")
        print("=" * 80)
        for id_, path, ts, count, size in rows:
            size_mb = (size or 0) // 1024 // 1024
            print(f"{id_:<4} {count or 0:<10} {size_mb}MB{'':<6} {ts[:19]:<20} {path}")


def show_help():
    print("""
Использование: python indexer.py <команда> [аргументы]

Команды:
  scan <папка>        - Сканировать папку
  scan-fast <папка>   - Быстрое сканирование (без хешей)
  list                - Список сканов
  dups [scan_id]      - Найти дубликаты
  compare <id1> <id2> - Сравнить два скана (проверка бэкапа)
  clear               - Очистить базу данных
""")


def main():
    if len(sys.argv) < 2:
        show_help()
        return

    cmd = sys.argv[1]
    args = sys.argv[2:]

    commands = {
        'scan': lambda: scan(args[0]) if args else print("Укажите папку"),
        'scan-fast': lambda: scan(args[0], use_hash=False) if args else print("Укажите папку"),
        'list': list_scans,
        'dups': lambda: find_duplicates(int(args[0]) if args else None),
        'compare': lambda: compare_scans(int(args[0]), int(args[1])) if len(args) >= 2 else print("Укажите два ID"),
        'clear': lambda: (os.remove(DB), print("База очищена")) if os.path.exists(DB) else print("База пуста"),
    }

    commands.get(cmd, show_help)()


if __name__ == "__main__":
    main()