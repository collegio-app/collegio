"""Transcriptie met faster-whisper, lokaal op de GPU (of CPU als terugval).

Er wordt niets versneld afgespeeld: het model verwerkt het bestand als data, zo snel als de
hardware toelaat. Stiltes worden overgeslagen met VAD. Vakjargon gaat als 'hotwords' mee, zodat
termen als 'Haviltex' of 'art. 6:162 BW' beter gespeld worden.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Callable, Iterator

from .config import Config

# Onschuldige Hugging Face-meldingen (symlinks op Windows, geen token) onderdrukken.
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
import logging
import warnings
logging.getLogger("huggingface_hub").setLevel(logging.ERROR)
warnings.filterwarnings("ignore", module="huggingface_hub")


def _cuda_dlls_windows() -> None:
    """Op Windows liggen cuBLAS/cuDNN (pip-pakketten nvidia-*) niet op het zoekpad. Zet ze erop."""
    if sys.platform != "win32":
        return
    try:
        import nvidia  # type: ignore
    except ImportError:
        return
    for basis in getattr(nvidia, "__path__", []):
        for bin_map in Path(basis).glob("*/bin"):
            try:
                os.add_dll_directory(str(bin_map))
            except OSError:
                pass
            os.environ["PATH"] = str(bin_map) + os.pathsep + os.environ.get("PATH", "")


def cuda_beschikbaar() -> bool:
    _cuda_dlls_windows()
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


_MODEL_CACHE: dict[tuple, object] = {}


def laad_model(cfg: Config, log: Callable[[str], None] = print):
    _cuda_dlls_windows()
    from faster_whisper import WhisperModel

    from .hardware import instellingen
    try:
        p = instellingen(cfg)
    except Exception:  # noqa: BLE001 - check mag de transcriptie nooit blokkeren
        p = {"apparaat": cfg.apparaat, "model": cfg.model, "precisie": cfg.rekenprecisie, "threads": 0, "auto": False}
    pogingen: list[tuple[str, str, str]] = []
    if p["apparaat"] in ("auto", "cuda") and cuda_beschikbaar():
        pogingen.append(("cuda", p["precisie"] if p["apparaat"] == "cuda" else cfg.rekenprecisie, p["model"]))
    if p["apparaat"] in ("auto", "cpu") or not pogingen:
        pogingen.append(("cpu", "int8", cfg.model if p["apparaat"] == "cuda" else p["model"]))
    threads = int(p.get("threads") or 0)

    laatste_fout: Exception | None = None
    for apparaat, precisie, modelnaam in pogingen:
        sleutel = (modelnaam, apparaat, precisie, threads)
        if sleutel in _MODEL_CACHE:
            return _MODEL_CACHE[sleutel], apparaat
        try:
            log(f"Model laden: {modelnaam} op {apparaat} ({precisie}{f', {threads} kernen' if apparaat == 'cpu' and threads else ''})."
                " De eerste keer wordt het gedownload (~1,5 GB).")
            model = WhisperModel(modelnaam, device=apparaat, compute_type=precisie, cpu_threads=threads if apparaat == "cpu" else 0)
            _MODEL_CACHE[sleutel] = model
            return model, apparaat
        except Exception as e:  # bijv. te weinig videogeheugen of ontbrekende CUDA-bibliotheken
            log(f"Laden op {apparaat} mislukt: {e}")
            laatste_fout = e
    raise RuntimeError(f"Kon het transcriptiemodel niet laden: {laatste_fout}")


def lees_audio(pad: Path, sampling_rate: int = 16000):
    """Audio decoderen naar 16 kHz mono float32 (wat Whisper verwacht).

    Eigen implementatie i.p.v. faster_whisper.decode_audio: die geeft 'metadata_errors' mee aan av.open,
    en dat argument bestaat niet meer in nieuwere PyAV-versies.
    """
    import av
    import numpy as np

    resampler = av.AudioResampler(format="s16", layout="mono", rate=sampling_rate)
    stukken = []
    with av.open(str(pad), mode="r") as container:
        if not container.streams.audio:
            raise ValueError(f"{pad.name} bevat geen audiospoor")
        stream = container.streams.audio[0]
        stream.thread_type = "AUTO"
        for frame in container.decode(stream):
            frame.pts = None
            for uit in resampler.resample(frame):
                stukken.append(uit.to_ndarray().reshape(-1))
        for uit in resampler.resample(None):  # restje uit de resampler
            stukken.append(uit.to_ndarray().reshape(-1))
    if not stukken:
        raise ValueError(f"Geen audio gevonden in {pad.name}")
    return np.concatenate(stukken).astype(np.float32) / 32768.0


def _beam(cfg: Config, apparaat: str) -> int:
    """Op de GPU de ingestelde beam; op de processor die van het profiel (scheelt veel tijd)."""
    if apparaat != "cpu":
        return cfg.beam_size
    try:
        from .hardware import instellingen
        p = instellingen(cfg)
        return int(p["beam_size"]) if p.get("auto") else cfg.beam_size
    except Exception:  # noqa: BLE001
        return cfg.beam_size


def transcribeer(
    pad: Path,
    cfg: Config,
    jargon: str = "",
    log: Callable[[str], None] = print,
) -> tuple[float, Iterator[tuple[float, float, str]]]:
    """Geeft (totale duur in s, generator van (start, eind, tekst)). De generator levert
    segmenten terwijl de transcriptie loopt, zodat voortgang zichtbaar is."""
    model, apparaat = laad_model(cfg, log)
    log(f"Audio inlezen: {pad.name}")
    audio = lees_audio(pad)
    segmenten, info = model.transcribe(
        audio,
        language=cfg.taal,
        beam_size=_beam(cfg, apparaat),
        vad_filter=cfg.vad,
        vad_parameters={"min_silence_duration_ms": 700},
        # Voorkomt dat één fout zich door een heel college herhaalt (bekende Whisper-valkuil).
        condition_on_previous_text=False,
        hotwords=jargon or None,
    )

    def gen() -> Iterator[tuple[float, float, str]]:
        for s in segmenten:
            tekst = s.text.strip()
            if tekst:
                yield float(s.start), float(s.end), tekst

    return float(info.duration), gen()
