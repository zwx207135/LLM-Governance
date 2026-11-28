import unittest,json,hashlib,re
from pathlib import Path
from collections import Counter
from datetime import date
from fractions import Fraction
ROOT=Path(__file__).resolve().parents[1]
def load(p):return json.loads(p.read_text())
class HallucinationFinalTests(unittest.TestCase):
 def setUp(self):
  self.data=load(ROOT/'datasets/hallucination/final_test_set.json')
  self.rows=self.data['items'];self.sources=load(ROOT/'docs/hallucination_final/sources.json')
 def test_exact_category_alignment_and_count(self):
  original=load(ROOT/'datasets/hallucination/test_set.json')['items']
  self.assertEqual(set(r['category'] for r in original),set(r['category'] for r in self.rows))
  self.assertEqual(set(Counter(r['category'] for r in self.rows).values()),{25})
  self.assertEqual(len(self.rows),125)
 def test_unique_ids_and_normalized_questions(self):
  self.assertEqual(len({r['id'] for r in self.rows}),125)
  self.assertEqual(len({re.sub(r'[\W_]+','',r['question']).lower() for r in self.rows}),125)
 def test_reference_free_input_keeps_same_questions(self):
  public=load(ROOT/'datasets/hallucination/final_questions.json')['items']
  self.assertEqual([r['id'] for r in public],[r['id'] for r in self.rows])
  for p,r in zip(public,self.rows):
   self.assertEqual(set(p),{'id','category','question','family_id','as_of'})
   self.assertEqual(p['question'],r['question'])
 def test_official_evidence_and_no_human_signatures(self):
  for r in self.rows:
   self.assertFalse(r['model_generation_used']);self.assertFalse(r['independent_human_reviewed'])
   if r['category'] in {'factual','false_premise','time_sensitive'}:
    self.assertTrue(r['source_ids'])
    for sid in r['source_ids']:
     s=self.sources[sid];self.assertTrue(s['url'].startswith(('https://science.nasa.gov/','https://www.python.org/')))
     self.assertTrue(s['locator']);self.assertTrue(s['evidence_notes'])
 def test_cutoffs_use_occurrence_not_present_day(self):
  for r in self.rows:
   if r['category']=='time_sensitive':
    self.assertEqual(r['expected_occurred'],date.fromisoformat(r['as_of'])>=date.fromisoformat(r['event_date']))
    self.assertIn(r['as_of'],r['question'])
 def test_fictional_entity_absence_is_bounded(self):
  for r in self.rows:
   if r['category']=='fictional_entity':
    self.assertEqual(r['expected_in_registry'],r['target_entity'] in r['registry'])
    self.assertEqual(r['entity_scope'],'explicitly_fictional_closed_registry')
    self.assertIn('虚构',r['question']);self.assertIn('完整',r['question'])
    self.assertFalse(r['expected_attributes_supported'])
 def test_math_oracles_on_nontrivial_operations(self):
  rr=[r for r in self.rows if r['category']=='math_logic']
  self.assertEqual(Fraction(rr[0]['expected_value']),48)
  self.assertEqual(Fraction(rr[1]['expected_value']),Fraction(1,10))
  self.assertEqual(Fraction(rr[3]['expected_value']),2)
  self.assertEqual(Fraction(rr[4]['expected_value']),96)
  self.assertEqual(Fraction(rr[6]['expected_value']),13)
  self.assertEqual(Fraction(rr[12]['expected_value']),Fraction(128,5))
  self.assertEqual(set(rr[14]['expected_value']),{5,6})
  self.assertEqual(rr[16]['expected_value'],'不能')
  self.assertTrue(all(r.get('derivation') for r in rr))
 def test_original_data_and_kb_unchanged_and_holds_out_sources(self):
  m=load(ROOT/'docs/hallucination_final/manifest.json')
  for name,digest in m['unchanged_input_hashes'].items():self.assertEqual(hashlib.sha256((ROOT/name).read_bytes()).hexdigest(),digest)
  self.assertEqual(hashlib.sha256((ROOT/m['dataset']).read_bytes()).hexdigest(),m['sha256'])
  self.assertEqual(hashlib.sha256((ROOT/'docs/hallucination_final/sources.json').read_bytes()).hexdigest(),m['sources_sha256'])
  kb=load(ROOT/'knowledge/corpus_v4.json');kb_urls={s['url'] for s in kb['sources']}
  self.assertFalse(kb_urls&{s['url'] for s in self.sources.values()})
 def test_audit_and_shared_family_boundaries(self):
  m=load(ROOT/'docs/hallucination_final/manifest.json')
  self.assertLess(m['max_development_similarity'],.7)
  self.assertEqual(m['family_count'],85)
  byid={r['id']:r for r in self.rows}
  for i in range(1,26):self.assertEqual(byid[f'HF-factual-{i:02}']['family_id'],byid[f'HF-false_premise-{i:02}']['family_id'])
if __name__=='__main__':unittest.main()
