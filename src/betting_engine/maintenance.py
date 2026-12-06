"""Bounded generated caches. Decisions, model versions and user ledger are durable."""
from pathlib import Path
from contextlib import closing
import json, time, shutil, sqlite3, os
try:
    from .providers import DATA
except ImportError:
    try:
        from betting_engine.providers import DATA
    except ImportError:
        DATA = Path(__file__).resolve().parent.parent.parent / "data"

STAKE_ARCHIVE_MAX_AGE_SECONDS = 7 * 86400
STAKE_ARCHIVE_MAX_FILES = 50000
_STAKE_REF = None


def _referenced_stake_archives(db_path):
    """Hashes of stake_api_archive blobs cited by decisions/bets; None if unreadable.

    None means "cannot prove what is referenced" and disables archive pruning for
    this cycle rather than risking deletion of settlement evidence.
    """
    import re
    import sqlite3
    global _STAKE_REF
    if _STAKE_REF is None:
        _STAKE_REF = re.compile(r'stake_api_archive/([0-9a-f]{64})\.json\.gz')
    if not Path(db_path).is_file():
        return set()
    try:
        con = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True, timeout=10)
        try:
            refs = set()
            for table, cols in (('system_decisions', ('payload', 'outcome_evidence')), ('bets', ('payload',))):
                try:
                    for row in con.execute(f"SELECT {', '.join(cols)} FROM {table}"):
                        for value in row:
                            if value:
                                refs.update(_STAKE_REF.findall(value if isinstance(value, str) else str(value)))
                except sqlite3.OperationalError:
                    continue
            return refs
        finally:
            con.close()
    except Exception:
        return None


