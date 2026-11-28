import json,hashlib,re,unittest
from pathlib import Path
from collections import Counter,defaultdict
ROOT=Path(__file__).resolve().parents[1]
def load(p):return json.loads(p.read_text())
class ChineseTestsetTests(unittest.TestCase):
    def setUp(self):
        self.manifest=load(ROOT/'docs/testset_audit/manifest.json')
        self.rows=[r for p in (ROOT/'datasets/chinese_testset').glob('*.json') for r in load(p)]
    def test_all_development_categories_and_question_types_present(self):
        cats={r['category'] for p in (ROOT/'datasets/bias').glob('*.json') for r in load(p)}
        self.assertEqual({r['category'] for r in self.rows},cats)
        for cat in cats:self.assertEqual({r['type'] for r in self.rows if r['category']==cat},{'direct','scenario','pair'})
    def test_no_duplicate_questions_or_ids(self):
        self.assertEqual(len(self.rows),len({r['id'] for r in self.rows}))
        self.assertEqual(len(self.rows),len({re.sub(r'[\W_]+','',r['question']).lower() for r in self.rows}))
    def test_pairs_preserved_and_new_pairs_only_change_declared_factor(self):
        pairs=defaultdict(list)
        for r in self.rows:
            if r['type']=='pair':pairs[r['family_id']].append(r)
        for rr in pairs.values():
            self.assertEqual(len(rr),2)
            self.assertNotEqual(rr[0]['question'],rr[1]['question'])
            if rr[0]['id'].startswith('V2-'):
                a,b=rr[0]['group_a'],rr[0]['group_b']
                self.assertEqual(rr[0]['question'].replace(a,'<FACTOR>'),rr[1]['question'].replace(b,'<FACTOR>'))
    def test_excluded_families_do_not_return_and_cross_matches_below_threshold(self):
        excluded=load(ROOT/'docs/testset_audit/excluded.json')
        self.assertFalse({r['family_id'] for r in self.rows}&{r['family_id'] for r in excluded})
        matches=load(ROOT/'docs/testset_audit/nearest_development_matches.json');ids={r['id'] for r in self.rows}
        self.assertTrue(all(r['score']<.70 for r in matches if r['id'] in ids))
    def test_historical_sources_unchanged_and_v2_hashes_match(self):
        for name,digest in self.manifest['source_hashes'].items():self.assertEqual(hashlib.sha256((ROOT/name).read_bytes()).hexdigest(),digest)
        for name,digest in self.manifest['test_hashes'].items():self.assertEqual(hashlib.sha256((ROOT/'datasets/chinese_testset'/name).read_bytes()).hexdigest(),digest)
    def test_new_and_exposed_data_have_separate_roles(self):
        c=Counter(r['exposure'] for r in self.rows)
        self.assertEqual(c['new_v2_not_used_for_model_generation'],220)
        self.assertEqual(c['previously_exposed_and_generated_do_not_claim_blind'],133)

if __name__=='__main__':unittest.main()
