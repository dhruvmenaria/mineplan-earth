"""Read a DXF with ezdxf so that a cancel request is noticed while the file is being read, not only after it.

ezdxf reads a drawing in two stages of about equal length: it reads the text into tags, then builds an entity from
each tag group. Both stages ran without any check, so a cancel waited for the whole read (5 s for a 28 MB drawing,
about 30 s for a 150 MB one, several seconds per 16 MB tile of a large drawing). Here:

* the file is read through a stream that calls ``cancel()`` before each 1 MiB chunk (stage 1);
* entity building calls ``cancel()`` every 2,000 entities (stage 2), through a hook on ezdxf's loader that is
  active only in the thread that is reading with a cancel callable; other reads are unchanged.

This shortens the wait; it is not a time limit. The time between two checks depends on the drawing:

* one entity is always built whole, so a very large one (a polyline, mesh or hatch with millions of vertices, a
  huge MTEXT) delays the next check by as long as it takes to build, and so can EVERY entities in a row;
* ezdxf's final set-up after the entities are built (linking, layouts; about 8 % of the reads measured) has no
  check: a cancel requested there is raised by the check after it, before the drawing is returned;
* the per-entity checks rely on ezdxf internals (``loader.load_dxf_entities``, looked up by name in
  ``load_and_bind_dxf_content``). ``ENTITY_CHECKS`` says whether the installed ezdxf has them; without them only the
  chunk checks of stage 1 and the checks before and after the read remain, and a warning is given at import.

The delays measured on 3 December 2026 (docs/INTEGRATION_STATUS.md) hold for those drawings only.

``cancel`` is a callable that raises to
stop (``token.check`` or the engine's cancel callback); its exception is re-raised unchanged and marked, so that a
caller's "the file could not be read, try recovery" handler can tell a cancel from a damaged file (``is_cancel``).
``progress(text)``, if given, is called at most every ``PROGRESS_S`` seconds with how far the read has got.
"""
from __future__ import annotations

import inspect
import io
import os
import threading
import time
import warnings

import ezdxf
import ezdxf.filemanagement
from ezdxf.lldxf import loader as _loader

CHUNK = 1 << 20            # bytes read between cancel checks
EVERY = 2000               # entities built between cancel checks
PROGRESS_S = 5.0           # seconds between progress messages (none for a read shorter than this)

_local = threading.local()


def _entity_hook_supported(loader):
    """True if `loader` (ezdxf.lldxf.loader) can take the per-entity hook: load_dxf_entities(entities, doc) exists
    and load_and_bind_dxf_content looks it up by name when called (ezdxf 1.4)."""
    try:
        params = list(inspect.signature(loader.load_dxf_entities).parameters)[:2]
        bind = loader.load_and_bind_dxf_content
        return params == ["entities", "doc"] and "load_dxf_entities" in bind.__code__.co_names
    except (AttributeError, TypeError, ValueError):
        return False


ENTITY_CHECKS = _entity_hook_supported(_loader)
_ezdxf_load_entities = getattr(_loader, "load_dxf_entities", None)
_ezdxf_load_entities = getattr(_ezdxf_load_entities, "__wrapped__", _ezdxf_load_entities)    # a reloaded module


def _load_dxf_entities(entities, doc=None):
    """ezdxf's entity loader, with this thread's read hook (if any) called every EVERY entities."""
    hook = getattr(_local, "hook", None)
    if hook is None:
        yield from _ezdxf_load_entities(entities, doc)
        return
    for n, entity in enumerate(_ezdxf_load_entities(entities, doc)):
        if n % EVERY == 0:
            hook.entities(n)
        yield entity


_load_dxf_entities.__wrapped__ = _ezdxf_load_entities

if ENTITY_CHECKS:
    # Installed once: load_and_bind_dxf_content looks the function up in the loader module at call time.
    _loader.load_dxf_entities = _load_dxf_entities
else:
    warnings.warn("dxf_read: this ezdxf version has no compatible entity loader; a cancel is noticed only between "
                  "1 MiB chunks of the file and after the read, not while entities are built", RuntimeWarning,
                  stacklevel=2)


