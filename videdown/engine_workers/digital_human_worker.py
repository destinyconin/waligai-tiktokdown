"""Unified Digital Human Inference Worker invoked inside each engine's isolated uv Python venv.
Supports: EchoMimic (V1~V3), LatentSync (1.5/1.6), LivePortrait (Human/Animals), Hallo (1~3), InfiniteTalk (480P/720P/Multi)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any


def _progress(pct: int, msg: str) -> None:
    sys.stdout.write(json.dumps({"percent": pct, "message": msg}, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _run_sub(cmd: list[str], cwd: str, env: dict[str, str] | None = None) -> None:
    _progress(25, f"执行推理：{' '.join(Path(c).name if i == 0 else c for i, c in enumerate(cmd[:6]))}...")
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        env=env or os.environ.copy(),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.stdout is not None
    tail: list[str] = []
    for raw in proc.stdout:
        ln = raw.strip()
        if ln:
            tail.append(ln)
            if len(tail) > 35:
                tail.pop(0)
            sys.stdout.write(ln + "\n")
            sys.stdout.flush()
    rc = proc.wait()
    if rc != 0:
        raise RuntimeError(f"子推理脚本退出码 {rc}：\n" + "\n".join(tail[-10:]))


def _pick_latest_mp4(search_dir: Path, after_ts: float) -> Path | None:
    cands = [p for p in search_dir.rglob("*.mp4") if p.is_file() and p.stat().st_mtime >= after_ts - 2.0]
    if not cands:
        return None
    return max(cands, key=lambda p: p.stat().st_mtime)


def _run_latentsync(cfg: dict[str, Any]) -> Path:
    repo = Path(cfg["repo_dir"])
    ckpt_dir = Path(cfg["checkpoint_dir"])
    ver = str(cfg.get("version") or "1.6")
    unet_cfg = repo / "configs" / "unet" / ("stage2_512.yaml" if ver == "1.6" else "stage2.yaml")
    if not unet_cfg.is_file():
        unet_cfg = repo / "configs" / "unet" / "stage2.yaml"
    ckpt = ckpt_dir / "latentsync_unet.pt"
    if not ckpt.is_file():
        pts = list(ckpt_dir.rglob("*.pt"))
        ckpt = pts[0] if pts else ckpt
    out_p = Path(cfg["output_path"])
    seed = int(cfg.get("seed", -1))
    if seed < 0:
        seed = 1247

    cmd = [
        sys.executable, "-m", "scripts.inference",
        "--unet_config_path", str(unet_cfg),
        "--inference_ckpt_path", str(ckpt),
        "--video_path", str(cfg["source_path"]),
        "--audio_path", str(cfg["audio_path"]),
        "--video_out_path", str(out_p),
        "--inference_steps", str(int(cfg.get("steps", 20))),
        "--guidance_scale", str(float(cfg.get("audio_cfg", 1.5))),
        "--seed", str(seed),
    ]
    _run_sub(cmd, cwd=str(repo))
    return out_p


def _run_liveportrait(cfg: dict[str, Any]) -> Path:
    repo = Path(cfg["repo_dir"])
    ckpt_dir = Path(cfg["checkpoint_dir"])
    out_dir = Path(tempfile.mkdtemp(prefix="lp_out_"))
    script = repo / ("inference_animals.py" if cfg.get("version") == "animals" else "inference.py")
    if not script.is_file():
        script = repo / "inference.py"

    # Link/sync checkpoints into repo's pretrained_weights if needed
    pw = repo / "pretrained_weights"
    if not pw.exists() and ckpt_dir.is_dir():
        try:
            shutil.copytree(ckpt_dir, pw, dirs_exist_ok=True)
        except Exception:
            pass

    driving = str(cfg.get("driving_video_path") or "").strip()
    if not driving or not Path(driving).is_file():
        # Fall back to built-in demo driving clip from LivePortrait assets if user didn't pick one
        demos = sorted((repo / "assets" / "examples" / "driving").glob("*.mp4"))
        if demos:
            driving = str(demos[0])
        else:
            raise RuntimeError("LivePortrait 需要提供一段驱动动作视频（可在参数面板上传驱动视频）")

    t0 = os.path.getmtime(cfg["source_path"])
    import time
    t0 = time.time()
    cmd = [
        sys.executable, str(script),
        "-s", str(cfg["source_path"]),
        "-d", driving,
        "-o", str(out_dir),
    ]
    if cfg.get("device") == "cpu":
        cmd.append("--flag_force_cpu")
    _run_sub(cmd, cwd=str(repo))
    found = _pick_latest_mp4(out_dir, t0)
    if not found:
        raise RuntimeError("LivePortrait 未输出成品 MP4")

    out_p = Path(cfg["output_path"])
    aud = str(cfg.get("audio_path") or "")
    ff = str(cfg.get("ffmpeg_bin") or "ffmpeg")
    if aud and Path(aud).is_file():
        _progress(90, "正在将驱动音频合入 LivePortrait 动画...")
        subprocess.run(
            [ff, "-y", "-hide_banner", "-loglevel", "error", "-stream_loop", "-1", "-i", str(found), "-i", aud,
             "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-shortest", str(out_p)],
            check=True,
        )
    else:
        shutil.copy2(found, out_p)
    shutil.rmtree(out_dir, ignore_errors=True)
    return out_p


def _run_echomimic(cfg: dict[str, Any]) -> Path:
    repo = Path(cfg["repo_dir"])
    ckpt_dir = Path(cfg["checkpoint_dir"])
    shared = Path(cfg["shared_dir"])
    ver = str(cfg.get("version") or "v3_flash")
    out_p = Path(cfg["output_path"])
    out_dir = Path(tempfile.mkdtemp(prefix="em_out_"))
    import time
    t0 = time.time()

    if ver.startswith("v3"):
        infer_py = repo / ("infer_flash.py" if (ver == "v3_flash" and (repo / "infer_flash.py").is_file()) else "infer.py")
        cmd = [
            sys.executable, str(infer_py),
            "--image_path", str(cfg["source_path"]),
            "--audio_path", str(cfg["audio_path"]),
            "--prompt", str(cfg.get("prompt") or "A person speaking naturally to the camera."),
            "--num_inference_steps", str(int(cfg.get("steps", 8 if ver == "v3_flash" else 25))),
            "--audio_guidance_scale", str(float(cfg.get("audio_cfg", 2.5))),
            "--guidance_scale", str(float(cfg.get("visual_cfg", 4.5))),
            "--save_path", str(out_dir),
        ]
        # Pass model paths if repo supports CLI override
        wan_dir = shared / "Wan2.1-Fun-1.3B-InP"
        wav2vec_dir = shared / "wav2vec2-base-960h"
        if wan_dir.is_dir():
            cmd += ["--model_name", str(wan_dir)]
        if wav2vec_dir.is_dir():
            cmd += ["--wav2vec_model_dir", str(wav2vec_dir)]
        if ckpt_dir.is_dir():
            cmd += ["--transformer_path", str(ckpt_dir)]
        _run_sub(cmd, cwd=str(repo))
    else:
        infer_py = repo / ("infer_acc.py" if (ver == "v1_acc" and (repo / "infer_acc.py").is_file()) else "infer.py")
        cmd = [
            sys.executable, str(infer_py),
            "--image_path", str(cfg["source_path"]),
            "--audio_path", str(cfg["audio_path"]),
            "--steps", str(int(cfg.get("steps", 20))),
            "--cfg", str(float(cfg.get("audio_cfg", 2.5))),
            "--output_dir", str(out_dir),
        ]
        _run_sub(cmd, cwd=str(repo))

    found = _pick_latest_mp4(out_dir, t0) or _pick_latest_mp4(repo / "outputs", t0)
    if not found:
        raise RuntimeError("EchoMimic 推理结束但未找到输出 MP4")
    shutil.copy2(found, out_p)
    shutil.rmtree(out_dir, ignore_errors=True)
    return out_p


def _run_hallo(cfg: dict[str, Any]) -> Path:
    repo = Path(cfg["repo_dir"])
    out_p = Path(cfg["output_path"])
    infer_py = repo / "scripts" / "inference.py"
    if not infer_py.is_file():
        infer_py = repo / "inference.py"
    cmd = [
        sys.executable, str(infer_py),
        "--source_image", str(cfg["source_path"]),
        "--driving_audio", str(cfg["audio_path"]),
        "--output", str(out_p),
        "--inference_steps", str(int(cfg.get("steps", 25))),
        "--cfg_scale", str(float(cfg.get("audio_cfg", 3.5))),
    ]
    _run_sub(cmd, cwd=str(repo))
    return out_p


def _run_infinitetalk(cfg: dict[str, Any]) -> Path:
    repo = Path(cfg["repo_dir"])
    ckpt_dir = Path(cfg["checkpoint_dir"])
    shared = Path(cfg["shared_dir"])
    ver = str(cfg.get("version") or "single_480")
    out_p = Path(cfg["output_path"])
    res_tag = "infinitetalk-720" if "720" in ver else "infinitetalk-480"
    wan_dir = shared / ("Wan2.1-I2V-14B-720P" if "720" in ver else "Wan2.1-I2V-14B-480P")
    wav2vec_dir = shared / "chinese-wav2vec2-base"

    inp_json = Path(tempfile.mktemp(suffix="_it_input.json"))
    inp_json.write_text(
        json.dumps(
            {
                "prompt": str(cfg.get("prompt") or "A person talking naturally with expressive facial movements."),
                "cond_video": str(cfg["source_path"]),
                "cond_audio": {"person1": str(cfg["audio_path"])},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    try:
        out_prefix = str(out_p.with_suffix(""))
        cmd = [
            sys.executable, str(repo / "generate_infinitetalk.py"),
            "--ckpt_dir", str(wan_dir),
            "--wav2vec_dir", str(wav2vec_dir),
            "--infinitetalk_dir", str(ckpt_dir),
            "--input_json", str(inp_json),
            "--size", res_tag,
            "--sample_steps", str(int(cfg.get("steps", 20))),
            "--sample_audio_guide_scale", str(float(cfg.get("audio_cfg", 4.0))),
            "--sample_text_guide_scale", str(float(cfg.get("visual_cfg", 5.0))),
            "--mode", "streaming",
            "--save_file", out_prefix,
        ]
        if cfg.get("low_vram"):
            cmd += ["--offload_model", "True"]
        _run_sub(cmd, cwd=str(repo))
        if not out_p.is_file():
            cand = Path(out_prefix + ".mp4")
            if cand.is_file():
                shutil.copy2(cand, out_p)
        return out_p
    finally:
        inp_json.unlink(missing_ok=True)


def main() -> int:
    if len(sys.argv) < 2:
        print("Usage: digital_human_worker.py <job.json>", file=sys.stderr)
        return 2
    cfg = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    eng = str(cfg.get("engine") or "")
    _progress(18, f"已加载 {eng} 运行时，准备推理...")
    dispatch = {
        "latentsync": _run_latentsync,
        "liveportrait": _run_liveportrait,
        "echomimic": _run_echomimic,
        "hallo": _run_hallo,
        "infinitetalk": _run_infinitetalk,
    }
    fn = dispatch.get(eng)
    if not fn:
        raise ValueError(f"Unsupported digital human engine: {eng}")
    out = fn(cfg)
    if not out.is_file():
        raise RuntimeError(f"未生成预期输出文件：{out}")
    _progress(95, "数字人视频推理完成！")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
