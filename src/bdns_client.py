# -*- coding: utf-8 -*-
"""
Cliente de la API pública de la Base de Datos Nacional de Subvenciones (BDNS / infosubvenciones.es).
Documentación oficial: https://www.infosubvenciones.es/bdnstrans/doc/swagger
Acceso libre y sin clave. Se hace una petición cada ~0,8 s para no saturar el servicio.
"""

import datetime
import json
import time
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None

FICHA_URL = "https://www.infosubvenciones.es/bdnstrans/GE/es/convocatorias/{num}"
DOC_URL = "https://www.infosubvenciones.es/bdnstrans/api/convocatorias/documentos?idDocumento={id}"


class BdnsClient:
    def __init__(self, cfg: Dict[str, Any], getter: Optional[Callable[[str], Any]] = None):
        self.cfg = cfg
        self.base = cfg.get("api_base", "https://www.infosubvenciones.es/bdnstrans/api").rstrip("/")
        self.delay_s = float(cfg.get("delay_s", 0.8))
        self.getter = getter
        self.errors: List[str] = []
        self.requests_made = 0
        self.session = requests.Session() if requests else None
        if self.session:
            self.session.headers.update({"User-Agent": "RadarAyudasCasa/1.0 (uso personal)", "Accept": "application/json"})

    def _get_json(self, path: str, params: Dict[str, Any]) -> Any:
        url = f"{self.base}{path}?" + urllib.parse.urlencode(params, doseq=False)
        time.sleep(self.delay_s)
        self.requests_made += 1
        if self.getter:
            return self.getter(url)
        if self.session:
            r = self.session.get(url, timeout=30)
            r.raise_for_status()
            return r.json()
        with urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": "application/json"}), timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))

    def sweep(self, tipos_beneficiario: List[int], regiones: List[int], fecha_desde: datetime.date) -> List[Dict[str, Any]]:
        """
        Trae TODAS las convocatorias registradas desde `fecha_desde` que admiten esos tipos de
        beneficiario en esas regiones de impacto. Sin palabras clave: el filtrado se hace después,
        aquí, para que no se escape nada por no haber acertado con el término de búsqueda.
        """
        out: List[Dict[str, Any]] = []
        max_pages = int(self.cfg.get("max_paginas", 8))
        for page in range(max_pages):
            params = {
                "vpd": "GE",
                "page": page,
                "pageSize": int(self.cfg.get("page_size", 500)),
                "order": "numeroConvocatoria",
                "direccion": "desc",
                "fechaDesde": fecha_desde.strftime("%d/%m/%Y"),
                "tiposBeneficiario": ",".join(str(t) for t in tipos_beneficiario),
                "regiones": ",".join(str(r) for r in regiones),
            }
            data = self._get_json("/convocatorias/busqueda", params)
            content = (data or {}).get("content") or []
            out.extend(content)
            if (data or {}).get("last", True) or not content:
                break
        return out

    def detail(self, num_conv: str) -> Dict[str, Any]:
        return self._get_json("/convocatorias", {"vpd": "GE", "numConv": num_conv}) or {}
