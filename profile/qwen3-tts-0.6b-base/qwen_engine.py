"""Adapter for the official Qwen SDK. Only the single queue worker calls it."""

import hashlib
import importlib.metadata
import io
import time
import wave
from collections import OrderedDict
from pathlib import Path

from speech_service import LANGUAGES, MODEL_REVISION, OUTPUT_RATE, RequestError

SDK_VERSION = "0.1.1"
MAX_NEW_TOKENS = 1024
SAMPLES_PER_CODEC_FRAME = 1920
PROMPT_TTL = 600
PROMPT_LIMIT = 32


class QwenEngine:
    def __init__(self, model):
        self.model = model
        self.prompts = OrderedDict()

    @classmethod
    def load(cls, checkpoint):
        import torch
        from qwen_tts import Qwen3TTSModel

        if importlib.metadata.version("qwen-tts") != SDK_VERSION:
            raise RuntimeError("Unexpected Qwen SDK version.")
        manifest = Path(__file__).with_name("model.sha256")
        for line in manifest.read_text().splitlines():
            expected, name = line.split()
            with (checkpoint / name).open("rb") as file:
                if hashlib.file_digest(file, "sha256").hexdigest() != expected:
                    raise RuntimeError("Checkpoint file failed integrity validation.")

        model = Qwen3TTSModel.from_pretrained(
            str(checkpoint), local_files_only=True, use_safetensors=True,
            device_map="cpu", dtype=torch.bfloat16, attn_implementation="sdpa",
        )
        engine = model.model
        tokenizer = engine.speech_tokenizer
        if (engine.tts_model_type != "base" or engine.tts_model_size != "0b6"
                or engine.tokenizer_type != "qwen3_tts_tokenizer_12hz"
                or tokenizer.get_output_sample_rate() != OUTPUT_RATE
                or tokenizer.get_decode_upsample_rate() != SAMPLES_PER_CODEC_FRAME
                or not all(language.lower() in engine.get_supported_languages() for language in LANGUAGES)):
            raise RuntimeError("Loaded Qwen model does not match the speech profile.")
        return cls(model)

    def synthesize(self, speech):
        import numpy as np

        # The process has one bearer scope and one verified revision.
        key = (MODEL_REVISION, speech.ref_digest, speech.xvector, speech.ref_text)
        now = time.monotonic()
        for cached_key, (expires, _) in tuple(self.prompts.items()):
            if expires <= now:
                del self.prompts[cached_key]
        if key in self.prompts:
            self.prompts.move_to_end(key)
            prompt = self.prompts[key][1]
        else:
            pcm = np.frombuffer(speech.pcm, dtype="<i2").astype(np.float32)
            if speech.channels == 2:
                pcm = pcm.reshape(-1, 2).mean(axis=1)
                if np.ptp(pcm) < 64:
                    raise RequestError("invalid_reference", "Reference has no usable signal after mono downmix.")
            prompt = self.model.create_voice_clone_prompt(
                ref_audio=(pcm / 32768.0, speech.rate),
                ref_text=speech.ref_text, x_vector_only_mode=speech.xvector,
            )
        wavs, rate = self.model.generate_voice_clone(
            text=speech.text, language=speech.language, voice_clone_prompt=prompt,
            non_streaming_mode=True, max_new_tokens=MAX_NEW_TOKENS,
        )
        if rate != OUTPUT_RATE or len(wavs) != 1:
            raise RequestError("backend_failure", "Model did not return one native 24 kHz waveform.")
        wav = np.asarray(wavs[0])
        if wav.ndim != 1 or not wav.size or not np.isfinite(wav).all():
            raise RequestError("backend_failure", "Model returned an invalid waveform.")
        # The pinned SDK discards finish reason. At the generation cap it returns
        # max_new_tokens - 1 codec frames. ICL's proportional crop can round by one sample.
        if wav.size >= (MAX_NEW_TOKENS - 1) * SAMPLES_PER_CODEC_FRAME - 1:
            raise RequestError("audio_truncated", "Synthesis reached its codec frame limit.")

        output = io.BytesIO()
        with wave.open(output, "wb") as file:
            file.setparams((1, 2, rate, 0, "NONE", "not compressed"))
            pcm = np.clip(np.rint(wav * 32768.0), -32768, 32767).astype("<i2")
            file.writeframes(pcm.tobytes())

        if key not in self.prompts:
            self.prompts[key] = (time.monotonic() + PROMPT_TTL, prompt)
            if len(self.prompts) > PROMPT_LIMIT:
                self.prompts.popitem(last=False)
        return output.getvalue()
