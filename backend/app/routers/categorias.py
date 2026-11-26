"""Catálogo de categorias e um classificador que se pode testar sem gastar job."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..pipeline import categorias as cat

router = APIRouter(prefix="/api/categorias", tags=["categorias"])


@router.get("")
def catalog():
    return {"temas": [{"key": k, "label": v["label"]} for k, v in cat.TEMAS.items()],
            "categorias": cat.catalog()}


class ClassifyRequest(BaseModel):
    text: str = ""
    url: str = ""
    has_video: bool = True


@router.post("/classificar")
def classify(request: ClassifyRequest):
    """Mostra o que a categoria automática decidiria, sem criar nada.

    Com `url`, sonda o post (sem baixar o vídeo) e classifica pelo texto dele.
    """
    probed: dict = {}
    if request.url.strip():
        probed = cat.probe(request.url.strip())
        if not probed:
            raise HTTPException(400, "Não consegui ler esse post.")
    text = "\n".join(p for p in (probed.get("title", ""),
                                 probed.get("description", ""),
                                 request.text) if p)
    result = cat.classify(text, has_video=request.has_video)
    return {"categoria": result.categoria, "tema": result.tema,
            "tipo": result.tipo, "score": result.score, "motivo": result.motivo,
            "handle": probed.get("handle", ""), "titulo": probed.get("title", ""),
            "defaults": result.defaults}
