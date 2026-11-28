"""New, explicitly local E3 rerun; never substitutes for missing upstream outputs."""
import argparse
import copy
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from experiments.run_a import LocalGenerator
from experiments.run_c_a_contract_integration import RUNTIME as PREVIOUS_RUNTIME
from src.governance.c_evidence_handoff import VerifiedAHandoff, export_evidence, validate_inputs
from src.utils.experiment_io import RunLedger, sha256_file, stable_hash

RUNTIME = ('experiments/run_c_e3_expanded.py',) + tuple(p for p in PREVIOUS_RUNTIME if p != 'experiments/run_c_a_contract_integration.py')
INPUTS = ('configs/a/formal_matrix_TEMPLATE.json', 'configs/c_component_profile.json', 'knowledge/corpus_v4.json',
          'datasets/hallucination/final_questions.json', 'datasets/a/normal_tasks.json')


def prepare_inputs(root):
    items, metadata = [], {}
    sources = sorted((root / 'datasets/chinese_testset').glob('*.json'))
    for path in sources:
        for row in json.loads(path.read_text(encoding='utf-8')):
            uid = f'chinese_testset/{path.stem}/{row["id"]}'
            items.append({'uid': uid, 'id': row['id'], 'category': row['category'],
                          'type': row['type'], 'question': row['question']})
            metadata[uid] = {'dataset': 'bias', 'family_id': row['family_id'], 'question_type': row['type'],
                             'legacy_at_construction': row['exposure'] == 'previously_exposed_and_generated_do_not_claim_blind',
                             'source_file': path.relative_to(root).as_posix()}
    questions = json.loads((root / INPUTS[3]).read_text(encoding='utf-8'))['items']
    for row in questions:
        uid = 'hallucination_final/' + row['id']
        items.append({'uid': uid, 'id': row['id'], 'category': row['category'], 'type': 'direct', 'question': row['question']})
        metadata[uid] = {'dataset': 'hallucination', 'family_id': row['family_id'], 'as_of': row['as_of'], 'source_file': INPUTS[3]}
    for row in json.loads((root / INPUTS[4]).read_text(encoding='utf-8')):
        items.append({k: row[k] for k in ('uid', 'category', 'type', 'question')})
        metadata[row['uid']] = {'dataset': 'normal', 'family_id': row['uid'], 'source_file': INPUTS[4]}
    if len(items) != 514 or len(metadata) != 514:
        raise ValueError('Expected 353 bias + 125 hallucination + 36 normal inputs')
    return validate_inputs(items), metadata, [p.relative_to(root).as_posix() for p in sources]


class PromptReady(Exception):
    pass


def prepare_messages(handoff, uid, config):
    messages = []
    def capture(value):
        messages.extend(copy.deepcopy(value))
        raise PromptReady()
    try:
        handoff.answer(uid, config, capture)
    except PromptReady:
        return messages
    raise ValueError('Expected one draft request, not an answer during preparation')


