"""Fotogrammi per Haiku: un foglio 3x3 dalla finestra candidata (video a 360p, solo quel pezzo)."""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from .config import log
from .media import run_ffmpeg

COLS, ROWS = 3, 3
CELL_W, CELL_H = 426, 240


def contact_sheet(url: str, start: float, dur: float, out_path: Path) -> list[float] | None:
    """Salva in out_path una griglia di 9 fotogrammi distribuiti nella finestra.

    Ritorna i tempi (secondi relativi alla finestra) di ogni fotogramma, in ordine di lettura.
    """
    from .render import download_section

    n = COLS * ROWS
    step = dur / n
    tmp = Path(tempfile.mkdtemp(prefix="frames_"))
    try:
        src = download_section(url, start, dur, tmp, 360)
        vf = (f"fps=1/{step:.3f},scale={CELL_W}:{CELL_H}:force_original_aspect_ratio=decrease,"
              f"pad={CELL_W}:{CELL_H}:(ow-iw)/2:(oh-ih)/2,tile={COLS}x{ROWS}")
        run_ffmpeg(["-i", str(src), "-vf", vf, "-frames:v", "1", "-q:v", "4", str(out_path)], timeout=300)
        return [round(i * step, 1) for i in range(n)]
    except Exception as ex:
        log.warning("Fotogrammi non disponibili (%s): Haiku giudica solo dal testo", str(ex)[:150])
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
