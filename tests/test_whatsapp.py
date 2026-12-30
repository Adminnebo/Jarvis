import json

import pytest

from backend import archivos, cotizaciones, herramientas, whatsapp

# La real, antes de que el fixture la reemplace por una de mentira.
ENVIAR_REAL = whatsapp._enviar_media


@pytest.fixture
def configurado(entorno_limpio, monkeypatch):
    for variable, valor in {
        "EVOLUTION_URL": "https://evo.test/", "EVOLUTION_API_KEY": "llave",
        "SUPABASE_SERVICE_ROLE_KEY": "llave", "SUPABASE_PROJECT_REF": "abcdefghijklmnopqrst",
        "JARVIS_BUCKET_IMAGENES": "Lucas_imagenes", "JARVIS_BUCKET_FICHAS": "Lucas_fichas_tecnicas",
        "JARVIS_FUENTE_CATALOGO": "656ef47a", "JARVIS_BUCKET_COTIZACIONES": "jarvis_cotizaciones",
        "PDFCO_API_KEY": "pdfco",
    }.items():
        monkeypatch.setenv(variable, valor)
    monkeypatch.setattr(archivos, "refrescar", lambda: pytest.fail("no debia listar"))
    monkeypatch.setattr(archivos, "refrescar_en_segundo_plano", lambda: None)
    archivos.usar_indices(
        {"imagen": {"306714": "306714.png"}, "ficha": {"306714": "306714.pdf"}},
        {"imagen": True, "ficha": True},
    )
    monkeypatch.setattr(cotizaciones, "buscar_emitida",
                        lambda n: {"pdf_ruta": f"{n}.pdf", "cliente": "PRUEBA"} if n == "JV-00002" else None)
    # No hay cotizaciones de JH en estas pruebas: el numero pelado cae a JV.
    monkeypatch.setattr(cotizaciones, "_consultar", lambda sql, limite=None: [])
    monkeypatch.setattr(cotizaciones, "firmar", lambda ruta, s: f"https://firmado/{ruta}?t={s}")

    enviados = []

    def enviar(cuerpo, instancia):
        enviados.append({**cuerpo, "_instancia": instancia})
        return f"id{len(enviados)}"

    monkeypatch.setattr(whatsapp, "_enviar_media", enviar)
    # Desde 2026-12-17 sale del WhatsApp de quien manda (su instancia de Evolution).
    from backend import integraciones, whatsapp_chats

    monkeypatch.setattr(whatsapp_chats, "_instancia", lambda uid: PROPIA)
    monkeypatch.setattr(integraciones, "instancia_evolution", lambda uid: {"numero": "18495057268"})
    whatsapp._pendientes.clear()
    whatsapp._enviados.clear()
    return enviados


PROPIA = "jarvis-sb-carlos"


def _preparar(usuario="admin", **argumentos):
    return herramientas.ejecutar("preparar_envio_whatsapp", json.dumps(argumentos), usuario)


def _confirmar(usuario="admin"):
    return herramientas.ejecutar("confirmar_envio_whatsapp", "{}", usuario)


@pytest.mark.parametrize("texto, numero", [
    ("809-555-1234", "18095551234"),
    ("(829) 555 1234", "18295551234"),
    ("+1 849 555 1234", "18495551234"),
    ("+57 350 590 3076", "573505903076"),
])
def test_los_numeros_quedan_con_codigo_de_pais(texto, numero):
    assert whatsapp.normalizar_numero(texto) == numero


@pytest.mark.parametrize("texto", ["555-1234", "3505903076", "", "1234567890123456"])
def test_un_numero_incompleto_no_se_acepta(texto):
    with pytest.raises(whatsapp.ErrorEnvio):
        whatsapp.normalizar_numero(texto)


def test_preparar_no_manda_nada_y_confirmar_si(configurado):
    texto = _preparar(numero="809 555 1234", codigos="306714", nombres="Caja breaker",
                      cotizacion="JV-00002")

    assert "aun NO enviado" in texto and "+1 809-555-1234" in texto
    assert "imagen de Caja breaker" in texto and "cotizacion JV-00002" in texto
    assert configurado == []

    resultado = _confirmar()
    assert "Enviado por WhatsApp a +1 809-555-1234" in resultado
    assert [c["mediatype"] for c in configurado] == ["image", "document", "document"]
    imagen, ficha, cotizacion = configurado
    assert imagen["number"] == "18095551234"
    assert imagen["media"].endswith("/object/public/Lucas_imagenes/306714.png")
    assert imagen["mimetype"] == "image/png"
    assert imagen["caption"] == "JH Electroalambres · Caja breaker"
    assert ficha["fileName"] == "Ficha tecnica 306714.pdf"
    assert cotizacion["media"] == "https://firmado/JV-00002.pdf?t=600"
    assert cotizacion["caption"] == "JH Electroalambres · Cotización JV-00002"
    assert cotizacion["fileName"] == "PRUEBA - JV-00002.pdf"

    # Un segundo "si" no vuelve a mandar.
    assert "No hay un envio pendiente" in _confirmar()
    assert len(configurado) == 3


