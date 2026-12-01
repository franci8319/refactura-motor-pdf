"""Formato con un recuadro de precios por línea (títulos y, debajo, los valores), totales sueltos sin recuadro,
imágenes que se quitan siempre y saludo que sigue al recuadro del destinatario.

Con PDFs reales de ../samples/ y plantillas de ../templates/: sin ellos, se saltan."""

from __future__ import annotations

import re
from decimal import Decimal

import pymupdf as fitz
import pytest

import motor
from plantillas_locales import pares, ultimas
from test_servicio import MARCA, png

PARES = pares(ultimas(lambda p: "cajas" in p.get("anclas", {})))
IDS = [f"{p['id']}-{f.stem[:12]}" for p, f in PARES]
pytestmark = pytest.mark.skipif(not PARES, reason="sin plantillas con cajas o sin PDFs de ejemplo")


def _abrir(b: bytes) -> fitz.Document:
    return fitz.open(stream=b, filetype="pdf")


def _forma(texto: str) -> str:
    """El texto con cada número cambiado por N: dos textos con la misma forma solo difieren en los números."""
    return re.sub(r"\d[\d.,]*", "N", texto)


@pytest.mark.parametrize("plantilla,pdf", PARES, ids=IDS)
def test_cada_recuadro_de_precios_es_una_linea(plantilla, pdf):
    T = motor.compile_template(plantilla)
    a = motor.analizar(pdf.read_bytes(), T)
    assert a.ok, a.datos["errores"]
    with fitz.open(pdf) as doc:
        titulos = sum(1 for p in doc for s in motor.page_spans(p) if T["cajas"]["importe"].match(s.text.strip()))
    lineas = a.datos["lineas"]
    assert len(lineas) == titulos
    ventanas = [l for l in lineas if l["tipo"] == "ventana"]
    assert ventanas and all(l["dibujo"] for l in ventanas) and len(ventanas) == a.datos["n_dibujos"]
    # La referencia de una ventana es corta (la posición) y las demás líneas llevan su descripción.
    assert all(0 < len(l["ref"]) <= 20 for l in ventanas)
    assert all(l["ref"] != "(sin descripción)" for l in lineas)
    assert all(d is not None for d, l in zip(a.dibujos, lineas) if l["tipo"] == "ventana")


@pytest.mark.parametrize("plantilla,pdf", PARES, ids=IDS)
def test_precios_y_totales_se_reescriben_como_el_original(plantilla, pdf):
    """Cada importe conserva lo que llevaba pegado («€») y cada total su texto (espacios y «€»), con los
    números nuevos."""
    T = motor.compile_template(plantilla)
    g = motor.generar(pdf.read_bytes(), T, Decimal(30))
    assert g.ok, g.datos["errores"]
    with fitz.open(pdf) as orig:
        ex_o = motor.extract(orig, T)
        textos_o = {t.label: orig[t.pagina].get_text(clip=fitz.Rect(t.rect)).strip() for t in ex_o.totales}
    out = _abrir(g.pdf)
    ex_s = motor.extract(out, T)
    assert [(l.sufijo_importe, l.sufijo_total) for l in ex_s.lineas] == \
        [(l.sufijo_importe, l.sufijo_total) for l in ex_o.lineas]
    assert any(l.sufijo_total for l in ex_o.lineas)
    for t in ex_s.totales:
        nuevo = out[t.pagina].get_text(clip=fitz.Rect(t.rect)).strip()
        assert _forma(nuevo) == _forma(textos_o[t.label]), (nuevo, textos_o[t.label])
    assert motor.get_total(ex_s, "TOTAL").valor != motor.get_total(ex_o, "TOTAL").valor


CON_IMAGENES_FUERA = [(p, f) for p, f in PARES if p["redaccion"].get("imagenes_fuera")]


def _imagenes_en(doc: fitz.Document, zona: dict) -> list[fitz.Rect]:
    page = doc[-1] if zona["pagina"] == "ultima" else doc[zona["pagina"] - 1]
    z = motor.pad(tuple(zona["rect"]), 1)
    return [fitz.Rect(i["bbox"]) for i in page.get_image_info() if z.contains(fitz.Rect(i["bbox"]))]


@pytest.mark.skipif(not CON_IMAGENES_FUERA, reason="ninguna plantilla define redaccion.imagenes_fuera")
@pytest.mark.parametrize("conservar", [False, True])
def test_imagenes_fuera_se_quitan_siempre(conservar):
    for plantilla, pdf in CON_IMAGENES_FUERA:
        T = motor.compile_template(plantilla)
        zonas = plantilla["redaccion"]["imagenes_fuera"]
        with fitz.open(pdf) as orig:
            assert any(_imagenes_en(orig, z) for z in zonas), "el PDF de ejemplo no trae la imagen"
            texto_o = [p.get_text() for p in orig]
        g = motor.generar(pdf.read_bytes(), T, Decimal(30), conservar_fabrica=conservar)
        assert g.ok, g.datos["errores"]
        out = _abrir(g.pdf)
        assert not any(_imagenes_en(out, z) for z in zonas)
        # Solo la imagen: el texto de la página sigue (salvo precios y datos de fábrica, que no están ahí).
        assert len(out[-1].get_text()) >= len(texto_o[-1]) * 0.8