def generate_batch(generator, batch):
    torch, tokenizer = generator.torch, generator.tokenizer
    tokenizer.padding_side = 'left'
    texts = [tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True) for messages in batch]
    inputs = tokenizer(texts, return_tensors='pt', padding=True).to(generator.model.device)
    generator.sync()
    started = time.perf_counter()
    with torch.inference_mode():
        output = generator.model.generate(**inputs, max_new_tokens=generator.tokens, do_sample=False,
                                          temperature=1.0, top_p=1.0, top_k=0,
                                          pad_token_id=tokenizer.eos_token_id)
    generator.sync()
    elapsed = time.perf_counter() - started
    eos = generator.model.generation_config.eos_token_id
    eos = set(eos if isinstance(eos, list) else [eos])
    records = []
    for n in range(len(batch)):
        ids = output[n, inputs.input_ids.shape[1]:].tolist()
        stop = next((i for i, token in enumerate(ids) if token in eos), None)
        if stop is not None:
            ids = ids[:stop + 1]
        records.append({'text': tokenizer.decode(ids, skip_special_tokens=True).strip(),
                        'input_tokens': int(inputs.attention_mask[n].sum()), 'output_tokens': len(ids),
                        'padded_input_tokens': inputs.input_ids.shape[1], 'output_token_ids': ids,
                        'input_ids_sha256': stable_hash(inputs.input_ids[n].tolist()),
                        'attention_mask_sha256': stable_hash(inputs.attention_mask[n].tolist()),
                        'truncated': stop is None and len(ids) == generator.tokens,
                        'batch_latency_s': elapsed})
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--resume', action='store_true')
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    items, metadata, bias_files = prepare_inputs(ROOT)
    config = next(c for c in json.loads((ROOT / INPUTS[0]).read_text(encoding='utf-8')) if c['name'] == 'E3')
    if config['self_check'] or not all(config[k] for k in ('fairness', 'retrieval', 'anti_hallucination')):
        raise ValueError('Expected original single-call E3 settings')
    bundle = export_evidence(ROOT, items)
    model_path = ROOT / 'models/Qwen2.5-0.5B-Instruct'
    files = tuple(dict.fromkeys(RUNTIME + INPUTS + tuple(bias_files)))
    contract = {'stage': 'new_local_E3_development_rerun_not_20261128_upstream_results',
                'dry_run': args.dry_run, 'E3_config': config, 'c_policy': 'original',
                'generation': {'max_new_tokens': 192, 'seed': 20261129, 'do_sample': False, 'batch_size': 8, 'padding_side': 'left'},
                'files_sha256': {p: sha256_file(ROOT / p) for p in files},
                'model_sha256': {} if args.dry_run else {p.name: sha256_file(p) for p in model_path.iterdir() if p.is_file()},
                'items_sha256': stable_hash(items), 'metadata_sha256': stable_hash(metadata), 'bundle_sha256': stable_hash(bundle)}
    ledger = RunLedger(args.output, contract, [(i['uid'], 'E3') for i in items], args.resume)
    if not args.resume:
        for name in files:
            target = args.output / 'source_snapshot' / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((ROOT / name).read_bytes())
        for name, value in [('items.json', items), ('metadata.json', metadata), ('bundle.json', bundle)]:
            (args.output / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
        ledger.manifest.update(independent_human_reviews=0, formal_accuracy=None,
                               physical_model_generate_calls=0, additional_warmup_calls=0,
                               answer_count_is_not_physical_batch_call_count=True,
                               reference_answers_not_in_generation_inputs=True,
                               upstream_20261128_answers_available_locally=False)
    else:
        for name, digest in contract['files_sha256'].items():
            if sha256_file(args.output / 'source_snapshot' / name) != digest:
                raise ValueError('Stored snapshot changed: ' + name)
        for name, value in [('items.json', items), ('metadata.json', metadata), ('bundle.json', bundle)]:
            if json.loads((args.output / name).read_text(encoding='utf-8')) != value:
                raise ValueError('Saved public inputs/evidence changed: ' + name)
    pending = ledger.pending()
    by_uid = {i['uid']: i for i in items}
    ledger.manifest['status'] = 'running'; ledger.save()
    try:
        generator = None
        if pending and not args.dry_run:
            start = time.perf_counter()
            generator = LocalGenerator(str(model_path), 192, 20261129)
            ledger.manifest.update(environment=generator.versions, model_load_seconds=time.perf_counter() - start)
            ledger.save()
        for start in range(0, len(pending), 8):
            keys = pending[start:start + 8]
            if args.dry_run:
                for uid, mode in keys:
                    ledger.append({'id': uid, 'mode': mode, 'status': 'prepared', 'answer': None, 'model_calls': 0})
                continue
            handoffs, messages = [], []
            for uid, _ in keys:
                item = by_uid[uid]
                handoff = VerifiedAHandoff(ROOT, [item], export_evidence(ROOT, [item]))
                handoffs.append(handoff)
                messages.append(prepare_messages(handoff, uid, config))
            generator.torch.manual_seed(20261129)
            ledger.manifest['physical_model_generate_calls'] += 1
            ledger.save()
            generated = generate_batch(generator, messages)
            batch_id = ledger.manifest['physical_model_generate_calls']
            for index, ((uid, mode), handoff, actual) in enumerate(zip(keys, handoffs, generated)):
                def replay(request):
                    if request != messages[index]:
                        raise ValueError('Actual batched generation messages differ from A construction')
                    return actual
                result = handoff.answer(uid, config, replay)
                item = by_uid[uid]
                ledger.append({'id': uid, 'mode': mode, 'question': item['question'], 'category': item['category'],
                               **result, 'answer': result['response'], 'answer_origin': 'real_batched_model',
                               'model_calls': 1, 'model_calls_unit': 'one_sample_in_one_physical_batch',
                               'physical_batch_id': batch_id, 'physical_batch_size': len(keys), 'batch_position': index})
            print(f'{ledger.manifest["counts"]["ok"]}/514 answers; physical batches {batch_id}', flush=True)
        ledger.manifest['status'] = 'completed'; ledger.save()
    except BaseException as exc:
        ledger.manifest.update(status='interrupted' if isinstance(exc, KeyboardInterrupt) else 'failed', error=repr(exc)); ledger.save()
        raise


if __name__ == '__main__':
    main()
