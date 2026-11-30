"""Conceptos sin sitio en la página de los totales, cuántos caben y línea de montaje reconocida por su título.

Con PDFs reales de ../samples/ y plantillas de ../templates/: sin ellos, se saltan."""

from __future__ import annotations

import copy
import re
from decimal import Decimal

import pymupdf as fitz
import pytest

import motor
from plantillas_locales import pares, ultimas
from test_servicio import AUTH, PDF_URL, Almacen, cliente, generar


def analizar(c, plantilla: dict):
    return c.post("/v1/analizar", json={"pdf_url": PDF_URL, "plantilla": plantilla}, headers=AUTH)


PARES = pares(ultimas(lambda p: p.get("conceptos") is not None))
IDS = [f"{p['id']}-{f.stem[:12]}" for p, f in PARES]
pytestmark = pytest.mark.skipif(not PARES, reason="sin plantillas con conceptos o sin PDFs de ejemplo")


def _conceptos(n: int) -> list[dict]:
    return [{"texto": f"Concepto {i + 1}", "importe": "100"} for i in range(n)]


def _sin_siguiente(plantilla: dict) -> dict:
    p = copy.deepcopy(plantilla)
    p["conceptos"].pop("siguiente", None)
    return p


def _caben_en_su_pagina(plantilla: dict, pdf: bytes, n: int) -> bool:
    T = motor.compile_template(_sin_siguiente(plantilla))
    ex, err = motor._analisis(pdf, T)
    assert not err
    return not motor.plan_conceptos(pdf, ex, T, [motor.Concepto(f"C{i}", Decimal(100)) for i in range(n)])[1]


def _pagina_de(doc: fitz.Document, texto: str) -> list[int]:
    return [p.number for p in doc if texto in p.get_text()]


CON_SIGUIENTE = [(p, f) for p, f in PARES if "siguiente" in p["conceptos"]]


@pytest.mark.skipif(not CON_SIGUIENTE, reason="ninguna plantilla define conceptos.siguiente")
def test_sin_sitio_bajo_los_totales_pasan_a_la_pagina_siguiente():
    """El recuadro de totales, con los conceptos encima, pasa al principio de la página siguiente; lo que había en
    ella baja. En su página queda vacío el sitio de los totales. Nada se pierde ni se duplica."""
    casos = [(p, f) for p, f in CON_SIGUIENTE if not _caben_en_su_pagina(p, f.read_bytes(), 2)]
    if not casos:
        pytest.skip("ningún PDF tiene los totales sin sitio debajo")
    for plantilla, f in casos:
        pdf = f.read_bytes()
        almacen = Almacen(pdf)
        d = generar(cliente(almacen), plantilla=plantilla, conceptos=_conceptos(2)).json()
        assert d["estado"] == "ok", (f.name, d["errores"])
        salida = fitz.open(stream=almacen.subidas[0], filetype="pdf")
        original = fitz.open(stream=pdf, filetype="pdf")
        assert salida.page_count == original.page_count
        T = motor.compile_template(plantilla)
        ex, _ = motor._analisis(pdf, T)
        p_tot = motor.get_total(ex, plantilla["conceptos"]["ancla"]).pagina
        # Los totales y el bloque, en la página siguiente; en la suya ya no queda nada de ellos.
        assert _pagina_de(salida, "Otros conceptos") == [p_tot + 1]
        for t in ex.totales:
            etiqueta = t.label if t.label != "IVA" else "I.V.A"
            assert p_tot not in _pagina_de(salida, etiqueta) or etiqueta in original[p_tot].get_text().replace(
                original[p_tot].get_text(clip=fitz.Rect(t.rect)), "")
        assert motor.get_total(motor.extract(salida, T), "TOTAL").pagina == p_tot + 1
        # Lo que había en la página siguiente (ya redactado: igual que sin conceptos) sigue ahí, una vez y más abajo.
        base = Almacen(pdf)
        assert generar(cliente(base), plantilla=plantilla).json()["estado"] == "ok"
        sin = fitz.open(stream=base.subidas[0], filetype="pdf")[p_tot + 1]
        cabecera = re.compile(plantilla["conceptos"]["siguiente"]["cabecera"])
        for linea in (l.strip() for l in sin.get_text().splitlines()):
            if len(linea) > 20:
                assert salida[p_tot + 1].get_text().count(linea) == sin.get_text().count(linea), linea
                antes, despues = sin.search_for(linea)[0].y0, salida[p_tot + 1].search_for(linea)[0].y0
                assert despues == antes if cabecera.search(linea) else despues > antes, linea
        # El bloque de conceptos va encima del recuadro de totales.
        y_bloque = salida[p_tot + 1].search_for("Otros conceptos")[0].y0
        y_total = salida[p_tot + 1].search_for(plantilla["conceptos"]["ancla"])[0].y0
        assert y_bloque < y_total
        assert len(motor.extract(salida, T).lineas) == sum(1 for ln in d["lineas"] if ln["tipo"] != "descuento")


