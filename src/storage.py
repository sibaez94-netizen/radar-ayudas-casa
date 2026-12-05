# -*- coding: utf-8 -*-
"""Memoria del radar en SQLite (data/ayudas.db) y exportación del panel web (docs/data/)."""

import datetime
import json
import os
import sqlite3
from typing import Any, Dict, List, Optional


class AidStorage:
    def __init__(self, db_path: Optional[str] = None, docs_data_dir: Optional[str] = None):
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.db_path = db_path or os.path.join(base, "data", "ayudas.db")
        self.docs_data_dir = docs_data_dir or os.path.join(base, "docs", "data")
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        os.makedirs(self.docs_data_dir, exist_ok=True)
        with self._connect() as c:
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS convocatorias (
                    id TEXT PRIMARY KEY,
                    detalle_json TEXT,
                    analisis_json TEXT,
                    detalle_fetched_at TEXT,
                    first_seen_at TEXT,
                    last_seen_at TEXT,
                    relevante INTEGER DEFAULT 0,
                    avisos_enviados TEXT DEFAULT '[]'
                );
                CREATE TABLE IF NOT EXISTS runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ran_at TEXT,
                    busquedas INTEGER,
                    convocatorias_vistas INTEGER,
                    detalles_descargados INTEGER,
                    relevantes INTEGER,
                    nuevas INTEGER,
                    errores_json TEXT
                );
                """
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    @staticmethod
    def now() -> str:
        return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def cached_detail(self, num: str, max_age_days: int) -> Optional[Dict[str, Any]]:
        with self._connect() as c:
            r = c.execute("SELECT detalle_json, detalle_fetched_at FROM convocatorias WHERE id = ?", (num,)).fetchone()
        if not r or not r["detalle_json"] or not r["detalle_fetched_at"]:
            return None
        fetched = datetime.datetime.strptime(r["detalle_fetched_at"], "%Y-%m-%dT%H:%M:%SZ")
        if (datetime.datetime.utcnow() - fetched).days >= max_age_days:
            return None
        data = json.loads(r["detalle_json"])
        if "fechaFinSolicitud" not in data:  # solo había datos del listado, no la ficha completa
            return None
        return data

    def save(self, num: str, detail: Dict[str, Any], analysis: Dict[str, Any], fetched_now: bool) -> bool:
        """Guarda la convocatoria. Devuelve True si es la primera vez que es relevante (novedad)."""
        now = self.now()
        with self._connect() as c:
            row = c.execute("SELECT first_seen_at, relevante FROM convocatorias WHERE id = ?", (num,)).fetchone()
            was_relevant = bool(row and row["relevante"])
            first = row["first_seen_at"] if row else now
            analysis["first_seen_at"] = first
            c.execute(
                """
                INSERT INTO convocatorias (id, detalle_json, analisis_json, detalle_fetched_at, first_seen_at, last_seen_at, relevante)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    detalle_json = excluded.detalle_json,
                    analisis_json = excluded.analisis_json,
                    detalle_fetched_at = CASE WHEN ? THEN excluded.detalle_fetched_at ELSE convocatorias.detalle_fetched_at END,
                    last_seen_at = excluded.last_seen_at,
                    relevante = excluded.relevante
                """,
                (num, json.dumps(detail, ensure_ascii=False), json.dumps(analysis, ensure_ascii=False), now, first, now,
                 1 if analysis.get("relevante") else 0, 1 if fetched_now else 0),
            )
        return bool(analysis.get("relevante")) and not was_relevant

    def due_reminders(self, analysis: Dict[str, Any], thresholds: List[int]) -> Optional[int]:
        """Si una ayuda relevante cierra pronto, devuelve el umbral de aviso (p. ej. 10 o 3 días) que toca y lo marca como enviado."""
        dias = analysis.get("dias_para_cierre")
        if not analysis.get("relevante") or analysis.get("estado") != "abierta" or dias is None:
            return None
        with self._connect() as c:
            r = c.execute("SELECT avisos_enviados FROM convocatorias WHERE id = ?", (analysis["id"],)).fetchone()
            sent = set(json.loads(r["avisos_enviados"] or "[]")) if r else set()
            for th in sorted(thresholds):
                if dias <= th and th not in sent:
                    sent.update(t for t in thresholds if t >= th)
                    c.execute("UPDATE convocatorias SET avisos_enviados = ? WHERE id = ?", (json.dumps(sorted(sent)), analysis["id"]))
                    return th
        return None

    def log_run(self, **kw: Any) -> None:
        with self._connect() as c:
            c.execute(
                "INSERT INTO runs (ran_at, busquedas, convocatorias_vistas, detalles_descargados, relevantes, nuevas, errores_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (self.now(), kw.get("busquedas"), kw.get("vistas"), kw.get("detalles"), kw.get("relevantes"), kw.get("nuevas"), json.dumps(kw.get("errores") or [], ensure_ascii=False)),
            )

    def all_details(self) -> List[tuple]:
        with self._connect() as c:
            rows = c.execute("SELECT id, detalle_json FROM convocatorias WHERE detalle_json IS NOT NULL").fetchall()
        out = []
        for r in rows:
            try:
                out.append((r["id"], json.loads(r["detalle_json"])))
            except Exception:  # noqa: BLE001
                pass
        return out

    def all_analyses(self) -> List[Dict[str, Any]]:
        with self._connect() as c:
            rows = c.execute("SELECT analisis_json, last_seen_at FROM convocatorias").fetchall()
        out = []
        for r in rows:
            try:
                a = json.loads(r["analisis_json"])
                a["last_seen_at"] = r["last_seen_at"]
                out.append(a)
            except Exception:  # noqa: BLE001
                pass
        return out

    def export_web(self, analyses: List[Dict[str, Any]], meta: Dict[str, Any]) -> Dict[str, Any]:
        order = {"abierta": 0, "proxima": 1, "sin_fecha": 2, "cerrada": 3}

        def clave(a: Dict[str, Any]):
            return (
                order.get(a.get("estado"), 9),
                a.get("dias_para_cierre") if a.get("dias_para_cierre") is not None else 9999,
                -(a.get("score") or 0),
            )

        rel = [a for a in analyses if a.get("relevante")]
        particulares = sorted([a for a in rel if not a.get("requiere_autonomo")], key=clave)
        autonomo = sorted([a for a in rel if a.get("requiere_autonomo")], key=clave)
        descartadas = sorted(
            [a for a in analyses if not a.get("relevante") and a.get("categorias")],
            key=lambda a: -(a.get("score") or 0),
        )[:120]

        por_categoria: Dict[str, int] = {}
        for a in particulares:
            for c in a.get("categorias", []):
                por_categoria[c] = por_categoria.get(c, 0) + 1

        payload = {
            "updated_at": self.now(),
            "meta": meta,
            "stats": {
                "relevantes": len(particulares),
                "abiertas": sum(1 for a in particulares if a["estado"] == "abierta"),
                "proximas": sum(1 for a in particulares if a["estado"] == "proxima"),
                "sin_fecha": sum(1 for a in particulares if a["estado"] == "sin_fecha"),
                "autonomo": len(autonomo),
                "revisadas": len(analyses),
                "por_categoria": por_categoria,
            },
            "relevantes": particulares,
            "autonomo": autonomo,
            "descartadas": descartadas,
        }
        with open(os.path.join(self.docs_data_dir, "ayudas.json"), "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        with open(os.path.join(self.docs_data_dir, "ayudas.js"), "w", encoding="utf-8") as f:
            f.write("window.__AYUDAS_DATA__ = ")
            json.dump(payload, f, ensure_ascii=False)
            f.write(";\n")
        return payload
