"""Persistent JSON-Lines worker for bilibili/GPT-SoVITS (v2, v2Pro, v2ProPlus, v3, v4, v5dev, v5turbo)."""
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


def _detect_gsv_lang(text: str, hint: str = "") -> str:
    h = (hint or "").strip().lower()
    if h in ("zh", "en", "ja", "ko", "yue", "all_zh", "all_ja", "all_yue", "all_ko", "auto"):
        return h
    zh = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    ja = sum(1 for ch in text if "\u3040" <= ch <= "\u30ff")
    ko = sum(1 for ch in text if "\uac00" <= ch <= "\ud7af")
    if ja >= 2:
        return "ja"
    if ko >= 2:
        return "ko"
    if zh >= 2:
        return "zh"
    return "en"


class _GPTSoVITSRunner:
    def __init__(self) -> None:
        self.pipeline: Any = None
        self.version: str = ""
        self.repo_dir: str = ""

    def _ensure_loaded(self, repo_dir: str, version: str, device: str) -> None:
        if self.pipeline is not None and self.version == version and self.repo_dir == repo_dir:
            return
        os.chdir(repo_dir)
        for p in (repo_dir, str(Path(repo_dir) / "GPT_SoVITS")):
            if p not in sys.path:
                sys.path.insert(0, p)

        import torch
        from GPT_SoVITS.TTS_infer_pack.TTS import TTS, TTS_Config

        use_cuda = device.startswith("cuda") and torch.cuda.is_available()
        dev = "cuda" if use_cuda else "cpu"
        is_half = bool(use_cuda)

        pretrained = Path(repo_dir) / "GPT_SoVITS" / "pretrained_models"
        weight_map = {
            "v2": (
                pretrained / "gsv-v2final-pretrained" / "s1bert25hz-5kh-longer-epoch=12-step=369668.ckpt",
                pretrained / "gsv-v2final-pretrained" / "s2G2333k.pth",
            ),
            "v2Pro": (
                pretrained / "s1v3.ckpt",
                pretrained / "v2Pro" / "s2Gv2Pro.pth",
            ),
            "v2ProPlus": (
                pretrained / "s1v3.ckpt",
                pretrained / "v2Pro" / "s2Gv2ProPlus.pth",
            ),
            "v3": (
                pretrained / "s1v3.ckpt",
                pretrained / "s2Gv3.pth",
            ),
            "v4": (
                pretrained / "s1v3.ckpt",
                pretrained / "gsv-v4-pretrained" / "s2Gv4.pth",
            ),
            "v5dev": (
                pretrained / "s1v3.ckpt",
                pretrained / "gsv-v5-pretrained" / "s2Gv5dev.pth",
            ),
            "v5turbo": (
                pretrained / "s1v3.ckpt",
                pretrained / "gsv-v5-pretrained" / "s2Gv5turbo.pth",
            ),
        }
        t2s_p, vits_p = weight_map[version]

        cfg = TTS_Config(
            {
                "custom": {
                    "device": dev,
                    "is_half": is_half,
                    "version": version,
                    "t2s_weights_path": str(t2s_p),
                    "vits_weights_path": str(vits_p),
                    "cnhuhbert_base_path": str(pretrained / "chinese-hubert-base"),
                    "bert_base_path": str(pretrained / "chinese-roberta-wwm-ext-large"),
                }
            }
        )
        self.pipeline = TTS(cfg)
        self.version = version
        self.repo_dir = repo_dir

    def synth(self, req: dict[str, Any]) -> dict[str, Any]:
        import numpy as np
        import soundfile as sf

        repo_dir = str(req["repo_dir"])
        version = str(req.get("version") or "v5turbo")
        device = str(req.get("device") or "cpu")
        ref_audio = str(req["ref_audio"])
        prompt_text = str(req.get("ref_text") or "").strip()
        text = str(req["text"]).strip()
        out_path = str(req["output_path"])
        speed = max(0.5, min(2.0, float(req.get("speed") or 1.0)))
        sample_steps = req.get("sample_steps")
        if sample_steps is None:
            sample_steps = 4 if version == "v5turbo" else (32 if version in ("v5dev", "v4", "v3") else 8)
        else:
            sample_steps = int(sample_steps)

        self._ensure_loaded(repo_dir, version, device)

        text_lang = _detect_gsv_lang(text, str(req.get("language") or ""))
        prompt_lang = _detect_gsv_lang(prompt_text, str(req.get("prompt_lang") or ""))

        inputs: dict[str, Any] = {
            "text": text,
            "text_lang": text_lang,
            "ref_audio_path": ref_audio,
            "prompt_text": prompt_text,
            "prompt_lang": prompt_lang,
            "text_split_method": "cut5",
            "batch_size": 1,
            "speed_factor": speed,
            "sample_steps": sample_steps,
            "fragment_interval": 0.25,
            "parallel_infer": False,
            "return_fragment": False,
        }

        sr = 32000
        chunks: list[Any] = []
        for out_sr, audio_data in self.pipeline.run(inputs):
            sr = int(out_sr)
            arr = np.asarray(audio_data)
            if arr.dtype == np.int16:
                arr = arr.astype(np.float32) / 32768.0
            chunks.append(arr)

        if not chunks:
            raise RuntimeError("GPT-SoVITS 未生成有效音频")
        full = np.concatenate(chunks) if len(chunks) > 1 else chunks[0]
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        sf.write(out_path, full, sr)
        dur = round(float(len(full)) / max(1, sr), 2)
        return {"ok": True, "wav_path": out_path, "sample_rate": sr, "duration": dur}


def main() -> None:
    runner = _GPTSoVITSRunner()
    _emit({"ready": True, "engine": "gpt_sovits"})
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
