"""Persistent JSON-Lines worker for Qwen3-TTS (0.6B/1.7B Base, CustomVoice, VoiceDesign)."""
from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path
from typing import Any

os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")


def _emit(obj: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


LANG_MAP = {
    "zh": "Chinese",
    "zh-cn": "Chinese",
    "zh-tw": "Chinese",
    "chinese": "Chinese",
    "en": "English",
    "english": "English",
    "ja": "Japanese",
    "japanese": "Japanese",
    "ko": "Korean",
    "korean": "Korean",
    "de": "German",
    "fr": "French",
    "ru": "Russian",
    "pt": "Portuguese",
    "es": "Spanish",
    "it": "Italian",
    "auto": "Auto",
}


def _detect_qwen_lang(text: str, hint: str = "") -> str:
    h = (hint or "").strip().lower()
    if h in LANG_MAP and h != "auto":
        return LANG_MAP[h]
    zh = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    ja = sum(1 for ch in text if ("\u3040" <= ch <= "\u30ff"))
    ko = sum(1 for ch in text if ("\uac00" <= ch <= "\ud7af"))
    if ja >= 2:
        return "Japanese"
    if ko >= 2:
        return "Korean"
    if zh >= 2:
        return "Chinese"
    return "English"


class _Qwen3Runner:
    def __init__(self) -> None:
        self.model: Any = None
        self.model_dir: str = ""
        self.variant: str = ""
        self.prompt_cache: dict[str, Any] = {}

    def _ensure_loaded(self, model_dir: str, variant: str, device: str, dtype_name: str) -> None:
        if self.model is not None and self.model_dir == model_dir and self.variant == variant:
            return
        import torch
        from qwen_tts import Qwen3TTSModel

        use_cuda = device.startswith("cuda") and torch.cuda.is_available()
        dev_map = "cuda:0" if use_cuda else "cpu"
        if not use_cuda:
            dtype = torch.float32
        elif dtype_name == "bfloat16" and torch.cuda.is_bf16_supported():
            dtype = torch.bfloat16
        else:
            dtype = torch.float16

        load_kwargs: dict[str, Any] = {"device_map": dev_map, "dtype": dtype}
        if use_cuda:
            load_kwargs["attn_implementation"] = "sdpa"

        try:
            self.model = Qwen3TTSModel.from_pretrained(model_dir, **load_kwargs)
        except TypeError:
            load_kwargs.pop("attn_implementation", None)
            self.model = Qwen3TTSModel.from_pretrained(model_dir, **load_kwargs)

        self.model_dir = model_dir
        self.variant = variant
        self.prompt_cache.clear()

    def synth(self, req: dict[str, Any]) -> dict[str, Any]:
        import soundfile as sf

        model_dir = str(req["model_dir"])
        variant = str(req.get("variant") or "base")  # base | custom | design
        device = str(req.get("device") or "cpu")
        dtype_name = str(req.get("dtype") or "float32")
        text = str(req.get("text") or "").strip()
        out_path = str(req["output_path"])
        lang = _detect_qwen_lang(text, str(req.get("language") or ""))
        instruct = str(req.get("instruct_text") or "").strip()

        self._ensure_loaded(model_dir, variant, device, dtype_name)

        if variant == "design":
            design_desc = str(req.get("voice_design") or "").strip()
            full_inst = "；".join([x for x in (design_desc, instruct) if x]) or "自然清晰、富有表现力的声音"
            wavs, sr = self.model.generate_voice_design(
                text=text,
                language=lang,
                instruct=full_inst,
            )
        elif variant == "custom":
            speaker = str(req.get("speaker") or "Vivian").strip() or "Vivian"
            kwargs: dict[str, Any] = {"text": text, "language": lang, "speaker": speaker}
            if instruct:
                kwargs["instruct"] = instruct
            wavs, sr = self.model.generate_custom_voice(**kwargs)
        else:
            ref_audio = str(req.get("ref_audio") or "").strip()
            ref_text = str(req.get("ref_text") or "").strip()
            if not ref_audio or not Path(ref_audio).is_file():
                raise ValueError("缺少有效的参考语音文件")
            cache_key = f"{ref_audio}|{ref_text}"
            prompt_items = self.prompt_cache.get(cache_key)
            if prompt_items is None and hasattr(self.model, "create_voice_clone_prompt"):
                prompt_items = self.model.create_voice_clone_prompt(
                    ref_audio=ref_audio,
                    ref_text=ref_text if ref_text else None,
                    x_vector_only_mode=(not bool(ref_text)),
                )
                self.prompt_cache[cache_key] = prompt_items
            if prompt_items is not None:
                wavs, sr = self.model.generate_voice_clone(
                    text=text,
                    language=lang,
                    voice_clone_prompt=prompt_items,
                )
            else:
                wavs, sr = self.model.generate_voice_clone(
                    text=text,
                    language=lang,
                    ref_audio=ref_audio,
                    ref_text=ref_text,
                    x_vector_only_mode=(not bool(ref_text)),
                )

        wav = wavs[0] if isinstance(wavs, (list, tuple)) else wavs
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        sf.write(out_path, wav, int(sr))
        dur = round(float(len(wav)) / max(1, int(sr)), 2)
        return {"ok": True, "wav_path": out_path, "sample_rate": int(sr), "duration": dur}


def main() -> None:
    runner = _Qwen3Runner()
    _emit({"ready": True, "engine": "qwen3_tts"})
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            cmd = req.get("cmd")
            if cmd == "ping":
                _emit({"ok": True, "pong": True})
            elif cmd == "quit":
                _emit({"ok": True})
                break
            elif cmd == "synth":
                _emit(runner.synth(req))
            else:
                _emit({"ok": False, "error": f"Unknown cmd: {cmd}"})
        except Exception as e:
            _emit({"ok": False, "error": f"{e}", "trace": traceback.format_exc()[-1200:]})


if __name__ == "__main__":
    main()
