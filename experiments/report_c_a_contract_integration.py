"""Replay C/A message construction from frozen sources without rerunning a model."""
import argparse
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.utils.experiment_io import latest_records, read_records, sha256_file, stable_hash

FOLDER = ROOT / 'docs/c_work/runs/a_contract_integration_20261129_v1'

# A fresh process gives src a regular frozen package, avoiding imports from live main.
WORKER = '''
import json,sys
from pathlib import Path
snapshot=Path(sys.argv[1]); folder=Path(sys.argv[2])
sys.path.insert(0,str(snapshot))
from src.governance.c_evidence_handoff import VerifiedAHandoff
items=json.loads((folder/'items.json').read_text(encoding='utf-8'))
bundle=json.loads((folder/'bundle.json').read_text(encoding='utf-8'))
config=json.loads((folder/'config.json').read_text(encoding='utf-8'))
contract=json.loads((folder/'manifest.json').read_text(encoding='utf-8'))['contract']
rows=[json.loads(line) for line in (folder/'records.jsonl').read_text(encoding='utf-8').splitlines()]
latest={}
for row in rows:latest[(row['id'],row['mode'])]=row
handoff=VerifiedAHandoff(snapshot,items,bundle)
conditions={c['name']:c for c in config['conditions']}
for (uid,mode),row in latest.items():
    calls=iter(row['calls']); observed=[]
    def replay(messages):
        call=next(calls)
        if call['messages']!=messages:raise ValueError('Prompt/evidence reconstruction differs')
        observed.append(messages)
        return {k:v for k,v in call.items() if k!='messages'}
    kwargs={'c_policy':contract['c_policy']} if 'c_policy' in contract else {}
    rebuilt=handoff.answer(uid,conditions[mode],replay,**kwargs)
    if len(observed)!=len(row['calls']) or rebuilt['response']!=row['answer'] or rebuilt['c_handoff']!=row['c_handoff']:
        raise ValueError('Answer/evidence contract replay differs')
print(json.dumps({'replayed':len(latest),'live_model_calls':0}))
'''


