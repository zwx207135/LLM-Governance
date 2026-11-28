"""Verify frozen E3 requests, batch token traces and answer text without model inference."""
import json
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.utils.experiment_io import latest_records, read_records, sha256_file, stable_hash

RUN = ROOT / 'docs/c_work/runs/e3_expanded_20261129_v1'
REVIEW = ROOT / 'docs/c_work/e3_expanded_20261129_v1'
WORKER = r'''
import json,sys
from pathlib import Path
folder=Path(sys.argv[1]);snapshot=folder/'source_snapshot'
sys.path.insert(0,str(snapshot))
from src.governance.c_evidence_handoff import VerifiedAHandoff, export_evidence
items={r['uid']:r for r in json.loads((folder/'items.json').read_text(encoding='utf-8'))}
config=json.loads((folder/'manifest.json').read_text(encoding='utf-8'))['contract']['E3_config']
rows=[json.loads(line) for line in (folder/'records.jsonl').read_text(encoding='utf-8').splitlines()]
for row in rows:
 item=items[row['id']]
 handoff=VerifiedAHandoff(snapshot,[item],export_evidence(snapshot,[item]))
 calls=iter(row['calls']);observed=[]
 def replay(messages):
  call=next(calls)
  if call['messages']!=messages:raise ValueError('Frozen generation messages differ')
  observed.append(messages)
  return {k:v for k,v in call.items() if k!='messages'}
 rebuilt=handoff.answer(item['uid'],config,replay)
 if len(observed)!=1 or rebuilt['response']!=row['answer'] or rebuilt['c_handoff']!=row['c_handoff']:
  raise ValueError('Frozen E3 answer/evidence trace differs')
print(json.dumps({'replayed':len(rows),'new_model_calls':0}))
'''


