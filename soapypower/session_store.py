"""Reversible session management and bounded, verified ZIP transport. No radio imports."""

from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import threading
import time
import uuid
import zipfile

from soapypower.filelock import replace
from soapypower.gui_service import atomic_json, file_lock, read_state

SESSION = re.compile(r'^(superscan|hopscan|fullrange|baseline|bladerf|suite|okt|expert)-[A-Za-z0-9_-]{1,112}$')
IDENT = re.compile(r'^[a-f0-9]{32}$')
MAX_UPLOAD = 16 * 1024**3
MAX_UNPACKED = 256 * 1024**3
MAX_FILES = 100000
RESERVE = 256 * 1024**2


def metadata(folder):
    raw = read_state(Path(folder) / 'session-info.json')
    return dict(
        label=str(raw.get('label', ''))[:160],
        notes=str(raw.get('notes', ''))[:8000],
        archived=raw.get('archived') is True,
    )


def safe_name(value):
    if not isinstance(value, str) or not SESSION.fullmatch(value):
        raise ValueError('Invalid session name')
    return value


def zip_path(value):
    if not isinstance(value, str):
        raise ValueError('Unsafe package member path')
    p = PurePosixPath(value)
    if (
        not value
        or '\\' in value
        or ':' in value
        or any(ord(c) < 32 for c in value)
        or p.is_absolute()
        or any(x in ('', '.', '..') for x in value.split('/'))
    ):
        raise ValueError('Unsafe package member path')
    return p


class Cancelled(Exception):
    pass


def tree_bytes(path):
    """Sum of regular file sizes below path, links not followed (best effort, for display only)."""
    total = 0
    for root, _, files in os.walk(path, followlinks=False):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass
    return total


AUDITED = ('delete', 'restore', 'purge', 'empty-trash', 'delete-package', 'delete-packages', 'sweep')
STALE_STAGING_SECONDS = 24 * 3600


