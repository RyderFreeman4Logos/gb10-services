"""Per-request cap on Inkling's generated, typed thinking messages."""

from sglang.srt.constrained.base_grammar_backend import BaseGrammarObject
from sglang.srt.parser.inkling_tokenizer import (
    CONTENT_INVOKE_TOOL_JSON,
    CONTENT_INVOKE_TOOL_TEXT,
    CONTENT_MODEL_END_SAMPLING,
    CONTENT_THINKING,
    END_MESSAGE,
    INKLING_SPECIAL_TOKEN_IDS,
    MESSAGE_MODEL,
)


KEY = "inkling_thinking_budget"
MAX_BUDGET = 32768
MODEL = INKLING_SPECIAL_TOKEN_IDS[MESSAGE_MODEL]
THINK = INKLING_SPECIAL_TOKEN_IDS[CONTENT_THINKING]
END = INKLING_SPECIAL_TOKEN_IDS[END_MESSAGE]
MODEL_END = INKLING_SPECIAL_TOKEN_IDS[CONTENT_MODEL_END_SAMPLING]
TOOL_KINDS = frozenset(
    INKLING_SPECIAL_TOKEN_IDS[kind]
    for kind in (CONTENT_INVOKE_TOOL_JSON, CONTENT_INVOKE_TOOL_TEXT)
)
CONTENT_KINDS = frozenset(
    token_id
    for name, token_id in INKLING_SPECIAL_TOKEN_IDS.items()
    if name.startswith("<|content_")
)
BETWEEN, MODEL_HEADER, THINKING, OTHER, TOOL = range(5)


class InklingThinkingBudgetGrammar(BaseGrammarObject):
    def __init__(self, backend, inner, budget, *, continues_answer=False):
        super().__init__()
        self.backend = backend
        self.inner = inner
        self.budget = budget
        self.continues_answer = continues_answer
        self.phase = OTHER if continues_answer else BETWEEN
        self.spent = 0
        self.header_tokens = 0
        self.history = []
        if inner is not None:
            self.grammar_stats = inner.grammar_stats

    def _must_close(self):
        return self.phase == THINKING and self.spent + 1 >= self.budget

    def _opener_cost(self):
        return self.header_tokens + 1 if self.phase == MODEL_HEADER else 1

    def _must_skip_think(self):
        return self.phase not in (THINKING, TOOL) and (
            self.spent + self._opener_cost() + 1 > self.budget
        )

    def _allows(self, token):
        return not (
            self._must_close() and token != END
            or self._must_skip_think() and token == THINK
        )

    def accept_token(self, token):
        if not self._allows(token):
            raise ValueError("The Inkling thinking budget forbids this token")
        if self.inner is not None:
            self.inner.accept_token(token)
        self.history.append(
            (self.phase, self.spent, self.header_tokens, self.current_token)
        )
        self.current_token = token
        if token == END:
            if self.phase == THINKING:
                self.spent += 1
            self.phase = BETWEEN
        elif self.phase == THINKING:
            self.spent += 1
        elif token == MODEL_END:
            self.phase = BETWEEN
        elif self.phase == TOOL:
            return
        elif token == THINK:
            # The legacy Inkling parser also recognizes headerless thinking markers.
            self.spent += self._opener_cost()
            self.phase = THINKING
        elif token in TOOL_KINDS:
            self.phase = TOOL
        elif self.phase in (BETWEEN, MODEL_HEADER) and token == MODEL:
            self.phase = MODEL_HEADER
            self.header_tokens = 1
        elif self.phase == MODEL_HEADER:
            if token in CONTENT_KINDS:
                self.phase = OTHER
            else:
                self.header_tokens += 1

    def rollback(self, k):
        if not k:
            return
        if self.inner is not None:
            self.inner.rollback(k)
        self.phase, self.spent, self.header_tokens, self.current_token = self.history[-k]
        del self.history[-k:]

    def allocate_vocab_mask(self, vocab_size, batch_size, device):
        return self.backend.allocate_vocab_mask(vocab_size, batch_size, device)

    def move_vocab_mask(self, vocab_mask, device):
        return self.backend.move_vocab_mask(vocab_mask, device)

    def apply_vocab_mask(self, logits, vocab_mask):
        self.backend.apply_vocab_mask(logits, vocab_mask)

    @staticmethod
    def reset_vocab_mask(vocab_mask):
        vocab_mask.fill_(-1)

    def fill_vocab_mask(self, vocab_mask, idx):
        if self.inner is not None:
            self.inner.fill_vocab_mask(vocab_mask, idx)
        if self._must_close():
            word, bit = divmod(END, 32)
            # A conflict is rejected by accept_token, so sampling never sees an empty mask.
            if int(vocab_mask[idx, word]) & (1 << bit):
                self.backend.set_token_filter(vocab_mask, [END], idx)
        elif self._must_skip_think():
            word, bit = divmod(THINK, 32)
            if int(vocab_mask[idx, word]) == 1 << bit and int(
                vocab_mask[idx].count_nonzero()
            ) == 1:
                return
            self.backend.set_token_filter(
                vocab_mask, [THINK], idx, is_allowed=False, reset_vocab_mask=False
            )

    def is_terminated(self):
        return self.inner is not None and self.inner.is_terminated()

    def copy(self):
        return type(self)(
            self.backend,
            self.inner.copy() if self.inner is not None else None,
            self.budget,
            continues_answer=self.continues_answer,
        )