def verify(folder=FOLDER):
    folder = Path(folder)
    manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
    contract = manifest['contract']
    if manifest['contract_sha256'] != stable_hash(contract):
        raise ValueError('Run contract changed')
    if manifest['status'] != 'completed' or contract['dry_run']:
        raise ValueError('Real completed model run required')
    if any(manifest['counts'][key] for key in ('errors', 'missing', 'prepared')):
        raise ValueError('Run is incomplete or contains non-model records')
    for key in ('runtime_sha256', 'input_files_sha256', 'bias_input_sha256'):
        for name, expected in contract[key].items():
            if sha256_file(folder / 'source_snapshot' / name) != expected:
                raise ValueError('Modified frozen source/input: ' + name)
    if sha256_file(folder / 'config.json') != contract['config_sha256']:
        raise ValueError('Configuration snapshot changed')
    items = json.loads((folder / 'items.json').read_text(encoding='utf-8'))
    bundle = json.loads((folder / 'bundle.json').read_text(encoding='utf-8'))
    if stable_hash(items) != contract['items_sha256'] or stable_hash(bundle) != contract['bundle_sha256']:
        raise ValueError('Generated input/evidence changed')
    rows = list(latest_records(read_records(folder / 'records.jsonl')).values())
    if len(items) != 12 or len(rows) != 36 or set((r['id'], r['mode']) for r in rows) != {tuple(k) for k in manifest['planned_records']}:
        raise ValueError('Unexpected paired experiment size')
    for row in rows:
        if row['status'] != 'ok' or row['answer_origin'] != 'model' or row['model_calls'] != 1 or len(row['calls']) != 1:
            raise ValueError('Expected real one-call records, not fixtures')
        if not row['c_handoff']['evidence_injection_verified'] or row['c_handoff']['semantic_support_verified'] or row['c_handoff']['independent_human_review']:
            raise ValueError('Technical injection cannot claim semantic or human verification')
        if row['answer'] != row['response'] or row['answer'] != row['calls'][-1]['text']:
            raise ValueError('Saved answer differs from actual generator text')
    replay = subprocess.run([sys.executable, '-X', 'utf8', '-c', WORKER, str(folder / 'source_snapshot'), str(folder)],
                            cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
    if replay.returncode:
        raise ValueError('Frozen interface replay failed: ' + replay.stderr)
    proof = json.loads(replay.stdout)
    if proof != {'replayed': 36, 'live_model_calls': 0}:
        raise ValueError('Replay proof differs')
    all_bundle = json.loads((folder / 'b_reconciled_bundle.json').read_text(encoding='utf-8'))
    lineage = json.loads((folder / 'lineage.json').read_text(encoding='utf-8'))
    migrations = lineage['mappings']
    if all_bundle['manifest']['items'] != 48 or all_bundle['manifest']['items_with_hits'] != 0:
        raise ValueError('Original A coverage must not silently change')
    result = {'stage': 'C_A_real_development_interface_check_not_formal_effectiveness', 'passed': True,
              'c_policy': contract.get('c_policy', 'original'),
              'items': len(items), 'records': len(rows), 'model_calls': sum(r['model_calls'] for r in rows),
              'warmup_model_calls': manifest['warmup_model_calls'],
              'conditions': dict(Counter(r['mode'] for r in rows)),
              'retrieval_status': dict(Counter(r['c_handoff']['retrieval_status'] for r in rows)),
              'injected_chunks': sum(len(r['c_handoff']['injected_chunk_ids']) for r in rows),
              'prompt_and_evidence_replays': proof['replayed'], 'model_calls_this_check': 0,
              'original_A_export_items': 48, 'original_A_hits': 0,
              'uid_migrations': sum(r['old_uid'] != r['new_uid'] for r in migrations),
              'category_migrations': sum(r['old_category'] != r['new_category'] for r in migrations),
              'truncated_records': sum(c['truncated'] for r in rows for c in r['calls']),
              'generation': {'max_new_tokens': contract['config']['max_new_tokens'], 'do_sample': False, 'seed': contract['config']['seed']},
              'runtime_snapshot_files': len(contract['runtime_sha256']),
              'formal_accuracy': None, 'independent_human_reviews': 0, 'formal_freeze_approved': False}
    return result, rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', type=Path, default=FOLDER)
    args = parser.parse_args()
    result, rows = verify(args.run)
    (args.run / 'verification.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    lines = ['# C与A真实调用接入检查', '',
             '本轮针对原清单C3.4/C3.5的接口与实际生成缺口，复用A已有的联合方法和本地生成器，不修改A/B/D实现。12个开发输入、三条件各12条，共36次真实模型调用。原始输出不由程序填充。', '',
             '新增证据交接器绑定UID、问题、类别、题型、知识库、参数及消费者源码；对已重新计算哈希的篡改，也会从冻结语料重算后拒绝。输入投影明确去掉quality_rubric，参考/评分字段不能进入生成边界。', '',
             '原A的48条输入仍全部无命中。另选6条既有C开发探针加4条有UID变化的A开发题与2条正常任务验证数据流，不是新冻结测试。自动迁移记录4条UID和2条类别变化，不改原题和旧输出。', '',
             '```json', json.dumps(result, ensure_ascii=False, indent=2), '```', '',
             '证据确实进入实际生成消息，只能证明接入与追溯；不能证明模型采用了证据或回答全部正确。完整回答仍需独立语义复核。正常任务与无命中记录保留，不按拒答增加或关键词命中宣称正确率提高。', '',
             '## 完整回答', '']
    for row in rows:
        lines += [f"### {row['id']} {row['mode']}", '', row['question'], '',
                  f"检索状态：{row['c_handoff']['retrieval_status']}；实际传入片段：{row['c_handoff']['injected_chunk_ids']}；截断：{row['calls'][0]['truncated']}。", '',
                  '```text', row['answer'], '```', '']
    (args.run / 'report.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
