"""Una sola confirmacion para enviar, crear o cambiar algo.

Jarvis se enganchaba preguntando dos veces: «¿La creo?» -> «si» -> el mismo resumen
y otra vez «¿La creo?». Parte era el texto (prompt y herramientas empujaban a
preguntar siempre) y parte el chat de texto: las llamadas a herramientas de un
turno no vuelven al modelo en el siguiente, asi que con el «si» no sabia que ya
habia preparado, preparaba otra vez y volvia a preguntar.
"""

import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import (acceso, acciones_calendario, acciones_panel, calendario, cerebro, confirmacion,
                     continuidad, correo, envio_plan, google_tareas, herramientas, whatsapp,
                     whatsapp_chats)

BACKEND = Path(cerebro.__file__).parent


@pytest.fixture(autouse=True)
def sin_pendientes():
    def limpiar():
        for modulo, nombre in ((whatsapp, "_pendientes"), (correo, "_borradores"),
                               (calendario, "_borradores"), (acciones_calendario, "_pendientes"),
                               (google_tareas, "_pendientes"), (acciones_panel, "_pendientes"),
                               (whatsapp_chats, "_borradores"), (envio_plan, "_pendientes")):
            getattr(modulo, nombre).clear()
        continuidad.olvidar()
    limpiar()
    yield
    limpiar()


def _prompt():
    return cerebro.instrucciones(acceso.por_defecto())


# ---------------------------------------------------------------- el prompt

def test_el_prompt_pide_una_sola_confirmacion():
    texto = _prompt()
    assert "Cuando te piden enviar, crear o cambiar algo (una sola confirmacion):" in texto
    assert "Confirma UNA sola vez, nunca" in texto
    assert "llama a la de confirmar en ese mismo turno" in texto
    assert "No vuelvas a preparar, no repitas el\n  resumen y no preguntes otra vez" in texto


def test_el_prompt_no_pregunta_si_ya_tiene_todo():
    texto = _prompt()
    assert "Si ya tienes todo, no preguntes" in texto
    assert "prepara y confirma\n  seguido, en el mismo turno" in texto
    # Lo dictado por voz si se repite una vez: el audio se equivoca con cifras.
    assert "dictado\n  por voz si se repite una vez" in texto


def test_el_prompt_guarda_las_confirmaciones_que_si_hacen_falta():
    texto = _prompt()
    assert "borrar o cancelar algo" in texto
    assert "un destinatario que no esta claro (varios contactos con\n  ese nombre)" in texto
    assert "mandar a varias personas a la vez" in texto
    assert "todo lo que mueva dinero" in texto


def test_el_prompt_no_prohibe_hacerlo_sin_un_si_aparte():
    """La frase vieja empujaba a pedir un si aparte aunque la orden fuera clara."""
    assert "SOLO despues de un si claro" not in _prompt()


def test_perfecto_cuenta_como_si_solo_al_cotizar():
    """2026-12-17: Ed dijo «dale, perfecto, esta bien asi» y Jarvis seguia repitiendo. Ed: que
    «perfecto» apruebe la cotizacion, pero no un WhatsApp, un correo o un ticket."""
    assert "perfecto" not in confirmacion.SI
    assert '"si", "dale", "mandalo"' in _prompt()


@pytest.mark.parametrize("modo", ["encendido", "apagado"])
def test_elegir_y_aprobar_un_producto_prepara_la_cotizacion(monkeypatch, modo):
    """Con producto y cantidad elegidos, el «dale» prepara de una; emitir sigue con su pregunta."""
    from backend import cotizaciones, cotizaciones_jh

    monkeypatch.setattr(cotizaciones, "configurado", lambda: True)
    monkeypatch.setattr(cotizaciones_jh, "modo_para", lambda *a, **k: modo)
    texto = _prompt()
    assert "**Elegir y aprobar ya es pedirla.**" in texto
    assert "llama a\n  `preparar_cotizacion` en ese mismo turno" in texto
    assert 'no preguntes "¿la armo?"' in texto
    # Lo que falta se pregunta junto, una vez.
    assert "en UNA sola pregunta antes de\n  preparar" in texto
    assert "¿para que cliente, o va de contado?" in texto
    # La pregunta antes de emitir no se toca.
    assert "pregunta una vez si\n  la emites" in texto
    descripcion = herramientas.REGISTRO["preparar_cotizacion"]["esquema"]["description"]
    assert "en cuanto el usuario apruebe el producto y la cantidad" in descripcion
    assert "una sola pregunta" in herramientas.REGISTRO["emitir_cotizacion"]["esquema"]["description"]


def test_la_voz_lleva_la_misma_regla(monkeypatch):
    monkeypatch.setattr(cerebro, "_donde_quedaron", lambda usuario: "")
    sesion = cerebro.configuracion_de_sesion(acceso.por_defecto())
    assert "Confirma UNA sola vez, nunca" in sesion["instructions"]


