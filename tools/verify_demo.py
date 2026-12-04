"""Quick, read-only check against the running local defense app."""
import argparse
import asyncio
import base64
import json
from contextlib import closing
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from time import perf_counter

ROLES = ('admin', 'instructor', 'student')
ACCESS_FILE = Path(__file__).resolve().parents[1] / 'test-results' / 'DEFENSE_ACCESS_RU.md'


class VerificationError(Exception):
    pass


def read_accounts(path):
    accounts = {}
    for line in path.read_text(encoding='utf-8-sig').splitlines():
        if not line.strip().startswith('|'):
            continue
        fields = [field.strip().strip('`') for field in line.strip().strip('|').split('|')]
        if len(fields) == 3 and fields[0].lower() in ROLES and all(fields[1:]):
            role = fields[0].lower()
            if role in accounts:
                raise VerificationError(f'The local access file lists {role.title()} more than once.')
            accounts[role] = {'email': fields[1], 'password': fields[2]}
    if set(accounts) != set(ROLES):
        raise VerificationError('The local access file must contain one login for each of Admin, Instructor and Student.')
    return accounts


def require(condition, message):
    if not condition:
        raise VerificationError(message)


async def verify(port, accounts):
    deadline = perf_counter() + 2

    async def request(label, path, *, payload=None, token=None):
        def fetch():
            headers = {'Authorization': 'Bearer ' + token} if token else {}
            method, body = 'GET', None
            if payload is not None:
                method, body = 'POST', json.dumps(payload).encode()
                headers['Content-Type'] = 'application/json'
            with closing(HTTPConnection('127.0.0.1', port, timeout=max(.001, deadline-perf_counter()))) as client:
                client.request(method, path, body, headers)
                response = client.getresponse()
                require(response.status == 200, f'{label} returned HTTP {response.status}.')
                return response.read()
        return await asyncio.to_thread(fetch)

    async def login(role):
        result = await request(f'{role.title()} login', '/api/v1/auth/login', payload=accounts[role])
        token = json.loads(result)['access_token']
        # Read the role in the local server's response. Protected API calls validate the token on the server.
        claims_text = token.split('.')[1]
        claims = json.loads(base64.urlsafe_b64decode(claims_text + '=' * (-len(claims_text) % 4)))
        require(claims['role'] == role, f'{role.title()} credentials belong to a different role.')
        return token, claims['sub']

    home = await request('Local homepage', '/')
    require(b'University Timetable' in home, f'Port {port} is serving a different application.')
    admin, instructor, student = await asyncio.gather(*(login(role) for role in ROLES))

    totals, classes, requests = await asyncio.gather(
        request('University import', '/api/v1/insights/statistics?source=university', token=admin[0]),
        request('Student timetable', '/api/v1/planning/timetable?source=published', token=student[0]),
        request('Open change requests', '/api/v1/planning/change-requests', token=admin[0]),
    )
    counts = json.loads(totals)['totals']
    require(counts['sessions'] >= 746 and counts['rooms'] >= 133,
            'The university import must include the original 746 section meetings and 133 room labels.')
    rows = json.loads(classes)
    require(len(rows) == 18 and all(row['group_name'] == 'SDU-REF' for row in rows),
            'The student must have 18 published classes.')
    open_requests = [row for row in json.loads(requests)
                     if row['workflow_status'] in {'pending', 'ready_to_publish'}]
    require(len(open_requests) == 1 and open_requests[0]['status'] == 'pending'
            and open_requests[0]['requester_id'] == instructor[1]
            and open_requests[0]['original']['course_code'] == 'MDE190',
            'The demo instructor must have one open MDE190 request awaiting approval.')
    return counts


async def run(port, accounts):
    return await asyncio.wait_for(verify(port, accounts), timeout=2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--access-file', type=Path, default=ACCESS_FILE)
    args = parser.parse_args()
    started = perf_counter()
    try:
        accounts = read_accounts(args.access_file)
    except OSError:
        raise SystemExit(f'Cannot read the local demo logins in {args.access_file}.') from None
    except VerificationError as error:
        raise SystemExit(f'Demo verification failed. {error}') from None
    try:
        counts = asyncio.run(run(args.port, accounts))
    except VerificationError as error:
        raise SystemExit(f'Demo verification failed. {error}') from None
    except TimeoutError:
        raise SystemExit(f'Demo verification exceeded two seconds on port {args.port}.') from None
    except (OSError, HTTPException):
        raise SystemExit(f'Could not reach the demo on port {args.port}. Start it and try again.') from None
    except (IndexError, KeyError, TypeError, ValueError):
        raise SystemExit('The demo returned an unexpected response. Check the running application version.') from None
    print(f'Demo ready on port {args.port} ({perf_counter()-started:.2f}s): 3 logins, '
          f"{counts['sessions']} section meetings, {counts['rooms']} room labels, "
          '18 published classes in the personal calendar, one open MDE190 request.')


if __name__ == '__main__':
    main()