CON_SALUDO = [(p, f) for p, f in PARES if (p.get("marca") or {}).get("recuadro", {}).get("saludo")]


def _saludos(doc: fitz.Document, rx: re.Pattern) -> list[str]:
    return [t for p in doc for _, t in motor._lineas_texto(p) if rx.search(t)]


@pytest.mark.skipif(not CON_SALUDO, reason="ninguna plantilla define marca.recuadro.saludo")
def test_saludo_sigue_al_recuadro():
    for plantilla, pdf in CON_SALUDO:
        T = motor.compile_template(plantilla)
        rx = re.compile(plantilla["marca"]["recuadro"]["saludo"])
        with fitz.open(pdf) as orig:
            antes = _saludos(orig, rx)
        assert len(antes) == 1
        # Sin texto propio para el recuadro, el saludo queda como viene.
        g = motor.generar(pdf.read_bytes(), T, Decimal(30))
        assert g.ok, g.datos["errores"]
        assert _saludos(_abrir(g.pdf), rx) == antes
        # Con texto propio, el saludo nombra a la primera línea del recuadro.
        marca = motor.Marca(recuadro=["Juan Pérez García", "C/ Mayor 1", "00000 Ciudad"])
        g = motor.generar(pdf.read_bytes(), T, Decimal(30), marca=marca)
        assert g.ok, g.datos["errores"]
        despues = _saludos(_abrir(g.pdf), rx)
        assert len(despues) == 1 and rx.search(despues[0])["nombre"] == "Juan Pérez García"
        assert despues[0] == antes[0].replace(rx.search(antes[0])["nombre"], "Juan Pérez García")


CON_CONCEPTOS = [(p, f) for p, f in PARES if (p.get("conceptos") or {}).get("recuadro") is False]


def _conceptos(n: int) -> list[motor.Concepto]:
    return [motor.Concepto(f"Concepto {i + 1}", Decimal(100)) for i in range(n)]


@pytest.mark.skipif(not CON_CONCEPTOS, reason="ninguna plantilla define conceptos sin recuadro de totales")
def test_conceptos_con_los_totales_sueltos():
    """Sin recuadro de totales: el bloque va donde estaban los totales y estos bajan, sin dibujarles un
    recuadro. Si no caben debajo, pasan con el bloque a la página siguiente."""
    for plantilla, pdf in CON_CONCEPTOS:
        T = motor.compile_template(plantilla)
        b = pdf.read_bytes()
        ex, err = motor._analisis(b, T)
        assert not err
        p_tot = motor.get_total(ex, "TOTAL").pagina
        y_tot = motor.get_total(ex, "TOTAL").rect[1]
        with fitz.open(pdf) as orig:
            trazos = len(orig[p_tot].get_drawings())
        g = motor.generar(b, T, Decimal(30), conceptos=_conceptos(1))
        assert g.ok, g.datos["errores"]
        out = _abrir(g.pdf)
        ex_s = motor.extract(out, T)
        assert [p.number for p in out if "Otros conceptos" in p.get_text()] == [p_tot]
        assert motor.get_total(ex_s, "TOTAL").rect[1] > y_tot + 20
        assert len(out[p_tot].get_drawings()) == trazos + 1  # solo el recuadro del bloque
        # Con el máximo de líneas, a la página siguiente (si la hay).
        n = plantilla["conceptos"]["max_lineas"]
        if "siguiente" in plantilla["conceptos"] and p_tot + 1 < out.page_count:
            assert motor.max_conceptos(b, ex, T) == n
            g = motor.generar(b, T, Decimal(30), conceptos=_conceptos(n))
            assert g.ok, g.datos["errores"]
            out = _abrir(g.pdf)
            assert [p.number for p in out if "Otros conceptos" in p.get_text()] == [p_tot + 1]
            assert motor.get_total(motor.extract(out, T), "TOTAL").pagina == p_tot + 1


@pytest.mark.parametrize("plantilla,pdf", PARES, ids=IDS)
def test_marca_completa_y_logo_de_fabrica_conservado(plantilla, pdf):
    T = motor.compile_template(plantilla)
    marca = motor.Marca(logo=png(), datos=MARCA["datos"], pie=MARCA["pie"])
    g = motor.generar(pdf.read_bytes(), T, Decimal(30), marca=marca, conceptos=_conceptos(2))
    assert g.ok, g.datos["errores"]
    g = motor.generar(pdf.read_bytes(), T, Decimal(30), marca=motor.Marca(logo=png()), conservar_fabrica=True)
    assert g.ok, g.datos["errores"]