# ---------------------------------------------------------------- herramientas

CONFIRMAN = ("confirmar_envio_whatsapp", "confirmar_correo", "confirmar_reunion", "confirmar_cambio_evento",
             "confirmar_tarea", "confirmar_accion_panel", "confirmar_envio_master_plan",
             "confirmar_respuesta_chat", "emitir_cotizacion")


@pytest.mark.parametrize("nombre", CONFIRMAN)
def test_las_herramientas_de_confirmar_no_piden_un_segundo_si(nombre):
    descripcion = herramientas.REGISTRO[nombre]["esquema"]["description"]
    assert "SOLO despues" not in descripcion
    assert "una sola pregunta" in descripcion


def test_ningun_modulo_de_preparar_dice_solo_si_dice_que_si():
    for archivo in ("google_tareas.py", "correo.py", "calendario.py", "acciones_calendario.py",
                    "acciones_panel.py", "whatsapp_chats.py", "whatsapp.py", "envio_plan.py",
                    "cotizaciones.py", "herramientas.py", "presentacion.py"):
        fuente = (BACKEND / archivo).read_text(encoding="utf-8")
        for frase in ("SOLO si dice que si", "SOLO si dice que sí", "solo si dice que si",
                      "SOLO despues de que", "Solo con un si claro"):
            assert frase not in fuente, (archivo, frase)


def test_al_preparar_deja_hacerlo_de_una_si_ya_hay_si():
    texto = confirmacion.al_preparar("confirmar_tarea")
    assert "llama a confirmar_tarea ahora mismo, sin preguntar" in texto
    assert "pregunta UNA sola vez" in texto
    assert "en ese mismo turno, sin volver a preparar" in texto


def test_al_preparar_con_motivo_pregunta_siempre_una_vez():
    texto = confirmacion.al_preparar("confirmar_cambio_evento", "es borrar un evento")
    assert "Aunque ya lo haya pedido, pregunta UNA sola vez antes de hacerlo (es borrar un evento)" in texto
    assert "ahora mismo, sin preguntar" not in texto
    assert "en ese mismo turno, sin volver a preparar" in texto


def test_cancelar_un_evento_y_llamar_clientes_siguen_preguntando():
    """Las confirmaciones que si se quedan: borrar y clientes reales."""
    fuente_cal = (BACKEND / "acciones_calendario.py").read_text(encoding="utf-8")
    assert 'al_preparar("confirmar_cambio_evento", "es borrar un evento")' in fuente_cal
    fuente_panel = (BACKEND / "acciones_panel.py").read_text(encoding="utf-8")
    assert '"Camila va a llamar a clientes reales"' in fuente_panel


def test_whatsapp_a_un_solo_contacto_por_nombre_va_de_una(monkeypatch):
    """Ed (2026-12-21): «mandale la cotizacion a Carlos» -> «Listo, se la mande a Carlos»,
    no «dejame verificar a Carlos». Con un solo contacto ya no se pregunta."""
    monkeypatch.setattr(whatsapp, "instancia_propia", lambda usuario: ("jarvis-propia", "18495057268"))
    monkeypatch.setattr(whatsapp, "_destino", lambda usuario, numero: ("18095550000", "Jonas Perez"))
    monkeypatch.setattr(whatsapp, "_archivo_de_cotizacion",
                        lambda ref, _uid="": {"tipo": "cotizacion", "referencia": ref, "titulo": "CLIENTE"})
    texto = whatsapp.preparar("u1", "Jonas", cotizacion="JV-00001")
    assert "llama a confirmar_envio_whatsapp ahora mismo, sin preguntar" in texto
    assert "quedo enviado a Jonas Perez, con ese nombre completo" in texto
    assert "Aunque ya lo haya pedido" not in texto


def test_whatsapp_con_varios_contactos_pregunta_a_cual(monkeypatch):
    monkeypatch.setattr(whatsapp_chats, "contactos_por_nombre", lambda usuario, texto: [
        {"nombre": "Carlos Perez", "numero": "18095550000"},
        {"nombre": "Carlos Gil", "numero": "18095551111"}])
    with pytest.raises(whatsapp.ErrorEnvio, match="Pregunta a cual"):
        whatsapp._destino("u1", "Carlos")


def test_whatsapp_a_un_numero_dado_puede_ir_de_una(monkeypatch):
    monkeypatch.setattr(whatsapp, "instancia_propia", lambda usuario: ("jarvis-propia", "18495057268"))
    monkeypatch.setattr(whatsapp, "_destino", lambda usuario, numero: ("18095550000", ""))
    monkeypatch.setattr(whatsapp, "_archivo_de_cotizacion",
                        lambda ref, _uid="": {"tipo": "cotizacion", "referencia": ref, "titulo": "CLIENTE"})
    texto = whatsapp.preparar("u1", "8095550000", cotizacion="JV-00001")
    assert "llama a confirmar_envio_whatsapp ahora mismo, sin preguntar" in texto


