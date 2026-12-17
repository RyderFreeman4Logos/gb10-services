"""Exercise the deployment shell in a disposable HOME with fake device and network commands."""

import json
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
        *DropInPaths*)
          if [[ $MODE == promotion-fail && -f "$HOME/.config/systemd/user/$3.d/$OVERLAY" ]]; then
            touch "$HOME/promoted"
            exit 21
          fi
          find "$HOME" -name '9[56789]-*conf';;
        *InvocationID*)
          if [[ $3 == inkling* && -e "$HOME/bridge-read" ]]; then rm "$HOME/bridge-read";exit 19;fi
          if [[ $3 == vllm-aeon* ]]; then
          if [[ -f "$HOME/reject-read" ]];then rm "$HOME/reject-read";exit 18;fi
           if [[ "$MODE" == tune && -s "$HOME/prior" && -s "$HOME/id" ]]; then cat "$HOME/prior";rm "$HOME/prior";else cat "$HOME/id" || :;fi; else echo 123; fi;;
        *ActiveState*)
          if [[ $TRIAL_FLAG == --shared-4g && $3 == vllm-aeon* && $(wc -l < "$HOME/life") == 2 && ! -e $HOME/activating ]]; then
            touch "$HOME/activating"
            echo activating
          else
            cat "$HOME/unit"
          fi;;
      esac
    fi;;
  sleep|ss) :;;
  sha256sum)
    if [[ $* != *release.sha256* && $* != *SHA256SUMS.txt* ]]; then
      checks=$(cat)
      if [[ $SHARED_FLAG == --shared-1m && $checks == *"/Qwen4-35B-A3B-DFlash2-"* ]]; then
        [[ $checks == *"vllm-aeon-ultimate-uncensored-nvfp4.service.d/96-aeon4-v035.conf"* ]] || exit 38
        [[ $checks == *"inkling-text-compat.service.d/96-aeon4-v035.conf"* ]] || exit 39
        touch "$HOME/checked-mtp"
      fi
      if [[ $TRIAL_FLAG == --shared-4g && $checks == *"/aeon4-shared-1m/inkling_bridge.py"* ]]; then
        [[ $checks == *"5298612935fcfada0e1dce98c2dfd63b1768ef295c26991bd4e0ccb2cfcdf1b0  $HOME/.local/lib/aeon4-shared-1m/inkling_bridge.py"* ]] || exit 40
        touch "$HOME/checked-base-bridge"
        if [[ $MODE == bad-bridge ]]; then exit 40; fi
      fi
    fi;;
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
      *:30001/version) echo '{"version":"0.35.0+aeon.sm121a"}';;
      *:30001/metrics)
        block=1088
        if [[ $SHARED_FLAG == --shared-1m ]]; then block=2304; fi
        if [[ $MODE == wrong-base ]]; then
          if [[ $block == 1088 ]]; then block=2304; else block=1088; fi
        fi
        echo 'vllm:cache_config_info{block_size="'$block'"} 1';;
      */metrics) printf 'llm_guard_proxy_generation_active 0\nllm_guard_proxy_generation_queued 0\n';;
      */v1/models)
        context=$BASE_CONTEXT
        if [[ $SHARED == 1 ]]; then
          if compgen -G "$HOME/run/systemd/user/inkling-text-compat.service.d/*trial.conf" >/dev/null; then
            context=$SHARED_CONTEXT
          elif [[ $MODE == public-fail && $* == *:18009/* && $(wc -l < "$HOME/life") == 4 ]]; then
            # Both the ID read and first context check see the stale cache.
            echo guard >> "$HOME/guard-reads"
            if [[ $(wc -l < "$HOME/guard-reads") -le 2 ]]; then
              context=$SHARED_CONTEXT
              if [[ $TRIAL_FLAG == --shared-4g ]]; then context=524288; fi
            else
              touch "$HOME/refreshed"
            fi
          fi
        fi
        echo '{"object":"list","data":[{"id":"nokeepai/Qwen4-35B-A3B-Unbound"},{"id":"AEON-7/AEON4-35B-A3B-LIBERATED-NVFP4"},{"id":"qwen-27b-latest","max_model_len":'$context',"context_length":'$context'},{"id":"qwen-27b-latest-raw","max_model_len":'$context',"context_length":'$context'}]}';;
      */chat/completions)
        for arg in "$@"; do
          if [[ "$arg" == */gate.reply ]]; then echo '{"error":{"code":"maintenance"}}' >"$arg";fi
        done
        echo 423;;
    esac;;
  python3)
    if [[ $SHARED == 1 && $* == *accept.py* ]]; then
      [[ $* == *"accept.py $SHARED_FLAG "* ]] || exit 33
      echo "${!#}" >> "$HOME/stages"
    fi
    case $* in
      *shared_guard.py*)
        [[ $TRIAL_FLAG == --shared-4g && $* == "-I "*"shared_guard.py check" ]] || exit 41
        phase=preflight
        if [[ -s "$HOME/stages" ]]; then phase=$(tail -n1 "$HOME/stages"); fi
        echo "$phase" >>"$HOME/guard-checks"
        if [[ $MODE == wrong-guardian || $MODE == "guardian-drift-$phase" ]]; then exit 42; fi;;
      *" -c "*"startup"*)
        if [[ $TRIAL_FLAG == --shared-4g ]]; then
          [[ $* == *"qualify.shared_4g_reserve()"* && ${!#} == 1 ]] || exit 43
          touch "$HOME/sampled-startup"
          if [[ $MODE == unsafe-startup ]]; then exit 43; fi
        fi;;
      *"$BASE_LIB/verify_scope.py"*--check*)
        if [[ $SHARED == 1 && $(wc -l < "$HOME/life") == 4 ]]; then
          ! compgen -G "$HOME/.config/systemd/user/*/$OVERLAY" >/dev/null || exit 37
          touch "$HOME/verified-rollback"
        fi;;
      *--aeon4*--await-container*) if [[ "$MODE" == foreign-start ]];then exit 19;fi;;
      *patch_responses*) [[ $UPGRADE == 0 ]] || exit 32; echo patched > "${!#}";;
      *verify_artifacts*) if [[ "$MODE" == bad-snapshot ]]; then exit 8; fi; echo '{"ok":true,"files":34,"shards":15}';;
      *accept.py\ --shared\ pool) echo '{"pool_tokens":921600,"block_size":2304}';;
      *accept.py\ --shared-1m\ pool)
        pool=1138176
        if [[ $TRIAL_FLAG == --shared-4g ]]; then
          pool=1359360
          if [[ $MODE == insufficient-pool ]]; then pool=1357056; fi
        fi
        echo '{"ok":true,"context":1048576,"pool_tokens":'$pool',"block_size":2304}';;
      *accept.py\ pool) echo '{"pool_tokens":1500000,"block_size":256}';;
      *accept.py\ public|*accept.py\ --shared\ public|*accept.py\ --shared-1m\ public)
        ! compgen -G "$HOME/.config/systemd/user/*/$OVERLAY" >/dev/null || exit 20
        if [[ "$MODE" == late-collision ]]; then
          echo external >"$HOME/.config/systemd/user/inkling-text-compat.service.d/$OVERLAY"
        fi
        if [[ "$MODE" == public-drift ]]; then printf %032x 99 >"$HOME/id"; exit 14;fi
        if [[ "$MODE" == rollback-drift ]]; then touch "$HOME/reclaim"; exit 15;fi
        if [[ "$MODE" == public-fail ]]; then exit 12; fi
        if [[ "$MODE" == public-crash ]]; then echo failed >"$HOME/unit";rm "$HOME/.local/state/gb10-vllm-cids/"*.cid; exit 13; fi;;
      *qualify.drained*) if grep -q failed "$HOME/unit";then exit 1;fi;;
      *check-quality.py*)
        if [[ $SHARED == 1 ]]; then [[ $* == *" $SHARED_CONTEXT --timeout "* ]] || exit 34; fi;;
      *trial.py|*trial.py\ --engine-upgrade|*trial.py\ --shared|*trial.py\ --shared-1m|*trial.py\ --shared-4g)
        if [[ $SHARED == 1 ]]; then
          [[ $* == *"trial.py $TRIAL_FLAG" ]] || exit 35
        elif [[ $UPGRADE == 1 ]]; then
          [[ $* == *--engine-upgrade* ]] || exit 31
        fi
        if [[ "$MODE" == drift ]]; then printf %032x 99 >"$HOME/id"; exit 10;fi
        if [[ "$MODE" == trial-fail ]];then exit 11;fi
        ok=true
        if [[ "$MODE" == tune && $PWD == *probe-1 ]]; then ok=false;fi
        if [[ $MODE == failed-plateau ]]; then ok=false; fi
        if [[ $SHARED == 1 ]]; then
          context=$SHARED_CONTEXT
          input=$((context - 256))
          long=false
          if [[ $SHARED_FLAG == --shared-1m ]]; then long=true; fi
          recall=true
          if [[ $MODE == short-trial ]]; then context=262144; fi
          if [[ $MODE == short-recall ]]; then input=524032; fi
          if [[ $MODE == recall-fail ]]; then recall=false; fi
          echo '{"accepted":'$ok',"long":'$long',"tested_context":'$context'}' >plateau.json
          echo '{"input":'$input',"recall":'$recall'}' >checks.jsonl
        elif [[ $UPGRADE == 1 ]];then
          echo '{"accepted":'$ok',"long":false,"tested_context":262144}' >plateau.json
        else
          echo '{"accepted":'$ok',"long":true}' >plateau.json
        fi;;
      *shared_util.py*) touch "$HOME/retuned"; [[ ${!#} == 0.50 ]] || exit 36; echo 0.51;;
      *tune.py*) if [[ "$MODE" == resume* ]];then echo 42144366592;else echo 38654705664;fi;;
    esac;;
  *) exit 99;;
esac
"""


def run(
    mode, exp, calls, upgrade=False, *, shared=False, shared_1m=False, shared_4g=False
):
    shared_1m = shared_1m or shared_4g
    shared = shared or shared_1m
    upgrade = upgrade or shared
    shared_flag = "--shared-1m" if shared_1m else "--shared"
    trial_flag = "--shared-4g" if shared_4g else shared_flag
    shared_context = 1048576 if shared_1m else 524288
    base_context = 524288 if shared_1m and not shared_4g else 1048576
    base_lib = "aeon4-shared" if shared_1m else "aeon4-v035"
    overlay = "95-aeon4.conf"
    if shared_4g:
        overlay = "99-aeon4-shared-4g.conf"
        base_lib = "aeon4-shared-1m"
    elif shared_1m:
        overlay = "98-aeon4-shared-1m.conf"
    elif upgrade:
        overlay = "97-aeon4-shared.conf" if shared else "96-aeon4-v035.conf"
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
        prior_links = []
        if upgrade:
            flags.append(trial_flag if shared else "--upgrade-035")
            phase = trial_flag[2:] if shared else "upgrade"
            state = f".local/state/gb10-aeon4-{phase}-20261216"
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
            if shared:
                draft = "models/hf/Qwen4-35B-A3B-DFlash2-c5a9152602aa/"
                write(draft + "config.json")
                write(draft + "model.safetensors")
                if mode == "extra-draft-file":
                    write(draft + "unexpected")
                for name, template in (
                    ("inkling-text-compat", "95-aeon4-bridge.conf.in"),
                    ("vllm-aeon-ultimate-uncensored-nvfp4", "96-aeon4-v035.conf.in"),
                ):
                    contents = (home / "release" / template).read_text()
                    rollback_files.append(
                        write(
                            f".config/systemd/user/{name}.service.d/96-aeon4-v035.conf",
                            contents.replace("aeon4-liberated", "aeon4-v035")
                            .replace("@POOL@", "1500000")
                            .replace("@BLOCK@", "1088")
                            .replace("@KV_BYTES@", "42144366592")
                            .replace("@RESTART@", "on-failure"),
                        )
                    )
                for name in ("verify_scope_035.py", "inkling_bridge.py"):
                    rollback_files.append(
                        write(
                            ".local/lib/aeon4-v035/" + name.replace("_035", ""),
                            (home / "release" / name).read_text(),
                        )
                    )
            prior_rollouts = []
            if shared_1m:
                prior_rollouts.append(("97", "aeon4-shared", 524288, "0.52", 1133568))
            if shared_4g:
                prior_rollouts.append(
                    ("98", "aeon4-shared-1m", 1048576, "0.521", 1320192)
                )
            for number, lib, context, util, pool in prior_rollouts:
                # The previous rollout published the actual receipt files as
                # hardlinks. An identical copy cannot establish ownership.
                prior = home / f".local/state/gb10-{lib}-20261216"
                root = prior / "cutover.ABCDEFGH"
                is_base = lib == base_lib
                write(prior / "latest-cutover", str(root) + "\n")
                write(
                    root / "deploy.ok",
                    "" if is_base and mode == "missing-deploy" else "ok",
                )
                if is_base and mode == "small-pool":
                    pool = 921600
                if is_base and mode == "changed-base-pool":
                    pool -= 2304
                if is_base and mode == "changed-base-util":
                    util = "0.522"
                write(
                    root / "probe-1/pool.json",
                    json.dumps(
                        {
                            "ok": True,
                            "context": context,
                            "block_size": 2304,
                            "pool_tokens": pool,
                        }
                    ),
                )
                write(
                    root / "probe-1/plateau.json",
                    json.dumps(
                        {
                            "accepted": not (is_base and mode == "bad-plateau"),
                            "tested_context": context,
                        }
                    ),
                )
                engine = (home / "release/97-aeon4-shared.conf.in").read_text()
                bridge = (home / "release/95-aeon4-bridge.conf.in").read_text()
                prior_engine = write(
                    root / "accepted.conf",
                    engine.replace("@UTIL@", util)
                    .replace("@RESTART@", "on-failure")
                    .replace("--max-model-len 524288", f"--max-model-len {context}")
                    .replace(
                        "/aeon4-shared/verify_scope.py", f"/{lib}/verify_scope.py"
                    ),
                )
                prior_bridge = write(
                    root / "bridge.conf",
                    bridge.replace("aeon4-liberated", lib)
                    .replace("@POOL@", str(pool))
                    .replace("@BLOCK@", "2304")
                    .replace("1048576", str(context)),
                )
                for name, receipt in (
                    ("vllm-aeon-ultimate-uncensored-nvfp4", prior_engine),
                    ("inkling-text-compat", prior_bridge),
                ):
                    path = (
                        home
                        / f".config/systemd/user/{name}.service.d/{number}-{lib}.conf"
                    )
                    if (
                        is_base
                        and mode == "detached-bridge"
                        and receipt == prior_bridge
                    ):
                        write(path, receipt.read_text())
                    else:
                        path.hardlink_to(receipt)
                        prior_links.append((path, receipt))
                    rollback_files.append(path)
                for name in ("verify_scope.py", "inkling_bridge.py"):
                    data = (home / ".local/lib/aeon4-v035" / name).read_text()
                    if shared_4g and name == "inkling_bridge.py":
                        # The earlier bridge predates the explicit decode reserve.
                        data = "# original bridge without --decode-reserve\n"
                    rollback_files.append(write(home / ".local/lib" / lib / name, data))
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
                write(
                    root + "/probe-2/candidate.conf",
                    template.replace("@KV_BYTES@", "40802189312"),
                )
                write(root + "/probe-2/memory.tsv", "12 startup 8100000 56000 56000")
                write(
                    root + "/probe-2/post.json",
                    '{"ok":true,"context":1048576,"prefix_caching":true}',
                )
                write(
                    root + "/probe-2/plateau.json",
                    '{"accepted":false,"long":false,"tested_context":262144,"min_kib":8500000}',
                )
            if mode == "collision":
                write(
                    f".config/systemd/user/inkling-text-compat.service.d/{overlay}",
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
                "SHARED": str(int(shared)),
                "SHARED_FLAG": shared_flag,
                "TRIAL_FLAG": trial_flag,
                "SHARED_CONTEXT": str(shared_context),
                "BASE_CONTEXT": str(base_context),
                "BASE_LIB": base_lib,
                "OVERLAY": overlay,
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
                    / f".config/systemd/user/inkling-text-compat.service.d/{overlay}"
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
                conflict = (
                    home
                    / f".config/systemd/user/inkling-text-compat.service.d/{overlay}"
                )
                good = good and conflict.read_text().strip() == "external"
            elif exp == "rejected" or mode in (
                "bad-protocol",
                "wrong-base",
                "extra-draft-file",
            ):
                good = (
                    p.returncode != 0
                    and actual == []
                    and not found
                    and not list(home.glob(state + "/cutover.*"))
                    and not list(home.glob(f".config/systemd/user/*/{overlay}"))
                )
            elif exp != "rollback.deferred":
                deployed = list(home.glob(f".config/systemd/user/*/{overlay}"))
                good = good and len(deployed) == (2 if exp == "deploy.ok" else 0)
                good = good and not list(home.glob("run/systemd/user/*/9[89]-*"))
            if shared and exp == "rollback.ok":
                good = good and (home / "verified-rollback").exists()
            if shared_1m and calls:
                good = good and (home / "checked-mtp").exists()
                good = good and not (home / "retuned").exists()
            if shared_4g and calls:
                good = good and (home / "checked-base-bridge").exists()
                good = good and (home / "sampled-startup").exists()
                phases = (home / "guard-checks").read_text().splitlines()
                good = good and phases[0] == "preflight"
                if mode == "success":
                    good = good and phases[-2:] == ["post", "public"]
                if mode.startswith("guardian-drift-"):
                    good = good and phases[-1] == mode.removeprefix("guardian-drift-")
            if shared and mode == "promotion-fail":
                good = good and (home / "promoted").exists()
            if shared and mode == "public-fail":
                good = good and (home / "refreshed").exists()
            if shared and exp == "deploy.ok" and calls and good:
                units = home / ".config/systemd/user"
                engine = (
                    units / "vllm-aeon-ultimate-uncensored-nvfp4.service.d" / overlay
                ).read_text()
                bridge = (units / "inkling-text-compat.service.d" / overlay).read_text()
                util = "0.51" if mode == "tune" else "0.50"
                if shared_1m:
                    util = "0.52"
                pool = 1138176 if shared_1m else 921600
                lib = "aeon4-shared-1m" if shared_1m else "aeon4-shared"
                if shared_4g:
                    util, pool, lib = "0.537", 1359360, "aeon4-shared-4g"
                stages = ["pool", "sample", "post"] * (len(calls) // 2) + ["public"]
                good = (
                    (home / "stages").read_text().splitlines() == stages
                    and f"--gpu-memory-utilization {util}" in engine
                    and f"--max-model-len {shared_context}" in engine
                    and "Restart=on-failure" in engine
                    and engine.count(f"{lib}/verify_scope.py") == 2
                    and f"{lib}/inkling_bridge.py" in bridge
                    and ("--decode-reserve 16384" in bridge) == shared_4g
                    and f"--pool-tokens {pool} --block-size 2304 --context-length {shared_context}"
                    in bridge
                )
            good = good and all(
                path.read_bytes() == data for path, data in snapshot.items()
            )
            good = good and all(path.samefile(receipt) for path, receipt in prior_links)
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
    def test_shared_4g_preserves_one_million_context_and_prior_bridge(self):
        for mode, evidence, starts in (
            ("success", "deploy.ok", 1),
            ("wrong-guardian", "rejected", 0),
            ("wrong-base", "rejected", 0),
            ("changed-base-pool", "rejected", 0),
            ("changed-base-util", "rejected", 0),
            ("bad-bridge", "rejected", 0),
            ("bad-plateau", "rejected", 0),
            ("detached-bridge", "rejected", 0),
            ("unsafe-startup", "rollback.ok", 2),
            ("insufficient-pool", "rollback.ok", 2),
            ("failed-plateau", "rollback.ok", 2),
            ("short-recall", "rollback.ok", 2),
            ("guardian-drift-post", "rollback.ok", 2),
            ("guardian-drift-public", "rollback.ok", 2),
            ("public-fail", "rollback.ok", 2),
            ("promotion-fail", "rollback.ok", 2),
        ):
            with self.subTest(mode=mode):
                run(mode, evidence, ["stop", "start"] * starts, shared_4g=True)

    def test_shared_1m_preserves_promoted_shared_pair(self):
        for mode, evidence, starts in (
            ("success", "deploy.ok", 1),
            ("wrong-base", "rejected", 0),
            ("small-pool", "rejected", 0),
            ("missing-deploy", "rejected", 0),
            ("bad-plateau", "rejected", 0),
            ("detached-bridge", "rejected", 0),
            ("failed-plateau", "rollback.ok", 2),
            ("short-trial", "rollback.ok", 2),
            ("short-recall", "rollback.ok", 2),
            ("recall-fail", "rollback.ok", 2),
            ("public-fail", "rollback.ok", 2),
            ("promotion-fail", "rollback.ok", 2),
        ):
            with self.subTest(mode=mode):
                run(mode, evidence, ["stop", "start"] * starts, shared_1m=True)

    def test_shared_preserves_both_rollback_pairs(self):
        for mode, evidence, starts in (
            ("success", "deploy.ok", 1),
            ("tune", "deploy.ok", 2),
            ("collision", "deploy.ok", 0),
            ("extra-draft-file", "deploy.ok", 0),
            ("wrong-base", "deploy.ok", 0),
            ("late-collision", "rollback.deferred", 1),
            ("foreign-start", "rollback.deferred", 1),
            ("start-error", "rollback.ok", 2),
            ("trial-fail", "rollback.ok", 2),
            ("short-trial", "rollback.ok", 2),
            ("recall-fail", "rollback.ok", 2),
            ("promotion-fail", "rollback.ok", 2),
            ("public-fail", "rollback.ok", 2),
            ("public-crash", "rollback.ok", 2),
        ):
            with self.subTest(mode=mode):
                run(mode, evidence, ["stop", "start"] * starts, shared=True)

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
