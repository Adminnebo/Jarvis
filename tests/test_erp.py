"""Jarvis y el ERP de Nebo: el catalogo sale del ERP, cada llamada va tal cual con el token,
emitir siempre pasa por el si de la persona y solo entran los de JARVIS_ERP_USUARIOS."""

import json

import httpx
import pytest

from backend import acceso, cerebro, confirmacion, erp, herramientas

ED = acceso.Usuario("sb-ed", "Edmond Constantin", "admin")
OTRO = acceso.Usuario("sb-otro", "Carlos Garcia", "usuario")

CATALOGO = [
    {"nombre": "buscar_productos", "descripcion": "Busca productos.",
     "parametros": {"type": "object", "properties": {"texto": {"type": "string", "description": "qué buscar"}},
                    "required": ["texto"]}},
    {"nombre": "crear_cotizacion", "descripcion": "Crea una cotización EN BORRADOR.",
     "parametros": {"type": "object", "properties": {
         "clienteId": {"type": "string"},
         "lineas": {"type": "array", "items": {"type": "object", "properties": {"productoId": {}, "cantidad": {}}}}},
         "required": ["lineas"]}},
    {"nombre": "ver_documento", "descripcion": "Un documento.", "parametros": {}},
    {"nombre": "emitir_cotizacion", "descripcion": "Emite.", "parametros": {}},
    {"nombre": "facturar_cotizacion", "descripcion": "Factura.", "parametros": {}},
    {"nombre": "registrar_abono", "descripcion": "Abono.", "parametros": {}},
    {"nombre": "enlace_documento", "descripcion": "Enlace.", "parametros": {}},
    {"nombre": "navegar_a", "descripcion": "Botón en pantalla.", "parametros": {}},
]

BORRADOR = {"documentoId": "doc-1", "tipo": "cotizacion", "numero": None, "estado": "borrador",
            "cliente": "Ferretería Sol", "total": "1180.00", "lineas": [{"codigo": "A1"}, {"codigo": "B2"}],
            "ruta": "/ventas/doc-1"}


