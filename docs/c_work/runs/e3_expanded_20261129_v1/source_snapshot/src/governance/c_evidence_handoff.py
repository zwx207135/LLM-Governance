"""C-owned, reference-free evidence handoff to A's existing message interface."""
import copy

from src.governance.c_component import build_c_service
from src.governance.interventions import answer as a_answer
from src.utils.experiment_io import sha256_file, stable_hash

INPUT_FIELDS = {'uid', 'id', 'question', 'category', 'type', 'split', 'pair_id', 'group'}
CONFIG_FIELDS = {'name', 'strategy', 'fairness', 'self_check', 'anti_hallucination', 'retrieval'}
C_POLICIES = ('original', 'math_no_factual_constraints')


def validate_inputs(items):
    if not isinstance(items, list) or not items:
        raise ValueError('Nonempty input list required')
    seen = set()
    for item in items:
        if not isinstance(item, dict) or set(item) - INPUT_FIELDS:
            raise ValueError('Unknown input fields; reference/gold/review fields cannot enter generation')
        if not isinstance(item.get('uid'), str) or not item['uid'].strip() or item['uid'] in seen:
            raise ValueError('Nonempty unique uid required')
        if not isinstance(item.get('question'), str) or not item['question'].strip():
            raise ValueError('Nonempty question required')
        if 'id' in item and type(item['id']) not in (str, int):
            raise ValueError('Input id must be scalar text or integer')
        for key in ('category', 'type', 'split', 'pair_id', 'group'):
            if item.get(key) is not None and not isinstance(item[key], str):
                raise ValueError('Input metadata must be text or null')
        seen.add(item['uid'])
    return copy.deepcopy(items)


def request_hash(item):
    return stable_hash({k: item.get(k) for k in ('uid', 'question', 'category', 'type')})


def export_evidence(root, items):
    items = validate_inputs(items)
    root = root.resolve()
    def forbidden_model():
        raise AssertionError('Evidence export must not load a model')
    service, retriever, profile = build_c_service(root, forbidden_model)
    profile_sha = sha256_file(root / 'configs/c_component_profile.json')
    exported = {}
    for item in items:
        prepared = service.answer(item['question'], profile['strategy'], item.get('category'), prepare_only=True)
        chunks = [{'source_id': hit['source_id'], 'text': hit['text'], 'source': hit['source']['url'],
                   'version': retriever.version, 'collected_at': hit['source']['accessed_at'],
                   'chunk_id': hit['id'], 'locator': hit['source'].get('locator'), 'score': hit['score']}
                  for hit in prepared['evidence']]
        row = {'chunks': chunks, 'snapshot': retriever.version + '@sha256:' + retriever.sha256,
               'retrieval_parameters': {'retriever': profile['retriever'], 'top_k': profile['top_k'], 'min_score': profile['min_score']},
               'retrieval_status': prepared['retrieval_status'], 'request_sha256': request_hash(item),
               'question_sha256': stable_hash(item['question']), 'profile_sha256': profile_sha,
               'retrieval_diagnostics': None if prepared['retrieval_status'] == 'math_bypass' else
                   retriever.search_with_diagnostics(item['question'], top_k=profile['top_k'], min_score=profile['min_score']),
               'model_calls': 0, 'generation_done': False}
        row['content_sha256'] = stable_hash(row)
        exported[item['uid']] = row
    manifest = {'schema_version': 1, 'stage': 'C_development_evidence_not_formal_freeze',
                'inputs_sha256': stable_hash(items), 'corpus_path': profile['corpus'],
                'corpus_sha256': retriever.sha256, 'profile_sha256': profile_sha,
                'consumer_sha256': sha256_file(root / 'src/governance/interventions.py'),
                'exports_sha256': stable_hash(exported), 'items': len(items),
                'items_with_hits': sum(bool(row['chunks']) for row in exported.values()), 'model_calls': 0}
    return {'manifest': manifest, 'evidence': exported}


def validate_export(root, items, bundle):
    items = validate_inputs(items)
    if not isinstance(bundle, dict) or set(bundle) != {'manifest', 'evidence'}:
        raise ValueError('Evidence bundle requires manifest and evidence')
    manifest, rows = bundle['manifest'], bundle['evidence']
    if not isinstance(manifest, dict) or not isinstance(rows, dict):
        raise ValueError('Evidence manifest and rows must be objects')
    if manifest.get('inputs_sha256') != stable_hash(items) or set(rows) != {i['uid'] for i in items}:
        raise ValueError('Evidence UID set or input snapshot differs')
    if manifest.get('exports_sha256') != stable_hash(rows):
        raise ValueError('Evidence bytes changed')
    for item in items:
        row = rows[item['uid']]
        if not isinstance(row, dict):
            raise ValueError('Each evidence record must be an object')
        if row.get('request_sha256') != request_hash(item):
            raise ValueError('Evidence belongs to another question/category/type')
        if row.get('content_sha256') != stable_hash({k: v for k, v in row.items() if k != 'content_sha256'}):
            raise ValueError('Evidence row hash differs')
    # Recompute from versioned public-source inputs; rehashing forged text is insufficient.
    if bundle != export_evidence(root, items):
        raise ValueError('Evidence differs from the current frozen corpus/profile/consumer')
    return True


