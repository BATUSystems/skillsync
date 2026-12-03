"""English text of an `OSError`, independent of the language of the operating system.

`strerror` comes from the system (on a Polish Windows it is Polish), so no JSON field and no HTTP answer may carry it. `describe` gives
`NAME: Description` from `errno.errorcode` and the table below; `own_error` marks an exception whose message the code wrote itself.
Standard library only, Python 3.8 syntax, no import of the package: `prototype_server.py` loads this module with `importlib` and must also
run as a copy without it.
"""
import errno
import socket
import urllib.error

try:
    import ssl
except ImportError:   # a Python built without OpenSSL
    ssl = None

GENERIC = 'operating system error'

# The descriptions are those of Linux. One entry serves the POSIX name and its Winsock twin (`WSAE*`, see `error_name`).
DESCRIPTIONS = {
    'EPERM': 'Operation not permitted',
    'ENOENT': 'No such file or directory',
    'ESRCH': 'No such process',
    'EINTR': 'Interrupted system call',
    'EIO': 'Input/output error',
    'ENXIO': 'No such device or address',
    'E2BIG': 'Argument list too long',
    'ENOEXEC': 'Exec format error',
    'EBADF': 'Bad file descriptor',
    'ECHILD': 'No child processes',
    'EAGAIN': 'Resource temporarily unavailable',
    'EWOULDBLOCK': 'Resource temporarily unavailable',
    'ENOMEM': 'Cannot allocate memory',
    'EACCES': 'Permission denied',
    'EFAULT': 'Bad address',
    'EBUSY': 'Device or resource busy',
    'EEXIST': 'File exists',
    'EXDEV': 'Invalid cross-device link',
    'ENODEV': 'No such device',
    'ENOTDIR': 'Not a directory',
    'EISDIR': 'Is a directory',
    'EINVAL': 'Invalid argument',
    'ENFILE': 'Too many open files in system',
    'EMFILE': 'Too many open files',
    'ENOTTY': 'Inappropriate ioctl for device',
    'ETXTBSY': 'Text file busy',
    'EFBIG': 'File too large',
    'ENOSPC': 'No space left on device',
    'ESPIPE': 'Illegal seek',
    'EROFS': 'Read-only file system',
    'EMLINK': 'Too many links',
    'EPIPE': 'Broken pipe',
    'EDEADLK': 'Resource deadlock avoided',
    'EDEADLOCK': 'Resource deadlock avoided',
    'ENAMETOOLONG': 'File name too long',
    'ENOLCK': 'No locks available',
    'ENOSYS': 'Function not implemented',
    'ENOTEMPTY': 'Directory not empty',
    'ELOOP': 'Too many levels of symbolic links',
    'ENOTSUP': 'Operation not supported',
    'EOPNOTSUPP': 'Operation not supported',
    'EDQUOT': 'Disk quota exceeded',
    'ESTALE': 'Stale file handle',
    'ENOTSOCK': 'Socket operation on non-socket',
    'EDESTADDRREQ': 'Destination address required',
    'EMSGSIZE': 'Message too long',
    'EPROTOTYPE': 'Protocol wrong type for socket',
    'ENOPROTOOPT': 'Protocol not available',
    'EPROTONOSUPPORT': 'Protocol not supported',
    'ESOCKTNOSUPPORT': 'Socket type not supported',
    'EPFNOSUPPORT': 'Protocol family not supported',
    'EAFNOSUPPORT': 'Address family not supported by protocol',
    'EADDRINUSE': 'Address already in use',
    'EADDRNOTAVAIL': 'Cannot assign requested address',
    'ENETDOWN': 'Network is down',
    'ENETUNREACH': 'Network is unreachable',
    'ENETRESET': 'Network dropped connection on reset',
    'ECONNABORTED': 'Software caused connection abort',
    'ECONNRESET': 'Connection reset by peer',
    'ENOBUFS': 'No buffer space available',
    'EISCONN': 'Transport endpoint is already connected',
    'ENOTCONN': 'Transport endpoint is not connected',
    'ESHUTDOWN': 'Cannot send after transport endpoint shutdown',
    'ETIMEDOUT': 'Connection timed out',
    'ECONNREFUSED': 'Connection refused',
    'EHOSTDOWN': 'Host is down',
    'EHOSTUNREACH': 'No route to host',
    'EALREADY': 'Operation already in progress',
    'EINPROGRESS': 'Operation now in progress',
}


class OwnMessage(object):
    """Marker of an `OSError` whose message the code wrote itself: `describe` leaves it as it is."""


_OWN_CLASSES = {}


def own_error(number, message, filename=None):
    """An `OSError` with our own message, of the class `OSError(number, ...)` would have (`PermissionError` stays one)."""
    base = type(OSError(number, message))
    kind = _OWN_CLASSES.get(base)
    if kind is None:
        kind = _OWN_CLASSES[base] = type(base.__name__, (OwnMessage, base), {})
    return kind(number, message) if filename is None else kind(number, message, filename)


def error_name(number):
    """The `E*` name of an error number, also for a Winsock number (`WSAEADDRINUSE` -> `EADDRINUSE`); None when the number is unknown."""
    name = errno.errorcode.get(number)
    if name and name.startswith('WSAE') and (name[3:] in DESCRIPTIONS or hasattr(errno, name[3:])):
        return name[3:]
    return name


def describe(error, paths=False):
    """Text of an exception for a report. `paths=False` stands where `error.strerror` stood (no path); `paths=True` where `str(error)`
    stood. Not an `OSError`, `errno` None, a TLS error and a marked own message pass as they are."""
    if isinstance(error, urllib.error.URLError) and not isinstance(error, urllib.error.HTTPError) and isinstance(error.reason, BaseException):
        return '<urlopen error %s>' % describe(error.reason, paths)
    if not isinstance(error, OSError):
        return str(error)
    if isinstance(error, OwnMessage):
        if not paths and error.strerror:
            return str(error.strerror)   # our message alone, as `.strerror` gave it: no `[Errno N]`, no path
        return str(error)
    if ssl is not None and isinstance(error, ssl.SSLError):
        return str(error)
    if isinstance(error, (socket.gaierror, socket.herror)):
        return 'name resolution failed (code %s)' % (error.errno if error.errno is not None else (error.args or ('unknown',))[0])
    number = error.errno
    if number is None:
        return str(error)
    name = error_name(number)
    text = '%s: %s' % (name, DESCRIPTIONS.get(name, GENERIC)) if name else 'errno %s: %s' % (number, GENERIC)
    winerror = getattr(error, 'winerror', None)
    if winerror is not None and winerror != number:
        text += ' (WinError %s)' % winerror
    if paths and error.filename is not None:
        text += ': %r' % (error.filename,)
        if error.filename2 is not None:
            text += ' -> %r' % (error.filename2,)
    return text