def test_manda_solo_lo_que_pidieron(configurado):
    _preparar(numero="8095551234", codigos="306714", tipo="ficha")
    _confirmar()
    assert [c["fileName"] for c in configurado] == ["Ficha tecnica 306714.pdf"]


def test_si_no_existe_el_archivo_no_hay_envio(configurado):
    texto = _preparar(numero="8095551234", codigos="999999", tipo="ficha")
    assert "No hay nada que enviar" in texto and "ficha tecnica de 999999" in texto
    assert "No hay un envio pendiente" in _confirmar()


def test_una_cotizacion_que_no_existe_no_se_prepara(configurado):
    assert "No encontre la cotizacion 9" in _preparar(numero="8095551234", cotizacion="9")
    assert "no es un numero de cotizacion" in _preparar(numero="8095551234", cotizacion="ABC")


def test_sin_confirmar_no_se_manda_y_cada_quien_confirma_lo_suyo(configurado):
    _preparar(usuario="jorge", numero="8095551234", codigos="306714")
    assert "No hay un envio pendiente" in _confirmar("admin")
    assert configurado == []


def test_un_envio_viejo_ya_no_se_puede_confirmar(configurado):
    _preparar(numero="8095551234", codigos="306714")
    whatsapp._pendientes["admin"].creado -= whatsapp.VIGENCIA_PENDIENTE + 1
    assert "No hay un envio pendiente" in _confirmar()


def test_el_tope_por_hora_frena_antes_de_mandar(configurado, monkeypatch):
    monkeypatch.setattr(whatsapp, "MAX_POR_HORA", 2)
    _preparar(numero="8095551234", codigos="306714", cotizacion="JV-00002")
    assert "tope de 2 envios por hora" in _confirmar()
    assert configurado == []


def test_si_falla_uno_se_dice_y_queda_anotado(configurado, monkeypatch, entorno_limpio):
    def enviar(cuerpo, instancia):
        if cuerpo["mediatype"] == "document":
            raise RuntimeError('Evolution respondio 400: {"response": {"message": [{"exists": false}]}}')
        return "id-ok"

    monkeypatch.setattr(whatsapp, "_enviar_media", enviar)
    _preparar(numero="8095551234", codigos="306714")
    resultado = _confirmar()

    assert "Enviado por WhatsApp" in resultado and "imagen de 306714" in resultado
    assert ("No se pudo enviar: ficha tecnica de 306714 (por su WhatsApp, ese numero "
            "no tiene WhatsApp)") in resultado
    assert "{" not in resultado   # nada de JSON crudo para leer en voz alta
    registros = [json.loads(l) for l in (entorno_limpio / "envios_whatsapp.jsonl").read_text().splitlines()]
    assert [(r["tipo"], r["ok"]) for r in registros] == [("imagen", True), ("ficha", False)]
    assert registros[0]["numero"] == "18095551234" and registros[0]["id"] == "id-ok"
    assert registros[0]["instancia"] == PROPIA
    assert len(registros[1]["errores"]) == 1


def test_sin_evolution_no_se_ofrece(entorno_limpio, monkeypatch):
    monkeypatch.delenv("EVOLUTION_API_KEY", raising=False)
    nombres = {e["name"] for e in herramientas.esquemas()}
    assert not {"preparar_envio_whatsapp", "confirmar_envio_whatsapp"} & nombres




def test_si_falla_lo_explica_y_se_puede_reintentar(configurado, monkeypatch):
    def enviar(cuerpo, instancia):
        raise RuntimeError('Evolution respondio 500: {"message": "Connection Closed"}')

    monkeypatch.setattr(whatsapp, "_enviar_media", enviar)
    _preparar(numero="8095551234", cotizacion="JV-00002")
    resultado = _confirmar()

    assert "por su WhatsApp, ese WhatsApp esta desconectado y hay que volver a vincularlo" in resultado
    assert "Dilo con calma" in resultado and "sigue preparado" in resultado

    # Vuelven a conectar y dicen "intentalo de nuevo": sin preparar otra vez.
    monkeypatch.setattr(whatsapp, "_enviar_media", lambda cuerpo, instancia: "id-ok")
    assert "Enviado por WhatsApp" in _confirmar()
    assert "No hay un envio pendiente" in _confirmar()


def test_sale_del_whatsapp_de_quien_manda_nunca_del_central(configurado):
    texto = _preparar(numero="8095551234", codigos="306714", cotizacion="JV-00002")
    assert "Sale del WhatsApp de la persona (+1 849-505-7268)" in texto
    _confirmar()
    assert configurado and {c["_instancia"] for c in configurado} == {PROPIA}


def test_sin_su_whatsapp_conectado_no_se_prepara_ni_sale(configurado, monkeypatch):
    from backend import whatsapp_chats

    monkeypatch.setattr(whatsapp_chats, "_instancia", lambda uid: None)
    texto = _preparar(numero="8095551234", codigos="306714")
    assert "No tienes tu WhatsApp conectado en Jarvis" in texto and "Integraciones" in texto
    assert whatsapp._pendientes == {} and configurado == []