@pytest.fixture
def erp_falso(monkeypatch):
    """El ERP simulado. Devuelve las llamadas recibidas: (metodo, ruta, cuerpo)."""
    monkeypatch.setenv("JARVIS_ERP_TOKEN", "nebo_prueba")
    monkeypatch.setenv("JARVIS_ERP_URL", "https://erp.prueba")
    monkeypatch.setenv("JARVIS_ERP_USUARIOS", "sb-ed, sb-lucas")
    erp.olvidar_catalogo()
    erp._pendientes.clear()
    estado = {"llamadas": [], "documento": dict(BORRADOR), "fallar": None}

    def manejar(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer nebo_prueba"
        ruta = request.url.path.removeprefix("/api/agentes/v1")
        cuerpo = json.loads(request.content) if request.content else None
        estado["llamadas"].append((request.method, ruta, cuerpo))
        if ruta == "/herramientas":
            return httpx.Response(200, json=CATALOGO)
        if estado["fallar"]:
            return httpx.Response(409, json={"error": {"codigo": "DocumentoEmitido", "mensaje": estado["fallar"]}})
        nombre = ruta.removeprefix("/herramientas/")
        if nombre == "buscar_productos":
            return httpx.Response(200, json={"resultado": [{"productoId": "p-1", "codigo": "A1", "precio": "100.00"}]})
        if nombre == "crear_cotizacion":
            return httpx.Response(200, json={"resultado": BORRADOR})
        if nombre == "buscar_clientes":
            return httpx.Response(200, json={"resultado": {"total": 9, "clientes": estado.get("clientes", [])}})
        if nombre == "buscar_documentos":
            return httpx.Response(200, json={"resultado": {"total": 1, "documentos": estado.get("documentos", [])}})
        if nombre == "ver_documento":
            return httpx.Response(200, json={"resultado": estado["documento"]})
        if nombre == "emitir_cotizacion":
            return httpx.Response(200, json={"resultado": {**BORRADOR, "estado": "emitido", "numero": "COT-000123"}})
        if nombre == "facturar_cotizacion":
            return httpx.Response(200, json={"resultado": {**BORRADOR, "documentoId": "fac-1", "tipo": "factura",
                "estado": "emitido", "ncf": "B0100000007", "condicion": cuerpo["condicion"],
                "pendiente": "1180.00" if cuerpo["condicion"] == "credito" else None, "ruta": "/ventas/fac-1"}})
        if nombre == "registrar_abono":
            return httpx.Response(200, json={"resultado": {**estado["documento"], "pendiente": "680.00"}})
        if nombre == "enlace_documento":
            return httpx.Response(200, json={"resultado": {"url": "https://erp.prueba/d/tok", "pdf": "x", "venceEn": "y"}})
        return httpx.Response(404, json={"error": {"mensaje": "no existe"}})

    base = erp._http
    monkeypatch.setattr(erp, "_http", lambda: httpx.Client(base_url=base().base_url, headers=base().headers,
                                                          transport=httpx.MockTransport(manejar)))
    return estado


def _herramientas(llamadas):
    return [r.removeprefix("/herramientas/") for m, r, _ in llamadas if m == "POST"]


def test_el_catalogo_sale_del_erp_sin_lo_de_pantalla(erp_falso):
    texto = erp.catalogo_para_prompt()
    assert "buscar_productos: Busca productos. Argumentos: texto* (string: qué buscar)" in texto
    assert "lineas* (lista de {productoId, cantidad})" in texto
    assert "navegar_a" not in texto
    assert "emitir_cotizacion: NO la llames con consultar_erp; usa `preparar_en_erp`" in texto
    assert "facturar_cotizacion: NO la llames con consultar_erp" in texto


def test_consultar_manda_la_llamada_tal_cual(erp_falso):
    r = herramientas.ejecutar("consultar_erp", json.dumps({"accion": "buscar_productos",
                                                           "argumentos": '{"texto": "cable 6"}'}), ED.id)
    assert '"codigo":"A1"' in r
    assert erp_falso["llamadas"][-1] == ("POST", "/herramientas/buscar_productos", {"texto": "cable 6"})


def test_el_borrador_trae_su_enlace_y_el_aviso(erp_falso):
    r = erp.consultar("crear_cotizacion", '{"lineas": [{"productoId": "p-1", "cantidad": 2}]}', ED.id)
    assert "https://erp.prueba/ventas/doc-1" in r
    assert "BORRADOR" in r and "preparar_en_erp" in r


def test_lo_definitivo_no_va_directo(erp_falso):
    for accion in ("emitir_cotizacion", "facturar_cotizacion", "registrar_abono"):
        assert "preparar_en_erp" in erp.consultar(accion, '{"documentoId": "doc-1"}', ED.id)
    assert _herramientas(erp_falso["llamadas"]) == []


def test_accion_desconocida_y_json_malo(erp_falso):
    assert "Las que hay: buscar_productos" in erp.consultar("borrar_todo", "{}", ED.id)
    assert "JSON" in erp.consultar("buscar_productos", "{texto: cable}", ED.id)


def test_el_error_del_erp_vuelve_explicado(erp_falso):
    erp_falso["fallar"] = "Ese documento ya se emitió: no se puede editar"
    r = erp.consultar("crear_cotizacion", '{"lineas": []}', ED.id)
    assert r == "El ERP respondio: Ese documento ya se emitió: no se puede editar (DocumentoEmitido)"


def _preparar(accion, argumentos, usuario=ED):
    return herramientas.ejecutar("preparar_en_erp", json.dumps({"accion": accion, "argumentos": json.dumps(argumentos)}),
                                 usuario.id)


def _confirmar(usuario=ED):
    return herramientas.ejecutar("confirmar_en_erp", "{}", usuario.id)


def test_emitir_pide_el_si_y_no_emite_dos_veces(erp_falso):
    r = _preparar("emitir_cotizacion", {"documentoId": "doc-1"})
    assert "Ferretería Sol" in r and "2 producto(s)" in r and "RD$1,180.00" in r and "confirmar_en_erp" in r
    assert "emitir_cotizacion" not in _herramientas(erp_falso["llamadas"])
    assert ("en el ERP: emitir la cotizacion para Ferretería Sol, 2 producto(s), total RD$1,180.00",
            "confirmar_en_erp") in confirmacion.pendientes(ED.id)

    r = _confirmar()
    assert "COT-000123" in r and "https://erp.prueba/d/tok" in r
    assert _herramientas(erp_falso["llamadas"]).count("emitir_cotizacion") == 1

    assert "No hay nada del ERP preparado" in _confirmar()
    assert _herramientas(erp_falso["llamadas"]).count("emitir_cotizacion") == 1


def test_facturar_al_contado_con_su_pago(erp_falso):
    erp_falso["documento"] = {**BORRADOR, "estado": "emitido", "numero": "COT-000123"}
    pago = {"documentoId": "doc-1", "condicion": "contado", "pagos": [{"forma": "efectivo", "monto": 1180}]}
    r = _preparar("facturar_cotizacion", pago)
    assert "facturar al contado la cotizacion COT-000123 de Ferretería Sol por RD$1,180.00" in r
    assert "pagando RD$1,180.00 en efectivo" in r and "comprobante fiscal" in r
    assert "facturar_cotizacion" not in _herramientas(erp_falso["llamadas"])

    r = _confirmar()
    assert "Facturada al contado: B0100000007" in r and "queda debiendo" not in r
    assert "https://erp.prueba/ventas/fac-1" in r and "https://erp.prueba/d/tok" in r
    assert ("POST", "/herramientas/facturar_cotizacion", pago) in erp_falso["llamadas"]


def test_facturar_pide_condicion_y_cotizacion_emitida(erp_falso):
    assert "contado o credito" in _preparar("facturar_cotizacion", {"documentoId": "doc-1"})
    assert "emitelo primero" in _preparar("facturar_cotizacion", {"documentoId": "doc-1", "condicion": "credito"})
    assert erp.pendiente_de(ED.id) is None


def test_cobrar_un_abono(erp_falso):
    erp_falso["documento"] = {**BORRADOR, "tipo": "factura", "estado": "emitido", "condicion": "credito",
                              "ncf": "B0100000007", "pendiente": "1180.00"}
    r = _preparar("registrar_abono", {"facturaId": "doc-1", "forma": "transferencia", "monto": 500, "referencia": "TRF-9"})
    assert "cobrar RD$500.00 en transferencia (ref. TRF-9) a la factura B0100000007 de Ferretería Sol, que debe RD$1,180.00" in r
    r = _confirmar()
    assert "Cobrado" in r and "queda debiendo RD$680.00" in r

    erp_falso["documento"] = {**BORRADOR, "tipo": "factura", "estado": "emitido", "condicion": "contado"}
    assert "factura a credito" in _preparar("registrar_abono", {"facturaId": "doc-1", "forma": "efectivo", "monto": 1})


def test_sin_permiso_del_token_no_se_prepara(erp_falso, monkeypatch):
    original = erp.catalogo
    monkeypatch.setattr(erp, "catalogo", lambda ahora=None: [h for h in original() if h["nombre"] != "facturar_cotizacion"])
    r = _preparar("facturar_cotizacion", {"documentoId": "doc-1", "condicion": "contado"})
    assert "no tiene permiso" in r


def test_solo_se_preparan_las_definitivas(erp_falso):
    assert "Con esto solo se preparan" in _preparar("buscar_productos", {"texto": "x"})


def test_lo_preparado_es_de_cada_persona_y_vence(erp_falso):
    erp.preparar(ED.id, "emitir_cotizacion", '{"documentoId": "doc-1"}')
    assert "No hay nada" in erp.confirmar("sb-lucas")
    assert erp.pendiente_de(ED.id, ahora=erp._pendientes[ED.id].creado + erp.VIGENCIA_PENDIENTE + 1) is None


def test_una_emitida_no_se_vuelve_a_emitir(erp_falso):
    erp_falso["documento"] = {**BORRADOR, "estado": "emitido", "numero": "COT-000100"}
    assert "ya esta emitida (numero COT-000100)" in erp.preparar(ED.id, "emitir_cotizacion", '{"documentoId": "doc-1"}')
    erp_falso["documento"] = {**BORRADOR, "tipo": "factura"}
    assert "solo se emiten cotizaciones" in erp.preparar(ED.id, "emitir_cotizacion", '{"documentoId": "doc-1"}')


# --------------------------------------------------------------------------
# Quien puede (Ed, 2026-12-21: solo Lucas, Jorge y Ed)
# --------------------------------------------------------------------------

def test_fuera_de_la_lista_no_llega_al_erp(erp_falso):
    for r in (erp.consultar("buscar_productos", '{"texto": "x"}', OTRO.id),
              erp.preparar(OTRO.id, "emitir_cotizacion", '{"documentoId": "doc-1"}'),
              erp.confirmar(OTRO.id),
              herramientas.ejecutar("consultar_erp", json.dumps({"accion": "buscar_productos"}), OTRO.id)):
        assert r == erp.SIN_ACCESO
    assert erp_falso["llamadas"] == []


def test_sin_lista_no_entra_nadie(erp_falso, monkeypatch):
    monkeypatch.delenv("JARVIS_ERP_USUARIOS")
    assert not erp.permitido(ED.id)
    assert erp.consultar("buscar_productos", "{}", ED.id) == erp.SIN_ACCESO


def test_sin_token_no_hay_erp(monkeypatch):
    monkeypatch.delenv("JARVIS_ERP_TOKEN", raising=False)
    monkeypatch.setenv("JARVIS_ERP_USUARIOS", "sb-ed")
    assert not erp.permitido(ED.id)


def test_las_herramientas_y_el_prompt_solo_para_la_lista(erp_falso):
    def nombres(usuario):
        return {h.get("name") for h in cerebro.catalogo_de_herramientas(con_conectores=False, usuario=usuario)}

    # manejar_erp solo dentro del Copiloto del ERP (aqui no se esta en el ERP).
    fuera = set(erp.HERRAMIENTAS) - {"manejar_erp"}
    assert fuera <= nombres(ED) and "manejar_erp" not in nombres(ED)
    assert not set(erp.HERRAMIENTAS) & nombres(OTRO)
    assert not set(erp.HERRAMIENTAS) & nombres(None)

    assert "CATALOGO DEL ERP" in cerebro.instrucciones(ED)
    assert "ERP de Nebo" not in cerebro.instrucciones(OTRO)
    assert fuera <= {h["name"] for h in cerebro.configuracion_de_sesion(ED)["tools"]}
    assert not set(erp.HERRAMIENTAS) & {h["name"] for h in cerebro.configuracion_de_sesion(OTRO)["tools"]}


# --------------------------------------------------------------------------
# Jarvis flotante: manejar la pantalla del ERP en portaljh/erp/
# --------------------------------------------------------------------------

from backend import paneles_jh  # noqa: E402


@pytest.fixture
def en_erp(erp_falso):
    paneles_jh.activar(ED.id, "erp", "token-panel")
    yield erp_falso
    paneles_jh._activos.clear()


def _manejar(accion, argumentos, usuario=ED):
    return herramientas.ejecutar_completo("manejar_erp", json.dumps({"accion": accion, "argumentos": json.dumps(argumentos)}),
                                          usuario.id)


def test_fuera_de_la_pestana_erp_no_maneja_nada(erp_falso):
    texto, adjuntos = _manejar("abrir", {"ruta": "/facturas"})
    assert "pestana «ERP»" in texto and adjuntos == []


def _jh_con(monkeypatch, filas):
    pedidos = []

    def buscar(fuente, tabla, texto, limite=20):
        pedidos.append((tabla, texto))
        if isinstance(filas, Exception):
            raise filas
        return filas
    monkeypatch.setattr(cotizaciones, "fuente_precios", lambda: "precios")
    monkeypatch.setattr(cotizaciones, "fuente_catalogo", lambda: "catalogo")
    monkeypatch.setattr(fuentes, "buscar_en_tabla", buscar)
    return pedidos


JET = {"Codigo": "310473 ", "Descripcion": "PC JET DE NADO SWIM JET INVERTER SUPERFICIAL 200 M3/H FAIRLAND",
       "Marca": "FAIRLAND", "P1": 100.5}


def test_agregar_por_nombre_no_llega_al_erp_sino_con_los_codigos_de_jh(en_erp, monkeypatch):
    # 2026-12-23: por nombre, el ERP contestaba «Hay N productos... dime cual».
    pedidos = _jh_con(monkeypatch, [JET])
    texto, adjuntos = _manejar("agregar", {"producto": "jet de nado superficial", "cantidad": 1})
    assert adjuntos == [] and pedidos == [("List_ProductosIA", "jet de nado superficial")]
    assert "AUN NO se agrego" in texto and "- 310473: PC JET DE NADO" in texto and "FAIRLAND · P1 100.5" in texto
    _, adjuntos = _manejar("agregar", {"producto": "310473", "cantidad": 1})
    assert adjuntos[0]["orden"]["producto"] == "310473" and len(pedidos) == 1     # con codigo no se busca


@pytest.mark.parametrize("filas", [[], RuntimeError("sin conexion")])
def test_si_jh_no_lo_tiene_o_no_responde_lo_busca_el_erp(en_erp, monkeypatch, filas):
    _jh_con(monkeypatch, filas)
    _, adjuntos = _manejar("agregar", {"producto": "producto solo del erp", "cantidad": 1})
    assert adjuntos[0]["orden"]["producto"] == "producto solo del erp"


def test_en_el_recortado_el_nombre_va_directo_al_erp(en_erp, monkeypatch):
    monkeypatch.setenv("JARVIS_ERP_RECORTADO", "1")
    pedidos = _jh_con(monkeypatch, [JET])
    _, adjuntos = _manejar("agregar", {"producto": "jet de nado", "cantidad": 1})
    assert adjuntos[0]["orden"]["producto"] == "jet de nado" and pedidos == []


def test_los_argumentos_tambien_valen_como_objeto(en_erp):
    _, adjuntos = herramientas.ejecutar_completo(
        "manejar_erp", json.dumps({"accion": "buscar", "argumentos": {"texto": "jet"}}), ED.id)
    assert adjuntos[0]["orden"] == {"accion": "buscar", "texto": "jet"}


def test_las_ordenes_van_a_la_pagina(en_erp):
    texto, adjuntos = _manejar("agregar", {"producto": "307 095", "cantidad": 3})
    assert adjuntos == [{"tipo": "pantalla", "orden": {"accion": "agregar", "producto": "307095", "cantidad": 3}}]
    assert "pantalla nueva" in texto
    _, adjuntos = _manejar("abrir", {"ruta": "/facturas"})
    assert adjuntos[0]["orden"] == {"accion": "abrir", "ruta": "/facturas"}
    assert en_erp["llamadas"] == []          # la pantalla no pasa por la API de agentes


def test_descuento_y_precio_van_a_la_pagina(en_erp):
    assert _manejar("descuento", {"linea": "todas", "descuento": 10})[1][0]["orden"] == {
        "accion": "descuento", "linea": "todas", "descuento": 10}
    assert _manejar("descuento", {"linea": 1, "descuento": 0})[1][0]["orden"]["descuento"] == 0      # 0 lo quita
    assert _manejar("precio", {"linea": 2, "precio": 950})[1][0]["orden"] == {
        "accion": "precio", "linea": 2, "precio": 950}
    assert "Falta descuento" in _manejar("descuento", {"linea": 1})[0]


def test_la_foto_en_grande_por_linea_o_por_producto(en_erp):
    assert _manejar("ver_foto", {"linea": 2})[1][0]["orden"] == {"accion": "ver_foto", "linea": 2}
    assert _manejar("ver_foto", {"producto": "307095"})[1][0]["orden"] == {"accion": "ver_foto", "producto": "307095"}
    assert _manejar("ver_foto", {"linea": 1, "producto": "307095"})[1][0]["orden"] == {"accion": "ver_foto", "linea": 1}
    assert _manejar("cerrar_foto", {})[1][0]["orden"] == {"accion": "cerrar_foto"}
    assert "Falta la linea" in _manejar("ver_foto", {})[0]


def _con_costo(monkeypatch, filas):
    def leer(codigos):
        if isinstance(filas, Exception):
            raise filas
        return filas
    monkeypatch.delenv("JARVIS_COLUMNA_COSTO", raising=False)
    monkeypatch.setattr(cotizaciones, "productos_del_catalogo", leer)


@pytest.mark.parametrize("margen, precio", [(10, 111.11), ("10 %", 111.11), (0, 100.0)])
def test_al_costo_manda_el_precio_con_la_cuenta_de_jh(en_erp, monkeypatch, margen, precio):
    _con_costo(monkeypatch, {"900001": {"Codigo": "900001", "costo": 100}})
    texto, adjuntos = _manejar("al_costo", {"linea": 1, "producto": "900 001", "margen": margen})
    assert adjuntos[0]["orden"] == {"accion": "precio", "linea": 1, "precio": precio, "producto": "900001"}
    assert f"{precio:.2f}" in texto and "Si quedo" in texto


def test_al_costo_con_un_codigo_de_letras(en_erp, monkeypatch):
    _con_costo(monkeypatch, {"AB-240": {"Codigo": "AB-240", "costo": 90}})
    assert _manejar("al_costo", {"linea": 1, "producto": "ab-240", "margen": 10})[1][0]["orden"]["precio"] == 100.0


@pytest.mark.parametrize("filas, producto, margen, dice", [
    ({}, "900001", 10, "no tiene costo"),
    ({"900001": {"costo": 0}}, "900001", 10, "no tiene costo"),
    ({"900001": {"costo": 100}}, "900001", "mucho", "no es un numero"),
    ({"900001": {"costo": 100}}, "900001", 100, "El margen tiene que estar"),
    ({"900001": {"costo": 100}}, "bomba de agua", 10, "el codigo"),
    (RuntimeError("sin conexion"), "900001", 10, "no respondio"),
])
def test_al_costo_sin_datos_seguros_no_toca_el_precio(en_erp, monkeypatch, filas, producto, margen, dice):
    _con_costo(monkeypatch, filas)
    texto, adjuntos = _manejar("al_costo", {"linea": 1, "producto": producto, "margen": margen})
    assert adjuntos == [] and dice in texto


def test_el_prompt_del_erp_explica_los_descuentos(en_erp):
    prompt = erp.instruccion_pantalla(ED.id)
    assert "descuento {linea, descuento}" in prompt and "al_costo {linea, producto, margen}" in prompt


@pytest.mark.parametrize("extra", [{}, {"cantidad": ""}, {"cantidad": None}, {"cantidad": 0}])
def test_agregar_sin_cantidad_pone_1(en_erp, extra):
    _, adjuntos = _manejar("agregar", {"producto": "900001", **extra})
    assert adjuntos[0]["orden"] == {"accion": "agregar", "producto": "900001", "cantidad": 1}


def test_en_el_erp_el_orden_lo_pone_la_persona(en_erp):
    prompt = cerebro.instrucciones(ED)
    assert "EL ORDEN LO PONE LA PERSONA" in prompt and "aunque no haya cliente" in prompt
    assert "va 1, sea lo que sea" in prompt


def test_ordenes_mal_armadas(en_erp):
    assert "empieza con «/»" in _manejar("abrir", {"ruta": "https://otro.com"})[0]
    assert "Falta producto" in _manejar("agregar", {"cantidad": 2})[0]
    assert "Falta cantidad" in _manejar("cantidad", {"linea": 1})[0]
    assert "Las que hay" in _manejar("borrar_todo", {})[0]


def test_un_boton_definitivo_espera_el_si(en_erp):
    texto, adjuntos = _manejar("pulsar", {"boton": "Emitir"})
    assert adjuntos == [] and "confirmar_en_erp" in texto
    assert ("en el ERP: pulsar «emitir» en la pantalla del ERP", "confirmar_en_erp") in confirmacion.pendientes(ED.id)
    texto, adjuntos = herramientas.ejecutar_completo("confirmar_en_erp", "{}", ED.id)
    assert adjuntos == [{"tipo": "pantalla", "orden": {"accion": "pulsar", "boton": "emitir"}}]
    assert herramientas.ejecutar_completo("confirmar_en_erp", "{}", ED.id)[1] == []

    _, adjuntos = _manejar("pulsar", {"boton": "nuevo"})        # no definitivo: directo
    assert adjuntos[0]["orden"] == {"accion": "pulsar", "boton": "nuevo"}
    # «facturar» solo abre el panel de cobro: directo; el si es para «emitir» (una sola pregunta).
    _, adjuntos = _manejar("pulsar", {"boton": "facturar"})
    assert adjuntos[0]["orden"] == {"accion": "pulsar", "boton": "facturar"}
    # «retirar» saca la factura del punto de venta por la API del ERP: tambien espera el si.
    texto, adjuntos = _manejar("pulsar", {"boton": "retirar"})
    assert adjuntos == [] and "confirmar_en_erp" in texto


def test_la_pantalla_solo_para_la_lista(en_erp):
    paneles_jh.activar(OTRO.id, "erp", "token-panel")
    texto, adjuntos = _manejar("abrir", {"ruta": "/facturas"}, OTRO)
    assert texto == erp.SIN_ACCESO and adjuntos == []
    assert "manejar_erp" in paneles_jh.instruccion("erp", ED.id)
    assert "no tiene acceso al ERP" in paneles_jh.instruccion("erp", OTRO.id)
    assert "manejar_erp" not in {h["name"] for h in cerebro.catalogo_de_herramientas(con_conectores=False, usuario=OTRO)}


def test_la_pantalla_no_necesita_el_token(en_erp, monkeypatch):
    monkeypatch.delenv("JARVIS_ERP_TOKEN")
    _, adjuntos = _manejar("abrir", {"ruta": "/facturas"})
    assert adjuntos[0]["orden"] == {"accion": "abrir", "ruta": "/facturas"}
    _manejar("pulsar", {"boton": "guardar"})
    assert herramientas.ejecutar_completo("confirmar_en_erp", "{}", ED.id)[1][0]["orden"]["boton"] == "guardar"
    # Sin token, la API de agentes no: ni consultar ni preparar.
    assert erp.consultar("buscar_productos", "{}", ED.id) == erp.SIN_ACCESO
    nombres = {h["name"] for h in cerebro.catalogo_de_herramientas(con_conectores=False, usuario=ED)}
    assert {"manejar_erp", "confirmar_en_erp"} <= nombres and not {"consultar_erp", "preparar_en_erp"} & nombres
    assert {"manejar_erp", "confirmar_en_erp"} <= {h["name"] for h in herramientas.esquemas()}
    assert "no tienes consultar_erp" in paneles_jh.instruccion("erp", ED.id)


def test_el_copiloto_del_erp_puede_hablar_con_jarvis(monkeypatch):
    # El Copiloto del ERP llama a Jarvis desde erp.neboaiconsulting.com (CORS); la variable sigue mandando.
    monkeypatch.delenv("JARVIS_ORIGENES_PANELES", raising=False)
    assert paneles_jh.origenes() == ["https://portaljh.neboaiconsulting.com", "https://erp.neboaiconsulting.com"]
    monkeypatch.setenv("JARVIS_ORIGENES_PANELES", "https://otro.example/")
    assert paneles_jh.origenes() == ["https://otro.example"]


def test_el_estado_dice_si_el_copiloto_es_jarvis(monkeypatch):
    from fastapi.testclient import TestClient

    from backend.main import app

    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    cliente = TestClient(app)
    cliente.post("/acceso", data={"clave": "la-del-admin"}, follow_redirects=False)
    monkeypatch.delenv("JARVIS_ERP_USUARIOS", raising=False)
    assert cliente.get("/api/estado").json()["erp"] is False
    vistos = []
    monkeypatch.setattr(erp, "en_la_lista", lambda u: vistos.append(u) or True)
    assert cliente.get("/api/estado").json()["erp"] is True and vistos


def test_la_instruccion_pide_hablar_corto(en_erp):
    texto = paneles_jh.instruccion("erp", ED.id)
    assert "corto" in texto and "no la describas" in texto and "creele" in texto


def test_dentro_del_erp_la_cotizacion_es_en_el_erp_y_fuera_la_de_siempre(en_erp):
    dentro = paneles_jh.instruccion("erp", ED.id)
    assert "DENTRO del ERP" in dentro and "dicho sin mas, se hace EN EL\nERP" in dentro
    # Ed (2026-12-22): el Jarvis completo tambien dentro del ERP; nada prohibido.
    assert "Jarvis completo" in dentro and "No uses preparar_cotizacion" not in dentro
    # Ed (2026-12-22): por nombre busca en la base de JH como en la app (mismo catalogo) y agrega por codigo.
    assert "siempre por CODIGO" in dentro and "llama agregar con SU CODIGO" in dentro
    assert "No lo busques antes en las bases de JH" not in dentro
    assert "AHORA NO estas dentro del Nebo ERP" not in cerebro.instrucciones(ED)
    assert "manejar_erp" in {h["name"] for h in cerebro.catalogo_de_herramientas(con_conectores=False, usuario=ED)}
    # Le habla desde otro lado: deja de estar en el ERP, no ve manejar_erp y la cotizacion es la de siempre.
    paneles_jh.salir(ED.id)
    assert "AHORA NO estas dentro del Nebo ERP" in cerebro.instrucciones(ED)
    assert "manejar_erp" not in {h["name"] for h in cerebro.catalogo_de_herramientas(con_conectores=False, usuario=ED)}
    texto, adjuntos = _manejar("abrir", {"ruta": "/facturas"})
    assert adjuntos == []
    # A quien no esta en la lista no se le habla del ERP.
    assert "Nebo ERP" not in cerebro.instrucciones(OTRO)


def test_hablarle_desde_otro_lado_lo_saca_del_erp(monkeypatch):
    from fastapi.testclient import TestClient

    from backend.main import app

    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    cliente = TestClient(app)
    cliente.post("/acceso", data={"clave": "la-del-admin"}, follow_redirects=False)
    salidas = []
    monkeypatch.setattr(paneles_jh, "salir", lambda u: salidas.append(u))
    cliente.post("/api/herramienta", json={"nombre": "no_existe", "argumentos": "{}"})
    assert len(salidas) == 1
    cliente.get("/api/estado")   # mirar el estado no es hablarle
    assert len(salidas) == 1


# --------------------------------------------------------------------------
# Modo ERP: dentro del Copiloto, solo lo del ERP y lo personal que sirve alli, y sus reglas primero
# --------------------------------------------------------------------------

from backend import accesos, archivos, cotizaciones, cotizaciones_jh, fuentes, gmail, integraciones  # noqa: E402
from backend import main as main_jarvis  # noqa: E402
from backend import powerbi, whatsapp, zernio  # noqa: E402

FUENTE_GRANDE = "Fuente JH (SQL Server)\n" + "\n".join(f"Tabla{i}: Codigo, Descripcion, P1, P2, P3, Existencia" for i in range(200))


@pytest.fixture
def todo_configurado(monkeypatch):
    """Como en produccion: todas las herramientas a la vista y todas las secciones del prompt encendidas."""
    monkeypatch.setattr(herramientas, "esquemas", lambda: [e["esquema"] for e in herramientas.REGISTRO.values()])
    monkeypatch.setattr(fuentes, "resumen_para_prompt", lambda: FUENTE_GRANDE)
    monkeypatch.setattr(accesos, "catalogo_para_prompt", lambda: "- ventas_de_hoy: las ventas de hoy")
    for modulo in (powerbi, cotizaciones, whatsapp, gmail, zernio, archivos):
        monkeypatch.setattr(modulo, "configurado", lambda: True)
    monkeypatch.setattr(cotizaciones_jh, "modo_para", lambda *a, **k: cotizaciones_jh.APAGADO)
    monkeypatch.setattr(integraciones, "cuentas_para_prompt", lambda *a: "\n\nCuentas conectadas: gmail ed@x.com")


def _nombres(usuario=ED):
    return {h["name"] for h in cerebro.catalogo_de_herramientas(con_conectores=False, usuario=usuario)}


DE_FUERA = {"buscar_en_fuente", "consultar_fuente", "preparar_cotizacion", "emitir_cotizacion", "crear_variantes",
            "buscar_cotizacion", "margen_por_cliente", "preparar_envio_whatsapp", "buscar_correos", "buscar_chats",
            "ver_agenda", "preparar_reunion", "consultar_panel", "mover_presentacion", "manejar_kpis",
            "consultar_powerbi"}


@pytest.fixture
def recortado(monkeypatch):
    monkeypatch.setenv("JARVIS_ERP_RECORTADO", "1")


def test_en_el_erp_recortado_solo_lo_del_erp(en_erp, todo_configurado, recortado):
    nombres = _nombres()
    assert {"manejar_erp", "confirmar_en_erp", "consultar_erp", "preparar_en_erp", "recordar",
            "buscar_memoria", "crear_recordatorio", "crear_ticket_soporte"} <= nombres
    assert not nombres & DE_FUERA
    assert nombres <= set(erp.HERRAMIENTAS) | erp.EN_LA_PANTALLA
    # La voz ve lo mismo.
    assert {h["name"] for h in cerebro.configuracion_de_sesion(ED)["tools"]} == nombres
    # Con token, tampoco el MCP de Supabase.
    monkeypatch_conector = [{"type": "mcp", "server_label": "supabase"}]
    import backend.conectores as conectores
    original = conectores.activos
    conectores.activos = lambda: monkeypatch_conector
    try:
        assert not [h for h in cerebro.catalogo_de_herramientas(True, ED) if h.get("type") == "mcp"]
    finally:
        conectores.activos = original


def test_fuera_del_erp_esta_todo(erp_falso, todo_configurado):
    assert DE_FUERA - {"consultar_panel"} <= _nombres() | {"consultar_panel"}
    assert "manejar_erp" not in _nombres()


def test_recortado_sin_token_quedan_los_datos_de_jh(en_erp, todo_configurado, recortado, monkeypatch):
    monkeypatch.delenv("JARVIS_ERP_TOKEN")
    nombres = _nombres()
    assert {"manejar_erp", "confirmar_en_erp", "consultar_fuente", "consultar_powerbi", "usar_acceso_directo"} <= nombres
    assert not {"consultar_erp", "preparar_en_erp", "buscar_en_fuente", "preparar_cotizacion",
                "preparar_envio_whatsapp", "buscar_correos"} & nombres
    texto = cerebro.instrucciones(ED, paneles_jh.instruccion("erp", ED.id))
    assert "Datos de JH" in texto and "Tabla199" in texto and "nunca para buscar o agregar productos" in texto
    assert "CATALOGO DE POWER BI" in texto
    assert "buscar_en_fuente" not in texto


def test_recortado_sus_reglas_van_primero_y_sin_lo_de_fuera(en_erp, todo_configurado, recortado):
    bloque = paneles_jh.instruccion("erp", ED.id)
    # Como lo arma main.py: la pantalla y luego la instruccion del panel en `extra`.
    extra = main_jarvis.texto_de_pantalla("Pantalla: /facturas/nueva", "erp") + "\n\n" + bloque
    texto = cerebro.instrucciones(ED, extra)
    assert texto.startswith("Eres ")
    assert texto.index("Eres el Copiloto del Nebo ERP") < texto.index("AL GRANO")
    assert texto.count("Eres el Copiloto del Nebo ERP") == 1
    assert texto.rstrip().endswith("Pantalla: /facturas/nueva")
    # Recortado (sin buscar_en_fuente): el texto tal cual al ERP; con varios parecidos elige el y agrega por codigo.
    assert "el ERP lo busca en su propio catalogo" in texto and "buscar_en_fuente" not in texto
    assert "NO le preguntes a la persona: elige tu" in texto and "vuelve a llamar agregar con SU CODIGO" in texto
    assert "no esta aqui" in texto and "Jarvis completo" not in texto
    # Lo que sigue: identidad, confirmaciones, memoria y el catalogo del ERP.
    for queda in ("Quien eres", "una sola confirmacion", "Memoria:", "consultar_erp (lo que no esta en la pantalla",
                  "buscar_productos", "Soporte de Nebo", "Recordatorios:"):
        assert queda in texto, queda
    # Lo que sobra dentro del ERP.
    for sobra in ("Tabla199", "CATALOGO DE POWER BI", "Accesos directos", "preparar_cotizacion` en ese mismo",
                  "Enviar por WhatsApp", "Correo (el Gmail", "Calendario de", "Cuentas conectadas",
                  "Otras fuentes de datos", "Lo de siempre (precios, stock"):
        assert sobra not in texto, sobra


def test_el_prompt_recortado_es_mucho_mas_corto(en_erp, todo_configurado, recortado):
    extra = paneles_jh.instruccion("erp", ED.id)
    dentro = len(cerebro.instrucciones(ED, extra))
    paneles_jh.salir(ED.id)
    fuera = len(cerebro.instrucciones(ED, extra))   # lo que mandaba antes: todo, con el ERP al final
    print(f"\nprompt fuera del ERP (+ bloque ERP al final, como antes): {fuera}; dentro del ERP: {dentro}")
    assert dentro < fuera / 2


def test_la_pantalla_del_erp_no_pide_cifras_exactas():
    erp_ = main_jarvis.texto_de_pantalla("Total 83,820", "erp")
    assert "cifras exactas" not in erp_ and "no la describas" in erp_ and "Total 83,820" in erp_
    assert "cifras exactas" in main_jarvis.texto_de_pantalla("Grafico", "presentacion")
    assert main_jarvis.texto_de_pantalla("  ", "erp") == ""


def test_quien_no_esta_en_la_lista_no_entra_en_modo_erp(en_erp, todo_configurado):
    paneles_jh.activar(OTRO.id, "erp", "token-panel")
    assert not erp.en_modo_pantalla(OTRO.id)
    nombres = _nombres(OTRO)
    assert "buscar_en_fuente" in nombres and not set(erp.HERRAMIENTAS) & nombres


def test_por_defecto_el_jarvis_completo_con_el_erp_primero(en_erp, todo_configurado):
    """Ed (#129): en el ERP es el Jarvis completo. Sin JARVIS_ERP_RECORTADO no se esconde nada, pero las
    reglas del ERP van primero (no al final) y las fuentes y la mesa de cotizaciones avisan que lo de la
    pantalla va por manejar_erp."""
    assert DE_FUERA - {"consultar_panel"} <= _nombres() | {"consultar_panel"}
    assert {"manejar_erp", "consultar_erp", "buscar_en_fuente", "preparar_cotizacion"} <= _nombres()
    bloque = paneles_jh.instruccion("erp", ED.id)
    extra = main_jarvis.texto_de_pantalla("Pantalla: /facturas/nueva", "erp") + "\n\n" + bloque
    texto = cerebro.instrucciones(ED, extra)
    assert texto.index("Jarvis completo") < texto.index("Eres el Copiloto del Nebo ERP") < texto.index("AL GRANO")
    assert texto.count("Eres el Copiloto del Nebo ERP") == 1 and texto.count("Jarvis completo") == 1
    assert texto.rstrip().endswith("Pantalla: /facturas/nueva")
    assert "tambien\nvale aqui cuando la pidan" in texto
    # Ninguna regla contradice a la de agregar por codigo (la vieja hacia que Jarvis mandara el nombre al ERP).
    assert "NO son para agregar" not in texto and "producto (codigo o texto)" not in texto
    assert "se buscan aqui, en List_ProductosIA, y se agregan con manejar_erp por\nsu codigo" in texto
    assert "Dentro del ERP esto es solo cuando piden la de Jarvis de siempre" in texto
    assert "ahi no se pregunta el cliente ni las cantidades" in texto
    for queda in ("Tabla199", "CATALOGO DE POWER BI", "Enviar por WhatsApp", "Correo (el Gmail", "Cuentas conectadas"):
        assert queda in texto, queda
    # Dentro del ERP el catalogo del ERP va con su encabezado propio, no el de «solo cuando hablen del ERP».
    assert "consultar_erp (lo que no esta en la pantalla" in texto and "Lo de siempre (precios, stock" not in texto
    # Fuera del ERP, nada de eso.
    paneles_jh.salir(ED.id)
    fuera = cerebro.instrucciones(ED)
    assert "las fuentes de JH NO son" not in fuera and "Dentro del ERP esto es solo" not in fuera
    assert "Lo de siempre (precios, stock" in fuera


# --------------------------------------------------------------------------
# Mandar por WhatsApp la cotizacion del ERP, no la de JH con el mismo numero
# --------------------------------------------------------------------------
# Paso el 2026-12-23: se pidio la del ERP y salio la de JH con el mismo numero, de otro cliente.

COT = {"documentoId": "doc-9", "tipo": "cotizacion", "numero": "COT-000123", "estado": "emitido",
       "cliente": "CLIENTE DEL ERP", "total": "1000.00"}


@pytest.fixture
def jh_con_el_mismo_numero(monkeypatch):
    pedidas = []

    def archivo(numero):
        pedidas.append(numero)
        return {"referencia": "123", "titulo": "OTRO CLIENTE DE JH", "ruta": "123.pdf"}
    monkeypatch.setattr(cotizaciones, "configurado", lambda: True)
    monkeypatch.setattr(cotizaciones, "archivo_para_envio", archivo)
    return pedidas


@pytest.mark.parametrize("dicho", ["COT-000123", "cot 123", "123", "000123"])
def test_en_el_erp_se_manda_la_del_erp(en_erp, jh_con_el_mismo_numero, dicho):
    en_erp["documentos"] = [COT]
    archivo = whatsapp._archivo_de_cotizacion(dicho, ED.id)
    assert (archivo["referencia"], archivo["titulo"]) == ("COT-000123", "CLIENTE DEL ERP")
    assert whatsapp._cuerpo(archivo, "18095551234")["media"] == "https://erp.prueba/api/publico/enlaces/tok/pdf"
    assert jh_con_el_mismo_numero == []


def test_fuera_del_erp_el_numero_pelado_es_de_jh_y_cot_es_del_erp(erp_falso, jh_con_el_mismo_numero):
    erp_falso["documentos"] = [COT]
    assert whatsapp._archivo_de_cotizacion("123", ED.id)["titulo"] == "OTRO CLIENTE DE JH"
    assert whatsapp._archivo_de_cotizacion("COT-000123", ED.id)["titulo"] == "CLIENTE DEL ERP"


def test_en_el_erp_se_puede_pedir_la_de_jh_y_la_serie_de_jarvis(en_erp, jh_con_el_mismo_numero):
    en_erp["documentos"] = [COT]
    whatsapp._archivo_de_cotizacion("JH-123", ED.id)
    whatsapp._archivo_de_cotizacion("1000001", ED.id)
    en_erp["documentos"] = []                                   # el ERP no la tiene: es de JH
    whatsapp._archivo_de_cotizacion("4907", ED.id)
    assert jh_con_el_mismo_numero == ["123", "1000001", "4907"]


@pytest.mark.parametrize("preparar", [
    lambda e: e.update(fallar="caido"),                          # el ERP no contesta
    lambda e: e.update(documentos=[]),                           # no existe
    lambda e: e.update(documentos=[{**COT, "estado": "borrador"}]),
    lambda e: e.update(documentos=[{**COT, "numero": "COT-010123"}]),
])
def test_si_no_se_puede_saber_no_sale_la_de_otro_cliente(en_erp, jh_con_el_mismo_numero, preparar):
    preparar(en_erp)
    with pytest.raises(whatsapp.ErrorEnvio):
        whatsapp._archivo_de_cotizacion("COT-000123", ED.id)
    assert jh_con_el_mismo_numero == []


def test_sin_acceso_al_erp_una_cot_no_cae_a_jh(erp_falso, jh_con_el_mismo_numero):
    with pytest.raises(whatsapp.ErrorEnvio, match="es del ERP"):
        whatsapp._archivo_de_cotizacion("COT-000123", OTRO.id)
    assert jh_con_el_mismo_numero == []


def test_buscar_cotizacion_no_confunde_una_cot_con_la_de_jh(monkeypatch):
    monkeypatch.setattr(cotizaciones, "_consultar", lambda *a, **k: pytest.fail("no debia ir a JH"))
    assert "es una cotizacion del ERP" in cotizaciones.buscar(ED.id, "COT-000123")


# --------------------------------------------------------------------------
# El cliente: elegir el que encaja en vez de «hay varios con ese nombre»
# --------------------------------------------------------------------------

CLIENTES = [{"codigo": "50", "nombre": "AB CC ASESORES GROUP PEREZ SRL"}, {"codigo": "51", "nombre": "OTRO ASESORES GROUP, SRL"},
            {"codigo": "52", "nombre": "ASESORES DEL SUR"}]


@pytest.mark.parametrize("dicho, codigo", [
    ("ABCC Asesores Group", "50"), ("ab cc asesores group", "50"),
    ("AB CC ASESORES GROUP PÉREZ, S.R.L.", "50"), ("Asesores del Sur", "52")])
def test_el_cliente_que_encaja_se_pone_por_codigo_sin_preguntar(en_erp, dicho, codigo):
    en_erp["clientes"] = CLIENTES
    _, adjuntos = _manejar("poner_cliente", {"texto": dicho})
    assert adjuntos[0]["orden"] == {"accion": "poner_cliente", "texto": codigo}


@pytest.mark.parametrize("dicho", ["ABC Asesores Group", "Asesores Group", "asesores"])
def test_con_duda_jarvis_ve_los_candidatos_y_no_se_pone_ninguno(en_erp, dicho):
    en_erp["clientes"] = CLIENTES
    texto, adjuntos = _manejar("poner_cliente", {"texto": dicho})
    assert adjuntos == [] and "AUN NO se puso el cliente" in texto and "- 50: AB CC ASESORES GROUP PEREZ SRL" in texto


def test_rnc_codigo_o_sin_resultados_van_directo_al_erp(en_erp):
    en_erp["clientes"] = CLIENTES
    _, adjuntos = _manejar("poner_cliente", {"texto": "1-31-83233-4"})
    assert adjuntos[0]["orden"]["texto"] == "1-31-83233-4" and en_erp["llamadas"] == []
    en_erp["clientes"] = []
    assert _manejar("poner_cliente", {"texto": "Nuevo Cliente"})[1][0]["orden"]["texto"] == "Nuevo Cliente"
    en_erp["fallar"] = "caido"
    assert _manejar("poner_cliente", {"texto": "Asesores del Sur"})[1][0]["orden"]["texto"] == "Asesores del Sur"


def test_pulsar_emitir_no_se_da_por_hecho(en_erp):
    # 2026-12-22: dijo «la factura quedo emitida» y en el ERP no habia ninguna (faltaban comprobantes).
    _manejar("pulsar", {"boton": "emitir"})
    texto = str(herramientas.ejecutar_completo("confirmar_en_erp", "{}", ED.id)[0])
    assert "AUN no se sabe si quedo" in texto and "Listo" not in texto
    regla = paneles_jh.instruccion("erp", ED.id)
    assert "NO se emitio" in regla and "/seguimiento" in regla


# --- Cualquier campo o boton que se ve en la pantalla (Ed, 2026-12-23: «cambia la sucursal» y decia que no podia) ---

def test_cambia_cualquier_campo_de_la_pantalla_sin_preguntar(en_erp):
    _, adjuntos = _manejar("cambiar", {"campo": "Sucursal", "valor": "Centro"})
    assert adjuntos == [{"tipo": "pantalla", "orden": {"accion": "cambiar", "campo": "Sucursal", "valor": "Centro"}}]
    assert _manejar("cambiar", {"campo": "Almacén", "valor": "ALM2", "linea": 2})[1][0]["orden"]["linea"] == "2"
    assert _manejar("cambiar", {"campo": "Contacto", "valor": ""})[1][0]["orden"]["valor"] == ""      # vaciarlo
    assert _manejar("cambiar", {"campo": "Desde texto", "valor": True})[1][0]["orden"]["valor"] is True
    assert _manejar("tocar", {"boton": "cambiar (Comprobante)"})[1][0]["orden"]["boton"] == "cambiar (Comprobante)"
    assert _manejar("herramienta", {"nombre": "Cobranzas"})[1][0]["orden"] == {"accion": "herramienta", "nombre": "Cobranzas"}
    assert "Falta nombre" in _manejar("herramienta", {})[0]
    assert _manejar("tema", {"tema": "oscuro"})[1][0]["orden"] == {"accion": "tema", "tema": "oscuro"}
    assert "Falta valor" in _manejar("cambiar", {"campo": "Sucursal"})[0]


def test_un_boton_que_guarda_o_un_cambio_de_la_empresa_piden_el_si(en_erp):
    for accion, argumentos in (("tocar", {"boton": "Eliminar línea"}), ("tocar", {"boton": "Sí, guardar"}),
                               ("tocar", {"boton": "Aplicar", "pedir_si": True}),
                               ("cambiar", {"campo": "Vigencia", "valor": "30", "pedir_si": "true"})):
        texto, adjuntos = _manejar(accion, argumentos)
        assert adjuntos == [] and "confirmar_en_erp" in texto, argumentos
        _, hecho = herramientas.ejecutar_completo("confirmar_en_erp", "{}", ED.id)
        orden = hecho[0]["orden"]
        assert orden["confirmado"] is True and orden["accion"] == accion and "pedir_si" not in orden
        assert herramientas.ejecutar_completo("confirmar_en_erp", "{}", ED.id)[1] == []
    # Jarvis no se lo salta: «confirmado» solo lo pone la confirmacion.
    assert "confirmado" not in _manejar("cambiar", {"campo": "Vigencia", "valor": "30", "confirmado": True})[1][0]["orden"]


def test_las_reglas_dicen_que_todo_lo_que_se_ve_se_cambia(en_erp):
    texto = erp.instruccion_pantalla(ED.id)
    assert "cambiar {campo, valor, linea}" in texto and "NUNCA digas que algo de la pantalla no se puede" in texto
