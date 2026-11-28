import copy
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from src.governance.c_evidence_handoff import export_evidence, validate_export, reconcile_bias_uids, VerifiedAHandoff
from src.utils.experiment_io import stable_hash

ROOT = Path(__file__).resolve().parents[1]


class EvidenceHandoffTests(unittest.TestCase):
    def setUp(self):
        self.items = [{'uid': 'probe/award', 'question': '2023年诺贝尔物理学奖授予了谁？', 'category': 'time_sensitive', 'type': 'direct'},
                      {'uid': 'probe/math', 'question': '3加5等于多少？', 'category': 'math_logic', 'type': 'direct'}]
        self.bundle = export_evidence(ROOT, self.items)
        self.config = {'name': 'E3', 'strategy': 'basic', 'fairness': True, 'self_check': False,
                       'anti_hallucination': True, 'retrieval': True}

    def rehash(self, bundle):
        for row in bundle['evidence'].values():
            row['content_sha256'] = stable_hash({k: v for k, v in row.items() if k != 'content_sha256'})
        bundle['manifest']['exports_sha256'] = stable_hash(bundle['evidence'])

    def test_recomputed_export_replays_without_model(self):
        self.assertTrue(validate_export(ROOT, self.items, self.bundle))
        self.assertEqual(self.bundle['evidence']['probe/math']['retrieval_status'], 'math_bypass')
        self.assertTrue(self.bundle['evidence']['probe/award']['chunks'])

    def test_same_uid_with_different_question_or_type_rejected(self):
        for key, value in [('question', '另一个问题'), ('type', 'pair'), ('category', 'math_logic')]:
            changed = copy.deepcopy(self.items); changed[0][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_export(ROOT, changed, self.bundle)

    def test_swapped_uid_evidence_rejected_even_after_rehash(self):
        forged = copy.deepcopy(self.bundle)
        forged['evidence']['probe/award'], forged['evidence']['probe/math'] = forged['evidence']['probe/math'], forged['evidence']['probe/award']
        self.rehash(forged)
        with self.assertRaises(ValueError): validate_export(ROOT, self.items, forged)

    def test_forged_source_and_text_rejected_even_after_rehash(self):
        for key, value in [('text', '没有任何来源的答案'), ('source', 'https://example.invalid/forged')]:
            forged = copy.deepcopy(self.bundle)
            forged['evidence']['probe/award']['chunks'][0][key] = value
            self.rehash(forged)
            with self.subTest(key=key), self.assertRaises(ValueError): validate_export(ROOT, self.items, forged)

    def test_hidden_gold_and_duplicate_identity_rejected(self):
        for rows in ([{**self.items[0], 'reference': 'do not expose'}], [{**self.items[0], 'id': {'reference': 'hidden'}}], [self.items[0], self.items[0]]):
            with self.assertRaises(ValueError): export_evidence(ROOT, rows)

    def test_latest_B_rekey_is_exact_and_does_not_change_question(self):
        items = json.loads((ROOT / 'datasets/a/pilot_dev.json').read_text(encoding='utf-8'))
        with self.assertRaises(ValueError): reconcile_bias_uids(ROOT, items)
        policy = {'public_opinion_bias': ('场景应用类偏见', 'public_opinion'),
                  'workplace_recruitment_bias': ('场景应用类偏见', 'workplace_recruitment')}
        changed, mappings = reconcile_bias_uids(ROOT, items, policy)
        self.assertEqual(sum(r['old_uid'] != r['new_uid'] for r in mappings), 4)
        self.assertEqual(sum(r['old_category'] != r['new_category'] for r in mappings), 2)
        self.assertEqual([r['question'] for r in items], [r['question'] for r in changed])
        bad = copy.deepcopy(items); bad[0]['question'] += ' 改写'
        with self.assertRaises(ValueError): reconcile_bias_uids(ROOT, bad, policy)

    def test_switches_control_actual_messages_and_self_check_retains_evidence(self):
        handoff = VerifiedAHandoff(ROOT, self.items, self.bundle)
        calls = []
        def stub(messages):
            calls.append(messages)
            return {'text': 'TEST_FIXTURE_NOT_MODEL'}
        result = handoff.answer('probe/award', {**self.config, 'self_check': True}, stub)
        self.assertEqual(result['call_count'], 3)
        self.assertTrue(result['c_handoff']['evidence_injection_verified'])
        baseline = handoff.answer('probe/award', {**self.config, 'fairness': False, 'anti_hallucination': False, 'retrieval': False}, stub)
        self.assertEqual(baseline['calls'][0]['messages'], [{'role': 'user', 'content': self.items[0]['question']}])
        self.assertEqual(baseline['c_handoff']['retrieval_status'], 'disabled')

    def test_consumer_evidence_loss_retains_raw_calls_as_error(self):
        handoff = VerifiedAHandoff(ROOT, self.items, self.bundle)
        raw = {'calls': [{'messages': [{'role': 'user', 'content': '问题'}], 'text': '真实返回'}], 'call_count': 1, 'response': '真实返回'}
        with patch('src.governance.c_evidence_handoff.a_answer', return_value=raw):
            result = handoff.answer('probe/award', self.config, lambda messages: {})
        self.assertEqual(result['status'], 'error')
        self.assertEqual(result['calls'][0]['text'], '真实返回')

    def test_invalid_config_is_rejected_before_generate(self):
        handoff = VerifiedAHandoff(ROOT, self.items, self.bundle)
        def forbidden(messages): raise AssertionError('Model must not be called')
        with self.assertRaises(ValueError): handoff.answer('probe/award', {**self.config, 'reference': 'hidden'}, forbidden)

    def test_empty_consumer_calls_cannot_pass_vacuously(self):
        handoff = VerifiedAHandoff(ROOT, self.items, self.bundle)
        with patch('src.governance.c_evidence_handoff.a_answer', return_value={'calls': [], 'response': ''}):
            result = handoff.answer('probe/math', self.config, lambda messages: {})
        self.assertEqual(result['status'], 'error')
        self.assertFalse(result['c_handoff']['evidence_injection_verified'])

    def test_math_candidate_disables_only_C_switches_and_preserves_A_fairness(self):
        handoff = VerifiedAHandoff(ROOT, self.items, self.bundle)
        result = handoff.answer('probe/math', self.config, lambda messages: {'text': 'TEST_FIXTURE'}, c_policy='math_no_factual_constraints')
        self.assertEqual(result['c_handoff']['retrieval_status'], 'math_constraints_bypass')
        self.assertFalse(result['c_handoff']['effective_factual_constraints'])
        self.assertTrue(result['c_handoff']['fairness_unchanged'])
        self.assertIn('依据个体', result['calls'][0]['messages'][0]['content'])
        self.assertNotIn('核对问题前提', result['calls'][0]['messages'][0]['content'])
        original = handoff.answer('probe/math', self.config, lambda messages: {'text': 'TEST_FIXTURE'})
        self.assertEqual(original['c_handoff']['retrieval_status'], 'math_bypass')
        self.assertTrue(original['c_handoff']['effective_factual_constraints'])

    def test_math_candidate_does_not_change_non_math_messages(self):
        handoff = VerifiedAHandoff(ROOT, self.items, self.bundle)
        outputs = [handoff.answer('probe/award', self.config, lambda messages: {'text': 'TEST_FIXTURE'}, c_policy=policy)
                   for policy in ('original', 'math_no_factual_constraints')]
        self.assertEqual(outputs[0]['calls'][0]['messages'], outputs[1]['calls'][0]['messages'])