class Store:
    def __init__(self, control):
        self.control = control
        self.root = control.sessions
        self.jobs = self.root / '.session-jobs'
        self.trash = self.root / '.session-trash'
        self.packages = self.root / '.session-packages'
        self.lock = threading.RLock()
        self.current = None
        self.closed = False
        self.cancel_event = threading.Event()

    def snapshot(self):
        with self.lock:
            out = []
            for path in sorted(self.jobs.glob('*/job.json'), key=lambda p: p.stat().st_mtime, reverse=True)[:30]:
                data = read_state(path)
                if data:
                    # A persisted running job without this process's worker cannot resume by itself.
                    if data.get('state') in ('running', 'queued') and data.get('id') != self.current:
                        data = dict(data, state='interrupted', error='Service restarted; retry the operation')
                    if (
                        data.get('action') == 'pack'
                        and data.get('state') == 'completed'
                        and IDENT.fullmatch(str(data.get('id')))
                    ):
                        data['package_available'] = (self.packages / (data['id'] + '.zip')).is_file()
                    out.append(data)
            trash = []
            for path in sorted(self.trash.glob('*/entry.json')):
                item = read_state(path)
                if item:
                    if (path.parent / 'session').is_dir():
                        trash.append(item)
            return dict(jobs=out, trash=trash)

    def active(self):
        with self.lock:
            return self.current is not None

    def guards(self, folder=None):
        """Used under runner/receiver leases so a scan cannot start while files move."""
        if self.control.busy():
            raise RuntimeError('Finish or cancel queued/running work before session maintenance')
        if folder:
            captures = read_state(folder / 'captures.json')
            if captures.get('status') in ('running', 'paused') and self.control.supervisor_alive(folder, captures):
                raise RuntimeError('Finish or abort this acquisition before session maintenance')
            if self.control.building(folder):
                raise RuntimeError('Wait for report publication before session maintenance')
            job = read_state(folder / 'job.json')
            if job.get('state') in ('running', 'queued', 'paused'):
                raise RuntimeError('Finish the workbench job before session maintenance')

    def leases(self):
        stack = ExitStack()
        try:
            stack.enter_context(file_lock(self.root / '.session-store.lock', blocking=False))
            if not self.control.queue_override:
                # busy() sees our own runner lease, so guards runs before taking these.
                stack.enter_context(file_lock(self.root / '.runner.lock', blocking=False))
                stack.enter_context(file_lock(self.root / '.receiver.lock', blocking=False))
            return stack
        except BlockingIOError as error:
            stack.close()
            raise RuntimeError('Runner, receiver or storage lease is busy; retry when idle') from error
        except BaseException:
            stack.close()
            raise

    def save(self, data):
        if set(data) - {'session', 'label', 'notes'}:
            raise ValueError('Unknown session metadata fields')
        folder = self.control.session(safe_name(data.get('session')))
        old = metadata(folder)
        for key, limit in [('label', 160), ('notes', 8000)]:
            if key in data:
                if not isinstance(data[key], str) or len(data[key]) > limit:
                    raise ValueError(f'{key} must be text of at most {limit} characters')
                old[key] = data[key]
        with self.lock:
            if self.current:
                raise RuntimeError('Wait for session maintenance to finish')
            with file_lock(self.root / '.session-store.lock', blocking=False):
                atomic_json(folder / 'session-info.json', old)
        self.control.snapshot_cache = (0, None)
        return dict(state='saved', session=folder.name, **old)

    def action(self, data):
        action = data.get('action')
        if action in ('empty-trash', 'delete-packages'):
            if set(data) != {'action'}:
                raise ValueError('Expected {} action only'.format(action))
            target = 'trash' if action == 'empty-trash' else 'packages'
            return self.start(
                action, target, lambda dest, update: self.execute(action, None, target, dest, update)
            )
        if action not in ('archive', 'unarchive', 'delete', 'restore', 'purge', 'delete-package', 'pack') or set(data) != {
            'action',
            'session',
        }:
            raise ValueError('Expected session and archive/unarchive/delete/restore/purge/delete-package/pack action, or empty-trash/delete-packages')
        if action in ('restore', 'purge', 'delete-package'):
            if not isinstance(data['session'], str) or not IDENT.fullmatch(data['session']):
                raise ValueError('Invalid trash entry' if action != 'delete-package' else 'Invalid package id')
            folder = None
        else:
            folder = self.control.session(safe_name(data['session']))
        return self.start(
            action, data['session'], lambda dest, update: self.execute(action, folder, data['session'], dest, update)
        )

    def start(self, action, name, worker, cleanup=None):
        with self.lock:
            if self.closed or self.current:
                raise RuntimeError('Session maintenance is already running')
            self.guards()
            self.sweep()
            ident = uuid.uuid4().hex
            dest = self.jobs / ident
            dest.mkdir(parents=True, mode=0o700)
            state = dict(id=ident, action=action, session=name, state='queued', created_unix=time.time())
            atomic_json(dest / 'job.json', state)
            self.current = ident
            self.cancel_event.clear()

            def update(**changes):
                with self.lock:
                    state.update(changes)
                    atomic_json(dest / 'job.json', state)

            def run():
                terminal = dict(state='interrupted', error='Maintenance worker interrupted')
                try:
                    update(state='running')
                    # Order: admission, store, runner, receiver. Never take Control.lock here.
                    with file_lock(self.root / '.gui-admission.lock'):
                        self.guards()
                        with self.leases():
                            result = worker(dest, update) or {}
                    terminal = dict(result, state='completed')
                except Cancelled:
                    terminal = dict(state='cancelled')
                except Exception as error:
                    terminal = dict(state='failed', error=str(error)[:1000])
                finally:
                    try:
                        if cleanup is not None:
                            cleanup()
                    except Exception as error:
                        terminal = dict(state='failed', error='Maintenance cleanup failed: ' + str(error)[:900])
                    finally:
                        # Publish the terminal state and release ownership as one
                        # transition. Snapshot readers and the next admission must
                        # not observe one without the other.
                        self.audit(action, name, terminal)
                        with self.lock:
                            try:
                                update(finished_unix=time.time(), **terminal)
                            finally:
                                if self.current == ident:
                                    self.current = None
                                self.control.snapshot_cache = (0, None)

            threading.Thread(target=run, name='session-' + ident, daemon=True).start()
            return dict(state='queued', maintenance_id=ident)

    def audit(self, action, name, outcome):
        """Append one JSON line per destructive maintenance operation (ids and counts only, never paths)."""
        if action not in AUDITED:
            return
        entry = dict(
            utc=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
            action=action,
            target=name,
            state=outcome.get('state'),
            error=outcome.get('error'),
        )
        for key in (
            'removed_trash_entries',
            'removed_sessions',
            'removed_package',
            'removed_packages',
            'freed_bytes',
            'restored_session',
        ):
            if key in outcome:
                entry[key] = outcome[key]
        try:
            fd = os.open(self.root / '.session-audit.jsonl', os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            with os.fdopen(fd, 'a', encoding='utf-8') as handle:
                handle.write(json.dumps({k: v for k, v in entry.items() if v is not None}, ensure_ascii=False) + '\n')
        except OSError:
            pass  # the audit trail must never turn a finished operation into a failure

    def sweep(self):
        """Free the space an interrupted operation left behind (caller holds self.lock; nothing is running).

        An upload/import staging copy can be 16 GiB and a pack leaves a .partial ZIP; after a crash nothing else
        would ever remove them. Job records stay so the history still shows what happened.
        """
        freed = 0
        try:
            lease = file_lock(self.root / '.session-store.lock', blocking=False)
            lease.__enter__()  # another service process may own a live operation: then leave everything alone
        except (BlockingIOError, OSError):
            return 0
        try:
            for job in self.jobs.iterdir():
                if job.is_symlink() or not job.is_dir():
                    continue
                state = read_state(job / 'job.json').get('state')
                if state in ('running', 'queued'):
                    stale = True  # persisted as live, but no worker owns it (start() holds the lock with current unset)
                elif state is None:
                    stale = time.time() - job.stat().st_mtime > STALE_STAGING_SECONDS  # upload staging without a record
                else:
                    stale = False
                if not stale:
                    continue
                for leftover in ('upload.zip', 'session'):
                    path = job / leftover
                    if path.is_symlink():
                        path.unlink()
                    elif path.is_dir():
                        freed += tree_bytes(path)
                        shutil.rmtree(path, ignore_errors=True)
                    elif path.is_file():
                        freed += path.stat().st_size
                        path.unlink()
                if state is None:
                    shutil.rmtree(job, ignore_errors=True)
            if self.packages.is_dir() and not self.packages.is_symlink():
                for partial in self.packages.glob('*.partial'):
                    if not partial.is_symlink() and partial.is_file():
                        freed += partial.stat().st_size
                        partial.unlink()
            if self.trash.is_dir() and not self.trash.is_symlink():
                for entry in self.trash.iterdir():  # an entry whose move never happened has no session to restore
                    if entry.is_dir() and not entry.is_symlink() and not (entry / 'session').exists():
                        shutil.rmtree(entry, ignore_errors=True)
        except OSError:
            return 0
        finally:
            lease.__exit__(None, None, None)
        if freed:
            self.audit('sweep', 'interrupted-operations', dict(state='completed', freed_bytes=freed))
        return freed

    def check_cancel(self):
        if self.cancel_event.is_set():
            raise Cancelled()

    def cancel(self, ident):
        if not isinstance(ident, str) or not IDENT.fullmatch(ident):
            raise ValueError('Invalid operation id')
        with self.lock:
            state = read_state(self.jobs / ident / 'job.json')
            if ident != self.current or state.get('action') not in ('pack', 'import'):
                raise RuntimeError('No cancellable package operation is running')
            self.cancel_event.set()
        return dict(state='cancel_requested', maintenance_id=ident)

    def execute(self, action, folder, name, dest, update):
        # Revalidate after admission; an earlier request may have moved this folder.
        if folder is not None:
            folder = self.control.session(name)
            captures = read_state(folder / 'captures.json')
            if (
                captures.get('status') in ('running', 'paused') and self.control.supervisor_alive(folder, captures)
            ) or self.control.building(folder):
                raise RuntimeError('Session acquisition or report is still active')
            job_state = (
                self.control.item(folder)['status']
                if folder.name.startswith('expert-')
                else read_state(folder / 'job.json').get('state')
            )
            if job_state in ('running', 'queued', 'paused'):
                raise RuntimeError('Workbench job is still active')
        if action in ('archive', 'unarchive'):
            info = metadata(folder)
            info['archived'] = action == 'archive'
            atomic_json(folder / 'session-info.json', info)
        elif action == 'delete':
            entry = self.trash / dest.name
            entry.mkdir(parents=True)
            atomic_json(
                entry / 'entry.json',
                dict(
                    id=dest.name,
                    session=name,
                    deleted_unix=time.time(),
                    label=metadata(folder)['label'],
                    bytes=tree_bytes(folder),
                ),
            )
            try:
                replace(folder, entry / 'session')
            except BaseException:
                shutil.rmtree(entry)
                raise
        elif action == 'restore':
            entry = self.trash / name
            if entry.is_symlink() or (entry / 'session').is_symlink():
                raise ValueError('Trash entries cannot be links')
            info = read_state(entry / 'entry.json')
            target = self.root / safe_name(info.get('session'))
            if target.exists():
                raise ValueError('A session with that name already exists; no files were overwritten')
            if not (entry / 'session').is_dir():
                raise ValueError('Trash entry not found')
            replace(entry / 'session', target)
            # the session is back; an entry without one is not listed and the startup sweep removes what is left
            shutil.rmtree(entry, ignore_errors=True)
            return dict(restored_session=target.name)
        elif action == 'pack':
            return self.pack(folder, dest, update)
        elif action == 'empty-trash':
            return self.empty_trash(update)
        elif action == 'purge':
            return self.empty_trash(update, name)
        elif action == 'delete-packages':
            return self.delete_packages()
        elif action == 'delete-package':
            path = self.package(name)
            size = path.stat().st_size
            path.unlink()
            return dict(removed_package=name, freed_bytes=size)
        return dict(session=name)

    def delete_packages(self):
        """Remove every packed ZIP (derived data: packing the sessions again recreates them)."""
        if self.packages.is_symlink():
            raise ValueError('Package directory cannot be a link')
        removed = freed = 0
        if self.packages.is_dir():
            for path in sorted(self.packages.glob('*.zip')):
                if path.is_symlink() or not path.is_file():
                    continue
                size = path.stat().st_size
                path.unlink()
                removed += 1
                freed += size
        return dict(removed_packages=removed, freed_bytes=freed)

    def empty_trash(self, update, only=None):
        """Permanently remove validated trash entries (one entry id, or all) once the caller holds maintenance leases."""
        if self.trash.is_symlink():
            raise ValueError('Trash directory cannot be a link')
        if not self.trash.exists():
            if only is not None:
                raise ValueError('Trash entry not found')
            return dict(removed_trash_entries=0, removed_sessions=0)
        if not self.trash.is_dir():
            raise ValueError('Trash path is not a directory')
        base = self.trash.resolve()
        entries = sorted(self.trash.iterdir())
        if only is not None:
            entries = [entry for entry in entries if entry.name == only]
            if not entries:
                raise ValueError('Trash entry not found')
        for entry in entries:
            if entry.is_symlink():
                raise ValueError('Trash entries cannot be links')
            resolved = entry.resolve()
            if resolved.parent != base or not resolved.is_relative_to(base):
                raise ValueError('Trash entry escapes storage')
            if not entry.is_dir():
                raise ValueError('Unexpected non-directory trash entry')
            for root, directories, files in os.walk(entry, followlinks=False):
                folder = Path(root)
                for child in list(directories) + list(files):
                    path = folder / child
                    if path.is_symlink():
                        # Sessions keep relative generation pointers (analysis -> .analysis-generations/...). They are
                        # removed as links, never followed; only a link that leaves the entry is refused.
                        if not Path(os.path.realpath(path)).is_relative_to(resolved):
                            raise ValueError('Trash entries cannot contain links that leave the entry')
                        continue
                    if not path.resolve().is_relative_to(resolved):
                        raise ValueError('Trash entry escapes storage')
        sessions = sum(1 for entry in entries if (entry / 'session').is_dir())
        for index, entry in enumerate(entries):
            shutil.rmtree(entry)
            update(trash_entries_removed=index + 1, trash_entries_total=len(entries))
        return dict(removed_trash_entries=len(entries), removed_sessions=sessions)

    def pack(self, folder, dest, update):
        self.packages.mkdir(exist_ok=True, mode=0o700)
        partial = self.packages / (dest.name + '.partial')
        final = self.packages / (dest.name + '.zip')
        files = []
        directories = {}
        portable_names = set()

        def walk(directory, relative, ancestors):
            real = directory.resolve()
            directories[directory] = (real, directory.stat().st_mtime_ns)
            if real in ancestors:
                raise ValueError('Cyclic directory link in session')
            for path in sorted(directory.iterdir()):
                rel = relative / path.name
                if path.name.endswith('.lock') or path.name in ('control-request.json', 'stop-request.json'):
                    continue
                target = path.resolve()
                if not target.is_relative_to(folder.resolve()):
                    raise ValueError('Package contains an external link: ' + str(rel))
                if path.is_dir():
                    walk(path, rel, ancestors | {real})
                elif path.is_file():
                    relative_name = rel.as_posix()
                    zip_path(relative_name)
                    if relative_name.casefold() in portable_names:
                        raise ValueError('Case-colliding file names cannot be packaged portably')
                    portable_names.add(relative_name.casefold())
                    files.append((path, relative_name, path.stat()))
                    if len(files) > MAX_FILES:
                        raise ValueError('Too many files to package')
                else:
                    raise ValueError('Unsupported session entry: ' + str(rel))

        walk(folder, Path(), set())
        if not files:
            raise ValueError('Session contains no files to package')
        total = sum(st.st_size for _, _, st in files)
        if total > MAX_UNPACKED or shutil.disk_usage(self.root).free < total + RESERVE:
            raise ValueError('Not enough free space for a complete session package')
        manifest = dict(format='soapy-session', version=1, session=folder.name, files=[])
        try:
            with zipfile.ZipFile(partial, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=3, allowZip64=True) as z:
                os.chmod(partial, 0o600)
                for index, (path, relative, before) in enumerate(files):
                    digest = hashlib.sha256()
                    count = 0
                    with path.open('rb') as src, z.open('session/' + relative, 'w', force_zip64=True) as out:
                        while True:
                            self.check_cancel()
                            chunk = src.read(1024 * 1024)
                            if not chunk:
                                break
                            digest.update(chunk)
                            out.write(chunk)
                            count += len(chunk)
                    after = path.stat()
                    if (before.st_size, before.st_mtime_ns) != (
                        after.st_size,
                        after.st_mtime_ns,
                    ) or count != before.st_size:
                        raise RuntimeError('Session changed while packaging; retry when idle')
                    manifest['files'].append(dict(path=relative, size=count, sha256=digest.hexdigest()))
                    if index % 25 == 0:
                        update(files_done=index + 1, files_total=len(files))
                z.writestr('session-package.json', json.dumps(manifest, ensure_ascii=False))
            for path, _, before in files:
                after = path.stat()
                if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                    raise RuntimeError('Session changed before packaging finished; retry when idle')
            for directory, before in directories.items():
                if (directory.resolve(), directory.stat().st_mtime_ns) != before:
                    raise RuntimeError('Session directory changed during packaging; retry when idle')
            if partial.stat().st_size > MAX_UPLOAD:
                raise ValueError('Compressed session exceeds the 16 GiB transport limit')
            self.check_cancel()
            replace(partial, final)
        finally:
            partial.unlink(missing_ok=True)
        return dict(
            download_url='/api/sessions/package?id=' + dest.name,
            bytes=final.stat().st_size,
            files_done=len(files),
            files_total=len(files),
        )

    def package(self, ident):
        if not isinstance(ident, str) or not IDENT.fullmatch(ident):
            raise ValueError('Invalid package id')
        path = self.packages / (ident + '.zip')
        if path.is_symlink() or not path.is_file():
            raise ValueError('Package is not ready')
        return path

    def upload(self, stream, size):
        self.guards()
        if type(size) is not int or not 0 < size <= MAX_UPLOAD:
            raise ValueError('Package upload must be 1 byte–16 GiB')
        if shutil.disk_usage(self.root).free < size + RESERVE:
            raise ValueError('Not enough free space to upload')
        # Reserve admission before reading so concurrent uploads cannot exhaust disk.
        with self.lock:
            if self.current:
                raise RuntimeError('Session maintenance is already running')
            ident = uuid.uuid4().hex
            self.current = ident
        staging = self.jobs / ident
        staging.mkdir(parents=True, mode=0o700)
        source = staging / 'upload.zip'
        try:
            with source.open('xb') as out:
                left = size
                while left:
                    chunk = stream.read(min(left, 1024 * 1024))
                    if not chunk:
                        raise ValueError('Incomplete package upload')
                    out.write(chunk)
                    left -= len(chunk)
            with self.lock:
                self.current = None
            return self.start(
                'import',
                'package',
                lambda dest, update: self.unpack(source, staging, update),
                cleanup=lambda: shutil.rmtree(staging, ignore_errors=True),
            )
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        finally:
            with self.lock:
                if self.current == ident:
                    self.current = None

    def unpack(self, source, staging, update):
        output = staging / 'session'
        try:
            with zipfile.ZipFile(source) as z:
                entries = z.infolist()
                if len(entries) > MAX_FILES + 1:
                    raise ValueError('Too many package members')
                seen = set()
                for item in entries:
                    zip_path(item.filename)
                    key = item.filename.casefold()
                    if key in seen:
                        raise ValueError('Duplicate package member')
                    seen.add(key)
                    mode = item.external_attr >> 16
                    if stat.S_ISLNK(mode) or (stat.S_IFMT(mode) not in (0, stat.S_IFREG)) or item.flag_bits & 1:
                        raise ValueError('Only regular unencrypted files are allowed')
                raw = z.getinfo('session-package.json')
                if raw.file_size > 32 * 1024**2:
                    raise ValueError('Package manifest too large')
                manifest = json.loads(z.read(raw))
                if (
                    not isinstance(manifest, dict)
                    or manifest.get('format') != 'soapy-session'
                    or manifest.get('version') != 1
                ):
                    raise ValueError('Not a soapy_power session package')
                name = safe_name(manifest.get('session'))
                target = self.root / name
                if target.exists():
                    raise ValueError('Session name already exists; no files were overwritten')
                files = manifest.get('files')
                if not isinstance(files, list) or not files:
                    raise ValueError('Package has no file inventory')
                expected = {'session-package.json'}
                total = 0
                for row in files:
                    if not isinstance(row, dict):
                        raise ValueError('Invalid package inventory')
                    rel = zip_path(row.get('path', ''))
                    key = 'session/' + rel.as_posix()
                    size = row.get('size')
                    sha = row.get('sha256')
                    if (
                        type(size) is not int
                        or size < 0
                        or not isinstance(sha, str)
                        or not re.fullmatch('[a-f0-9]{64}', sha)
                    ):
                        raise ValueError('Invalid package checksum or size')
                    if key in expected:
                        raise ValueError('Duplicate inventory member')
                    expected.add(key)
                    info = z.getinfo(key)
                    if info.file_size != size:
                        raise ValueError('Package size mismatch')
                    total += size
                if expected != {x.filename for x in entries}:
                    raise ValueError('Package inventory does not match contents')
                if total > MAX_UNPACKED or shutil.disk_usage(self.root).free < total + RESERVE:
                    raise ValueError('Not enough space to unpack session')
                output.mkdir()
                for index, row in enumerate(files):
                    rel = zip_path(row['path'])
                    dest = output / str(rel)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    digest = hashlib.sha256()
                    count = 0
                    with z.open('session/' + str(rel)) as src, dest.open('xb') as out:
                        while True:
                            self.check_cancel()
                            chunk = src.read(min(1024 * 1024, row['size'] - count + 1))
                            if not chunk:
                                break
                            count += len(chunk)
                            if count > row['size']:
                                raise ValueError('Unpacked file exceeds declared size')
                            digest.update(chunk)
                            out.write(chunk)
                    if count != row['size'] or digest.hexdigest() != row['sha256']:
                        raise ValueError('Package checksum mismatch')
                    if index % 25 == 0:
                        update(files_done=index + 1, files_total=len(files))
                # Imported data is offline. Never reapply a saved live control/stop request.
                for pending in ('control-request.json', 'stop-request.json'):
                    (output / pending).unlink(missing_ok=True)
                if target.exists():
                    raise ValueError('Session name appeared during import; no overwrite')
                self.check_cancel()
                replace(output, target)
                return dict(restored_session=name, files_done=len(files), files_total=len(files))
        finally:
            shutil.rmtree(staging, ignore_errors=True)
