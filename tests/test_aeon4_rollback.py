"""Exercise the deployment shell in a disposable HOME with fake device and network commands."""

import pathlib
import subprocess
import tempfile
import unittest

PROFILE = (
    pathlib.Path(__file__).resolve().parents[1]
    / "profile/aeon4-35b-a3b-liberated-nvfp4"
)
old = "a" * 32
script = r"""#!/bin/bash
set -eu
cmd=${0##*/}
case $cmd in
  gb10_lifecycle.sh) echo "$*" >> "$HOME/life"; if [[ $1 == stop ]]; then printf inactive >"$HOME/unit"; if [[ -e "$HOME/id" ]]; then mv "$HOME/id" "$HOME/prior"; fi; if [[ "$MODE" == stop-error && $(wc -l < "$HOME/life") == 1 ]];then exit 16;fi; else printf active >"$HOME/unit"; printf %032x "$(wc -l <"$HOME/life")" >"$HOME/id"; printf %064d 3 >"$HOME/.local/state/gb10-vllm-cids/vllm-aeon-ultimate-uncensored-nvfp4.cid"
    if [[ $(wc -l < "$HOME/life") == 2 ]]; then
        if [[ "$MODE" == start-error || "$MODE" == foreign-start ]]; then exit 17;fi
        if [[ "$MODE" == read-error ]];then touch "$HOME/reject-read";fi
    fi
    fi;;
  systemctl)
    if [[ $2 == restart && $3 == inkling* && -f "$HOME/reclaim" ]]; then printf %032x 99 >"$HOME/id"; fi
    if [[ $2 == restart && $3 == inkling* && $MODE == gate-read-error ]]; then touch "$HOME/bridge-read"; fi
    if [[ $2 == show ]]; then
      case $* in
        *" -p Restart "*) if compgen -G "$HOME/run/systemd/user/vllm-aeon-ultimate-uncensored-nvfp4.service.d/*trial.conf" >/dev/null; then echo no; else echo on-failure; fi;;
        *DropInPaths*) find "$HOME" -name '9[568]-*conf';;
        *InvocationID*)
          if [[ $3 == inkling* && -e "$HOME/bridge-read" ]]; then rm "$HOME/bridge-read";exit 19;fi
          if [[ $3 == vllm-aeon* ]]; then
          if [[ -f "$HOME/reject-read" ]];then rm "$HOME/reject-read";exit 18;fi
           if [[ "$MODE" == tune && -s "$HOME/prior" && -s "$HOME/id" ]]; then cat "$HOME/prior";rm "$HOME/prior";else cat "$HOME/id" || :;fi; else echo 123; fi;;
        *ActiveState*) cat "$HOME/unit";;
      esac
    fi;;
  sleep|ss) :;;
  sha256sum) if [[ $* != *release.sha256* && $* != *SHA256SUMS.txt* ]]; then cat >/dev/null;fi;;
  awk) if [[ ${!#} != /proc/meminfo ]]; then exec /usr/bin/awk "$@"; fi;;
  uname) echo aarch64;;
  df) echo 200000000000;;
  docker)
    case $1 in
      image) if [[ $* == *b6fefb13* ]]; then echo 'sha256:d3ea3824e6c9cb9dcf12d30bf10da8fc698f4ec904c16548c4c9a1dc62e4a7d7 linux arm64';elif [[ $3 == --platform ]];then echo 'sha256:8b8903bce6ce324a2031c9d8d6b7feb66f5acea10c6e0ce8e5b46fdec44a2344 linux arm64';else echo 'sha256:63a160daa7b2c7eac713d2097c6d84d52d4ccf9a935788acdd610a563d39d286 linux arm64';fi;;
      create) printf %064d 1;;
      cp) if [[ "$MODE" == bad-protocol ]];then echo original >"$3";else printf 'RESPONSES_TOOL_ADAPTER = object()\nthinking_token_budget: ThinkingTokenBudget\nthinking_token_budget=self.thinking_token_budget\n' >"$3";fi;;
      rm|ps) :;;
    esac;;
  curl)
    case $* in
      */metrics) printf 'llm_guard_proxy_generation_active 0\nllm_guard_proxy_generation_queued 0\n';;
      */v1/models) echo '{"object":"list","data":[{"id":"nokeepai/Qwen4-35B-A3B-Unbound"},{"id":"AEON-7/AEON4-35B-A3B-LIBERATED-NVFP4"},{"id":"qwen-27b-latest-raw"}]}';;
      */chat/completions)
        for arg in "$@"; do
          if [[ "$arg" == */gate.reply ]]; then echo '{"error":{"code":"maintenance"}}' >"$arg";fi
        done
        echo 423;;
    esac;;
  python3)
    case $* in
      *--aeon4*--await-container*) if [[ "$MODE" == foreign-start ]];then exit 19;fi;;
      *patch_responses*) [[ $UPGRADE == 0 ]] || exit 32; echo patched > "${!#}";;
      *verify_artifacts*) if [[ "$MODE" == bad-snapshot ]]; then exit 8; fi; echo '{"ok":true,"files":34,"shards":15}';;
      *accept.py\ pool) echo '{"pool_tokens":1500000,"block_size":256}';;
      *accept.py\ public)
        ! compgen -G "$HOME/.config/systemd/user/*/$((95+UPGRADE))-*conf" >/dev/null || exit 20
        if [[ "$MODE" == late-collision ]]; then
          echo external >"$HOME/.config/systemd/user/inkling-text-compat.service.d/96-aeon4-v035.conf"
        fi
        if [[ "$MODE" == public-drift ]]; then printf %032x 99 >"$HOME/id"; exit 14;fi
        if [[ "$MODE" == rollback-drift ]]; then touch "$HOME/reclaim"; exit 15;fi
        if [[ "$MODE" == public-fail ]]; then exit 12; fi
        if [[ "$MODE" == public-crash ]]; then echo failed >"$HOME/unit";rm "$HOME/.local/state/gb10-vllm-cids/"*.cid; exit 13; fi;;
      *qualify.drained*) if grep -q failed "$HOME/unit";then exit 1;fi;;
      *trial.py|*trial.py\ --engine-upgrade)
        if [[ $UPGRADE == 1 ]];then [[ $* == *--engine-upgrade* ]] || exit 31;fi
        if [[ "$MODE" == drift ]]; then printf %032x 99 >"$HOME/id"; exit 10;fi
        if [[ "$MODE" == trial-fail ]];then exit 11;fi
        ok=true
        if [[ "$MODE" == tune && $PWD == *probe-1 ]]; then ok=false;fi
        if [[ $UPGRADE == 1 ]];then
          echo '{"accepted":'$ok',"long":false,"tested_context":262144}' >plateau.json
        else
          echo '{"accepted":'$ok',"long":true}' >plateau.json
        fi;;
      *tune.py*) if [[ "$MODE" == resume* ]];then echo 42144366592;else echo 38654705664;fi;;
    esac;;
  *) exit 99;;
esac
"""