def is_cancel(exc):
    """True if `exc` is a cancel raised by the cancel callable during a read through this module."""
    return bool(getattr(exc, "dxf_read_cancel", False))


class _Hook:
    def __init__(self, path, cancel, progress):
        self.cancel, self.progress = cancel, progress
        self.size = max(os.path.getsize(path), 1)
        self.name = os.path.basename(str(path))
        self.read_bytes = 0
        self.built = 0
        self.t0 = self.last = time.monotonic()

    def check(self):
        if self.cancel is None:
            return
        try:
            self.cancel()
        except BaseException as exc:
            try:
                exc.dxf_read_cancel = True
            except Exception:                    # an exception type without a __dict__: still re-raised as is
                pass
            raise

    def chunk(self):
        """Before each chunk of the file is read."""
        self.check()
        self._say(lambda: f"reading {self.name}: {self.read_bytes / 2 ** 20:.0f} of {self.size / 2 ** 20:.0f} MB "
                          f"({100 * self.read_bytes / self.size:.0f} %)")

    def entities(self, n):
        self.check()
        self.built += EVERY if n else 0
        self._say(lambda: f"reading {self.name}: building entities ({self.built:,} so far)")

    def _say(self, text):
        if self.progress is None:
            return
        now = time.monotonic()
        if now - self.last >= PROGRESS_S:
            self.last = now
            self.progress(text())


class _CheckedRaw(io.RawIOBase):
    """A file read in chunks, with the hook told before each chunk (it may raise to stop the read)."""

    def __init__(self, path, hook):
        self._fh = open(path, "rb", buffering=0)
        self._hook = hook

    def readable(self):
        return True

    def readinto(self, buffer):
        self._hook.chunk()
        n = self._fh.readinto(buffer)
        self._hook.read_bytes += n or 0
        return n

    def close(self):
        try:
            self._fh.close()
        finally:
            super().close()


def _binary(path, hook):
    return io.BufferedReader(_CheckedRaw(path, hook), buffer_size=CHUNK)


class _Active:
    """This thread's hook for the duration of one read (nested reads keep the outer one's hook afterwards)."""

    def __init__(self, hook):
        self.hook = hook

    def __enter__(self):
        self.saved = getattr(_local, "hook", None)
        _local.hook = self.hook
        return self.hook

    def __exit__(self, *exc):
        _local.hook = self.saved
        return False


def readfile(path, cancel=None, progress=None, errors="surrogateescape"):
    """As ezdxf.readfile(path), with cancel checks and progress during the read."""
    from ezdxf.document import Drawing
    from ezdxf.lldxf.tagger import binary_tags_loader
    from ezdxf.lldxf.validator import is_binary_dxf_file, is_dxf_file

    path = str(path)
    hook = _Hook(path, cancel, progress)
    with _Active(hook):
        hook.check()
        if is_binary_dxf_file(path):
            with _binary(path, hook) as fp:
                data = fp.read()
            doc = Drawing.load(binary_tags_loader(data, errors=errors))
        else:
            if not is_dxf_file(path):
                raise IOError(f"File '{path}' is not a DXF file.")
            info = ezdxf.filemanagement.dxf_file_info(path)
            with io.TextIOWrapper(_binary(path, hook), encoding=info.encoding, errors=errors) as fp:
                fp._CHUNK_SIZE = CHUNK           # decode in chunks of CHUNK too (default 8 KiB: one check per 8 KiB)
                doc = ezdxf.read(fp)
        hook.check()
    doc.filename = path
    return doc


def recover_readfile(path, cancel=None, progress=None, errors="surrogateescape"):
    """As ezdxf.recover.readfile(path) -> (doc, auditor), with cancel checks and progress during the read."""
    from ezdxf import recover

    path = str(path)
    hook = _Hook(path, cancel, progress)
    with _Active(hook):
        hook.check()
        with _binary(path, hook) as fp:
            doc, auditor = recover.read(fp, errors=errors)
        hook.check()
    doc.filename = path
    return doc, auditor