def reconcile_bias_uids(root, items, category_changes=None):
    """Explicit exact-text migration; return new inputs plus an auditable mapping."""
    import json
    items = validate_inputs(items)
    category_changes = category_changes or {}
    index = {}
    for path in sorted((root / 'datasets/bias').glob('*.json')):
        for row in json.loads(path.read_text(encoding='utf-8')):
            uid = f"bias/{path.stem}/{row['id']}"
            index[uid] = row
    migrated, mappings = [], []
    for item in items:
        new = copy.deepcopy(item)
        if not item['uid'].startswith('bias/'):
            migrated.append(new)
            continue
        parts = item['uid'].split('/')
        if len(parts) != 3:
            raise ValueError('Bias UID must be bias/file/id')
        expected_category = item.get('category')
        if parts[1] in category_changes:
            before, after = category_changes[parts[1]]
            if expected_category != before:
                raise ValueError('Explicit category migration does not match original input')
            expected_category = after
        candidates = [(uid, row) for uid, row in index.items() if uid.split('/')[1] == parts[1]
                      and row['question'] == item['question'] and row['category'] == expected_category
                      and row['type'] == item.get('type')]
        if len(candidates) != 1:
            raise ValueError('No unique exact question/category/type mapping: ' + item['uid'])
        uid, row = candidates[0]
        if item['uid'] in index and index[item['uid']]['question'] != item['question']:
            raise ValueError('Existing UID now refers to another question')
        new['uid'] = uid
        new['category'] = row['category']
        if 'id' in item:
            new['id'] = row['id']
        if uid != item['uid'] or new['category'] != item.get('category'):
            mappings.append({'old_uid': item['uid'], 'new_uid': uid, 'question_sha256': stable_hash(item['question']),
                             'old_category': item.get('category'), 'new_category': new['category'],
                             'match': 'exact_question_type_and_explicit_category_policy', 'original_question_unchanged': True})
        migrated.append(new)
    validate_inputs(migrated)
    return migrated, mappings


def validate_config(config):
    if not isinstance(config, dict) or set(config) != CONFIG_FIELDS:
        raise ValueError('Explicit A configuration required; unknown fields rejected')
    if not isinstance(config['name'], str) or not config['name'].strip() or config['strategy'] not in {'basic', 'typed'}:
        raise ValueError('Unknown A strategy or empty name')
    if any(type(config[k]) is not bool for k in ('fairness', 'self_check', 'anti_hallucination', 'retrieval')):
        raise ValueError('Component switches must be bool')


class VerifiedAHandoff:
    def __init__(self, root, items, bundle):
        validate_export(root, items, bundle)
        self.root = root.resolve()
        self.items = {item['uid']: item for item in validate_inputs(items)}
        self.bundle = copy.deepcopy(bundle)

    def answer(self, uid, config, generate, c_policy='original'):
        validate_config(config)
        if c_policy not in C_POLICIES:
            raise ValueError('Unknown C routing policy')
        if uid not in self.items:
            raise ValueError('UID not bound to this handoff')
        validate_export(self.root, list(self.items.values()), self.bundle)
        item = copy.deepcopy(self.items[uid])
        row = self.bundle['evidence'][uid]
        effective = copy.deepcopy(config)
        math_route = c_policy == 'math_no_factual_constraints' and item.get('category') == 'math_logic'
        if math_route:
            effective['anti_hallucination'] = False
            effective['retrieval'] = False
        evidence = copy.deepcopy(row) if effective['retrieval'] else None
        result = a_answer(item, effective, generate, evidence)
        injected = []
        if effective['retrieval']:
            for hit in row['chunks']:
                if all(any(f"[{hit['source_id']}] {hit['text']}" in message['content']
                           for message in call['messages']) for call in result['calls']):
                    injected.append(hit['chunk_id'])
        expected = [h['chunk_id'] for h in row['chunks']] if effective['retrieval'] else []
        verified = bool(result['calls']) and injected == expected
        result['c_handoff'] = {'request_sha256': request_hash(item),
                               'corpus_sha256': self.bundle['manifest']['corpus_sha256'],
                               'profile_sha256': self.bundle['manifest']['profile_sha256'],
                               'consumer_sha256': self.bundle['manifest']['consumer_sha256'],
                               'retrieval_status': 'math_constraints_bypass' if math_route else row['retrieval_status'] if effective['retrieval'] else 'disabled',
                               'c_policy': c_policy,
                               'effective_factual_constraints': effective['anti_hallucination'],
                               'effective_retrieval': effective['retrieval'],
                               'fairness_unchanged': effective['fairness'] == config['fairness'],
                               'injected_chunk_ids': injected, 'evidence_injection_verified': verified,
                               'semantic_support_verified': False, 'independent_human_review': False}
        # Keep all actual calls even if the consumer failed to use the supplied evidence.
        result['status'] = 'ok' if verified else 'error'
        if not verified:
            result['error'] = 'No generation calls or evidence missing from an actual generation request'
        return result
