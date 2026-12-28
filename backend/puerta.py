"""La puerta: a quien del directorio compartido deja entrar un asistente.

Los paneles de todas las empresas comparten un directorio de usuarios, y cada
empresa tiene su propio asistente. Lo que evita que alguien pase de uno a otro
son dos candados, y hacen falta los dos:

  1. La marca de empresa. Cada usuario lleva en Supabase (app_metadata, que solo
     se escribe con la service role) de que instalacion es. El asistente atiende
     una sola. "" es una marca como las demas: la de quien no lleva ninguna.
  2. El permiso, con el nombre del asistente dentro: «odim.usar» no abre Jarvis
     ni «jarvis.usar» abre Odim. Ningun asistente reconoce la clave de otro.

El equipo de Nebo (super_admin sin marca) entra a todos. Un super_admin marcado
es de esa empresa y solo entra al de ella. Lo que no se pudo comprobar no entra.

ESTE ARCHIVO Y tests/test_puerta.py SON IGUALES EN TODOS LOS ASISTENTES. Lo que
cambia de uno a otro es su ficha (Asistente), que cada repo declara aparte.
"""

import re
from dataclasses import dataclass

# Donde viaja la marca dentro del perfil ya leido. Si falta la clave, nadie la leyo.
CAMPO = "_instalacion"

_ID = re.compile(r"^[a-z][a-z0-9]{1,19}$")


@dataclass(frozen=True)
class Asistente:
    id: str                     # nombre corto, unico entre los asistentes; de el salen sus permisos
    instalacion: str            # la marca de los usuarios que atiende
    admin_entra: bool = False   # si el rol admin del panel entra sin que le den el permiso

    def __post_init__(self):
        if not _ID.match(self.id):
            raise ValueError(f"Id de asistente no valido: {self.id!r}")
        if self.instalacion != self.instalacion.strip().lower():
            raise ValueError(f"La marca va en minusculas y sin espacios: {self.instalacion!r}")

    @property
    def usar(self) -> str:
        return f"{self.id}.usar"

    @property
    def administrar(self) -> str:
        return f"{self.id}.admin"


def marca_de(usuario: dict) -> str:
    """La marca de un usuario tal como lo devuelve Supabase Auth ("" si no lleva)."""
    return str((usuario.get("app_metadata") or {}).get("instalacion") or "").strip().lower()


def es_de_otra_empresa(asistente: Asistente, datos: dict) -> bool:
    """Si la marca no es la de este asistente. Tambien cuando no se pudo leer."""
    marca = datos.get(CAMPO)
    if not isinstance(marca, str):
        return True
    if marca == asistente.instalacion:
        return False
    return not (marca == "" and (datos.get("role") or "").strip() == "super_admin")


def rol_de(asistente: Asistente, datos: dict | None) -> str | None:
    """"admin", "usuario" o None si no entra.

    Administrar es ver el costo real y las fuentes con sus credenciales: solo el
    super admin. «Administrar» como permiso deja entrar, pero a conversar.
    """
    if not datos or es_de_otra_empresa(asistente, datos):
        return None
    rol = (datos.get("role") or "").strip()
    if rol == "super_admin":
        return "admin"
    if rol == "admin" and asistente.admin_entra:
        return "usuario"
    permisos = datos.get("permissions")
    if isinstance(permisos, (list, tuple)) and (asistente.usar in permisos or asistente.administrar in permisos):
        return "usuario"
    return None
