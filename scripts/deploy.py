"""Deploy a source archive, preserving local files and restoring on failure."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
from datetime import datetime, timezone


def deploy(archive_path, target, revision, *, roots=None, validation_command=None, validation_cwd=None):
    target = target.resolve()
    target.mkdir(parents=True, exist_ok=True)
    with (target / '.deploy.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        entries = []
        with tarfile.open(archive_path, 'r:gz') as archive:
            for member in archive.getmembers():
                path = Path(member.name)
                if path.is_absolute() or '..' in path.parts:
                    raise ValueError(f'Unsafe archive path: {member.name}')
                if any(p in {'.env', '.git', 'venv', '.venv'} for p in path.parts):
                    raise ValueError(f'Protected path: {member.name}')
                if roots is not None and path.parts[0] not in roots:
                    continue
                if member.isdir():
                    continue
                if not member.isfile():
                    raise ValueError(f'Unsupported archive entry: {member.name}')
                destination = target / path
                if not destination.resolve().is_relative_to(target):
                    raise ValueError(f'Path outside target: {member.name}')
                if destination.is_symlink():
                    raise ValueError(f'Symlink destination: {member.name}')
                data = archive.extractfile(member).read()
                if path.suffix == '.py':
                    compile(data, member.name, 'exec')
                if destination.exists() and destination.read_bytes() == data:
                    continue
                entries.append((path, destination, data, member.mode))

        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        backup = target.parent / 'backup' / 'forum-deploy' / f'{stamp}-{revision[:12]}'
        backup.mkdir(parents=True, exist_ok=False)
        created = []
        for path, destination, _, _ in entries:
            if destination.exists():
                saved = backup / path
                saved.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(destination, saved)
            else:
                created.append(path.as_posix())
        (backup / 'manifest.json').write_text(json.dumps({
            'revision': revision,
            'created': created,
            'changed': [p.as_posix() for p, *_ in entries],
        }, indent=2))

        applied = []
        try:
            for path, destination, data, mode in entries:
                destination.parent.mkdir(parents=True, exist_ok=True)
                temporary = destination.with_name(destination.name + '.deploy-tmp')
                with temporary.open('xb') as stream:
                    stream.write(data)
                try:
                    os.chmod(temporary, destination.stat().st_mode if destination.exists() else mode)
                    os.replace(temporary, destination)
                finally:
                    temporary.unlink(missing_ok=True)
                applied.append((path, destination))
            subprocess.run(validation_command or [
                str(target / 'venv/bin/python'), '-B', '-c',
                'import database.models; '
                'from database.db_functions import db_suggestion, db_patchnote, db_qwen_embeddings',
            ], cwd=validation_cwd or target, check=True)
        except BaseException:
            for path, destination in reversed(applied):
                saved = backup / path
                if saved.exists():
                    shutil.copy2(saved, destination)
                else:
                    destination.unlink()
            raise
        (target / '.deployed-revision').write_text(revision + '\n')
        print(f'Deployed {revision}: {len(entries)} changed files; backup: {backup}')
        print('Dependencies, migrations and running processes were not changed.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', type=Path, required=True)
    parser.add_argument('--target', type=Path, default=Path('/root/ForumStatistic'))
    parser.add_argument('--revision', required=True)
    parser.add_argument('--site-target', type=Path)
    args = parser.parse_args()
    deploy(args.archive, args.target, args.revision)
    if args.site_target is not None:
        site_target = args.site_target.resolve()
        site_home = site_target.parent
        validation_code = (
            'import sys; from dotenv import load_dotenv; '
            f'load_dotenv({str(site_home / ".env")!r}); '
            f'sys.path.insert(0, {str(site_target)!r}); '
            'import main; '
            'from db.queries import get_implemented_idea_rows, get_patchnote_idea_rows; '
            'assert main.app'
        )
        deploy(
            args.archive, site_target, args.revision,
            roots={'site', 'database', 'constants'},
            validation_command=[str(site_home / '.venv/bin/python'), '-B', '-c', validation_code],
            validation_cwd=site_target / 'site',
        )
