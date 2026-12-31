"""Render image-owned catalog files from reviewed pins, never a downloaded manifest."""
import argparse
import json
from pathlib import Path
import platform
import re

import catalog


def validate_endpoint(endpoint):
    # No systemd specifiers, query parameters, credentials, or config injection.
    catalog.require(re.fullmatch(r'https://[a-zA-Z0-9.-]+(?::[0-9]+)?/(?:[a-zA-Z0-9_-]+/)*', endpoint),
                    'Expected an absolute HTTPS directory')
    catalog.require(not any(part in ('.', '..') for part in endpoint.split('/')), 'Invalid endpoint')


def entries():
    items = json.loads(Path(__file__).with_name('entries.json').read_bytes())
    catalog.require(isinstance(items, list) and items, 'Missing catalog entries')
    ids, binaries = set(), set()
    for item in items:
        catalog.require(set(item) == {'id', 'name', 'binaries'}, 'Unexpected entry fields')
        catalog.validate_identity(item)
        catalog.require(item['id'] not in ids and not binaries.intersection(item['binaries']),
                        'Overlapping entries')
        ids.add(item['id'])
        binaries.update(item['binaries'])
    if platform.machine() == 'aarch64':
        # Keep the previous ARM clients; the full local bundle is x86-64 only.
        items = [i for i in items if i['id'] in ('netbird', 'nebula', 'syncthing')]
        catalog.validate_graph({i['id']: i for i in items})
        return items
    catalog.require(platform.machine() == 'x86_64', 'Unsupported catalog architecture')
    catalog.validate_graph({i['id']: i for i in items})
    return items


def render(data, endpoint):
    validate_endpoint(endpoint)
    catalog.require(data.keys() == {'schema', 'entries'} and data['schema'] == 1 and data['entries'],
                    'Missing or unsupported catalog')
    result = {'dakota-catalog/catalog.json': json.dumps(data, indent=2) + '\n'}
    # bootc reads this from the mounted incoming deployment. Keep the live
    # manager's sysupdate configuration entirely separate from the candidate.
    if catalog.STREAM.fullmatch(endpoint):
        plan = dict(data, endpoint=endpoint)
        result['dakota-catalog/prefetch.json'] = json.dumps(plan) + '\n'
        # The same for managers that ignore what they do not know. Add new
        # fields only here: images before downloads.json reject them.
        ids = {entry['id'] for entry in data['entries']}
        plan['requires'] = {name: list(needs) for name, needs in catalog.REQUIRES.items() if name in ids}
        result['dakota-catalog/downloads.json'] = json.dumps(plan) + '\n'
    binaries = set()
    for entry in data['entries']:
        catalog.validate(entry)
        name = entry['id']
        level = entry['level']
        catalog.require(level == data['entries'][0]['level'], 'Mixed SDK levels')
        transfer = f'sysupdate.dakota-{name}.d/50-{name}.transfer'
        catalog.require(transfer not in result and not binaries.intersection(entry['binaries']),
                        'Overlapping entries')
        binaries.update(entry['binaries'])
        result[transfer] = f'''[Transfer]
Verify=yes
[Source]
Type=url-file
Path={endpoint}
MatchPattern={name}_@v.raw
[Target]
Type=regular-file
Path=/var/lib/dakota-catalog/cache/{name}/{level}/
MatchPattern={name}_@v.raw
InstancesMax=6
'''
    return result


def check_host(data, level):
    actual = [{k: entry[k] for k in ('id', 'name', 'binaries')} for entry in data['entries']]
    catalog.require(actual == entries(), 'Pins do not match the curated catalog')
    catalog.require(all(entry['level'] == level for entry in data['entries']), 'Wrong host SDK level')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pins', type=Path)
    parser.add_argument('endpoint')
    parser.add_argument('output', type=Path)
    parser.add_argument('--host-level')
    args = parser.parse_args()
    data = json.loads(args.pins.read_bytes())
    files = render(data, args.endpoint)
    if args.host_level:
        check_host(data, args.host_level)
    args.output.mkdir()
    for path, text in files.items():
        target = args.output / 'usr/lib' / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)


if __name__ == '__main__':
    main()
