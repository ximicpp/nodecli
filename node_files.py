"""Atomic, verified file publication on local filesystems and OpenSSH SFTP."""

from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import posixpath
import stat
import uuid
from job_runtime import open_shared_read, replace_atomic


class LocalFiles:
    @staticmethod
    def open(path, mode):
        return open_shared_read(path) if mode == 'rb' else open(path, mode)
    stat = staticmethod(os.stat)
    lstat = staticmethod(os.lstat)
    remove = staticmethod(os.unlink)
    chmod = staticmethod(os.chmod)

    def temporary(self, destination):
        path = Path(destination)
        # Keep staging paths short even when the final filename is long.
        return str(path.with_name('.execution-' + uuid.uuid4().hex + '.tmp'))

    def publish(self, temporary, destination, overwrite):
        if overwrite:
            replace_atomic(temporary, destination)
        elif os.name == 'nt':
            # Windows rename atomically refuses an existing destination.
            os.rename(temporary, destination)
        else:
            os.link(temporary, destination)
            os.unlink(temporary)

    def preserve_metadata(self, temporary, destination, previous):
        if os.name == 'nt' and previous is not None:
            import win32security
            descriptor = win32security.GetFileSecurity(destination,win32security.DACL_SECURITY_INFORMATION)
            control, _ = descriptor.GetSecurityDescriptorControl()
            protection = win32security.PROTECTED_DACL_SECURITY_INFORMATION if control & 0x1000 else win32security.UNPROTECTED_DACL_SECURITY_INFORMATION
            win32security.SetFileSecurity(temporary,win32security.DACL_SECURITY_INFORMATION | protection,descriptor)


class SFTPFiles:
    def __init__(self, sftp, windows=False, atomic_overwrite=True):
        self.sftp = sftp
        self.windows = windows
        self.atomic_overwrite = atomic_overwrite

    def _path(self, path):
        # Win32-OpenSSH represents drive-qualified paths as /C:/...
        return '/' + path.replace('\\', '/') if self.windows else path

    def open(self, path, mode):
        return self.sftp.open(self._path(path), 'wx' if mode == 'xb' else mode)

    def stat(self, path): return self.sftp.stat(self._path(path))
    def lstat(self, path): return self.sftp.lstat(self._path(path))
    def remove(self, path): return self.sftp.remove(self._path(path))
    def chmod(self, path, mode): return self.sftp.chmod(self._path(path), mode)
    def mkdir(self, path, mode): return self.sftp.mkdir(self._path(path), mode=mode)

    def temporary(self, destination):
        normalized = destination.replace('\\', '/') if self.windows else destination
        parent = posixpath.dirname(normalized)
        # Keep staging paths short even when the final filename is long.
        return posixpath.join(parent, '.execution-' + uuid.uuid4().hex + '.tmp')

    def publish(self, temporary, destination, overwrite):
        if overwrite:
            if not self.atomic_overwrite:
                raise OSError('Atomic overwrites require Win32-OpenSSH 8.6 or newer')
            # Never emulate unsupported atomic replace by deleting the old file.
            self.sftp.posix_rename(self._path(temporary), self._path(destination))
        else:
            self.sftp.rename(self._path(temporary), self._path(destination))


def optional_stat(files, path):
    try:
        return files.lstat(path)
    except OSError as exc:
        if exc.errno == 2:
            return None
        raise


def file_digest(files, path):
    digest, count = hashlib.sha256(), 0
    with files.open(path, 'rb') as incoming:
        while True:
            chunk = incoming.read(65536)
            if not chunk:
                break
            count += len(chunk)
            digest.update(chunk)
    return count, digest.hexdigest()


def atomic_write(files, destination, chunks, overwrite=False, expected_sha256=None, *, mode=None):
    """Stage in the destination directory, read back, then publish atomically."""
    previous = optional_stat(files, destination)
    if previous is not None:
        if not overwrite:
            raise FileExistsError(destination)
        if not stat.S_ISREG(previous.st_mode) or getattr(previous, 'st_file_attributes', 0) & 0x400:
            raise ValueError('Destination must be a regular file, not a symlink/reparse point')
    temporary = files.temporary(destination)
    digest, count = hashlib.sha256(), 0
    try:
        with files.open(temporary, 'xb') as output:
            if mode is None:
                mode = stat.S_IMODE(previous.st_mode) if previous else 0o600
            files.chmod(temporary, mode)
            for chunk in chunks:
                output.write(chunk)
                count += len(chunk)
                digest.update(chunk)
        expected = digest.hexdigest()
        if expected_sha256 is not None and expected != expected_sha256.lower():
            raise ValueError('Source SHA256 does not match expected_sha256; destination preserved')
        actual_count, actual_hash = file_digest(files, temporary)
        if actual_count != count or actual_hash != expected:
            raise IOError('Destination staging verification failed; original destination preserved')
        if hasattr(files,'preserve_metadata'): files.preserve_metadata(temporary,destination,previous)
        files.publish(temporary, destination, overwrite)
        return {'bytes_written': count, 'sha256': expected, 'verified': True, 'atomic': True}
    finally:
        try:
            files.remove(temporary)
        except OSError as exc:
            if exc.errno != 2:
                raise
