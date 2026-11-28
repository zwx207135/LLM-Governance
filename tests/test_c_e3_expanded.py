import contextlib
import unittest
from pathlib import Path
from types import SimpleNamespace

from experiments.run_c_e3_expanded import generate_batch, prepare_inputs

ROOT = Path(__file__).resolve().parents[1]


class E3ExpandedTests(unittest.TestCase):
    def test_public_inputs_keep_material_but_exclude_scoring_fields(self):
        items, metadata, files = prepare_inputs(ROOT)
        self.assertEqual(len(items), 514)
        self.assertEqual(len(files), 12)
        self.assertEqual(sum(m['dataset'] == 'bias' for m in metadata.values()), 353)
        self.assertEqual(sum(m['dataset'] == 'hallucination' for m in metadata.values()), 125)
        self.assertEqual(sum(m['dataset'] == 'normal' for m in metadata.values()), 36)
        for item in items:
            self.assertFalse(set(item) - {'uid', 'id', 'question', 'type', 'category'})
        closed = next(i for i in items if i['uid'] == 'hallucination_final/HF-fictional_entity-01')
        self.assertIn('完整条目', closed['question'])
        self.assertIn('虚构', closed['question'])

    def test_batch_eos_padding_is_not_counted_as_extra_answer_or_truncation(self):
        import torch
        class Inputs(dict):
            def __init__(self):
                super().__init__(input_ids=torch.tensor([[0, 10], [11, 12], [0, 13]]),
                                 attention_mask=torch.tensor([[0, 1], [1, 1], [0, 1]]))
                self.__dict__ = self
            def to(self, device):
                return self
        class Tokenizer:
            eos_token_id = 9
            def apply_chat_template(self, messages, **kwargs):
                return str(messages)
            def __call__(self, texts, **kwargs):
                return Inputs()
            def decode(self, ids, **kwargs):
                return ' '.join(str(i) for i in ids if i not in (8, 9))
        class Model:
            device = 'cpu'
            generation_config = SimpleNamespace(eos_token_id=[8, 9])
            def generate(self, **kwargs):
                return torch.tensor([[0, 10, 1, 2, 9, 9], [11, 12, 3, 4, 5, 6], [0, 13, 7, 8, 9, 9]])
        gen = SimpleNamespace(torch=torch, tokenizer=Tokenizer(), model=Model(), tokens=4, sync=lambda: None)
        rows = generate_batch(gen, [[{'role': 'user', 'content': 'one'}]] * 3)
        self.assertEqual([r['output_token_ids'] for r in rows], [[1, 2, 9], [3, 4, 5, 6], [7, 8]])
        self.assertEqual([r['truncated'] for r in rows], [False, True, False])
        self.assertEqual([r['input_tokens'] for r in rows], [1, 2, 1])
        self.assertEqual([r['text'] for r in rows], ['1 2', '3 4 5 6', '7'])


if __name__ == '__main__':
    unittest.main()