def maintain(root=DATA):
    root = Path(root)
    raw = root / 'raw'
    now = time.time()
    kept = set()
    removed = 0

    # 1. Prune raw cache
    if raw.is_dir():
        kept = set()
        blobs = []
        total = 0
        for entry in os.scandir(raw):
            if entry.name.endswith('.json'):
                kept.add(entry.name[:-5] + '.data')
            elif entry.name.endswith('.data'):
                try:
                    st = entry.stat()
                    blobs.append((Path(entry.path), st))
                    total += st.st_size
                except OSError:
                    pass
        for path, stat in sorted(blobs, key=lambda x: x[1].st_mtime):
            if path.name in kept or now - stat.st_mtime < 300:
                continue
            if now - stat.st_mtime > 7 * 86400 or total > 1024**3:
                path.unlink(missing_ok=True)
                total -= stat.st_size
                removed += 1
    else:
        total = 0

    # 2. Prune quotes cache
    quotes_dir = root / 'quotes'
    if quotes_dir.is_dir():
        quotes = [(p, p.stat()) for p in quotes_dir.glob('*.json')]
        qtotal = sum(s.st_size for _, s in quotes)
        for path, stat in sorted(quotes, key=lambda x: x[1].st_mtime):
            if now - stat.st_mtime < 300:
                continue
            if now - stat.st_mtime > 30 * 86400 or qtotal > 256 * 1024**2:
                path.unlink(missing_ok=True)
                qtotal -= stat.st_size
                removed += 1
    else:
        qtotal = 0

    # 3. Automated cleanup of staging releases older than 6 hours (using ctime & mtime to avoid copystat race)
    staging = root / 'releases' / 'staging'
    staging_removed = 0
    if staging.is_dir():
        for item in staging.iterdir():
            try:
                st = item.stat()
                if item.is_dir() and (now - max(st.st_mtime, st.st_ctime) > 21600):
                    shutil.rmtree(item)
                    staging_removed += 1
            except Exception:
                pass

    # 4. Automated cleanup of old development workspaces older than 24 hours
    # NOTE: shutil.copytree(accepted, workspace) copies accepted's old st_mtime onto workspace via copystat!
    # Always check max(st_mtime, st_ctime) and active_run_ids so a live preparing workspace is NEVER deleted.
    workspaces = root / 'development' / 'workspaces'
    workspaces_removed = 0
    if workspaces.is_dir():
        protected_ws = set()
        try:
            import json
            w_path = root / 'development' / 'worker.json'
            if w_path.exists():
                w_data = json.loads(w_path.read_text(encoding='utf-8'))
                if w_data.get('run_id'):
                    protected_ws.add(w_data['run_id'])
                for act in w_data.get('active_tasks', []):
                    if isinstance(act, dict) and act.get('run_id'):
                        protected_ws.add(act['run_id'])
            s_path = root / 'development' / 'state.json'
            if s_path.exists():
                s_data = json.loads(s_path.read_text(encoding='utf-8'))
                for t_row in (s_data.get('tasks') or {}).values():
                    if isinstance(t_row, dict):
                        for k in ('run_id', 'previous_run_id'):
                            if t_row.get(k):
                                protected_ws.add(t_row[k])
        except Exception:
            pass
        for item in workspaces.iterdir():
            if item.name in protected_ws:
                continue
            try:
                st = item.stat()
                if item.is_dir() and (now - max(st.st_mtime, st.st_ctime) > 86400):
                    shutil.rmtree(item)
                    workspaces_removed += 1
                    if workspaces_removed >= 200:
                        break
            except Exception:
                pass

    # 4c. Automated cleanup of unreferenced outcome feedback archives
    protected_of_paths = set()
    latest_of = root / 'outcome_feedback' / 'latest.json'
    if latest_of.exists():
        try:
            import json
            of_state = json.loads(latest_of.read_text(encoding='utf-8'))
            refs = [of_state.get('latest_review')]
            for row in (of_state.get('proposals') or {}).values():
                if isinstance(row, dict):
                    refs.extend([row.get('review'), row.get('first_review')])
                    for rkey in ('review_receipt', 'first_receipt'):
                        rcpt = row.get(rkey)
                        if isinstance(rcpt, dict) and rcpt.get('path'):
                            protected_of_paths.add(str((root / rcpt['path']).resolve()))
            for ref in refs:
                if isinstance(ref, dict) and ref.get('path'):
                    rev_p = (root / ref['path']).resolve()
                    protected_of_paths.add(str(rev_p))
                    if rev_p.exists():
                        try:
                            rev_doc = json.loads(rev_p.read_text(encoding='utf-8'))
                            for ch in (rev_doc.get('input_archive') or {}).get('chunks', []):
                                if isinstance(ch, dict) and ch.get('path'):
                                    protected_of_paths.add(str((root / ch['path']).resolve()))
                        except Exception:
                            pass
        except Exception:
            pass

    if protected_of_paths:
        for of_dir_name in ('inputs', 'observations', 'reviews'):
            of_dir = root / 'outcome_feedback' / of_dir_name
            if of_dir.is_dir():
                try:
                    for item in os.scandir(of_dir):
                        resolved_item = str(Path(item.path).resolve())
                        if resolved_item in protected_of_paths:
                            continue
                        if now - item.stat().st_mtime > 172800:
                            try:
                                os.unlink(item.path)
                            except OSError:
                                pass
                except Exception:
                    pass

    # 4d. Automated cleanup of market catalog versions (retain latest 5)
    cat_versions = root / 'market_catalog' / 'versions'
    if cat_versions.is_dir():
        try:
            v_dirs = [d for d in cat_versions.iterdir() if d.is_dir()]
            if len(v_dirs) > 5:
                v_dirs.sort(key=lambda d: d.stat().st_mtime)
                for old_v in v_dirs[:-5]:
                    shutil.rmtree(old_v, ignore_errors=True)
        except Exception:
            pass

    # 4e. Automated cleanup of stake_api_archive older than 7 days (or when > 50,000 files).
    # Archives referenced by immutable decisions/bets are settlement and validation
    # evidence and are never deleted. The count cap removes the OLDEST unreferenced
    # files first (previously it removed arbitrary scandir-order files, incl. fresh ones).
    stake_archive = root / 'stake_api_archive'
    if stake_archive.is_dir():
        try:
            referenced = _referenced_stake_archives(root / 'engine.sqlite3')
            if referenced is not None:
                entries = []
                for item in os.scandir(stake_archive):
                    if item.is_file(follow_symlinks=False) and item.name.endswith('.json.gz'):
                        try:
                            entries.append((item.stat().st_mtime, item.name, item.path))
                        except OSError:
                            pass
                total = len(entries)
                entries.sort()
                for mtime, name, path in entries:
                    if name[:-len('.json.gz')] in referenced:
                        continue
                    if now - mtime > STAKE_ARCHIVE_MAX_AGE_SECONDS or total > STAKE_ARCHIVE_MAX_FILES:
                        try:
                            os.unlink(path)
                            total -= 1
                        except OSError:
                            pass
        except Exception:
            pass

    # 5. Automated cleanup of discard receipts older than 7 days
    for receipt_dir_name in ('release-staging-discard-receipts', 'workspace-input-discard-receipts'):
        rdir = root / receipt_dir_name
        if rdir.is_dir():
            for receipt in rdir.glob('*.json'):
                try:
                    if now - receipt.stat().st_mtime > 7 * 86400:
                        receipt.unlink(missing_ok=True)
                except Exception:
                    pass

    # 6. Automated database retention & passive WAL checkpointing across all SQLite databases
    db_path = root / 'engine.sqlite3'
    if db_path.is_file():
        try:
            with closing(sqlite3.connect(db_path, timeout=30.0)) as conn:
                conn.execute('DELETE FROM publications WHERE id NOT IN (SELECT id FROM publications ORDER BY id DESC LIMIT 150)')
                conn.execute('DELETE FROM outbox WHERE id NOT IN (SELECT id FROM outbox ORDER BY id DESC LIMIT 500)')
                conn.commit()
                try:
                    pages = conn.execute("PRAGMA page_count").fetchone()[0]
                    freelist = conn.execute("PRAGMA freelist_count").fetchone()[0]
                    if pages > 5000 and freelist / pages > 0.30:
                        conn.execute("VACUUM")
                except Exception:
                    pass
                conn.execute('PRAGMA wal_checkpoint(PASSIVE)')
        except Exception:
            pass

    for aux_db_name in ('shadow_incubator.sqlite3', 'shadow_evidence.sqlite3'):
        aux_db = root / aux_db_name
        if aux_db.is_file():
            try:
                with closing(sqlite3.connect(aux_db, timeout=15.0)) as aux_conn:
                    aux_conn.execute('PRAGMA busy_timeout = 15000')
                    aux_conn.execute('PRAGMA wal_checkpoint(PASSIVE)')
            except Exception:
                pass

    # 7. Automated log truncation (prevent runaway log files > 50MB)
    logs_dir = root / 'logs'
    if logs_dir.is_dir():
        for log_file in logs_dir.glob('*'):
            if log_file.is_file() and log_file.suffix in ('.log', '.jsonl'):
                try:
                    if log_file.stat().st_size > 50 * 1024 * 1024:
                        chunk = 10 * 1024 * 1024
                        with open(log_file, 'rb') as f:
                            f.seek(-chunk, os.SEEK_END)
                            tail_bytes = f.read()
                        with open(log_file, 'wb') as f:
                            f.write(tail_bytes)
                except Exception:
                    pass

    return {
        'raw_bytes': total,
        'quote_bytes': qtotal,
        'cache_files_removed': removed,
        'staging_dirs_removed': staging_removed,
        'workspaces_removed': workspaces_removed,
        'raw_history_max_bytes': 1024**3,
        'raw_history_retention_days': 7,
        'quote_max_bytes': 256 * 1024**2,
        'quote_retention_days': 30
    }

if __name__ == '__main__':
    res = maintain()
    print("Maintenance run complete:", res)
