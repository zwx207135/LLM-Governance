"""C-owned real-model validation of A's existing interface with frozen C evidence."""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.governance.c_evidence_handoff import INPUT_FIELDS, C_POLICIES, export_evidence, reconcile_bias_uids, VerifiedAHandoff, validate_config
from src.utils.experiment_io import RunLedger, sha256_file, stable_hash

RUNTIME = ('experiments/run_c_a_contract_integration.py', 'src/__init__.py', 'src/governance/__init__.py', 'src/governance/c_evidence_handoff.py',
           'src/governance/c_component.py', 'src/governance/service.py', 'src/governance/anti_hallucination.py',
           'src/governance/evidence_policy.py', 'src/governance/retrieval.py', 'src/governance/retrieval_safe.py',
           'src/governance/retrieval_scoped.py', 'src/governance/retrieval_year_alias.py',
           'src/governance/interventions.py', 'experiments/run_a.py', 'src/utils/experiment_io.py')
INPUTS = ('datasets/a/pilot_dev.json', 'datasets/a/normal_tasks.json', 'configs/c_component_profile.json', 'knowledge/corpus_v4.json')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--config', type=Path, default=ROOT / 'configs/c_a_contract_integration_20261129.json')
    parser.add_argument('--resume', action='store_true')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--retry-errors', action='store_true')
    parser.add_argument('--c-policy', choices=C_POLICIES, default='original')
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding='utf-8'))
    if args.retry_errors and not args.resume:
        parser.error('--retry-errors requires --resume')
    if type(config['max_new_tokens']) is not int or not 1 <= config['max_new_tokens'] <= 2048:
        raise ValueError('Token budget must be an integer between 1 and 2048')
    if type(config['seed']) is not int or config['seed'] < 0:
        raise ValueError('Nonnegative integer seed required')
    for condition in config['conditions']:
        validate_config(condition)
    if len(config['conditions']) != 3 or {c['name'] for c in config['conditions']} != {'E0', 'E2', 'E3'}:
        raise ValueError('Exactly the three predeclared developer conditions are required')
    source_pilot, source_normal = [json.loads((ROOT / p).read_text(encoding='utf-8')) for p in INPUTS[:2]]
    projected = [{k: v for k, v in item.items() if k in INPUT_FIELDS} for item in source_pilot + source_normal]
    migrated, mappings = reconcile_bias_uids(ROOT, projected, config['category_changes'])
    all_bundle = export_evidence(ROOT, migrated)
    selected = set(config['pilot_uids'] + config['normal_uids'])
    migrated_uid = {m['old_uid']: m['new_uid'] for m in mappings}
    selected = {migrated_uid.get(uid, uid) for uid in selected}
    items = [item for item in migrated if item['uid'] in selected] + config['probes']
    if len(items) != 12:
        raise ValueError('Expected twelve predeclared developer integration inputs')
    bundle = export_evidence(ROOT, items)
    handoff = VerifiedAHandoff(ROOT, items, bundle)
    model_path = (ROOT / config['model_path']).resolve()
    if not model_path.is_relative_to((ROOT / 'models').resolve()):
        raise ValueError('Only local workspace model paths are accepted')
    git = ['git', '-c', f'safe.directory={ROOT.as_posix()}']
    contract = {'config': config, 'config_sha256': sha256_file(args.config), 'dry_run': args.dry_run, 'c_policy': args.c_policy,
                'input_files_sha256': {p: sha256_file(ROOT / p) for p in INPUTS},
                'bias_input_sha256': {p.relative_to(ROOT).as_posix(): sha256_file(p) for p in sorted((ROOT / 'datasets/bias').glob('*.json'))},
                'runtime_sha256': {p: sha256_file(ROOT / p) for p in RUNTIME},
                'model_sha256': {} if args.dry_run else {p.name: sha256_file(p) for p in model_path.iterdir() if p.is_file()},
                'items_sha256': stable_hash(items), 'bundle_sha256': stable_hash(bundle)}
    conditions = config['conditions']
    planned = [(i['uid'], c['name']) for n, i in enumerate(items) for c in conditions[n % 3:] + conditions[:n % 3]]
    ledger = RunLedger(args.output, contract, planned, args.resume)
    snapshots = {'config.json': args.config, **{'source_snapshot/' + p: ROOT / p for p in RUNTIME + INPUTS},
                 **{'source_snapshot/' + p: ROOT / p for p in contract['bias_input_sha256']}}
    if not args.resume:
        for name, source in snapshots.items():
            dest = args.output / name; dest.parent.mkdir(parents=True, exist_ok=True); dest.write_bytes(source.read_bytes())
        for name, value in [('items.json', items), ('bundle.json', bundle), ('a_current_inputs.json', projected),
                            ('b_reconciled_inputs.json', migrated), ('b_reconciled_bundle.json', all_bundle),
                            ('lineage.json', {'mappings': mappings, 'omitted_normal_fields': ['quality_rubric'],
                                              'formal_input_approved': False, 'questions_unchanged': True})]:
            (args.output / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
        ledger.manifest.update(git_commit=subprocess.check_output(git + ['rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
                               model_calls_are_real=not args.dry_run, warmup_model_calls=0, formal_accuracy=None,
                               independent_human_reviews=0, scope='C_A_developer_interface_only')
    else:
        for name, source in snapshots.items():
            if sha256_file(args.output / name) != sha256_file(source):
                raise ValueError('Stored runtime/input snapshot changed: ' + name)
        for name, expected in [('items.json', items), ('bundle.json', bundle)]:
            if json.loads((args.output / name).read_text(encoding='utf-8')) != expected:
                raise ValueError('Stored evidence/request contract changed')
    ledger.manifest['status'] = 'running'; ledger.save()
    pending = ledger.pending(retry_errors=args.retry_errors)
    by_uid = {i['uid']: i for i in items}; by_mode = {c['name']: c for c in conditions}
    generator = None
    try:
        if pending and not args.dry_run:
            from experiments.run_a import LocalGenerator
            start = time.perf_counter(); generator = LocalGenerator(str(model_path), config['max_new_tokens'], config['seed'])
            ledger.manifest.update(model_load_seconds=time.perf_counter() - start, environment=generator.versions)
            ledger.save()
        for index, (uid, mode) in enumerate(pending, 1):
            item = by_uid[uid]
            if args.dry_run:
                ledger.append({'id': uid, 'mode': mode, 'status': 'prepared', 'question': item['question'], 'category': item['category'],
                               'answer': None, 'model_calls': 0, 'answer_origin': 'dry_run'})
                continue
            generator.torch.manual_seed(config['seed'])
            try:
                result = handoff.answer(uid, by_mode[mode], generator, c_policy=args.c_policy)
                ledger.append({'id': uid, 'mode': mode, 'question': item['question'], 'category': item['category'],
                               **result, 'answer': result['response'], 'answer_origin': 'model', 'model_calls': result['call_count'],
                               'first_generation_without_separate_warmup': index == 1 and not args.resume})
            except Exception as exc:
                ledger.append({'id': uid, 'mode': mode, 'status': 'error', 'error': f'{type(exc).__name__}: {exc}'})
            print(f'{index}/{len(pending)} {uid} {mode} {ledger.latest[(uid, mode)]["status"]}', flush=True)
        ledger.manifest.update(status='completed' if not ledger.manifest['counts']['errors'] else 'completed_with_errors')
        ledger.save()
        if ledger.manifest['counts']['errors']:
            raise SystemExit(1)
    except BaseException as exc:
        if ledger.manifest['status'] == 'running':
            ledger.manifest.update(status='interrupted' if isinstance(exc, (KeyboardInterrupt, SystemExit)) else 'failed', error=str(exc))
            ledger.save()
        raise


if __name__ == '__main__':
    main()
