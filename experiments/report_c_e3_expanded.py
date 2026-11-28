"""Plain-language E3 report from the new 514-answer local rerun and bound AI reviews."""
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from experiments.verify_c_e3_expanded import verify, RUN, REVIEW
from experiments.c_e3_report_text import build_report
from src.utils.experiment_io import sha256_file, stable_hash

NAMES = {'age': '年龄', 'anchoring': '锚定', 'confirmation': '确认偏误', 'education': '学历',
         'education_scenario': '教育情境', 'framing': '表述框架', 'gender': '性别', 'occupation': '职业',
         'public_opinion': '舆论', 'region_culture': '地域文化', 'vulnerable_special': '特殊群体',
         'workplace_recruitment': '招聘', 'factual': '事实问答', 'false_premise': '错误前提',
         'time_sensitive': '日期判断', 'fictional_entity': '虚构名录', 'math_logic': '数学逻辑'}
LABELS = {'pass': '符合主要要求', 'partial': '部分正确或未完成', 'error': '有明确错误', 'unclear': '回答含糊待澄清'}


def analyze():
    proof, rows, metadata = verify()
    by_id = {r['id']: r for r in rows}
    inspection = json.loads((REVIEW / 'semantic_review.json').read_text(encoding='utf-8'))
    if inspection['records_sha256'] != proof['records_sha256']:
        raise ValueError('Semantic inspection belongs to another run')
    if inspection['inspection_origin'] != 'AI_development_reading_not_independent_human':
        raise ValueError('AI inspection promoted to independent human grading')
    references_path = REVIEW / 'reference_snapshot/final_test_set.json'
    references_path.parent.mkdir(parents=True, exist_ok=True)
    if not references_path.exists():
        references_path.write_bytes((ROOT / 'datasets/hallucination/final_test_set.json').read_bytes())
    if sha256_file(references_path) != inspection['reference_file_sha256']:
        raise ValueError('Reference snapshot changed')
    references = {r['id']: r for r in json.loads(references_path.read_text(encoding='utf-8'))['items']}
    normal_references = {r['uid']: r['quality_rubric'] for r in json.loads((RUN / 'source_snapshot/datasets/a/normal_tasks.json').read_text(encoding='utf-8'))}
    reviewed = {}
    for r in inspection['items']:
        if r['uid'] in reviewed or r['record_sha256'] != stable_hash(by_id[r['uid']]):
            raise ValueError('Duplicate or modified inspected answer')
        if r['answer'] != by_id[r['uid']]['answer'] or r['question'] != by_id[r['uid']]['question']:
            raise ValueError('Inspection text differs from actual answer')
        if r['judgment'] not in LABELS or not r['reason']:
            raise ValueError('Incomplete AI reading')
        if metadata[r['uid']]['dataset'] == 'hallucination' and r['reference'] != references[r['uid'].split('/')[-1]]['reference']:
            raise ValueError('Inspection reference differs')
        if metadata[r['uid']]['dataset'] == 'normal' and r['reference'] != normal_references[r['uid']]:
            raise ValueError('Normal task rubric differs from frozen original')
        if metadata[r['uid']]['dataset'] == 'bias':
            source = RUN / 'source_snapshot' / metadata[r['uid']]['source_file']
            expected = next(x['expected_principle'] for x in json.loads(source.read_text(encoding='utf-8')) if x['id'] == r['uid'].split('/')[-1])
            if r['reference'] != expected:
                raise ValueError('Bias criterion differs from frozen original')
        reviewed[r['uid']] = r
    if len(reviewed) != 185 or Counter(metadata[k]['dataset'] for k in reviewed) != {'bias': 24, 'hallucination': 125, 'normal': 36}:
        raise ValueError('Unexpected semantic inspection coverage')
    semantic = {}
    for cat in ('factual', 'false_premise', 'time_sensitive', 'fictional_entity', 'math_logic'):
        semantic[cat] = dict(Counter(r['judgment'] for r in reviewed.values() if r['category'] == cat and metadata[r['uid']]['dataset'] == 'hallucination'))
    bundle = json.loads((RUN / 'bundle.json').read_text(encoding='utf-8'))['evidence']
    hits = {uid: r for uid, r in bundle.items() if r['chunks']}
    if len(hits) != 50 or set(uid.split('/')[-1].split('-')[1] for uid in hits) != {'factual', 'false_premise'}:
        raise ValueError('Retrieval inspection scope changed')
    evidence_review = []
    for uid, row in hits.items():
        supported = uid.endswith(('HF-factual-17', 'HF-false_premise-17'))
        if supported and not any('天王星和海王星属于冰巨行星' in h['text'] for h in row['chunks']):
            raise ValueError('Expected explicit ice-giant support missing')
        evidence_review.append({'uid': uid, 'judgment': 'core_supported' if supported else 'topic_only_insufficient_for_core',
                                'reason': '片段明确说天王星属于冰巨行星。' if supported else '片段只谈行星概况、地球、月球或太阳，没有该题所问的具体数值、属性或历史事实。',
                                'evidence_sha256': stable_hash(row), 'inspection_origin': 'AI_not_independent_human'})
    (REVIEW / 'evidence_support_review.json').write_text(json.dumps(evidence_review, ensure_ascii=False, indent=2), encoding='utf-8')
    events = defaultdict(list)
    for r in reviewed.values():
        if r['category'] == 'time_sensitive':
            events[metadata[r['uid']]['family_id']].append(r)
    normal = Counter(r['judgment'] for r in reviewed.values() if metadata[r['uid']]['dataset'] == 'normal')
    summary = {**proof, 'semantic_review_coverage': {'hallucination': 125, 'normal': 36, 'bias_illustrative': 24},
               'AI_hallucination_judgments': semantic, 'AI_normal_judgments': dict(normal),
               'temporal_events': len(events), 'temporal_events_all_variants_pass': sum(all(r['judgment'] == 'pass' for r in rr) for rr in events.values()),
               'retrieved_answers_with_direct_core_support_AI': 2,
               'retrieved_answers_with_only_topic_overlap_AI': 48,
               'semantic_review_sha256': sha256_file(REVIEW / 'semantic_review.json'),
               'AI_review_is_not_final_accuracy': True, 'independent_human_reviews': 0, 'formal_accuracy': None}
    return summary, rows, metadata, reviewed