def run(mode, exp, calls, upgrade=False):
    with tempfile.TemporaryDirectory() as t:
        home = pathlib.Path(t)

        def write(name, data="test"):
            path = home / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(data)
            path.chmod(0o700)
            return path

        (home / "run").mkdir()
        (home / ".local/state/gb10-vllm-cids").mkdir(parents=True)

        write("id", old)
        write("unit", "active")
        write("life", "")
        write("bin/script", script)
        for cmd in [
            "systemctl",
            "ss",
            "sleep",
            "awk",
            "sha256sum",
            "uname",
            "df",
            "docker",
            "curl",
            "python3",
        ]:
            (home / "bin" / cmd).symlink_to("script")
        write(".local/bin/gb10_lifecycle.sh", script)
        for f in [
            "gb10_thermal.py",
            "llm_guard_proxy_publish_cgroup_registration.sh",
            "gb10_verify_vllm_no_swap.sh",
        ]:
            write(".local/bin/" + f)
        write(".local/lib/inkling-tensorfold/gb10_service_ready.sh")
        for f in ["vllm-aeon-ultimate-uncensored-nvfp4", "inkling-text-compat"]:
            write(
                f".config/systemd/user/{f}.service.d/90-qwen4.conf",
                "ExecStart=previous",
            )
        write(
            ".local/bin/gb10_verify_vllm_no_swap.sh",
            "EXPECTED_CORE_SHA256=301835cd8b46acc4a51c50ed604af9142065758292e49ba4851460a3cc3b1d48",
        )
        names = [f"model-{i:05}-of-00011.safetensors" for i in range(1, 12)] + [
            "config.json",
            "tokenization_qwen4.py",
            "tiktoken.model",
            "encoding_qwen4.py",
            "configuration.json",
            "model.safetensors.index.json",
            "tokenizer_config.json",
        ]
        for name in names:
            write("models/hf/Qwen4-35B-A3B-Unbound-NVFP4-2925ce097da1/" + name)
        subprocess.run([PROFILE / "stage.sh", home / "release"], check=True)
        # Only explicitly linked filesystem tools are available to the wrapper.
        for name in [
            "dirname",
            "mktemp",
            "install",
            "ln",
            "mv",
            "cp",
            "rm",
            "mkdir",
            "find",
            "tee",
            "tail",
            "cmp",
            "sed",
            "grep",
            "flock",
            "jq",
            "date",
            "touch",
            "cat",
            "wc",
            "sort",
        ]:
            (home / "bin" / name).symlink_to("/usr/bin/" + name)
        flags = []
        state = ".local/state/gb10-aeon4-20261214"
        rollback_files = []
        if upgrade:
            flags.append("--upgrade-035")
            state = ".local/state/gb10-aeon4-upgrade-20261216"
            (home / ".cache/gb10-aeon4-ple-143463c67b3b").mkdir(parents=True)
            for name in ("inkling-text-compat", "vllm-aeon-ultimate-uncensored-nvfp4"):
                rollback_files.append(
                    write(
                        f".config/systemd/user/{name}.service.d/95-aeon4.conf",
                        "ExecStart=old-aeon",
                    )
                )
            for name in ("verify_scope.py", "inkling_bridge.py", "responses.py"):
                source = home / "release" / name
                rollback_files.append(
                    write(
                        ".local/lib/aeon4-liberated/" + name,
                        source.read_text()
                        if name != "responses.py"
                        else "only old engine",
                    )
                )
            write(
                ".local/bin/gb10_thermal.py",
                (home / "release/gb10_thermal.py").read_text(),
            )
            if mode.startswith("resume"):
                flags.append("--resume-from-38")
                root = state + "/cutover.abcdefgh"
                write(state + "/latest-cutover", str(home / root))
                write(root + "/text.before", "ExecStart=old-aeon")
                write(root + "/bridge.before.conf", "ExecStart=old-aeon")
                write(root + "/rollback.ok")
                write(root + "/probe-1/cid", "e" * 64)
                seed = ".cache/gb10-aeon4-jit-035-b6fefb13"
                write(seed + "/cid", "e" * 64 + "\n" if mode == "resume" else "b" * 64)
                write(seed + "/files.sha256")
                template = (home / "release/96-aeon4-v035.conf.in").read_text()
                write(root + "/probe-2/candidate.conf", template.replace("@KV_BYTES@", "40802189312"))
                write(root + "/probe-2/memory.tsv", "12 startup 8100000 56000 56000")
                write(root + "/probe-2/post.json", '{"ok":true,"context":1048576,"prefix_caching":true}')
                write(root + "/probe-2/plateau.json", '{"accepted":false,"long":false,"tested_context":262144,"min_kib":8500000}')
            if mode == "collision":
                write(
                    ".config/systemd/user/inkling-text-compat.service.d/96-aeon4-v035.conf",
                    "external",
                )
        snapshot = {
            f: f.read_bytes()
            for f in rollback_files + [home / ".local/bin/gb10_thermal.py"]
        }
        p = subprocess.run(
            ["/bin/bash", "-ex", "./cutover.sh", *flags, "--deploy"],
            check=False,
            cwd=home / "release",
            env={
                "HOME": t,
                "MODE": mode,
                "UPGRADE": str(int(upgrade)),
                "XDG_RUNTIME_DIR": t + "/run",
                "PATH": t + "/bin",
            },
            capture_output=True,
            timeout=30,
        )
        actual = [l.split()[0] for l in (home / "life").read_text().splitlines()]
        found = list(home.glob(state + "/cutover.*/" + exp))
        good = (
            (p.returncode == 0) == (exp == "deploy.ok")
            and (bool(found) if mode != "bad-snapshot" else p.returncode == 8)
            and actual == calls
        )
        if upgrade:
            if mode == "collision":
                conflict = (
                    home
                    / ".config/systemd/user/inkling-text-compat.service.d/96-aeon4-v035.conf"
                )
                good = (
                    p.returncode != 0
                    and actual == []
                    and conflict.read_text() == "external"
                    and not found
                    and not list(home.glob(state + "/cutover.*"))
                )
            elif mode == "resume-bad":
                good = p.returncode != 0 and actual == [] and not found
            elif mode == "resume":
                good = good and "kv_bytes=42144366592" in p.stdout.decode()
            elif mode == "late-collision":
                conflict = home / ".config/systemd/user/inkling-text-compat.service.d/96-aeon4-v035.conf"
                good = good and conflict.read_text().strip() == "external"
            elif mode == "bad-protocol":
                good = (
                    p.returncode != 0
                    and actual == []
                    and not found
                    and not list(home.glob(state + "/cutover.*"))
                )
            elif exp != "rollback.deferred":
                deployed = list(home.glob(".config/systemd/user/*/96-aeon4-v035.conf"))
                good = good and len(deployed) == (2 if exp == "deploy.ok" else 0)
                good = good and not list(home.glob("run/systemd/user/*/9[89]-*"))
            good = good and all(
                path.read_bytes() == data for path, data in snapshot.items()
            )
        elif mode in ["public-crash", "public-fail", "trial-fail"]:
            good = (
                good
                and not list(home.glob(".config/systemd/user/*/95-*"))
                and (home / ".local/bin/gb10_thermal.py").read_text() == "test"
            )
        if mode in ("public-drift", "rollback-drift"):
            good = good and not list(home.glob("run/systemd/user/*/97-*"))
        if not good:
            raise AssertionError((mode, p.returncode, actual, found, p.stderr[-1200:]))


