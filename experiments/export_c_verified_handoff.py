"""Export a validated C-to-A bundle from reference-free input records."""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.governance.c_evidence_handoff import export_evidence, reconcile_bias_uids
from src.utils.experiment_io import sha256_file


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--category-policy', type=Path, help='Explicit old/new category pairs; enables B UID migration')
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError('Use a new handoff version')
    items = json.loads(args.input.read_text(encoding='utf-8'))
    mappings = []
    if args.category_policy:
        policy = json.loads(args.category_policy.read_text(encoding='utf-8'))
        items, mappings = reconcile_bias_uids(ROOT, items, policy)
    bundle = export_evidence(ROOT, items)
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / 'inputs.json').write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding='utf-8')
    (args.output / 'bundle.json').write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding='utf-8')
    # Directly consumable by A's --evidence option; bundle adds integrity validation.
    (args.output / 'a_evidence.json').write_text(json.dumps(bundle['evidence'], ensure_ascii=False, indent=2), encoding='utf-8')
    (args.output / 'lineage.json').write_text(json.dumps({'source_sha256': sha256_file(args.input), 'mappings': mappings,
                                                        'formal_freeze_approved': False}, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'items': len(items), 'hits': bundle['manifest']['items_with_hits'], 'migrations': len(mappings), 'model_calls': 0}))


if __name__ == '__main__':
    main()
