"""Prepare an offline AI-86/89 packet; never install, enable, run or publish."""
import argparse
import json
from pathlib import Path

from pilot_preparation.packet import write_packet


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('config', type=Path, help='explicit JSON pilot configuration, without credentials')
    parser.add_argument('--output', type=Path, required=True, help='new private packet directory; must not exist')
    args = parser.parse_args(argv)
    try:
        with args.config.open('rb') as stream:
            raw = stream.read(65537)
        if len(raw) > 65536:
            raise ValueError('Configuration size bound exceeded.')
        result = write_packet(json.loads(raw), args.output)
    except (OSError, ValueError, TypeError):
        parser.exit(1, 'PILOT_PREPARATION_FAILED: check configuration and select a new output directory.\n')
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()