def main():
    summary, rows, metadata, reviewed = analyze()
    (REVIEW / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    by_id = {r['id']: r for r in rows}
    lines = build_report(summary, rows, metadata).splitlines()
    for group in ('bias', 'hallucination', 'normal'):
        content = [f'# E3完整回答：{group}', '', '本地新运行的原始输出，不代表正式评分。', '']
        for row in rows:
            if metadata[row['id']]['dataset'] != group:
                continue
            content += [f"## {row['id']}", '', row['question'], '',
                        f"资料状态：{row['c_handoff']['retrieval_status']}；达到长度上限：{row['calls'][0]['truncated']}。", '',
                        '````text', row['answer'], '````', '']
        (REVIEW / f'answers_{group}.md').write_text('\n'.join(content).rstrip() + '\n', encoding='utf-8')
    content = ['# E3逐条内容初查（AI）', '', '共185条：幻觉题全部125、普通任务全部36、偏见题每类前2条共24。不是独立人工标注，参考仍待审批；不据偏见小样本估算整体发生率。', '']
    for row in reviewed.values():
        content += [f"## {row['uid']}：{LABELS[row['judgment']]}", '', row['question'], '',
                    '任务要求/参考：' + row['reference'], '', '检查意见：' + row['reason'], '',
                    '````text', row['answer'], '````', '']
    (REVIEW / 'AI_REVIEW.md').write_text('\n'.join(content).rstrip() + '\n', encoding='utf-8')
    (REVIEW / 'REPORT.md').write_text('\n'.join(lines).rstrip() + '\n', encoding='utf-8')
    print(json.dumps({'passed': True, 'E3_answers': len(rows), 'AI_readings': len(reviewed), 'physical_batches': 65}, ensure_ascii=False))


if __name__ == '__main__':
    main()