@pytest.mark.parametrize("plantilla,sample", PARES, ids=IDS)
def test_el_analisis_dice_cuantos_conceptos_caben(plantilla, sample):
    """max_conceptos: con ese número de líneas (cortas) se genera bien; con una más, no."""
    pdf = sample.read_bytes()
    d = analizar(cliente(Almacen(pdf)), plantilla=plantilla).json()
    assert d["estado"] == "ok", d["errores"]
    n = d["max_conceptos"]
    maximo = plantilla["conceptos"].get("max_lineas", 10)
    assert 0 <= n <= maximo
    if n:
        r = generar(cliente(Almacen(pdf)), plantilla=plantilla, conceptos=_conceptos(n)).json()
        assert r["estado"] == "ok", r["errores"]
    if n < maximo:
        r = generar(cliente(Almacen(pdf)), plantilla=plantilla, conceptos=_conceptos(n + 1)).json()
        assert r["estado"] == "needs_review"
        assert r["errores"] == [f"conceptos: en este presupuesto caben como mucho {n} líneas añadidas; "
                                "quita alguna o júntalas" if n else
                                "conceptos: en este presupuesto no queda sitio para otros conceptos"]


def test_sin_ningun_sitio_el_aviso_lo_dice_claro():
    """Si no cabe ni una línea, el aviso no pide quitar líneas: dice que no hay sitio."""
    plantilla, sample = next(((p, f) for p, f in PARES if p["conceptos"].get("caja")), (None, None))
    if plantilla is None:
        pytest.skip("ninguna plantilla con el bloque de conceptos encima de los totales")
    p = copy.deepcopy(plantilla)
    p["conceptos"]["margen_inferior"] = 2000  # ningún hueco hasta el pie, ni en la página siguiente
    pdf = sample.read_bytes()
    assert analizar(cliente(Almacen(pdf)), plantilla=p).json()["max_conceptos"] == 0
    d = generar(cliente(Almacen(pdf)), plantilla=p, conceptos=_conceptos(1)).json()
    assert d["errores"] == ["conceptos: en este presupuesto no queda sitio para otros conceptos"]


CON_TITULO = [(p, f) for p, f in PARES if p.get("anclas", {}).get("montaje_titulo")]


@pytest.mark.skipif(not CON_TITULO, reason="ninguna plantilla define anclas.montaje_titulo")
def test_linea_de_montaje_reconocida_por_su_titulo():
    """Una línea sin "Pos." con el título de montaje (en negrita) es la del montaje: el montador pone su precio, sin
    %, en vez de añadir un concepto (y deja sitio). La referencia no cambia (sigue sin el título)."""
    casos = []
    for plantilla, f in CON_TITULO:
        T = motor.compile_template(plantilla)
        ex, err = motor._analisis(f.read_bytes(), T)
        if not err and motor.tiene_montaje(ex):
            casos.append((plantilla, f, ex))
    if not casos:
        pytest.skip("ningún PDF trae línea de montaje con título")
    for plantilla, f, ex in casos:
        i = next(i for i, ln in enumerate(ex.lineas) if ln.tipo == "montaje")
        T_viejo = copy.deepcopy(plantilla)
        del T_viejo["anclas"]["montaje_titulo"]
        ex_viejo, _ = motor._analisis(f.read_bytes(), motor.compile_template(T_viejo))
        assert ex_viejo.lineas[i].ref == ex.lineas[i].ref  # la huella para "recuperar precios" no cambia
        almacen = Almacen(f.read_bytes())
        d = generar(cliente(almacen), plantilla=plantilla, pct=30, montaje="600").json()
        assert d["estado"] == "ok", d["errores"]
        ln = d["lineas"][i]
        assert ln["tipo"] == "montaje" and ln["pct"] is None and ln["total"] == "600.00"
        assert not d["conceptos"]  # no se convierte en el concepto "Instalación"
        texto = " ".join("".join(p.get_text() for p in fitz.open(stream=almacen.subidas[0], filetype="pdf")).split())
        assert "600,00" in texto and "Otros conceptos" not in texto
