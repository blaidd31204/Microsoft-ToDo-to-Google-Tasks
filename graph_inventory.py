"""Microsoft-only read-only inventory using a temporary Graph Explorer token.
Place beside the matching inventory.py. No third-party packages required.
"""
import datetime as dt
import getpass
import hashlib
from pathlib import Path
import re
import sys
import uuid
import warnings

ORIGINAL_SHA256 = 'dbc868167956f341a3720811691a2ba68ba2617c0d4c6505a43d59161e640dae'


def normalize_token(value):
    value = value.strip()
    if value[:7].lower() == 'bearer ':
        value = value[7:].strip()
    # Treat the Microsoft token as opaque; reject whitespace/control characters.
    if not re.fullmatch(r'[A-Za-z0-9._~+/=-]{20,32768}', value):
        raise ValueError('Invalid token format; no token was saved.')
    return value


def read_token():
    if not sys.stdin.isatty():
        raise ValueError('Use an interactive Windows console, not redirected input.')
    with warnings.catch_warnings():
        # Never fall back to visible input if hidden input is unavailable.
        warnings.simplefilter('error', getpass.GetPassWarning)
        return normalize_token(getpass.getpass('Paste Graph Explorer access token (hidden), then Enter: '))


def main():
    source = Path(__file__).resolve().with_name('inventory.py')
    if not source.is_file() or hashlib.sha256(source.read_bytes()).hexdigest() != ORIGINAL_SHA256:
        print('Stopped: matching inventory.py is missing or does not match the expected version.')
        return 1
    import inventory as inv
    root = inv.checked_root()
    print('Microsoft-only, GET-only task inventory. Output:', root)
    print('Check Graph Explorer consent: Tasks.Read, basic sign-in/profile only.')
    print('Do not continue if Files, Mail, Calendar, Tasks.ReadWrite or other unrelated permissions are granted.')
    print('Confirm the account, HTTP 200 result and that clipboard sync is not exposing the token.')
    if input('Have you checked these items and approved the local archive? [y/N]: ').strip().lower() != 'y':
        return 0
    token = read_token()
    run = root / ('inventory_' + dt.datetime.now().strftime('%Y%m%d_%H%M%S') + '_' + uuid.uuid4().hex[:8])
    run.mkdir(exist_ok=False)
    archive = inv.Archive(run)
    status = 'complete (API-visible data only)'
    try:
        archive.microsoft(inv.Reader(inv.MS_HOST, lambda: token, archive.audit))
    except KeyboardInterrupt:
        status = 'interrupted; partial archive'
    except Exception as exc:
        archive.error('Microsoft', 'service inventory', exc)
    finally:
        token = ''  # Drop our reference; Python cannot guarantee secure memory erasure.
        if archive.errors and status.startswith('complete'):
            status = 'incomplete; inspect errors'
        archive.finish(status)
        print('Result:', status, '\nReport:', run / 'inventory.html')
    return 0 if status.startswith('complete') else 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print('Cancelled.')
        sys.exit(1)
    except Exception as exc:
        # Do not display arbitrary exception contents that might contain a secret.
        print('Stopped:', type(exc).__name__)
        sys.exit(1)
