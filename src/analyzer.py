# -*- coding: utf-8 -*-
"""
Decide si una convocatoria de la BDNS encaja con el perfil de Sergio y la puntúa (0-100).

Mira cuatro cosas:
1. ÁMBITO: estatal, Comunitat Valenciana, Diputación de Alicante o su municipio. Las ayudas
   municipales de otros pueblos no las puede pedir, así que se descartan.
2. QUIÉN PUEDE PEDIRLA: la lista oficial de beneficiarios tiene que incluir personas físicas
   que no desarrollan actividad económica (o no especificar nada). Las de autónomos se marcan
   aparte, por si le compensa darse de alta.
3. TEMA: una o varias de las categorías de config.json (casa, agua, finca, catástrofes,
   formación, cultura...).
4. PLAZO: abierta, próxima, sin fecha clara o cerrada. Se calcula con las fechas reales, no con
   el indicador "abierto" de la BDNS, que a veces no se actualiza.

Además aplica las exclusiones de perfil: duras (descartan) y blandas (bajan la nota y avisan).
"""

import datetime
import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

PARTICULARES = "PERSONAS FISICAS QUE NO DESARROLLAN ACTIVIDAD ECONOMICA"
SIN_INFO = "SIN INFORMACION ESPECIFICA"
AUTONOMOS = "PYME Y PERSONAS FISICAS QUE DESARROLLAN ACTIVIDAD ECONOMICA"
CAT_GENERICA = "Vivienda (general)"


def norm(text: str) -> str:
    t = unicodedata.normalize("NFD", text or "")
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", t.lower()).strip()


def parse_date(s: Optional[str]) -> Optional[datetime.date]:
    if not s:
        return None
    try:
        return datetime.date.fromisoformat(s[:10])
    except ValueError:
        m = re.search(r"(\d{2})/(\d{2})/(\d{4})", s)
        if m:
            return datetime.date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    return None


def _grupos(d: Optional[Dict[str, Any]]) -> Dict[str, List[str]]:
    """Convierte un bloque de config (motivo -> palabras) en algo usable, saltando las notas."""
    out: Dict[str, List[str]] = {}
    for k, v in (d or {}).items():
        if k.startswith("_") or not isinstance(v, list):
            continue
        out[k] = [norm(w) for w in v if w]
    return out


