# Radar de Ayudas

Agente que revisa cada mañana **todas** las convocatorias de la Base de Datos Nacional de
Subvenciones (BDNS) que pueden pedir los particulares, se queda con las de tu ámbito y tus
temas, y te manda un correo con las nuevas y las que están a punto de cerrar. El panel vive
en GitHub Pages.

## Qué busca

No busca por palabras sueltas: hace un **barrido completo**. Pide a la BDNS todas las
convocatorias publicadas en los últimos `dias_atras` días (por defecto 400) para:

- **Regiones**: España (1), Comunitat Valenciana (54) y Alicante (55).
- **Tipos de beneficiario**: personas físicas sin actividad económica (1) y las que no
  especifican beneficiario (5). En una segunda pasada busca también las de PYME y
  autónomos (3), que van a una sección aparte del correo y del panel.

De todo eso se queda solo con lo que cae en tu ámbito real: Estado, Comunitat Valenciana,
Diputación de Alicante y Ayuntamiento de Jacarilla. Las de otros municipios se descartan
porque casi todas exigen estar empadronado allí.

## Cómo decide si te interesa

Cada convocatoria pasa por tres filtros, en este orden:

1. **Ámbito** — si no te alcanza territorialmente, ni se cuenta.
2. **Pre-filtro por título** — tiene que tocar alguna de las 9 categorías y no chocar con
   una exclusión dura. Esto evita descargar la ficha completa de convocatorias inútiles:
   en la prueba, de 24 convocatorias barridas solo se descargaron 10 fichas.
3. **Puntuación** — con la ficha ya descargada se suman puntos por categoría, por admitir
   personas físicas, por cercanía del organismo y por tener el plazo abierto; se restan por
   avisos y exclusiones. Por debajo de `umbral_relevancia` (45) va a la tabla de descartadas
   con el motivo escrito en castellano.

Las fichas se cachean: una convocatoria ya analizada no se vuelve a descargar hasta pasados
`refrescar_detalle_dias` días. En la segunda ejecución del mismo día se descargan 0 fichas.

### Las 9 categorías

| Categoría | Qué recoge |
|---|---|
| ☀️ Autoconsumo y baterías | placas, almacenamiento, autoconsumo |
| 🧱 Aislamiento y rehabilitación | SATE, fachada, ventanas, cubierta |
| 🌡️ Climatización | aerotermia, bomba de calor, ACS |
| 💧 Agua y saneamiento | pozos, fosa séptica, depuración, riego |
| 🌳 Finca y entorno rústico | suelo rústico, fajas cortafuegos, arbolado |
| ⚠️ Catástrofes e inundaciones | DANA, temporales, daños |
| 📚 Formación y empleo | cursos, certificados, alta de autónomo |
| ✍️ Cultura y creación | premios, becas de creación, proyectos |
| 🏠 Vivienda (general) | cualquier ayuda a la vivienda que no encaje arriba |

Las palabras se buscan con límite de palabra, así que «concurso» no cuenta como «curso» ni
«jaula» como «aula».

## La ficha de desgravaciones

El panel lleva una sección fija con las cuatro deducciones y bonificaciones permanentes que
**no** aparecen en la BDNS porque no son convocatorias: IRPF estatal por eficiencia
energética, deducción autonómica valenciana por autoconsumo, bonificación de IBI y
bonificación de ICIO. Se editan en `config.json`, en `desgravaciones.fichas`.

## Configuración

Todo se toca desde `config.json`:

- `perfil` — edad, municipio, si eres autónomo y si estarías dispuesto a darte de alta.
- `bdns` — regiones, tipos de beneficiario, días hacia atrás, tamaño de página, caché.
- `ambito` — qué administraciones cuentan y qué municipios.
- `categorias` — cada una con su emoji y sus palabras.
- `exclusiones_duras` / `exclusiones_blandas` — las duras descartan, las blandas restan
  puntos y salen como aviso en la tarjeta.
- `umbral_relevancia`, `aviso_cierre_dias`.

## Variables de entorno

| Variable | Para qué |
|---|---|
| `GMAIL_USER` | remitente |
| `GMAIL_APP_PASSWORD` | contraseña de aplicación de Gmail |
| `EMAIL_DESTINO` | destinatario |
| `NO_ENVIAR_EMAIL=1` | prueba en local sin mandar correo |

## Ejecutar

```bash
pip install -r requirements.txt
NO_ENVIAR_EMAIL=1 python main.py
```

Deja el panel en `docs/index.html` + `docs/data/ayudas.json` y una vista previa del correo
en `docs/last_email_preview.html`. En GitHub Actions corre cada mañana con el workflow de
`.github/workflows/`.

## Aviso

La BDNS publica el resumen de la convocatoria, no las bases completas. Antes de solicitar
nada hay que leer las bases: requisitos, gastos subvencionables y, sobre todo, si la obra
puede empezar antes de pedir la ayuda. La ficha de desgravaciones es información, no
asesoramiento fiscal.