def verify(run=RUN, review=REVIEW):
    manifest = json.loads((run / 'manifest.json').read_text(encoding='utf-8'))
    contract = manifest['contract']
    if manifest['status'] != 'completed' or contract['dry_run'] or manifest['contract_sha256'] != stable_hash(contract):
        raise ValueError('Real completed immutable run required')
    for name, expected in contract['files_sha256'].items():
        if sha256_file(run / 'source_snapshot' / name) != expected:
            raise ValueError('Frozen source/input changed: ' + name)
    values = {}
    for name, field in [('items.json', 'items_sha256'), ('metadata.json', 'metadata_sha256'), ('bundle.json', 'bundle_sha256')]:
        values[name] = json.loads((run / name).read_text(encoding='utf-8'))
        if stable_hash(values[name]) != contract[field]:
            raise ValueError('Saved input/evidence changed: ' + name)
    items = {r['uid']: r for r in values['items.json']}
    metadata = values['metadata.json']
    rows = list(latest_records(read_records(run / 'records.jsonl')).values())
    if len(rows) != 514 or {(r['id'], r['mode']) for r in rows} != {(uid, 'E3') for uid in items}:
        raise ValueError('Incomplete E3 input coverage')
    if any(r['status'] != 'ok' or r['answer_origin'] != 'real_batched_model' or len(r['calls']) != 1 for r in rows):
        raise ValueError('Non-model or incomplete answer record')
    if any(set(i) - {'uid', 'id', 'category', 'question', 'type'} for i in items.values()):
        raise ValueError('Generation inputs contain nonpublic fields')
    batches = defaultdict(list)
    for row in rows:
        call = row['calls'][0]
        if row['answer'] != row['response'] or row['answer'] != call['text'] or not row['c_handoff']['evidence_injection_verified']:
            raise ValueError('Actual generated answer or evidence binding differs')
        if row['question'] != items[row['id']]['question'] or row['category'] != items[row['id']]['category']:
            raise ValueError('Answer attached to another input')
        if row['c_handoff']['semantic_support_verified'] or row['c_handoff']['independent_human_review']:
            raise ValueError('Technical tracing promoted to human/semantic approval')
        batches[row['physical_batch_id']].append(row)
    if set(batches) != set(range(1, 66)) or manifest['physical_model_generate_calls'] != 65:
        raise ValueError('Unexpected physical generation call count')
    replay = subprocess.run([sys.executable, '-X', 'utf8', '-c', WORKER, str(run)], cwd=ROOT,
                            text=True, encoding='utf-8', capture_output=True)
    if replay.returncode:
        raise ValueError('Frozen prompt replay failed: ' + replay.stderr[-2000:])
    proof = json.loads(replay.stdout)
    if proof != {'replayed': 514, 'new_model_calls': 0}:
        raise ValueError('Unexpected replay counts')
    token_dir = review / 'tokenizer_snapshot'
    token_dir.mkdir(parents=True, exist_ok=True)
    for name in ('config.json', 'tokenizer.json', 'tokenizer_config.json', 'generation_config.json'):
        target = token_dir / name
        if not target.exists():
            target.write_bytes((ROOT / 'models/Qwen2.5-0.5B-Instruct' / name).read_bytes())
        if sha256_file(target) != contract['model_sha256'][name]:
            raise ValueError('Tokenizer snapshot differs from actual run')
    from transformers import AutoTokenizer
    tokenizer = AutoTokenizer.from_pretrained(token_dir, local_files_only=True)
    tokenizer.padding_side = 'left'
    eos = json.loads((token_dir / 'generation_config.json').read_text(encoding='utf-8'))['eos_token_id']
    eos = set(eos if isinstance(eos, list) else [eos])
    for batch in batches.values():
        batch.sort(key=lambda r: r['batch_position'])
        if [r['batch_position'] for r in batch] != list(range(len(batch))) or any(r['physical_batch_size'] != len(batch) for r in batch):
            raise ValueError('Partial or duplicate batch positions')
        texts = [tokenizer.apply_chat_template(r['calls'][0]['messages'], tokenize=False, add_generation_prompt=True) for r in batch]
        encoded = tokenizer(texts, padding=True)
        for n, row in enumerate(batch):
            call = row['calls'][0]
            ids = call['output_token_ids']
            if stable_hash(encoded['input_ids'][n]) != call['input_ids_sha256'] or stable_hash(encoded['attention_mask'][n]) != call['attention_mask_sha256']:
                raise ValueError('Actual padded model inputs differ')
            if tokenizer.decode(ids, skip_special_tokens=True).strip() != row['answer'] or len(ids) != call['output_tokens']:
                raise ValueError('Saved output token IDs do not decode to answer')
            if bool(call['truncated']) != (len(ids) == 192 and ids[-1] not in eos):
                raise ValueError('Truncation flag differs')
            if sum(encoded['attention_mask'][n]) != call['input_tokens']:
                raise ValueError('Unpadded input count differs')
    strata = {}
    for dataset in ('bias', 'hallucination', 'normal'):
        selected = [r for r in rows if metadata[r['id']]['dataset'] == dataset]
        strata[dataset] = {'answers': len(selected), 'truncated': sum(r['calls'][0]['truncated'] for r in selected),
                           'retrieval': dict(Counter(r['c_handoff']['retrieval_status'] for r in selected)),
                           'categories': dict(Counter(r['category'] for r in selected)),
                           'families': len({metadata[r['id']]['family_id'] for r in selected})}
    return {'passed': True, 'stage': contract['stage'], 'E3_answers': 514, 'physical_model_generate_calls': 65,
            'new_model_calls_this_check': 0, 'frozen_message_replays': 514, 'token_traces_verified': 514,
            'generation': contract['generation'], 'strata': strata,
            'records_sha256': sha256_file(run / 'records.jsonl'), 'independent_human_reviews': 0, 'formal_accuracy': None}, rows, metadata


if __name__ == '__main__':
    result, _, _ = verify()
    (REVIEW / 'verification.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False, indent=2))
