"""Lectura de hojas de seguimiento de publicación de Mercado Libre."""

from __future__ import annotations

import csv
import io
import unicodedata
from dataclasses import dataclass
from urllib.request import Request, urlopen


MERCADO_LIBRE_OPTIONS = {
    "condition": ["Nuevo", "Usado"],
    "colors": [
        "Coral claro", "Coral", "Naranja claro", "Naranja oscuro", "Caqui",
        "Verde lima", "Verde musgo", "Chocolate", "Suela", "Marrón claro",
        "Marrón oscuro", "Dorado", "Rojo", "Gris", "Rosa", "Turquesa",
        "Terracota", "Azul marino", "Índigo", "Bordó", "Rosa chicle", "Naranja",
        "Beige", "Nude", "Marrón", "Amarillo", "Crema", "Ocre", "Dorado oscuro",
        "Verde", "Verde claro", "Verde oscuro", "Celeste", "Agua", "Azul petróleo",
        "Azul", "Azul claro", "Azul acero", "Azul oscuro", "Violeta", "Lavanda",
        "Lila", "Fucsia", "Rosa claro", "Rosa pálido", "Violeta oscuro", "Negro",
        "Gris oscuro", "Plateado", "Blanco", "Cian",
    ],
    "fabric_design": ["Lisa", "Rayas"],
    "currency": ["$", "US$"],
    "listing_type": ["Premium", "Clásica"],
    "shipping_method": ["Mercado Envíos"],
    "shipping_cost": ["A cargo del comprador", "Ofreces envío gratis"],
    "pickup": ["Acepto", "No acepto"],
    "warranty_type": ["Garantía del vendedor", "Garantía de fábrica", "Sin garantía"],
    "warranty_unit": ["días", "meses", "años"],
    "gender": ["Hombre", "Sin género", "Mujer"],
    "neck_type": ["Escote V", "Mao/Mandarín", "Redondo"],
    "material": ["Algodón", "Poliéster"],
    "personalized": ["No", "Sí"],
}


class MercadoLibreSourceError(RuntimeError):
    """La hoja de seguimiento no pudo leerse o no tiene las columnas esperadas."""


@dataclass(frozen=True)
class MercadoLibreItem:
    sku: str
    responsible: str
    crazy_status: str
    abizi_status: str
    ofertas_status: str
    moises_status: str
    advance: str
    price_status: str
    all_uploaded_status: str
    note: str = ""


def _normalize_header(value: str) -> str:
    without_accents = "".join(
        character
        for character in unicodedata.normalize("NFKD", value)
        if not unicodedata.combining(character)
    )
    return " ".join(without_accents.strip().casefold().split())


def _find_column(headers: list[str], terms: tuple[str, ...], label: str) -> int:
    normalized_headers = [_normalize_header(header) for header in headers]
    for index, header in enumerate(normalized_headers):
        if all(term in header for term in terms):
            return index
    raise MercadoLibreSourceError(
        f"La hoja de Mercado Libre no contiene la columna '{label}'"
    )


def _value(row: list[str], index: int) -> str:
    return row[index].strip() if index < len(row) else ""


def fetch_mercado_libre_items(csv_url: str) -> list[MercadoLibreItem]:
    """Descarga y convierte la hoja de seguimiento de Ripholia Competitivos."""
    try:
        request = Request(csv_url, headers={"User-Agent": "PlanillasWalmart/0.3"})
        with urlopen(request, timeout=20) as response:  # noqa: S310 - URL configurada
            csv_content = response.read().decode("utf-8-sig")
    except OSError as error:
        raise MercadoLibreSourceError(
            "No se pudo leer la hoja de Mercado Libre. Intenta nuevamente."
        ) from error

    rows = list(csv.reader(io.StringIO(csv_content)))
    if len(rows) < 2:
        raise MercadoLibreSourceError("La hoja de Mercado Libre no contiene productos")

    headers = rows[0]
    columns = {
        "sku": _find_column(headers, ("sku",), "SKU"),
        "crazy": _find_column(headers, ("crazy",), "Crazy Family"),
        "abizi": _find_column(headers, ("abizi",), "Abizi"),
        "ofertas": _find_column(headers, ("ofertas",), "Ofertas"),
        "moises": _find_column(headers, ("moises",), "Moisés"),
        "advance": _find_column(headers, ("avance",), "Avance"),
        "price": _find_column(headers, ("precio",), "Precio"),
        "all_uploaded": _find_column(headers, ("todas", "subidas"), "Todas subidas"),
    }

    items: list[MercadoLibreItem] = []
    for row in rows[1:]:
        sku = _value(row, columns["sku"])
        if not sku:
            continue
        items.append(
            MercadoLibreItem(
                sku=sku,
                responsible=_value(row, 0),
                crazy_status=_value(row, columns["crazy"]),
                abizi_status=_value(row, columns["abizi"]),
                ofertas_status=_value(row, columns["ofertas"]),
                moises_status=_value(row, columns["moises"]),
                advance=_value(row, columns["advance"]),
                price_status=_value(row, columns["price"]),
                all_uploaded_status=_value(row, columns["all_uploaded"]),
                note=_value(row, 9),
            )
        )
    return items
