"""Render image-owned catalog files from reviewed pins, never a downloaded manifest."""
import argparse
import json
from pathlib import Path
import re

import catalog


def render(data, endpoint):
    # No systemd specifiers, query parameters, credentials, or config injection.
    catalog.require(re.fullmatch(r'https://[a-zA-Z0-9.-]+(?::[0-9]+)?/(?:[a-zA-Z0-9_-]+/)*', endpoint),
                    'Expected an absolute HTTPS directory')
    catalog.require(data.keys() == {'schema', 'entries'} and data['schema'] == 1 and data['entries'],
                    'Missing or unsupported catalog')
    result = {'dakota-catalog/catalog.json': json.dumps(data, indent=2) + '\n'}
    binaries = set()
    for entry in data['entries']:
        catalog.validate(entry)
        name = entry['id']
        level = entry['level']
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pins', type=Path)
    parser.add_argument('endpoint')
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    files = render(json.loads(args.pins.read_bytes()), args.endpoint)
    args.output.mkdir()
    for path, text in files.items():
        target = args.output / 'usr/lib' / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)


if __name__ == '__main__':
    main()