class AidAnalyzer:
    def __init__(self, config: Dict[str, Any], today: Optional[datetime.date] = None):
        self.config = config
        self.today = today or datetime.date.today()
        self.categorias = {
            k: {"icono": v.get("icono", "•"), "palabras": [norm(w) for w in v.get("palabras", [])]}
            for k, v in (config.get("categorias") or {}).items()
            if not k.startswith("_")
        }
        self.duras = _grupos(config.get("exclusiones_duras"))
        self.blandas = _grupos(config.get("exclusiones_blandas"))
        amb = config.get("ambito") or {}
        self.amb_estado = bool(amb.get("estado", True))
        self.amb_cv = bool(amb.get("comunidad_valenciana", True))
        self.amb_dip = bool(amb.get("diputacion_alicante", True))
        self.municipios = [norm(m) for m in amb.get("municipios", [])]
        self.umbral = int(config.get("umbral_relevancia", 45))

    # ------------------------------------------------------------------ plazo
    def plazo(self, d: Dict[str, Any]) -> Tuple[str, Optional[int], str]:
        ini = parse_date(d.get("fechaInicioSolicitud"))
        fin = parse_date(d.get("fechaFinSolicitud")) or parse_date(d.get("textFin"))
        txt_ini = (d.get("textInicio") or "").strip()
        txt_fin = (d.get("textFin") or "").strip()
        if fin and fin < self.today:
            return "cerrada", None, f"Cerró el {fin.strftime('%d/%m/%Y')}"
        if ini and ini > self.today:
            extra = f" · cierra el {fin.strftime('%d/%m/%Y')}" if fin else (f" · {txt_fin}" if txt_fin else "")
            return "proxima", (fin - self.today).days if fin else None, f"Abre el {ini.strftime('%d/%m/%Y')}{extra}"
        if fin:
            return "abierta", (fin - self.today).days, f"Hasta el {fin.strftime('%d/%m/%Y')}"
        if d.get("abierto"):
            return "abierta", None, txt_fin or "Abierta (sin fecha de cierre publicada)"
        txt = " · ".join(x for x in (txt_ini and f"Inicio: {txt_ini}", txt_fin and f"Fin: {txt_fin}") if x)
        return "sin_fecha", None, txt or "Plazo no indicado en la BDNS: consulta las bases"

    # --------------------------------------------------------------- ámbito
    def ambito(self, d: Dict[str, Any]) -> Tuple[bool, str, int]:
        org = d.get("organo") or {}
        n1 = norm(org.get("nivel1", ""))
        n2 = norm(org.get("nivel2", ""))
        n3 = norm(org.get("nivel3", ""))
        if n1 == "estado":
            return (self.amb_estado, "Estatal", 5) if self.amb_estado else (False, "Estatal (desactivado)", 0)
        if n1 == "autonomica":
            if "valencia" in n2:
                return (self.amb_cv, "Comunitat Valenciana", 10) if self.amb_cv else (False, "CV (desactivado)", 0)
            return False, f"Otra comunidad ({org.get('nivel2', '')})", 0
        if n1 == "local":
            for m in self.municipios:
                if m and (m == n2 or n2.startswith(m)):
                    return True, f"Ayuntamiento de {org.get('nivel2', '').title()}", 15
            if "diputaci" in n2 and "alicante" in (n2 + " " + n3):
                return (self.amb_dip, "Diputación de Alicante", 10) if self.amb_dip else (False, "Diputación (desactivado)", 0)
            return False, f"Otro municipio ({org.get('nivel2', '')})", 0
        return False, f"Otro organismo ({org.get('nivel1', '') or 'sin especificar'})", 0

    # ------------------------------------------------------- tema y descartes
    def categorias_de(self, texto: str) -> List[str]:
        """Busca con límite de palabra: así 'concurso' no cuenta como 'curso', ni 'jaula' como 'aula'."""
        t = norm(texto)
        return [
            nombre
            for nombre, c in self.categorias.items()
            if any(re.search(r"\b" + re.escape(w), t) for w in c["palabras"])
        ]

    @staticmethod
    def _busca(grupos: Dict[str, List[str]], texto: str) -> List[str]:
        t = norm(texto)
        return [motivo for motivo, palabras in grupos.items() if any(re.search(r"\b" + re.escape(w), t) for w in palabras)]

    def worth_detail(self, pre: Dict[str, Any]) -> bool:
        """¿Merece la pena gastar una petición en descargar la ficha completa?"""
        titulo = pre.get("descripcion") or ""
        if not self.ambito(pre)[0]:
            return False
        if not self.categorias_de(titulo):
            return False
        return not self._busca(self.duras, titulo)

    # ------------------------------------------------------------------ todo
    def analyze(self, d: Dict[str, Any], requiere_autonomo: bool = False, sin_ficha: bool = False) -> Dict[str, Any]:
        titulo = (d.get("descripcion") or "").strip()
        cats = self.categorias_de(titulo)
        fuertes = [c for c in cats if c != CAT_GENERICA]
        duras = self._busca(self.duras, titulo)
        blandas = self._busca(self.blandas, titulo)

        benef = [b.get("descripcion", "") for b in (d.get("tiposBeneficiarios") or [])]
        benef_n = [norm(b) for b in benef]
        admite_particulares = (not benef) or any(norm(PARTICULARES) in b or norm(SIN_INFO) in b for b in benef_n)
        solo_autonomos = bool(benef) and not admite_particulares and any(norm(AUTONOMOS) in b for b in benef_n)
        requiere_autonomo = requiere_autonomo or solo_autonomos

        ambito_ok, ambito_txt, ambito_pts = self.ambito(d)
        estado, dias, plazo_txt = ("sin_fecha", None, "Ficha no descargada (ya descartada por título u organismo)") if sin_ficha else self.plazo(d)

        score = 0
        motivos: List[str] = []
        if fuertes:
            score += 30 + 8 * (len(fuertes) - 1)
            motivos.append("Encaja en: " + ", ".join(fuertes))
        if CAT_GENERICA in cats:
            score += 8 if fuertes else 15
            if not fuertes:
                motivos.append("Relación general con vivienda: mira si cubre tu caso")
        if admite_particulares:
            score += 20
            if any(norm(PARTICULARES) in b for b in benef_n):
                motivos.append("Admite particulares")
        elif requiere_autonomo:
            score += 6
            motivos.append("Solo para autónomos: tendrías que darte de alta")
        score += ambito_pts
        score += {"abierta": 15, "proxima": 12, "sin_fecha": 4}.get(estado, 0)
        score -= 25 * len(blandas)
        score -= 35 * len(duras)
        score = max(0, min(100, score))

        puede_pedirla = admite_particulares or requiere_autonomo
        relevante = (
            not sin_ficha
            and ambito_ok
            and puede_pedirla
            and estado != "cerrada"
            and not duras
            and bool(cats)
            and score >= self.umbral
        )

        descarte = None
        if not relevante:
            if duras:
                descarte = duras[0]
            elif not cats:
                descarte = "No trata de tus temas"
            elif not ambito_ok:
                descarte = ambito_txt
            elif estado == "cerrada":
                descarte = plazo_txt
            elif not puede_pedirla:
                descarte = "No la pueden pedir particulares ni autónomos"
            else:
                descarte = "Encaja poco con tu perfil"

        num = str(d.get("codigoBDNS") or d.get("numeroConvocatoria") or "")
        docs = [
            {
                "titulo": (x.get("descripcion") or x.get("nombreFic") or "Documento").strip(),
                "url": f"https://www.infosubvenciones.es/bdnstrans/api/convocatorias/documentos?idDocumento={x.get('id')}",
            }
            for x in (d.get("documentos") or [])[:6]
            if x.get("id")
        ]
        org = d.get("organo") or {}
        icono = self.categorias.get(fuertes[0] if fuertes else (cats[0] if cats else ""), {}).get("icono", "•")
        return {
            "id": num,
            "titulo": titulo,
            "organismo": " · ".join(x for x in (org.get("nivel2"), org.get("nivel3")) if x),
            "nivel": org.get("nivel1", ""),
            "ambito": ambito_txt,
            "fecha_registro": d.get("fechaRecepcion"),
            "estado": estado,
            "dias_para_cierre": dias,
            "plazo": plazo_txt,
            "presupuesto_eur": d.get("presupuestoTotal"),
            "beneficiarios": benef,
            "categorias": cats,
            "icono": icono,
            "requiere_autonomo": requiere_autonomo,
            "avisos": blandas,
            "score": score,
            "motivos": motivos,
            "relevante": relevante,
            "descarte": descarte,
            "ficha_url": f"https://www.infosubvenciones.es/bdnstrans/GE/es/convocatorias/{num}",
            "bases_url": (d.get("urlBasesReguladoras") or "").replace(" ", "") or None,
            "sede_url": d.get("sedeElectronica") or None,
            "documentos": docs,
            "mrr": bool(d.get("mrr")),
        }
