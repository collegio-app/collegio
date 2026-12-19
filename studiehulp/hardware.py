"""Hardwarecheck: welke rekenkracht heeft deze computer en hoe transcriberen we daar het snelst mee?

De transcriptie draait op faster-whisper (CTranslate2). Die kan rekenen op:
  - een NVIDIA-kaart via CUDA (veruit het snelst), of
  - de processor (CPU), met int8 en zoveel threads als er fysieke kernen zijn.
AMD Radeon- en Intel-kaarten (en NPU's) worden door deze motor niet ondersteund; die computers krijgen het
snelste CPU-profiel en een eerlijke uitleg. De check is goedkoop en wordt per app-start één keer gedaan.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

GEEN_CONSOLE = 0x08000000 if sys.platform == "win32" else 0
_CACHE: dict | None = None


def _ps_json(script: str, timeout: int = 20):
    try:
        uit = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True,
                             timeout=timeout, creationflags=GEEN_CONSOLE)
        tekst = (uit.stdout or "").strip()
        return json.loads(tekst) if tekst else None
    except Exception:  # noqa: BLE001
        return None


def _soort(naam: str) -> str:
    n = naam.lower()
    if "nvidia" in n or "geforce" in n or "quadro" in n or "rtx" in n:
        return "nvidia"
    if "amd" in n or "radeon" in n:
        return "amd"
    if "intel" in n:
        return "intel"
    if "qualcomm" in n or "adreno" in n:
        return "qualcomm"
    if "microsoft basic" in n or "remote" in n or "virtual" in n:
        return "virtueel"
    return "anders"


def _nvidia_smi() -> list[dict]:
    try:
        uit = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total,compute_cap,driver_version",
                              "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=10,
                             creationflags=GEEN_CONSOLE)
        if uit.returncode != 0:
            return []
        kaarten = []
        for regel in uit.stdout.strip().splitlines():
            d = [x.strip() for x in regel.split(",")]
            if len(d) >= 4:
                kaarten.append({"naam": d[0], "vram_mb": int(float(d[1] or 0)), "compute_cap": d[2], "driver": d[3]})
        return kaarten
    except Exception:  # noqa: BLE001
        return []


def _cuda() -> dict:
    """Of CTranslate2 echt op de NVIDIA-kaart kan rekenen, en met welke precisies."""
    try:
        from .transcribe import _cuda_dlls_windows
        _cuda_dlls_windows()
        import ctranslate2
        n = ctranslate2.get_cuda_device_count()
        typen = sorted(ctranslate2.get_supported_compute_types("cuda")) if n else []
        return {"werkt": n > 0, "typen": typen}
    except Exception as e:  # noqa: BLE001
        return {"werkt": False, "typen": [], "fout": str(e)[:200]}


def _cpu_typen() -> list[str]:
    try:
        import ctranslate2
        return sorted(ctranslate2.get_supported_compute_types("cpu"))
    except Exception:  # noqa: BLE001
        return []


def _op_accu() -> bool | None:
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        class SPS(ctypes.Structure):
            _fields_ = [("ACLineStatus", ctypes.c_byte), ("BatteryFlag", ctypes.c_byte),
                        ("BatteryLifePercent", ctypes.c_byte), ("SystemStatusFlag", ctypes.c_byte),
                        ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]
        s = SPS()
        if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)):
            return None
        if s.BatteryFlag == -128 or s.BatteryFlag == 128:   # geen accu
            return None
        return s.ACLineStatus == 0
    except Exception:  # noqa: BLE001
        return None


def detecteer() -> dict:
    """Ruwe gegevens over deze computer."""
    info: dict = {"platform": sys.platform, "gpus": [], "cpu": {}, "ram_gb": None, "accu": None}
    logisch = os.cpu_count() or 2
    info["cpu"] = {"naam": "", "kernen": max(1, logisch // 2), "threads": logisch}
    if sys.platform == "win32":
        d = _ps_json(
            "$g = @(Get-CimInstance Win32_VideoController | Select-Object Name, AdapterRAM, DriverVersion);"
            "$p = Get-CimInstance Win32_Processor | Select-Object -First 1 Name, NumberOfCores, NumberOfLogicalProcessors;"
            "$m = (Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory;"
            "$b = @(Get-CimInstance Win32_Battery).Count;"
            "@{gpus=$g; cpu=$p; ram=$m; accu=$b} | ConvertTo-Json -Depth 3 -Compress")
        if d:
            for g in d.get("gpus") or []:
                naam = (g.get("Name") or "").strip()
                if naam:
                    ram = g.get("AdapterRAM") or 0
                    info["gpus"].append({"naam": naam, "soort": _soort(naam),
                                         "vram_mb": int(ram) // 2**20 if ram and ram > 0 else None,
                                         "driver": g.get("DriverVersion") or ""})
            p = d.get("cpu") or {}
            info["cpu"] = {"naam": (p.get("Name") or "").strip(), "kernen": int(p.get("NumberOfCores") or info["cpu"]["kernen"]),
                           "threads": int(p.get("NumberOfLogicalProcessors") or logisch)}
            if d.get("ram"):
                info["ram_gb"] = round(int(d["ram"]) / 2**30, 1)
            info["heeft_accu"] = bool(d.get("accu"))
    elif sys.platform == "darwin":
        info["gpus"].append({"naam": "Apple GPU", "soort": "apple", "vram_mb": None, "driver": ""})
    else:
        try:
            info["ram_gb"] = round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30, 1)
        except (ValueError, OSError, AttributeError):
            pass
    # NVIDIA: echte cijfers (Win32 kapt videogeheugen af op 4 GB)
    for k in _nvidia_smi():
        bestaand = next((g for g in info["gpus"] if g["soort"] == "nvidia"), None)
        if bestaand:
            bestaand.update(vram_mb=k["vram_mb"], compute_cap=k["compute_cap"], driver=k["driver"])
        else:
            info["gpus"].append({"naam": k["naam"], "soort": "nvidia", **{x: k[x] for x in ("vram_mb", "compute_cap", "driver")}})
    info["cuda"] = _cuda() if any(g["soort"] == "nvidia" for g in info["gpus"]) else {"werkt": False, "typen": []}
    info["cpu_typen"] = _cpu_typen()
    info["accu"] = _op_accu()
    info["tijd"] = time.strftime("%Y-%m-%d %H:%M")
    return info


def profiel(info: dict) -> dict:
    """Kiest de snelste instellingen die op deze computer betrouwbaar werken."""
    nv = next((g for g in info["gpus"] if g["soort"] == "nvidia"), None)
    andere = [g for g in info["gpus"] if g["soort"] in ("amd", "intel", "qualcomm", "apple")]
    kernen = max(1, int(info["cpu"].get("kernen") or 2))
    ram = info.get("ram_gb") or 8
    advies: list[str] = []

    if nv and info["cuda"]["werkt"]:
        vram = nv.get("vram_mb") or 4096
        typen = set(info["cuda"]["typen"])
        if vram >= 6000 and "float16" in typen:
            precisie, uitleg = "float16", "volle snelheid"
        elif "int8_float16" in typen:
            precisie, uitleg = "int8_float16", "zuinig met videogeheugen"
        else:
            precisie, uitleg = "int8", "oudere kaart: int8"
        model = "large-v3-turbo" if vram >= 2500 else "small"
        if vram < 2500:
            advies.append("Je videokaart heeft weinig geheugen; het kleinere model 'small' wordt gebruikt (iets minder nauwkeurig).")
        return {"apparaat": "cuda", "model": model, "precisie": precisie, "beam_size": 5, "threads": 0,
                "naam": f"NVIDIA-kaart ({nv['naam']})", "uitleg": f"Transcriberen op de videokaart, {uitleg}.",
                "snelheid": "snel", "advies": advies}

    if nv and not info["cuda"]["werkt"]:
        advies.append("Er zit een NVIDIA-kaart in, maar de GPU-onderdelen werken nog niet. Sluit Collegio en dubbelklik "
                      "Bijwerken.bat; die installeert ze. Werk zo nodig ook je NVIDIA-stuurprogramma bij.")
    for g in andere:
        if g["soort"] in ("amd", "intel"):
            advies.append(f"{g['naam']}: de transcriptiemotor kan (nog) niet rekenen op {g['soort'].upper() if g['soort'] == 'amd' else 'Intel'}-kaarten, "
                          "dus de processor doet het werk, met de snelste instellingen hiervoor.")
        elif g["soort"] == "apple":
            advies.append("Op een Mac rekent de transcriptie op de processor; de Apple-GPU wordt niet gebruikt.")

    # Alleen de processor
    threads = max(1, min(kernen, 16))
    if info.get("accu"):
        threads = max(1, threads // 2)
        advies.append("Je laptop draait op de accu: Collegio gebruikt de helft van de kernen. Met de lader aan gaat het sneller.")
    if ram < 6:
        model, beam = "small", 2
        advies.append("Weinig werkgeheugen: het kleinere model 'small' wordt gebruikt (sneller, iets minder nauwkeurig).")
    elif kernen <= 2:
        model, beam = "small", 1
        advies.append(f"Met {kernen} {'kern' if kernen == 1 else 'kernen'} gaat transcriberen traag; daarom het kleinere model 'small'.")
    else:
        model, beam = "large-v3-turbo", 1 if kernen < 6 else 2
    if info.get("cpu_typen") and "int8" not in info["cpu_typen"]:
        precisie = "float32"
    else:
        precisie = "int8"
    tempo = "traag" if kernen < 6 else "redelijk"
    return {"apparaat": "cpu", "model": model, "precisie": precisie, "beam_size": beam, "threads": threads,
            "naam": f"Processor ({info['cpu'].get('naam') or str(kernen) + (' kern' if kernen == 1 else ' kernen')})",
            "uitleg": f"Transcriberen op de processor met {threads} {'kern' if threads == 1 else 'kernen'}, {precisie}, beam {beam}.",
            "snelheid": tempo, "advies": advies}


def check(opnieuw: bool = False) -> dict:
    """Detectie plus gekozen profiel; per app-start één keer (opnieuw=True forceert)."""
    global _CACHE
    if _CACHE is None or opnieuw:
        info = detecteer()
        _CACHE = {"info": info, "profiel": profiel(info)}
    else:   # accu kan veranderen; dat is goedkoop om te herzien
        a = _op_accu()
        if a != _CACHE["info"].get("accu"):
            _CACHE["info"]["accu"] = a
            _CACHE["profiel"] = profiel(_CACHE["info"])
    return _CACHE


def instellingen(cfg) -> dict:
    """Wat de transcriptie gebruikt: het automatische profiel, tenzij de gebruiker in config.toml iets vastzette."""
    t = (cfg.extra or {}).get("transcriptie", {})
    if str(t.get("optimaliseren", "auto")).lower() in ("uit", "nee", "false", "0"):
        return {"apparaat": cfg.apparaat, "model": cfg.model, "precisie": cfg.rekenprecisie, "beam_size": cfg.beam_size,
                "threads": 0, "auto": False}
    p = dict(check()["profiel"])
    if cfg.apparaat == "cpu":                      # bewust op de processor gezet
        p.update(apparaat="cpu", precisie="int8")
    p["auto"] = True
    return p
