"""Create a consistent SQLite backup, including committed WAL data."""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import os

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', help='Backup destination, preferably on another drive')
    args = parser.parse_args()
    source = Path(os.environ.get('TABIQUE_DB', Path(__file__).resolve().parents[1] / 'data' / 'tabique.sqlite3'))
    if not source.is_file():
        parser.error(f'Database not found: {source}')
    dest = Path(args.directory)
    dest.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    output = dest / f'tabique-{stamp}.sqlite3'
    with sqlite3.connect(f'{source.resolve().as_uri()}?mode=ro', uri=True) as src, sqlite3.connect(output) as dst:
        src.backup(dst)
        if dst.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise RuntimeError('Backup did not pass integrity check')
    print(output)

if __name__ == '__main__':
    main()