# ---------------------------------------------------------------- lo preparado, turno a turno

def test_sin_nada_preparado_no_hay_bloque():
    assert confirmacion.para_prompt("u1", "Ed") == ""


def test_lo_preparado_sale_con_la_herramienta_que_lo_hace():
    google_tareas._pendientes["u1"] = google_tareas.Pendiente("crear", {"titulo": "Revisar la app"})
    correo._borradores["u1"] = correo.Borrador("ana@ejemplo.com", "Prueba", "Hola", None, "outlook")
    texto = confirmacion.para_prompt("u1", "Ed")
    assert "Preparado y esperando el si de Ed" in texto
    assert "crear la tarea «Revisar la app»: lo hace `confirmar_tarea`." in texto
    assert "un correo para ana@ejemplo.com, asunto «Prueba»: lo hace `confirmar_correo`." in texto
    assert "llama ya a esa herramienta" in texto and "no lo prepares de nuevo" in texto
    # Es de esa persona: otra no lo ve.
    assert confirmacion.para_prompt("u2", "Ana") == ""


def test_lo_vencido_no_sale():
    google_tareas._pendientes["u1"] = google_tareas.Pendiente(
        "crear", {"titulo": "Vieja"}, creado=time.time() - google_tareas.VIGENCIA - 5)
    assert confirmacion.para_prompt("u1", "Ed") == ""


def test_un_modulo_que_falla_no_tumba_el_turno(monkeypatch):
    def rompe(*_):
        raise RuntimeError("sin configurar")
    monkeypatch.setattr(confirmacion, "_REVISAR", (rompe, confirmacion._tarea))
    google_tareas._pendientes["u1"] = google_tareas.Pendiente("crear", {"titulo": "Sigue"})
    assert confirmacion.pendientes("u1") == [("crear la tarea «Sigue»", "confirmar_tarea")]


def test_la_voz_que_abre_sabe_lo_preparado():
    google_tareas._pendientes["admin"] = google_tareas.Pendiente("crear", {"titulo": "Revisar la app"})
    texto = continuidad.para_prompt(acceso.por_defecto())
    assert "SIN confirmar: crear la tarea «Revisar la app». Si dice que si, llama a confirmar_tarea." in texto


# ---------------------------------------------------------------- el turno de texto

class _Llamada:
    type = "function_call"

    def __init__(self, nombre):
        self.name, self.arguments, self.call_id = nombre, "{}", "c1"

    def model_dump(self):
        return {"type": self.type, "name": self.name, "arguments": self.arguments, "call_id": self.call_id}


def _modelo_falso(vistas, rondas):
    """Devuelve una ronda por llamada; guarda las instrucciones que recibio cada una."""
    def crear(**kw):
        vistas.append(kw["instructions"])
        salida = rondas[len(vistas) - 1]
        eventos = [SimpleNamespace(type="response.output_text.delta", delta=t)
                   for t in salida if isinstance(t, str)]
        eventos.append(SimpleNamespace(type="response.completed", response=SimpleNamespace(
            output=[s for s in salida if not isinstance(s, str)], usage=None)))
        return iter(eventos)
    return SimpleNamespace(responses=SimpleNamespace(create=crear))


def test_el_si_del_chat_llega_sabiendo_lo_preparado(monkeypatch):
    usuario = acceso.por_defecto()
    google_tareas._pendientes[usuario.id] = google_tareas.Pendiente("crear", {"titulo": "Revisar la app"})
    vistas = []
    monkeypatch.setattr(cerebro, "cliente", lambda: _modelo_falso(vistas, [["Listo, creada."]]))
    list(cerebro.responder([{"role": "user", "content": "si"}], usuario, guardar=False))
    assert "crear la tarea «Revisar la app»: lo hace `confirmar_tarea`." in vistas[0]


def test_lo_que_se_prepara_en_el_mismo_turno_no_cuenta_como_dicho(monkeypatch):
    """Si contara, el modelo podria confirmar sin haberle preguntado nunca."""
    usuario = acceso.por_defecto()
    vistas = []

    def ejecutar(nombre, argumentos, usuario_id, quien=None, dispositivo=""):
        google_tareas._pendientes[usuario_id] = google_tareas.Pendiente("crear", {"titulo": "Nueva"})
        return "Listo para crear la tarea «Nueva».", []

    monkeypatch.setattr(herramientas, "ejecutar_completo", ejecutar)
    monkeypatch.setattr(cerebro, "cliente", lambda: _modelo_falso(
        vistas, [[_Llamada("crear_tarea")], ["¿La creo?"]]))
    list(cerebro.responder([{"role": "user", "content": "creame una tarea"}], usuario, guardar=False))
    assert len(vistas) == 2
    assert "Preparado y esperando el si" not in vistas[1]
