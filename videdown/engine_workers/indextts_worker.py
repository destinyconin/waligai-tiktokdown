"""Persistent JSON-Lines worker for IndexTTS (v1.0, v1.5, v2.0, v2.5)."""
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


# Emotion vectors [happy, angry, sad, afraid, disgusted, melancholic, surprised, calm]
PROSODY_EMO_VECTORS: dict[str, list[float]] = {
    "energetic": [0.75, 0.0, 0.0, 0.0, 0.0, 0.0, 0.25, 0.0],
    "calm": [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.90],
    "gentle": [0.35, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.65],
    "dramatic": [0.30, 0.20, 0.0, 0.0, 0.0, 0.0, 0.50, 0.0],
}


def _detect_indextts_lang(text: str, hint: str = "") -> str:
    h = (hint or "").strip().lower()
    if h in ("zh", "en", "ja", "es", "ar"):
        return h
    zh = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    ja = sum(1 for ch in text if "\u3040" <= ch <= "\u30ff")
    if ja >= 2:
        return "ja"
    if zh >= 2:
        return "zh"
    return "en"


class _IndexTTSRunner:
    def __init__(self) -> None:
        self.tts: Any = None
        self.model_dir: str = ""
        self.version: str = ""
        self.has_qwen_emo: bool = False

    def _ensure_loaded(self, repo_dir: str, model_dir: str, version: str, device: str, use_emo_text: bool) -> None:
        if repo_dir and repo_dir not in sys.path:
            sys.path.insert(0, repo_dir)
        os.chdir(repo_dir)

        need_reload = (
            self.tts is None
            or self.model_dir != model_dir
            or self.version != version
            or (use_emo_text and not self.has_qwen_emo and version in ("2.0", "2.5"))
        )
        if not need_reload:
            return

        import torch

        use_cuda = device.startswith("cuda") and torch.cuda.is_available()
        dev = "cuda:0" if use_cuda else "cpu"
        cfg_path = str(Path(model_dir) / "config.yaml")

        if version == "2.5":
            from indextts.infer_v2_5 import IndexTTS2

            bf16 = bool(use_cuda and torch.cuda.is_bf16_supported())
            self.tts = IndexTTS2(
                cfg_path=cfg_path,
                model_dir=model_dir,
                use_bf16=bf16,
                device=dev,
                use_cuda_kernel=False,
                use_qwen_emo=bool(use_emo_text),
            )
            self.has_qwen_emo = bool(use_emo_text)
        elif version == "2.0":
            from indextts.infer_v2 import IndexTTS2

            self.tts = IndexTTS2(
                cfg_path=cfg_path,
                model_dir=model_dir,
                use_fp16=use_cuda,
                device=dev,
                use_cuda_kernel=False,
                use_qwen_emo=bool(use_emo_text),
            )
            self.has_qwen_emo = bool(use_emo_text)
        else:
            # IndexTTS 1.0 / 1.5
            from indextts.infer import IndexTTS

            self.tts = IndexTTS(
                cfg_path=cfg_path,
                model_dir=model_dir,
                use_fp16=use_cuda,
                device=dev,
            )
            self.has_qwen_emo = False

        self.model_dir = model_dir
        self.version = version

    def synth(self, req: dict[str, Any]) -> dict[str, Any]:
        import soundfile as sf

        repo_dir = str(req["repo_dir"])
        model_dir = str(req["model_dir"])
        version = str(req.get("version") or "2.5")
        device = str(req.get("device") or "cpu")
        ref_audio = str(req["ref_audio"])
        text = str(req["text"]).strip()
        out_path = str(req["output_path"])
        prosody_style = str(req.get("prosody_style") or "auto")
        instruct = str(req.get("instruct_text") or "").strip()
        speed = max(0.5, min(2.0, float(req.get("speed") or 1.0)))

        use_emo_text = bool(instruct and version in ("2.0", "2.5") and (Path(model_dir) / "qwen0.6bemo4-merge").exists())
        self._ensure_loaded(repo_dir, model_dir, version, device, use_emo_text)

        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        emo_vec = None if use_emo_text else PROSODY_EMO_VECTORS.get(prosody_style)

        if version == "2.5":
            lang = _detect_indextts_lang(text, str(req.get("language") or ""))
            dur_factor = round(1.0 / speed, 3) if abs(speed - 1.0) > 0.03 else 1.0
            self.tts.infer(
                spk_audio_prompt=ref_audio,
                text=text,
                output_path=out_path,
                lang=lang,
                emo_vector=emo_vec,
                use_emo_text=use_emo_text,
                emo_text=instruct if use_emo_text else None,
                duration_factor=dur_factor,
            )
        elif version == "2.0":
            self.tts.infer(
                spk_audio_prompt=ref_audio,
                text=text,
                output_path=out_path,
                emo_vector=emo_vec,
                use_emo_text=use_emo_text,
                emo_text=instruct if use_emo_text else None,
            )
        else:
            self.tts.infer(
                audio_prompt=ref_audio,
                text=text,
                output_path=out_path,
            )

        info = sf.info(out_path)
        return {
            "ok": True,
            "wav_path": out_path,
            "sample_rate": int(info.samplerate),
            "duration": round(float(info.duration), 2),
        }


def main() -> None:
    runner = _IndexTTSRunner()
    _emit({"ready": True, "engine": "indextts"})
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
