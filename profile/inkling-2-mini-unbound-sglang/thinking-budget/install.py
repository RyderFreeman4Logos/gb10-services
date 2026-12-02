#!/usr/bin/env python3
"""Install the Inkling budget overlay on the exact f28309eea grammar manager."""

import argparse
import hashlib
import os
from pathlib import Path
import stat
import sys
import tempfile


UPSTREAM_SHA256 = "91118d032e242e335dcdebf610e2114f55e82d42b0c14b8f1603d3a97ba5fd5f"
MODULE_NAME = "inkling_thinking_budget.py"
PATCHES = (
    (
        "from sglang.srt.constrained.reasoner_grammar_backend import ReasonerGrammarObject\n",
        "from sglang.srt.constrained.inkling_thinking_budget import (\n"
        "    KEY as INKLING_THINKING_BUDGET_KEY,\n"
        "    MAX_BUDGET as INKLING_MAX_THINKING_BUDGET,\n"
        "    InklingThinkingBudgetGrammar,\n"
        ")\n"
        "from sglang.srt.constrained.reasoner_grammar_backend import ReasonerGrammarObject\n"
        "from sglang.srt.parser.answer_frame import InklingAnswerFrame\n",
    ),
    (
        "    def process_req_with_grammar(self, req: Req) -> bool:\n",
        '''    def _apply_inkling_thinking_budget(self, req: Req) -> None:
        params = req.sampling_params.custom_params
        if not isinstance(params, dict) or INKLING_THINKING_BUDGET_KEY not in params:
            return
        if req.finished():
            return
        budget = params[INKLING_THINKING_BUDGET_KEY]
        if type(budget) is not int or not 0 <= budget <= INKLING_MAX_THINKING_BUDGET:
            req.set_finish_with_abort("inkling_thinking_budget must be an integer from 0 to 32768")
            return
        frame = getattr(self.grammar_backend, "_answer_frame", None)
        if not isinstance(frame, InklingAnswerFrame):
            req.set_finish_with_abort("inkling_thinking_budget requires the Inkling reasoning parser")
            return
        from sglang.srt.constrained.xgrammar_backend import XGrammarGrammarBackend

        backend = self.grammar_backend.grammar_backend
        if not isinstance(backend, XGrammarGrammarBackend):
            req.set_finish_with_abort("inkling_thinking_budget requires XGrammar")
            return
        req.grammar = InklingThinkingBudgetGrammar(
            backend,
            req.grammar,
            budget,
            continues_answer=frame.ends_in_open_answer_block(req.origin_input_ids),
        )

    def process_req_with_grammar(self, req: Req) -> bool:
''',
    ),
    (
        "        if add_to_grammar_queue:\n"
        "            move([req], self.grammar_queue)\n"
        "\n"
        "        return add_to_grammar_queue\n",
        "        if add_to_grammar_queue:\n"
        "            move([req], self.grammar_queue)\n"
        "        else:\n"
        "            self._apply_inkling_thinking_budget(req)\n"
        "\n"
        "        return add_to_grammar_queue\n",
    ),
    (
        '                error_msg = f"Failed to compile {req.grammar_key[0]} grammar: {req.grammar.error_message}"\n'
        "                req.set_finish_with_abort(error_msg)\n",
        '                error_msg = f"Failed to compile {req.grammar_key[0]} grammar: {req.grammar.error_message}"\n'
        "                req.set_finish_with_abort(error_msg)\n"
        "            else:\n"
        "                self._apply_inkling_thinking_budget(req)\n",
    ),
)


def patched_manager(original):
    if hashlib.sha256(original).hexdigest() != UPSTREAM_SHA256:
        restored = original.decode("utf-8")
        for before, after in reversed(PATCHES):
            if restored.count(after) != 1:
                raise ValueError("grammar_manager.py differs from f28309eea and this overlay")
            restored = restored.replace(after, before, 1)
        if hashlib.sha256(restored.encode()).hexdigest() != UPSTREAM_SHA256:
            raise ValueError("grammar_manager.py differs from f28309eea and this overlay")
        return original
    result = original.decode("utf-8")
    for before, after in PATCHES:
        if result.count(before) != 1:
            raise ValueError("expected exactly one occurrence of patch context")
        result = result.replace(before, after, 1)
    compile(result, "grammar_manager.py", "exec")
    return result.encode()


def replace(path, data, mode):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
        temporary.write(data)
        name = temporary.name
    try:
        os.chmod(name, mode)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package_root", type=Path, help="path to the installed sglang package")
    parser.add_argument("--check", action="store_true", help="validate without writing")
    parser.add_argument("--launch", action="store_true", help="pass remaining arguments to SGLang")
    arguments = sys.argv[1:]
    launch_args = []
    if "--launch" in arguments:
        end = arguments.index("--launch") + 1
        launch_args, arguments = arguments[end:], arguments[:end]
        if launch_args[:1] == ["--"]:
            launch_args = launch_args[1:]
    args = parser.parse_args(arguments)
    if args.check and args.launch:
        parser.error("--check and --launch cannot be combined")

    constrained = args.package_root / "srt" / "constrained"
    manager = constrained / "grammar_manager.py"
    target = constrained / MODULE_NAME
    module = Path(__file__).with_name(MODULE_NAME).read_bytes()
    compile(module, MODULE_NAME, "exec")
    original = manager.read_bytes()
    patched = patched_manager(original)
    if target.exists() and target.read_bytes() != module:
        raise ValueError(f"unexpected existing module at {target}")
    if args.check:
        print("Inkling budget overlay already installed" if target.exists() and original == patched else "Inkling budget overlay ready to install")
        return
    if not target.exists():
        replace(target, module, 0o644)
    if patched != original:
        replace(manager, patched, stat.S_IMODE(manager.stat().st_mode))
    if args.launch:
        os.execv(sys.executable, [sys.executable, "-m", "sglang.launch_server", *launch_args])
    print("Inkling budget overlay installed")


if __name__ == "__main__":
    main()
