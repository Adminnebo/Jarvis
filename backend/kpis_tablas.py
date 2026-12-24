"""Graficos de KPIs con datos que no estan en la pagina (manejar_kpis, crear_grafica).

Jarvis dice QUE consulta graficar (una de consultar_powerbi o un SELECT de una fuente) y aqui se corre y se arma
la tabla que dibuja la pagina. El no escribe las cifras: copiarlas seria la manera de que salga una inventada."""

import json
import re
from datetime import date, datetime
from decimal import Decimal

MAX_FILAS = 500
MAX_SERIES = 8
FORMATOS = {"": "", "monto": "monto", "pesos": "monto", "rd$": "monto", "porcentaje": "pct", "pct": "pct", "%": "pct",
            "numero": "num", "cantidad": "num", "num": "num"}
_FECHA = re.compile(r"^(\d{4})-(\d{2})(?:-(\d{2}))?(?:[T ].*)?$")
_ANIO, _MES = {"año", "ano", "anio", "year"}, {"mes", "month"}


def _llano(v) -> str:
    return " ".join(str(v).lower().translate(str.maketrans("áéíóú", "aeiou")).split())


def _limpio(v):
    if isinstance(v, bool) or v is None:
        return None if v is None else str(v)
    if isinstance(v, (int, float, Decimal)):
        n = float(v)
        return round(n, 4) if n == n and abs(n) != float("inf") else None
    if isinstance(v, (date, datetime)):
        return v.isoformat()[:10]
    return str(v).strip()


def _buscar(columnas: list[str], dicho: str) -> str | None:
    q = _llano(dicho)
    return (next((c for c in columnas if _llano(c) == q), None)
            or next((c for c in columnas if q and q in _llano(c)), None))


def _con_fecha(filas: list[dict], anio: int | None) -> tuple[list[dict], str | None, bool]:
    """Las filas con su fecha como AAAA-MM-DD, que columna es y si va por mes."""
    cols = list(filas[0])
    mes = next((c for c in cols if _llano(c) in _MES), None)
    ano = next((c for c in cols if _llano(c) in _ANIO), None)
    if mes and all(isinstance(f[mes], float) and 1 <= f[mes] <= 12 for f in filas) and (ano or anio):
        nuevas = []
        for f in filas:
            resto = {c: v for c, v in f.items() if c not in (mes, ano)}
            nuevas.append({"Mes": f"{int(f[ano] if ano else anio):04d}-{int(f[mes]):02d}-01", **resto})
        return nuevas, "Mes", True
    for c in cols:
        partes = [_FECHA.match(f[c]) if isinstance(f[c], str) else None for f in filas]
        if all(partes):
            por_mes = all(p[3] is None or p[3] == "01" for p in partes)
            for f, p in zip(filas, partes):
                f[c] = f"{p[1]}-{p[2]}-{p[3] or '01'}"
            return filas, c, por_mes and len({f[c] for f in filas}) > 1
    return filas, None, False


