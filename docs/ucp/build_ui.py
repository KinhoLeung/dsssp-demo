"""Build checked JSONC into a flash-ready gzip resource. See UI.md."""
import argparse
import json
from pathlib import Path
import sys
sys.dont_write_bytecode = True
from ui_reference import build_asset, parse_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--model', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    model = parse_json(args.model.read_bytes())
    plain, packed, metadata, dependencies = build_asset(args.source.read_bytes(), model)
    # Validation completes before producing flash artifacts.
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / 'ui.json').write_bytes(plain)
    (args.out / 'ui.json.gz').write_bytes(packed)
    for name, value in [('ui.meta.json', metadata), ('ui.dependencies.json', dependencies)]:
        (args.out / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n',
                                    encoding='utf-8', newline='\n')
    print(f'Built UI: {len(plain)} JSON bytes -> {len(packed)} gzip bytes; '
          f'{dependencies["node_count"]} nodes; ui_id={metadata["ui_id"]}')


if __name__ == '__main__':
    main()