def test_si_se_desconecta_antes_del_si_no_sale_del_central(configurado, monkeypatch):
    from backend import whatsapp_chats

    _preparar(numero="8095551234", codigos="306714")
    monkeypatch.setattr(whatsapp_chats, "_instancia", lambda uid: None)
    assert "No tienes tu WhatsApp conectado en Jarvis" in _confirmar()
    assert configurado == []


def test_el_nombre_de_la_instancia_va_codificado_en_la_url(configurado, monkeypatch):
    import httpx

    llamadas = []

    class Respuesta:
        status_code = 201

        def json(self):
            return {"key": {"id": "ABC"}, "messages": {"records": [{"MessageUpdate": [{"status": "SERVER_ACK"}]}]}}

        def raise_for_status(self):
            return self

    monkeypatch.setattr(whatsapp, "CADA", 0)
    monkeypatch.setattr(httpx, "post", lambda url, **kw: llamadas.append(url) or Respuesta())
    assert ENVIAR_REAL({"number": "1"}, "nebo-wa (Respaldo)") == "ABC"
    assert llamadas == ["https://evo.test/message/sendMedia/nebo-wa%20%28Respaldo%29",
                        "https://evo.test/chat/findMessages/nebo-wa%20%28Respaldo%29"]




def test_si_sigue_pendiente_al_tope_se_da_por_enviado(configurado, monkeypatch):
    import httpx

    monkeypatch.setattr(whatsapp, "CADA", 0)
    monkeypatch.setattr(whatsapp, "ESPERA_CONFIRMACION", 0.05)

    class Respuesta:
        status_code = 201

        def __init__(self, datos):
            self.datos = datos

        def json(self):
            return self.datos

        def raise_for_status(self):
            return self

    def post(url, **kw):
        if "/message/sendMedia/" in url:
            return Respuesta({"key": {"id": "id-1"}, "status": "PENDING"})
        return Respuesta({"messages": {"records": [{"MessageUpdate": []}]}})

    monkeypatch.setattr(httpx, "post", post)
    assert ENVIAR_REAL({"number": "1"}, "nebo-wa") == "id-1"


# --- a un contacto por su nombre ("mandasela a Jonas") ---

@pytest.fixture
def contactos(monkeypatch):
    from backend import whatsapp_chats

    gente = [{"nombre": "Jonás Pérez", "numero": "18098039601"},
             {"nombre": "Jefferson Ruiz", "numero": "18295550001"},
             {"nombre": "Ana Gómez", "numero": "18095550002"},
             {"nombre": "Ana Lucía Marte", "numero": "18495550003"}]

    def buscar(usuario, texto):
        from backend import parecidos
        hay = [g for g in gente if parecidos.coincide(texto, g["nombre"])]
        return hay or [g for g in gente if parecidos.parecido(texto, g["nombre"])]

    monkeypatch.setattr(whatsapp_chats, "contactos_por_nombre", buscar)


def test_por_nombre_va_al_numero_del_contacto(configurado, contactos):
    texto = _preparar(numero="Jonás", cotizacion="JV-00002")
    assert "aun NO enviado" in texto and "Jonás Pérez (+1 809-803-9601" in texto
    assert "Sale del WhatsApp de la persona" in texto
    assert "Enviado por WhatsApp a Jonás Pérez (+1 809-803-9601)" in _confirmar()
    assert configurado[0]["number"] == "18098039601"


def test_por_nombre_como_lo_oye_la_voz(configurado, contactos):
    assert "Jefferson Ruiz" in _preparar(numero="Yeferson", cotizacion="JV-00002")


def test_por_nombre_con_varios_pregunta_cual_y_no_prepara(configurado, contactos):
    texto = _preparar(numero="Ana", cotizacion="JV-00002")
    assert "Hay 2 contactos" in texto and "Ana Gómez (+1 809-555-0002)" in texto and "Ana Lucía Marte" in texto
    assert "No hay un envio pendiente" in _confirmar()


def test_por_nombre_sin_nadie_pide_el_numero(configurado, contactos):
    texto = _preparar(numero="Pedro", cotizacion="JV-00002")
    assert "No encontre a «Pedro»" in texto and "numero" in texto
    assert "No hay un envio pendiente" in _confirmar()


def test_no_hay_numero_central_ni_de_respaldo(entorno_limpio, monkeypatch):
    """Decision de Ed (2026-12-30): lo que sale por WhatsApp sale del de cada persona o del de Camila.
    La instancia central y su respaldo no existen para Jarvis, aunque sigan en el entorno."""
    from pathlib import Path

    monkeypatch.setenv("EVOLUTION_URL", "https://evo.test")
    monkeypatch.setenv("EVOLUTION_API_KEY", "k")
    assert whatsapp.configurado()   # con la URL y la clave basta
    assert not hasattr(whatsapp, "enviar_texto") and not hasattr(whatsapp, "instancias")
    codigo = Path(whatsapp.__file__).parent
    assert not [f.name for f in codigo.glob("*.py") if "EVOLUTION_INSTANCIA" in f.read_text(encoding="utf-8")]