class Lifecycle(unittest.TestCase):
    def test_engine_upgrade_keeps_original_pair(self):
        for mode, evidence, starts in (
            ("success", "deploy.ok", 1),
            ("tune", "deploy.ok", 2),
            ("resume", "deploy.ok", 1),
            ("resume-bad", "deploy.ok", 0),
            ("collision", "deploy.ok", 0),
            ("late-collision", "rollback.deferred", 1),
            ("bad-protocol", "deploy.ok", 0),
            ("trial-fail", "rollback.ok", 2),
            ("public-fail", "rollback.ok", 2),
            ("public-crash", "rollback.ok", 2),
            ("foreign-start", "rollback.deferred", 1),
        ):
            with self.subTest(mode=mode):
                run(mode, evidence, ["stop", "start"] * starts, upgrade=True)

    def test_deploy_or_restore(self):
        for m, e, n in [
            ("success", "deploy.ok", 1),
            ("trial-fail", "rollback.ok", 2),
            ("public-fail", "rollback.ok", 2),
            ("public-crash", "rollback.ok", 2),
            ("drift", "rollback.deferred", 1),
            ("tune", "deploy.ok", 2),
            ("bad-snapshot", "none", 0),
            ("public-drift", "rollback.deferred", 1),
            ("rollback-drift", "rollback.deferred", 1),
            ("stop-error", "rollback.ok", 2),
            ("start-error", "rollback.ok", 2),
            ("foreign-start", "rollback.deferred", 1),
            ("read-error", "deploy.ok", 1),
            ("gate-read-error", "deploy.ok", 1),
        ]:
            with self.subTest(mode=m):
                run(
                    m,
                    e,
                    ["stop", "stop", "start"]
                    if m == "stop-error"
                    else ["stop", "start"] * n,
                )