def armar(filas: list[dict], *, titulo: str, sub: str, formatos: dict[str, str] | None = None, formato: str = "",
          serie: str = "", columnas: str = "", anio: int | None = None) -> dict | str:
    """{"tabla", "columnas"} para la pagina, o el texto del error para el modelo."""
    filas = [{str(c): _limpio(v) for c, v in f.items()} for f in filas[:MAX_FILAS]]
    if not filas:
        return "Esa consulta no trajo filas: no hay nada que graficar. No se hizo el grafico."
    filas, fecha, por_mes = _con_fecha(filas, anio)
    cols = list(filas[0])
    numeros = [c for c in cols if c != fecha and any(isinstance(f[c], float) for f in filas)
               and all(f[c] is None or isinstance(f[c], float) for f in filas)]
    textos = [c for c in cols if c != fecha and c not in numeros]
    if not numeros:
        return f"Esa consulta no trae numeros para graficar. Columnas: {', '.join(cols)}."
    if not textos and not fecha:
        if len(numeros) < 2:
            return "Esa consulta trae una sola cifra: agrupa por algo (mes, vendedor, marca...) para poder graficarla."
        # «codigo, monto»: la primera columna es el nombre de cada barra, aunque sea un numero.
        nombre = numeros.pop(0)
        for f in filas:
            f[nombre] = "" if f[nombre] is None else f"{f[nombre]:g}"
        textos = [nombre]
    elegidas = []
    for dicha in (x.strip() for x in str(columnas or "").split("|")):
        if not dicha:
            continue
        c = _buscar(numeros, dicha)
        if not c:
            return f"Esa consulta no trae la columna «{dicha}». Numeros que trae: {', '.join(numeros)}."
        if c not in elegidas:
            elegidas.append(c)
    formatos = formatos or {}

    def de(c: str) -> str:
        return formato or formatos.get(c, "num")

    if formato == "pct":   # 24.7 y 0.247 son lo mismo; la pagina espera la fraccion
        for c in elegidas or numeros[:1]:
            if max((abs(f[c]) for f in filas if f[c] is not None), default=0) > 1.5:
                for f in filas:
                    f[c] = None if f[c] is None else f[c] / 100

    propio = ""
    que = _buscar(textos, serie) if serie else None
    if serie and not que:
        return f"«serie» es una columna de texto de esa consulta. Hay: {', '.join(textos) or 'ninguna'}."
    if fecha and textos and not que:
        que = textos[0]   # varias filas por fecha: una linea por cada una
    if que and (fecha or len(textos) > 1):
        eje = fecha or next(c for c in textos if c != que)
        valor = (elegidas or numeros)[0]
        totales: dict[str, float] = {}
        for f in filas:
            totales[f[que] or "-"] = totales.get(f[que] or "-", 0) + abs(f[valor] or 0)
        nombres = sorted(totales, key=totales.get, reverse=True)[:MAX_SERIES]
        cubos: dict[str, dict] = {}
        for f in filas:
            s = f[que] or "-"
            if s in nombres and f[valor] is not None:
                cubo = cubos.setdefault(f[eje] or "-", {})
                if s in cubo and de(valor) == "pct":
                    return "Un porcentaje no se puede sumar: agrupa la consulta por esas mismas dos columnas."
                cubo[s] = cubo.get(s, 0) + f[valor]
        filas = [{eje: k, **{s: cubo.get(s) for s in nombres}} for k, cubo in cubos.items()]
        numeros, elegidas, textos = nombres, nombres, ([] if fecha else [eje])
        propio = f"{valor} por {(que if fecha else eje).lower()}" + ("" if fecha else f" y {que.lower()}")
        formatos = {s: de(valor) for s in nombres}
    elif len(textos) > 1:   # marca y vendedor sin serie: el nombre de cada barra lleva los dos
        for f in filas:
            f["_nombre"] = " · ".join(str(f[c]) for c in textos if f[c])
        textos = ["_nombre"]
    if fecha:
        filas.sort(key=lambda f: f[fecha])
        if len({f[fecha] for f in filas}) != len(filas):
            return "Esa consulta trae varias filas por fecha: agrupala por fecha, o di en «serie» por que se separa."
        if len(filas) < 2:   # con un solo punto no hay linea
            filas = [{**f, fecha: f[fecha][:7] if por_mes else f[fecha]} for f in filas]
            textos, fecha = [fecha], None
    if fecha and not propio:
        propio = " y ".join(elegidas or numeros[:3]) + (" por mes" if por_mes else " por fecha")
    nombre = fecha or textos[0]
    salida = [{"_k": f[nombre], **{c: f[c] for c in numeros}} for f in filas]
    cabeza = {"id": "_k", "etiqueta": "" if nombre == "_nombre" else nombre, "formato": "fecha" if fecha else "texto"}
    tabla = {"titulo": titulo or numeros[0], "sub": sub, "porMes": por_mes,
             "columnas": [cabeza] + [{"id": c, "etiqueta": c, "formato": de(c)} for c in numeros], "filas": salida}
    return {"tabla": tabla, "columnas": " | ".join(elegidas), "titulo": propio}


def de_consulta(pedido: dict) -> dict | str:
    """Corre lo que pidieron ({consulta, parametros} o {fuente, sql}) y arma su tabla."""
    formato = _llano(pedido.get("formato") or "")
    if formato not in FORMATOS:
        return "«formato» es monto (en RD$), porcentaje o numero."
    comunes = {"formato": FORMATOS[formato], "serie": pedido.get("serie") or "", "columnas": pedido.get("columnas") or ""}
    if pedido.get("consulta"):
        from . import powerbi

        parametros = pedido.get("parametros") or {}
        if isinstance(parametros, str):
            try:
                parametros = json.loads(parametros)
            except json.JSONDecodeError:
                return "«parametros» no es JSON valido."
        if not isinstance(parametros, dict):
            return "«parametros» debe ser un objeto."
        parametros = dict(parametros)
        acepta = powerbi.CATALOGO.get(str(pedido["consulta"]).strip())
        for c in (acepta.parametros if acepta else ()):   # el filtro que venga suelto tambien cuenta
            if c not in ("top", "orden") and pedido.get(c) and not parametros.get(c):
                parametros[c] = pedido[c]
        r = powerbi.filas_de(str(pedido["consulta"]), parametros, limite=MAX_FILAS)
        if isinstance(r, str):
            return r
        simbolo = "monto" if r["consulta"].simbolo else "monto_sin"
        formatos = {c: simbolo if c in powerbi.montos() else "pct" if c in powerbi.porcentajes() else "num"
                    for f in r["filas"][:1] for c in f}
        try:
            anio = int(next((parametros[k] for k in ("año", "ano", "anio") if parametros.get(k)), powerbi.hoy_rd().year))
        except (TypeError, ValueError):
            anio = None
        return armar(r["filas"], titulo=r["encabezado"], sub=f"{r['encabezado']} · Power BI de JH", formatos=formatos,
                     anio=anio, **comunes)
    from . import fuentes, herramientas

    filas = herramientas.filas_de_fuente(str(pedido.get("fuente") or ""), str(pedido.get("sql") or ""), limite=MAX_FILAS)
    if isinstance(filas, str):
        return filas
    datos = fuentes.obtener(str(pedido.get("fuente") or "")) or {}
    return armar(filas, titulo="", sub=f"Consulta de Jarvis · {datos.get('nombre') or pedido.get('fuente')}", **comunes)
