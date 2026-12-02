"""Synthetic decoder and installer checks. Requires only the Python standard library."""

import importlib.util
from pathlib import Path
import sys
from types import ModuleType
import unittest


ROOT = Path(__file__).parent
BASE = "sglang.srt.constrained.base_grammar_backend"
TOKENIZER = "sglang.srt.parser.inkling_tokenizer"


class TestBaseGrammarObject:
    def __init__(self):
        self.current_token = None
        self.grammar_stats = None


def load_overlay():
    fallback_base = ModuleType(BASE)
    fallback_base.BaseGrammarObject = TestBaseGrammarObject
    tokenizer = ModuleType(TOKENIZER)
    keys = {
        "MESSAGE_MODEL": 200001,
        "CONTENT_TEXT": 200004,
        "CONTENT_MODEL_END_SAMPLING": 200006,
        "CONTENT_THINKING": 200008,
        "END_MESSAGE": 200010,
        "CONTENT_INVOKE_TOOL_JSON": 200049,
        "CONTENT_INVOKE_TOOL_TEXT": 200057,
    }
    tokenizer.INKLING_SPECIAL_TOKEN_IDS = {}
    for name, idx in keys.items():
        item = f"<|{name.lower()}|>"
        setattr(tokenizer, name, item)
        tokenizer.INKLING_SPECIAL_TOKEN_IDS[item] = idx
    sys.modules[BASE] = fallback_base
    sys.modules[TOKENIZER] = tokenizer
    spec = importlib.util.spec_from_file_location("overlay", ROOT / "inkling_thinking_budget.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, keys


overlay, keys = load_overlay()
Model = keys["MESSAGE_MODEL"]
Think = keys["CONTENT_THINKING"]
End = keys["END_MESSAGE"]
Text = keys["CONTENT_TEXT"]
Tool = keys["CONTENT_INVOKE_TOOL_JSON"]
ModelEnd = keys["CONTENT_MODEL_END_SAMPLING"]


class Row(list):
    def count_nonzero(self):
        return sum(bool(word) for word in self)


class Mask(list):
    def __getitem__(self, key):
        if isinstance(key, tuple):
            row, word = key
            return super().__getitem__(row)[word]
        return super().__getitem__(key)


class Backend:
    @staticmethod
    def set_token_filter(mask, ids, idx, is_allowed=True, reset_vocab_mask=True):
        row = mask[idx]
        if reset_vocab_mask:
            row[:] = [0 if is_allowed else -1] * len(row)
        for token in ids:
            word, bit = divmod(token, 32)
            if is_allowed:
                row[word] |= 1 << bit
            else:
                row[word] &= ~(1 << bit)


class Inner(TestBaseGrammarObject):
    def __init__(self, allowed):
        super().__init__()
        self.allowed = allowed
        self.seen = []

    def accept_token(self, token):
        self.seen.append(token)

    def fill_vocab_mask(self, mask, idx):
        Backend.set_token_filter(mask, self.allowed, idx)

    def rollback(self, k):
        del self.seen[-k:]

    def is_terminated(self):
        return self.seen[-1:] == [ModelEnd]


class BudgetTests(unittest.TestCase):
    def budget(self, cap, inner=None, **kwargs):
        return overlay.InklingThinkingBudgetGrammar(Backend(), inner, cap, **kwargs)

    def accept(self, grammar, *tokens):
        for token in tokens:
            grammar.accept_token(token)

    def mask(self, grammar, candidates):
        mask = Mask([Row([-1] * 6300)])
        grammar.fill_vocab_mask(mask, 0)
        return {tok for tok in candidates if mask[0, tok // 32] & (1 << (tok % 32))}

    def test_exact_budget_includes_header_and_end_and_keeps_answer(self):
        grammar = self.budget(5)
        self.accept(grammar, Model, Think, 1, 2)
        self.assertEqual(self.mask(grammar, (1, End, Text)), {End})
        self.accept(grammar, End, Model)
        self.assertEqual(grammar.spent, 5)
        self.assertEqual(self.mask(grammar, (1, End, Think, Text, Tool)), {1, End, Text, Tool})
        self.accept(grammar, Text, *([1] * 40), End)
        self.assertEqual(grammar.spent, 5)

    def test_cumulative_short_blocks_and_named_model_header(self):
        grammar = self.budget(10)
        self.accept(grammar, Model, 17, Think, 1, End, Model, Think, 2, 3, End)
        self.assertEqual(grammar.spent, 10)
        self.assertEqual(self.mask(grammar, (Think, Tool)), {Tool})

    def test_headerless_and_visible_markers_are_capped(self):
        grammar = self.budget(4)
        self.accept(grammar, 65, Think, 1, 2, End, Model, Text, 65)
        self.assertEqual(grammar.spent, 4)
        self.assertEqual(self.mask(grammar, (Think, Tool)), {Tool})
        with self.assertRaises(ValueError):
            grammar.accept_token(Think)

    def test_headerless_and_named_tools_keep_their_payload(self):
        for prefix in ((Tool,), (Model, 44, Tool)):
            inner = Inner((1, End, Text, Think, Tool))
            grammar = self.budget(0, inner)
            self.accept(grammar, *prefix, 1)
            self.assertEqual(self.mask(grammar, (1, 2, End, Think)), {1, End, Think})
            self.accept(grammar, Think, 1, End, Model, Text, 1, End, ModelEnd)
            self.assertEqual(inner.seen, list(prefix) + [1, Think, 1, End, Model, Text, 1, End, ModelEnd])
            self.assertTrue(grammar.is_terminated())
            self.assertEqual(grammar.spent, 0)

    def test_scope_continuation_and_conflicting_constraints(self):
        grammar = self.budget(0, Inner((Think,)), continues_answer=True)
        self.assertEqual(self.mask(grammar, (1, Think)), {Think})
        with self.assertRaises(ValueError):
            grammar.accept_token(Think)
        grammar = self.budget(4, Inner((1,)))
        self.accept(grammar, Model, Think, 1)
        self.assertEqual(self.mask(grammar, (1, End)), {1})
        with self.assertRaises(ValueError):
            grammar.accept_token(1)

    def test_rollback_reopens_a_slot_without_losing_underlying_state(self):
        inner = Inner((1, End))
        grammar = self.budget(4, inner)
        self.accept(grammar, Model, Think, 1, End)
        grammar.rollback(2)
        self.assertEqual(grammar.current_token, Think)
        self.assertEqual(inner.seen, [Model, Think])
        self.assertEqual(self.mask(grammar, (1, End)), {1, End})
        self.accept(grammar, End)
        self.assertEqual(grammar.spent, 3)


if __name__ == "__main__":
    unittest.main()
