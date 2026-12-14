# -*- coding: utf-8 -*-
"""Correo del Radar de Ayudas: solo se envía cuando hay ayudas nuevas o alguna está a punto de cerrar."""

import datetime
import html
import os
import smtplib
import ssl
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any, Dict, List, Optional


def eur(v: Optional[float]) -> str:
    if not v:
        return "no indicado"
    return f"{int(round(v)):,}".replace(",", ".") + " €"


ESTADO_TXT = {
    "abierta": "🟢 Abierta",
    "proxima": "🟡 Próximamente",
    "sin_fecha": "⚪ Plazo por confirmar",
    "cerrada": "⚫ Cerrada",
}


class AidNotifier:
    def __init__(self, config: Dict[str, Any]):
        self.config = config
        self.smtp_host = (os.environ.get("SMTP_HOST") or "smtp.gmail.com").strip()
        port = (os.environ.get("SMTP_PORT") or "465").strip()
        self.smtp_port = int(port) if port.isdigit() else 465
        self.smtp_user = (os.environ.get("SMTP_USER") or "").strip()
        self.smtp_password = (os.environ.get("SMTP_PASSWORD") or "").strip()
        self.to = (os.environ.get("NOTIFY_EMAIL") or self.smtp_user).strip()
        self.dashboard_url = (os.environ.get("DASHBOARD_URL") or "").strip()

    def card(self, a: Dict[str, Any], aviso: Optional[str] = None) -> str:
        docs = "".join(
            f'<a href="{html.escape(d["url"])}" style="color:#0369a1;font-size:12px;margin-right:10px;">📄 {html.escape(d["titulo"])}</a>'
            for d in (a.get("documentos") or [])[:3]
        )
        if a.get("bases_url"):
            docs += f'<a href="{html.escape(a["bases_url"])}" style="color:#0369a1;font-size:12px;">📜 Bases reguladoras</a>'
        aviso_html = (
            f'<div style="background:#fef3c7;color:#92400e;padding:6px 10px;border-radius:6px;font-size:12.5px;font-weight:700;margin-bottom:6px;">⏰ {html.escape(aviso)}</div>'
            if aviso
            else ""
        )
        autonomo = (
            '<div style="background:#f1f5f9;color:#334155;padding:5px 9px;border-radius:6px;font-size:12px;margin-top:5px;">💼 Solo para autónomos: tendrías que darte de alta.</div>'
            if a.get("requiere_autonomo")
            else ""
        )
        avisos_blandos = "".join(
            f'<div style="color:#92400e;font-size:12px;margin-top:4px;">⚠️ {html.escape(w)}</div>'
            for w in (a.get("avisos") or [])
        )
        cats = " · ".join(a.get("categorias") or [])
        dias = a.get("dias_para_cierre")
        urgencia = (
            f' <span style="color:#b91c1c;font-weight:700;">· ¡quedan {dias} días!</span>'
            if isinstance(dias, int) and 0 <= dias <= 14
            else ""
        )
        return f"""
        <div style="border:1px solid #cbd5e1;border-radius:10px;padding:12px 14px;margin-bottom:10px;background:#ffffff;">
          {aviso_html}
          <div style="font-size:11px;color:#64748b;text-transform:uppercase;font-weight:700;">{html.escape(ESTADO_TXT.get(a.get('estado'), ''))} · {html.escape(a.get('ambito', ''))} · {html.escape(cats)}</div>
          <div style="font-size:15px;font-weight:800;margin-top:4px;"><a href="{html.escape(a.get('ficha_url', '#'))}" style="color:#0f172a;text-decoration:none;">{a.get('icono', '')} {html.escape(a.get('titulo', ''))}</a></div>
          <div style="font-size:13px;color:#334155;margin-top:5px;">
            <b>Plazo:</b> {html.escape(a.get('plazo', ''))}{urgencia} · <b>Presupuesto total:</b> {eur(a.get('presupuesto_eur'))}<br>
            <b>Organismo:</b> {html.escape(a.get('organismo', ''))} · <b>Código BDNS:</b> {html.escape(a.get('id', ''))}
          </div>
          {autonomo}{avisos_blandos}
          <div style="margin-top:6px;">{docs}</div>
        </div>"""

    def build_html(
        self,
        payload: Dict[str, Any],
        nuevas: List[Dict[str, Any]],
        avisos: List[Dict[str, Any]],
        errores: List[str],
        empleo: Optional[Dict[str, Any]] = None,
    ) -> str:
        today = datetime.date.today().strftime("%d/%m/%Y")
        empleo_html = self.empleo_html(empleo or {})
        st = payload.get("stats", {})
        err_html = "".join(
            f'<p style="background:#fffbeb;border:1px solid #fcd34d;color:#92400e;padding:8px 12px;border-radius:8px;font-size:13px;">⚠️ {html.escape(e)}</p>'
            for e in errores
        )
        nuevas_part = [a for a in nuevas if not a.get("requiere_autonomo")]
        nuevas_auto = [a for a in nuevas if a.get("requiere_autonomo")]
        nuevas_html = "".join(self.card(a) for a in nuevas_part) or '<p style="color:#64748b;font-size:13px;">Hoy no han aparecido ayudas nuevas para ti.</p>'
        auto_html = (
            '<h2 style="font-size:17px;border-bottom:2px solid #64748b;padding-bottom:6px;margin-top:24px;">💼 Nuevas, pero solo para autónomos</h2>'
            + "".join(self.card(a) for a in nuevas_auto)
            if nuevas_auto
            else ""
        )
        avisos_html = "".join(self.card(a, aviso=f"Cierra en {a['dias_para_cierre']} día(s)") for a in avisos)
        abiertas = [a for a in payload.get("relevantes", []) if a.get("estado") in ("abierta", "proxima")]
        resumen = "".join(
            f'<li style="margin-bottom:4px;"><a href="{html.escape(a["ficha_url"])}" style="color:#0f172a;">{html.escape(a["titulo"][:140])}</a> — <span style="color:#64748b;">{html.escape(a["plazo"])}</span></li>'
            for a in abiertas[:15]
        )
        btn = (
            f'<p style="text-align:center;margin:16px 0;"><a href="{html.escape(self.dashboard_url)}" style="background:#0369a1;color:#fff;padding:10px 18px;border-radius:8px;text-decoration:none;font-weight:700;">Abrir el panel de ayudas</a></p>'
            if self.dashboard_url
            else ""
        )
        barrido = (payload.get("meta") or {}).get("barrido", {})
        ai_comment_html = self.render_ai_comment_html(nuevas, avisos, abiertas)
        return f"""<!DOCTYPE html><html lang="es"><head><meta charset="utf-8"><title>Radar de Ayudas</title></head>
<body style="margin:0;padding:20px;background:#f1f5f9;font-family:-apple-system,Segoe UI,Roboto,sans-serif;color:#0f172a;">
  <div style="max-width:720px;margin:0 auto;background:#ffffff;border:1px solid #cbd5e1;border-radius:14px;padding:24px;">
    <div style="font-size:12px;font-weight:800;color:#0369a1;text-transform:uppercase;">Radar de Ayudas · Jacarilla</div>
    <h1 style="font-size:22px;margin:4px 0 6px;">Informe del {today}</h1>
    <p style="font-size:13px;color:#475569;margin:0 0 10px;">
      {st.get('abiertas', 0)} abiertas · {st.get('proximas', 0)} próximas · {st.get('sin_fecha', 0)} con plazo por confirmar · {st.get('autonomo', 0)} solo para autónomos.<br>
      Revisadas hoy {barrido.get('revisadas', 0)} convocatorias de la BDNS, de las que {barrido.get('fuera_de_ambito', 0)} eran de otros municipios o comunidades.
    </p>
    {btn}
    {ai_comment_html}
    {err_html}
    {empleo_html}
    {f'<h2 style="font-size:17px;border-bottom:2px solid #d97706;padding-bottom:6px;">⏰ Cierran pronto</h2>{avisos_html}' if avisos else ''}
    <h2 style="font-size:17px;border-bottom:2px solid #0369a1;padding-bottom:6px;">🆕 Ayudas nuevas para ti</h2>
    {nuevas_html}
    {auto_html}
    {f'<h2 style="font-size:17px;border-bottom:2px solid #16a34a;padding-bottom:6px;margin-top:24px;">📋 Abiertas o a punto de abrir</h2><ul style="font-size:13px;padding-left:18px;">{resumen}</ul>' if resumen else ''}
    <p style="font-size:12px;color:#334155;background:#f8fafc;border-left:3px solid #0369a1;padding:10px 12px;margin-top:20px;">
      💰 Recuerda que, además de estas convocatorias, en el panel tienes la ficha de <b>desgravaciones permanentes</b>
      (IRPF estatal por eficiencia energética, deducción valenciana del 40% por autoconsumo, y las bonificaciones de IBI e ICIO).
      La estatal vence el <b>31 de diciembre de 2026</b>.
    </p>
    <p style="font-size:11.5px;color:#64748b;margin-top:14px;">Fuente: Base de Datos Nacional de Subvenciones (infosubvenciones.es). Antes de solicitar, lee las bases: requisitos, gastos subvencionables y si la obra puede empezar antes de pedir la ayuda.</p>
  </div>
</body></html>"""

    def empleo_card(self, d: Dict[str, Any], aviso: Optional[str] = None) -> str:
        dias = d.get("dias_para_cierre")
        urg = f' <span style="color:#b91c1c;font-weight:700;">· {"¡último día!" if dias == 0 else f"¡quedan {dias} días!"}</span>' if d.get("estado") == "abierta" and isinstance(dias, int) and dias <= 7 else ""
        aviso_html = f'<div style="background:#fef3c7;color:#92400e;padding:6px 10px;border-radius:6px;font-size:12.5px;font-weight:700;margin-bottom:6px;">⏰ {html.escape(aviso)}</div>' if aviso else ""
        grupo = d.get("grupo") or "grupo no indicado"
        plazas = f" · {d['plazas']} plaza(s)" if d.get("plazas") else ""
        afin = ' · <b style="color:#0e7490;">🧪 afín a tu perfil</b>' if d.get("afin") else ""
        return f"""
        <div style="border:1px solid #cbd5e1;border-left:4px solid #7c3aed;border-radius:10px;padding:12px 14px;margin-bottom:10px;background:#ffffff;">
          {aviso_html}
          <div style="font-size:11px;color:#64748b;text-transform:uppercase;font-weight:700;">{html.escape(d.get('ambito', ''))} · {html.escape(d.get('fuente', ''))} {html.escape(d.get('fecha_pub', '')[8:10] + '/' + d.get('fecha_pub', '')[5:7])}</div>
          <div style="font-size:14.5px;font-weight:800;margin-top:4px;"><a href="{html.escape(d.get('url') or '#')}" style="color:#0f172a;text-decoration:none;">{html.escape((d.get('titulo') or '')[:260])}</a></div>
          <div style="font-size:13px;color:#334155;margin-top:5px;">
            <b>{html.escape(d.get('tipo', ''))}</b> · {html.escape(grupo)}{plazas}{afin}<br>
            <b>Plazo:</b> {html.escape(d.get('plazo', ''))}{urg}<br>
            <b>Organismo:</b> {html.escape(d.get('organismo') or '')}
          </div>
        </div>"""

    def empleo_html(self, empleo: Dict[str, Any]) -> str:
        nuevas, avisos, st = empleo.get("nuevas") or [], empleo.get("avisos") or [], empleo.get("stats") or {}
        if not nuevas and not avisos:
            return ""
        partes = []
        if avisos:
            partes.append("".join(self.empleo_card(d, aviso=f"Cierra en {d['dias_para_cierre']} día(s)") for d in avisos))
        partes.append("".join(self.empleo_card(d) for d in nuevas))
        return (
            '<h2 style="font-size:17px;border-bottom:2px solid #7c3aed;padding-bottom:6px;margin-top:22px;">🏛️ Empleo público</h2>'
            f'<p style="font-size:12.5px;color:#475569;margin:0 0 8px;">Solo te mando las de la Vega Baja, la Diputación y las afines a tu perfil. '
            f'En el panel hay {st.get("abiertas", 0)} abiertas y {st.get("pendientes", 0)} a punto de abrir en toda la Comunitat y el Estado.</p>'
            + "".join(partes)
        )

    def render_ai_comment_html(
        self,
        nuevas: List[Dict[str, Any]],
        avisos: List[Dict[str, Any]],
        abiertas: List[Dict[str, Any]],
    ) -> str:
        """Resumen ejecutivo opcional con Gemini (solo si GEMINI_API_KEY está configurada y hay novedades o avisos)."""
        api_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
        if not api_key or (not nuevas and not avisos):
            return ""
        try:
            from src.ai_client import call_gemini

            perfil = self.config.get("perfil") or {}
            lines = [
                f"Perfil: {perfil.get('municipio', 'Jacarilla')} ({perfil.get('provincia', 'Alicante')}), "
                f"{perfil.get('vivienda', '')}, autónomo={perfil.get('es_autonomo', False)}.",
                f"Nuevas hoy: {len(nuevas)} | Cierran pronto: {len(avisos)} | Abiertas/próximas totales: {len(abiertas)}",
            ]
            for a in avisos[:5]:
                lines.append(f"- CIERRA EN {a.get('dias_para_cierre')}d: {a.get('titulo')} ({a.get('organismo')})")
            for a in nuevas[:6]:
                lines.append(
                    f"- NUEVA ({'autónomo' if a.get('requiere_autonomo') else 'particular'}): "
                    f"{a.get('titulo')} | plazo: {a.get('plazo')} | presupuesto: {eur(a.get('presupuesto_eur'))}"
                )
            prompt = (
                "Eres el asistente de subvenciones de Sergio. Con estos datos reales de la BDNS de hoy, "
                "escribe en español un comentario de 50 a 100 palabras destacando qué convocatoria conviene revisar primero "
                "y qué requisito clave vigilar (p. ej. no empezar obra antes de solicitar). Sin saludos ni inventar datos.\n\n"
                + "\n".join(lines)
            )
            comment = call_gemini(prompt, api_key=api_key, temperature=0.2, max_output_tokens=280)
            if not comment:
                return ""
            return (
                '<div style="background:#ecfeff;border:1px solid #a5f3fc;border-left:4px solid #0e7490;'
                'border-radius:10px;padding:12px 14px;margin:14px 0;font-size:13.5px;line-height:1.55;color:#1e293b;">'
                '<div style="font-size:11.5px;font-weight:800;color:#0e7490;text-transform:uppercase;margin-bottom:4px;">'
                '🧠 Resumen del día (IA)</div>'
                f'{html.escape(comment)}</div>'
            )
        except Exception:
            return ""

    def send(
        self,
        payload: Dict[str, Any],
        nuevas: List[Dict[str, Any]],
        avisos: List[Dict[str, Any]],
        errores: List[str],
        preview_path: str,
        empleo: Optional[Dict[str, Any]] = None,
    ) -> bool:
        empleo = empleo or {}
        emp_nuevas, emp_avisos = empleo.get("nuevas") or [], empleo.get("avisos") or []
        body = self.build_html(payload, nuevas, avisos, errores, empleo)
        os.makedirs(os.path.dirname(preview_path), exist_ok=True)
        with open(preview_path, "w", encoding="utf-8") as f:
            f.write(body)

        email_cfg = self.config.get("email") or {}
        if email_cfg.get("enviar_solo_si_hay_novedades", True) and not nuevas and not avisos and not errores and not emp_nuevas and not emp_avisos:
            print("[Email] Sin novedades ni cierres próximos: hoy no se envía correo.")
            return False
        if (os.environ.get("NO_ENVIAR_EMAIL") or "").strip() in ("1", "true", "si", "sí"):
            print("[Email] Ejecución de prueba (NO_ENVIAR_EMAIL): no se envía correo.")
            return False
        if not (self.smtp_user and self.smtp_password and self.to):
            print("[Email] SMTP no configurado; vista previa guardada en docs/last_email_preview.html.")
            return False

        partes = []
        if nuevas:
            partes.append(f"{len(nuevas)} ayuda(s) nueva(s)")
        if avisos:
            partes.append(f"{len(avisos)} cierra(n) pronto")
        if emp_nuevas:
            partes.append(f"{len(emp_nuevas)} convocatoria(s) de empleo")
        if emp_avisos:
            partes.append(f"{len(emp_avisos)} oposición(es) cierra(n) pronto")
        if errores and not partes:
            partes.append("aviso del radar")
        subject = f"{email_cfg.get('asunto', '[Radar Ayudas]')} {datetime.date.today().strftime('%d/%m/%Y')} · " + " · ".join(partes)
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = self.smtp_user
        msg["To"] = self.to
        msg.attach(MIMEText(body, "html", "utf-8"))
        try:
            ctx = ssl.create_default_context()
            dest = [x.strip() for x in self.to.split(",") if x.strip()]
            if self.smtp_port == 465:
                with smtplib.SMTP_SSL(self.smtp_host, self.smtp_port, context=ctx, timeout=20) as s:
                    s.login(self.smtp_user, self.smtp_password)
                    s.sendmail(self.smtp_user, dest, msg.as_string())
            else:
                with smtplib.SMTP(self.smtp_host, self.smtp_port, timeout=20) as s:
                    s.starttls(context=ctx)
                    s.login(self.smtp_user, self.smtp_password)
                    s.sendmail(self.smtp_user, dest, msg.as_string())
            print(f"[Email] Enviado a {self.to}: {subject}")
            return True
        except Exception as exc:  # noqa: BLE001
            print(f"[Email] Error enviando: {exc}")
            return False
