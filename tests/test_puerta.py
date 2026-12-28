"""Que nadie pase de un asistente a otro. Igual en todos los asistentes (ver backend/puerta.py)."""

import pytest

from backend import puerta

# Cuatro asistentes en paralelo: uno sin marca, dos con la suya y dos de la misma empresa.
UNO = puerta.Asistente(id="uno", instalacion="", admin_entra=True)
DOS = puerta.Asistente(id="dos", instalacion="empresados")
TRES = puerta.Asistente(id="tres", instalacion="empresatres", admin_entra=True)
DOSBIS = puerta.Asistente(id="dosbis", instalacion="empresados")
TODOS = (UNO, DOS, TRES, DOSBIS)
TODAS_LAS_CLAVES = [clave for a in TODOS for clave in (a.usar, a.administrar)]


def persona(marca="", role="agent", permisos=(), **extra):
    return {"id": "x", "role": role, "permissions": list(permisos), puerta.CAMPO: marca, **extra}


def donde_entra(datos):
    return [a.id for a in TODOS if puerta.rol_de(a, datos)]


def test_con_todos_los_permisos_solo_se_entra_a_los_de_su_empresa():
    # Lo peor que puede pasar: alguien le dio por error los permisos de todos.
    assert donde_entra(persona("", permisos=TODAS_LAS_CLAVES)) == ["uno"]
    assert donde_entra(persona("empresados", permisos=TODAS_LAS_CLAVES)) == ["dos", "dosbis"]
    assert donde_entra(persona("empresatres", permisos=TODAS_LAS_CLAVES)) == ["tres"]
    assert donde_entra(persona("empresanueva", permisos=TODAS_LAS_CLAVES)) == []


def test_ningun_asistente_reconoce_el_permiso_de_otro():
    for dueno in TODOS:
        for clave in (dueno.usar, dueno.administrar):
            assert donde_entra(persona(dueno.instalacion, permisos=[clave])) == [dueno.id]


@pytest.mark.parametrize("marca, entra", [("", ["uno"]), ("empresados", []), ("empresatres", ["tres"])])
def test_el_admin_de_un_panel_solo_entra_al_suyo_y_si_ese_asistente_lo_deja(marca, entra):
    assert donde_entra(persona(marca, role="admin")) == entra


def test_nebo_entra_a_todos_y_un_super_admin_de_una_empresa_solo_al_suyo():
    assert donde_entra(persona("", role="super_admin")) == ["uno", "dos", "tres", "dosbis"]
    assert donde_entra(persona("empresatres", role="super_admin")) == ["tres"]
    assert puerta.rol_de(TRES, persona("empresatres", role="super_admin")) == "admin"


def test_solo_el_super_admin_administra():
    for datos in (persona("empresatres", role="admin", permisos=[TRES.administrar]),
                  persona("empresatres", permisos=[TRES.usar, TRES.administrar])):
        assert puerta.rol_de(TRES, datos) == "usuario"


@pytest.mark.parametrize("role", ["agent", "admin", "super_admin"])
@pytest.mark.parametrize("marca", ["falta", None, 0, [], ["empresados"]])
def test_sin_marca_comprobada_no_entra_nadie(marca, role):
    # Que no se pudiera leer no es lo mismo que no llevar marca.
    datos = persona(marca, role=role, permisos=TODAS_LAS_CLAVES)
    if marca == "falta":
        del datos[puerta.CAMPO]
    assert donde_entra(datos) == []


def test_lo_que_no_esta_claro_no_entra():
    assert puerta.rol_de(UNO, None) is None
    assert puerta.rol_de(UNO, {}) is None
    assert puerta.rol_de(DOS, persona("empresados")) is None
    # Un texto no es una lista: «dos.usar» dentro de «empresados.usar» no puede valer.
    assert puerta.rol_de(DOS, {**persona("empresados"), "permissions": "empresados.usar"}) is None
    assert puerta.rol_de(DOS, {**persona("empresados"), "permissions": None}) is None


def test_la_marca_sale_de_lo_que_la_persona_no_puede_escribir():
    assert puerta.marca_de({"app_metadata": {"instalacion": " JDL "}}) == "jdl"
    assert puerta.marca_de({"user_metadata": {"instalacion": "jdl"}}) == ""
    assert puerta.marca_de({"app_metadata": None}) == ""


@pytest.mark.parametrize("malo", ["", "Jarvis", "a.b", "a b", "1uno", "x"])
def test_un_id_que_romperia_los_permisos_no_se_acepta(malo):
    with pytest.raises(ValueError):
        puerta.Asistente(id=malo, instalacion="")


def test_una_marca_mal_escrita_no_se_acepta():
    with pytest.raises(ValueError):
        puerta.Asistente(id="uno", instalacion="JDL")
